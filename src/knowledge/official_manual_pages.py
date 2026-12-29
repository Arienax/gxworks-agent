# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read selected pages from catalogued Mitsubishi PDFs with a local cache."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
import zlib

from knowledge.manual_locator import official_manual

MAX_PAGES = 6
MAX_PAGE_CHARACTERS = 10_000
# PDFium has process-global state and requires serialized calls.
_PDFIUM_LOCK = Lock()
_PDF_PATH = re.compile(r"/dl/fa/document/manual/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+\.pdf")
_CACHE_NAME = re.compile(r"[A-Za-z0-9_-]+")


class ManualReadError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Official PDF redirects are disabled", headers, fp)


def _registered_publication(manual_id):
    try:
        manual = official_manual(manual_id)
    except (OSError, ValueError) as error:
        raise ManualReadError("MANUAL_CATALOG_UNAVAILABLE", "The official manual catalog is unavailable.") from error
    if manual is None:
        raise ManualReadError("UNKNOWN_MANUAL_ID", f"Manual ID {manual_id!r} is absent from the official manual catalog.")
    url = urlsplit(manual["official_url"])
    from knowledge.cited_publications import bulletin_url
    if expected := bulletin_url(manual_id):
        if manual["official_url"] != expected:
            raise ManualReadError("INVALID_MANUAL_URL", "Unknown Mitsubishi bulletin.")
    elif manual.get("cache_only"):
        from knowledge.gx3_control_manuals import CHINA_CARDS
        card = CHINA_CARDS.get(manual_id)
        if not card or manual["official_url"] != (
                'https://www.mitsubishielectric-fa.cn/site/download?class_name=WFPSourceManualModel&id=' + str(card)):
            raise ManualReadError("INVALID_MANUAL_URL", "Unknown local-only publication.")
    elif (url.scheme != "https" or url.netloc != "dl.mitsubishielectric.com"
          or not _PDF_PATH.fullmatch(url.path) or url.query or url.fragment):
        raise ManualReadError("INVALID_MANUAL_URL", "The catalog URL is outside the official Mitsubishi PDF directory.")
    if any(not _CACHE_NAME.fullmatch(manual[field]) for field in ("manual_number", "revision")):
        raise ManualReadError("INVALID_MANUAL_PUBLICATION", "The catalog publication has an invalid number or revision.")
    return manual


def _cache_paths(filename):
    local = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home() / ".cache"
    yield local / "gxworks-agent" / "manuals" / filename
    yield Path(tempfile.gettempdir()) / "gxworks-agent-manuals" / filename


def _has_pdf_header(path):
    try:
        with path.open("rb") as stream:
            return stream.read(5) == b"%PDF-" and bool(stream.read(1))
    except OSError:
        return False


def _download(url, destination):
    curl = shutil.which("curl.exe") if os.name == "nt" else None
    if curl:
        try:
            subprocess.run([curl, "-q", "-fsSL", "--proto", "=https", "--max-redirs", "0", "--retry", "2",
                            "--connect-timeout", "15", "--max-time", "180", "--output", str(destination), url],
                           check=True, capture_output=True, timeout=555, creationflags=subprocess.CREATE_NO_WINDOW)
            if _has_pdf_header(destination):
                return
        except (OSError, subprocess.SubprocessError):
            pass
    with build_opener(_NoRedirects()).open(url, timeout=30) as response, destination.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    if not _has_pdf_header(destination):
        raise ValueError("The response has no valid %PDF- header.")


def _temporary_path(directory, prefix):
    # A unique .part file keeps concurrent requests from sharing partial writes.
    with tempfile.NamedTemporaryFile(dir=directory, prefix=prefix, suffix=".part", delete=False) as stream:
        return Path(stream.name)


def _cached_pdf(manual, pdfium, download_if_missing):
    filename = f'{manual["manual_number"]}_{manual["revision"]}.pdf'
    paths = tuple(_cache_paths(filename))
    for path in paths:
        if _has_pdf_header(path):
            return path
    # Support an explicitly configured local collection with the official
    # publisher filenames. Never accept paths or URLs from the tool caller.
    directory = os.environ.get("GXW2_MANUAL_SOURCE_DIR")
    if directory:
        name = (manual["manual_number"].lower().replace("-", "") + manual["revision"].lower() + ".pdf"
                if manual.get('cache_only') else Path(urlsplit(manual["official_url"]).path).name)
        candidate = Path(directory) / name
        if _has_pdf_header(candidate):
            return candidate
    if not download_if_missing or manual.get("cache_only"):
        raise ManualReadError("MANUAL_CACHE_MISS", f"{filename} is unavailable in the local manual cache.")

    for path in paths:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            part = _temporary_path(path.parent, f"{path.stem}-")
        except OSError:
            continue
        try:
            try:
                _download(manual["official_url"], part)
                with _PDFIUM_LOCK, pdfium.PdfDocument(part) as document:
                    if not len(document):
                        raise ValueError("The PDF has no pages.")
            except (OSError, ValueError, pdfium.PdfiumError) as error:
                raise ManualReadError("MANUAL_DOWNLOAD_FAILED", f"Could not download a readable {filename}: {error}") from error
            try:
                os.replace(part, path)
                return path
            except OSError:
                if _has_pdf_header(path):
                    return path
        finally:
            part.unlink(missing_ok=True)
    raise ManualReadError("MANUAL_CACHE_UNWRITABLE", f"Could not save {filename} in either manual cache directory.")


def _png(bitmap):
    def chunk(kind, data):
        checksum = zlib.crc32(data, zlib.crc32(kind))
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)

    width, height, stride = bitmap.width, bitmap.height, bitmap.stride
    pixels = memoryview(bitmap.buffer).cast("B")
    compressor = zlib.compressobj()
    compressed = bytearray()
    for row in range(height):
        start = row * stride
        compressed.extend(compressor.compress(b"\0"))
        compressed.extend(compressor.compress(pixels[start:start + 3 * width]))
    compressed.extend(compressor.flush())
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")


def _render_page(page, pdfium, cache_path, number):
    scale = min(1.5, 2400 / max(page.get_size()))
    with closing(page.render(scale=scale, rev_byteorder=True, force_bitmap_format=pdfium.raw.FPDFBitmap_BGR)) as bitmap:
        image = _png(bitmap)
    filename = f"{cache_path.stem}-page-{number}.png"
    for path in _cache_paths(filename):
        try:
            directory = path.parent / "images"
            directory.mkdir(parents=True, exist_ok=True)
            part = _temporary_path(directory, f"{path.stem}-")
            try:
                part.write_bytes(image)
                target = directory / filename
                os.replace(part, target)
                return str(target)
            finally:
                part.unlink(missing_ok=True)
        except OSError:
            continue
    raise ManualReadError("MANUAL_IMAGE_CACHE_UNWRITABLE", f"Could not save the PNG for PDF page {number}.")


def read_official_manual_pages(manual_id, pdf_pages, *, render_images=False, download_if_missing=True):
    manual = _registered_publication(manual_id)
    if not pdf_pages or any(type(number) is not int for number in pdf_pages):
        raise ManualReadError("INVALID_PDF_PAGES", "Supply between 1 and 6 distinct integer PDF page numbers.")
    numbers = sorted(set(pdf_pages))
    if len(numbers) > MAX_PAGES:
        raise ManualReadError("INVALID_PDF_PAGES", f"A request can read at most {MAX_PAGES} distinct PDF pages.")

    try:
        import pypdfium2 as pdfium
    except (ImportError, OSError) as error:
        raise ManualReadError("MANUAL_READER_UNAVAILABLE", "The server's PDFium runtime could not be loaded.") from error

    cache_path = _cached_pdf(manual, pdfium, download_if_missing)
    pages = []
    try:
        with _PDFIUM_LOCK, pdfium.PdfDocument(cache_path) as document:
            total = len(document)
            if numbers[0] < 1 or numbers[-1] > total:
                invalid = [number for number in numbers if not 1 <= number <= total]
                raise ManualReadError("PDF_PAGE_OUT_OF_RANGE", f"Pages {invalid} are outside 1–{total}.", total_pages=total)
            for number in numbers:
                with closing(document[number - 1]) as page:
                    with closing(page.get_textpage()) as textpage:
                        count = textpage.count_chars()
                        text = textpage.get_text_range(0, min(count, MAX_PAGE_CHARACTERS + 1)) if count else ""
                    result = {"pdf_page": number, "text": text[:MAX_PAGE_CHARACTERS]}
                    if count > MAX_PAGE_CHARACTERS or len(text) > MAX_PAGE_CHARACTERS:
                        result["text_truncated"] = True
                    if render_images:
                        result["image_path"] = _render_page(page, pdfium, cache_path, number)
                    pages.append(result)
    except (OSError, pdfium.PdfiumError) as error:
        raise ManualReadError("MANUAL_PDF_READ_FAILED", f"Could not read {cache_path.name}: {error}") from error
    return {"manual_id": manual_id, "manual_number": manual["manual_number"], "revision": manual["revision"],
            "official_url": manual["official_url"], "cache_path": str(cache_path), "total_pages": total, "pages": pages}

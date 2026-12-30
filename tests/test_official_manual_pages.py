# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import json
import os
from pathlib import Path
import shutil
import struct

import pytest

from knowledge import official_manual_pages as reader


@pytest.fixture
def cache(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(reader.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
    path = tmp_path / "gxworks-agent" / "manuals"
    path.mkdir(parents=True)
    return path


@pytest.fixture
def cached_pdf(cache):
    import pypdfium2

    path = cache / "JY997D55401_AG.pdf"
    with pypdfium2.PdfDocument.new() as document:
        for _ in range(2):
            document.new_page(100, 200).close()
        document.save(path)
    return path


@pytest.mark.parametrize(("manual_id", "pages", "code"), [
    ("https://example.org/a.pdf", [1], "UNKNOWN_MANUAL_ID"),
    ("../manual.pdf", [1], "UNKNOWN_MANUAL_ID"),
    ("fx5_application_ag", list(range(1, 8)), "INVALID_PDF_PAGES"),
    ("fx5_application_ag", [], "INVALID_PDF_PAGES"),
    ("fx5_application_ag", [True], "INVALID_PDF_PAGES"),
])
def test_rejects_invalid_request(manual_id, pages, code):
    with pytest.raises(reader.ManualReadError) as error:
        reader.read_official_manual_pages(manual_id, pages)
    assert error.value.code == code


@pytest.mark.parametrize("page", [0, -1, 3])
def test_page_bounds_include_total(cached_pdf, page):
    with pytest.raises(reader.ManualReadError) as error:
        reader.read_official_manual_pages("fx5_application_ag", [page], download_if_missing=False)
    assert error.value.code == "PDF_PAGE_OUT_OF_RANGE"
    assert error.value.details == {"total_pages": 2}


def test_mcp_reader_without_project(tmp_path, cached_pdf):
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    session = EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state")
    try:
        adapter = LocalMCPToolAdapter(session)
        result = adapter.call_tool("read_official_manual_pages", {
            "manual_id": "fx5_application_ag", "pdf_pages": [2, 1, 2],
            "render_images": True, "download_if_missing": False,
        }, "manual")
        envelope = result.structured_content or json.loads(result.content[0].text)
        assert not result.is_error, envelope
        data = envelope["data"]
        assert data["cache_path"] == str(cached_pdf)
        assert data["total_pages"] == 2
        assert [page["pdf_page"] for page in data["pages"]] == [1, 2]
        assert data["read_pages"] == [1, 2] and "verified_rules" not in data
        for page in data["pages"]:
            assert page["text"] == ""
            png = Path(page["image_path"]).read_bytes()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            assert struct.unpack(">II", png[16:24]) == (150, 300)
        assert session.project_id is None
    finally:
        session.close()


def test_unwritable_primary_uses_temporary_cache(cache, cached_pdf, monkeypatch, tmp_path):
    blocked = tmp_path / "blocked"
    blocked.touch()
    monkeypatch.setenv("LOCALAPPDATA", str(blocked))
    calls = []

    def download(url, destination):
        calls.append(url)
        assert destination.suffix == ".part"
        shutil.copyfile(cached_pdf, destination)

    monkeypatch.setattr(reader, "_download", download)
    result = reader.read_official_manual_pages("fx5_application_ag", [1])
    destination = tmp_path / "temp" / "gxworks-agent-manuals" / cached_pdf.name
    assert destination.is_file() and result["cache_path"] == str(destination)
    assert not list(destination.parent.glob("*.part"))
    assert reader.read_official_manual_pages("fx5_application_ag", [2], download_if_missing=False)["pages"][0]["pdf_page"] == 2
    assert calls == [result["official_url"]]


def test_bad_download_leaves_no_cache(cache, monkeypatch):
    monkeypatch.setattr(reader, "_download", lambda url, destination: destination.write_bytes(b"%PDF-corrupt"))
    with pytest.raises(reader.ManualReadError) as error:
        reader.read_official_manual_pages("fx5_application_ag", [1])
    assert error.value.code == "MANUAL_DOWNLOAD_FAILED"
    assert not list(cache.iterdir())


@pytest.mark.parametrize("url", [
    "http://dl.mitsubishielectric.com/dl/fa/document/manual/test.pdf",
    "https://dl.mitsubishielectric.com.evil.org/dl/fa/document/manual/test.pdf",
    "https://dl.mitsubishielectric.com/dl/fa/document/manual/../test.pdf",
    "https://dl.mitsubishielectric.com/dl/fa/document/manual/test.pdf?download=1",
])
def test_rejects_catalog_urls_outside_official_pdf_path(monkeypatch, url):
    monkeypatch.setattr(reader, "official_manual", lambda _: {"official_url": url})
    with pytest.raises(reader.ManualReadError) as error:
        reader.read_official_manual_pages("example", [1])
    assert error.value.code == "INVALID_MANUAL_URL"


@pytest.mark.parametrize(("manual_id", "name", "expectations"), [
    ("fx5_application_ag", "JY997D55401_AG.pdf", {62: ["Timer"], 843: ["SM410", "SM412"]}),
    ("fx5_programming_ab", "JY997D55801_AB.pdf", {411: ["BMOV"]}),
])
def test_real_official_pdf(cache, manual_id, name, expectations):
    manual_cache = os.environ.get("GXWORKS_TEST_OFFICIAL_MANUAL_CACHE")
    if not manual_cache:
        pytest.skip("Set GXWORKS_TEST_OFFICIAL_MANUAL_CACHE to a directory with the official PDFs.")
    shutil.copyfile(Path(manual_cache) / name, cache / name)
    response = reader.read_official_manual_pages(manual_id, list(expectations), render_images=True, download_if_missing=False)
    for page in response["pages"]:
        assert all(term in page["text"] for term in expectations[page["pdf_page"]])
        assert Path(page["image_path"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("key,number,version,suffix", [
    ("sh080782engo", "SH-080782ENG", "O", "sh080782engo.pdf"),
    ("jy997d34701m", "JY997D34701", "M", "jy997d34701m.pdf"),
    ("jy997d55401ag", "JY997D55401", "AG", "jy997d55401ag.pdf"),
    ("sh080049t", "SH080049", "T", "/plc/sh080049/sh080049t.pdf"),
    ("sh080904chna", "SH080904CHN", "A", "/plc/sh080904chn/sh080904chna.pdf"),
    ("ib0300202f", "IB0300202", "F", "/ssc/ib0300202/ib0300202f.pdf"),
    ("sh082625engh", "SH082625ENG", "H", "/plcf/sh082625eng/sh082625engh.pdf"),
    ("t090009", "T09-0009", "2002-05", "/plc/t09-0009/t090009.pdf"),
    ("plcd454", "PLC-D-454", "2003-05", "/plc/plc-d-454/plcd454.pdf"),
    ("fam_a_0025a", "FAM-A-0025-A", "A", "/plc_fx/fam-a-0025/fama0025a.pdf"),
    ("fx3_programming_zh_p", "JY997D19401", "P", "WFPSourceManualModel&id=800"),
])
def test_resolve_cited_manual_by_registered_id(key, number, version, suffix):
    item = reader._registered_publication(key)
    assert (item['manual_number'], item['revision']) == (number, version)
    assert item['official_url'].endswith(suffix)
    assert bool(item.get('cache_only')) == (key == "fx3_programming_zh_p")


def test_cited_revisions_cannot_follow_an_alias_upgrade_or_other_bulletin(monkeypatch):
    from knowledge.cited_publications import cited_publication

    assert not cited_publication('sh080782engo', {
        'structured_fundamentals_o': dict(manual_number='SH080782ENG', revision='P')})
    for key in ('sh080010c_zh', 'plcd455', 'ib0300202'):
        with pytest.raises(reader.ManualReadError) as error:
            reader._registered_publication(key)
        assert error.value.code == 'UNKNOWN_MANUAL_ID'
    other = reader._registered_publication('plcd454')
    monkeypatch.setattr(reader, 'official_manual', lambda _: other)
    with pytest.raises(reader.ManualReadError) as error:
        reader._registered_publication('t090009')
    assert error.value.code == 'INVALID_MANUAL_URL'

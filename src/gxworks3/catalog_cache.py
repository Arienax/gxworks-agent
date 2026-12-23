# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Persist the menus reported by one GX Works3 installation."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile

from filelock import FileLock, Timeout

from shared.paths import local_data_dir
from gx3.fbd_catalog import fbd_capability, fbd_forms

from .finder import GxWorks3Installation

def fbd_catalog_capability(cpu: str, version: str | None = None) -> dict:
    """Explain whether the exact target has a writer-compatible FBD catalog."""
    return fbd_capability(cpu, version)


def fbd_block_catalog(cpu: str, version: str | None = None) -> dict:
    """Project the worksheet writer's CPU-specific FBD pins and numeric overloads."""
    result = fbd_forms(cpu, version)
    for form in result.values():
        for key in ("inputs", "outputs"):
            form[key] = [dict(name=name, type=dtype) for name, dtype in form[key]]
        variants = form.pop("input_variants")
        if variants:
            largest = max(variants, key=int)
            remaining = variants[largest][len(form["inputs"]):]
            form["input_variants"] = dict(counts=[int(count) for count in variants],
                                          additional_inputs=[dict(name=name, type=dtype) for name, dtype in remaining])
        form["en_eno"] = any(pin["name"] == "EN" for pin in form["inputs"])
        form["source"] = "gx_works3_native_fbd"
    return result


@dataclass(frozen=True)
class NativeMenuItem:
    id: int
    name: str

    def __post_init__(self) -> None:
        if type(self.id) is not int or not 0 <= self.id <= 0xFFFFFFFF:
            raise ValueError("Invalid native menu ID")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Invalid native menu name")


@dataclass(frozen=True)
class NativeCpu(NativeMenuItem):
    series_id: int


@dataclass(frozen=True)
class NativeCatalog:
    series: tuple[NativeMenuItem, ...]
    cpus: tuple[NativeCpu, ...]
    languages: dict[int, tuple[NativeMenuItem, ...]]
    milliseconds: float
    cache_hit: bool = False

    def __post_init__(self) -> None:
        series_ids = {item.id for item in self.series}
        cpu_keys = {(item.series_id, item.id) for item in self.cpus}
        if (not series_ids or len(series_ids) != len(self.series) or not cpu_keys
                or len(cpu_keys) != len(self.cpus) or not {series for series, _ in cpu_keys} <= series_ids
                or not self.languages.keys() <= {item.id for item in self.cpus}):
            raise ValueError("Invalid GX Works3 catalog")


class CatalogCache:
    def __init__(self, installation: GxWorks3Installation, directory: Path | None = None):
        self.key = (
            installation.executable_version, installation.call_dll_version,
            os.path.normcase(str(installation.root.resolve())),
        )
        fingerprint = hashlib.sha256(json.dumps(self.key).encode("utf-8")).hexdigest()
        root = directory if directory is not None else local_data_dir() / "gxworks3-adapter" / "catalog"
        self.path = root / (fingerprint + ".json")

    @contextmanager
    def locked(self, timeout: float):
        lock = FileLock(str(self.path.with_suffix(".lock")), timeout=timeout)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            lock.acquire()
        except Timeout:
            raise
        except OSError:
            # Native discovery can still run when settings cannot be written.
            yield
        else:
            try:
                yield
            finally:
                lock.release()

    def load(self) -> NativeCatalog | None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if payload["schema"] != 1 or tuple(payload["installation"]) != self.key:
                return None
            catalog = payload["catalog"]
            return NativeCatalog(
                tuple(NativeMenuItem(**item) for item in catalog["series"]),
                tuple(NativeCpu(**item) for item in catalog["cpus"]),
                {int(key): tuple(NativeMenuItem(**item) for item in items)
                 for key, items in catalog["languages"].items()},
                float(catalog["milliseconds"]), cache_hit=True,
            )
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            return None

    def store(self, catalog: NativeCatalog) -> None:
        payload = {"schema": 1, "installation": self.key, "catalog": asdict(catalog)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.path.parent, suffix=".tmp", delete=False,
        ) as file:
            staged = Path(file.name)
            try:
                json.dump(payload, file, ensure_ascii=False, indent=2)
                file.close()
                staged.replace(self.path)
            finally:
                staged.unlink(missing_ok=True)

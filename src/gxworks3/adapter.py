# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""File-based control of isolated x86 GX Works3 workers."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import math
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Literal
from xml.etree import ElementTree

from plc.target_identity import (
    PLATFORM_GXWORKS3, gx3_native_menu_alias, gx3_target_identity, is_parameter_only, target_platform,
)
from shared.paths import bundled_executable, cached_executable

from .catalog_cache import CatalogCache, NativeCatalog, NativeCpu, NativeMenuItem
from .finder import GxWorks3Installation, find_gxworks3


_PROTOCOL = 1
_EXECUTABLE = "PlcAi.GxWorks3Adapter.exe"
_LANGUAGE_IDS = {"ladder": 1, "st": 2, "sfc": 3, "fbd": 4, "unspecified": 0xFFFFFFFF}
_DEVICE = re.compile(r"[A-Za-z]{1,6}[0-9A-Fa-f]{1,8}", re.ASCII)
_COMMENT_DEVICE = re.compile(r"[A-Z]{1,6}[0-9A-F]{1,8}(?:\.[0-9A-F])?", re.ASCII)
_XML_INVALID_CHAR = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_CANCEL_GRACE = 3
_PARTIAL_XML = 0x1901
_ALREADY_SIMULATING = 0x1026
DEFAULT_TIMEOUT = 90.0
PathArg = str | os.PathLike[str]
Status = Literal["passed", "failed", "skipped", "unsupported"]


class GxWorks3Error(RuntimeError):
    def __init__(self, code: str, message: str, worker: WorkerReceipt | None = None):
        super().__init__(message)
        self.code = code
        self.worker = worker


@dataclass(frozen=True)
class CallReceipt:
    method: str
    milliseconds: float
    hresult: int
    return_code: int | None
    data: dict[str, Any]

    def succeeded(self, *codes: int) -> bool:
        return self.hresult >= 0 and self.return_code in (codes or (0,))


@dataclass(frozen=True)
class WorkerReceipt:
    operation: str
    pid: int | None
    exit_code: int | None
    milliseconds: float
    code: str | None
    message: str | None
    calls: tuple[CallReceipt, ...] = ()

    def call(self, method: str, *, phase: str | None = None) -> CallReceipt | None:
        return next((call for call in self.calls if call.method == method
                     and (phase is None or call.data.get("phase") == phase)), None)


@dataclass(frozen=True)
class ProjectArtifact:
    bytes: int
    sha256: str
    path: Path | None


@dataclass(frozen=True)
class StageReceipt:
    status: Status
    code: str | None = None


@dataclass(frozen=True)
class SaveReceipt(StageReceipt):
    call: CallReceipt | None = None
    artifact: ProjectArtifact | None = None


@dataclass(frozen=True)
class DeviceCommentReceipt(StageReceipt):
    comments: dict[str, str | None] | None = None
    mismatches: tuple[str, ...] = ()
    worker: WorkerReceipt | None = None


@dataclass(frozen=True)
class CreateReceipt(StageReceipt):
    cpu: str = ""
    language: str = ""
    save: SaveReceipt = SaveReceipt("skipped")
    worker: WorkerReceipt | None = None
    diagnostics_directory: Path | None = None


@dataclass(frozen=True)
class CompileReceipt(StageReceipt):
    compiled_before: bool | None = None
    compiled_after: bool | None = None
    errors: int | None = None
    warnings: int | None = None
    check_warnings: int | None = None
    check_program: bool | None = None


@dataclass(frozen=True)
class CommentVisibilityReceipt:
    status: Literal["skipped", "verified", "mismatch", "unverified"] = "skipped"
    requested: int = 0
    read: int = 0
    matched: int = 0


@dataclass(frozen=True)
class ColdReopenReceipt(StageReceipt):
    compiled: bool | None = None
    cpu: str | None = None
    pous: tuple[str, ...] = ()
    worker: WorkerReceipt | None = None
    comment_visibility: CommentVisibilityReceipt = CommentVisibilityReceipt()


@dataclass(frozen=True)
class XmlReceipt(StageReceipt):
    call: CallReceipt | None = None
    bytes: int = 0
    root: str | None = None
    path: Path | None = None


@dataclass(frozen=True)
class XmlExportReceipts:
    compile: XmlReceipt
    cold_reopen: XmlReceipt


@dataclass(frozen=True)
class CompileAndReopenReceipt(StageReceipt):
    compile: CompileReceipt = CompileReceipt("skipped")
    save: SaveReceipt = SaveReceipt("skipped")
    cold_reopen: ColdReopenReceipt = ColdReopenReceipt("skipped")
    xml_export: XmlExportReceipts = XmlExportReceipts(XmlReceipt("skipped"), XmlReceipt("skipped"))
    worker: WorkerReceipt | None = None
    diagnostics_directory: Path | None = None


@dataclass(frozen=True)
class SimulationReceipt(StageReceipt):
    active: bool | None = None
    already_running: bool = False
    devices: tuple[str, ...] = ()
    values: tuple[int, ...] = ()
    stopped: bool = False


@dataclass(frozen=True)
class SimulatorReadReceipt(StageReceipt):
    simulation: SimulationReceipt = SimulationReceipt("skipped")
    worker: WorkerReceipt | None = None
    diagnostics_directory: Path | None = None


def _windows_path(path: PathArg) -> str:
    value = os.fspath(path)
    if not PureWindowsPath(value).is_absolute():
        value = str(Path(value).resolve())
    if not PureWindowsPath(value).is_absolute():
        raise GxWorks3Error("windows_path_required", "The worker requires an absolute Windows path.")
    return ntpath.normpath(value)


def _timeout_seconds(timeout: float) -> float:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive and finite")
    return timeout


def _worker_command(executable: Path, request: Path, result: Path) -> list[str]:
    return [str(executable), _windows_path(request), _windows_path(result)]


def _cancel(process: subprocess.Popen, marker: Path) -> None:
    try:
        marker.touch()
    except OSError:
        pass
    try:
        process.wait(timeout=_CANCEL_GRACE)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _result_records(result: Path, *, allow_partial: bool) -> list[dict[str, Any]]:
    if not result.is_file():
        return []
    with result.open("rb") as file:
        records = file.readlines()
    events = []
    for index, line in enumerate(records):
        if allow_partial and index == len(records) - 1 and not line.endswith(b"\n"):
            break
        record = json.loads(line)
        if not isinstance(record, dict) or not isinstance(record.get("method"), str):
            raise ValueError("Invalid worker receipt")
        events.append(record)
    return events


def _run_worker(
    executable: Path, installation: GxWorks3Installation, directory: Path,
    operation: str, timeout: float, **arguments: Any,
) -> WorkerReceipt:
    directory.mkdir(exist_ok=True)
    request = directory / "request.json"
    result = directory / "result.ndjson"
    payload = {"protocol": _PROTOCOL, "operation": operation,
               "installation": _windows_path(installation.root), **arguments}
    with request.open("x", encoding="utf-8") as file:
        json.dump(payload, file)
    start = time.monotonic()
    pid, exit_code = None, None
    code, message = None, None
    with (directory / "worker.log").open("wb") as log:
        try:
            with subprocess.Popen(
                _worker_command(executable, request, result), cwd=directory, stdin=subprocess.DEVNULL,
                stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process:
                pid = process.pid
                try:
                    exit_code = process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    _cancel(process, directory / "cancel")
                    exit_code = process.returncode
                    code, message = "timeout", f"{operation} exceeded {timeout:g} seconds."
                except BaseException:
                    _cancel(process, directory / "cancel")
                    raise
        except OSError as exc:
            code, message = "worker_launch_failed", str(exc)
    calls = []
    try:
        records = _result_records(result, allow_partial=code == "timeout")
        for record in records:
            if "hresult" in record:
                calls.append(CallReceipt(
                    record["method"], float(record["milliseconds"]), int(record["hresult"]),
                    int(record["return_code"]) if record["return_code"] is not None else None,
                    dict(record["data"] or {}),
                ))
        if code is None:
            terminal = records[-1] if records else {}
            data = terminal.get("data") or {}
            if terminal.get("method") != "worker_complete" or data.get("protocol") != _PROTOCOL:
                code, message = "incomplete_worker_result", "The worker did not finish its result file."
            elif data.get("status") == "error":
                code, message = str(data.get("code", "worker_error")), str(data.get("message", ""))
            elif exit_code != 0 or data.get("status") != "ok":
                code, message = "worker_failed", f"The worker exited with code {exit_code}."
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        if code is None:
            code, message = "invalid_worker_result", "The worker result file is malformed."
    return WorkerReceipt(operation, pid, exit_code, (time.monotonic() - start) * 1000, code, message, tuple(calls))


@contextmanager
def _workspace(keep: bool) -> Iterator[Path]:
    directory = Path(tempfile.mkdtemp(prefix="gxworks3-")).resolve()
    try:
        yield directory
    finally:
        if not keep:
            for attempt in range(5):
                try:
                    shutil.rmtree(directory)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.1)


def _source(path: PathArg) -> Path:
    source = Path(path).expanduser().resolve(strict=True)
    if source.suffix.casefold() != ".gx3" or not source.is_file():
        raise ValueError("Expected a GX Works3 .gx3 project file")
    return source


def _destination(path: PathArg) -> Path:
    output = Path(path).expanduser().absolute()
    if output.suffix.casefold() != ".gx3":
        raise ValueError("Project output must have a .gx3 extension")
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    return output


def publish_new_gx3(source: Path | bytes, destination: Path) -> None:
    """Publish complete bytes atomically, including when a destination appears concurrently."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as output_file:
        staged = Path(output_file.name)
        try:
            if isinstance(source, bytes):
                output_file.write(source)
            else:
                with source.open("rb") as input_file:
                    shutil.copyfileobj(input_file, output_file)
            output_file.close()
            if os.name == "nt":
                staged.rename(destination)
            else:
                os.link(staged, destination)
        finally:
            staged.unlink(missing_ok=True)


def _passed(call: CallReceipt | None, *codes: int) -> bool:
    return call is not None and call.succeeded(*codes)


def _flag(call: CallReceipt | None, field: str) -> bool | None:
    value = call.data.get(field) if _passed(call) else None
    return value if type(value) is bool else None


def _artifact(path: Path, *, keep: bool) -> ProjectArtifact | None:
    if not path.is_file():
        return None
    with path.open("rb") as file:
        size = os.fstat(file.fileno()).st_size
        return ProjectArtifact(size, hashlib.file_digest(file, "sha256").hexdigest(), path if keep else None) if size else None


def _save_receipt(worker: WorkerReceipt, method: str, path: Path, *, keep: bool) -> SaveReceipt:
    call = worker.call(method)
    if call is None:
        return SaveReceipt("skipped")
    artifact = _artifact(path, keep=keep) if _passed(call) else None
    return SaveReceipt("passed" if artifact else "failed", None if artifact else "save_failed", call, artifact)


def _comment_addresses(devices):
    addresses = tuple(device.upper() for device in devices)
    if (len(set(addresses)) != len(addresses)
            or any(not _COMMENT_DEVICE.fullmatch(device) for device in addresses)):
        raise GxWorks3Error("invalid_comments", "Use unique, unqualified GX Works3 device addresses.")
    return addresses


def _write_device_comment_xml(path, cpu, comments):
    addresses = _comment_addresses(comments)
    project = ElementTree.Element("project", xmlns="http://www.plcopen.org/xml/tc6_0201")
    ElementTree.SubElement(project, "fileHeader", companyName="MITSUBISHI ELECTRIC CORPORATION",
                           productName="GX Works3", productVersion="1.128J",
                           creationDateTime=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    header = ElementTree.SubElement(project, "contentHeader", name="Comments")
    coordinates = ElementTree.SubElement(header, "coordinateInfo")
    for language in ("fbd", "ld", "sfc"):
        ElementTree.SubElement(ElementTree.SubElement(coordinates, language), "scaling", x="1", y="1")
    types = ElementTree.SubElement(project, "types")
    ElementTree.SubElement(types, "dataTypes")
    ElementTree.SubElement(types, "pous")
    instances = ElementTree.SubElement(project, "instances")
    ElementTree.SubElement(instances, "configurations")
    metadata = ElementTree.SubElement(project, "addData")
    prefix = "http://www.mitsubishielectric.com/xml/"
    target = ElementTree.SubElement(metadata, "data", name=prefix + "projectPlcType", handleUnknown="implementation")
    ElementTree.SubElement(target, "projectPlcType", name=cpu)
    lists = ElementTree.SubElement(metadata, "data", name=prefix + "projectDeviceCommentLists",
                                  handleUnknown="implementation")
    table = ElementTree.SubElement(ElementTree.SubElement(lists, "projectDeviceCommentLists"),
                                  "deviceCommentList", name="COMMENT", isCommon="true")
    # This worker creates projects with the English display column (CmtNo 6).
    # PLCopen numbers that column as 7. It accepts Unicode text in that column.
    for device, value in zip(addresses, comments.values()):
        if not isinstance(value, str) or not value.strip() or _XML_INVALID_CHAR.search(value):
            raise GxWorks3Error("invalid_comments", f"Invalid native comment text for {device}.")
        row = ElementTree.SubElement(table, "device", name=device)
        cell = ElementTree.SubElement(row, "comment", number="7")
        ElementTree.SubElement(cell, "html", {"xml:space": "preserve", "xmlns": "http://www.w3.org/1999/xhtml"}).text = value
    path.parent.mkdir(exist_ok=True)
    ElementTree.ElementTree(project).write(path, encoding="utf-16", xml_declaration=True)


def _compile_receipt(worker: WorkerReceipt) -> CompileReceipt:
    before = _flag(worker.call("IsProjectCompiled", phase="open"), "compiled")
    after = _flag(worker.call("IsProjectCompiled", phase="after_rebuild"), "compiled")
    rebuild = worker.call("RebuildProject")
    if rebuild is None:
        return CompileReceipt("skipped", compiled_before=before)
    data = rebuild.data
    check = data.get("check_program")
    enabled = bool(check) if type(check) in (int, bool) and check in (0, 1) else None
    ok = rebuild.succeeded() and before is not None and after is True and data.get("errors") == 0
    return CompileReceipt("passed" if ok else "failed", None if ok else "compile_failed",
                          before, after, data.get("errors"), data.get("warnings"), data.get("checkWarnings"), enabled)


def _describe(worker: WorkerReceipt) -> tuple[str | None, tuple[str, ...]]:
    cpu = worker.call("GetPlcTypeString")
    pous = worker.call("GetPOUNames")
    name = cpu.data.get("name") if _passed(cpu) else None
    names = pous.data.get("names") if _passed(pous) else None
    if (not isinstance(names, list) or not all(isinstance(item, str) and item.strip() for item in names)
            or pous.data.get("count") != len(names)):
        names = []
    return name.strip() if isinstance(name, str) and name.strip() else None, tuple(names)


def _readback_comments(worker: WorkerReceipt):
    return {call.data["device"]: call.data.get("text") for call in worker.calls
            if call.method == "GetLabelDeviceComment" and call.succeeded()}


def _cold_receipt(warm: WorkerReceipt, cold: WorkerReceipt, expected_comments: Mapping[str, str]) -> ColdReopenReceipt:
    compiled = _flag(cold.call("IsProjectCompiled", phase="open"), "compiled")
    cpu, pous = _describe(cold)
    expected_cpu, expected_pous = _describe(warm)
    ok = (
        cold.code is None and _passed(cold.call("OpenProject")) and _passed(cold.call("CloseProject"))
        and compiled is True and cpu is not None and expected_cpu is not None
        and cpu.casefold() == expected_cpu.casefold() and bool(pous) and sorted(pous) == sorted(expected_pous)
    )
    visibility = CommentVisibilityReceipt()
    if expected_comments:
        comments = _readback_comments(cold)
        read = sum(device in comments for device in expected_comments)
        matched = sum(comments.get(device) == text for device, text in expected_comments.items())
        status = ("mismatch" if matched < read else "unverified" if not ok or read < len(expected_comments)
                  else "verified")
        visibility = CommentVisibilityReceipt(status, len(expected_comments), read, matched)
    return ColdReopenReceipt("passed" if ok else "failed", None if ok else cold.code or "cold_verification_failed",
                             compiled, cpu, pous, cold, visibility)


class _ExportTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ElementTree.ParseError("DOCTYPE is not allowed in project exports")


def _xml_receipt(worker: WorkerReceipt, path: Path, *, keep: bool) -> XmlReceipt:
    call = worker.call("ExportProjectXml")
    if call is None:
        return XmlReceipt("skipped")
    size = path.stat().st_size if path.is_file() else 0
    if _passed(call, 0, _PARTIAL_XML) and size:
        try:
            parser = ElementTree.XMLParser(target=_ExportTreeBuilder())
            root = ElementTree.parse(path, parser=parser).getroot().tag
        except (ElementTree.ParseError, OSError):
            pass
        else:
            return XmlReceipt("passed", call=call, bytes=size, root=root, path=path if keep else None)
    return XmlReceipt("failed", "invalid_xml_export", call, size, path=path if size and keep else None)


def _menu_items(worker: WorkerReceipt, method: str, key: int | None = None) -> tuple[NativeMenuItem, ...]:
    matches = [call for call in worker.calls if call.method == method and call.data.get("key") == key]
    if len(matches) == 1 and matches[0].succeeded():
        data = matches[0].data
        try:
            items = tuple(NativeMenuItem(**row) for row in data["items"])
            if data["count"] == len(items) == len({item.id for item in items}):
                return items
        except (KeyError, TypeError, ValueError):
            pass
    raise GxWorks3Error("invalid_catalog", f"Invalid {method} result for {key}.", worker)


def _native_cpu(catalog: NativeCatalog, cpu: str) -> NativeCpu:
    alias = gx3_native_menu_alias(cpu)
    if alias:
        matches = [row for row in catalog.cpus
                   if (row.name.upper(), row.series_id, row.id) == alias]
    else:
        matches = [row for row in catalog.cpus if gx3_target_identity(row.name) == gx3_target_identity(cpu)]
    if len(matches) != 1:
        raise GxWorks3Error("native_cpu_unavailable", f"No unique GX Works3 menu item for {cpu}.")
    return matches[0]


def simulator_device_plan(cpu, devices):
    """Map the verified Simulator3 address families to native word requests."""
    from gx3.devices import format_device
    from plc.validation import parse_device_reference

    if cpu not in {"FX5U", "R04CPU"}:
        raise GxWorks3Error("unsupported_simulator_cpu", "Simulator3 sampling is verified for FX5U and R04CPU.")
    if not isinstance(devices, Sequence) or isinstance(devices, (str, bytes)) or not 1 <= len(devices) <= 64:
        raise GxWorks3Error("invalid_devices", "Provide 1 to 64 Simulator3 device addresses.")
    plan = {}
    for device in devices:
        parsed = parse_device_reference(device, cpu) if isinstance(device, str) and _DEVICE.fullmatch(device) else None
        if not parsed or parsed["prefix"] not in {"D", "M", "Y", "SM"}:
            raise GxWorks3Error("invalid_devices", f"Use an in-range D, M, Y or SM address for {cpu}.")
        prefix, number = parsed["prefix"], parsed["number"]
        address = format_device(cpu, prefix, number)
        if address in plan:
            raise GxWorks3Error("invalid_devices", "Simulator3 addresses must be unique after normalization.")
        if prefix == "D":
            plan[address] = (address, None)
        else:
            start, bit = divmod(number, 16)
            plan[address] = ("K4" + format_device(cpu, prefix, start * 16), bit)
    return plan


def _simulation_receipt(worker: WorkerReceipt, devices: tuple[str, ...]) -> SimulationReceipt:
    opened = _passed(worker.call("OpenProject"))
    start = worker.call("StartSimulator")
    active = _flag(worker.call("IsSimulation"), "active")
    sample = worker.call("ReadDeviceRandom")
    stopped = _passed(worker.call("StopSimulator"))
    raw = sample.data.get("values") if _passed(sample) else None
    values = ()
    if (isinstance(raw, list) and len(raw) == len(devices) and sample.data.get("devices") == list(devices)
            and all(type(value) is int and 0 <= value <= 0xFFFF for value in raw)):
        values = tuple(raw)
    ok = (worker.code is None and opened and _passed(start)
          and active is True and bool(values) and stopped and _passed(worker.call("CloseProject")))
    return SimulationReceipt(
        "passed" if ok else "failed", None if ok else worker.code or "simulation_failed", active,
        _passed(start, _ALREADY_SIMULATING), devices, values, stopped,
    )


class GxWorks3Adapter:
    """Resolve native dependencies lazily for each operation. Timeout applies per worker."""

    def __init__(
        self, *, executable: PathArg | None = None, installation: GxWorks3Installation | None = None,
        cache_directory: PathArg | None = None,
    ):
        self.executable = Path(executable) if executable is not None else None
        self.installation = installation
        self.cache_directory = Path(cache_directory) if cache_directory is not None else None

    def _installation(self) -> GxWorks3Installation:
        installation = self.installation or find_gxworks3()
        if installation is None:
            raise GxWorks3Error("installation_unavailable", "GX Works3 and its versioned GXW3Call.dll were not found.")
        return installation

    def _executable(self) -> Path:
        configured = os.environ.get("GXWORKS3_ADAPTER_EXE")
        executable = (
            self.executable or (Path(configured) if configured else None)
            or bundled_executable("gxworks3-adapter", _EXECUTABLE)
            or cached_executable(f"gxworks3-adapter/v{_PROTOCOL}", _EXECUTABLE)
        ).expanduser().resolve()
        if not executable.is_file():
            raise GxWorks3Error("adapter_unavailable", f"GX Works3 x86 adapter not found at {executable}.")
        return executable

    def _run(
        self, installation: GxWorks3Installation, directory: Path,
        operation: str, timeout: float, **arguments: Any,
    ) -> WorkerReceipt:
        return _run_worker(self._executable(), installation, directory, operation, timeout, **arguments)

    def _catalog_worker(
        self, installation: GxWorks3Installation, timeout: float, *, include_cpus: bool, language_cpus: Sequence[int],
    ) -> WorkerReceipt:
        with _workspace(False) as directory:
            worker = self._run(installation, directory / "catalog", "catalog", timeout,
                               include_cpus=include_cpus, language_cpus=language_cpus)
        if worker.code:
            raise GxWorks3Error(worker.code, worker.message or worker.code, worker)
        return worker

    def _catalog(
        self, installation: GxWorks3Installation, refresh: bool, language_cpus: Sequence[int], timeout: float,
    ) -> NativeCatalog:
        if any(type(cpu) is not int or not 0 <= cpu <= 0xFFFFFFFF for cpu in language_cpus):
            raise ValueError("Language queries require native unsigned CPU IDs")
        cache = CatalogCache(installation, self.cache_directory)
        with cache.locked(timeout):
            previous = cache.load()
            catalog = None if refresh else previous
            if catalog is None:
                worker = self._catalog_worker(installation, timeout, include_cpus=True, language_cpus=())
                series = _menu_items(worker, "GetPlcSeriesList")
                cpus = tuple(
                    NativeCpu(item.id, item.name, family.id)
                    for family in series for item in _menu_items(worker, "GetPlcTypeList", family.id)
                )
                try:
                    catalog = NativeCatalog(series, cpus, {}, worker.milliseconds)
                except ValueError as exc:
                    raise GxWorks3Error("invalid_catalog", str(exc), worker) from exc
            native_ids = {row.id for row in catalog.cpus}
            requested = set(language_cpus)
            if not requested <= native_ids:
                raise ValueError("Language query names a CPU outside this native catalog")
            if refresh and previous is not None:
                requested.update(previous.languages.keys() & native_ids)
            missing = sorted(requested - catalog.languages.keys())
            if missing:
                worker = self._catalog_worker(installation, timeout, include_cpus=False, language_cpus=missing)
                options = {cpu: _menu_items(worker, "GetLanguageTypeList", cpu) for cpu in missing}
                catalog = replace(catalog, languages={**catalog.languages, **options},
                                  milliseconds=catalog.milliseconds + worker.milliseconds, cache_hit=False)
            if not catalog.cache_hit:
                try:
                    cache.store(catalog)
                except OSError:
                    pass
            return catalog

    def fetch_native_catalog(
        self, refresh: bool = False, *, language_cpus: Sequence[int] = (), timeout: float = DEFAULT_TIMEOUT,
    ) -> NativeCatalog:
        """Get all native CPU menus and the language menus requested by CPU ID."""
        return self._catalog(self._installation(), refresh, language_cpus, _timeout_seconds(timeout))

    def create_gx3_project(
        self, plc_model: str, language: str, output_path: PathArg, *,
        device_comments: Mapping[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT,
        keep_diagnostics: bool = False,
    ) -> CreateReceipt:
        language = language.strip().lower()
        identity = gx3_target_identity(plc_model)
        if target_platform(plc_model) != PLATFORM_GXWORKS3 or identity is None:
            return CreateReceipt("unsupported", "requires_gxworks3", plc_model, language)
        cpu = identity[1]
        if is_parameter_only(cpu):
            return CreateReceipt("unsupported", "parameter_only_target", cpu, language)
        if language == "sfc":
            return CreateReceipt("unsupported", "unsupported_headless_sfc", cpu, language)
        if language not in _LANGUAGE_IDS:
            raise ValueError(f"Unknown GX Works3 language {language!r}")
        if cpu in {"MX-R", "MX-F"}:
            return CreateReceipt("unsupported", "concrete_cpu_required", cpu, language)

        timeout = _timeout_seconds(timeout)
        output = _destination(output_path)
        installation = self._installation()
        catalog = self._catalog(installation, False, (), timeout)
        native = _native_cpu(catalog, cpu)
        catalog = self._catalog(installation, False, (native.id,), timeout)
        language_id = _LANGUAGE_IDS[language]
        if language_id not in {entry.id for entry in catalog.languages[native.id]}:
            return CreateReceipt("unsupported", "language_unavailable_for_cpu", cpu, language)

        with _workspace(keep_diagnostics) as directory:
            project = directory / "create" / output.name
            arguments = {}
            if device_comments:
                xml = project.with_name("comments.xml")
                _write_device_comment_xml(xml, cpu, device_comments)
                arguments["comment_import_path"] = _windows_path(xml)
            worker = self._run(
                installation, project.parent, "create", timeout, project_path=_windows_path(project),
                series=native.series_id, cpu=native.id, language=language_id, **arguments,
            )
            save = _save_receipt(worker, "SaveProject", project, keep=keep_diagnostics)
            ok = (worker.code is None and _passed(worker.call("CreateNewProject"))
                  and save.artifact is not None and _passed(worker.call("CloseProject")))
            if ok:
                publish_new_gx3(project, output)
                save = replace(save, artifact=replace(save.artifact, path=output))
            return CreateReceipt("passed" if ok else "failed", None if ok else worker.code or "create_failed",
                                 cpu, language, save, worker, directory if keep_diagnostics else None)

    def import_device_comments(
        self, source_path: PathArg, output_path: PathArg, *, plc_model: str,
        device_comments: Mapping[str, str], timeout: float = DEFAULT_TIMEOUT,
    ) -> SaveReceipt:
        """Import global device comments into an isolated copy and publish the native save."""
        identity = gx3_target_identity(plc_model)
        if identity is None or not device_comments:
            raise GxWorks3Error("invalid_comments", "Provide a GX Works3 CPU and at least one comment to import.")
        timeout = _timeout_seconds(timeout)
        source, output = _source(source_path), _destination(output_path)
        installation = self._installation()
        with _workspace(False) as directory:
            project = directory / "import" / "project.gx3"
            xml = project.with_name("comments.xml")
            _write_device_comment_xml(xml, identity[1], device_comments)
            shutil.copyfile(source, project)
            worker = self._run(installation, project.parent, "import_device_comments", timeout,
                               project_path=_windows_path(project), comment_import_path=_windows_path(xml))
            save = _save_receipt(worker, "SaveProject", project, keep=False)
            if worker.code is not None or not _passed(worker.call("CloseProject")) or save.artifact is None:
                raise GxWorks3Error(worker.code or "comment_import_failed",
                                    worker.message or "GX Works3 did not save and close the comments project.", worker)
            publish_new_gx3(project, output)
            return replace(save, artifact=replace(save.artifact, path=output))

    def import_project_declarations(
        self, source_path: PathArg, output_path: PathArg, *, plc_model: str,
        structs=(), global_labels=(), local_labels=(), new_pous=(), timeout: float = DEFAULT_TIMEOUT,
    ) -> SaveReceipt:
        """Merge declarations and add ST POUs via an isolated GX Works3 XML import."""
        from .project_xml import declaration_import_xml

        identity = gx3_target_identity(plc_model)
        if identity is None or identity[1] not in {"FX5U", "R04CPU"}:
            raise GxWorks3Error("unsupported_declaration_cpu", "Declaration imports support FX5U and R04CPU.")
        if not any((structs, global_labels, local_labels, new_pous)):
            raise GxWorks3Error("invalid_declarations", "Provide at least one declaration or new ST POU.")
        timeout = _timeout_seconds(timeout)
        source, output = _source(source_path), _destination(output_path)
        installation = self._installation()
        if installation.executable_version != "1.128.0.1":
            raise GxWorks3Error("unsupported_declaration_version", "Declaration imports are verified on GX Works3 1.128.0.1.")
        with _workspace(False) as directory:
            exported, imported = directory / "export", directory / "import"
            exported.mkdir()
            imported.mkdir()
            export_copy, project = exported / "input.gx3", imported / "input.gx3"
            shutil.copyfile(source, export_copy)
            shutil.copyfile(export_copy, project)
            current, change = exported / "project.xml", imported / "declarations.xml"
            readback = self._run(installation, exported, "inspect_cold", timeout,
                                 project_path=_windows_path(export_copy), xml_path=_windows_path(current))
            actual, _ = _describe(readback)
            if (readback.code is not None or gx3_target_identity(actual) != identity
                    or not _passed(readback.call("CloseProject"))
                    or _xml_receipt(readback, current, keep=False).status != "passed"):
                raise GxWorks3Error("declaration_export_failed",
                                    "Could not export the current declarations for this CPU.", readback)
            try:
                root = ElementTree.parse(current, parser=ElementTree.XMLParser(target=_ExportTreeBuilder())).getroot()
                payload = declaration_import_xml(root, identity[1], structs=structs, global_labels=global_labels,
                                                 local_labels=local_labels, new_pous=new_pous)
            except (ValueError, KeyError, TypeError) as error:
                raise GxWorks3Error("invalid_declarations", str(error)) from error
            change.write_bytes(payload)
            worker = self._run(installation, imported, "import_project_declarations", timeout,
                               project_path=_windows_path(project), declaration_import_path=_windows_path(change))
            save = _save_receipt(worker, "SaveProject", project, keep=False)
            if (worker.code or not _passed(worker.call("ImportProjectXml")) or not _passed(worker.call("CloseProject"))
                    or save.artifact is None):
                call = worker.call("ImportProjectXml")
                message = worker.message or "GX Works3 did not save and close the declaration import."
                if call is not None:
                    message += f" GX Works3 return code={call.return_code}, import errors={call.data.get('errors')}."
                raise GxWorks3Error(worker.code or "declaration_import_failed", message, worker)
            publish_new_gx3(project, output)
            return replace(save, artifact=replace(save.artifact, path=output))

    def add_pou(self, source_path: PathArg, output_path: PathArg, *, plc_model: str,
                name: str, pou_type: str, st_text: str, language: str = "st",
                local_labels=(), return_type=None, timeout: float = DEFAULT_TIMEOUT) -> SaveReceipt:
        """Add one verified ST POU; programs are scheduled in MAIN."""
        spec = dict(name=name, pou_type=pou_type, language=language, st_text=st_text, local_labels=local_labels)
        if return_type is not None:
            spec["return_type"] = return_type
        return self.import_project_declarations(source_path, output_path, plc_model=plc_model,
                                                new_pous=(spec,), timeout=timeout)

    def verify_device_comments(
        self, source_path: PathArg, expected: Mapping[str, str | None], *, context: str = "MAIN",
        timeout: float = DEFAULT_TIMEOUT,
    ) -> DeviceCommentReceipt:
        """Open a saved copy in a fresh worker and compare native device-comment lookups."""
        addresses = _comment_addresses(expected)
        if not context.strip() or len(context) > 256 or not 1 <= len(addresses) <= 512:
            raise GxWorks3Error("invalid_comments", "Provide a program context and 1 to 512 device comments.")
        timeout = _timeout_seconds(timeout)
        source = _source(source_path)
        installation = self._installation()
        with _workspace(False) as directory:
            project = directory / "verify" / "project.gx3"
            project.parent.mkdir()
            shutil.copyfile(source, project)
            worker = self._run(installation, project.parent, "verify_device_comments", timeout,
                               project_path=_windows_path(project), devices=addresses, comment_context=context)
        comments = _readback_comments(worker)
        mismatches = tuple(address for address, value in zip(addresses, expected.values())
                           if address not in comments or comments[address] != value)
        lifecycle_ok = _passed(worker.call("OpenProject")) and _passed(worker.call("CloseProject"))
        code = worker.code or ("comment_verification_failed" if mismatches or not lifecycle_ok else None)
        return DeviceCommentReceipt("failed" if code else "passed", code, comments, mismatches, worker)

    def compile_and_reopen_gx3(
        self, source_path: PathArg, *, save_output_path: PathArg | None = None, export_xml: bool = False,
        timeout: float = DEFAULT_TIMEOUT, keep_diagnostics: bool = False, check_program: bool = True,
        expected_comments: Mapping[str, str] | None = None, comment_context: str = "MAIN",
    ) -> CompileAndReopenReceipt:
        """Rebuild a copy and check the saved project's CPU, POU names and compiled state in a fresh worker."""
        timeout = _timeout_seconds(timeout)
        expected_comments = {device.upper(): text for device, text in (expected_comments or {}).items()
                             if _COMMENT_DEVICE.fullmatch(device.upper())}
        if expected_comments and (len(expected_comments) > 512 or not comment_context.strip() or len(comment_context) > 256):
            raise GxWorks3Error("invalid_comments", "Provide a program context and up to 512 device comments.")
        source = _source(source_path)
        output = _destination(save_output_path) if save_output_path is not None else None
        installation = self._installation()
        with _workspace(keep_diagnostics) as directory:
            project = directory / "compile" / "input.gx3"
            saved, warm_xml = project.with_name("compiled.gx3"), project.with_name("compiled.xml")
            project.parent.mkdir()
            shutil.copyfile(source, project)
            warm = self._run(
                installation, project.parent, "compile_and_verify", timeout, project_path=_windows_path(project),
                save_path=_windows_path(saved), xml_path=_windows_path(warm_xml) if export_xml else None,
                check_program=check_program,
            )
            compile_result = _compile_receipt(warm)
            save = _save_receipt(warm, "SaveAsProject", saved, keep=keep_diagnostics)
            warm_export = _xml_receipt(warm, warm_xml, keep=keep_diagnostics) if export_xml else XmlReceipt("skipped")
            cold_export = XmlReceipt("skipped")
            cold_result = ColdReopenReceipt("skipped")
            if (warm.code is None and compile_result.status == "passed"
                    and save.artifact is not None and _passed(warm.call("CloseProject"))):
                cold_project = directory / "cold" / "compiled.gx3"
                cold_xml = cold_project.with_suffix(".xml")
                cold_project.parent.mkdir()
                shutil.copyfile(saved, cold_project)
                cold = self._run(
                    installation, cold_project.parent, "inspect_cold", timeout,
                    project_path=_windows_path(cold_project), xml_path=_windows_path(cold_xml) if export_xml else None,
                    devices=list(expected_comments) or None, comment_context=comment_context if expected_comments else None,
                )
                cold_result = _cold_receipt(warm, cold, expected_comments)
                if export_xml:
                    cold_export = _xml_receipt(cold, cold_xml, keep=keep_diagnostics)
                if cold_result.status == "passed" and output is not None:
                    publish_new_gx3(saved, output)
                    save = replace(save, artifact=replace(save.artifact, path=output))
            code = warm.code or compile_result.code or save.code or cold_result.code
            if code is None and cold_result.status != "passed":
                code = "cold_verification_skipped"
            if export_xml and code is None and (warm_export.status != "passed" or cold_export.status != "passed"):
                code = "xml_export_failed"
            return CompileAndReopenReceipt(
                "failed" if code else "passed", code, compile_result, save, cold_result,
                XmlExportReceipts(warm_export, cold_export), warm, directory if keep_diagnostics else None,
            )

    def read_simulator3_devices(
        self, source_path: PathArg | bytes, devices: Sequence[str], *, plc_model: str | None = None,
        timeout: float = DEFAULT_TIMEOUT, keep_diagnostics: bool = False,
    ) -> SimulatorReadReceipt:
        """Sample a compiled copy. With a CPU, return D words and individual M/Y/SM bits."""
        plan = simulator_device_plan(plc_model, devices) if plc_model is not None else None
        if plan is None:
            if isinstance(devices, (str, bytes)) or not 1 <= len(devices) <= 512:
                raise ValueError("Expected 1 to 512 unqualified simulator device addresses")
            if any(not isinstance(device, str) or _DEVICE.fullmatch(device) is None for device in devices):
                raise ValueError("Simulator device addresses must be unqualified, for example D10")
            addresses = tuple(device.upper() for device in devices)
        else:
            addresses = tuple(dict.fromkeys(address for address, _ in plan.values()))
        timeout = _timeout_seconds(timeout)
        source = source_path if isinstance(source_path, bytes) else _source(source_path)
        installation = self._installation()
        with _workspace(keep_diagnostics) as directory:
            project = directory / "simulation" / "input.gx3"
            project.parent.mkdir()
            if isinstance(source, bytes):
                project.write_bytes(source)
            else:
                shutil.copyfile(source, project)
            worker = self._run(installation, project.parent, "simulate_read", timeout,
                               project_path=_windows_path(project), devices=addresses,
                               expected_cpu={"R04CPU": "R04"}.get(plc_model, plc_model))
            simulation = _simulation_receipt(worker, addresses)
            if plan is not None:
                words = dict(zip(addresses, simulation.values))
                values = tuple(words[address] if bit is None else (words[address] >> bit) & 1
                               for address, bit in plan.values()) if simulation.status == "passed" else ()
                simulation = replace(simulation, devices=tuple(plan), values=values)
            return SimulatorReadReceipt(simulation.status, simulation.code, simulation, worker,
                                        directory if keep_diagnostics else None)


def fetch_native_catalog(
    refresh: bool = False, *, language_cpus: Sequence[int] = (), timeout: float = DEFAULT_TIMEOUT,
) -> NativeCatalog:
    return GxWorks3Adapter().fetch_native_catalog(refresh, language_cpus=language_cpus, timeout=timeout)


def create_gx3_project(
    plc_model: str, language: str, output_path: PathArg, *,
    device_comments: Mapping[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT,
    keep_diagnostics: bool = False,
) -> CreateReceipt:
    return GxWorks3Adapter().create_gx3_project(plc_model, language, output_path, device_comments=device_comments, timeout=timeout,
                                              keep_diagnostics=keep_diagnostics)


def compile_and_reopen_gx3(
    source_path: PathArg, *, save_output_path: PathArg | None = None, export_xml: bool = False,
    timeout: float = DEFAULT_TIMEOUT, keep_diagnostics: bool = False, check_program: bool = True,
) -> CompileAndReopenReceipt:
    return GxWorks3Adapter().compile_and_reopen_gx3(source_path, save_output_path=save_output_path,
                                                  export_xml=export_xml, timeout=timeout,
                                                  keep_diagnostics=keep_diagnostics, check_program=check_program)


def read_simulator3_devices(
    source_path: PathArg, devices: Sequence[str], *, plc_model: str | None = None,
    timeout: float = DEFAULT_TIMEOUT, keep_diagnostics: bool = False,
) -> SimulatorReadReceipt:
    return GxWorks3Adapter().read_simulator3_devices(source_path, devices, plc_model=plc_model,
                                                    timeout=timeout, keep_diagnostics=keep_diagnostics)

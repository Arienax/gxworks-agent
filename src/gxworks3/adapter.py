# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""File-based control of isolated x86 GX Works3 workers."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
from itertools import islice, zip_longest
import json
import math
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import struct
import subprocess
import tempfile
import time
from typing import Any, Literal
from xml.etree import ElementTree

from gx3.devices import canonical_device
from gx3.models import GX3ProtectionError
from gx3.native_support import DECLARATION_CPUS, PROTECTED_DEFAULT_CPUS, SIMULATOR_CPUS
from plc.gx3_support import SIMULATOR_SCENARIO_TIMEOUT, gx3_previously_verified
from plc.target_identity import (
    PLATFORM_GXWORKS3, SERIES_IQR, gx3_native_menu_alias, gx3_target_identity, is_parameter_only, target_platform,
)
from shared.paths import bundled_executable, cached_executable

from .catalog_cache import CatalogCache, NativeCatalog, NativeCpu, NativeMenuItem
from .finder import GxWorks3Installation, find_gxworks3


# Existing-project operations require the worker's own lock check after OpenProject.
_PROTOCOL = 2
_EXECUTABLE = "PlcAi.GxWorks3Adapter.exe"
_LANGUAGE_IDS = {"ladder": 1, "st": 2, "sfc": 3, "fbd": 4, "unspecified": 0xFFFFFFFF}
_DEVICE = re.compile(r"[A-Za-z]{1,6}[0-9A-Fa-f]{1,8}", re.ASCII)
_COMMENT_DEVICE = re.compile(r"[A-Z]{1,6}[0-9A-F]{1,8}(?:\.[0-9A-F])?", re.ASCII)
_XML_INVALID_CHAR = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_MLD_REAL = re.compile(r"(?<!\S)E([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:E[+-]?[0-9]+)?)(?!\S)")
_MLD_INTEGER = re.compile(r"(?:K([+-]?[0-9]+)|H([0-9A-F]+))")
_CANCEL_GRACE = 3
_PARTIAL_XML = 0x1901
_ALREADY_SIMULATING = 0x1026
_SIMULATOR_DIAGNOSTIC_DEVICES = ("SD0", "SD203", "K4SM0", "K4SM400")
_SCENARIO_DIAGNOSTIC_ADDRESSES = {"SD0": ("SD0", None), "SD203": ("SD203", None), "SM403": ("K4SM400", 3)}
_SCENARIO_CPUS = SIMULATOR_CPUS
_SCENARIO_BITS = frozenset({"X", "M", "Y", "B", "L"})
_SCENARIO_WORDS = frozenset({"D", "W", "R"})
DEFAULT_TIMEOUT = 90.0
PathArg = str | os.PathLike[str]
Status = Literal["passed", "failed", "skipped", "unsupported"]


class GxWorks3Error(RuntimeError):
    def __init__(self, code: str, message: str, worker: WorkerReceipt | None = None, *,
                 pou_download: PouDownloadReceipt | None = None):
        super().__init__(message)
        self.code = code
        self.worker = worker
        self.pou_download = pou_download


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
class ImportVersion:
    version: str
    previously_verified: bool

    @classmethod
    def from_installation(cls, installation, *, operation="import"):
        version = installation.executable_version
        return cls(version, gx3_previously_verified(version, operation))


@dataclass(frozen=True)
class SaveReceipt(StageReceipt):
    call: CallReceipt | None = None
    artifact: ProjectArtifact | None = None
    import_version: ImportVersion | None = None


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
class PouDownloadReceipt(StageReceipt):
    required: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    call: CallReceipt | None = None
    definition_only: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompileAndReopenReceipt(StageReceipt):
    compile: CompileReceipt = CompileReceipt("skipped")
    save: SaveReceipt = SaveReceipt("skipped")
    cold_reopen: ColdReopenReceipt = ColdReopenReceipt("skipped")
    xml_export: XmlExportReceipts = XmlExportReceipts(XmlReceipt("skipped"), XmlReceipt("skipped"))
    worker: WorkerReceipt | None = None
    diagnostics_directory: Path | None = None
    pou_download: PouDownloadReceipt = PouDownloadReceipt("skipped")
    readback_diff: dict[str, Any] | None = None
    ladder_import_diagnostic: dict[str, Any] | None = None
    import_version: ImportVersion | None = None
    fb_conversion: dict[str, Any] | None = None
    ladder_fb_calls: dict[str, Any] | None = None


def _mld_operand(token, cpu):
    if real := _MLD_REAL.fullmatch(token):
        try:
            value = float(real[1])
            if math.isfinite(value):
                return "E#" + struct.pack(">f", value).hex()
        except (OverflowError, ValueError):
            pass
        return token
    if integer := _MLD_INTEGER.fullmatch(token):
        if integer[2] is not None:
            return "H" + (integer[2].lstrip("0") or "0")
        digits = integer[1].lstrip("+-").lstrip("0")
        return ("K-" if digits and integer[1].startswith("-") else "K") + (digits or "0")
    return canonical_device(cpu, token) or token


def _normalized_mld(lines, cpu):
    end = lines.index("END") if "END" in lines else len(lines)
    instructions = []
    for line in lines[:end]:
        if line.startswith(";*"):
            instructions.append(line.replace("\r\n", "\n").replace(r"\r\n", "\n"))
            continue
        # Normalize unquoted LD tokens. Quoted literals and Inline ST retain their text.
        parts = line.strip().split('"')
        for index in range(0, len(parts), 2):
            words = re.sub(r"\s+", " ", parts[index].upper()).split(" ")
            # Native FB structure transfers use MOVE with two label paths.
            # Preserve their indices and names, even when a label resembles a literal.
            if len(parts) == 1 and words[0] == "MOVE" and len(words) == 3:
                parts[index] = " ".join(words)
                continue
            parts[index] = " ".join(word if index == 0 and i == 0 else _mld_operand(word, cpu)
                                    for i, word in enumerate(words))
        instructions.append('"'.join(parts))
    return (*instructions, *(line.strip() for line in lines[end:]))


def _diagnostic_text(value, limit):
    if value is None or len(value) <= limit:
        return value
    return value[:limit - 1] + "…"


def _ladder_readback_diff(expected, warm, cold, cpu):
    expected_normal, warm_normal, cold_normal = (_normalized_mld(lines, cpu)
                                                  for lines in (expected, warm, cold))
    warm_equals_cold = warm_normal == cold_normal
    if expected_normal != cold_normal:
        comparison, reference, reference_normal = "expected_vs_cold", expected, expected_normal
    elif not warm_equals_cold:
        comparison, reference, reference_normal = "warm_vs_cold", warm, warm_normal
    else:
        return None
    index = next(i for i, (left, right) in enumerate(zip_longest(reference_normal, cold_normal)) if left != right)
    return dict(index=index, comparison=comparison, warm_equals_cold=warm_equals_cold,
                expected=_diagnostic_text(reference[index] if index < len(reference) else None, 120),
                actual=_diagnostic_text(cold[index] if index < len(cold) else None, 120))


def _ladder_import_diagnostic(expected, worker):
    end = expected.index("END") if "END" in expected else len(expected)
    samples = ((i, line) for i, line in enumerate(expected[:end])
               if not line.startswith(";*") and line != "LD SM400")
    return dict(instruction_count=sum(not line.startswith(";*") for line in expected[:end + 1]),
                native_message=_diagnostic_text(worker.message, 160),
                sample=[dict(index=i, instruction=_diagnostic_text(line, 80)) for i, line in islice(samples, 4)])


@dataclass(frozen=True)
class SimulatorDiagnostics:
    sd0: int
    sd203: int
    k4sm0: int
    k4sm400: int

    @property
    def sm403(self) -> bool:
        return bool(self.k4sm400 & 8)

    @property
    def run_status(self) -> str:
        state = self.sd203 & 0xF
        if state == 0 and self.sm403:
            return "RUN"
        return {2: "STOP", 3: "PAUSE"}.get(state, "UNKNOWN")

    @property
    def error_code(self) -> str:
        return f"0x{self.sd0:04X}"


@dataclass(frozen=True)
class SimulationReceipt(StageReceipt):
    active: bool | None = None
    already_running: bool = False
    devices: tuple[str, ...] = ()
    values: tuple[int, ...] = ()
    stopped: bool = False
    diagnostics: SimulatorDiagnostics | None = None


@dataclass(frozen=True)
class SimulatorReadReceipt(StageReceipt):
    simulation: SimulationReceipt = SimulationReceipt("skipped")
    worker: WorkerReceipt | None = None
    diagnostics_directory: Path | None = None


@dataclass(frozen=True)
class SimulatorScenarioStepReceipt:
    index: int
    label: str | None
    passed: bool
    values: dict[str, int]
    mismatches: dict[str, dict[str, int]]
    diagnostics: SimulatorDiagnostics | None
    milliseconds: float | None = None


@dataclass(frozen=True)
class SimulatorScenarioReceipt(SimulatorReadReceipt):
    steps: tuple[SimulatorScenarioStepReceipt, ...] = ()
    failed_step: int | None = None
    completed_writes: tuple[dict[str, int], ...] = ()


@dataclass(frozen=True)
class _ScenarioStep:
    label: str | None
    wait_ms: int
    writes: dict[str, int]
    reads: dict[str, tuple[str, int | None]]
    expect: dict[str, int]

    @property
    def native_reads(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(address for address, _ in self.reads.values()))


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


def _check_access(source: Path | bytes) -> None:
    from gx3.container import check_project_access
    from gx3.models import GX3FormatError

    try:
        check_project_access(source)
    except GX3ProtectionError as error:
        raise GxWorks3Error(error.code, str(error)) from None
    except GX3FormatError:
        raise GxWorks3Error("GX3_PROTECTION_UNKNOWN", "Could not verify GX3 protection.") from None


def _source(path: PathArg) -> Path:
    source = Path(path).expanduser().resolve(strict=True)
    if source.suffix.casefold() != ".gx3" or not source.is_file():
        raise ValueError("Expected a GX Works3 .gx3 project file")
    _check_access(source)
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


def _write_device_comment_xml(path, cpu, comments, *, version):
    addresses = _comment_addresses(comments)
    project = ElementTree.Element("project", xmlns="http://www.plcopen.org/xml/tc6_0201")
    ElementTree.SubElement(project, "fileHeader", companyName="MITSUBISHI ELECTRIC CORPORATION",
                           productName="GX Works3", productVersion=version,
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
    alias = gx3_native_menu_alias(cpu)
    ElementTree.SubElement(target, "projectPlcType", name=alias.name if alias else cpu)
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
    incremental = worker.operation == "build_and_verify"
    after = _flag(worker.call("IsProjectCompiled", phase="after_build" if incremental else "after_rebuild"), "compiled")
    rebuild = worker.call("BuildProject" if incremental else "RebuildProject")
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


def _check_rebuilt_ladder_fbs(source, saved):
    """A full rebuild can drop the compiled FB while leaving the editable grid intact."""
    from gx3.models import GX3FormatError
    from gx3.offline_project import read_gx3_project

    try:
        before = read_gx3_project(source)
    except GX3ProtectionError:
        raise
    except GX3FormatError:
        # Native compilation also accepts inputs outside the offline reader's scope.
        return
    protected = [s for s in before["sources"] if s.get("kind") == "FUNCTION_BLOCK"
                 and s["language"] == "LD" and s.get("body_kind") == "ladder"
                 and s.get("blocks") and all(b["compile_state"] == "translated" for b in s["blocks"])]
    if not protected:
        return
    after = {s["member"]: s for s in read_gx3_project(saved)["sources"]}
    for prior in protected:
        current = after.get(prior["member"], {})
        if (any(current.get(k) != prior[k] for k in ("name", "kind", "label_id", "body_kind"))
                or [(b["data"], b["compile_state"]) for b in current.get("blocks", ())]
                != [(b["data"], b["compile_state"]) for b in prior["blocks"]]):
            raise GX3FormatError(f"Rebuild changed or left an unconverted Ladder FB: {prior['name']}.")


def _check_restored_ladder_labels(original, saved, name, symbols):
    """Compare the FB's actual LabelData rows even if the exported caller is unchanged."""
    if saved["dirty_rungs"]:
        raise ValueError("Unconverted rungs remain after LD FB restoration.")
    temporary = {symbol.casefold() for symbol in symbols}

    def instances(project):
        result = []
        for group in project["labels"]["groups"].values():
            for row in group["rows"]:
                label = row.get("name") or ""
                if label.casefold() in temporary:
                    raise ValueError(f"Temporary symbol {label} remains in LabelData.db.")
                if (row.get("type") or "").casefold() == name.casefold():
                    result.append((group.get("scope", ""), label))
        return sorted(result)

    if instances(original) != instances(saved):
        raise ValueError(f"LabelData.db instances of {name} changed during LD FB restoration.")


def _pou_parameter_entries(path: Path) -> tuple[tuple[int, str], ...]:
    from gx3.container import SIGNATURES, read_container
    from gx3.metadata import pou_parameter_entries
    with path.open("rb") as project:
        if not project.read(6).startswith(SIGNATURES):
            return ()
    container = read_container(path)
    return pou_parameter_entries(container.members.get("CPU.PRM", b""))


def _pou_download_receipt(required: tuple[str, ...], worker: WorkerReceipt, *, definition_only=()) -> PouDownloadReceipt:
    call = worker.call("GetFileListForDownload")
    if worker.code == "download_layout_unconfirmed":
        return PouDownloadReceipt("failed", worker.code, required)
    files = call.data.get("files") if _passed(call) and call.data.get("valid") is True else None
    if not isinstance(files, list) or not all(
        isinstance(row, dict) and isinstance(row.get("name"), str)
        and type(row.get("bytes")) is int and row["bytes"] >= 0 for row in files
    ):
        return PouDownloadReceipt("failed", "pou_download_unverified", required, call=call)
    # A missing list entry is never equivalent to a registered zero-byte FB.
    by_name = {row["name"].casefold(): row for row in files}
    if len(by_name) != len(files) or len({name.casefold() for name in required}) != len(required):
        return PouDownloadReceipt("failed", "pou_download_unverified", required, call=call)
    unused = tuple(name for name in required if name.casefold() in definition_only
                   and (row := by_name.get(name.casefold())) and row.get("type") == 16 and row["bytes"] == 0)
    required = tuple(name for name in required if name not in unused)
    available = {row["name"].casefold() for row in files if row["bytes"] > 0}
    missing = tuple(name for name in required if name.casefold() not in available)
    return PouDownloadReceipt("failed" if missing else "passed", "incomplete_pou_download" if missing else None,
                              required, missing, call, unused)


class _ExportTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ElementTree.ParseError("DOCTYPE is not allowed in project exports")


def _definition_only_folders(cold, xml_path, fb_files):
    from .project_xml import definition_only_fb_files

    if not fb_files or cold.status != "passed":
        return set()
    export = cold.worker.call("ExportProjectXml")
    if not _passed(export) or export.data.get("errors") != 0:
        return set()
    try:
        parser = ElementTree.XMLParser(target=_ExportTreeBuilder())
        root = ElementTree.parse(xml_path, parser=parser).getroot()
    except (ElementTree.ParseError, OSError):
        return set()
    return fb_files & definition_only_fb_files(root, cold.pous)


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


def _native_project_identity(model):
    """The project header names the native menu. Manual lookup keeps the requested CPU."""
    alias = gx3_native_menu_alias(model)
    return gx3_target_identity(alias.name if alias else model)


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


def _simulator_cpu(cpu, *, scenario=False):
    identity = gx3_target_identity(cpu)
    if identity is not None:
        cpu = identity[1]
    if is_parameter_only(cpu):
        raise GxWorks3Error("unsupported_simulator_cpu" if scenario else "parameter_only_target",
                            f"{cpu} is a parameter-only remote head without a program to run.")
    if cpu in PROTECTED_DEFAULT_CPUS:
        raise GxWorks3Error("GX3_PROTECTED", f"Headless GX Works3 cannot open {cpu}'s protected native project for Simulator3 sampling.")
    if cpu not in (_SCENARIO_CPUS if scenario else SIMULATOR_CPUS):
        operation = "scenario execution" if scenario else "sampling"
        raise GxWorks3Error("unsupported_simulator_cpu", f"Simulator3 {operation} is unavailable for {cpu}.")
    return cpu


def _device_plan(cpu, devices, bits, words, *, minimum=1, writing=False):
    from gx3.devices import format_device
    from plc.validation import parse_device_reference

    if (not isinstance(devices, Sequence) or isinstance(devices, (str, bytes)) or
            not minimum <= len(devices) <= 64):
        raise GxWorks3Error("invalid_devices", f"Provide {minimum} to 64 Simulator3 device addresses.")
    allowed = bits | words
    plan = {}
    for device in devices:
        diagnostic = device.upper() if isinstance(device, str) else ""
        if not writing and diagnostic in _SCENARIO_DIAGNOSTIC_ADDRESSES and diagnostic[:2] in allowed:
            address, native = diagnostic, _SCENARIO_DIAGNOSTIC_ADDRESSES[diagnostic]
        else:
            parsed = parse_device_reference(device, cpu) if isinstance(device, str) and _DEVICE.fullmatch(device) else None
            if not parsed or parsed["prefix"] not in allowed:
                families = "D, M, Y or SM" if minimum else ", ".join(sorted(allowed))
                suffix = " SM and SD are read-only." if writing else ""
                raise GxWorks3Error("invalid_devices", f"Use an in-range {families} address for {cpu}.{suffix}")
            prefix, number = parsed["prefix"], parsed["number"]
            address = format_device(cpu, prefix, number)
            if prefix in words:
                native = (address, None)
            else:
                start, bit = divmod(number, 16)
                native = ("K4" + format_device(cpu, prefix, start * 16), bit)
        if address in plan:
            raise GxWorks3Error("invalid_devices", "Simulator3 addresses must be unique after normalization.")
        plan[address] = native
    return plan


def simulator_device_plan(cpu, devices):
    """Map the verified Simulator3 address families to native word requests."""
    return _device_plan(_simulator_cpu(cpu), devices, {"M", "Y", "SM"}, {"D"})


def _scenario_values(cpu, values, *, writing=False):
    if not isinstance(values, Mapping):
        raise GxWorks3Error("invalid_scenario", "writes and expect must be device-to-value objects.")
    bits = _SCENARIO_BITS if writing else _SCENARIO_BITS | {"SM"}
    words = _SCENARIO_WORDS if writing else _SCENARIO_WORDS | {"SD"}
    plan = _device_plan(cpu, tuple(values), bits, words, minimum=0, writing=writing)
    normalized = {}
    for address, value in zip(plan, values.values()):
        is_bit = plan[address][1] is not None
        if is_bit and type(value) in {bool, int} and value in (0, 1):
            normalized[address] = int(value)
        elif not is_bit and type(value) is int and -32768 <= value <= 65535:
            normalized[address] = value & 0xFFFF
        else:
            domain = "0, 1 or a boolean" if is_bit else "an integer from -32768 to 65535"
            raise GxWorks3Error("invalid_device_value", f"{address} requires {domain}.")
    return normalized


def validate_scenario_steps(plc_model, steps):
    """Return the normalized plan without launching a native worker."""
    return _scenario_plan(_simulator_cpu(plc_model, scenario=True), steps)


def _scenario_plan(cpu, steps):
    if not isinstance(steps, Sequence) or isinstance(steps, (str, bytes)) or not 1 <= len(steps) <= 32:
        raise GxWorks3Error("invalid_scenario", "Provide 1 to 32 scenario steps.")
    plan = []
    total_wait = 0
    for index, step in enumerate(steps):
        try:
            if not isinstance(step, Mapping) or set(step).difference({"label", "writes", "wait_ms", "reads", "expect"}):
                raise GxWorks3Error("invalid_scenario", "Expected a step object with label, writes, wait_ms, reads or expect.")
            label = step.get("label")
            if "label" in step and (not isinstance(label, str) or not 1 <= len(label) <= 120):
                raise GxWorks3Error("invalid_scenario", "label must contain 1 to 120 characters.")
            wait = step.get("wait_ms", 150)
            if type(wait) is not int or not 0 <= wait <= 15000:
                raise GxWorks3Error("invalid_scenario", "wait_ms must be an integer from 0 to 15000.")
            total_wait += wait
            if total_wait > 45000:
                raise GxWorks3Error("invalid_scenario", "The total wait exceeds 45000 ms.")
            writes = _scenario_values(cpu, step.get("writes", {}), writing=True)
            reads = _device_plan(cpu, step.get("reads", ()), _SCENARIO_BITS | {"SM"}, _SCENARIO_WORDS | {"SD"}, minimum=0)
            expect = _scenario_values(cpu, step.get("expect", {}))
            if expect.keys() - reads.keys():
                raise GxWorks3Error("invalid_scenario", "Every expected device must also appear in reads.")
            plan.append(_ScenarioStep(label, wait, writes, reads, expect))
        except GxWorks3Error as error:
            raise GxWorks3Error(error.code, f"Step {index}: {error}") from error
    return plan


def _simulator_words(worker: WorkerReceipt, phase: str, devices: tuple[str, ...]) -> tuple[int, ...]:
    call = next((row for row in reversed(worker.calls)
                 if row.method == "ReadDeviceRandom" and row.data.get("phase") == phase), None)
    raw = call.data.get("values") if _passed(call) else None
    if (isinstance(raw, list) and len(raw) == len(devices) and call.data.get("devices") == list(devices)
            and all(type(value) is int and 0 <= value <= 0xFFFF for value in raw)):
        return tuple(raw)
    return ()


def _simulation_receipt(worker: WorkerReceipt, devices: tuple[str, ...]) -> SimulationReceipt:
    opened = _passed(worker.call("OpenProject"))
    start = worker.call("StartSimulator")
    active = _flag(worker.call("IsSimulation"), "active")
    stopped = _passed(worker.call("StopSimulator"))
    diagnostic_words = _simulator_words(worker, "diagnostics", _SIMULATOR_DIAGNOSTIC_DEVICES)
    diagnostics = SimulatorDiagnostics(*diagnostic_words) if diagnostic_words else None
    code = worker.code
    if diagnostics is not None:
        if diagnostics.sd0 or diagnostics.k4sm0 & 1:
            code = "simulator_cpu_error"
        elif diagnostics.run_status != "RUN":
            code = "simulator_plc_stopped"
    elif active is True and code is None:
        code = "simulator_diagnostics_unavailable"
    values = _simulator_words(worker, "sample", devices)
    ok = (code is None and opened and _passed(start)
          and active is True and bool(values) and stopped and _passed(worker.call("CloseProject")))
    return SimulationReceipt(
        "passed" if ok else "failed", None if ok else code or "simulation_failed", active,
        _passed(start, _ALREADY_SIMULATING), devices, values if ok else (), stopped, diagnostics,
    )


def _decode_sample(plan, addresses, raw):
    words = dict(zip(addresses, raw))
    return {device: words[address] if bit is None else (words[address] >> bit) & 1
            for device, (address, bit) in plan.items()}


def _scenario_receipt(worker, plan, directory):
    start = worker.call("StartSimulator")
    active = _flag(worker.call("IsSimulation"), "active")
    stopped = _passed(worker.call("StopSimulator"))
    initial = _simulator_words(worker, "diagnostics", _SIMULATOR_DIAGNOSTIC_DEVICES)
    diagnostics = SimulatorDiagnostics(*initial) if initial else None
    failed_step = None
    code = worker.code
    results = []
    completed_writes = []
    for call in worker.calls:
        if call.method != "ScenarioStep":
            continue
        index = len(results)
        if index >= len(plan) or call.data.get("index") != index:
            code = code or "invalid_worker_result"
            break
        step = plan[index]
        observed = _simulator_words(worker, f"diagnostics:{index}", _SIMULATOR_DIAGNOSTIC_DEVICES)
        step_diagnostics = SimulatorDiagnostics(*observed) if observed else None
        diagnostics = step_diagnostics or diagnostics
        sample = _simulator_words(worker, f"sample:{index}", step.native_reads)
        completed = call.data.get("completed") is True and bool(observed) and len(sample) == len(step.native_reads)
        values = _decode_sample(step.reads, step.native_reads, sample) if completed else {}
        mismatches = {device: {"expected": value, "actual": values[device]}
                      for device, value in step.expect.items() if completed and values[device] != value}
        results.append(SimulatorScenarioStepReceipt(index, step.label, completed and not mismatches,
                                                   values, mismatches, step_diagnostics, call.milliseconds))
        if not completed:
            failed_step = index
            code = code or "invalid_worker_result"
            break
        completed_writes.append(step.writes)
    if code is None and not (len(results) == len(plan) and initial and active is True and stopped and
                             _passed(start) and _passed(worker.call("OpenProject")) and
                             _passed(worker.call("CloseProject"))):
        code = "simulation_failed"
    if code is None and any(step.mismatches for step in results):
        code = "assertion_mismatch"
    status = "failed" if code else "passed"
    if code is None and not any(step.expect for step in plan):
        status, code = "executed", "no_behavioral_assertions"
    simulation = SimulationReceipt(status, code, active, _passed(start, _ALREADY_SIMULATING),
                                   stopped=stopped, diagnostics=diagnostics)
    return SimulatorScenarioReceipt(status, code, simulation, worker, directory, tuple(results), failed_step,
                                    tuple(completed_writes))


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

    def check_protection(self, raw: bytes, *, timeout: float = DEFAULT_TIMEOUT) -> WorkerReceipt:
        """Open a read-only copy, count locked POUs and close without source or compile calls."""
        installation = self._installation()
        with _workspace(False) as directory:
            project = directory / "input.gx3"
            project.write_bytes(raw)
            return self._run(installation, directory, "check_protection", _timeout_seconds(timeout),
                             project_path=_windows_path(project))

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
                _write_device_comment_xml(xml, cpu, device_comments, version=installation.executable_version)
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
            _write_device_comment_xml(xml, identity[1], device_comments, version=installation.executable_version)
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
        fbd_library_types=(), stage_ladder_calls=False,
    ) -> SaveReceipt:
        """Merge declarations and add ST POUs or LD FBs via an isolated GX Works3 XML import."""
        from gx3.fbd_catalog import fbd_capability
        from gx3.offline_project import read_gx3_project
        from .project_xml import declaration_import_xml

        identity = _native_project_identity(plc_model)
        if identity is not None and is_parameter_only(identity[1]):
            raise GxWorks3Error("parameter_only_target", f"{identity[1]} is a parameter-only remote head.")
        if identity is not None and identity[1] in PROTECTED_DEFAULT_CPUS:
            raise GxWorks3Error("GX3_PROTECTED", f"Headless GX Works3 cannot open {identity[1]}'s protected native project for declarations.")
        if identity is None or identity[1] not in DECLARATION_CPUS:
            raise GxWorks3Error("unsupported_declaration_cpu", f"ST declaration import is unavailable for {plc_model}.")
        if not any((structs, global_labels, local_labels, new_pous)):
            raise GxWorks3Error("invalid_declarations", "Provide at least one declaration or new ST POU.")
        timeout = _timeout_seconds(timeout)
        source, output = _source(source_path), _destination(output_path)
        installation = self._installation()
        if fbd_library_types:
            capability = fbd_capability(identity[1], installation.executable_version)
            if not capability["available"]:
                raise GxWorks3Error("unsupported_declaration_cpu", capability["message"])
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
                owners = {group["pou"].casefold() for group in local_labels}
                ld_owners = {pou.get("name", "").casefold()
                             for pou in root.findall("./{*}types/{*}pous/{*}pou[@pouType='program']")
                             if pou.find("./{*}body/{*}LD") is not None}
                if owners & ld_owners and read_gx3_project(source)["dirty_rungs"]:
                    compiled_dir = directory / "declaration-source"
                    compiled, _ = self._compile_ladder_export(installation, compiled_dir, source, timeout)
                    if not self._ladder_export_available(compiled):
                        raise GxWorks3Error("declaration_ld_source_compile_failed",
                                            "Could not export the unconverted LD source. Compile and fix its errors "
                                            "before importing local declarations.", compiled.worker)
                    root = ElementTree.parse(compiled_dir / "cold" / "compiled.xml",
                                             parser=ElementTree.XMLParser(target=_ExportTreeBuilder())).getroot()
                payload = declaration_import_xml(root, identity[1], structs=structs, global_labels=global_labels,
                                                 local_labels=local_labels, new_pous=new_pous,
                                                 fbd_library_types=fbd_library_types,
                                                 fbd_version=installation.executable_version)
            except GX3ProtectionError:
                raise
            except (ElementTree.ParseError, ValueError, KeyError, TypeError) as error:
                raise GxWorks3Error("invalid_declarations", str(error)) from error
            change.write_bytes(payload)
            worker = self._run(installation, imported, "import_project_declarations", timeout,
                               project_path=_windows_path(project), declaration_import_path=_windows_path(change))
            save = _save_receipt(worker, "SaveProject", project, keep=False)
            call = worker.call("ImportProjectXml")
            if (worker.code or not _passed(call) or call.data.get("errors") != 0
                    or not _passed(worker.call("CloseProject")) or save.artifact is None):
                message = worker.message or "GX Works3 did not save and close the declaration import."
                if call is not None:
                    message += f" GX Works3 return code={call.return_code}, import errors={call.data.get('errors')}."
                raise GxWorks3Error(worker.code or "declaration_import_failed", message, worker)
            if not fbd_library_types:
                added = tuple(spec["name"] for spec in new_pous if spec["pou_type"] == "function_block")
                self._verify_declarations(installation, directory, project, timeout, identity, payload,
                                          registration=(root, added) if stage_ladder_calls else None)
            publish_new_gx3(project, output)
            version = ImportVersion.from_installation(installation, operation="fbd" if fbd_library_types else "import")
            return replace(save, artifact=replace(save.artifact, path=output), import_version=version)

    def _verify_declarations(self, installation, directory, project, timeout, identity, payload, *, registration=None):
        from .project_xml import check_declaration_readback, check_ladder_fb, check_ladder_registration

        # Rebuild a separate copy. The saved edit remains available for subsequent LD/ST edits.
        result, _ = self._compile_copy(
            installation, directory, project, timeout, export_xml=True, check_program=True, expected_comments={},
            comment_context="MAIN", keep_diagnostics=False, include_pou_download_metadata=False)
        if result.status != "passed" or gx3_target_identity(result.cold_reopen.cpu) != identity:
            raise GxWorks3Error(result.code or "declaration_verification_failed",
                                "The declaration copy failed rebuild or independent reopen for this CPU.", result.worker)
        try:
            expected = ElementTree.fromstring(payload, parser=ElementTree.XMLParser(target=_ExportTreeBuilder()))
            for phase in ("compile", "cold"):
                parser = ElementTree.XMLParser(target=_ExportTreeBuilder())
                actual = ElementTree.parse(directory / phase / "compiled.xml", parser=parser).getroot()
                check_declaration_readback(expected, actual)
                if registration:
                    original, names = registration
                    check_ladder_registration(original, expected, actual, names)
                for pou in expected.findall("./{*}types/{*}pous/{*}pou[@pouType='functionBlock']"):
                    if pou.find("./{*}body/{*}LD") is not None and not registration:
                        check_ladder_fb(pou, actual)
        except GX3ProtectionError:
            raise
        except (OSError, ElementTree.ParseError, ValueError) as error:
            raise GxWorks3Error("declaration_readback_mismatch", str(error), result.worker) from error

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
        before_publish=None, include_pou_download_metadata: bool = True,
    ) -> CompileAndReopenReceipt:
        """Rebuild a copy and verify its compiled state and POU identities, with opt-in download checks."""
        from gx3.models import GX3FormatError

        timeout = _timeout_seconds(timeout)
        expected_comments = {device.upper(): text for device, text in (expected_comments or {}).items()
                             if _COMMENT_DEVICE.fullmatch(device.upper())}
        if expected_comments and (len(expected_comments) > 512 or not comment_context.strip() or len(comment_context) > 256):
            raise GxWorks3Error("invalid_comments", "Provide a program context and up to 512 device comments.")
        source = _source(source_path)
        output = _destination(save_output_path) if save_output_path is not None else None
        installation = self._installation()
        options = dict(export_xml=export_xml, check_program=check_program, expected_comments=expected_comments,
                       comment_context=comment_context, keep_diagnostics=keep_diagnostics)
        with _workspace(keep_diagnostics) as directory:
            function_import = None
            try:
                # FB and SlibFbFile need no function reimport.
                registered = tuple(name for file_type, name in _pou_parameter_entries(source)
                                   if file_type not in {0x0009, 0x000D})
            except GX3ProtectionError:
                raise
            except GX3FormatError:
                registered = ()
            if registered:
                function_import = self._export_function_import(installation, directory / "function-export", source,
                                                               timeout, registered)
            result, saved = self._compile_copy(installation, directory, source, timeout,
                                               project_import=function_import,
                                               include_pou_download_metadata=include_pou_download_metadata, **options)
            if before_publish is not None and result.status == "passed":
                cold_path = directory / "cold" / "compiled.gx3"
                if not before_publish(cold_path, result):
                    result = replace(result, status="failed", code="cold_source_mismatch")
            publish = (result.status == "passed" if before_publish is not None else
                       result.cold_reopen.status == "passed" and result.pou_download.status != "failed")
            if publish and output is not None:
                try:
                    _check_rebuilt_ladder_fbs(directory / "compile" / "input.gx3", saved)
                except GX3ProtectionError:
                    raise
                except GX3FormatError as error:
                    result = replace(result, status="failed", code="ladder_readback_mismatch",
                                     readback_diff=dict(reason=str(error)[:240]))
                else:
                    publish_new_gx3(saved, output)
                    result = replace(result, save=replace(result.save, artifact=replace(result.save.artifact, path=output)))
            return replace(result, diagnostics_directory=directory if keep_diagnostics else None)

    def import_ladder_and_reopen(self, source_path, save_output_path, ladder, *, plc_model, pou_name=None,
                                 mode="replace", local_labels=(), expected_comments=None, comment_context="MAIN",
                                 timeout=DEFAULT_TIMEOUT, target=None, verify_fbs=(), check_program: bool = True):
        """Import LD into a copy, rebuild and verify the native round trip.

        As in compile_and_reopen_gx3, program checking is on by default.
        Some MX projects reject that option even for empty LD. Only an
        explicit False requests a build without the additional check.
        Never silently retry a failed check with different settings.
        """
        if type(check_program) is not bool:
            raise GxWorks3Error("invalid_check_program", "check_program must be a boolean.")
        identity = _native_project_identity(plc_model)
        if identity is None:
            raise GxWorks3Error("invalid_ladder_import", f"Unknown GX Works3 CPU: {plc_model}.")
        from gx3.ld_mld import LadderFbCall, LadderFunCall
        from gx3.fb_files import FBFileEdit
        from gx3.models import GX3FormatError
        from gx3.offline_project import read_gx3_project
        from .project_xml import (_native_pou, check_declaration_readback, check_ladder_calls, check_ladder_context,
                                  check_ladder_dependencies,
                                  check_new_ladder_fbs, check_peer_fbs, fb_file_names, ladder_mld_contents,
                                  ladder_mld_import_xml, stage_unused_ladder_fb)

        source, output = _source(source_path), _destination(save_output_path)
        installation = self._installation()
        version = ImportVersion.from_installation(installation)
        timeout = _timeout_seconds(timeout)
        fb = target is not None and target.pou_type == "functionBlock"
        if target is not None:
            from gx3.lddb import bind_ladder_target
            try:
                project = read_gx3_project(source)
                matches = [s for s in project["sources"] if s["member"] == target.member]
                current = bind_ladder_target(project, matches[0], project["container"].fingerprint) if len(matches) == 1 else None
            except GX3ProtectionError:
                raise
            except GX3FormatError as error:
                raise GxWorks3Error("invalid_ladder_import", str(error)) from error
            if current != target or fb and project["dirty_rungs"]:
                raise GxWorks3Error("invalid_ladder_import", "Stale or unconverted Ladder target.")

        def xml(path):
            return ElementTree.parse(path, parser=ElementTree.XMLParser(target=_ExportTreeBuilder())).getroot()

        with _workspace(False) as directory:
            if mode == "append" and read_gx3_project(source)["dirty_rungs"]:
                # ExportProjectXml can emit only END instead of the unconverted grids.
                # Rebuild a copy to materialize current LD edits before merging bodyMLD.
                prepared_dir = directory / "append-source"
                prepared, source = self._compile_ladder_export(installation, prepared_dir, source, timeout,
                                                               check_program=check_program)
                if not self._ladder_export_available(prepared):
                    return replace(prepared, status="failed", code="ladder_append_source_compile_failed",
                                   import_version=version)
                export = prepared_dir / "cold" / "compiled.xml"
                native_pous = prepared.cold_reopen.pous
                if gx3_target_identity(prepared.cold_reopen.cpu) != identity:
                    raise GxWorks3Error("ladder_export_failed", "Exported LD Program uses a different CPU.",
                                        prepared.cold_reopen.worker)
            else:
                exported = directory / "export"
                exported.mkdir()
                copied, export = exported / "input.gx3", exported / "source.xml"
                shutil.copyfile(source, copied)
                readback = self._run(installation, exported, "inspect_cold", timeout,
                                     project_path=_windows_path(copied), xml_path=_windows_path(export))
                actual, native_pous = _describe(readback)
                if (readback.code or not _passed(readback.call("CloseProject"))
                        or gx3_target_identity(actual) != identity
                        or _xml_receipt(readback, export, keep=False).status != "passed"):
                    raise GxWorks3Error(readback.code or "ladder_export_failed",
                                        "Could not export the current LD Program for this CPU.", readback)
            try:
                registered = _pou_parameter_entries(source)
                functions = tuple(name for kind, name in registered if kind == 0x000A)
                original = xml(export)
                payload, pou, expected, refreshed = ladder_mld_import_xml(
                    original, ladder, pou_name=pou_name, mode=mode, cpu=plc_model, target=target,
                    local_labels=local_labels, function_files=functions)
                requested = ElementTree.fromstring(payload, parser=ElementTree.XMLParser(target=_ExportTreeBuilder()))
                staging = None
                if fb:
                    reserved = (row.get("name") for group in project["labels"]["groups"].values()
                                for row in group["rows"])
                    staging = stage_unused_ladder_fb(original, payload, pou, plc_model,
                                                     native_pous=native_pous, reserved=reserved)
                calls = tuple(line for line in ladder.instructions if isinstance(line, LadderFbCall))
                names = [pou] if fb else [line.split()[1] for line in expected
                                         if calls and line.upper().startswith("FBCALL ")]
                files = fb_file_names(original, names)
                known = {name.casefold() for kind, name in registered if kind == 9}
                missing = tuple(name for name in files if name.casefold() not in known)
                settings = FBFileEdit.plan(source, missing) if missing else None
                if settings:
                    registered_copy = directory / "registered.gx3"
                    registered_copy.write_bytes(settings.apply(source))
                    source = registered_copy
            except GX3ProtectionError:
                raise
            except (ElementTree.ParseError, GX3FormatError, KeyError, ValueError) as error:
                raise GxWorks3Error("invalid_ladder_import", str(error)) from error
            conversion = {"registered_files": list(missing), "final_method": "RebuildProject"} if missing else None
            final_payload = payload
            if staging:
                # The referenced rebuild proves the edit on a private copy. When an instance
                # already exists, a clean rebuild of the FB alone retains its code. In that
                # case restore the caller body without reimporting its live instance table.
                steps = [("referenced", staging.temporary, refreshed)]
                if staging.instantiated:
                    steps.append(("retained", payload, refreshed))
                elif staging.detach:
                    steps.append(("detached", staging.detach, ()))
                staged = ElementTree.fromstring(staging.temporary)
                wanted = (*registered, *((9, name) for name in missing))
                conversion = dict(temporary_files=list(missing), final_method="BuildProject",
                                  caller=staging.caller, existing_instance=staging.instantiated,
                                  temporary_symbol_count=len(staging.symbols))
                intermediate = source
                for phase, document, files_to_refresh in steps:
                    stage = directory / phase
                    stage.mkdir()
                    built, intermediate = self._compile_copy(
                        installation, stage, intermediate if phase == "detached" else source, timeout,
                        export_xml=True, check_program=check_program, expected_comments={},
                        comment_context=comment_context, keep_diagnostics=False, incremental=phase == "detached",
                        project_import=(document, files_to_refresh), include_pou_download_metadata=False)
                    imported = built.worker.call("ImportProjectXml")
                    if (built.status != "passed" or not _passed(imported) or imported.data.get("errors") != 0):
                        return replace(built, status="failed", code=built.code or "fb_conversion_failed",
                                       import_version=version, fb_conversion=conversion)
                    try:
                        if _pou_parameter_entries(intermediate) != wanted:
                            raise ValueError("CPU file registration changed during private FB conversion.")
                        for export_phase in ("compile", "cold"):
                            observed = xml(stage / export_phase / "compiled.xml")
                            staging.check_private(original, requested, staged, observed, pou, phase, plc_model,
                                                  lambda lines: _normalized_mld(lines, plc_model))
                        if settings and phase == steps[-1][0]:
                            restored = directory / "restored.gx3"
                            restored.write_bytes(settings.apply(intermediate, restore=True))
                            intermediate = restored
                    except GX3ProtectionError:
                        raise
                    except (ElementTree.ParseError, GX3FormatError, KeyError, OSError, ValueError) as error:
                        return replace(built, status="failed", code="fb_conversion_failed", import_version=version,
                                       fb_conversion=conversion, readback_diff=dict(phase=phase, reason=str(error)[:240]))
                    key = "detached_build" if phase == "detached" else f"{phase}_rebuild"
                    conversion[key] = dict(errors=built.compile.errors, warnings=built.compile.warnings,
                                           check_warnings=built.compile.check_warnings, cold_reopen=built.cold_reopen.status)
                source, final_payload = intermediate, staging.restore
            result, saved = self._compile_copy(
                installation, directory, source, timeout, export_xml=True, check_program=check_program,
                expected_comments=expected_comments or {}, comment_context=comment_context, keep_diagnostics=False,
                project_import=(final_payload, () if staging else refreshed), incremental=bool(staging),
                verify_warm_download=any(isinstance(line, (LadderFbCall, LadderFunCall)) for line in ladder.instructions),
            )
            result = replace(result, import_version=version, fb_conversion=conversion)
            imported = result.worker.call("ImportProjectXml")
            if (imported is None and result.status == "passed") or (
                    imported is not None and (not imported.succeeded() or imported.data.get("errors") != 0)):
                return replace(result, status="failed", code=result.worker.code or "ladder_import_failed",
                               ladder_import_diagnostic=None if staging else _ladder_import_diagnostic(expected, result.worker))
            if result.status != "passed":
                return result

            def ladder_contents(root):
                selected = _native_pou(root, pou, "functionBlock" if fb else "program")
                return ladder_mld_contents(selected)

            try:
                warm_xml = xml(directory / "compile" / "compiled.xml")
                cold_xml = xml(directory / "cold" / "compiled.xml")
                warm, cold = ladder_contents(warm_xml), ladder_contents(cold_xml)
            except (ElementTree.ParseError, KeyError, OSError, ValueError) as error:
                return replace(result, status="failed", code="ladder_readback_failed",
                               readback_diff=dict(reason=str(error)[:240]))

            if diff := _ladder_readback_diff(expected, warm, cold, plc_model):
                return replace(result, status="failed", code="ladder_readback_mismatch", readback_diff=diff)
            has_fbs = original.find("./{*}types/{*}pous/{*}pou[@pouType='functionBlock']") is not None
            has_types = (original.find("./{*}types/{*}dataTypes/{*}dataType/{*}baseType/{*}struct") is not None
                         or original.find(".//{*}array") is not None)
            if fb or local_labels or verify_fbs or calls or has_fbs or has_types:
                try:
                    if staging or missing:
                        final_entries = _pou_parameter_entries(saved)
                        wanted = registered if staging else (*registered, *((9, name) for name in missing))
                        if final_entries != wanted:
                            raise ValueError("The saved CPU FB/FUN file list differs from the requested settings.")
                    if staging:
                        _check_restored_ladder_labels(project, read_gx3_project(saved), pou, staging.symbols)
                    verified_calls = []
                    for readback in (warm_xml, cold_xml):
                        if staging:
                            staging.check_removed(readback)
                        check_declaration_readback(requested, readback)
                        if fb:
                            check_ladder_context(original, _native_pou(requested, pou, "functionBlock"), readback)
                        else:
                            check_peer_fbs(original, readback, (spec["name"] for spec in verify_fbs))
                        if verify_fbs:
                            check_new_ladder_fbs(original, readback, verify_fbs, plc_model)
                        check_ladder_dependencies(original, requested, readback, pou)
                        if calls:
                            verified_calls.append(check_ladder_calls(
                                original, requested, readback, pou, calls, mode,
                                lambda lines: _normalized_mld(lines, plc_model), cpu=plc_model))
                    if calls:
                        if verified_calls[0] != verified_calls[1]:
                            raise ValueError("FB call sites changed on cold reopen.")
                        result = replace(result, ladder_fb_calls=dict(
                            native_xml="matched", compile="matched", cold_reopen="matched", **verified_calls[1]))
                except GX3ProtectionError:
                    raise
                except (GX3FormatError, KeyError, ValueError) as error:
                    return replace(result, status="failed", code="declaration_readback_mismatch",
                                   readback_diff=dict(reason=str(error)[:240]))
            publish_new_gx3(saved, output)
            return replace(result, save=replace(result.save, artifact=replace(result.save.artifact, path=output)))

    def _compile_ladder_export(self, installation, directory, source, timeout, *, check_program=True):
        directory.mkdir()
        return self._compile_copy(installation, directory, source, timeout, export_xml=True, check_program=check_program,
                                  expected_comments={}, comment_context="MAIN", keep_diagnostics=False)

    @staticmethod
    def _ladder_export_available(result):
        # A staging copy can export valid LD even if an uncalled FB/FUN has no download code yet.
        # An enabled download check applies to the final authored project.
        return (result.compile.status == result.save.status == result.cold_reopen.status ==
                result.xml_export.cold_reopen.status == "passed")

    def _export_function_import(self, installation, directory, source, timeout, file_names):
        from .project_xml import function_reimport_xml

        directory.mkdir()
        project, export = directory / "input.gx3", directory / "source.xml"
        shutil.copyfile(source, project)
        worker = self._run(installation, directory, "inspect_cold", timeout, project_path=_windows_path(project),
                           xml_path=_windows_path(export))
        if worker.code or _xml_receipt(worker, export, keep=False).status != "passed":
            return None
        try:
            root = ElementTree.parse(export, parser=ElementTree.XMLParser(target=_ExportTreeBuilder())).getroot()
            return function_reimport_xml(root, file_names)
        except (ElementTree.ParseError, ValueError):
            return None

    def _compile_copy(self, installation, directory, source, timeout, *, export_xml, check_program,
                      expected_comments, comment_context, keep_diagnostics, project_import=None, verify_warm_download=False,
                      include_pou_download_metadata=True, incremental=False):
        from gx3.models import GX3FormatError

        project = directory / "compile" / "input.gx3"
        saved, warm_xml = project.with_name("compiled.gx3"), project.with_name("compiled.xml")
        project.parent.mkdir()
        shutil.copyfile(source, project)
        arguments = {}
        refreshed_files = ()
        if project_import is not None:
            # The overwrite import and compilation must share the open COM project.
            payload, refreshed_files = project_import
            xml = project.with_name("functions.xml" if refreshed_files else "ladder.xml")
            xml.write_bytes(payload)
            arguments["declaration_import_path"] = _windows_path(xml)
        packed_download_enabled = (include_pou_download_metadata
                                   and os.environ.get("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES") == "1")
        if verify_warm_download and packed_download_enabled:
            arguments["include_download_files"] = True
        warm = self._run(
            installation, project.parent, "build_and_verify" if incremental else "compile_and_verify",
            timeout, project_path=_windows_path(project),
            save_path=_windows_path(saved), xml_path=_windows_path(warm_xml) if export_xml else None,
            check_program=check_program, **arguments,
        )
        compile_result = _compile_receipt(warm)
        save = _save_receipt(warm, "SaveAsProject", saved, keep=keep_diagnostics)
        warm_export = _xml_receipt(warm, warm_xml, keep=keep_diagnostics) if export_xml else XmlReceipt("skipped")
        cold_export = XmlReceipt("skipped")
        cold_result = ColdReopenReceipt("skipped")
        pou_download = PouDownloadReceipt("skipped")
        if (warm.code is None and compile_result.status == "passed"
                and save.artifact is not None and _passed(warm.call("CloseProject"))):
            try:
                entries = _pou_parameter_entries(saved)
                required = tuple(name for _, name in entries)
            except GX3ProtectionError:
                raise
            except GX3FormatError:
                entries = ()
                required = ()
                pou_download = PouDownloadReceipt("failed", "pou_download_unverified")
            verify_download = bool(required and packed_download_enabled)
            fb_files = {name.casefold() for kind, name in entries if kind == 0x0009} if verify_download else set()
            cold_project = directory / "cold" / "compiled.gx3"
            cold_xml = cold_project.with_suffix(".xml")
            cold_project.parent.mkdir()
            shutil.copyfile(saved, cold_project)
            cold = self._run(
                installation, cold_project.parent, "inspect_cold", timeout,
                project_path=_windows_path(cold_project), xml_path=_windows_path(cold_xml) if export_xml or fb_files else None,
                devices=list(expected_comments) or None, comment_context=comment_context if expected_comments else None,
                **({"include_download_files": True} if verify_download else {}),
            )
            cold_result = _cold_receipt(warm, cold, expected_comments)
            if pou_download.status == "skipped" and not packed_download_enabled and (required or verify_warm_download):
                pou_download = PouDownloadReceipt("unsupported", "download_layout_unconfirmed", required)
            elif {name.casefold() for name in refreshed_files} - {name.casefold() for name in required}:
                pou_download = PouDownloadReceipt("failed", "pou_download_unverified", required,
                                                  call=cold.call("GetFileListForDownload"))
            elif required:
                pou_download = _pou_download_receipt(required, cold)
                if any(name.casefold() in fb_files for name in pou_download.missing):
                    unused = _definition_only_folders(cold_result, cold_xml, fb_files)
                    pou_download = _pou_download_receipt(required, cold, definition_only=unused)
            if verify_warm_download and pou_download.status == "passed":
                warm_download = _pou_download_receipt(required, warm, definition_only={
                    name.casefold() for name in pou_download.definition_only})
                if warm_download.status != "passed":
                    pou_download = warm_download
                elif warm_download.definition_only != pou_download.definition_only:
                    pou_download = PouDownloadReceipt("failed", "pou_download_unverified", required, call=warm_download.call)
            elif verify_warm_download and pou_download.status == "skipped":
                pou_download = PouDownloadReceipt("failed", "pou_download_unverified",
                                                  call=warm.call("GetFileListForDownload"))
            if export_xml:
                cold_export = _xml_receipt(cold, cold_xml, keep=keep_diagnostics)
        code = warm.code or compile_result.code or save.code or cold_result.code
        if code is None and pou_download.status == "failed":
            code = pou_download.code
        if code is None and cold_result.status != "passed":
            code = "cold_verification_skipped"
        if export_xml and code is None and (warm_export.status != "passed" or cold_export.status != "passed"):
            code = "xml_export_failed"
        return CompileAndReopenReceipt(
            "failed" if code else "passed", code, compile_result, save, cold_result,
            XmlExportReceipts(warm_export, cold_export), warm, pou_download=pou_download,
        ), saved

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
        if isinstance(source, bytes):
            _check_access(source)
        installation = self._installation()
        expected_cpu = plc_model
        if identity := gx3_target_identity(plc_model):
            series, expected_cpu = identity
            if alias := gx3_native_menu_alias(expected_cpu):
                expected_cpu = alias.name
            elif series == SERIES_IQR:
                expected_cpu = expected_cpu.removesuffix("CPU")
        with _workspace(keep_diagnostics) as directory:
            project = directory / "simulation" / "input.gx3"
            project.parent.mkdir()
            if isinstance(source, bytes):
                project.write_bytes(source)
            else:
                shutil.copyfile(source, project)
            worker = self._run(installation, project.parent, "simulate_read", timeout,
                               project_path=_windows_path(project), devices=addresses,
                               expected_cpu=expected_cpu)
            simulation = _simulation_receipt(worker, addresses)
            if plan is not None:
                values = (tuple(_decode_sample(plan, addresses, simulation.values).values())
                          if simulation.status == "passed" else ())
                simulation = replace(simulation, devices=tuple(plan), values=values)
            return SimulatorReadReceipt(simulation.status, simulation.code, simulation, worker,
                                        directory if keep_diagnostics else None)

    def simulate_scenario(
        self, source_path: PathArg | bytes, steps: Sequence[Mapping[str, Any]], *, plc_model: str,
        timeout: float = SIMULATOR_SCENARIO_TIMEOUT, keep_diagnostics: bool = False,
    ) -> SimulatorScenarioReceipt:
        """Run ordered writes and observations against a single Simulator3 copy."""
        cpu = _simulator_cpu(plc_model, scenario=True)
        plan = _scenario_plan(cpu, steps)
        timeout = _timeout_seconds(timeout)
        source = source_path if isinstance(source_path, bytes) else _source(source_path)
        if isinstance(source, bytes):
            _check_access(source)
        installation = self._installation()
        alias = gx3_native_menu_alias(cpu)
        expected_cpu = alias.name if alias else cpu.removesuffix("CPU")
        with _workspace(keep_diagnostics) as directory:
            project = directory / "simulation" / "input.gx3"
            project.parent.mkdir()
            if isinstance(source, bytes):
                project.write_bytes(source)
            else:
                shutil.copyfile(source, project)
            worker = self._run(installation, project.parent, "simulate_scenario", timeout,
                               project_path=_windows_path(project), expected_cpu=expected_cpu,
                               steps=[dict(writes=step.writes, wait_ms=step.wait_ms, reads=step.native_reads)
                                      for step in plan])
            return _scenario_receipt(worker, plan, directory if keep_diagnostics else None)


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

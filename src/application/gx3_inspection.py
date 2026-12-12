# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Session-scoped, bounded views of offline GX Works3 project evidence."""
from __future__ import annotations

import base64
from collections import Counter, defaultdict
from functools import cached_property
from io import BytesIO
import json
from pathlib import Path
from threading import RLock
import uuid
from zipfile import BadZipFile, ZipFile

from agent_runtime.tool_errors import ToolPreconditionError
from application.offline_project import detect_project_container
from gx3.comments import NON_NATIVE_COMMENT_WARNING


MAX_FILE_BYTES = 40 * 1024 * 1024
MAX_BASE64_LENGTH = 4 * ((MAX_FILE_BYTES + 2) // 3)
# MCP delivers each result as both structured content and JSON text.
_PAGE_BYTES = 5100
_OFFLINE = "仅有离线静态证据。原生编译和 PLC 运行均未验证。"
_PROTECTED = "工程容器受保护。请在 GX Works3 中查看 CPU、程序及编译状态。"
_FBD = "FBD 连线是局部存储拓扑，执行顺序与变量效果未验证。"
_TRACE = "只报告已定位的写入和已验证条件。未知图元、未绑定标签或未解析路径可能影响完整逻辑。"
_WRITES = {"write", "read_write"}


def gxw_route_gx3(raw, path=None):
    """Recognize GX3 before handing an input to the legacy GXW reader."""
    if detect_project_container(raw) == "gx3":
        action = {"tool": "inspect_gx3_project"}
        if path is not None:
            action["arguments"] = {"path": str(path)}
        raise ToolPreconditionError("GX3_PROJECT_USE_GX3_TOOL", "检测到 GX Works3 容器，请使用 inspect_gx3_project。",
                                    next_actions=(action,))


def _short(value, limit=130):
    if not isinstance(value, str) or len(value) <= limit:
        return value
    return value[:limit - 1] + "…"


def _size(data):
    return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="replace"))


def _state(state, limit=8):
    reasons = tuple(dict.fromkeys(state.reasons))
    if NON_NATIVE_COMMENT_WARNING in reasons:
        reasons = (NON_NATIVE_COMMENT_WARNING, *(reason for reason in reasons if reason != NON_NATIVE_COMMENT_WARNING))
    return dict(status=state.status, reasons=_part(reasons, limit, lambda reason: _short(reason, 95), budget=880),
                total_reasons=len(reasons))


def _part(rows, limit, compact, *, budget=1500):
    """Project a nested list with a byte cap and an exact original count."""
    result = []
    remaining = budget
    for row in rows[:limit]:
        item = compact(row)
        remaining -= _size(item) + 1
        if remaining < 0:
            break
        result.append(item)
    return result


def _page(reply, count, project, *, offset, limit):
    """Use the same offset for the co-paged lists returned by project(index)."""
    reply.update(offset=offset, next_offset=None, truncated=False)
    end = min(count, offset + limit)
    index = offset
    while index < end:
        pairs = project(index)
        for key, item in pairs:
            reply[key].append(item)
        if _size(reply) > _PAGE_BYTES:
            for key, _ in pairs:
                reply[key].pop()
            break
        index += 1
    _cap_page(reply, offset, index - offset, count)
    return reply


def _file_identity(path):
    info = path.stat()
    if not path.is_file() or not 0 < info.st_size <= MAX_FILE_BYTES:
        raise ValueError("请选择 1 字节到 40 MiB 的本地工程文件。")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _archive_info(raw):
    """Get only visible member counts, including archives with encrypted data."""
    if raw.startswith(b"PK"):
        try:
            with ZipFile(BytesIO(raw)) as archive:
                return "zip", len(archive.infolist())
        except BadZipFile:
            return "zip", None
    from py7zr import SevenZipFile
    from py7zr.exceptions import ArchiveError, PasswordRequired
    try:
        with SevenZipFile(BytesIO(raw)) as archive:
            return "7z", len(archive.getnames())
    except (ArchiveError, PasswordRequired, OSError, ValueError):
        return "7z", None


def _sfc_inventory(container):
    from gx3.container import read_database
    from gx3.models import GX3FormatError

    count, unreadable = 0, False
    for member in container.with_suffix("_SFCDB.db"):
        try:
            with read_database(container.members[member], member) as db:
                tables = [row[0] for row in db.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                for table in tables:
                    quoted = '"' + table.replace('"', '""') + '"'
                    count += db.execute(f"SELECT EXISTS(SELECT 1 FROM {quoted})").fetchone()[0]
        except GX3FormatError:
            unreadable = True
    return count, unreadable


def _st_context(project):
    """Bind only declarations with a witnessed group and an exact POU name."""
    from gx3.labels import label_group_names

    context = dict(globals=[], structures=[], pous=[])
    groups = project["labels"].get("groups", {})
    group_names = label_group_names(groups)
    for group in groups.values():
        scope = group["scope"]
        owner = group_names.get(group["LabelID"])
        declarations = [dict(name=row["name"], data_type=row["type"], device=row["device"], class_name=row["class"])
                        for row in group["rows"] if row["RowID"] != -1 and row["name"] and row["type"]]
        if scope == "global":
            context["globals"].append(dict(declarations=declarations))
        elif scope == "struct" and owner:
            context["structures"].append(dict(name=owner, members=declarations, status="available"))
        elif scope in {"local", "function", "function_block"} and owner:
            matches = [row for row in project["sources"] if row["name"].casefold() == owner.casefold()]
            if len(matches) == 1:
                source = matches[0]
                context["pous"].append(dict(program=source["member"], name=source["name"], language=source["language"].lower(),
                                            kind="program" if scope == "local" else scope, declarations=declarations))
    return context


def _declaration_rows(project):
    from gx3.labels import label_group_names

    groups = project["labels"].get("groups", {})
    owners = label_group_names(groups)
    return [dict(scope=group["scope"], group_id=group["LabelID"], owner=owners.get(group["LabelID"]),
                 name=_short(row["name"], 128), data_type=_short(row["type"], 180),
                 class_name=row["class"] or None, device=row["device"] or None,
                 initial=_short(row["initial"], 128) or None, comment=_short(row["comment"], 130) or None,
                 dimensions=row["dimensions"])
            for group in groups.values() for row in group["rows"] if row["RowID"] > 0 and row["name"]]


def _compile_state(source):
    if source["language"] == "LD":
        blocks = source.get("blocks", ())
        if any(row["compile_state"] == "stale" for row in blocks):
            return "stale"
        if blocks:
            return "translated"
    return source.get("compile_state", "unconfirmed_offline")


def _source_summary(source, index):
    blocks = source.get("blocks", ())
    inline = source.get("inline_st", {})
    sheets = source.get("worksheets", ())
    member = source["member"]
    data = dict(source_id=member if len(member) <= 160 else f"source:{index}", member=_short(member, 160),
                pou=_short(source["name"], 130),
                language=source["language"], kind=source.get("kind", "unknown"),
                compile_state=_compile_state(source), analysis_state=_state(source["analysis_state"], 1))
    if source["language"] == "LD":
        data.update(rung_count=sum(row["kind"] == "rung" for row in blocks), block_count=len(blocks),
                    inline_st_count=len(inline), nonempty_inline_st_count=sum(bool(b["source"].strip()) for b in inline.values()))
    elif source["language"] == "ST":
        data.update(block_count=len(blocks), nonempty_block_count=sum(bool(b["source"].strip()) for b in blocks))
    elif source["language"] == "FBD":
        data.update(worksheet_count=len(sheets), nonempty_worksheet_count=sum(bool(s["nodes"]) for s in sheets),
                    fbd_edge_count=sum(len(s["edges"]) for s in sheets),
                    unresolved_fbd_edge_count=sum(len(s["unresolved_edges"]) for s in sheets))
    return data


def _reference(ref):
    fields = ("member", "pou", "language", "block", "pos", "operator", "device", "symbol",
              "access", "address_uncertain", "line", "column", "comment")
    return {key: _short(ref[key]) for key in fields if key in ref}


def _diagnostic(row):
    return dict(code=row["code"], severity=row["severity"], message=_short(row["message"], 145),
                line=row.get("line"), column=row.get("column"))


class _Snapshot:
    def __init__(self, project, created, path, identity):
        self.ref = uuid.uuid4().hex
        self.project = project
        self.created, self.path, self.identity = created, path, identity
        self.static_checks = {}
        self.sources = [_source_summary(source, index) for index, source in enumerate(project["sources"])]
        self.comments = {}
        for row in project["comments"]:
            self.comments.setdefault(row["device"], row["text"])
        container = project.pop("container")
        self.archive_format, self.visible_member_count = container.kind, len(container.members)
        self.comment_member_count = len(container.with_suffix("_DC.db"))
        self.sfc_tables, self.sfc_unreadable = _sfc_inventory(container)
        self.unknown_codes = (sum(str(row["device"]).startswith("unknown_devcode:") for row in project["comments"])
                              + sum(row["prefix"].startswith("unknown_devcode:") for row in project["memory"]))
        self.text_chunks = {}

    @cached_property
    def xref(self):
        from gx3.analysis import build_gx3_xref
        return build_gx3_xref(self.project)

    @cached_property
    def lint(self):
        from gx3.analysis import lint_gx3_project
        return lint_gx3_project(self.project, xref=self.xref)

    @cached_property
    def references_by_language(self):
        return dict(Counter(ref["language"] for ref in self.xref["references"]))

    @cached_property
    def st_references(self):
        blocks = defaultdict(list)
        for ref in self.xref["references"]:
            if ref["language"] in {"ST", "Inline ST"}:
                blocks[ref["member"], ref["language"], ref["block"]].append(ref)
        return blocks

    @cached_property
    def st_context(self):
        return _st_context(self.project)

    @cached_property
    def observed_devices(self):
        return frozenset(ref["device"] for ref in self.xref["references"]
                         if ref["device"] and not ref.get("address_uncertain")) | frozenset(
                             device for device in self.comments if device and not device.startswith("unknown_devcode:"))

    def static_check(self, source, block, kind):
        from plc.st_validation import inspect_st_program
        from plc.target_identity import PLATFORM_GXWORKS3, target_platform

        key = source["member"], kind, block["id"]
        if key not in self.static_checks:
            cpu = self.project["cpu"]
            if target_platform(cpu) != PLATFORM_GXWORKS3:
                result = dict(status="unverified", syntax="unverified", dialect=None, findings=[
                    dict(code="GX3_CPU_UNKNOWN", severity="unverified", message="CPU 无可用的 GX3 ST 方言配置。")])
            else:
                result = inspect_st_program(block["source"], plc_model=cpu, language=kind, project_context={
                    **self.st_context, "selected_source": dict(program=source["member"], name=source["name"])})
            findings = result["findings"]
            self.static_checks[key] = dict(status=result["status"], syntax=result["syntax"], dialect=result["dialect"],
                                           diagnostic_count=len(findings), diagnostics=[
                                               _diagnostic(row) for row in findings[:3]])
        return self.static_checks[key]

    def boundary(self, *extra):
        messages = [_OFFLINE]
        if self.project["non_native_comment_members"]:
            messages.append(NON_NATIVE_COMMENT_WARNING)
        if self.comment_member_count > 1:
            messages.append(f"归档含多个 `_DC.db` 成员（共 {self.comment_member_count} 个）。同一软元件可能有多份注释，"
                            "GX Works3 实际显示的注释需以原生结果为准。")
        if self.project["compile_state"] == "stale":
            messages.append("归档含脏网络（stale），现有编译产物可能落后于源码。")
        if self.unknown_codes:
            messages.append(f"存在 {self.unknown_codes} 条未知 DevCode 记录，设备范围仅部分可识别。")
        if "FBD" in self.references_by_language or any(s["language"] == "FBD" for s in self.sources):
            messages.append(_FBD)
        if self.sfc_unreadable or any(s["language"] == "SFC" for s in self.sources):
            messages.append("SFC 的步、转移、执行顺序均未验证。")
        messages.extend(extra)
        return messages

    def base(self, state, *extra):
        if any(reason.startswith(("LD ", "Unsupported LD", "Unbound inline ST", "Missing inline ST"))
               for reason in state.reasons):
            extra += ("部分梯形图语义超出离线解码范围，具体限制见 analysis_state.reasons。",)
        return dict(gx3_ref=self.ref, status="inspected", cpu=_short(self.project["cpu"], 100),
                    analysis_state=_state(state), evidence_boundary=self.boundary(*extra))


def _unavailable(status, archive_format=None, visible_member_count=None):
    message = _PROTECTED if status == "protected" else "工程容器无法读取或无法识别，程序内容和编译态未验证。"
    return dict(gx3_ref=None, status=status, archive_format=archive_format, visible_member_count=visible_member_count,
                cpu=None, unit_id=None, target_platform="gx3", compile_state="unavailable", dirty_rung_count=None,
                languages=[], execution_programs=[], sources=[], total_sources=None, total_execution_programs=None,
                counts=None, xref_summary_by_language={}, analysis_state=dict(status="unreadable", reasons=[message], total_reasons=1),
                evidence_boundary=[message], next_actions=[], offset=0, next_offset=None, truncated=False)


class GX3Inspection:
    def __init__(self, clock, ttl):
        self.clock, self.ttl = clock, ttl
        self.entries = {}
        self.lock = RLock()

    def load(self, *, path=None, data_base64=None, gx3_ref=None):
        if sum(value is not None for value in (path, data_base64, gx3_ref)) != 1:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "请只提供一种工程输入。")
        with self.lock:
            now = self.clock()
            self.entries = {key: item for key, item in self.entries.items() if now - item.created <= self.ttl}
            if gx3_ref is not None:
                if gx3_ref in self.entries:
                    return self.entries[gx3_ref]
                raise ToolPreconditionError("STALE_GX3_REF", "当前会话中的 gx3_ref 不存在或已过期，请重新检查工程。",
                                            next_actions=({"tool": "inspect_gx3_project"},))
            identity = None
            try:
                if path is not None:
                    path = Path(path).expanduser().resolve(strict=True)
                    if path.suffix.casefold() not in {".gx3", ".gxw"}:
                        raise ValueError("请选择 .gx3 工程文件。")
                    identity = _file_identity(path)
                    for entry in self.entries.values():
                        if entry.path == path and entry.identity == identity:
                            return entry
                    with path.open("rb") as stream:
                        raw = stream.read(MAX_FILE_BYTES + 1)
                    if _file_identity(path) != identity:
                        raise ValueError("工程在读取时发生变化，请重试。")
                else:
                    if len(data_base64) > MAX_BASE64_LENGTH:
                        raise ValueError("工程超过 40 MiB。")
                    raw = base64.b64decode(data_base64, validate=True)
                if not 0 < len(raw) <= MAX_FILE_BYTES:
                    raise ValueError("请选择 1 字节到 40 MiB 的工程。")
            except (OSError, ValueError) as error:
                raise ToolPreconditionError("INVALID_ARGUMENTS", _short(str(error), 250)) from error
            return self._load_raw(raw, path, identity)

    def preview(self, raw):
        """Parse a pending output without consuming a session reference."""
        if not 0 < len(raw) <= MAX_FILE_BYTES:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "请选择 1 字节到 40 MiB 的工程。")
        return self._load_raw(raw, None, None, register=False)

    def project_bytes(self, entry):
        if entry.path is None:
            return entry.raw
        try:
            with entry.path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
            if _file_identity(entry.path) == entry.identity:
                return raw
        except (OSError, ValueError):
            pass
        raise ToolPreconditionError("STALE_GX3_REF", "来源文件在盘点后发生变化，请按 path 重新读取。",
                                    next_actions=({"tool": "inspect_gx3_project", "arguments": {"path": str(entry.path)}},))

    def register_output(self, entry, path, compile_state):
        entry.path, entry.identity = path, _file_identity(path)
        entry.project["compile_state"] = compile_state
        with self.lock:
            self._register(entry)

    def _load_raw(self, raw, path, identity, *, register=True):
        from gx3.models import GX3FormatError, GX3ProtectionError
        from gx3.offline_project import read_gx3_project

        kind = detect_project_container(raw)
        if kind == "gxw":
            action = {"tool": "inspect_gxw_project"}
            if path is not None and path.suffix.casefold() == ".gxw":
                action["arguments"] = {"path": str(path)}
            raise ToolPreconditionError("GXW_PROJECT_USE_GXW_TOOL", "检测到 GX Works2 容器，请使用 inspect_gxw_project。",
                                        next_actions=(action,))
        if kind != "gx3":
            return _unavailable("unrecognized_container")
        try:
            project = read_gx3_project(raw)
        except GX3ProtectionError:
            return _unavailable("protected", *_archive_info(raw))
        except GX3FormatError:
            return _unavailable("unreadable", *_archive_info(raw))
        entry = _Snapshot(project, self.clock(), path, identity)
        if register:
            if path is None:
                entry.raw = raw
            self._register(entry)
        return entry

    def _register(self, entry):
        while len(self.entries) >= 4:
            self.entries.pop(next(iter(self.entries)))
        self.entries[entry.ref] = entry

    def inspect_gx3_project(self, *, path=None, data_base64=None, offset=0, limit=12, include_declarations=False):
        entry = self.load(path=path, data_base64=data_base64)
        if isinstance(entry, dict):
            return entry
        project, sources = entry.project, entry.sources
        programs = project["metadata"]["programs"]
        languages = sorted({row["language"] for row in sources} |
                           ({"Inline ST"} if any(row.get("inline_st_count") for row in sources) else set()))
        def sum_count(key):
            return sum(row.get(key, 0) for row in sources)

        counts = dict(sources=len(sources), labels=sum(len(g["rows"]) for g in project["labels"].get("groups", {}).values()),
                      comments=len(project["comments"]), memory_segments=len(project["memory"]),
                      fbd_worksheets=sum_count("worksheet_count"), fbd_nonempty_worksheets=sum_count("nonempty_worksheet_count"),
                      fbd_edges=sum_count("fbd_edge_count"), fbd_unresolved_edges=sum_count("unresolved_fbd_edge_count"),
                      sfc_tables_with_rows=entry.sfc_tables, unknown_devcode_rows=entry.unknown_codes,
                      st_blocks=sum_count("nonempty_block_count"), inline_st_blocks=sum_count("nonempty_inline_st_count"))
        device = next((ref["device"] for ref in entry.xref["references"]
                       if ref["device"] and ref["access"] in _WRITES and not ref.get("address_uncertain")), "Y0")
        actions = [
            dict(tool="trace_gx3_device", arguments=dict(gx3_ref=entry.ref, device=device)),
            dict(tool="lint_gx3_project", arguments=dict(gx3_ref=entry.ref)),
        ]
        if source := next((row for row in sources if row["language"] in {"LD", "ST", "FBD"}), None):
            actions.insert(0, dict(tool="read_gx3_source", arguments=dict(gx3_ref=entry.ref, source=source["source_id"])))
        execution_programs = _part(programs, 20, lambda name: _short(name, 160), budget=600)
        reply = dict(entry.base(project["analysis_state"]), archive_format=entry.archive_format,
                     visible_member_count=entry.visible_member_count, unit_id=project["metadata"]["unit_id"],
                     target_platform="gx3", compile_state=project["compile_state"], dirty_rung_count=len(project["dirty_rungs"]),
                     languages=languages, execution_programs=execution_programs, sources=[], total_sources=len(sources),
                     total_execution_programs=len(programs), counts=counts,
                     xref_summary_by_language=entry.references_by_language, next_actions=actions)

        declarations = _declaration_rows(project) if include_declarations else ()
        if include_declarations:
            reply.update(declarations=[], total_declarations=len(declarations))

        def row(index):
            if index < len(sources):
                return [("sources", sources[index])]
            return [("declarations", declarations[index - len(sources)])]

        return _page(reply, len(sources) + len(declarations), row, offset=offset, limit=limit)

    def read_gx3_source(self, *, source, gx3_ref=None, path=None, kind="auto", offset=0, limit=20, detail_offset=0):
        entry = self.load(gx3_ref=gx3_ref, path=path)
        if isinstance(entry, dict):
            return entry
        pou, summary = _select_source(entry, source, kind)
        kind = pou["language"].lower() if kind == "auto" else kind
        state = pou["analysis_state"]
        boundaries = ("所选来源的内容不可读或未受支持，不能从空回执推断程序为空。",) if state.status in {
            "unreadable", "unsupported"} else ()
        reply = dict(entry.base(state, *boundaries), source_id=summary["source_id"], pou=summary["pou"],
                     kind=kind, compile_state=_compile_state(pou), items=[])
        if detail_offset and kind not in {"ld", "fbd"}:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "detail_offset 仅用于续读单个 LD 或 FBD 条目。")
        if kind == "ld":
            rows = [row for row in pou.get("blocks", ()) if row["kind"] != "end"]
            summary_ids = list(pou.get("inline_st", {}))
            reply["inline_st_summary"] = dict(count=len(summary_ids), ids=summary_ids[:10],
                                              truncated=len(summary_ids) > 10)
            compact = lambda row: _rung(entry, row, detail_offset)
        elif kind == "fbd":
            rows = pou.get("worksheets", ())
            compact = lambda row: _worksheet(row, detail_offset)
        else:
            cache_key = pou["member"], kind
            if cache_key not in entry.text_chunks:
                entry.text_chunks[cache_key] = [(block, chunk) for block in _st_blocks(pou, kind)
                                                for chunk in _chunks(block["source"])]
            rows = entry.text_chunks[cache_key]
            compact = lambda row: _st_item(entry, pou, kind, *row)
            reply["total_blocks"] = len(_st_blocks(pou, kind))
            reply["offset_unit"] = "text_chunk"
        reply["total_items"] = len(rows)
        def row(index):
            return [("items", dict(compact(rows[index]), item_offset=index))]

        return _page(reply, len(rows), row, offset=offset, limit=1 if detail_offset else limit)

    def trace_gx3_device(self, *, device, gx3_ref=None, path=None, max_depth=6, max_writers=15, offset=0):
        from gx3.analysis import trace_gx3_device
        from gx3.devices import canonical_device

        entry = self.load(gx3_ref=gx3_ref, path=path)
        if isinstance(entry, dict):
            return entry
        target = canonical_device(entry.project["cpu"], device)
        if target is None:
            raise ToolPreconditionError("INVALID_GX3_DEVICE", "该设备地址无法按此工程的 CPU 规范化。")
        trace = trace_gx3_device(entry.project, target, xref=entry.xref, max_depth=max_depth,
                                 max_writers=max_writers, writer_offset=offset)
        refs = entry.xref["devices"].get(target, ())
        owners = sorted({ref["pou"] for ref in refs if ref.get("pou")})
        target_counts = dict(Counter(ref["language"] for ref in refs))
        reply = dict(entry.base(trace["analysis_state"], _TRACE), device=target, comment=_short(trace["comment"]),
                     xref_counts_by_language=dict(project=entry.references_by_language, target=target_counts),
                     target_references=dict(total=len(refs), access_counts=dict(Counter(r["access"] for r in refs)),
                                            read_count=sum(r["access"] in {"read", "read_write"} for r in refs),
                                            write_count=trace["writer_count"],
                                            total_pous=len(owners), pous=[_short(owner, 110) for owner in owners[:8]],
                                            languages=sorted(target_counts)),
                     writer_count=trace["writer_count"], writers=[], unresolved_path_count=trace["unresolved_path_count"])
        reply["writers"] = _part(trace["writers"], max_writers, _writer, budget=_PAGE_BYTES - _size(reply) - 100)
        _cap_page(reply, offset, len(reply["writers"]), trace["writer_count"])
        reply["detail_truncated"] = any(w["truncated"] for w in reply["writers"])
        return reply

    def read_gx3_simulator_devices(self, *, devices, gx3_ref=None, path=None, timeout=90):
        from application.gx3_authoring import _compile_action, _native_adapter
        from gxworks3.adapter import GxWorks3Error, simulator_device_plan

        entry = self.load(gx3_ref=gx3_ref, path=path)
        if isinstance(entry, dict):
            if entry["status"] == "protected":
                raise ToolPreconditionError("GX3_PROTECTED", "工程容器受保护，请在 GX Works3 中查看该工程的 Simulator3 诊断。")
            raise ToolPreconditionError("GX3_UNREADABLE", "请提供可读的 .gx3 工程。")
        compile_action = _compile_action(entry)
        compile_action["mode"] = "local"
        if entry.path is not None:
            compile_action["arguments"].pop("gx3_ref")
            compile_action["arguments"]["path"] = str(entry.path)
        if entry.project["compile_state"] == "stale":
            raise ToolPreconditionError("GX3_SIMULATOR_REQUIRES_COMPILE", "工程含未编译的修改。",
                                        next_actions=(compile_action,))
        if type(timeout) is not int or not 15 <= timeout <= 180:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "timeout 须为 15 到 180 秒的整数。")
        cpu = entry.project["cpu"]
        try:
            plan = simulator_device_plan(cpu, devices)
        except GxWorks3Error as error:
            raise ToolPreconditionError(error.code, str(error)) from error

        raw = self.project_bytes(entry)
        with _native_adapter() as adapter:
            result = adapter.read_simulator3_devices(raw, tuple(plan), plc_model=cpu, timeout=timeout)
        if result.code == "uncompiled_project":
            raise ToolPreconditionError("GX3_SIMULATOR_REQUIRES_COMPILE", "GX Works3 确认该工程尚未编译。",
                                        next_actions=(compile_action,))
        sample = result.simulation
        cpu_diagnostics = sample.diagnostics
        values = dict(zip(sample.devices, sample.values)) if sample.status == "passed" else {}
        details = {address: dict(comment=None, value_encoding="uint16" if plan[address][1] is None else "bit_0_or_1")
                   for address in values}
        remaining = 4700 - _size(details)
        for address, detail in details.items():
            comment = _short(entry.comments.get(address), 130)
            if comment and remaining > 8:
                while _size(comment) > remaining and len(comment) > 1:
                    comment = _short(comment, max(1, len(comment) // 2))
                detail["comment"] = comment
                remaining -= _size(comment)
        reply = dict(cpu=cpu, status=result.status, code=result.code, values=values, device_details=details,
                    simulation=dict(active=sample.active, already_running=sample.already_running, stopped=sample.stopped,
                                    run_status=cpu_diagnostics.run_status if cpu_diagnostics else None,
                                    error_code=cpu_diagnostics.error_code if cpu_diagnostics else None,
                                    diagnostics=dict(sd0=cpu_diagnostics.sd0, sd203=cpu_diagnostics.sd203,
                                                     k4sm0=cpu_diagnostics.k4sm0, k4sm400=cpu_diagnostics.k4sm400,
                                                     sm0=bool(cpu_diagnostics.k4sm0 & 1), sm1=bool(cpu_diagnostics.k4sm0 & 2),
                                                     sm403=cpu_diagnostics.sm403) if cpu_diagnostics else None),
                    evidence_boundary=["仅隔离 Simulator3 只读采样，未写入外部激励，不等同于现场物理 PLC 运行。"])
        if result.status == "failed" and result.worker is not None:
            worker = result.worker
            failure = next((call for call in worker.calls if call.hresult < 0 or call.return_code not in {None, 0}), None)
            if failure is None and cpu_diagnostics is not None:
                failure = worker.call("ReadDeviceRandom", phase="diagnostics")
            reply["native_diagnostic"] = dict(
                message=_short(worker.message, 240) or None,
                method=failure.method if failure else None,
                hresult=failure.hresult if failure else None,
                return_code=failure.return_code if failure else None,
            )
        return reply

    def lint_gx3_project(self, *, gx3_ref=None, path=None, include_st_validation=True, max_findings=40, offset=0):
        from copy import deepcopy
        entry = self.load(gx3_ref=gx3_ref, path=path)
        if isinstance(entry, dict):
            return entry
        project = entry.project
        lint = entry.lint
        reply = dict(entry.base(lint["analysis_state"]), compile_state=project["compile_state"],
                     dirty_rung_count=len(project["dirty_rungs"]), absence_checks=lint["absence_checks"],
                     finding_count=len(lint["findings"]), findings=[])
        if include_st_validation:
            reply["st_validation"] = _lint_st(entry)
        reply["findings"] = _part(lint["findings"][offset:offset + max_findings], max_findings, _lint_finding,
                                  budget=_PAGE_BYTES - _size(reply) - 100)
        _cap_page(reply, offset, len(reply["findings"]), reply["finding_count"])
        return deepcopy(reply)


def _cap_page(reply, offset, delivered, total):
    next_offset = offset + delivered
    truncated = next_offset < total
    if truncated and not delivered:
        raise ToolPreconditionError("GX3_PAGE_ITEM_TOO_LARGE", "当前条目的摘要超出回执上限，无法生成可续读页。")
    reply.update(offset=offset, next_offset=next_offset if truncated else None, truncated=truncated)


def _select_source(entry, selector, kind):
    sources = entry.project["sources"]
    key = selector.casefold()
    pairs = list(zip(sources, entry.sources))
    candidates = [(source, summary) for source, summary in pairs if key in (
        source["member"].casefold(), source["name"].casefold(), summary["source_id"].casefold())]
    programs = entry.project["metadata"]["programs"]
    if not candidates and len(programs) == 1 and programs[0].casefold() == key:
        candidates = [(source, summary) for source, summary in pairs
                      if source.get("kind") == "PROGRAM" or source["language"] in {"LD", "FBD"}]
    supported = {"LD", "ST", "FBD"} if kind == "auto" else {"LD" if kind == "inline_st" else kind.upper()}
    matches = [(source, summary) for source, summary in candidates if source["language"] in supported]
    if len(matches) == 1:
        return matches[0]
    choices = [summary for _, summary in matches] if matches else entry.sources
    available = _part(choices, 12, lambda row: {k: _short(row[k], 200) for k in ("source_id", "pou", "language")})
    if len(matches) > 1:
        code, message = "GX3_SOURCE_AMBIGUOUS", "有多个同名来源，请使用清单中的 source_id。"
    elif candidates:
        code, message = "GX3_SOURCE_KIND_UNAVAILABLE", "该来源没有请求的语言，或该语言的存储尚未验证。"
    else:
        code, message = "GX3_SOURCE_NOT_FOUND", "找不到该 POU 或 member，请使用清单中的 source_id。"
    raise ToolPreconditionError(code, message, details=dict(sources=available, total_sources=len(choices),
                                                            truncated=len(available) < len(choices)),
                                next_actions=({"tool": "inspect_gx3_project"},))


def _cell(entry, cell):
    operands = []
    for operand in cell["operands"][:8]:
        device = operand.get("device")
        uncertain = operand.get("address_uncertain", False)
        item = dict(kind=operand["kind"], device=device, access=operand.get("access"),
                    comment=None if uncertain or device is None else _short(entry.comments.get(device), 85),
                    address_uncertain=uncertain)
        if operand["kind"] == "constant":
            item.update(constant=operand.get("value"), literal_uncertain=operand.get("literal_uncertain", False))
        if operand["kind"] in {"pointer", "label"}:
            item["symbol"] = _short(operand["symbol"], 100)
        if index := operand.get("index_device"):
            item["index_device"] = index
        operands.append(item)
    return dict(pos=cell["pos"], kind=cell["kind"], operator=_short(cell.get("operator"), 70),
                polarity=cell.get("polarity"), edge=cell.get("edge"), operands=operands,
                total_operands=len(cell["operands"]))


def _rung(entry, rung, detail_offset=0):
    if "comment" in rung:
        text = rung["comment"]
        end = len(text)
        while end > detail_offset and _size(text[detail_offset:end]) > 3300:
            end = (detail_offset + end) // 2
        return dict(id=_short(rung["id"]), pos=rung["pos"], kind="statement", comment=text[detail_offset:end],
                    statement_storage=rung["statement_storage"], compile_state=rung["compile_state"],
                    analysis_state=_state(rung["analysis_state"], 2), detail_offset=detail_offset,
                    next_detail_offset=end if end < len(text) else None, truncated=end < len(text))
    cells = rung["cells"]
    items = _part(cells[detail_offset:detail_offset + 24], 24, lambda cell: _cell(entry, cell), budget=2300)
    end = detail_offset + len(items)
    inline_ids = list(dict.fromkeys(cell["inline_id"] for cell in cells if cell.get("inline_id")))
    return dict(id=_short(rung["id"]), pos=rung["pos"], kind=rung["kind"], compile_state=rung["compile_state"],
                dimensions=rung.get("dimensions"), cells=items, total_cells=len(cells), inline_st_ids=inline_ids[:8],
                **({"pointer_labels": rung["pointer_labels"][:8]} if rung.get("pointer_labels") else {}),
                total_inline_st_ids=len(inline_ids), analysis_state=_state(rung["analysis_state"], 2),
                detail_offset=detail_offset, next_detail_offset=end if end < len(cells) else None,
                truncated=end < len(cells) or len(inline_ids) > 8)


def _fbd_node(row):
    return dict(local_id=_short(row["local_id"], 64), kind=_short(row["kind"], 64),
                expression=_short(row.get("symbol"), 100), type_name=_short(row.get("type_name"), 90),
                instance_name=_short(row.get("instance_name"), 90), canvas_index=row["canvas_index"],
                position=row["position"], width=row["width"], height=row["height"],
                execution_order=row["execution_order"], negated=row.get("negated", False),
                edge=row.get("edge"), storage=row.get("storage"))


def _worksheet(sheet, detail_offset=0):
    def node(row):
        return dict(_fbd_node(row), ports=[dict(name=_short(port["formal_parameter"], 90),
                   direction=port["direction"], anchor=port["anchor"]) for port in row["ports"]])

    def edge(row):
        return dict(from_local_id=_short(row["source"], 64), to_local_id=_short(row["target"], 64),
                    formal_parameter=_short(row["source_port"], 90), target_parameter=_short(row["target_port"], 90),
                    canvas_index=row["canvas_index"], resolved=row["resolved"], positions=row["positions"],
                    source_anchor=row["source_anchor"], target_anchor=row["target_anchor"])

    result = dict(nodes=[], edges=[])
    total = max(len(sheet["nodes"]), len(sheet["wires"]))
    budget = 2400
    index = detail_offset
    for index in range(detail_offset, min(total, detail_offset + 100)):
        pairs = [(key, compact(rows[index])) for key, rows, compact in (
            ("nodes", sheet["nodes"], node), ("edges", sheet["wires"], edge)) if index < len(rows)]
        budget -= sum(_size(item) + 1 for _, item in pairs)
        if budget < 0:
            if index > detail_offset:
                break
            for key, item in pairs:
                field = "ports" if key == "nodes" else "positions"
                item[f"total_{field}"] = len(item[field])
                item[field] = item[field][:8]
        for key, item in pairs:
            result[key].append(item)
    else:
        index = min(total, detail_offset + 100)
    kinds = Counter(row["kind"] for row in sheet["nodes"])
    next_detail = index if index < total else None
    return dict(result, id=_short(sheet["id"]), total_nodes=len(sheet["nodes"]), total_wires=len(sheet["wires"]),
                canvases=sheet["canvases"],
                total_edges=len(sheet["edges"]), unresolved_edge_count=len(sheet["unresolved_edges"]),
                node_counts_by_kind={_short(key, 70): count for key, count in kinds.most_common(12)},
                detail_offset=detail_offset, next_detail_offset=next_detail, truncated=next_detail is not None,
                analysis_state=dict(status="partial", reasons=[_FBD], total_reasons=1))


def _st_blocks(source, kind):
    return source.get("inline_st", {}).values() if kind == "inline_st" else source.get("blocks", ())


def _chunks(text):
    """Return line-aligned chunks, splitting individual long lines without dropping text."""
    start, line, column = 0, 1, 1
    while start < len(text):
        end = min(start + 620, len(text))
        while _size(text[start:end]) > 1950:
            end = (start + end) // 2
        if end < len(text):
            last_break = text.rfind("\n", start, end)
            if last_break >= start:
                end = last_break + 1
        chunk = text[start:end]
        newlines = chunk.count("\n")
        yield chunk, line, column, line + newlines
        if newlines:
            line += newlines
            column = len(chunk.rsplit("\n", 1)[1]) + 1
        else:
            column += len(chunk)
        start = end
    if not text:
        yield "", 1, 1, 1


def _st_item(entry, pou, kind, block, chunk):
    text, line, column, end_line = chunk
    refs = entry.st_references.get((pou["member"], "Inline ST" if kind == "inline_st" else "ST", block["id"]), ())
    end_column = len(text.rsplit("\n", 1)[-1]) + 1 if end_line != line else column + len(text)
    matches = [row for row in refs if (line, column) <= (row["line"], row["column"]) < (end_line, end_column)]
    projected = _part(matches, 6, _reference, budget=1050)
    result = dict(id=_short(block["id"]), pos=block["pos"], source=text, line_start=line, column_start=column,
                  line_end=end_line - int(text.endswith("\n")), references=projected, total_references=len(matches),
                  total_block_references=len(refs), truncated=len(projected) < len(matches),
                  static_check=entry.static_check(pou, block, kind), analysis_state=_state(block["analysis_state"], 2))
    if kind == "inline_st":
        result["rung_ids"] = block["rung_ids"][:6]
        result["total_rung_ids"] = len(block["rung_ids"])
    return result


def _trace_link(trace, budget=640):
    writers = trace.get("writers", ())
    item = dict(device=trace["device"], comment=_short(trace.get("comment"), 75),
                writer_count=trace.get("writer_count", len(writers)))
    if trace.get("cycle"):
        item["cycle"] = True
    if writers:
        item["writers"] = [_writer(writers[0], budget=max(0, budget - _size(item) - 45))]
    if trace.get("truncated") or len(writers) > 1 or any(w.get("truncated") for w in item.get("writers", ())):
        item["truncated"] = True
    return item


def _condition_upstream(result, tree, remaining):
    """Use spare bytes for upstream details after reserving the immediate contacts."""
    for row, item in zip(tree["contacts"], result["contacts"]):
        upstream = row.get("upstream")
        if not upstream or not (upstream.get("writer_count") or upstream.get("cycle") or upstream.get("truncated")):
            continue
        compact = dict(device=upstream["device"], truncated=True)
        if remaining >= 160:
            detail = _trace_link(upstream, remaining - 12)
            if _size(detail) + 12 <= remaining:
                compact = detail
        cost = _size(compact) + 12
        if cost <= remaining:
            item["upstream"] = compact
            remaining -= cost
        if "upstream" not in item or compact.get("truncated"):
            result["truncated"] = True
    return remaining


def _condition(tree, budget=1150, *, upstream=True):
    if tree["operator"] == "parallel":
        paths = _part(tree["paths"], 4, lambda row: _condition(row, budget - 100, upstream=False),
                      budget=max(0, budget - 85))
        if upstream:
            remaining = budget - 85 - _size(paths)
            for path, row in zip(paths, tree["paths"]):
                remaining = _condition_upstream(path, row, remaining)
        return dict(operator="parallel", paths=paths, total_paths=len(tree["paths"]), truncated=len(paths) < len(tree["paths"])
                    or any(path["truncated"] for path in paths))

    def contact(row):
        item = dict(device=row["device"], polarity=row["polarity"], pos=row["pos"], comment=_short(row.get("comment"), 90))
        for name in ("edge", "comparison", "comparison_data_type"):
            if name in row:
                item[name] = row[name]
        if "operands" in row:
            item["operands"] = [{key: _short(value, 85) for key, value in operand.items() if key != "upstream"}
                                for operand in row["operands"]]
        return item

    contacts = _part(tree["contacts"], 16, contact, budget=max(0, budget - 65))
    result = dict(operator="series", contacts=contacts, total_contacts=len(tree["contacts"]),
                  truncated=len(contacts) < len(tree["contacts"]))
    if upstream:
        _condition_upstream(result, tree, budget - _size(result))
    return result


def _writer(row, budget=1550):
    item = _reference(row)
    device = item.pop("device", None)
    if item.get("symbol") == device:
        item.pop("symbol", None)
    if budget < 280:
        return dict(pou=_short(row.get("pou"), 64), language=row["language"], block=_short(row.get("block"), 64),
                    truncated=bool(row["enable_paths"] or row.get("inputs")))

    def path(value):
        condition = value["condition"]
        unresolved = value.get("unresolved_paths", ())
        return dict(rung=_short(value["rung"]), condition=None if condition is None else _condition(condition, budget - 280),
                    unresolved_paths=_part(unresolved, 3, lambda part: dict(position=part["position"],
                                                                           reason=_short(part["reason"], 85)), budget=250),
                    unresolved_path_count=len(unresolved))

    paths = row["enable_paths"]
    raw_inputs = row.get("inputs", ())
    inputs = [ref for ref in raw_inputs if isinstance(ref, dict)]
    if len(inputs) != len(raw_inputs):
        item["unbound_input_symbols"] = [_short(ref, 65) for ref in raw_inputs if isinstance(ref, str)][:5]
    item["enable_paths"] = _part(paths, 6, path, budget=max(0, budget - 130))
    item["inputs"] = _part(inputs, 6, lambda ref: _trace_link(ref, min(640, budget - 150)), budget=min(640, budget - 150))
    item["total_enable_paths"] = len(paths)
    item["total_inputs"] = len(inputs)
    item["truncated"] = (len(item["enable_paths"]) < len(paths) or len(item["inputs"]) < len(inputs)
                         or any(path["condition"] and path["condition"]["truncated"] or
                                len(path["unresolved_paths"]) < path["unresolved_path_count"] for path in item["enable_paths"]))
    if row["language"] == "ST" or row.get("guards"):
        item["condition_state"] = "unverified"
    return item


def _lint_finding(finding):
    refs = finding["references"]
    result = dict(code=finding["code"], device=finding["device"], reference_count=len(refs),
                  references=_part(refs, 3, _reference, budget=630))
    for key in ("severity", "first_read_pos", "first_write_pos", "note", "message", "rungs", "interlock",
                "guarded_branches", "unguarded_branches", "states"):
        if key in finding:
            result[key] = finding[key]
    if "comment" in finding:
        result["comment"] = _short(finding["comment"], 130)
    if "downstream_outputs" in finding:
        result["downstream_output_count"] = len(finding["downstream_outputs"])
    for key in ("downstream_outputs", "cleared_words", "reset_latches"):
        if key in finding:
            result[key] = finding[key][:32]
    return result


def _lint_st(entry):
    summary = {kind: dict(passed=0, failed=0, unverified=0, diagnostic_count=0, diagnostics=[])
               for kind in ("st", "inline_st")}
    for source in entry.project["sources"]:
        if source["language"] not in {"LD", "ST"}:
            continue
        kind = "st" if source["language"] == "ST" else "inline_st"
        result = summary[kind]
        for block in _st_blocks(source, kind):
            if kind == "inline_st" and not block["rung_ids"]:
                continue
            check = entry.static_check(source, block, kind)
            result[check["status"]] += 1
            result["diagnostic_count"] += check["diagnostic_count"]
            for diagnostic in check["diagnostics"]:
                if len(result["diagnostics"]) >= 3:
                    break
                result["diagnostics"].append(dict(diagnostic, pou=_short(source["name"], 75), block=_short(block["id"], 64)))
    return summary

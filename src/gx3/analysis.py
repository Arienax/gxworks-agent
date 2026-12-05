# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Cross-reference, trace, lint and compare offline GX3 evidence."""
from collections import defaultdict
from difflib import unified_diff
from math import isfinite

from plc.device_profiles import SOURCE_DEVICE_PROFILES

from .devices import canonical_device, format_device, split_device
from .lddb import _TESTED_GRID_CPUS
from .models import AnalysisState, project_coverage


def _comments(project):
    items = defaultdict(list)
    for row in project["comments"]:
        if row["device"] and not row["device"].startswith("unknown_devcode:"):
            items[row["device"]].append(row["text"])
    return items


def _global_aliases(project):
    aliases = {}
    for group in project["labels"].get("groups", {}).values():
        if group["scope"] == "global":
            for row in group["rows"]:
                device = canonical_device(project["cpu"], row["device"]) if row["device"] else None
                if device:
                    aliases[row["name"].upper()] = device
    return aliases


def _st_entries(project, aliases, scope, block, local_names=()):
    for ref in block["references"]:
        symbol = ref["symbol"]
        device = (canonical_device(project["cpu"], symbol) or aliases.get(symbol)) if symbol not in local_names else None
        inputs = [address for name in ref.get("inputs", ()) if name not in local_names
                  if (address := canonical_device(project["cpu"], name) or aliases.get(name))]
        yield dict(ref, **scope, block=block["id"], device=device, input_devices=inputs)


def build_gx3_xref(project):
    """Return references with their source, direction, storage origin and comment."""
    comments, aliases = _comments(project), _global_aliases(project)
    aliases_by_label = {group["LabelID"]: {row["RowID"]: row["name"] for row in group["rows"]}
                        for group in project["labels"].get("groups", {}).values()}
    references = []
    for pou in project["sources"]:
        scope = dict(pou=pou["name"], member=pou["member"], language=pou["language"])
        if pou["language"] == "LD":
            for rung in pou.get("blocks", ()):
                for cell in rung["cells"]:
                    for operand in cell["operands"]:
                        if operand["kind"] == "device":
                            references.append(dict(scope, block=rung["id"], pos=cell["pos"],
                                                   symbol=operand["device"], device=operand["device"],
                                                   access=operand["access"], operator=cell["operator"],
                                                   address_uncertain=operand["address_uncertain"],
                                                   raw_address=operand["raw_address"]))
            scope["language"] = "Inline ST"
            for block in pou.get("inline_st", {}).values():
                references.extend(_st_entries(project, aliases, dict(scope, rungs=block["rung_ids"]), block))
        elif pou["language"] == "ST":
            references.extend(entry for block in pou.get("blocks", ())
                              for entry in _st_entries(project, aliases, scope, block, {
                                  declaration.name.upper() for unit in block["units"]
                                  for declaration in unit.declarations
                              }))
        elif pou["language"] == "FBD":
            for sheet in pou.get("worksheets", ()):
                for node in sheet["nodes"]:
                    if symbol := node.get("symbol"):
                        device = aliases.get(symbol.upper()) or canonical_device(project["cpu"], symbol)
                        references.append(dict(scope, block=sheet["id"], local_id=node["local_id"],
                                               symbol=symbol, device=device, access="reference"))

    for row in project["labels"].get("allocations", ()):
        device = canonical_device(project["cpu"], row["MELSECDevice"])
        if device:
            symbol = aliases_by_label.get(row["RelatedLabelID"], {}).get(row["RelatedRowID"])
            references.append(dict(language="Label", member="LabelData.db", symbol=symbol, device=device,
                                   access="allocation", label_id=row["LabelID"], row=row["RowID"]))
    for segment in project["memory"]:
        if segment["values"] is None:
            continue
        for i, value in enumerate(segment["values"], segment["DevNo"]):
            device = format_device(project["cpu"], segment["prefix"], i)
            references.append(dict(language="DM", member=segment["member"], symbol=device, device=device,
                                   access="initial_value", value=value))
    devices = defaultdict(list)
    for ref in references:
        values = () if ref.get("address_uncertain") else comments.get(ref["device"], ())
        ref["comment"] = values[0] if values else None
        if len(values) > 1:
            ref["comments"] = values
        if ref["device"]:
            devices[ref["device"]].append(ref)
    return dict(analysis_state=project["analysis_state"], references=references, devices=dict(devices))


def _ld_conditions(rung, position, comments, cpu):
    width, height = rung["dimensions"]
    joins = set(rung.get("verticals", ()))
    if (height != 1 or joins) and (cpu not in _TESTED_GRID_CPUS or not joins or
                                  any(not 0 <= x <= width or not 0 < y < height for x, y in joins)):
        return None, [dict(position=position, reason="unverified vertical wiring")]
    outputs = defaultdict(list)
    for cell in rung["cells"]:
        x, y = cell["pos"]
        outputs[x + cell.get("width", 1), y].append(cell)
    pending = [(position, ())]
    proven = {}
    unresolved = []
    visits = 0
    while pending and visits < 4096 and len(proven) < 128:
        (column, row), contacts = pending.pop()
        visits += 1
        if column == 0:
            key = tuple(contact["pos"] for contact in contacts)
            proven.setdefault(key, dict(operator="series", contacts=list(reversed(contacts))))
            continue
        # At column x a recorded vertical at (x, y) joins rows y-1 and y.
        top = bottom = row
        while (column, top) in joins and top > 0:
            top -= 1
        while (column, bottom + 1) in joins and bottom + 1 < height:
            bottom += 1
        incoming = []
        for y in range(top, bottom + 1):
            candidates = outputs.get((column, y), ())
            if len(candidates) == 1:
                incoming.append(candidates[0])
            elif len(candidates) > 1:
                unresolved.append(dict(position=(column, y), reason="overlapping upstream cells"))
        if not incoming:
            unresolved.append(dict(position=(column, row), reason="no decoded upstream cell"))
        for cell in reversed(incoming):
            if cell["kind"] == "wire":
                pending.append((cell["pos"], contacts))
            elif cell["kind"] == "contact" and cell["polarity"] is not None:
                if any(operand.get("literal_uncertain") for operand in cell["operands"]):
                    unresolved.append(dict(position=cell["pos"], reason="unverified constant value"))
                    continue
                if any(o["kind"] == "device" and (o["address_uncertain"] or o["device"] is None)
                       for o in cell["operands"]):
                    unresolved.append(dict(position=cell["pos"], reason="unverified contact address"))
                    continue
                contact = dict(polarity=cell["polarity"], pos=cell["pos"])
                if cell.get("comparison"):
                    contact.update(device=None, comparison=cell["comparison"], operands=[
                        dict(device=o["device"], comment=next(iter(comments.get(o["device"], ())), None))
                        if o["kind"] == "device" else dict(constant=o["value"]) for o in cell["operands"]])
                else:
                    device = cell["operands"][0]["device"]
                    contact.update(device=device, comment=next(iter(comments.get(device, ())), None))
                if edge := cell.get("edge"):
                    contact["edge"] = edge
                pending.append((cell["pos"], (*contacts, contact)))
            else:
                unresolved.append(dict(position=cell["pos"], reason="unsupported upstream cell"))
    if pending:
        unresolved.append(dict(position=position, reason="ladder path expansion limit reached"))
    if rung.get("pointer_grid"):
        unresolved.append(dict(position=position, reason="unverified pointer execution scope"))
    if not proven:
        return None, unresolved
    paths = list(proven.values())
    return (paths[0] if len(paths) == 1 else dict(operator="parallel", paths=paths)), unresolved


def trace_gx3_device(project, device, *, xref=None, max_depth=64, max_writers=None, writer_offset=0):
    """Trace device writers and verified ladder enable paths, including inline ST."""
    target = canonical_device(project["cpu"], device)
    if target is None:
        raise ValueError(f"Invalid GX3 device: {device}")
    if xref is None:
        xref = build_gx3_xref(project)
    comments = _comments(project)
    rungs = {(pou["member"], rung["id"]): rung
             for pou in project["sources"] if pou["language"] == "LD"
             for rung in pou.get("blocks", ()) if rung["kind"] == "rung"}
    reasons = []
    remaining_visits = 2048

    def visit(address, seen):
        nonlocal remaining_visits
        if address in seen:
            return dict(device=address, cycle=True)
        if remaining_visits == 0:
            reasons.append("Device trace expansion limit reached")
            return dict(device=address, writers=[], truncated=True)
        remaining_visits -= 1
        if len(seen) > max_depth or len(seen) >= 64:
            if max_depth < 64:
                return dict(device=address, truncated=True, writers=[])
            reasons.append("Device trace depth exceeded")
            return dict(device=address, writers=[])
        writers = []
        refs = [ref for ref in xref["devices"].get(address, ()) if ref["access"] in {"write", "read_write"}]
        unresolved_count = 0
        for index, ref in enumerate(refs):
            include = max_writers is None or (writer_offset <= index < writer_offset + max_writers
                                               if not seen else index < 2)
            if not include and seen:
                break
            writer = dict(ref)
            targets = []
            if ref["language"] == "LD":
                targets = [(ref["block"], ref["pos"])]
            elif ref["language"] == "Inline ST":
                targets = [(key, cell["pos"]) for key in ref["rungs"]
                           for cell in rungs[ref["member"], key]["cells"]
                           if cell.get("inline_id") == ref["block"]]
            paths = []
            for key, position in targets:
                if ref.get("address_uncertain"):
                    path, unresolved = None, [dict(position=position, reason="unverified output address")]
                else:
                    path, unresolved = _ld_conditions(rungs[ref["member"], key], position, comments, project["cpu"])
                if unresolved or path is None:
                    reasons.append(f"Unresolved LD connectivity in {ref['pou']} / {key}")
                    unresolved_count += max(1, len(unresolved))
                if path and include:
                    for series in path["paths"] if path["operator"] == "parallel" else (path,):
                        for contact in series["contacts"]:
                            if contact["device"]:
                                contact["upstream"] = visit(contact["device"], seen | {address})
                            else:
                                for operand in contact["operands"]:
                                    if device := operand.get("device"):
                                        operand["upstream"] = visit(device, seen | {address})
                paths.append(dict(rung=key, condition=path, unresolved_paths=unresolved))
            if not include:
                continue
            writer["enable_paths"] = paths
            if ref.get("input_devices"):
                writer["inputs"] = [visit(key, seen | {address}) for key in ref["input_devices"]]
            writers.append(writer)
        return dict(device=address, comment=next(iter(comments.get(address, ())), None), writers=writers,
                    writer_count=len(refs), unresolved_path_count=unresolved_count,
                    truncated=len(writers) < len(refs))

    result = visit(target, set())
    result["analysis_state"] = project_coverage(
        [xref["analysis_state"], AnalysisState("partial", tuple(reasons))])
    return result


_TIMER_COUNTER = {"T", "ST", "LT", "C", "LC"}
_TIMER_COUNTER_OUTPUTS = {"OUT__16", "OUTH__16", "OUTHS__16", "OUT__32"}
_EXTERNAL_INPUTS = {"X", "DX", "FX"}


def _paired_ld_writers(writes, prefix, bit, bit_prefixes):
    if any(ref["language"] != "LD" for ref in writes):
        return False
    operators = {ref.get("operator") for ref in writes}
    if prefix in _TIMER_COUNTER and bit is None:
        return ("RST" in operators and operators <= _TIMER_COUNTER_OUTPUTS | {"RST"}
                and sum(ref.get("operator") in _TIMER_COUNTER_OUTPUTS for ref in writes) == 1)
    return ((prefix in bit_prefixes or bit is not None) and "SET" in operators and len(operators) > 1
            and operators <= {"SET", "RST", "ZRST"})


def _scan_delay(device, reads, writes, rungs):
    first_reads, first_writes = {}, {}
    for references, first, contact_only in ((reads, first_reads, True), (writes, first_writes, False)):
        for ref in references:
            member = ref["member"]
            rung = rungs.get((member, ref["block"])) if ref["language"] == "LD" else None
            if rung is None:
                continue
            pos, contacts = rung
            if contact_only and ref["pos"] not in contacts:
                continue
            if member not in first or pos < first[member][0]:
                first[member] = pos, ref
    for member, (read_pos, read_ref) in first_reads.items():
        if member in first_writes:
            write_pos, write_ref = first_writes[member]
            if read_pos < write_pos:
                yield dict(code="read_before_write_scan_delay", severity="warning", device=device,
                           first_read_pos=read_pos, first_write_pos=write_pos, references=[read_ref, write_ref],
                           note="该软元件在更早梯级被读取、在更晚梯级才首次写入，状态变化可能滞后 1 个扫描周期生效。")


def lint_gx3_project(project, *, xref=None):
    """Find observed conflicts and report absent references with their coverage."""
    if xref is None:
        xref = build_gx3_xref(project)
    findings = []
    coverage = xref["analysis_state"]
    cpu = project["cpu"]
    bit_prefixes = SOURCE_DEVICE_PROFILES.get(cpu, {}).get("bit_prefixes", ())
    rungs = {(pou["member"], rung["id"]): (rung["pos"], {cell["pos"] for cell in rung["cells"] if cell["kind"] == "contact"})
             for pou in _sources(project, "LD") for rung in pou.get("blocks", ())
             if rung["kind"] == "rung" and rung["analysis_state"].status == "checked"
             and isinstance(rung["pos"], (int, float)) and isfinite(rung["pos"])}
    for device, references in xref["devices"].items():
        references = [ref for ref in references if not ref.get("address_uncertain")]
        reads = [ref for ref in references if ref["access"] in {"read", "read_write"}]
        writes = [ref for ref in references if ref["access"] in {"write", "read_write"}]
        coils = [ref for ref in writes if ref.get("operator") == "c" and ref["language"] == "LD"]
        origins = {(ref["language"], ref["member"], ref["block"], ref.get("pos")) for ref in writes}
        prefix, _, bit = split_device(cpu, device) or (None, None, None)
        if len(coils) > 1:
            findings.append(dict(code="duplicate_coil", device=device, references=coils))
        if len(origins) > 1 and not _paired_ld_writers(writes, prefix, bit, bit_prefixes):
            findings.append(dict(code="multiple_writers", device=device, references=writes))
        if prefix is not None and prefix not in _EXTERNAL_INPUTS and reads and writes:
            findings.extend(_scan_delay(device, reads, writes, rungs))
        if coverage.status == "checked":
            if reads and not writes:
                findings.append(dict(code="not_written", device=device, references=reads))
            if writes and not reads:
                findings.append(dict(code="not_read", device=device, references=writes))
    return dict(analysis_state=coverage, findings=findings,
                absence_checks="checked" if coverage.status == "checked" else "partial")


def _sources(project, language):
    return [pou for pou in project["sources"] if pou["language"] == language]


def _ld_blocks(project):
    return {row["id"]: (pou, row) for pou in _sources(project, "LD") for row in pou.get("blocks", ())}


def _st_blocks(project, inline=False):
    return {row["id"]: row["source"]
            for pou in _sources(project, "LD" if inline else "ST")
            for row in (pou.get("inline_st", {}).values() if inline else pou.get("blocks", ()))}


def _operand_values(block):
    return [(cell["pos"], index, (operand["device"] or (operand["symbol"], operand["raw_address"], operand["bit"]))
             if operand["kind"] == "device" else operand["value"])
            for cell in block["cells"] for index, operand in enumerate(cell["operands"])]


def _changed_keys(before, after):
    return [key for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)]


def _ld_difference(before, after):
    left, right = _ld_blocks(before), _ld_blocks(after)
    changes = []
    for key in sorted(left.keys() | right.keys()):
        a, b = left.get(key), right.get(key)
        if a and b and (a[1]["data"], a[1]["pos"], a[1]["blocktype"], a[1]["rowsize"]) == (
                b[1]["data"], b[1]["pos"], b[1]["blocktype"], b[1]["rowsize"]):
            continue
        old, new = (_operand_values(item[1]) if item else [] for item in (a, b))
        operands = []
        for index in range(max(len(old), len(new))):
            pa, ia, va = old[index] if index < len(old) else (None, None, None)
            pb, ib, vb = new[index] if index < len(new) else (None, None, None)
            if va != vb:
                operands.append(dict(position=pb or pa, index=ib if ib is not None else ia,
                                     before=va, after=vb))
        changes.append(dict(id=key, pou=(b or a)[0]["name"], operands=operands,
                            before=a[1]["data"] if a else None, after=b[1]["data"] if b else None))
    return changes


def _text_difference(left, right):
    changes = []
    for key in _changed_keys(left, right):
        a, b = left.get(key), right.get(key)
        lines = list(unified_diff((a or "").splitlines(), (b or "").splitlines(), lineterm=""))
        changes.append(dict(id=key, before=a, after=b, lines=lines))
    return changes


def _comment_map(project):
    identity = ("member", "DevCode", "DevNoHigh", "DevNoLow", "BitNo", "ExtCode", "ExtNo", "IsLocal", "CmtNo")
    return {tuple(row[key] for key in identity): dict(device=row["device"], text=row["text"])
            for row in project["comments"]}


def _memory_map(project):
    return {(r["member"], r["DevCode"], r["ExtCode"], r["ExtNo"], r["DevNo"], r["MemorySEQ"]):
            (r["MemSize"], r["storage_digest"], r["values"]) for r in project["memory"]}


def _row_diff(left, right):
    return [dict(key=key, before=left.get(key), after=right.get(key)) for key in _changed_keys(left, right)]


def _compile_map(project):
    return {"project": project["compile_state"],
            **{key: row["compile_state"] for key, (_, row) in _ld_blocks(project).items()}}


def diff_gx3_projects(before, after):
    """Compare decoded sections with independent presence and analysis coverage."""
    result = {}
    specs = {
        "ladder": ("_LDDB.db", lambda: _ld_difference(before, after)),
        "st": ("_STDB.db", lambda: _text_difference(_st_blocks(before), _st_blocks(after))),
        "inline_st": ("_LDDB.db", lambda: _text_difference(_st_blocks(before, True), _st_blocks(after, True))),
        "fbd": ("_FBDDB.db", lambda: _row_diff(
            {p["member"]: p.get("worksheets") for p in _sources(before, "FBD")},
            {p["member"]: p.get("worksheets") for p in _sources(after, "FBD")})),
        "sfc": ("_SFCDB.db", lambda: []),
        "comments": ("_DC.db", lambda: _row_diff(_comment_map(before), _comment_map(after))),
        "memory": ("_DM.db", lambda: _row_diff(_memory_map(before), _memory_map(after))),
        "labels": ("LabelData.db", lambda: _row_diff(before["labels"], after["labels"])),
        "hardware": ("UnitConfig.dat", lambda: _row_diff({"hardware": before["metadata"]["hardware"]},
                                                         {"hardware": after["metadata"]["hardware"]})),
        "parameters": (".PRM", lambda: _row_diff(before["metadata"]["parameters"], after["metadata"]["parameters"])),
        "cpu": (None, lambda: _row_diff({key: before["metadata"][key] for key in ("cpu", "unit_id", "config")},
                                      {key: after["metadata"][key] for key in ("cpu", "unit_id", "config")})),
        "compile_state": (None, lambda: _row_diff(_compile_map(before), _compile_map(after))),
    }
    for section, (suffix, compare) in specs.items():
        names = [set(p["container"].with_suffix(suffix)) if suffix else set() for p in (before, after)]
        present = [suffix is None or bool(members) for members in names]
        if section == "inline_st":
            present = [bool(_st_blocks(p, True)) for p in (before, after)]
        states = [p["section_states"].get(n) for p, members in zip((before, after), names)
                  for n in members | {section}]
        states = [state for state in states if state is not None]
        if section == "compile_state" and any(project["compile_state"] == "unconfirmed_offline"
                                              for project in (before, after)):
            states.append(AnalysisState("partial", ("Offline compile state is unconfirmed",)))
        coverage = project_coverage(states)
        unreadable = any(state.status == "unreadable" for state in states)
        changes = [] if unreadable else compare()
        if unreadable:
            status = "unreadable"
        elif not all(present):
            status = "missing"
        elif changes:
            status = "changed"
        elif coverage.status != "checked":
            status = "unreadable"
        else:
            status = "same"
        result[section] = dict(status=status, before_present=present[0], after_present=present[1],
                               analysis_state=coverage, changes=changes)
    return dict(sections=result, analysis_state=project_coverage(
        [before["analysis_state"], after["analysis_state"]]))

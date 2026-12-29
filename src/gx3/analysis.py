# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Cross-reference, trace, lint and compare offline GX3 evidence."""
from collections import defaultdict
from dataclasses import dataclass
from difflib import unified_diff
from math import isfinite
import re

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


def _st_entries(context, source, scope, block):
    kind = "st" if scope["language"] == "ST" else "inline_st"
    analysis = context.block(source, block, kind)
    refs = analysis.references if analysis and block.get("parsed") is not None else block["references"]
    for ref in refs:
        binding = analysis.resolve(ref) if analysis else dict(status="unverified")
        device = canonical_device(context.cpu, binding["device"]) if binding.get("device") else None
        inputs, unresolved = [], []
        for name in ref.get("inputs", ()):
            source_binding = analysis.resolve(ref, name) if analysis else {}
            address = source_binding.get("device")
            address = canonical_device(context.cpu, address) if address else None
            if address:
                for word in source_binding.get("occupied_devices", (address,)):
                    if word not in inputs:
                        inputs.append(word)
            else:
                unresolved.append(name)
        row = dict(ref, **scope, block=block["id"], device=device, binding=binding, input_devices=inputs,
                   unresolved_inputs=unresolved)
        yield row
        for offset, word in enumerate(binding.get("occupied_devices", ())[1:], 1):
            key = 'bit_offset' if binding.get('device_unit') == 'bit' else 'word_offset'
            yield dict(row, symbol=word, device=word, base_device=device,
                       binding=dict(binding, device=word), **{key: offset})


def _long_preset_high_word(cell, cpu):
    if cell.get("operator") != "OUT__32" or len(cell["operands"]) != 2:
        return None
    from plc.scan_operands import preset_parameters
    from plc.validation import parse_device_address
    coil, source = cell["operands"]
    if (source["kind"] != "device" or source.get("address_uncertain") or source.get("index_device")
            or not preset_parameters([coil.get("device"), source.get("device")], cpu)):
        return None
    word = format_device(cpu, source["symbol"], source["raw_address"] + 1)
    if word and parse_device_address(word, cpu):
        return word


def _block_references(cell, cpu, index, reference):
    """Return extra direct xrefs for verified multiword and bit spans."""
    from plc.native_block_compare import NAMES, comparison_addresses
    from plc.native_inplace import ROOTS, bits, double_words
    if (cell.get('kind') == 'instruction' and cell.get('operator') in ROOTS
            and bits(cell['operator']) == 32):
        base = reference['device']
        cells = None if reference.get('address_uncertain') else double_words(cell['operator'], cpu, base)
        if not cells:
            reference['block_extent'] = 'unresolved'
        elif len(cells) == 2:
            row = dict(reference, symbol=cells[1], device=cells[1], base_device=base, word_offset=1)
            if 'raw_address' in row:
                row['raw_address'] += 1
            yield row
        return
    if (index > 2 or cell.get('kind') != 'instruction' or cell.get('operator') not in NAMES
            or len(cell['operands']) != 4):
        return
    n = cell['operands'][3]
    count = n.get('value') if n['kind'] == 'constant' and not n.get('literal_uncertain') else None
    base = reference['device']
    cells = None if reference.get('address_uncertain') else comparison_addresses(
        cpu, cell['operator'], index, base, count)
    if not cells:
        reference['block_extent'] = 'unresolved'
        return
    offset_key = 'bit_offset' if index == 2 else 'word_offset'
    for offset, address in enumerate(cells[1:], 1):
        row = dict(reference, symbol=address, device=address, base_device=base, **{offset_key: offset})
        if 'raw_address' in row and '.' not in base:
            row['raw_address'] += offset
        yield row


def build_gx3_xref(project, *, st_context=None):
    """Return references with their source, direction, storage origin and comment."""
    from .st_context import GX3STContext
    st_context = st_context or GX3STContext(project)
    comments, aliases = _comments(project), _global_aliases(project)
    aliases_by_label = {group["LabelID"]: {row["RowID"]: row["name"] for row in group["rows"]}
                        for group in project["labels"].get("groups", {}).values()}
    references = []
    for pou in project["sources"]:
        scope = dict(pou=pou["name"], member=pou["member"], language=pou["language"])
        if pou["language"] == "LD":
            for rung in pou.get("blocks", ()):
                for cell in rung["cells"]:
                    for index_in_cell, operand in enumerate(cell["operands"]):
                        if operand["kind"] == "device":
                            references.append(dict(scope, block=rung["id"], pos=cell["pos"],
                                                   symbol=operand["device"], device=operand["device"],
                                                   access=operand["access"], operator=cell["operator"],
                                                   address_uncertain=operand["address_uncertain"],
                                                   raw_address=operand["raw_address"]))
                            references.extend(_block_references(cell, project["cpu"], index_in_cell, references[-1]))
                            if index := operand.get("index_device"):
                                references.append(dict(scope, block=rung["id"], pos=cell["pos"],
                                                       symbol=index, device=index, access="read", operator=cell["operator"]))
                            elif operand["access"] == "read" and (high := _long_preset_high_word(cell, project["cpu"])):
                                references.append(dict(scope, block=rung["id"], pos=cell["pos"],
                                                       symbol=high, device=high, access="read", operator=cell["operator"],
                                                       address_uncertain=False, raw_address=operand["raw_address"] + 1,
                                                       word_offset=1, base_device=operand["device"]))
                        elif operand["kind"] == "label":
                            references.append(dict(scope, block=rung["id"], pos=cell["pos"],
                                                   symbol=operand["symbol"], device=operand["device"],
                                                   access=operand["access"], operator=cell["operator"],
                                                   address_uncertain=operand["address_uncertain"]))
                            references.extend(_block_references(cell, project["cpu"], index_in_cell, references[-1]))
            scope["language"] = "Inline ST"
            for block in pou.get("inline_st", {}).values():
                if block["rung_ids"]:
                    references.extend(_st_entries(st_context, pou, dict(scope, rungs=block["rung_ids"]), block))
        elif pou["language"] == "ST":
            references.extend(entry for block in pou.get("blocks", ())
                              for entry in _st_entries(st_context, pou, scope, block))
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
    coverage = project["analysis_state"]
    if any(ref["access"] != "call" and "binding" in ref and ref["binding"]["status"] != "bound"
           for ref in references):
        coverage = project_coverage([coverage, AnalysisState("partial", ("ST references have unresolved bindings",))])
    if any(ref.get("block_extent") == "unresolved" or ref.get("binding", {}).get("block_extent") == "unresolved"
           for ref in references):
        coverage = project_coverage([coverage, AnalysisState("partial", ("Unresolved operand extent",))])
    return dict(analysis_state=coverage, references=references, devices=dict(devices))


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
                if any(o["kind"] in {"device", "label"} and (o["address_uncertain"] or o["device"] is None)
                       for o in cell["operands"]):
                    unresolved.append(dict(position=cell["pos"], reason="unverified contact address"))
                    continue
                contact = dict(polarity=cell["polarity"], pos=cell["pos"])
                if cell.get("comparison"):
                    contact.update(device=None, comparison=cell["comparison"],
                                   comparison_data_type=cell.get("comparison_data_type"), operands=[
                        dict(device=o["device"], comment=next(iter(comments.get(o["device"], ())), None))
                        if o["kind"] in {"device", "label"} else dict(constant=o["value"]) for o in cell["operands"]])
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


_TIMER_COUNTER = {"T", "ST", "LT", "LST", "C", "LC"}
_TIMER_COUNTER_OUTPUTS = {"OUT__16", "OUTH__16", "OUTHS__16", "OUT__32"}
_EXTERNAL_INPUTS = {"X", "DX", "FX"}
_WRITES = {"write", "read_write"}
_READS = {"read", "read_write"}
_OPEN = "normally_open"
_CLOSED = "normally_closed"
_MODE_COMMENT = re.compile(
    r"模式|自动\s*[/／]\s*手动|手动\s*[/／]\s*自动|\b(?:auto(?:matic)?|manual)\s+mode\b"
    r"|\bmode\s+(?:switch|select(?:or|ion)?)\b|\b(?:auto|manual)\s*[/\\-]\s*(?:auto|manual)\b", re.I)
_RESERVED_IO_COMMENT = re.compile(
    r"^(?:未(?:使用|接线|接入)|不(?:使用|接线|接入)|保留(?:位|点)?|备用(?:位|点)?"
    r"|reserved|unused|not used|spare|n/a)(?=$|[\s(:：,，（])", re.I)
_WORD_PAIRS = {"DIV", "MUL", "DMOV", "/", "*"}


@dataclass(frozen=True)
class _LadderWrite:
    ref: dict
    rung_pos: float
    cell: dict
    paths: tuple

    @property
    def device(self):
        return self.ref["device"]

    @property
    def rung(self):
        return self.ref["member"], self.ref["block"]


def _ladder_writes(project, xref, rungs, comments):
    cells = {(member, block, cell["pos"]): cell for (member, block), rung in rungs.items()
             for cell in rung["cells"]}
    for ref in xref["references"]:
        if ref["language"] != "LD" or ref["access"] not in _WRITES or ref.get("address_uncertain"):
            continue
        rung_key = ref["member"], ref["block"]
        cell = cells.get((*rung_key, ref["pos"]))
        if cell is None:
            continue
        rung = rungs[rung_key]
        condition, unresolved = _ld_conditions(rung, ref["pos"], comments, project["cpu"])
        paths = ()
        if condition and not unresolved:
            series = condition["paths"] if condition["operator"] == "parallel" else [condition]
            paths = tuple(path["contacts"] for path in series)
        yield _LadderWrite(ref, rung["pos"], cell, paths)


def _path_devices(path):
    return {address for contact in path
            for address in ([contact["device"]] if contact["device"] else
                            [operand.get("device") for operand in contact["operands"]])
            if address}


def _level_contacts(path, polarity):
    return {contact["device"] for contact in path
            if contact["device"] and not contact.get("edge") and contact["polarity"] == polarity}


def _is_io(device, prefix):
    # The xref already canonicalized the address (including the CPU's I/O radix).
    return re.fullmatch(prefix + r"[0-9A-F]+", device) is not None


def _safety_finding(code, device, message, *writes, **evidence):
    rungs = {(write.rung, write.rung_pos): dict(member=write.rung[0], block=write.rung[1],
                                               rung_pos=write.rung_pos) for write in writes}
    return dict(code=code, severity="warning", device=device, message=message, rungs=list(rungs.values()),
                references=[write.ref for write in writes], **evidence)


def _asymmetric_interlocks(coils):
    for write in coils:
        if len(write.paths) < 2:
            continue
        mentioned = [_path_devices(path) for path in write.paths]
        opens = [_level_contacts(path, _OPEN) for path in write.paths]
        closes = set.union(*(_level_contacts(path, _CLOSED) for path in write.paths))
        for device in sorted(set.union(*opens) - closes):
            if not _is_io(device, "X"):
                continue
            present = [index for index, path in enumerate(opens, 1) if device in path]
            missing = [index for index, path in enumerate(mentioned, 1) if device not in path]
            if missing:
                yield _safety_finding(
                    "asymmetric_interlock_branch", write.device,
                    f"{write.device} 的部分并联支路缺少常开输入 {device}。请核对各支路是否都应受此输入联锁。",
                    write, interlock=device, guarded_branches=present, unguarded_branches=missing)


def _dependents(writes, *, mandatory_open=False):
    graph = defaultdict(list)
    for write in writes:
        if write.paths:
            inputs = (set.intersection(*(_level_contacts(path, _OPEN) for path in write.paths))
                      if mandatory_open else set.union(*map(_path_devices, write.paths)))
            for address in sorted(inputs):
                graph[write.rung[0], address].append(write)
    return graph


def _reachable_outputs(graph, member, start, *, first_rungs=None, blocked=()):
    pending = [write for write in graph.get((member, start), ())
               if first_rungs is None or write.rung in first_rungs]
    visited, outputs = {start}, set()
    while pending:
        write = pending.pop()
        device = write.device
        if device in visited or device in blocked:
            continue
        visited.add(device)
        if _is_io(device, "Y"):
            outputs.add(device)
        else:
            pending.extend(graph.get((member, device), ()))
    return outputs


def _mode_interlocks(latches, resets, coils, comments):
    # A latch is kept separate from the continuously evaluated coil graph.
    dependents = _dependents(coils)
    mandatory = _dependents(coils, mandatory_open=True)
    for start in latches:
        if not start.paths:
            continue
        start_paths = [{(contact["device"], contact["polarity"]) for contact in path
                        if contact["device"] and not contact.get("edge")}
                       for path in start.paths]
        for mode, polarity in sorted(set.intersection(*start_paths)):
            if not _is_io(mode, "X") or not any(_MODE_COMMENT.search(text) for text in comments.get(mode, ())):
                continue
            opposite = _CLOSED if polarity == _OPEN else _OPEN
            if any(reset.device == start.device and reset.rung[0] == start.rung[0]
                   and any(len(path) == 1 and mode in _level_contacts(path, opposite) for path in reset.paths)
                   for reset in resets):
                continue
            member = start.rung[0]
            checked = {write.device for write in dependents[member, mode]}
            for enable in mandatory[member, start.device]:
                if enable.device in checked:
                    continue
                outputs = ({enable.device} if _is_io(enable.device, "Y") else
                           _reachable_outputs(mandatory, member, enable.device, blocked=checked))
                if outputs:
                    yield _safety_finding(
                        "mode_interlock_start_only", enable.device,
                        f"模式输入 {mode} 仅在 {start.device} 的启动条件检查，运行中切换模式可能无法关断下游输出。",
                        start, enable, interlock=mode, downstream_outputs=sorted(outputs))


def _constant_move(write):
    if write.cell["operator"] in {"MOV", "MOVP"} and re.fullmatch(r"D\d+", write.device):
        source = write.cell["operands"][0]
        if source["kind"] == "constant" and not source.get("literal_uncertain"):
            return source["value"]
    return None


def _unguarded_resets(moves, resets, latch_devices):
    def buttons(write):
        return {path[0]["device"] for path in write.paths if len(path) == 1
                and path[0]["device"] and _is_io(path[0]["device"], "X")
                and path[0]["polarity"] == _OPEN and path[0].get("edge") != "falling"}

    resets_by_trigger = defaultdict(list)
    for reset in resets:
        if (reset.rung[0], reset.device) in latch_devices:
            for button in sorted(buttons(reset)):
                resets_by_trigger[reset.rung, button].append(reset)
    moves_by_trigger = defaultdict(list)
    for move, value in moves:
        if value == 0:
            for button in sorted(buttons(move)):
                moves_by_trigger[move.rung, button].append(move)
    for trigger, clears in moves_by_trigger.items():
        if resets := resets_by_trigger.get(trigger):
            _, button = trigger
            yield _safety_finding(
                "unguarded_reset_clears_run_state", clears[0].device,
                f"{button} 可单独清零状态字并复位运行锁存，此支路未检查故障或安全联锁。",
                *clears, *resets, interlock=button,
                cleared_words=sorted({write.device for write in clears}),
                reset_latches=sorted({write.device for write in resets}))


def _state_equalities(path, device):
    for contact in path:
        if contact.get("comparison") == "=" and contact.get("comparison_data_type") not in {"float", "string"}:
            left, right = contact["operands"]
            if left.get("device") == device and "constant" in right:
                yield right["constant"]
            elif right.get("device") == device and "constant" in left:
                yield left["constant"]


def _same_scan_cascades(moves):
    transitions = defaultdict(list)
    for write, target in moves:
        for path in write.paths:
            states = set(_state_equalities(path, write.device))
            if len(states) == 1 and target not in states:
                old, = states
                transitions[write.rung[0], write.device, old].append((write, target, path))
    reported = set()
    for (member, device, old), entries in transitions.items():
        for first, intermediate, first_path in entries:
            for later, final, later_path in transitions.get((member, device, intermediate), ()):
                key = first.rung, later.rung, device, old, intermediate, final
                if first.rung_pos >= later.rung_pos or key in reported:
                    continue
                opposite = ((_level_contacts(first_path, _OPEN) & _level_contacts(later_path, _CLOSED))
                            | (_level_contacts(first_path, _CLOSED) & _level_contacts(later_path, _OPEN)))
                if any(_is_io(address, "X") for address in opposite):
                    continue
                reported.add(key)
                yield _safety_finding(
                    "same_scan_step_cascade", device,
                    f"{device} 的后续梯级直接读取前一梯级写入的状态 {intermediate}，可能在同一扫描再推进状态。",
                    first, later, states=[old, intermediate, final])


def _word_pair_overlaps(project, writes):
    by_device = defaultdict(list)
    for write in writes:
        by_device[write.device].append(write)
    for first in writes:
        address = split_device(project["cpu"], first.device)
        if first.cell["operator"] not in _WORD_PAIRS or not address or address[0] != "D" or address[2] is not None:
            continue
        second_word = format_device(project["cpu"], "D", address[1] + 1)
        for later in by_device[second_word]:
            yield _safety_finding(
                "word_pair_overlap", second_word,
                f"{first.cell['operator']} 的结果从 {first.device} 开始并占用 {second_word}，另有指令以该字为目的地址。"
                "请核对这两处写入的生命周期。", first, later)


def _unused_commented_io(project, xref, comments):
    if (not project["sources"] or any(source["analysis_state"].status != "checked" for source in project["sources"])
            or "LabelData.db" in project["section_states"]):
        return
    for device, texts in comments.items():
        if not (_is_io(device, "X") or _is_io(device, "Y")):
            continue
        meaningful = [text.strip() for text in texts if text.strip() and not _RESERVED_IO_COMMENT.match(text.strip())]
        if meaningful and not any(ref["language"] not in {"Label", "DM"} for ref in xref["devices"].get(device, ())):
            yield dict(code="commented_io_unused", severity="info", device=device, rungs=[], references=[],
                       message=f"{device} 有设备注释，但在已完整读取的 POU 中未找到引用。",
                       comment=meaningful[0])


def _paired_ld_writers(writes, prefix, bit, bit_prefixes):
    if any(ref["language"] != "LD" for ref in writes):
        return False
    operators = {ref.get("operator") for ref in writes}
    if prefix in _TIMER_COUNTER and bit is None:
        return ("RST" in operators and operators <= _TIMER_COUNTER_OUTPUTS | {"RST"}
                and sum(ref.get("operator") in _TIMER_COUNTER_OUTPUTS for ref in writes) == 1)
    return ((prefix in bit_prefixes or bit is not None) and "SET" in operators and len(operators) > 1
            and operators <= {"SET", "RST", "ZRST"})


def _scan_delay(device, reads, writes, rungs, graph):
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
                early_rungs = {write.rung for write in graph.get((member, device), ()) if write.rung_pos < write_pos}
                outputs = _reachable_outputs(graph, member, device, first_rungs=early_rungs)
                yield dict(code="read_before_write_scan_delay", severity="warning", device=device,
                           first_read_pos=read_pos, first_write_pos=write_pos, references=[read_ref, write_ref],
                           downstream_outputs=sorted(outputs),
                           note="该软元件在更早梯级被读取、在更晚梯级才首次写入，状态变化可能滞后 1 个扫描周期生效。")


def _grid_contact(contact):
    if contact.get("comparison"):
        args = [o.get("device") or "K" + str(o.get("constant")) for o in contact["operands"]]
        return dict(type="COMPARE", expression=contact["comparison"], comparison_operands=args,
                    comparison_data_type=contact.get("comparison_data_type"))
    kind = {"rising": "P", "falling": "F"}.get(contact.get("edge"),
                                             "NC" if contact["polarity"] == _CLOSED else "NO")
    return dict(type=kind, address=contact["device"])


def _scan_lint(project, writes, comments):
    """One checked LD grid. Do not serialize tasks or re-evaluate branch taps."""
    from plc.ir import lower_rung_instructions
    from plc.scan_diagnostics import diagnose_scan
    from plc.validation import SUPPORTED_PLC_MODELS

    if (project["cpu"] not in SUPPORTED_PLC_MODELS or len(project["sources"]) != 1
            or len(project.get("metadata", {}).get("programs", ())) > 1 or not writes):
        return
    source = project["sources"][0]
    if source.get("inline_st") or source["analysis_state"].status != "checked":
        return
    by_block = defaultdict(dict)
    for w in writes:
        by_block[w.rung][w.cell["pos"]] = w
    networks, locations = [], {}
    last_position = None
    for rung in source["blocks"]:
        if rung["kind"] in {"statement", "end"}:
            continue
        key = (source["member"], rung["id"])
        group = sorted(by_block[key].values(), key=lambda w: w.cell["pos"][1])
        if (not group or last_position is not None and group[0].rung_pos <= last_position or not group[0].paths
                or any(w.paths != group[0].paths for w in group)
                or any(c["kind"] not in {"wire", "contact"} and c["pos"] not in by_block[key]
                       for c in rung["cells"])):
            return
        last_position = group[0].rung_pos
        paths = [[_grid_contact(c) for c in path] for path in group[0].paths]
        inputs = paths[0] if len(paths) == 1 else [dict(type="parallel_block", branches=paths)]
        outputs = []
        for w in group:
            args = []
            for item in w.cell["operands"]:
                if item.get("literal_uncertain") or item.get("address_uncertain"):
                    return
                if item["kind"] == "constant" and type(item.get("value")) is int:
                    args.append("K" + str(item["value"]))
                elif item.get("device"):
                    args.append(item["device"] + (item.get("index_device") or ""))
                else:
                    return
            op = w.cell["operator"]
            outputs.append(dict(type="APP_INSTR", opcode="OUT" if op == "c" else op, operands=args))
        rows = lower_rung_instructions(dict(shared_inputs=inputs, branches=[dict(outputs=outputs)]))
        idx = len(networks) + 1
        locations[idx] = group
        networks.append(dict(order=idx-1, rung_id=idx, id=f"N{idx:04d}", instructions=rows))
    findings, _, _ = diagnose_scan(networks, plc_model=project["cpu"],
                                    devices={k: {"comment": " ".join(v)} for k, v in comments.items()})
    for finding in findings:
        affected = [w for i in finding["rung_ids"] for w in locations[i]]
        yield _safety_finding(finding["code"], finding["addresses"][0], finding["message"],
                              *affected, note=" | ".join(finding["evidence"]))


def lint_gx3_project(project, *, xref=None):
    """Review decoded source for write conflicts, scan order and interlock patterns."""
    if xref is None:
        xref = build_gx3_xref(project)
    findings = []
    coverage = xref["analysis_state"]
    cpu = project["cpu"]
    bit_prefixes = SOURCE_DEVICE_PROFILES.get(cpu, {}).get("bit_prefixes", ())
    ladder = {(pou["member"], rung["id"]): rung for pou in _sources(project, "LD") for rung in pou.get("blocks", ())
              if rung["kind"] == "rung" and rung["analysis_state"].status == "checked"
              and isinstance(rung["pos"], (int, float)) and isfinite(rung["pos"])}
    rungs = {key: (rung["pos"], {cell["pos"] for cell in rung["cells"] if cell["kind"] == "contact"})
             for key, rung in ladder.items()}
    comments = _comments(project)
    ladder_writes = list(_ladder_writes(project, xref, ladder, comments))
    graph = _dependents(ladder_writes)
    coils = [write for write in ladder_writes if write.cell["operator"] == "c"]
    latches = [write for write in ladder_writes if write.cell["operator"] == "SET"
               and re.fullmatch(r"M\d+", write.device)]
    resets = [write for write in ladder_writes if write.cell["operator"] == "RST"
              and re.fullmatch(r"M\d+", write.device)]
    moves = [(write, value) for write in ladder_writes if (value := _constant_move(write)) is not None]
    findings.extend(_asymmetric_interlocks(coils))
    findings.extend(_mode_interlocks(latches, resets, coils, comments))
    findings.extend(_unguarded_resets(moves, resets, {(write.rung[0], write.device) for write in latches}))
    findings.extend(_same_scan_cascades(moves))
    findings.extend(_word_pair_overlaps(project, ladder_writes))
    findings.extend(_scan_lint(project, ladder_writes, comments))
    findings.extend(_unused_commented_io(project, xref, comments))
    for device, references in xref["devices"].items():
        references = [ref for ref in references if not ref.get("address_uncertain")]
        reads = [ref for ref in references if ref["access"] in _READS]
        writes = [ref for ref in references if ref["access"] in _WRITES]
        coils = [ref for ref in writes if ref.get("operator") == "c" and ref["language"] == "LD"]
        origins = {(ref["language"], ref["member"], ref["block"], ref.get("pos")) for ref in writes}
        prefix, _, bit = split_device(cpu, device) or (None, None, None)
        if len(coils) > 1:
            findings.append(dict(code="duplicate_coil", device=device, references=coils))
        if len(origins) > 1 and not _paired_ld_writers(writes, prefix, bit, bit_prefixes):
            findings.append(dict(code="multiple_writers", device=device, references=writes))
        if prefix is not None and prefix not in _EXTERNAL_INPUTS and reads and writes:
            findings.extend(_scan_delay(device, reads, writes, rungs, graph))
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
    def value(operand):
        if operand["kind"] == "device":
            if address := operand["device"]:
                return address + operand.get("index_device", "")
            return operand["symbol"], operand["raw_address"], operand["bit"]
        return operand["value"] if operand["kind"] == "constant" else operand["symbol"]

    return [(cell["pos"], index, value(operand))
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

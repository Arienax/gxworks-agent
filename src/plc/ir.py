# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Canonical project-level PLC intermediate representation.

The historical model-facing ladder format (``device_comments`` + ``rungs``)
remains a supported interchange format.  New versions are normalized into a
project-level IR immediately after validation.  Renderers consume the IR via
``ir_to_ladder`` so legacy projects and the existing GX Works2/SVG backends do
not need a flag day migration.

Derived fields (network instructions, reads, writes, devices and timing hints)
are deterministic.  They are deliberately recomputed after every patch rather
than trusted from an LLM response.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Set, Tuple

from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
from plc.device_identity import (
    canonical_device, canonical_device_map, canonical_io_rows, canonical_ladder_devices,
    canonical_requirement_devices, canonical_analysis_devices,
)


IR_KIND = "plc_program_ir"
IR_SCHEMA_VERSION = 3

from plc.device_identity import INDEXED_BASE_PATTERN

_DEVICE_RE = re.compile(
    r"^(?:(ZR|ER|SM|SD|SB|SW|ST|TC|TS|TN|CC|CS|CN|X|Y|M|D|T|C|S|L|F|B|W|R|V|Z)([0-9A-F]+)(?:\.([0-9A-F]+))?|([VZ]))$", re.IGNORECASE
)
_INDEXED_DEVICE_RE = re.compile(
    rf"^(?P<base>{INDEXED_BASE_PATTERN})(?P<index>LZ\d+|[VZ]\d*)$",
    re.IGNORECASE,
)
_DEVICE_TOKEN_RE = re.compile(
    r"(?<![A-Z0-9_])"
    rf"(?:(?P<base>{INDEXED_BASE_PATTERN})(?P<index>LZ\d+|[VZ]\d*)"
    r"|(?P<simple>(?:ZR|SM|SD|SB|SW|ST|TS|TC|TN|CS|CC|CN|X|Y|M|D|T|C|S|L|F|B|W|R|V|Z)[0-9A-F]+(?:\.[0-9A-F]+)?|[VZ]))"
    r"(?![A-Z0-9_])",
    re.IGNORECASE,
)


def _expand_index_tokens(tokens: Sequence[str]) -> Tuple[str, ...]:
    expanded: List[str] = []
    for token in tokens:
        text = str(token or "").strip().upper()
        match = re.fullmatch(r"ZZ(\d+)", text)
        if match:
            idx = int(match.group(1))
            expanded.extend((f"Z{idx}", f"Z{idx + 1}"))
        elif text:
            expanded.append(text)
    return tuple(expanded)
_REVISION_RE = re.compile(r"(\d+)$")


class PLCIRValidationError(ValueError):
    """Raised when an IR or deterministic network patch is inconsistent."""


def canonical_sha256(payload: Any) -> str:
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def is_plc_ir(payload: Any) -> bool:
    return isinstance(payload, Mapping) and payload.get("kind") == IR_KIND


def _normalized_device(value: Any) -> str:
    text = str(value or "").strip().upper()
    return text if _DEVICE_RE.fullmatch(text) else ""


def _device_tokens(value: Any, plc_model: str = 'FX3U') -> List[str]:
    """Return base devices plus index-register dependencies from an operand."""

    from plc.ordered_source import source_label_reference
    if source_label_reference(value):
        return []
    text = str(value or "").upper()
    if text.startswith(('L', 'ST', 'RD', 'DX', 'DY', 'FD', 'FX', 'FY')):
        from plc.validation import SUPPORTED_PLC_MODELS, parse_device_address
        if plc_model in SUPPORTED_PLC_MODELS and parse_device_address(text, plc_model):
            return [text]
    text = re.sub(r'"(?:\$\.|[^"\n])*"|\'(?:\$\.|[^\'\n])*\'', '', text)
    result: List[str] = []
    from plc.device_identity import external_operand_reference
    external = external_operand_reference(text, plc_model)
    if external:
        return [external['base'], *_expand_index_tokens(external['index_registers'])]
    from plc.ordered_source import (
        indexed_literal_register,
        buffer_memory_reference,
        source_extended_reference,
        source_grouped_reference,
    )
    buffer = buffer_memory_reference(text)
    if buffer:
        return [value for value in buffer.values() if value]
    extended = source_extended_reference(text)
    if extended:
        return [extended['base'], *_expand_index_tokens(extended['indexes']),
                *([extended['pointer']] if extended['indirect'] else [])]
    grouped = source_grouped_reference(text)
    if grouped:
        return [grouped['base'], *(_expand_index_tokens([grouped['index']]) if grouped['index'] else ())]
    literal_index = indexed_literal_register(text, plc_model)
    if literal_index:
        result.append(literal_index)
    for match in _DEVICE_TOKEN_RE.finditer(text):
        if match.group("base"):
            result.append(match.group("base").upper())
            result.append(match.group("index").upper())
        else:
            result.append(match.group("simple").upper())
    return result


def _device_sort_key(value: str) -> Tuple[int, int, str]:
    match = _DEVICE_RE.fullmatch(str(value or "").upper())
    if not match:
        return (999, 0, str(value))
    prefix_order = {
        "X": 0,
        "Y": 1,
        "M": 2,
        "SM": 3,
        "T": 4,
        "C": 5,
        "D": 6,
        "SD": 7,
        "S": 8,
        "V": 9,
        "Z": 10,
    }
    prefix = (match.group(1) or match.group(4)).upper()
    number = match.group(2) or '0'
    radix = 16 if prefix in {"X", "Y", "B", "W", "SB", "SW"} or re.search(r"[A-F]", number) else 10
    return (prefix_order.get(prefix, 99), int(number, radix) * 16 + int(match.group(3) or "0", 16), value)


def _network_id(rung_id: Any) -> str:
    if isinstance(rung_id, int) and rung_id >= 0:
        return f"N{rung_id:04d}"
    text = re.sub(r"[^A-Za-z0-9_-]+", "_", str(rung_id or "").strip())
    if not text:
        raise PLCIRValidationError("network rung_id is empty")
    return "N_" + text


def revision_from_value(value: Any, default: int = 1) -> int:
    if isinstance(value, bool):
        return int(default)
    if isinstance(value, int):
        return max(0, value)
    match = _REVISION_RE.search(str(value or "").strip())
    return int(match.group(1)) if match else int(default)


def _plc_descriptor(plc_model: str) -> Dict[str, str]:
    cpu = str(plc_model or "FX3U").strip().upper() or "FX3U"
    if cpu.startswith("FX5"):
        series = "MELSEC iQ-F"
    elif cpu.startswith("FX"):
        series = "FX"
    else:
        series = cpu
    return {"series": series, "cpu": cpu}


def input_operands(element: Mapping[str, Any]) -> List[str]:
    if "comparison_operands" in element:
        return list(element["comparison_operands"])
    expression = str(element.get("expression", "") or "").strip()
    element_type = str(element.get("type", "") or "").upper()
    if element_type in {"COMPARE", "BLOCK_INPUT"} or re.search(r"[<=>]", expression):
        parts = expression.split()
        if not parts:
            return []
        if re.fullmatch(r"D?(?:==|<>|>=|<=|=|>|<)", parts[0], re.I):
            return parts[1:]
        if len(parts) == 3 and re.fullmatch(r"==|<>|>=|<=|=|>|<", parts[1]):
            return [parts[0], parts[2]]
        return parts
    address = str(element.get("address", "") or "").strip()
    return [address] if address else []


def input_opcode(element: Mapping[str, Any], *, first: bool, parallel: bool = False) -> str:
    element_type = str(element.get("type", "") or "").upper()
    expression = str(element.get("expression", "") or "").strip()
    if element_type in {"COMPARE", "BLOCK_INPUT"} or re.search(r"[<=>]", expression):
        match = re.search(r"([<=>]+)", expression)
        symbol = match.group(1) if match and match.group(1) != "==" else "="
        comparison_type = element.get("comparison_data_type")
        modifier = {"int16": "", "int32": "D", "float": "E", "string": "$"}.get(comparison_type)
        if re.match(r"D[<=>]", expression, re.I) or element.get("comparison_width") == 32:
            modifier = "D"
        modifier = modifier or ""
        return ("LD" if first else "OR" if parallel else "AND") + modifier + symbol
    if first:
        return {
            "NC": "LDI",
            "P": "LDP",
            "RISING": "LDP",
            "F": "LDF",
            "FALLING": "LDF",
        }.get(element_type, "LD")
    if parallel:
        return {
            "NC": "ORI",
            "P": "ORP",
            "RISING": "ORP",
            "F": "ORF",
            "FALLING": "ORF",
        }.get(element_type, "OR")
    return {
        "NC": "ANI",
        "P": "ANDP",
        "RISING": "ANDP",
        "F": "ANDF",
        "FALLING": "ANDF",
    }.get(element_type, "AND")


def lower_rung_instructions(rung: Mapping[str, Any], *, preserve_operand_case=False) -> List[Dict[str, Any]]:
    """Lower one graphical rung to deterministic GX-style instructions."""

    if 'ordered_instructions' in rung:
        return [{**copy.deepcopy(row), 'path': f'ordered_instructions[{index}]'}
                for index, row in enumerate(rung['ordered_instructions'])]

    instructions: List[Dict[str, Any]] = []

    def emit(op: str, args: Sequence[Any] = (), path: str = "") -> None:
        operands = [str(value).strip() for value in args if str(value).strip()]
        item: Dict[str, Any] = {
            "op": str(op or "").strip().upper(),
            "args": operands if preserve_operand_case else [value.upper() for value in operands],
        }
        if path:
            item["path"] = path
        instructions.append(item)

    def parse_inputs(elements: Sequence[Mapping[str, Any]], first_input: bool, base_path: str) -> None:
        for element_index, element in enumerate(elements or []):
            path = f"{base_path}[{element_index}]"
            first = first_input and element_index == 0
            if str(element.get("type", "")) != "parallel_block":
                emit(input_opcode(element, first=first), input_operands(element), path)
                continue
            branches = [branch for branch in (element.get("branches", []) or []) if branch]
            if not branches:
                continue
            if len(branches) == 1:
                parse_inputs(branches[0], first, f"{path}.branches[0]")
                continue
            for branch_index, branch in enumerate(branches):
                branch_path = f"{path}.branches[{branch_index}]"
                if len(branch) == 1 and branch[0].get("type") != "parallel_block":
                    child = branch[0]
                    emit(
                        input_opcode(
                            child,
                            first=branch_index == 0,
                            parallel=branch_index > 0,
                        ),
                        input_operands(child),
                        f"{branch_path}[0]",
                    )
                    continue
                parse_inputs(branch, True, branch_path)
                if branch_index > 0:
                    emit("ORB", path=branch_path)
            if not first:
                emit("ANB", path=path)

    def parse_outputs(outputs: Sequence[Mapping[str, Any]], base_path: str) -> None:
        for output_index, output in enumerate(outputs or []):
            path = f"{base_path}[{output_index}]"
            output_type = str(output.get("type", "") or "").upper()
            if output_type == "COIL":
                emit("OUT", [output.get("address", "")], path)
            elif output_type in {"PLS", "PLF"}:
                emit(output_type, [output.get("address", "")], path)
            elif output_type in {"TIMER", "COUNTER"}:
                emit("OUT", [output.get("address", ""), output.get("value", "K0")], path)
            elif output_type == "APP_INSTR":
                emit(output.get("opcode", ""), output.get("operands", []) or [], path)
            elif output_type == "BLOCK_OUTPUT":
                parts = str(output.get("expression", "") or "").strip().split()
                if parts:
                    emit(parts[0], parts[1:], path)

    has_prefix = False
    header = rung.get("header_element")
    if isinstance(header, Mapping):
        emit(input_opcode(header, first=True), input_operands(header), "header_element")
        has_prefix = True
    shared = rung.get("shared_inputs", []) or []
    if shared:
        parse_inputs(shared, not has_prefix, "shared_inputs")
        has_prefix = True
    branches = rung.get("branches", []) or []
    if len(branches) == 1:
        branch = branches[0]
        parse_inputs(branch.get("inputs", []) or [], not has_prefix, "branches[0].inputs")
        parse_outputs(branch.get("outputs", []) or [], "branches[0].outputs")
    elif len(branches) > 1 and has_prefix:
        emit("MPS", path="branches")
        for branch_index, branch in enumerate(branches):
            if 0 < branch_index < len(branches) - 1:
                emit("MRD", path=f"branches[{branch_index}]")
            elif branch_index == len(branches) - 1:
                emit("MPP", path=f"branches[{branch_index}]")
            parse_inputs(
                branch.get("inputs", []) or [],
                False,
                f"branches[{branch_index}].inputs",
            )
            parse_outputs(
                branch.get("outputs", []) or [],
                f"branches[{branch_index}].outputs",
            )
    else:
        for branch_index, branch in enumerate(branches):
            parse_inputs(
                branch.get("inputs", []) or [],
                True,
                f"branches[{branch_index}].inputs",
            )
            parse_outputs(
                branch.get("outputs", []) or [],
                f"branches[{branch_index}].outputs",
            )
    return instructions


def _walk_input_elements(elements: Sequence[Mapping[str, Any]]) -> Iterable[Mapping[str, Any]]:
    for element in elements or []:
        if not isinstance(element, Mapping):
            continue
        if str(element.get("type", "")) == "parallel_block":
            for branch in element.get("branches", []) or []:
                yield from _walk_input_elements(branch)
        else:
            yield element


def _zero_reset_range(operands: Sequence[Any], plc_model: str) -> Optional[Set[str]]:
    """Resolve a bounded, explicit ZRST range without guessing dynamic writes.

    FX3 programming manual, FNC 40, pp. 316-319, and FX5 JY997D55801-AB,
    printed pp. 317-318: both endpoints belong to the same device family,
    and every intervening device is reset. A descending
    range resets only its first device. Counter widths must not be mixed.
    Address validity and X/Y numbering remain owned by the CPU validator.
    """
    from plc.validation import SUPPORTED_PLC_MODELS, device_address_radix, parse_device_address
    from plc.runtime_semantics import _scan_revision, control_runtime_facts
    from plc.target_identity import SERIES_FX, target_family

    model = str(plc_model or "FX3U").strip().upper()
    if model not in SUPPORTED_PLC_MODELS or len(operands) != 2:
        return None
    legacy = _scan_revision.get() != 'current'
    if legacy:
        spec = DEFAULT_INSTRUCTION_REGISTRY.resolve("ZRST")
        if spec is None or not spec.supports_cpu(model):
            return None
    elif 'ZRST' not in control_runtime_facts(model).get('control', {}).get('forms', ()):
        return None
    first = parse_device_address(str(operands[0]).strip(), model)
    last = parse_device_address(str(operands[1]).strip(), model)
    if first is None or last is None or first[0] != last[0]:
        return None
    prefix, start = first
    end = last[1]
    if prefix not in {"Y", "M", "S", "T", "C", "D"}:
        return None
    # JY997D34701-M pp.227-230, JY997D16601-R pp.318-321 and
    # JY997D55801-AC pp.321-323. FX5 uses a distinct LC namespace.
    if legacy and model == "FX5U" and prefix == "Y":
        return None
    classic = model == 'FX3U' if legacy else target_family(model) == SERIES_FX
    if classic and prefix == "C" and (start < 200) != (end < 200):
        return None
    radix = {8: 'o', 10: 'd', 16: 'X'}[device_address_radix(prefix, model)]
    if legacy and model != 'FX3U':
        radix = 'd'
    addresses = {prefix + format(index, radix) for index in range(start, max(start, end) + 1)}
    # An interior hole in a CPU namespace cannot prove full initialization.
    if any(parse_device_address(address, model) is None for address in addresses):
        return None
    return addresses


def _instruction_state_access(spec, opcode, operands, plc_model, *, unresolved=None):
    """Possible implicit accesses, without certifying execution applicability."""
    from plc.instructions import reviewed_native_fact_groups
    from plc.target_identity import target_identity_state
    from plc.validation import SUPPORTED_PLC_MODELS, parse_device_address, parse_indexed_device_address, device_address_radix
    from plc.device_identity import external_operand_reference
    reads, writes = set(), set()
    plc_model = str(plc_model or '').strip().upper()
    members, reason = target_identity_state(plc_model)
    if members and reason is None and len(members) > 1:
        for member in members:
            member_reads, member_writes = _instruction_state_access(
                spec, opcode, operands, member, unresolved=unresolved)
            reads.update(member_reads)
            writes.update(member_writes)
        return reads, writes
    if plc_model not in SUPPORTED_PLC_MODELS:
        return reads, writes
    from plc.fx_tables import has_table
    if opcode == 'SAVER' and len(operands) == 3:
        from plc.fx_registers import matches
        if matches(spec, opcode, plc_model):
            writes.add('M8029')
    from plc.native_storage import rotation_carry
    carry_read, carry_written = rotation_carry(opcode, operands, plc_model)
    reads.update(carry_read)
    writes.update(carry_written)
    from plc.ql_operations import state_access
    state_access(spec, opcode, operands, plc_model, reads, writes, unresolved)
    from plc.native_data import state_access as data_access
    data_access(spec, opcode, operands, plc_model, writes)
    from plc.native_arithmetic import state_access as arithmetic_access
    arithmetic_access(opcode, plc_model, operands, reads, writes)
    from plc.native_timing import state_access as timing_access
    timing_access(spec, opcode, operands, plc_model, reads, writes)
    from plc.fx_drum_keys import state_access as drum_access
    drum_access(spec, opcode, operands, plc_model, reads, writes)
    from plc.native_bcd import state_access as decimal_access
    decimal_access(spec, opcode, operands, plc_model, reads)
    from plc.gx3_conversion import flag_writes
    writes.update(flag_writes(spec, opcode, operands, plc_model))
    from plc.native_queue import flag_writes as queue_flags
    writes.update(queue_flags(spec, opcode, operands, plc_model))
    from plc.native_block_compare import state_access as block_access
    block_access(spec, opcode, operands, plc_model, writes, unresolved)
    from plc.native_inplace import mode_read
    if mode_read(spec, opcode, operands, plc_model):
        reads.add('M8160')
    if opcode == 'DHSCT' and len(operands) == 5:
        from plc.native_counters import matches as counter_form
        if counter_form(spec, opcode, plc_model):
            # FNC 280 advances and resets its table index, then signals completion.
            reads.add('D8138')
            writes.update(('D8138', 'M8138'))
    if opcode in ('SORT', 'DSORT') and len(operands) == 5:
        from plc.ql_data import matching
        if matching(spec, opcode, plc_model):
            reads.add('SM703')
    if opcode in ('ANR', 'ANRP') and not operands:
        # JY992D48301-J pp.83,173, JY992D88101-E pp.81,182 and
        # JY997D16601-R pp.77,336. Possible targets, never a bulk reset.
        if plc_model in ('FXU', 'FX2C', 'FX2N', 'FX2NC', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC'):
            devices = {'S' + str(i) for i in range(900, 1000)}
            reads.update(devices)
            writes.update(devices)
        elif unresolved is not None and plc_model in ('FX5S', 'FX5UJ', 'FX5U', 'FX5UC'):
            # JY997D55801-AC p.157 selects an F device. Neither the S
            # range nor the F90 example defines the project's allocation.
            unresolved.append({'state_parameter': 'annunciators', 'device_prefix': 'F',
                               'access': 'read_write', 'unit': 'bits', 'maximum_writes': 1,
                               'selection': 'lowest_active', 'requires': ['annunciator_allocation']})
    if len(operands) == 5 and has_table(opcode, plc_model):
        # JY992D48301-J p.203, JY992D88101-E p.217, JY997D16601-R pp.421,546,548.
        # Only FNC149 selects descending order.
        writes.add('M8029')
        if opcode != 'SORT':
            reads.add('M8165')
    dimensions = {group.dimension for group in spec.definition_facts
                  if group.dimension.startswith('effects.') and group.value.get('state_accesses')
                  and group.value.get('state_bindings')} if spec else set()
    for group in reviewed_native_fact_groups(spec, opcode, operands, plc_model, dimensions=dimensions):
        accesses, bindings = group.value.get('state_accesses'), group.value.get('state_bindings')
        if not isinstance(accesses, (list, tuple)) or not isinstance(bindings, Mapping):
            continue
        for access in accesses:
            if not isinstance(access, Mapping) or access.get('access') not in ('read', 'write', 'read_write'):
                continue
            target = access.get('target')
            if (not isinstance(target, Mapping) or target.get('kind') != 'state'
                    or not isinstance(target.get('parameter'), str) or not target['parameter']):
                continue
            binding = bindings.get(target['parameter'])
            if not isinstance(binding, Mapping):
                continue
            devices = binding.get('devices')
            if devices is None and isinstance(binding.get('source_parameter'), str):
                names = [name.upper() for name in spec.native_operand_order]
                name, offset = binding['source_parameter'].upper(), binding.get('offset', 0)
                if name not in names or type(offset) is not int or offset < 0:
                    continue
                head = str(operands[names.index(name)]).strip().upper()
                indexed = parse_indexed_device_address(head, plc_model)
                external = external_operand_reference(head, plc_model)
                if indexed or external and external['indexed']:
                    if unresolved is not None:
                        dependencies = [indexed['index_text']] if indexed else external['index_registers']
                        region = {'operand_index': names.index(name), 'head': head, 'access': access['access'],
                                  'unit': 'devices', 'count': 1, 'offset': offset,
                                  'state_parameter': target['parameter'], 'dependencies': sorted(dependencies),
                                  'requires': ['indexed_effective_address']}
                        if region not in unresolved:
                            unresolved.append(region)
                    continue
                address = parse_device_address(head, plc_model)
                if address and '.' not in head:
                    radix = {8: 'o', 10: 'd', 16: 'X'}[device_address_radix(address[0], plc_model)]
                    devices = [address[0] + format(address[1] + offset, radix)]
                elif external and not external['indexed']:
                    devices = [external['prefix'] + '\\' + external['device_prefix']
                               + format(external['address'] + offset, 'X' if external['radix'] == 16 else 'd')]
            if (not isinstance(devices, (list, tuple)) or not devices
                    or any(not isinstance(device, str) or (parse_device_address(device, plc_model) is None
                           and external_operand_reference(device, plc_model) is None) for device in devices)):
                continue
            devices = {device.strip().upper() for device in devices}
            if access['access'] in {'read', 'read_write'}:
                reads.update(devices)
            if access['access'] in {'write', 'read_write'}:
                writes.update(devices)
    return reads, writes


def _instruction_operand_access_regions(spec, opcode, operands, plc_model, *, device_state=None):
    """Apply source-qualified component directions to existing physical regions."""
    from plc.device_identity import instruction_operand_regions
    from plc.instructions import reviewed_native_operand_parameters, reviewed_native_fact_groups
    from plc.instruction_constraints import _condition, literal_operand_values
    from plc.instruction_definition import UnknownInstructionSemantics, select_fact_dependencies

    from plc.native_counters import regions as counter_regions
    if found := counter_regions(spec, opcode, operands, plc_model, device_state):
        return found
    from plc.fx_strings import regions as string_regions
    if strings := string_regions(spec, opcode, operands, plc_model, device_state):
        return strings
    from plc.native_queue import matches as queue_form
    if queue_form(spec, opcode, operands, plc_model):
        # Capacity describes reserved storage, not an unconditional read
        # or write of the entire buffer. table_access handles the payload
        # after the ordinary operands, including the read/write count.
        return []
    if opcode == 'PID' and spec is not None:
        from plc.native_pid import regions as pid_regions
        if found := pid_regions(opcode, operands, plc_model, device_state):
            return found
    parameters = reviewed_native_operand_parameters(spec, opcode, operands, plc_model)
    regions = instruction_operand_regions(spec, opcode, operands, plc_model, parameters=parameters)
    from plc.native_bcd import variable_regions
    regions = variable_regions(regions, opcode, plc_model, device_state)
    if spec is not None:
        from plc.native_storage import conditional_result
        if extra := conditional_result(spec, opcode, plc_model, operands):
            regions.append(extra)
    if not regions or not any(isinstance(component, Mapping) and 'semantic_access' in component
                              for descriptions in parameters for parameter in descriptions
                              for component in parameter.get('components', [])):
        return regions
    component_requirements = {}
    values = literal_operand_values(spec, operands, plc_model=plc_model, opcode=opcode)
    context = {'$PLC_MODEL': plc_model, '$LANGUAGE': 'ladder',
               '$OPERAND_ROLES': spec.native_operand_order if spec else (),
               'project_mode': 'native_ladder_instruction', 'program_context': 'ladder'}
    from plc.target_identity import target_identity_state
    members, reason = target_identity_state(plc_model)
    member_models = members if members and reason is None and len(members) > 1 else (plc_model,)
    for group in reviewed_native_fact_groups(spec, opcode, operands, plc_model,
                                             dimensions={'parameters.typed_operands'}):
        descriptions = group.value.get('operands', [])
        indexes = [index for index, candidates in enumerate(parameters)
                   if index < len(descriptions) and descriptions[index] in candidates
                   and any(isinstance(item, Mapping) and 'semantic_access' in item
                           for item in descriptions[index].get('components', []))]
        if not indexes:
            continue
        allowed_models = group.scope.get('models') or ()
        check_models = [m for m in member_models if not allowed_models or m in allowed_models] or [plc_model]
        for check_model in check_models:
            values_m = literal_operand_values(spec, operands, plc_model=check_model, opcode=opcode)
            context_m = {'$PLC_MODEL': check_model, '$LANGUAGE': 'ladder',
                         '$OPERAND_ROLES': spec.native_operand_order if spec else (),
                         'project_mode': 'native_ladder_instruction', 'program_context': 'ladder'}
            closure = select_fact_dependencies(spec.definition_facts, [group.id], opcode=opcode,
                model=check_model, language='ladder', allow_unknown_scope=True)
            requirements = {gap['reason'] for gap in closure['gaps']}
            for dependency in closure['groups']:
                for condition in dependency.get('conditions', []):
                    try:
                        _condition(condition, values_m, context_m)
                    except UnknownInstructionSemantics as error:
                        requirements.add(str(error))
            for index in indexes:
                component_requirements.setdefault(index, set()).update(requirements)

    result = []
    for region in regions:
        claims, possible_accesses = [], {region['access']}
        requirements = set()
        scope_requirements = component_requirements.get(region['operand_index'], set())
        for parameter in parameters[region['operand_index']]:
            components = parameter.get('components')
            if not isinstance(components, list) or not any(
                    isinstance(item, Mapping) and 'semantic_access' in item for item in components):
                continue
            layout = parameter.get('word_device_layout', {})
            if region['unit'] == 'bits' and 'occupied_bit_count' in parameter:
                unit_matches = True
            elif region['unit'] == 'words' and isinstance(layout, Mapping) and 'word_count' in layout:
                unit_matches = (layout.get('kind') == 'independent_elements'
                                and layout.get('element_bits') == layout.get('device_unit_bits')
                                and type(layout.get('element_bits')) is int)
            else:
                continue
            if not unit_matches:
                requirements.add('component_unit_not_resolved')
            offsets = {}
            for component in components:
                if not isinstance(component, Mapping):
                    requirements.add('component_access_incomplete')
                    continue
                offset, access = component.get('offset'), component.get('semantic_access')
                if isinstance(access, str) and access in {'read', 'write', 'read_write'}:
                    possible_accesses.add(access)
                if type(offset) is not int or offset < 0:
                    requirements.add('component_offset_not_resolved')
                elif not isinstance(access, str) or access not in {'read', 'write', 'read_write'}:
                    requirements.add('component_access_incomplete')
                elif offset in offsets and offsets[offset] != access:
                    requirements.add('component_access_conflict')
                else:
                    offsets[offset] = access
                if component.get('condition') or component.get('conditions') or component.get('requires'):
                    requirements.add('component_access_condition_not_resolved')
            claims.append(offsets)
        if not claims:
            result.append(region)
            continue
        count, addresses = region.get('resolved_count'), region.get('addresses')
        if (type(count) is not int or not isinstance(addresses, list) or len(addresses) != count):
            requirements.add('component_addresses_not_resolved')
        elif any(set(claim) != set(range(count)) for claim in claims):
            requirements.add('component_access_incomplete')
        if any(claim != claims[0] for claim in claims[1:]):
            requirements.add('component_access_conflict')
        if requirements or region.get('requires'):
            # Incomplete or conditional layouts cannot narrow an operand's
            # conservative extent. Include every source-declared possible role.
            access = ('read_write' if possible_accesses & {'read', 'read_write'}
                      and possible_accesses & {'write', 'read_write'}
                      else 'write' if 'write' in possible_accesses else 'read')
            result.append({**region, 'access': access,
                           'requires': sorted(requirements | scope_requirements | set(region.get('requires', ())))})
            continue
        for offset, access in sorted(claims[0].items()):
            component_region = {**region, 'access': access, 'offset': offset,
                                'count': 1, 'resolved_count': 1, 'addresses': [addresses[offset]]}
            physical = region.get('physical_bit_region')
            if (isinstance(physical, Mapping) and type(physical.get('bit_count')) is int
                    and physical['bit_count'] % count == 0):
                width = physical['bit_count'] // count
                component_region['physical_bit_region'] = {**physical,
                    'start_bit': physical['start_bit'] + offset * width, 'bit_count': width}
            if scope_requirements:
                component_region['requires'] = sorted(scope_requirements)
            result.append(component_region)
    return result


def _instruction_access(
    opcode: Any, operands: Sequence[Any], *, plc_model: str = "FX3U", device_state=None
) -> Tuple[Set[str], Set[str]]:
    op = str(opcode or '').strip().upper()
    from plc.native_data import no_operation
    if no_operation(op, operands, plc_model):
        return set(), set()
    if op in ('BMOV', 'BMOVP'):
        from plc.native_storage import bmov_directions
        if directions := bmov_directions(op, operands, plc_model, device_state):
            reads, writes = {'M8024'}, set()
            for reverse in directions:
                args = [operands[1], operands[0], operands[2]] if reverse else operands
                src, dst = _ordinary_instruction_access(op, args, plc_model=plc_model)
                reads.update(src)
                writes.update(dst)
            return reads, writes
    return _ordinary_instruction_access(op, operands, plc_model=plc_model, device_state=device_state)


def _ordinary_instruction_access(
    opcode: Any, operands: Sequence[Any], *, plc_model: str = "FX3U", device_state=None, include_state=True
) -> Tuple[Set[str], Set[str]]:
    """Return conservative access semantics using the shared instruction registry.

    A catalogue miss is intentionally not treated as a parse failure.  Unknown
    vendor instructions keep all device operands on the read side and never
    guess writes.  That makes imported GX programs preservable while avoiding
    unsafe dependency claims.
    """

    op = str(opcode or "").strip().upper()
    reads: Set[str] = set()
    writes: Set[str] = set()
    if op == "ZRST":
        reset_range = _zero_reset_range(operands or [], plc_model)
        if reset_range is not None:
            return reads, reset_range
    spec = DEFAULT_INSTRUCTION_REGISTRY.resolve_source_form(op, len(operands or []), cpu=plc_model)
    from plc.fx_registers import areas as file_areas
    if areas := file_areas(spec, op, operands, plc_model):
        for area in areas:
            reads.update(area.dependencies)
            points = reads if area.access == 'read' else writes
            # An indexed or runtime-sized range supplies its head only.
            # The unresolved expression accompanies it in the region view.
            if area.index or area.size is None:
                points.add(area.head)
            else:
                points.update(area.space + str(area.first + i) for i in range(area.size))
        if include_state:
            state_reads, state_writes = _instruction_state_access(spec, op, operands, plc_model)
            reads.update(state_reads)
            writes.update(state_writes)
        return reads, writes
    from plc.device_identity import external_operand_reference, digit_specified_operand_reference
    from plc.instructions import (reviewed_native_operand_parameters, reviewed_comment_device_identity,
                                  reviewed_remote_device_identity, reviewed_direct_access_output_identity)
    from plc.validation import parse_device_address, parse_indexed_device_address
    identity_parameters = reviewed_native_operand_parameters(spec, op, operands or [], plc_model)
    regions = _instruction_operand_access_regions(spec, op, operands or [], plc_model, device_state=device_state)
    from plc.native_bytes import selected_regions
    regions = selected_regions(regions, op, plc_model, device_state)
    region_slots = {}
    for region in regions:
        reads.update(_expand_index_tokens(region['dependencies']))
        region_slots.setdefault(region['operand_index'], []).append(region)
    write_indexes = set(spec.write_indexes if spec is not None else ())
    read_write_indexes = set(spec.read_write_indexes if spec is not None else ())
    if op in {'PWM', 'DPWM'} and str(plc_model).upper() in {'FX5U', 'FX5UC', 'FX5UJ', 'FX5S'} and len(operands or ()) == 3:
        # A channel-number word is read; a literal physical Y output is an effect.
        write_indexes.discard(2)
        if re.fullmatch(r'Y[0-9A-F]+', str(operands[2]).strip(), re.I):
            write_indexes.add(2)
    if spec is not None and not spec.operands:
        from plc.instruction_definition import select_fact_dependencies
        scoped = DEFAULT_INSTRUCTION_REGISTRY.resolve(op, cpu=plc_model)
        for group in scoped.definition_facts if scoped is not None else ():
            outputs = group.value.get('outputs', []) if group.dimension.startswith('effects.') else []
            if not outputs:
                continue
            closure = select_fact_dependencies(scoped.definition_facts, [group.id], opcode=op, model=plc_model)
            if closure['gaps'] or not closure['source_verification_complete']:
                continue
            for output in outputs:
                parameter = output['target']['parameter']
                if parameter in scoped.native_operand_order:
                    write_indexes.add(scoped.native_operand_order.index(parameter))
                    # A partial-word definition may read its destination to
                    # preserve unaffected bits. Keep the access conservative.
                    if '"op": "read"' in json.dumps(output['expression']):
                        read_write_indexes.add(scoped.native_operand_order.index(parameter))
    for index, operand in enumerate(operands or []):
        text = str(operand or "").strip().upper()
        if op in {'DMOV', 'DMOVP'} and spec is not None and len(operands) == 2:
            # FNC 12, SH-080809ENG-X pp.301–302, and the GX3 standard
            # transfer forms all move 32 bits. An indexed target is symbolic
            # until the scan resolves the index. Never expand its static base.
            from plc.device_identity import word_value_addresses
            from plc.target_identity import SERIES_FX, target_family
            from plc.validation import SUPPORTED_PLC_MODELS
            if plc_model in SUPPORTED_PLC_MODELS:
                index_match = _INDEXED_DEVICE_RE.fullmatch(text)
                if index_match and target_family(plc_model) == SERIES_FX:
                    register = index_match['index']
                    if register.startswith('Z'):
                        reads.add('V' + register[1:])
                if (index_match is None and parse_device_address(text, plc_model)
                        and (index == 1) == (index in write_indexes)):
                    try:
                        cells = word_value_addresses(text, 32, plc_model)
                    except ValueError:
                        pass  # Preserve the original reference when width is unresolved.
                    else:
                        (writes if index else reads).update(cells)
                        continue
        # A source-qualified metadata selector names a device; its stored
        # numeric/bit value is not a read. Indexed names still depend on Z/V.
        if any(reviewed_remote_device_identity(p) for p in identity_parameters[index]):
            continue  # The target CPU owns this device, including its value and range.
        if any(reviewed_direct_access_output_identity(p) for p in identity_parameters[index]):
            from plc.device_identity import direct_access_output_reference
            reference = direct_access_output_reference(text, plc_model)
            if reference:
                writes.add(reference['text'])
                if reference['index']:
                    reads.add(reference['index'])
            continue
        identity = [p for p in identity_parameters[index] if reviewed_comment_device_identity(p)]
        if identity:
            direct = parse_device_address(text, plc_model)
            indexed_name = parse_indexed_device_address(text, plc_model)
            if direct is not None:
                continue
            if indexed_name is not None and any(p.get('range', {}).get('index_modification') is True for p in identity):
                reads.add(indexed_name['index_text'])
                continue
        local_regions = region_slots.get(index, [])
        if (local_regions and any('addresses' in region for region in local_regions)
                and all('addresses' in region for region in local_regions if not region.get('condition'))):
            for region in local_regions:
                if 'addresses' not in region:
                    continue  # An unresolved conditional tail has no fixed address.
                if region['access'] in {'read', 'read_write'}:
                    reads.update(region['addresses'])
                if region['access'] in {'write', 'read_write'}:
                    writes.update(region['addresses'])
            continue
        if local_regions:
            if any(region['access'] in {'write', 'read_write'} for region in local_regions):
                write_indexes.add(index)
            if any(region['access'] in {'read', 'read_write'} for region in local_regions):
                read_write_indexes.add(index)
        external = external_operand_reference(text, plc_model)
        if external:
            reads.update(_expand_index_tokens(external['index_registers']))
            if index in write_indexes:
                writes.add(external['base'])
                if index in read_write_indexes:
                    reads.add(external['base'])
            else:
                reads.add(external['base'])
            continue
        definition = spec.operands[index] if spec is not None and index < len(spec.operands) else None
        try:
            digit = (digit_specified_operand_reference(text, plc_model, maximum_groups=definition.digit_groups_max)
                     if definition and definition.digit_groups_max else None)
        except ValueError:
            digit = None
        if digit and digit['indexed']:
            reads.update(_expand_index_tokens(digit['index_registers']))
            if index in write_indexes:
                writes.add(digit['base'])
                if index in read_write_indexes:
                    reads.add(digit['base'])
            else:
                reads.add(digit['base'])
            continue
        from plc.ordered_source import (
            indexed_literal_register,
            buffer_memory_reference,
            source_extended_reference,
            source_grouped_reference,
        )
        buffer = buffer_memory_reference(text)
        if buffer:
            if buffer['index']:
                reads.update(_expand_index_tokens([buffer['index']]))
            if index in write_indexes:
                writes.add(buffer['base'])
                if index in read_write_indexes:
                    reads.add(buffer['base'])
            else:
                reads.add(buffer['base'])
            continue
        extended = source_extended_reference(text)
        if extended:
            reads.update(_expand_index_tokens(extended['indexes']))
            if extended['indirect']:
                reads.add(extended['pointer'])
            if index in write_indexes:
                writes.add(extended['base'])
                if index in read_write_indexes:
                    reads.add(extended['base'])
            else:
                reads.add(extended['base'])
            continue
        source_grouped = source_grouped_reference(text)
        if source_grouped and source_grouped['index']:
            reads.update(_expand_index_tokens([source_grouped['index']]))
            if index in write_indexes:
                writes.add(source_grouped['base'])
                if index in read_write_indexes:
                    reads.add(source_grouped['base'])
            else:
                reads.add(source_grouped['base'])
            continue
        literal_index = indexed_literal_register(text, plc_model)
        if literal_index:
            # The integer is not a writable device. Only its index register
            # is a dependency; its runtime value remains source-unverified.
            reads.add(literal_index)
            continue
        indexed = _INDEXED_DEVICE_RE.fullmatch(text)
        if indexed:
            base = indexed.group("base").upper()
            index_register = indexed.group("index").upper()
            # The index register is always read to resolve the effective
            # address.  For a write operand, only the base memory family is
            # conservatively recorded as written; the external operand string
            # remains D100Z0/X0V1/etc. in ladder/CSV artifacts.
            reads.add(index_register)
            if index in write_indexes:
                writes.add(base)
                if index in read_write_indexes:
                    reads.add(base)
            else:
                reads.add(base)
            continue

        from plc.device_identity import digit_specified_devices, digit_specified_operand_devices
        try:
            definition = spec.operands[index] if spec is not None and index < len(spec.operands) else None
            grouped = (digit_specified_operand_devices(text, plc_model, maximum_groups=definition.digit_groups_max)
                       if definition is not None and definition.digit_groups_max else digit_specified_devices(text, plc_model))
        except ValueError:
            grouped = None
        tokens = set(grouped if grouped is not None else _device_tokens(operand, plc_model))
        # Only source-verified operand extents authorize consecutive-device
        # dependencies. Preserve ordinary imported catalog behavior otherwise.
        if (not any(not r.get('condition') for r in local_regions)
                and spec is not None and "operand_types" in spec.verified_fields
                and index < len(spec.operands)):
            from plc.validation import SUPPORTED_PLC_MODELS, parse_device_address, device_number_format
            definition = spec.operands[index]
            address = parse_device_address(text, plc_model) if plc_model in SUPPORTED_PLC_MODELS else None
            from plc.device_identity import operand_device_point_count
            points = operand_device_point_count(definition, address, plc_model) if address else definition.device_point_count
            if address and points > 1 and "." not in text:
                prefix, first = address
                radix = device_number_format(prefix, plc_model)
                extent = {prefix + format(first + offset, radix) for offset in range(points)}
                if all(parse_device_address(device, plc_model) is not None for device in extent):
                    tokens = extent
        if index in write_indexes:
            writes.update(tokens)
            if index in read_write_indexes:
                reads.update(tokens)
        else:
            reads.update(tokens)
    from plc.native_queue import table_access
    table_access(spec, op, operands or [], plc_model, device_state, reads, writes)
    if include_state:
        state_reads, state_writes = _instruction_state_access(spec, op, operands or [], plc_model)
        reads.update(state_reads)
        writes.update(state_writes)
    return reads, writes


def explicit_rung_accesses(rung, plc_model):
    """Yield operand accesses per instruction without CPU-maintained status changes."""
    for row in lower_rung_instructions(rung):
        if row.get('kind', 'instruction') != 'instruction':
            continue
        op = str(row['op']).upper()
        reads, writes = _ordinary_instruction_access(op, row['args'], plc_model=plc_model, include_state=False)
        yield op, sorted(reads, key=_device_sort_key), sorted(writes, key=_device_sort_key)


def analyze_instruction_access(
    opcode: Any, operands: Sequence[Any], *, plc_model: str = "FX3U", device_state=None
) -> Tuple[List[str], List[str]]:
    """Return possible device reads/writes. An unknown selector retains both directions."""
    from plc.target_identity import target_identity_state

    op = str(opcode or "").strip().upper()
    args = list(operands or [])
    reads: Set[str] = set()
    writes: Set[str] = set()
    members, reason = target_identity_state(plc_model)
    if members and reason is None and len(members) > 1:
        for member in members:
            member_reads, member_writes = analyze_instruction_access(op, args, plc_model=member, device_state=device_state)
            reads.update(member_reads)
            writes.update(member_writes)
        return (
            sorted(reads, key=_device_sort_key),
            sorted(writes, key=_device_sort_key),
        )
    if op.startswith(("LD", "AND", "OR")) and not (len(args) == 2 and re.search(r'[<=>]', op)):
        for operand in args:
            reads.update(_device_tokens(operand, plc_model))
    elif op not in {"ANB", "ORB", "MPS", "MRD", "MPP", "INV", "NOP"}:
        reads, writes = _instruction_access(op, args, plc_model=plc_model, device_state=device_state)
    return (
        sorted(reads, key=_device_sort_key),
        sorted(writes, key=_device_sort_key),
    )


def analyze_instruction_access_regions(opcode, operands, *, plc_model='FX3U', device_state=None):
    """Source-defined symbolic storage that cannot be replaced by head addresses."""
    from plc.target_identity import target_identity_state

    op, args = str(opcode or '').strip().upper(), list(operands or [])
    members, reason = target_identity_state(plc_model)
    if members and reason is None and len(members) > 1:
        regions = []
        for member in members:
            for region in analyze_instruction_access_regions(op, args, plc_model=member, device_state=device_state):
                if region not in regions:
                    regions.append(region)
        return regions
    from plc.native_data import no_operation
    if no_operation(op, args, plc_model):
        return []
    spec = DEFAULT_INSTRUCTION_REGISTRY.resolve_source_form(op, len(args), cpu=plc_model)
    from plc.native_bytes import selected_regions
    available = _instruction_operand_access_regions(spec, op, args, plc_model, device_state=device_state)
    regions = [region for region in selected_regions(available, op, plc_model, device_state)
               if isinstance(region['count'], Mapping) or region.get('requires')]
    from plc.native_storage import bmov_directions, bmov_regions
    if directions := bmov_directions(op, args, plc_model, device_state):
        regions = list(bmov_regions(regions, directions, plc_model))
    from plc.native_queue import table_access
    table_access(spec, op, args, plc_model, device_state, set(), set(), unresolved=regions)
    _instruction_state_access(spec, op, args, plc_model, unresolved=regions)
    return regions


def _rung_access_regions(rung, plc_model):
    regions = []
    for index, instruction in enumerate(lower_rung_instructions(rung)):
        for region in analyze_instruction_access_regions(instruction['op'], instruction.get('args', []),
                                                         plc_model=plc_model):
            regions.append({'instruction_index': index, **region})
    return regions


def analyze_rung_access(
    rung: Mapping[str, Any], *, plc_model: str = "FX3U"
) -> Tuple[List[str], List[str]]:
    from plc.target_identity import target_identity_state

    reads: Set[str] = set()
    writes: Set[str] = set()
    # A saved CPU menu option can cover multiple targets. A merged catalogue
    # entry can omit a verified operand width available on one member.
    members, reason = target_identity_state(plc_model)
    if members and reason is None and len(members) > 1:
        for member in members:
            member_reads, member_writes = analyze_rung_access(rung, plc_model=member)
            reads.update(member_reads)
            writes.update(member_writes)
        return sorted(reads, key=_device_sort_key), sorted(writes, key=_device_sort_key)
    if 'ordered_instructions' in rung:
        for row in rung['ordered_instructions']:
            if row.get('kind', 'instruction') != 'instruction':
                continue
            local_reads, local_writes = _instruction_access(row['op'], row['args'], plc_model=plc_model)
            reads.update(local_reads)
            writes.update(local_writes)
        return sorted(reads, key=_device_sort_key), sorted(writes, key=_device_sort_key)
    condition_elements: List[Mapping[str, Any]] = []
    header = rung.get("header_element")
    if isinstance(header, Mapping):
        condition_elements.append(header)
    condition_elements.extend(_walk_input_elements(rung.get("shared_inputs", []) or []))
    for branch in rung.get("branches", []) or []:
        condition_elements.extend(_walk_input_elements(branch.get("inputs", []) or []))
    for element in condition_elements:
        reads.update(_device_tokens(element.get("address", ""), plc_model))
        reads.update(_device_tokens(element.get("expression", ""), plc_model))

    for branch in rung.get("branches", []) or []:
        for output in branch.get("outputs", []) or []:
            output_type = str(output.get("type", "") or "").upper()
            if output_type in {"COIL", "PLS", "PLF"}:
                local_reads, local_writes = _instruction_access(
                    "OUT" if output_type == "COIL" else output_type,
                    [output.get("address", "")],
                    plc_model=plc_model,
                )
                reads.update(local_reads)
                writes.update(local_writes)
            elif output_type in {"TIMER", "COUNTER"}:
                local_reads, local_writes = _instruction_access(
                    "OUT",
                    [output.get("address", ""), output.get("value", "")],
                    plc_model=plc_model,
                )
                reads.update(local_reads)
                writes.update(local_writes)
            elif output_type == "APP_INSTR":
                local_reads, local_writes = _instruction_access(
                    output.get("opcode"), output.get("operands", []) or [], plc_model=plc_model
                )
                reads.update(local_reads)
                writes.update(local_writes)
            elif output_type == "BLOCK_OUTPUT":
                parts = str(output.get("expression", "") or "").strip().split()
                if parts:
                    local_reads, local_writes = _instruction_access(parts[0], parts[1:], plc_model=plc_model)
                    reads.update(local_reads)
                    writes.update(local_writes)
    return (
        sorted(reads, key=_device_sort_key),
        sorted(writes, key=_device_sort_key),
    )


def _normalize_io_map(
    confirmed_spec: Optional[Mapping[str, Any]] = None,
    io_map: Optional[Any] = None,
) -> Dict[str, Dict[str, Any]]:
    rows: List[Mapping[str, Any]] = []
    if isinstance(io_map, Mapping):
        for address, value in io_map.items():
            row = dict(value) if isinstance(value, Mapping) else {"label": str(value)}
            row.setdefault("address", address)
            rows.append(row)
    elif isinstance(io_map, list):
        rows.extend(item for item in io_map if isinstance(item, Mapping))
    elif isinstance(confirmed_spec, Mapping):
        rows.extend(
            item
            for item in (confirmed_spec.get("io_table", []) or [])
            if isinstance(item, Mapping)
        )

    normalized: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        address = _normalized_device(row.get("address"))
        if not address:
            continue
        prefix_match = _DEVICE_RE.fullmatch(address)
        value = {
            "kind": str(row.get("kind") or prefix_match.group(1) or prefix_match.group(4)).strip().upper(),
            "label": str(row.get("label") or row.get("description") or "").strip(),
            "source": str(row.get("source") or "confirmed").strip(),
        }
        normalized[address] = value
    return dict(sorted(normalized.items(), key=lambda item: _device_sort_key(item[0])))


def build_plc_ir(
    ladder: Mapping[str, Any],
    *,
    plc_model: str = "FX3U",
    program_name: str = "MAIN",
    revision: Any = 1,
    confirmed_spec: Optional[Mapping[str, Any]] = None,
    io_map: Optional[Any] = None,
    semantic_requirements: Optional[Sequence[Mapping[str, Any]]] = None,
    analysis_config: Optional[Mapping[str, Any]] = None,
    _canonicalize_devices: bool = True,
) -> Dict[str, Any]:
    if is_plc_ir(ladder):
        if semantic_requirements is None:
            logic = ladder.get("logic")
            if isinstance(logic, Mapping):
                semantic_requirements = logic.get("requirements")
        if analysis_config is None:
            analysis = ladder.get("analysis")
            if isinstance(analysis, Mapping):
                analysis_config = analysis.get("config")
        ladder = ir_to_ladder(ladder)
    if not isinstance(ladder, Mapping):
        raise PLCIRValidationError("ladder must be an object")
    if _canonicalize_devices:
        ladder = canonical_ladder_devices(ladder)
        semantic_requirements = canonical_requirement_devices(semantic_requirements)
        if isinstance(io_map, Mapping):
            io_map = canonical_device_map(io_map)
            io_map = {address: {**value, "address": address} if isinstance(value, Mapping) else value
                      for address, value in io_map.items()}
        elif isinstance(io_map, list):
            io_map = canonical_io_rows(io_map)
        elif isinstance(confirmed_spec, Mapping):
            io_map = canonical_io_rows(list(confirmed_spec.get("io_table", []) or []))
    rungs = ladder.get("rungs")
    comments = ladder.get("device_comments")
    if not isinstance(rungs, list) or not isinstance(comments, Mapping):
        raise PLCIRValidationError("ladder requires device_comments and rungs")

    networks: List[Dict[str, Any]] = []
    seen_networks: Set[str] = set()
    for order, raw_rung in enumerate(rungs):
        if not isinstance(raw_rung, Mapping):
            raise PLCIRValidationError(f"rungs[{order}] must be an object")
        rung = copy.deepcopy(dict(raw_rung))
        network_id = _network_id(rung.get("rung_id"))
        if network_id in seen_networks:
            raise PLCIRValidationError(f"duplicate network id {network_id}")
        seen_networks.add(network_id)
        reads, writes = analyze_rung_access(rung, plc_model=plc_model)
        networks.append(
            {
                "id": network_id,
                "order": order,
                "rung_id": rung.get("rung_id"),
                "comment": str(rung.get("debug_note", "") or ""),
                "instructions": lower_rung_instructions(rung),
                "reads": reads,
                "writes": writes,
                "ladder": rung,
            }
        )
        access_regions = _rung_access_regions(rung, plc_model)
        if access_regions:
            networks[-1]['access_regions'] = access_regions

    from plc.semantics import analyze_program_semantics

    semantic_analysis = analyze_program_semantics(
        networks,
        plc_model=plc_model,
        requirements=semantic_requirements,
    )
    networks = semantic_analysis["networks"]

    normalized_io = _normalize_io_map(confirmed_spec, io_map)
    readers: Dict[str, List[str]] = {}
    writers: Dict[str, List[str]] = {}
    for network in networks:
        for address in network["reads"]:
            readers.setdefault(address, []).append(network["id"])
        for address in network["writes"]:
            writers.setdefault(address, []).append(network["id"])

    from plc.device_identity import direct_access_output_reference
    normalized_comments = {}
    for address, comment in comments.items():
        identity = _normalized_device(address)
        if not identity:
            direct = direct_access_output_reference(address, plc_model)
            if direct and direct['text'] in writers:
                identity = direct['text']
        if identity:
            normalized_comments.setdefault(identity, str(comment))

    all_addresses = set(readers) | set(writers) | {
        address
        for address in (_normalized_device(value) for value in normalized_comments)
        if address
    } | set(normalized_io)
    devices: Dict[str, Dict[str, Any]] = {}
    for address in sorted(all_addresses, key=_device_sort_key):
        match = _DEVICE_RE.fullmatch(address)
        if match:
            prefix = (match.group(1) or match.group(4)).upper()
        else:
            from plc.ordered_source import buffer_memory_reference, source_extended_reference
            from plc.device_identity import external_operand_reference, direct_access_output_reference
            external = external_operand_reference(address, plc_model)
            direct = direct_access_output_reference(address, plc_model)
            extended = source_extended_reference(address)
            if not direct and not external and not buffer_memory_reference(address) and not extended:
                raise PLCIRValidationError('unresolved source access identity: ' + address)
            prefix = ('direct_access_output' if direct else
                      'link_direct' if external and external['form'] == 'link_direct' else 'QUALIFIED' if extended else 'U_G')
        read_by = readers.get(address, [])
        written_by = writers.get(address, [])
        if read_by and written_by:
            access = "read_write"
        elif written_by:
            access = "write"
        elif read_by:
            access = "read"
        else:
            access = "declared"
        declaration = normalized_io.get(address, {})
        devices[address] = {
            "kind": prefix,
            "comment": str(normalized_comments.get(address, "") or ""),
            "comment_declared": address in normalized_comments,
            "access": access,
            "read_by": list(read_by),
            "written_by": list(written_by),
        }
        if declaration:
            devices[address]["io"] = copy.deepcopy(declaration)

    from plc.static_analysis import analyze_static_program, normalize_analysis_config
    from plc.timing import analyze_scan_timing, assess_pulse_capture

    normalized_analysis_config = normalize_analysis_config(
        analysis_config,
        confirmed_spec=confirmed_spec,
        devices=devices,
    )
    if _canonicalize_devices:
        normalized_analysis_config = canonical_analysis_devices(normalized_analysis_config)
    timing = copy.deepcopy(semantic_analysis["timing"])
    timing_config = normalized_analysis_config.get("timing") or {}
    timing["performance"] = analyze_scan_timing(
        networks,
        plc_model=plc_model,
        scan_budget_ms=timing_config.get("scan_budget_ms"),
        scan_warning_ms=timing_config.get("scan_warning_ms", 15.0),
        allocation=timing_config.get("allocation") or {},
    )
    timing["pulse_capture_assessments"] = assess_pulse_capture(
        timing.get("requirements") or [],
        timing.get("coverage") or [],
        timing["performance"],
    )
    static_analysis = analyze_static_program(
        networks,
        devices=devices,
        timing=timing,
        logic=semantic_analysis["logic"],
        config=normalized_analysis_config,
        plc_model=plc_model,
    )
    from plc.ordered_source import source_coverage_findings, ordered_source_format
    source_findings = source_coverage_findings(networks, plc_model=plc_model)
    if source_findings:
        static_analysis['findings'].extend(source_findings)
        for finding in source_findings:
            severity = finding['severity']
            static_analysis['counts'][severity] = static_analysis['counts'].get(severity, 0) + 1
    normalized_name = str(program_name or "MAIN").strip() or "MAIN"
    payload: Dict[str, Any] = {
        "kind": IR_KIND,
        "schema_version": IR_SCHEMA_VERSION,
        "plc": _plc_descriptor(plc_model),
        "program_name": normalized_name,
        "revision": revision_from_value(revision),
        "networks": networks,
        "devices": devices,
        "timing": timing,
        "logic": semantic_analysis["logic"],
        "analysis": static_analysis,
        "io_map": normalized_io,
        "source": {
            "format": ordered_source_format(rungs) if any('ordered_instructions' in rung for rung in rungs) else "ladder_v1",
            "ladder_sha256": canonical_sha256(
                {"device_comments": normalized_comments, "rungs": rungs}
            ),
        },
    }
    return payload


def build_scan_view(program, *, plc_model=None, config=None):
    """Recompute ordered ladder effects from IR or its canonical networks.

    The detailed trace stays local. ST syntax trees and FBD connection graphs
    have their own evaluation/binding rules and are not ladder sequences.
    """
    from plc.scan_flow import derive_scan_view
    from plc.static_analysis import normalize_scan_context

    if isinstance(program, Mapping):
        if not is_plc_ir(program):
            raise PLCIRValidationError("build_scan_view requires ladder IR or canonical networks")
        networks = program["networks"]
        plc_model = plc_model or program["plc"]["cpu"]
        if config is None:
            config = program.get("analysis", {}).get("config")
    else:
        networks = program
    return derive_scan_view(networks, plc_model=str(plc_model or "FX3U").upper(),
                            context=normalize_scan_context((config or {}).get("scan")))


def ir_to_ladder(program: Mapping[str, Any]) -> Dict[str, Any]:
    if not is_plc_ir(program):
        if isinstance(program, Mapping) and isinstance(program.get("rungs"), list):
            return copy.deepcopy(dict(program))
        raise PLCIRValidationError("payload is neither PLC IR nor ladder JSON")
    comments = {
        str(address): str(record.get("comment", "") or "")
        for address, record in (program.get("devices", {}) or {}).items()
        if isinstance(record, Mapping)
        and (
            bool(record.get("comment_declared"))
            or bool(str(record.get("comment", "") or ""))
        )
    }
    networks = sorted(
        program.get("networks", []) or [],
        key=lambda item: int(item.get("order", 0)) if isinstance(item, Mapping) else 0,
    )
    rungs = []
    for network in networks:
        if not isinstance(network, Mapping) or not isinstance(network.get("ladder"), Mapping):
            raise PLCIRValidationError("each network requires a ladder object")
        rungs.append(copy.deepcopy(dict(network["ladder"])))
    return {"device_comments": comments, "rungs": rungs}


def validate_plc_ir(
    program: Mapping[str, Any],
    *,
    confirmed_spec: Optional[Mapping[str, Any]] = None,
    validate_ladder: bool = True,
    require_catalogued_instructions: bool | None = None,
) -> Mapping[str, Any]:
    _validated_ir(program, confirmed_spec=confirmed_spec, validate_ladder=validate_ladder,
                  require_catalogued_instructions=require_catalogued_instructions)
    return program


def _validated_ir(program, *, confirmed_spec=None, validate_ladder=True, require_catalogued_instructions=None):
    """Check the saved version unchanged and return the current derived view."""
    if not is_plc_ir(program):
        raise PLCIRValidationError(f"kind must be {IR_KIND!r}")
    if program.get("schema_version") != IR_SCHEMA_VERSION:
        raise PLCIRValidationError(
            f"unsupported schema_version {program.get('schema_version')!r}"
        )
    plc = program.get("plc")
    if not isinstance(plc, Mapping) or not str(plc.get("cpu", "")).strip():
        raise PLCIRValidationError("plc.cpu is required")
    if not str(program.get("program_name", "")).strip():
        raise PLCIRValidationError("program_name is required")
    revision = program.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise PLCIRValidationError("revision must be a non-negative integer")
    networks = program.get("networks")
    if not isinstance(networks, list):
        raise PLCIRValidationError("networks must be a list")
    seen_ids: Set[str] = set()
    seen_orders: Set[int] = set()
    for index, network in enumerate(networks):
        if not isinstance(network, Mapping):
            raise PLCIRValidationError(f"networks[{index}] must be an object")
        network_id = str(network.get("id", ""))
        if not network_id or network_id in seen_ids:
            raise PLCIRValidationError(f"invalid or duplicate network id {network_id!r}")
        seen_ids.add(network_id)
        order = network.get("order")
        if isinstance(order, bool) or not isinstance(order, int) or order in seen_orders:
            raise PLCIRValidationError(f"network {network_id} has invalid order")
        seen_orders.add(order)
        rung = network.get("ladder")
        if not isinstance(rung, Mapping):
            raise PLCIRValidationError(f"network {network_id} requires ladder")
        if _network_id(rung.get("rung_id")) != network_id:
            raise PLCIRValidationError(f"network {network_id} does not match rung_id")
        expected_instructions = lower_rung_instructions(rung)
        if network.get("instructions") != expected_instructions:
            raise PLCIRValidationError(f"network {network_id} instructions are stale")
        expected_reads, expected_writes = analyze_rung_access(rung, plc_model=str(plc["cpu"]))
        if network.get("reads") != expected_reads:
            raise PLCIRValidationError(f"network {network_id} reads are stale")
        if network.get("writes") != expected_writes:
            raise PLCIRValidationError(f"network {network_id} writes are stale")
        expected_regions = _rung_access_regions(rung, str(plc['cpu']))
        if network.get('access_regions', []) != expected_regions:
            raise PLCIRValidationError(f'network {network_id} storage regions are stale')
    if seen_orders != set(range(len(networks))):
        raise PLCIRValidationError("network order values must be contiguous from zero")
    if not isinstance(program.get("devices"), Mapping):
        raise PLCIRValidationError("devices must be an object")
    if not isinstance(program.get("timing"), Mapping):
        raise PLCIRValidationError("timing must be an object")
    if not isinstance(program.get("logic"), Mapping):
        raise PLCIRValidationError("logic must be an object")
    if not isinstance(program.get("analysis"), Mapping):
        raise PLCIRValidationError("analysis must be an object")
    if not isinstance(program.get("io_map"), Mapping):
        raise PLCIRValidationError("io_map must be an object")
    ladder = ir_to_ladder(program)
    source = program.get("source", {}) or {}
    if source.get('format') == 'instruction_sequence_v2':
        records = [row for network in networks for row in network['ladder'].get('ordered_instructions', [])]
        if [row.get('record_index') for row in records] != list(range(len(records))):
            raise PLCIRValidationError('ordered source records must retain their complete original order')
    expected_hash = str(source.get("ladder_sha256", "") or "")
    if expected_hash and expected_hash != canonical_sha256(ladder):
        raise PLCIRValidationError("source.ladder_sha256 does not match IR contents")
    options = dict(
        plc_model=str(plc.get("cpu", "FX3U")),
        program_name=str(program.get("program_name", "MAIN")),
        revision=revision,
        io_map=program.get("io_map", {}),
        semantic_requirements=(program.get("logic") or {}).get("requirements", []),
        analysis_config=(program.get("analysis") or {}).get("config", {}),
        _canonicalize_devices=False,
    )
    rebuilt = build_plc_ir(ladder, **options)
    mismatch = _ir_mismatch(program, rebuilt)
    if mismatch in {'networks', 'timing', 'analysis'}:
        # A previous GX2 IR may use a narrower special-device and timing
        # table. Accept a complete reconstruction, never a mix of versions.
        from plc.runtime_semantics import _scan_revision
        from plc.gx2_scan_facts import gx2_scan
        revisions = (['before_gx2_review'] if gx2_scan(options['plc_model'])
                     or options['plc_model'].startswith('FX5') else [])
        if options['plc_model'] == 'FX3U/FX3UC':
            revisions.append('before_menu_facts')
        if mismatch == 'analysis':
            revisions.append('before_decoders')
        for revision_name in revisions:
            token = _scan_revision.set(revision_name)
            try:
                if not _ir_mismatch(program, build_plc_ir(ladder, **options)):
                    mismatch = None
                    break
            finally:
                _scan_revision.reset(token)
    if mismatch:
        raise PLCIRValidationError(f"{mismatch} is stale or inconsistent")
    if validate_ladder:
        from plc.validation import validate_ladder_full

        if require_catalogued_instructions is None:
            require_catalogued_instructions = source.get('format') not in {
                'instruction_sequence_v1', 'instruction_sequence_v2'}
        validate_ladder_full(
            ladder,
            plc_model=str(plc.get("cpu", "FX3U")),
            confirmed_spec=confirmed_spec,
            require_catalogued_instructions=require_catalogued_instructions,
        )
    return rebuilt


def _ir_mismatch(program, rebuilt):
    for field in ("networks", "devices", "timing", "logic", "analysis", "io_map", "source"):
        if program.get(field) == rebuilt.get(field):
            continue
        if field == 'analysis':
            from plc.static_analysis import previous_explicit_graph, previous_scan_analysis
            saved = program.get(field)
            if previous_explicit_graph(saved, rebuilt[field]):
                saved = {**saved, 'dependency_graph': rebuilt[field]['dependency_graph']}
                if saved == rebuilt[field]:
                    continue
            previous = previous_scan_analysis(rebuilt[field])
            if saved == previous:
                continue
            if program['source'].get('format') in {'instruction_sequence_v1', 'instruction_sequence_v2'}:
                from plc.ordered_source import source_analysis_equivalent
                if (source_analysis_equivalent(saved, rebuilt[field])
                        or source_analysis_equivalent(saved, previous)):
                    continue
        return field
    return None


def apply_network_patch(program: Mapping[str, Any], patch: Mapping[str, Any]) -> Dict[str, Any]:
    """Apply a deterministic network-scoped patch and recompute all analysis."""

    validate_plc_ir(program, validate_ladder=False)
    if not isinstance(patch, Mapping):
        raise PLCIRValidationError("patch must be an object")
    base_revision = patch.get("base_revision")
    if base_revision is not None and base_revision != program.get("revision"):
        raise PLCIRValidationError(
            f"stale patch revision {base_revision!r}; current revision is {program.get('revision')}"
        )
    base_sha256 = str(patch.get("base_ir_sha256", "") or "")
    if base_sha256 and base_sha256 != canonical_sha256(program):
        raise PLCIRValidationError("stale patch base_ir_sha256")
    operations = patch.get("operations")
    if not isinstance(operations, list) or not operations:
        raise PLCIRValidationError("patch.operations must be a non-empty list")

    ladder = ir_to_ladder(program)
    rungs = ladder["rungs"]

    def index_by_network() -> Dict[str, int]:
        return {_network_id(rung.get("rung_id")): index for index, rung in enumerate(rungs)}

    for operation_index, raw_operation in enumerate(operations):
        if not isinstance(raw_operation, Mapping):
            raise PLCIRValidationError(f"operations[{operation_index}] must be an object")
        operation = str(raw_operation.get("operation", "") or "").strip().lower()
        indexes = index_by_network()
        target = str(raw_operation.get("network", "") or "").strip()
        if operation in {"modify_network", "replace_network"}:
            if target not in indexes:
                raise PLCIRValidationError(f"unknown network {target!r}")
            replacement = raw_operation.get("ladder")
            if not isinstance(replacement, Mapping):
                network_data = raw_operation.get("network_data")
                replacement = (
                    network_data.get("ladder")
                    if isinstance(network_data, Mapping)
                    else None
                )
            if not isinstance(replacement, Mapping):
                raise PLCIRValidationError(f"{operation} requires ladder")
            replacement = copy.deepcopy(dict(replacement))
            if _network_id(replacement.get("rung_id")) != target:
                raise PLCIRValidationError(
                    f"replacement rung_id must preserve network {target}"
                )
            rungs[indexes[target]] = replacement
        elif operation == "delete_network":
            if target not in indexes:
                raise PLCIRValidationError(f"unknown network {target!r}")
            del rungs[indexes[target]]
        elif operation == "add_network":
            replacement = raw_operation.get("ladder")
            if not isinstance(replacement, Mapping):
                network_data = raw_operation.get("network_data")
                replacement = (
                    network_data.get("ladder")
                    if isinstance(network_data, Mapping)
                    else None
                )
            if not isinstance(replacement, Mapping):
                raise PLCIRValidationError("add_network requires ladder")
            replacement = copy.deepcopy(dict(replacement))
            new_id = _network_id(replacement.get("rung_id"))
            if new_id in indexes:
                raise PLCIRValidationError(f"network {new_id} already exists")
            after = str(raw_operation.get("after", "") or "").strip()
            if after:
                if after not in indexes:
                    raise PLCIRValidationError(f"unknown after network {after!r}")
                rungs.insert(indexes[after] + 1, replacement)
            else:
                rungs.append(replacement)
        else:
            raise PLCIRValidationError(f"unsupported patch operation {operation!r}")

    comment_updates = patch.get("device_comments", {}) or {}
    if not isinstance(comment_updates, Mapping):
        raise PLCIRValidationError("device_comments patch must be an object")
    for raw_address, raw_comment in comment_updates.items():
        address = _normalized_device(raw_address)
        if not address:
            raise PLCIRValidationError(f"invalid comment address {raw_address!r}")
        # A patch key is an explicit update to one physical device. Remove its
        # old padding aliases before applying it, including explicit deletion.
        address = canonical_device(address)
        for alias in list(ladder["device_comments"]):
            if canonical_device(alias) == address:
                del ladder["device_comments"][alias]
        if raw_comment is not None:
            ladder["device_comments"][address] = str(raw_comment)

    current_revision = int(program.get("revision", 0))
    target_revision = patch.get("target_revision", current_revision + 1)
    if isinstance(target_revision, bool) or not isinstance(target_revision, int):
        raise PLCIRValidationError("target_revision must be an integer")
    if target_revision <= current_revision:
        raise PLCIRValidationError("target_revision must increase")
    rebuilt = build_plc_ir(
        ladder,
        plc_model=str(program.get("plc", {}).get("cpu", "FX3U")),
        program_name=str(program.get("program_name", "MAIN")),
        revision=target_revision,
        io_map=program.get("io_map", {}),
        semantic_requirements=(program.get("logic") or {}).get("requirements", []),
        analysis_config=(program.get("analysis") or {}).get("config", {}),
        _canonicalize_devices=False,
    )
    validate_plc_ir(rebuilt)
    return rebuilt


def apply_ladder_partial_to_ir(
    program: Mapping[str, Any],
    partial: Mapping[str, Any],
    *,
    target_revision: Optional[int] = None,
) -> Dict[str, Any]:
    """Compatibility bridge from the existing LLM partial-rung response."""

    if not isinstance(partial, Mapping) or partial.get("mode") != "partial":
        raise PLCIRValidationError('partial ladder update requires mode="partial"')
    operations: List[Dict[str, Any]] = []
    existing = {
        network["id"]
        for network in program.get("networks", []) or []
        if isinstance(network, Mapping)
    }
    for rung in partial.get("rungs", []) or []:
        network_id = _network_id(rung.get("rung_id"))
        operations.append(
            {
                "operation": "modify_network" if network_id in existing else "add_network",
                "network": network_id,
                "ladder": rung,
            }
        )
    for rung_id in partial.get("delete_rung_ids", []) or []:
        operations.append(
            {"operation": "delete_network", "network": _network_id(rung_id)}
        )
    if not operations:
        # A comments-only patch still needs one deterministic operation.  Reuse
        # the first network without changing it; the rebuilt IR remains exact.
        first = (program.get("networks", []) or [None])[0]
        if not isinstance(first, Mapping):
            raise PLCIRValidationError("cannot apply comments-only patch to an empty program")
        operations.append(
            {
                "operation": "modify_network",
                "network": first["id"],
                "ladder": first["ladder"],
            }
        )
    patch: Dict[str, Any] = {
        "base_revision": program.get("revision"),
        "base_ir_sha256": canonical_sha256(program),
        "operations": operations,
        "device_comments": partial.get("device_comments", {}) or {},
    }
    if target_revision is not None:
        patch["target_revision"] = target_revision
    return apply_network_patch(program, patch)


__all__ = [
    "IR_KIND",
    "IR_SCHEMA_VERSION",
    "PLCIRValidationError",
    "analyze_instruction_access",
    "analyze_instruction_access_regions",
    "analyze_rung_access",
    "apply_ladder_partial_to_ir",
    "apply_network_patch",
    "build_plc_ir",
    "canonical_sha256",
    "ir_to_ladder",
    "is_plc_ir",
    "lower_rung_instructions",
    "revision_from_value",
    "validate_plc_ir",
]

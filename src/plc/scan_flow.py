# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Derived, non-persisted view of one ladder scan.

Source positions are stable even across display-rung continuations. A position
is an execution order only inside a known cyclic task. Guards are alternatives
of conjunctions of sampled contacts; None means unknown, never unconditional.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
import re

from plc.device_identity import canonical_operand
from plc.instruction_binding import integer_operand, scan_operand_access
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY, InstructionCategory, condition_connector
from plc.ordered_source import project_ordered_graph, split_ordered_circuits, source_label_reference
from plc.runtime_semantics import control_runtime_facts
from plc.validation import (
    device_address_radix, is_bit_device, parse_device_reference,
    parse_indexed_device_address,
)


@dataclass(frozen=True)
class Contact:
    position: int
    device: str
    relation: str
    value: int | str | None = None

    @property
    def key(self):
        return self.device, self.relation, self.value


Guard = tuple[tuple[Contact, ...], ...]
_TRUE = ((),)
_NEGATE = {'on': 'off', 'off': 'on', '=': '<>', '<>': '=', '>': '<=', '<=': '>', '>=': '<', '<': '>='}
_REVERSE = {'<': '>', '>': '<', '>=': '<=', '<=': '>=', '=': '=', '<>': '<>'}
_EDGES = {'rising', 'falling'}
_MAX_PATHS = 64
_MAX_POINTS = 1024


@dataclass(frozen=True)
class StorageRegion:
    access: str
    space: str
    radix: int
    start: int
    length: int | None
    unit: str
    bit_offset: int | None = None
    index: str = ''
    offsets: range | None = range(1)
    unknown: str = ''

    @property
    def stride(self):
        return self.offsets.step if self.offsets else None

    @property
    def intervals(self):
        """Inclusive intervals in device numbers. Keep holes between slots."""
        if self.unknown or not self.length or not self.offsets or len(self.offsets) > _MAX_POINTS:
            return ()
        return tuple((self.start + i, self.start + i + self.length - 1) for i in self.offsets)

    def address(self, number):
        return self.space + format(number, {8: 'o', 10: 'd', 16: 'X'}[self.radix])


@dataclass(frozen=True)
class ScanStep:
    position: int
    order: int | None
    network: str
    rung_id: int | str | None
    instruction_index: int
    path: str
    op: str
    args: tuple[str, ...]
    reads: frozenset[str]
    writes: frozenset[str]
    regions: tuple[StorageRegion, ...]
    guard: Guard | None
    trigger: str
    comparison: Contact | None
    constant: int | None
    unknown: tuple[str, ...]

    @property
    def controls(self):
        return frozenset(t.device for path in self.guard or () for t in path if t.device)

    def requires(self, device, relation='on'):
        return bool(self.guard) and all(any(t.device == device and t.relation == relation for t in path)
                                        for path in self.guard)


@dataclass(frozen=True)
class ScanView:
    steps: tuple[ScanStep, ...]
    always_on: frozenset[str]
    first_scan: frozenset[str]
    external_writes: frozenset[str]
    unknown: tuple[str, ...]


def _contact(row, position):
    op, args = row['op'], row['args']
    compare = re.search(r'(<>|>=|<=|=|>|<)$', op)
    if compare and len(args) == 2:
        left, right = args
        relation = compare[1]
        if integer_operand(left) is not None:
            left, right, relation = right, left, _REVERSE[relation]
        literal = integer_operand(right)
        return Contact(position, left, relation, right if literal is None else literal)
    if len(args) != 1 or compare or op.endswith(('PI', 'FI', 'CHK')):
        return None
    relation = {'I': 'off', 'P': 'rising', 'F': 'falling'}.get(op[-1], 'on')
    return Contact(position, args[0], relation)


def _join(a, b, *, either=False):
    if a is None or b is None:
        return None
    if either:
        return a + b if len(a) + len(b) <= _MAX_PATHS else None
    if len(a) * len(b) > _MAX_PATHS:
        return None
    return tuple(left + right for left in a for right in b)


def _invert(guard):
    result = _TRUE
    if guard is None:
        return None
    for path in guard:
        if len(path) > _MAX_PATHS or any(t.relation not in _NEGATE for t in path):
            return None
        result = _join(result, tuple((replace(t, relation=_NEGATE[t.relation]),) for t in path))
    return result


def _guards(rows):
    """Resolve the existing accumulator graph. Saved junctions keep read positions."""
    guards = {}
    for _, circuit, _ in split_ordered_circuits(rows):
        anchors = {}

        def resolve(node, depth=0):
            kind = node['kind']
            if depth > 64:
                return None
            if kind == 'reference':
                return anchors.get(node['anchor'])
            if kind == 'true':
                return _TRUE
            if kind in {'and', 'or'}:
                result = _TRUE if kind == 'and' else ()
                for child in node['children']:
                    result = _join(result, resolve(child, depth + 1), either=kind == 'or')
                    if result is None:
                        break
                return result
            if kind == 'unknown':
                return None
            row = circuit[node['source_index']]
            if kind == 'contact':
                term = _contact(row, row['position'])
                return ((term,),) if term else None
            guard = resolve(node['child'], depth + 1)
            if kind == 'invert':
                return _invert(guard)
            falling = row['op'] == 'MEF'
            edge = Contact(row['position'], '', 'falling' if falling else 'rising')
            return _join(_invert(guard) if falling else guard, ((edge,),))

        for event in project_ordered_graph({'ordered_instructions': circuit}):
            if event['kind'] == 'expression':
                anchors[event['anchor']] = resolve(event['expression'])
            elif event['kind'] == 'output':
                guards[circuit[event['source_index']]['position']] = anchors.get(event['anchor'])
            elif event['kind'] == 'barrier':
                guards[circuit[event['source_index']]['position']] = None
    return guards


def _trigger(op, guard, pulse):
    if pulse or op == 'PLS':
        return 'rising'
    if op == 'PLF':
        return 'falling'
    if guard is None:
        return 'unknown'
    kinds = set()
    for path in guard:
        kinds.update({term.relation for term in path if term.relation in _EDGES} or {'level'})
    return next(iter(kinds)) if len(kinds) == 1 else 'mixed'


def implies(guard, required, always_on=()):
    """Every enabling path contains a complete required path."""
    if not guard or not required:
        return False
    required_keys = [{t.key for t in path if t.device not in always_on or t.relation != 'on'}
                     for path in required]
    return all(any(keys <= {t.key for t in path} for keys in required_keys) for path in guard)


def _transfer_guard(guard, steps, external, selector='M8024'):
    """An enabling contact proves a mode only while its sampled value holds."""
    if not guard or not selector or selector in external:
        return None
    space = selector.rstrip('0123456789')
    for relation in ('on', 'off'):
        samples = [max((t.position for t in path if t.device == selector and t.relation == relation),
                       default=-1) for path in guard]
        earliest = min(samples)
        if earliest < 0:
            continue
        for step in reversed(steps):
            if step.position <= earliest:
                return {selector: relation == 'on'}
            if (selector in step.writes or step.unknown
                    or any(r.access == 'write' and r.space == space and (r.index or r.unknown)
                           for r in step.regions)):
                break
    return None


def _storage(op, args, model, *, device_state=None):
    from plc.validation import SUPPORTED_PLC_MODELS
    from plc.device_profiles import has_current_value
    from plc.native_storage import bmov_directions
    directions = bmov_directions(op, args, model, device_state)
    reads, writes, counts, spec = scan_operand_access(op, args, model, device_state=device_state)
    from plc.fx_registers import areas as file_areas, scan_regions
    if areas := file_areas(spec, op, args, model):
        return reads, writes, scan_regions(areas, reads, writes), spec, set()
    regions, unknown = [], set()
    if len(directions) > 1:
        unknown.add('bmov_direction')
    if model not in SUPPORTED_PLC_MODELS:
        return reads, writes, (), spec, {'device_profile'}
    if any(source_label_reference(a) for a in args):
        unknown.add('unbound_label')
    # Treat indexed operands symbolically. The conservative IR contains a
    # head address, which does not mean the offset is zero in this scan.
    for access, points in (('read', reads), ('write', writes)):
        heads = points.copy()
        remaining = heads.copy()
        for i, arg in enumerate(args):
            indexed = parse_indexed_device_address(arg, model)
            head = indexed['base_text'] if indexed else arg
            if head not in heads:
                continue
            if directions and i < 2:
                reverse = (i == 0) if access == 'write' else (i == 1)
                if reverse not in directions:
                    continue
            elif spec and i < len(spec.operands):
                if access == 'write' and i not in spec.write_indexes:
                    continue
                if access == 'read' and i in spec.write_indexes and i not in spec.read_write_indexes:
                    continue
            ref = parse_device_reference(head, model)
            if not ref:
                continue
            space, number, bit = ref['prefix'], ref['number'], ref['bit']
            radix = device_address_radix(space, model)
            numeric = (spec and 'operand_types' in spec.verified_fields and i < len(spec.operands)
                       and spec.operands[i].data_type in {'word', 'dword', 'real', 'lreal'}
                       and has_current_value(space, model))
            words = bit is None and (numeric or not is_bit_device(head, model))
            bit_span = (bit is None and not words and spec and i < len(spec.operands)
                        and spec.operands[i].data_type == 'bit')
            length = counts.get(i, 1) if words or (bit_span and not has_current_value(space, model)) else 1
            index = indexed['index_text'] if indexed else ''
            region = StorageRegion(access, space, radix, number, length, 'words' if words else 'bits',
                                   bit, index, None if index else range(1))
            if length is None:
                region = replace(region, unknown='dynamic_length')
            elif length > 1:
                end = region.address(number + length - 1)
                if not parse_device_reference(end, model):
                    region = replace(region, unknown='device_range')
                elif not index and length <= _MAX_POINTS:
                    extent = {region.address(n) for n in range(number, number + length)}
                    if all(parse_device_reference(a, model) for a in extent):
                        points.update(extent)
                        remaining.difference_update(extent)
                    else:
                        region = replace(region, unknown='device_range')
            if index:
                points.add(arg)
                if head not in args:
                    points.discard(head)
            remaining.discard(head)
            regions.append(region)
        # Preserve implicit status devices, block tails and ZRST interiors.
        for point in sorted(remaining):
            ref = parse_device_reference(point, model)
            if not ref:
                unknown.add('unresolved_storage')
                continue
            space = ref['prefix']
            regions.append(StorageRegion(access, space, device_address_radix(space, model), ref['number'],
                                         1, 'bits' if is_bit_device(point, model) else 'words', ref['bit']))
    return reads, writes, tuple(regions), spec, unknown


def incremented_device(step):
    """Track a counter or pointer advanced by one, including commuted ADD."""
    if step.op in {'INC', 'DINC', 'INCP', 'DINCP'} and step.args:
        return step.args[0]
    if (step.op in {'ADD', 'DADD', '+', 'D+'} and len(step.args) in (2, 3)
            and step.args[-1] in step.reads and any(integer_operand(a) == 1 for a in step.args[:-1])):
        return step.args[-1]
    return None


def _ring_domains(steps, first_scan, always_on):
    """Prove 0..n-1 at scan entry from initialization and guarded wrap.

    A comparison on its own is insufficient. All writers must preserve the
    invariant, and the wrap must sample the new pointer after the increment.
    """
    writers = defaultdict(list)
    for step in steps:
        for device in step.writes:
            writers[device].append(step)
    domains = {}
    for device, rows in writers.items():
        inc = [r for r in rows if r.op in {'INC', 'ADD', '+'} and incremented_device(r) == device]
        if (len(inc) != 1 or any(r is not inc[0] and
                (r.op != 'MOV' or r.constant != 0 or r.args[-1] != device) for r in rows)):
            continue
        update = inc[0]
        for wrap in rows:
            if wrap.position <= update.position or wrap.trigger != 'level' or not wrap.guard:
                continue
            for path in wrap.guard:
                for test in path:
                    if (test.device != device or test.position <= update.position
                            or test.relation not in {'>=', '>'} or type(test.value) is not int):
                        continue
                    limit = test.value + int(test.relation == '>')
                    rest = tuple(t for t in path if t != test)
                    if not 1 < limit <= 32767 or not implies(update.guard, (rest,), always_on):
                        continue
                    if any(update.position < writer.position < t.position
                           for t in rest for writer in writers.get(t.device, ())):
                        continue
                    for init in rows:
                        if init.position >= update.position or init.constant != 0 or init.trigger != 'level':
                            continue
                        # Cold initialization may be unconditional on first scan,
                        # or clamp both out-of-range tails of a retained pointer.
                        initial = first_scan | always_on
                        checks = [{t.key for t in p if t.device not in initial or t.relation != 'on'}
                                  for p in init.guard or ()]
                        low = any(c in ({(device, '<', 0)}, {(device, '<=', -1)}) for c in checks)
                        high = any(c in ({(device, '>=', limit)}, {(device, '>', limit - 1)}) for c in checks)
                        if set() in checks or low and high:
                            domains[device] = (range(limit), init.position, update.position, wrap.position)
    return domains


def _guard_domain(device, step, last_write):
    if not step.guard:
        return None
    domains = []
    for path in step.guard:
        low, high = None, None
        for t in path:
            if t.device != device or t.position <= last_write or type(t.value) is not int:
                continue
            if t.relation in {'>=', '>', '='}:
                low = max(low if low is not None else -32768, t.value + int(t.relation == '>'))
            if t.relation in {'<=', '<', '='}:
                high = min(high if high is not None else 32767, t.value - int(t.relation == '<'))
        if low is None or high is None or low > high:
            return None
        domains.append(range(low, high + 1))
    return domains[0] if all(d == domains[0] for d in domains) else None


def _calculate(step, value):
    args = step.args
    if step.op == 'MOV' and len(args) == 2:
        return value(args[0])
    if step.op not in {'MUL', '*', 'ADD', '+', 'SUB', '-'} or len(args) != 3:
        return None
    left, right = value(args[0]), value(args[1])
    if not left or not right or min(len(left), len(right)) != 1:
        return None
    def compute(a, b):
        if step.op in {'MUL', '*'}:
            return a * b
        return a + b if step.op in {'ADD', '+'} else a - b
    first, last = sorted((compute(left[0], right[0]), compute(left[-1], right[-1])))
    # A wrapped low word cannot stand in for an unbounded mathematical product.
    if first < -32768 or last > 32767:
        return None
    return range(first, last + 1, (last - first) // max(1, max(len(left), len(right)) - 1) or 1)


def _bind_indexes(steps, first_scan, always_on, external, ranges, model):
    rings = _ring_domains(steps, first_scan, always_on)
    definitions, last_write = {}, {}
    result = []
    for step in steps:
        def value(device):
            literal = integer_operand(device)
            if literal is not None:
                return range(literal, literal + 1) if -32768 <= literal <= 32767 else None
            if device in external or step.order is None:
                return None
            if device in definitions:
                domain, writer = definitions[device]
                if (implies(step.guard, writer.guard, always_on)
                        and all(last_write.get(t.device, -1) < t.position
                                for path in writer.guard for t in path)):
                    return domain
            guarded = _guard_domain(device, step, last_write.get(device, -1))
            if guarded:
                return guarded
            if device in rings:
                domain, init, inc, wrap = rings[device]
                if init < step.position <= inc or wrap < step.position:
                    return domain
            if device in ranges and device not in last_write:
                lo, hi = ranges[device]
                return range(lo, hi + 1)
            return None

        regions = []
        for region in step.regions:
            if region.index:
                offsets = value(region.index)
                reason = region.unknown
                if not offsets:
                    reason = reason or 'index_domain'
                elif len(offsets) > _MAX_POINTS:
                    reason = reason or 'expansion_limit'
                elif region.length:
                    begin, end = region.start + offsets[0], region.start + offsets[-1] + region.length - 1
                    if begin < 0 or not parse_device_reference(region.address(end), model):
                        reason = reason or 'device_range'
                region = replace(region, offsets=offsets, unknown=reason)
            regions.append(region)
        result.append(replace(step, regions=tuple(regions)))
        computed = _calculate(step, value) if step.trigger == 'level' and step.writes else None
        for device in step.writes:
            last_write[device] = step.position
            definitions.pop(device, None)
        if computed and step.args[-1] in step.writes:
            definitions[step.args[-1]] = computed, step
    return result


def derive_scan_view(networks, *, plc_model, context):
    """Build one view without embedding its potentially large trace in receipts."""
    runtime = control_runtime_facts(plc_model)
    always_on = frozenset(runtime.get('always_on', ()))
    first_scan = frozenset(runtime.get('first_scan', {}).get('devices', ()))
    external = frozenset(context.get('external_writes', ()))
    unknown = set()
    rows = []
    tasks, orders = set(), set()
    for network in networks:
        source = network.get('ladder') or {}
        tasks.add(str(network.get('task_id', source.get('task_id', network.get('task', '')))))
        kind = network.get('task_kind', source.get('task_kind', context.get('task_kind', 'scan')))
        if (kind not in {'scan', 'cyclic'} or network.get('interrupt') or source.get('interrupt')
                or network.get('id') in context.get('unordered_networks', ())):
            unknown.add('task_order')
        if type(network.get('order')) is not int or network['order'] in orders:
            unknown.add('network_order')
        orders.add(network.get('order'))
        for i, ins in enumerate(network.get('instructions') or ()):
            rows.append({**ins, 'op': str(ins.get('op', '')).upper(),
                         'args': tuple(canonical_operand(str(a).strip().upper()) for a in ins.get('args', ())),
                         'network': network, 'index': i, 'position': len(rows)})
    if len(tasks) > 1:
        unknown.add('cross_task')
    if not unknown and any(a['order'] >= b['order'] for a, b in zip(networks, networks[1:])):
        unknown.add('network_order')
    guards = _guards(rows)
    steps = []
    for row in rows:
        network, pos, op, args = row['network'], row['position'], row['op'], row['args']
        kind = row.get('kind', 'instruction')
        if kind in {'note', 'statement'}:
            continue
        guard = guards.get(pos, _TRUE)
        if kind != 'instruction':
            unknown.add('opaque_control')
            continue
        state = _transfer_guard(guard, steps, external) if op in ('BMOV', 'BMOVP') and not unknown else None
        if op in ('RS', 'CCD', 'CCDP') and not unknown:
            from plc.native_bytes import selector
            state = _transfer_guard(guard, steps, external, selector(op, plc_model))
        reads, writes, regions, spec, missing = _storage(op, args, plc_model, device_state=state)
        connector = condition_connector(op)
        if ((spec and spec.category == InstructionCategory.PROGRAM_CONTROL and op not in {'NOP', 'END'})
                or (not spec and not connector and op not in {'ANB', 'ORB', 'INV', 'MEP', 'MEF', 'NOP', 'END'})
                or op == 'END' and any(r['op'] for r in rows[pos + 1:])):
            unknown.add('control_flow')
        if guard is None:
            missing.add('enable_condition')
        if external.intersection(reads | writes | {t.device for p in guard or () for t in p}):
            missing.add('external_write_order')
        test = _contact(row, pos) if connector else None
        form = DEFAULT_INSTRUCTION_REGISTRY.resolve_catalog_form(op, cpu=plc_model)
        pulse = bool((form and form.pulse) or (spec and spec.execution_form == 'pulse'))
        trigger = _trigger(op, ((test,),) if test else guard, pulse)
        constant = (integer_operand(args[0]) if op in {'MOV', 'MOVP', 'DMOV', 'DMOVP'} and len(args) == 2
                    else 1 if op == 'SET' else 0 if op == 'RST' else None)
        path = row.get('path') or f"instructions[{row['index']}]"
        path = f"$.rungs[{network.get('order')}].{path}"
        steps.append(ScanStep(pos, pos if not unknown else None, network['id'], network.get('rung_id'),
                              row['index'], path, op, args, frozenset(reads), frozenset(writes), regions,
                              guard, trigger, test if test and test.value is not None else None,
                              constant, tuple(sorted(missing))))
    if unknown:
        steps = [replace(step, order=None) for step in steps]
    if any(region.index for step in steps for region in step.regions):
        steps = _bind_indexes(steps, first_scan, always_on, external, context.get('ranges', {}), plc_model)
    return ScanView(tuple(steps), always_on, first_scan, external, tuple(sorted(unknown)))

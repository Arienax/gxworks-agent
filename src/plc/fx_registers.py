# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""FX3 extension registers, JY997D16601-R, FNC 290 to 295.

R is RAM. The same numbered ER is an implicit flash or EEPROM operand.
Address-only designators, words per scan and sectors have different units.
"""
from __future__ import annotations

from dataclasses import dataclass

from plc.ql_data import _slot, native_contract


_G = ('FX3G', 'FX3GC')
_U = ('FX3U', 'FX3UC')
_TRANSFER = ('LOADR', 'RWER')
PAGES = {'LOADR': (717, 718, 719), 'SAVER': (720, 721, 722, 723, 724, 725),
         'INITR': (728, 729, 730), 'LOGR': (731, 732, 733, 734),
         'RWER': (735, 736, 737, 738, 740), 'INITER': (741, 742, 743)}
FORMS = {base + suffix: base for base in PAGES for suffix in (('',) if base == 'SAVER' else ('', 'P'))}
SECTOR = 2048
LOG_DATA = 1926


def family(op, model):
    name = FORMS.get(op)
    if name and (model in _U or name in _TRANSFER and model in _G):
        return name


def layout(base):
    # (name, native access, device columns, index modification allowed)
    head = ('S', 'write' if base in ('LOADR', 'INITR') else
            'control' if base == 'INITER' else 'read', 'R', True)
    if base in _TRANSFER:
        return (head, ('N', 'read', 'DKH', False))
    n = ('N', 'read', 'KH', False)
    if base == 'LOGR':
        return (('S', 'read', 'TCD', True), ('M', 'read', 'DKH', False),
                ('D1', 'read_write', 'R', False), n, ('D2', 'write', 'D', True))
    if base == 'SAVER':
        return (head, n, ('D', 'write', 'D', True))
    return (head, n)


def contracts(source):
    for op, base in FORMS.items():
        cpus = [cpu for cpu in _G + _U if family(op, cpu)]
        slots = []
        for name, role, allowed, _ in layout(base):
            slot = _slot(name, role, count=SECTOR if base == 'SAVER' and name == 'S' else 1)
            slot['device_prefixes'] = [p for p in allowed if p not in 'KH']
            if 'K' in allowed:
                slot['integer_literal_widths'] = dict(K=16, H=16)
            slots.append(slot)
        row = native_contract(op, slots, cpus, op != base, source, PAGES[base], ('instruction_width',))
        yield dict(row, instruction_width=16)


def matches(spec, op, model):
    base = family(op, model)
    return bool(base and spec and spec.supports_cpu(model) and
                {'operand_order', 'operand_roles', 'operand_types'} <= set(spec.verified_fields) and
                any(s.get('manual') == 'JY997D16601' and s.get('revision') == 'R'
                    and s.get('pdf_page') == PAGES[base][0] for s in spec.contract_sources))


def _address(arg, model):
    from plc.validation import parse_device_address, parse_indexed_device_address
    if indexed := parse_indexed_device_address(arg, model):
        return (*indexed['base'], indexed['index_text'])
    if direct := parse_device_address(arg, model):
        return (*direct, '')


def limits(base, model, name):
    if base in _TRANSFER:
        return (0, 32767) if model in _U else (1, 24000)
    if base == 'SAVER':
        return 0, SECTOR
    if base == 'LOGR':
        return (1, 8000) if name == 'M' else (1, 16)
    # R pp.728,741 do not specify how zero is treated. Do not import
    # the transfer sentinel or assume an initialization of zero words.
    return 0, 16


def operand_issue(op, args, model):
    from plc.fx_tables import _number
    from plc.ordered_source import source_label_reference
    base = family(op, model)
    if not base or not isinstance(args, (list, tuple)) or len(args) != len(layout(base)):
        return None

    def problem(i, message):
        return dict(code='FX_EXTENSION_REGISTER_OPERAND', severity='error',
                    dimension='constraints.operand_range', operand_index=i, operand=args[i],
                    message=f'{op} on {model}: {message}', sources=[dict(
                        manual_number='JY997D16601', revision='R', pdf_pages=list(PAGES[base]))])

    for i, (name, _, allowed, indexed) in enumerate(layout(base)):
        if not isinstance(args[i], str) or source_label_reference(args[i]):
            continue
        token = args[i].strip().upper()
        point = _address(token, model)
        number = _number(token)
        if number is not None and token[0] in allowed:
            lo, hi = limits(base, model, name)
            if not lo <= number <= hi:
                return problem(i, f'{name} must be in {lo}..{hi}')
        elif not point or point[0] not in allowed or (point[2] and not indexed):
            return problem(i, f'{name} requires {"/".join(allowed)}' +
                           ('' if indexed else ' without index modification'))
        elif point[0] == 'R' and not point[2] and base not in _TRANSFER and point[1] % SECTOR:
            return problem(i, 'R must be a sector head (multiple of 2048)')
        elif point[0] == 'C' and not point[2] and point[1] >= 200:
            return problem(i, 'C200 to C255 cannot be logged')
    for area in spans(op, args, model) or ():
        if area.outside:
            return problem(area.position, f'{area.space} area exceeds the available word range')


@dataclass(frozen=True)
class Span:
    position: int
    access: str
    space: str
    first: int
    index: str
    size: int | None
    outside: bool = False
    count_register: str = ''
    optional_cassette: bool = False

    @property
    def head(self):
        return self.space + str(self.first)

    @property
    def dependencies(self):
        return [token for token in (self.index, self.count_register) if token]

    def region(self, *, expand):
        data = dict(operand_index=self.position, head=self.head + self.index, access=self.access,
                    unit='words', dependencies=self.dependencies,
                    count=self.size, resolved_count=self.size)
        requires = []
        if self.optional_cassette:
            data['condition'] = dict(context='memory_cassette', equals='present')
            requires.append('memory_cassette_presence')
        if self.outside:
            requires.append('storage_region_exceeds_device_range')
        if self.index:
            requires.append('indexed_effective_address')
        if self.size is None:
            requires.append('device_value:' + self.count_register if self.count_register
                            else 'storage_count_not_resolved')
            del data['resolved_count']
        elif expand and not self.index:
            data['addresses'] = [self.space + str(self.first + j) for j in range(self.size)]
        if requires:
            data['requires'] = requires
        return data


def spans(op, args, model):
    """Possible accesses over the operation, including progress and implicit ER.

    LOGR may write the full area. Only its trailing position-control words
    are read to find the next slot. INITR and LOGR can run without a cassette.
    """
    from plc.fx_tables import _number
    from plc.validation import parse_device_address

    base = family(op, model)
    if not base or not isinstance(args, (list, tuple)) or len(args) != len(layout(base)):
        return None
    operands = [str(arg).strip().upper() for arg in args]
    heads = [_address(arg, model) for arg in operands]
    values = [_number(arg) for arg in operands]
    for i, (_, _, allowed, _) in enumerate(layout(base)):
        if heads[i] and heads[i][0] in allowed:
            continue
        if values[i] is None or operands[i][0] not in allowed:
            return None
    result = []

    def add(i, access, size, *, space=None, offset=0, register='', optional=False):
        area, start, ix = heads[i]
        area = space or area
        start += offset
        outside = False
        if not ix and size:
            end = start + size - 1
            if area in ('R', 'ER'):
                end_limit = 32767 if model in _U else 23999
                outside = end > end_limit
                size = max(0, min(end_limit + 1 - start, size))
            elif (area == 'C' and end >= 200) or not parse_device_address(area + str(end), model):
                outside, size = True, None
        result.append(Span(i, access, area, start, ix, size, outside, register, optional))

    if base in _TRANSFER or base == 'LOGR':
        reg = operands[1] if heads[1] else ''
        if reg:
            add(1, 'read', 1)
        lo, hi = limits(base, model, 'M' if base == 'LOGR' else 'N')
        amount = values[1]
        if amount is not None and not lo <= amount <= hi:
            amount = None
        if amount == 0:
            amount = 32768
        add(0, 'write' if base == 'LOADR' else 'read', amount, register=reg)
        if base in _TRANSFER:
            add(0, 'read' if base == 'LOADR' else 'write', amount, space='ER', register=reg)
    if base == 'SAVER':
        add(0, 'read', SECTOR)
        add(0, 'write', SECTOR, space='ER')
        add(2, 'write', 1)
    if base in ('INITR', 'INITER', 'LOGR'):
        dest = 2 if base == 'LOGR' else 0
        n = values[dest + 1]
        size = n * SECTOR if n is not None and 1 <= n <= 16 else None
        if base == 'LOGR':
            if size:
                add(dest, 'read', (SECTOR - LOG_DATA) * n, offset=LOG_DATA * n)
            else:
                add(dest, 'read', None)
            add(4, 'write', 1)
        if base != 'INITER':
            add(dest, 'write', size)
        add(dest, 'write', size, space='ER', optional=base != 'INITER')
    return result


def areas(spec, op, args, model):
    if matches(spec, op, model):
        return spans(op, args, model)


def scan_regions(extents, reads, writes):
    """Keep large flash transfers in adjacent ranges, including indexed ER mirrors."""
    from plc.scan_flow import StorageRegion

    regions = []
    for area in extents:
        unknown = ('device_range' if area.outside else 'dynamic_length' if area.size is None else '')
        regions.append(StorageRegion(area.access, area.space, 10, area.first, area.size, 'words',
                                     index=area.index, offsets=None if area.index else range(1), unknown=unknown))
        if area.index:
            points = reads if area.access == 'read' else writes
            points.add(area.head + area.index)
            if not any(other.head == area.head and other.access == area.access and not other.index
                       for other in extents):
                points.discard(area.head)
    for device in sorted(set().union(*(area.dependencies for area in extents))):
        # A dynamic count is already an ordinary word operand.
        if any(area.index == device for area in extents):
            regions.append(StorageRegion('read', device[0], 10, int(device[1:]), 1, 'words'))
    if 'M8029' in writes:
        regions.append(StorageRegion('write', 'M', 10, 8029, 1, 'bits'))
    return tuple(regions)

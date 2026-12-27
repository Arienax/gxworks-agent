# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""Native Q/L data processing in SH-080809ENG-X.

Order is the LD diagram order. A structured block may put a mutable
table on the input side and the completion contact on the output side.
This does not make the table read-only.
"""
from __future__ import annotations

import re

_SORT = ('SORT', 'DSORT')
_MEAN = ('MEAN', 'MEANP', 'DMEAN', 'DMEANP')
_READ = ('FROM', 'FROMP', 'DFRO', 'DFROP')
_WRITE = ('TO', 'TOP', 'DTO', 'DTOP')
PAGES = {'ROTC': (347, 348), 'RAMP': (349, 350),
         **dict.fromkeys(_SORT, (448, 449, 450)), **dict.fromkeys(_MEAN, (454, 455)),
         **dict.fromkeys(_READ, (510, 511, 512)), **dict.fromkeys(_WRITE, (513, 514, 515))}


def _slot(name, role='read', kind='word', count=1):
    return dict(name=name, role=role, data_type=kind, optional=False,
                word_count=2 if kind == 'dword' else count, digit_groups_max=0)


def layout(op):
    width = 'dword' if op.startswith('D') else 'word'
    if op in _SORT:
        return [_slot('S1', 'read_write', width), _slot('N'), _slot('S2'),
                _slot('D1', 'write', 'bit'), _slot('D2', 'read_write', count=2)]
    if op in _MEAN:
        return [_slot('S', kind=width), _slot('D', 'write', width), _slot('N')]
    if op == 'RAMP':
        return [_slot('N1'), _slot('N2'), dict(_slot('D1', 'read_write', count=2), digit_groups_max=8),
                _slot('N3'), _slot('D2', 'read_write', 'bit')]
    if op == 'ROTC':
        return [_slot('S', 'read_write'), _slot('N1'), _slot('N2'), _slot('D', 'read_write', 'bit')]
    if op in _READ + _WRITE:
        data = _slot('S', kind=width) if op in _WRITE else _slot('D', 'write', width)
        return [_slot('N1'), _slot('N2'), data, _slot('N3')]
    raise KeyError(op)


def data_contracts(source):
    from plc.gx2_scan_facts import _QL
    from plc.native_scope import native_exclusion
    for op, pages in PAGES.items():
        if op in ('DFRO', 'DFROP'):
            continue  # Already declared with device classes and selector limits.
        cpus = sorted(cpu for cpu in _QL if '/' not in cpu and not native_exclusion(op, cpu))
        pulse = op in _MEAN + _READ + _WRITE and op.endswith('P')
        yield native_contract(op, layout(op), cpus, pulse, source, pages)


def native_contract(op, slots, cpus, pulse, source, pages, extra=()):
    size = len(slots)
    return dict(method='reviewed-manual-contract-v1', cpus=cpus,
                instruction=dict(mnemonic=op, category='action', semantic_kind='vendor',
                                 canonical_op=op, cpu_support=cpus, contract_level='signature',
                                 arity=dict(min=size, max=size), operands=slots),
                native_order=[p['name'] for p in slots],
                execution_form='pulse' if pulse else 'continuous',
                verified_fields=['arity', 'operand_order', 'form_identity', 'execution_form',
                                 'operand_types', 'operand_roles', *extra],
                sources=[dict(source, pdf_page=page, models=cpus) for page in pages])


def matching(spec, op, model):
    if op not in PAGES and op != 'STMR':
        return False
    from plc.gx2_scan_facts import _QL
    if (model not in _QL or spec is None or not spec.supports_cpu(model)
            or not {'operand_order', 'operand_types', 'operand_roles'} <= set(spec.verified_fields)):
        return False
    page = 344 if op == 'STMR' else PAGES[op][0]
    return any(s.get('manual') == 'SH080809ENG' and s.get('revision') == 'X'
               and s.get('pdf_page') == page for s in spec.contract_sources)


def _mixed(name, bits, roles):
    """Different offsets in one region can have opposite directions."""
    size = len(roles)
    d = dict(name=name, components=[dict(offset=i, semantic_access=r) for i, r in enumerate(roles)])
    if bits:
        d['occupied_bit_count'] = size
    else:
        d['word_device_layout'] = dict(kind='independent_elements', element_bits=16,
                                       device_unit_bits=16, word_count=size, single_scalar=False)
    return d


def parameters(spec, op, args, model):
    if not matching(spec, op, model) or len(args) != len(spec.operands):
        return None
    if op == 'STMR':
        return [[], [], [{'name': 'D', 'occupied_bit_count': 4}]]
    result = [[] for _ in args]

    def span(i, n):
        result[i].append(dict(name=spec.native_operand_order[i],
                              word_device_layout=dict(word_count=n, device_unit_bits=16, single_scalar=False)))

    if op in _SORT + _MEAN:
        span(0, '2*N' if op.startswith('D') else 'N')
        if op in _SORT:
            span(4, 2)
        elif op.startswith('D'):
            span(1, 2)
    elif op in _READ + _WRITE:
        # The physical buffer or peer CPU is not local PLC storage.
        # A constant S means a repeated value, occupying no local region.
        name = spec.native_operand_order[3]
        span(2, '2*' + name if op.startswith('D') else name)
    elif op == 'ROTC':
        result[0].append(_mixed('S', False, ['read_write', 'read', 'read']))
        result[3].append(_mixed('D', True, ['read'] * 3 + ['write'] * 5))
    elif op == 'RAMP':
        span(2, 2)
        result[4].append(_mixed('D2', True, ['write', 'read']))
    return result


def no_operation(op, args, model):
    """Inactive counts and matrix conditions perform no data transfer."""
    from plc.ql_operations import no_operation as inactive
    if inactive(op, args, model):
        return True
    if op not in _MEAN + ('RAMP',) or not isinstance(args, (list, tuple)):
        return False
    from plc.gx2_scan_facts import _QL
    from plc.fx_tables import _number
    from plc.native_scope import native_exclusion
    if model not in _QL or len(args) != len(layout(op)) or native_exclusion(op, model):
        return False
    if op == 'RAMP':
        n = _number(args[3])
        return n is not None and not 1 <= n <= 32767
    return _number(args[2]) == 0


def data_issue(op, args, model):
    from plc.gx2_scan_facts import _QL
    from plc.ql_operations import operand_issue
    if finding := operand_issue(op, args, model):
        return finding
    if (op not in PAGES or model not in _QL or not isinstance(args, (list, tuple))
            or len(args) != len(layout(op))):
        return None
    from plc.native_scope import native_exclusion, shared_memory_target
    from plc.fx_tables import _number
    if native_exclusion(op, model, operands=args):
        return None

    def issue(i, label, pages=PAGES[op]):
        return dict(code='QL_DATA_OPERAND', severity='error', message=f'{op} on {model}: {label}',
                    dimension='constraints.operand_range', operand_index=i, operand=args[i],
                    sources=[dict(manual_number='SH080809ENG', revision='X', pdf_pages=list(pages))])

    if op in _MEAN:
        n = _number(args[2])
        if n is not None and not 0 <= n <= 32767:
            return issue(2, 'the count must be 0..32767 (0 performs no processing)')
    elif op == 'ROTC':
        n1, n2 = map(_number, args[1:3])
        if n1 is not None and not 2 <= n1 <= 32767:
            return issue(1, 'the number of divisions must be 2..32767')
        if n2 is not None and not 0 <= n2 < (n1 if n1 is not None else 32767):
            return issue(2, 'require 0 <= low-speed sections < number of divisions')
    elif op == 'RAMP':
        match = re.fullmatch(r'K([1-8])[A-Z]+[0-9A-F]+(?:Z[0-9]+)?', str(args[2]).upper())
        if match and match[1] != '8':
            return issue(2, 'the digit-specified present value and counter require K8')
    elif op in _SORT:
        n, batch = map(_number, args[1:3])
        if batch is not None and not 1 <= batch <= 32767:
            return issue(2, 'the comparison count per operation must be positive BIN16')
        if n is not None and 0 < n <= 32767:
            from plc.validation import parse_device_address
            start, work = (parse_device_address(str(args[i]).upper(), model) for i in (0, 4))
            words = n * (2 if op == 'DSORT' else 1)
            if (start and work and start[0] == work[0] and start[1] < work[1] + 2
                    and work[1] < start[1] + words):
                return issue(4, 'two system words overlap the sorted data')
    elif op in _READ + _WRITE:
        head = shared_memory_target(op, model, args)
        count = _number(args[3])
        if head is not None and 0x3E0 <= head <= 0x3E3 and count is not None:
            from plc.gx2_scan_facts import _BASIC, _QU
            if model not in _QU and model not in _BASIC:
                return None
            words = 14336 if model in _QU else 512 if op in _READ else 320
            maximum = words // 2 if op.startswith('D') else words
            if not 0 <= count <= maximum:
                return issue(3, f'CPU shared memory allows at most {maximum} transfers',
                             (865, 866, 867) if op in _READ else (860, 861, 862))
    return None

# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Device spans for the ordinary native ladder forms in the cited manuals.

Keep the physical device count separate from a scalar value's type. In
particular DIV has two results, a block length counts elements and a word
shift reads n2 source words while updating the n1-word destination.
"""
from __future__ import annotations

from functools import lru_cache
import re


_SHIFTS = ('SFTR', 'SFTL', 'WSFR', 'WSFL')
_ROTATIONS = ('ROR', 'ROL', 'RCR', 'RCL', 'DROR', 'DROL', 'DRCR', 'DRCL')
_TRANSFER = ('BMOV', 'FMOV', 'DFMOV')
_FX_ARITH = ('MUL', 'DIV', 'DMUL', 'DDIV')
_BINARY = ('*', '/', 'D*', 'D/')
_MOVES = ('MOV', 'DMOV')
_STRUCTURED_MOVES = {'FX1N': 'fx1n', 'Q00J': 'ql', 'Q03UDV': 'ql', 'L02': 'ql'}
# The source and destination are separate in all these LD forms. An
# independently reviewed ST declaration may already exist for a member.
_MOVE_PAGES = {
    'fx0': (145, 145), 'fx1': (145, 145), 'fxu': (144, 144),
    'fx1n': (140, 140), 'fx2n': (140, 140), 'fx3': (251, 251), 'ql': (301, 301),
    'iqf': (403, 405), 'iqr': (528, 530), 'lh': (496, 498),
    'mx_r': (501, 503), 'mx_f': (509, 511),
}
# Explicit PDF page numbers. Zero means that this table supplies no
# evidence for the corresponding form, including its pulse spelling.
_PAGES = {
    #            shifts               rotation R/L, carry R/L, 32-bit likewise
    'fx0':    ((167, 167, 0, 0),      (),                                       (148, 0, 0)),
    'fx1':    ((167, 167, 0, 0),      (),                                       (0, 0, 0)),
    'fxu':    ((163, 163, 164, 164),  (161, 161, 162, 162) * 2,                 (146, 147, 147)),
    'fx1n':   ((167, 168, 0, 0),      (),                                       (143, 0, 0)),
    'fx2n':   ((167, 168, 169, 170),  (163, 164, 165, 166) * 2,                 (143, 144, 144)),
    'fx3':    ((303, 305, 308, 310),  (295, 297, 299, 301) * 2,                 (258, 262, 262)),
    'ql':     ((408, 410, 412, 414),  (385, 388, 385, 388, 391, 393, 391, 393), (0, 0, 0)),
    'iqf':    ((177, 179, 181, 183),  (432, 435, 432, 435, 438, 440, 438, 440), (413, 415, 417)),
    'iqr':    ((377, 381, 385, 389),  (621, 624, 621, 624, 627, 629, 627, 629), (541, 546, 550)),
    'lh':     ((350, 354, 358, 362),  (583, 586, 583, 586, 589, 591, 589, 591), (508, 512, 516)),
    'mx_r':   ((),                    (591, 594, 591, 594, 597, 599, 597, 599), (511, 515, 519)),
    'mx_f':   ((),                    (597, 600, 597, 600, 603, 605, 603, 605), (519, 523, 527)),
}
_ARITH_PAGES = {
    'fx0': (157, 158, 157, 158), 'fx1': (157, 158, 157, 158),
    'fxu': (153, 154, 153, 154), 'fx1n': (152, 153, 152, 153), 'fx2n': (152, 153, 152, 153),
    'fx3': (277, 280, 277, 280), 'iqf': (240, 244, 248, 252),
}
_SYMBOL_PAGES = {
    'iqf': (238, 242, 246, 250), 'iqr': (253, 255, 257, 259), 'lh': (233, 235, 237, 239),
    'mx_r': (284, 286, 288, 290), 'mx_f': (290, 292, 294, 296),
}
_GX3 = {'iqf', 'iqr', 'lh', 'mx_r', 'mx_f'}


@lru_cache(maxsize=1)
def _families():
    from plc.gx2_scan_facts import _QL
    from plc.runtime_semantics import gx3_scan_groups
    groups = {'fx0': ('FX0', 'FX0S', 'FX0N'), 'fx1': ('FX1',), 'fxu': ('FXU', 'FX2C'),
              'fx1n': ('FX1S', 'FX1N', 'FX1NC'), 'fx2n': ('FX2N', 'FX2NC'),
              'fx3': ('FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC'),
              'ql': tuple(sorted(m for m in _QL if '/' not in m))}
    for group in gx3_scan_groups():
        key = group.get('instruction_group', group['id'])
        groups[key] = groups.get(key, ()) + tuple(group['models'])
    return {cpu: family for family, cpus in groups.items() for cpu in cpus}


@lru_cache(maxsize=1)
def _sources():
    from shared.paths import resource_path
    import json
    table = json.loads(resource_path('instructions/mitsubishi/common.json').read_text(encoding='utf-8'))
    return table['native_storage_manuals']


def _publication(family):
    return _sources()[family]


def _page_pairs(family):
    yield from zip(_MOVES, _MOVE_PAGES[family])
    for names, pages in zip((_SHIFTS, _ROTATIONS, _TRANSFER), _PAGES[family]):
        yield from ((op, page) for op, page in zip(names, pages) if page)
    yield from zip(_FX_ARITH, _ARITH_PAGES.get(family, ()))
    yield from zip(_BINARY, _SYMBOL_PAGES.get(family, ()))


def _role(name, direction, width):
    return dict(name=name, role=direction, data_type={1: 'bit', 16: 'word', 32: 'dword', 64: 'dword'}[width],
                word_count=max(1, width // 16), optional=False, digit_groups_max=min(8, width // 4))


def _signature(op, family):
    def read(name, width=16):
        return _role(name, 'read', width)

    if op in _SHIFTS:
        width = 16 if op.startswith('W') else 1
        return op, 16, [read('S', width), _role('D', 'read_write', width), read('N1'), read('N2')]
    if op in _MOVES:
        width = 32 if op == 'DMOV' else 16
        return 'MOVE', width, [read('S', width), _role('D', 'write', width)]
    width = 32 if op in ('DMUL', 'DDIV', 'D*', 'D/', 'DFMOV', 'DROR', 'DROL', 'DRCR', 'DRCL') else 16
    if op in _ROTATIONS:
        # In native FX3 ladder, a register supplying n in DROR through
        # DRCL uses its neighbour too (JY997D16601-R pp.296,298,300,302).
        # The structured form has a separate ANY16 input.
        return op, width, [_role('D', 'read_write', width), read('N', width if family == 'fx3' else 16)]
    if op in _TRANSFER:
        return ('BLOCK_MOVE' if op == 'BMOV' else 'FILL_MOVE'), width, [
            read('S', width), _role('D', 'write', width), read('N')]
    # FXU and FX2C can switch to floating-point arithmetic with M8023.
    # Only two destination words are unconditional in the double form.
    result = width if family == 'fxu' and width == 32 else width * 2
    kind = 'MUL' if op.endswith(('MUL', '*')) else 'DIV'
    return kind, width, [read('S1', width), read('S2', width), _role('D', 'write', result)]


def add_move_widths(contracts, manuals):
    """Keep the separately reviewed ST signatures, add native Kn widths."""
    for entry in contracts:
        cpu = entry.get('cpu')
        family = _STRUCTURED_MOVES.get(cpu)
        instruction = entry.get('instruction', {})
        op = instruction.get('mnemonic', '').removesuffix('P')
        if not family or op not in _MOVES or 'st_call' not in entry:
            continue
        double = op == 'DMOV'
        pages = (110, 140) if family == 'fx1n' else (88 if double else 86, 301, 302)
        for p in instruction['operands']:
            p.update(digit_groups_max=8 if double else 4, word_count=2 if double else 1)
        entry['sources'].extend(dict(manuals[family], target_model=cpu, pdf_page=p) for p in pages)


def storage_contracts(manuals):
    """Expand reviewed groups once at catalogue load. No ST or execution admission."""
    from plc.native_scope import native_exclusion
    if not isinstance(manuals, dict) or set(manuals) != set(_PAGES):
        raise ValueError('Expected the exact native storage publications')
    for family, source in manuals.items():
        models = [cpu for cpu, key in _families().items() if key == family]
        for base, page in _page_pairs(family):
            canonical, width, operands = _signature(base, family)
            size = len(operands)
            pages = [page]
            if family in _GX3 or family in ('fx3', 'ql'):
                pages.append(page + 1)
            if family == 'fx3' and base in _FX_ARITH:
                pages.append(page + 2)
            if family == 'fxu' and base in ('DMUL', 'DDIV'):
                pages.append(88)
            unsigned = family in _GX3 and base in _FX_ARITH + _BINARY
            for ending in (('', '_U') if unsigned else ('',)):
                for pulse in (('',) if family == 'fx0' else ('', 'P')):
                    op = base + pulse + ending
                    cpus = [m for m in models if not native_exclusion(op, m)]
                    if base in _MOVES:
                        # Both members share this native ladder form. One also
                        # has an ST contract with different names and fields.
                        # Keep that language-specific evidence on its member.
                        from plc.target_identity import target_members
                        menu = {'fx1n': 'FX1N/FX1NC', 'ql': 'L02/L02-P'}.get(family)
                        if menu and len(target_members(menu)) == 2 and set(target_members(menu)) <= set(cpus):
                            cpus.append(menu)
                        cpus = [m for m in cpus if m not in _STRUCTURED_MOVES]
                    if not cpus:
                        continue
                    yield dict(method='reviewed-manual-contract-v1', cpus=cpus,
                               instruction=dict(mnemonic=op, category='action', semantic_kind='function',
                                                canonical_op=canonical, cpu_support=cpus, contract_level='signature',
                                                arity=dict(min=size, max=size), operands=operands),
                               native_order=[item['name'] for item in operands],
                               execution_form='pulse' if pulse else 'continuous', instruction_width=width,
                               verified_fields=['arity', 'operand_order', 'operand_roles', 'operand_types',
                                                'form_identity', 'execution_form', 'instruction_width'],
                               sources=[dict(source, pdf_page=p, models=cpus) for p in pages])


def _family(model):
    if not isinstance(model, str):
        return None  # GX3 reads stored ST references before binding a CPU.
    if '/' in model:
        from plc.target_identity import target_members
        models = target_members(model)
        families = {_families().get(m) for m in models}
        return next(iter(families)) if len(families) == 1 else None
    return _families().get(model)


def register_count_device(opcode, model, token):
    if (opcode not in ('BMOV', 'BMOVP') or (_family(model) not in ('fx2n', 'fx3') and model not in ('FX2C', 'FX1NC'))
            or not re.fullmatch(r'D[0-9]+', token)):
        return False
    from plc.validation import parse_device_address
    return parse_device_address(token, model) is not None


def transfer_issue(opcode, args, model):
    """The n row of FNC 16 is K/H even on FX CPUs supporting BMOV with D."""
    base = opcode.removesuffix('P')
    if base not in _TRANSFER or not isinstance(args, (list, tuple)) or len(args) != 3:
        return None
    from plc.native_scope import native_exclusion
    family = _family(model)
    if (family not in ('fxu', 'fx2n', 'fx3') or native_exclusion(opcode, model)
            or (base == 'BMOV' and family != 'fx3')):
        return None
    n = str(args[2]).strip().upper()
    if base == 'BMOV' and register_count_device(opcode, model, n):
        return None
    from plc.validation import parse_device_address, parse_indexed_device_address
    if not (parse_device_address(n, model) or parse_indexed_device_address(n, model)
            or re.fullmatch(r'K\d+[XYMS]\d+(?:[VZ]\d*)?', n)):
        return None
    book = _publication(family)
    page = dict(_page_pairs(family))[base]
    expected = 'K/H constant or a D register' if base == 'BMOV' else 'K/H constant'
    return {'severity': 'error', 'code': 'PLC_TRANSFER_COUNT_DEVICE', 'operand_index': 2,
            'message': f'{opcode} transfer count n requires a {expected}',
            'dimension': 'constraints.operand_devices', 'operand': args[2],
            'sources': [{'manual_number': book['manual'], 'revision': book['revision'], 'pdf_pages': [page]}]}


def bmov_directions(opcode, args, model, state=None):
    """Possible M8024 values for native BMOV. Empty means no selector.

    JY997D16601-R pp.259,828 and JY992D62001-S pp.190,388 distinguish
    the original FX from FX1NC, FX2N(C) and FX3. For FX1N the older
    JY992D88101-E pp.346,353 explicitly disagrees. Even a high bit
    cannot prove the reverse transfer there without more CPU evidence.
    """
    if opcode not in ('BMOV', 'BMOVP') or not args or len(args) != 3:
        return ()
    cpu = str(model).upper()
    if cpu not in ('FX1N', 'FX1NC') and _family(cpu) not in ('fx2n', 'fx3'):
        return ()
    value = state.get('M8024') if hasattr(state, 'get') else None
    if type(value) in (int, bool) and value in (0, 1):
        if not value or cpu != 'FX1N':
            return (bool(value),)
    return False, True


def bmov_regions(regions, directions, model):
    """Keep operand indexes in the original instruction's coordinate system."""
    for region in regions:
        index = region['operand_index']
        if index not in (0, 1):
            yield region
            continue
        for reverse in directions:
            destination = 0 if reverse else 1
            result = dict(region, access='write' if index == destination else 'read',
                          condition={'device': 'M8024', 'equals': reverse},
                          dependencies=sorted(set(region.get('dependencies', ())) | {'M8024'}))
            needs = list(region.get('requires', ()))
            if len(directions) > 1:
                needs.append('bmov_direction')
                if model == 'FX1N':
                    needs.append('fx1n_direction_support')
            if needs:
                result['requires'] = needs
            yield result


def _rotation(opcode, args, model):
    base = opcode.removesuffix('P')
    if base not in _ROTATIONS or not isinstance(args, (tuple, list)) or len(args) != 2:
        return None
    from plc.native_scope import native_exclusion
    family = _family(model)
    if not family or not (page := dict(_page_pairs(family)).get(base)) or native_exclusion(opcode, model):
        return None
    return family, base, page


def rotation_carry(opcode, args, model):
    """Possible flag effects. Only carry-inclusive forms consume the prior bit."""
    if not (form := _rotation(opcode, args, model)):
        return (), ()
    family, base, _ = form
    flags = (('M8022',) if family in ('fxu', 'fx2n', 'fx3') else
             ('SM700', 'SM8022') if family == 'iqf' else ('SM700',))
    return flags if base.removeprefix('D').startswith('RC') else (), flags


def rotation_issue(opcode, args, model):
    """FX manual limits. Later families explicitly define remainder behaviour."""
    from plc.fx_tables import _number
    form = _rotation(opcode, args, model)
    if not form or form[0] not in ('fxu', 'fx2n', 'fx3'):
        return None
    family, base, page = form
    width = 32 if base.startswith('D') else 16

    def issue(index, message):
        book = _publication(family)
        return {'severity': 'error', 'code': 'PLC_ROTATION_OPERAND', 'operand_index': index,
                'message': f'{opcode} {message}', 'dimension': 'constraints.operand_range',
                'source': {'manual_number': book['manual'], 'revision': book['revision'],
                           'pdf_pages': [page, page + 1] if family == 'fx3' else [page]}}

    dest, amount = (str(item).strip().upper() for item in args)
    digit = re.match(r'K(\d+)[XYMS]\d', dest)
    if digit and (int(digit[1]) != width // 4 or dest[digit.end(1)] == 'X'):
        return issue(0, f'digit destination requires K{width // 4} with Y, M or S')
    n = _number(amount)
    if n is not None and not 0 <= n <= width:
        return issue(1, f'the manual specifies 0 <= n <= {width}')
    if n is None:
        # Defer symbolic constants and labels. A device as the rotation
        # amount is a later FX3 extension, restricted to D and supported R.
        from plc.validation import parse_device_address, parse_indexed_device_address
        if re.fullmatch(r'K\d+[XYMS]\d+(?:[VZ]\d*)?', amount):
            return issue(1, 'a digit-specified bit group cannot supply the rotation count')
        if parse_device_address(amount, model) or parse_indexed_device_address(amount, model):
            if family != 'fx3':
                return issue(1, 'n requires a K or H constant')
            if not re.fullmatch(r'[DR]\d+', amount) or model == 'FX3S' and amount.startswith('R'):
                return issue(1, 'n requires a constant or a supported D or R register')
    return None


def shift_issue(opcode, args, model):
    """Check direct native operands. Do not resolve indexed or dynamic ranges here."""
    base = opcode.removesuffix('P')
    if (base not in _SHIFTS or not isinstance(args, (tuple, list)) or len(args) != 4
            or not (family := _family(model))):
        return None
    from plc.fx_tables import _number
    from plc.native_scope import native_exclusion
    page = dict(_page_pairs(family)).get(base)
    if not page or native_exclusion(opcode, model):
        return None
    word = base.startswith('W')
    extended = family in _GX3
    maximum = 65535 if extended else 512 if word or family == 'fx0' else 1024
    length, shifts = map(_number, args[2:])

    def issue(i, message):
        book = _publication(family)
        pages = [page, page + 1] if family in _GX3 | {'fx3', 'ql'} else [page]
        return {'severity': 'error', 'code': 'PLC_SHIFT_RANGE', 'operand_index': i,
                'message': f'{opcode} {message}', 'dimension': 'constraints.operand_range',
                'source': {'manual_number': book['manual'], 'revision': book['revision'], 'pdf_pages': pages}}

    if length is not None and not 0 <= length <= maximum:
        return issue(2, f'length n1 must be in 0..{maximum}')
    if shifts is not None and (not 0 <= shifts <= maximum or length is not None and shifts > length):
        return issue(3, f'expects source, destination, length n1, shift n2. Require 0 <= n2 <= n1 <= {maximum}.')
    if extended and not word and _number(args[0]) not in (None, 0, 1):
        return issue(0, 'bit source constant must be 0 or 1')
    if not (extended or family == 'ql') or not length or not shifts:
        return None
    from plc.validation import parse_device_address, SUPPORTED_PLC_MODELS
    if model not in SUPPORTED_PLC_MODELS or any('.' in str(item) for item in args[:2]):
        return None
    src, dst = (parse_device_address(item, model) for item in args[:2])
    if (src and dst and src[0] == dst[0] and src[1] < dst[1] + length and dst[1] < src[1] + shifts):
        return issue(1, 'the n2 source points overlap the n1 shifted points')
    return None


def add_native_spans(spec, opcode, model, descriptions):
    """Join only an exact ordered slot list. Preserve richer existing spans."""
    base = opcode.removesuffix('P')
    if (base not in _SHIFTS + _TRANSFER or 'operand_types' not in spec.verified_fields
            or not spec.contract_sources or not model or not spec.supports_cpu(model)):
        return
    order = tuple(s.upper() for s in spec.native_operand_order)
    bit = base in ('SFTR', 'SFTL')
    if base in _SHIFTS and order == ('S', 'D', 'N1', 'N2'):
        spans = ((0, 'N2'), (1, 'N1'))
    elif base in _TRANSFER and order == ('S', 'D', 'N'):
        spans = ((0, 'N'), (1, 'N')) if base == 'BMOV' else ((1, '2*N' if base == 'DFMOV' else 'N'),)
    else:
        return
    family = _family(model)
    if not family or (family != 'ql' and base not in dict(_page_pairs(family))):
        return
    for index, count in spans:
        slot = descriptions[index]
        # Some older declarations only identify the first word. Once the
        # independent block/shift count is known, that placeholder cannot
        # make the full payload ambiguous. Keep any actual transfer rule.
        for desc in slot:
            layout = desc.get('word_device_layout') or {}
            if bit and desc.get('occupied_bit_count') == 1:
                # A bit address names the first point of a variable-length
                # queue, even if the head itself occupies a single bit.
                desc['occupied_bit_count'] = count
            if (layout.get('head_storage_only') and 'transfer_layout' not in desc
                    and set(layout) <= {'applies_to', 'device_unit_bits', 'head_storage_only'}):
                desc.pop('word_device_layout')
        if any('region_span' in desc or 'occupied_bit_count' in desc
               or isinstance((desc.get('word_device_layout') or {}).get('word_count'), (str, dict))
               for desc in slot):
            continue
        parameter = {'name': order[index], 'direction': 'input' if index == 0 else 'in_out' if base in _SHIFTS
                     else 'output'}
        if bit:
            parameter['occupied_bit_count'] = count
        else:
            parameter['word_device_layout'] = {
                'element_bits': 32 if base == 'DFMOV' else 16,
                'device_unit_bits': 16, 'word_count': count, 'single_scalar': False}
        slot.append(parameter)


def conditional_result(spec, opcode, model, operands):
    """Locate the potentially present second register pair on FXU/FX2C."""
    if (opcode not in {'DMUL', 'DMULP', 'DDIV', 'DDIVP'} or len(operands) != 3 or not model
            or _family(model) != 'fxu' or tuple(spec.native_operand_order) != ('S1', 'S2', 'D')):
        return None
    return {'operand_index': 2, 'head': str(operands[2]).upper(), 'access': 'write',
            'unit': 'words', 'offset': 2, 'count': 2, 'dependencies': ['M8023'],
            'condition': {'device': 'M8023', 'equals': False},
            'requires': ['integer_or_floating_point_mode']}

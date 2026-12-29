# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""Block comparisons. LD has S1, S2, D, n. ST/FBD put n before D.

A result is one bit per comparison, including in the double-word form.
The first source can be broadcast. Only FX3 DBKCMP widens the count.
"""

from plc.native_storage import _families, _family, _publication

SIGNS = {'=': 'EQ', '<>': 'NE', '>': 'GT', '<=': 'LE', '<': 'LT', '>=': 'GE'}
ST_NAMES = {f'{d}BKCMP_{alias}{suffix}': f'{d}BKCMP{sign}{suffix}'
            for sign, alias in SIGNS.items() for d in ('', 'D') for suffix in ('', 'P', '_U', 'P_U')}
NAMES = frozenset(ST_NAMES.values())
GX3 = {'iqf': (208, 211, 214), 'iqr': (232, 234, 237), 'lh': (212, 214, 217),
       'mx_r': (262, 265, 268), 'mx_f': (268, 271, 274)}


def pages(op, group):
    if op not in NAMES:
        return ()
    if group in GX3:
        first, second, end = GX3[group]
    elif op.endswith('_U'):
        return ()
    elif group == 'fx3':
        return (609, 611 if op.startswith('D') else 610, 612)
    elif group == 'ql':
        first, second, end = 203, 206, 209
    else:
        return ()
    return tuple(range(second, end) if op.startswith('D') else range(first, second))


def qualified(op, cpu):
    if op not in NAMES or not (group := _family(cpu)) or not pages(op, group):
        return None
    if group == 'fx3' and cpu not in ('FX3U', 'FX3UC'):
        return None
    from plc.native_scope import native_exclusion
    return None if native_exclusion(op, cpu) else group


def layout(op, group):
    from plc.ql_data import _slot
    double = op.startswith('D')
    size = 32 if double else 16
    value = 'dword' if double else 'word'
    count = size if group == 'fx3' else 16
    s1, s2 = [dict(_slot(key, kind=value), integer_signed=not op.endswith('_U')) for key in ('S1', 'S2')]
    dest = _slot('D', 'write', 'bit')
    n = _slot('n', kind='dword' if count == 32 else 'word')
    s1['integer_literal_widths'] = {'K': size, 'H': size}
    n['integer_literal_widths'] = {'K': count, 'H': count}
    if group == 'fx3':
        s1['device_prefixes'] = s2['device_prefixes'] = ['T', 'C', 'D', 'R']
        dest['device_prefixes'] = ['Y', 'M', 'S', 'D']
        n['device_prefixes'] = ['D', 'R']
    elif group in GX3:
        n.update(integer_signed=False, digit_groups_max=4)
    return [s1, s2, dest, n]


def contracts(manuals):
    from plc.ql_data import native_contract
    # Q/L already have CPU-qualified device and address lists in common.json.
    for group in ('fx3', *GX3):
        for op in sorted(NAMES):
            if refs := pages(op, group):
                cpus = sorted(m for m, family in _families().items() if family == group and qualified(op, m))
                item = native_contract(op, layout(op, group), cpus, op.removesuffix('_U').endswith('P'),
                                       manuals[group], refs, extra=('instruction_width',))
                item['instruction_width'] = 32 if op.startswith('D') else 16
                yield item


def ladder_roles(cpu, op, flag, types):
    """Only decode the type and edge combinations confirmed in saved GX3 LD."""
    if op not in NAMES or cpu not in ('FX5U', 'R04CPU', 'L04HCPU') or qualified(op, cpu) not in GX3:
        return None
    kind = ('A32' if op.startswith('D') else 'A16') + ('u' if op.endswith('_U') else 's')
    edge = 'p' if op.removesuffix('_U').endswith('P') else 'a'
    if flag == edge and tuple(types) == (kind, kind, 'Abl', 'A16'):
        return 'read', 'read', 'write', 'read'


def st_roles(cpu, name, parameters=None):
    if name not in ST_NAMES or qualified(ST_NAMES[name], cpu) not in GX3:
        return None
    if parameters is not None and tuple(parameters.items()) != (
            ('S1', 'VAR_INPUT'), ('S2', 'VAR_INPUT'), ('N', 'VAR_INPUT'), ('D', 'VAR_OUTPUT')):
        return None
    return 'read', 'read', 'read', 'read', 'write'


def matches(spec, op, args, cpu):
    if (op not in NAMES or not spec or len(args) != 4 or not (group := qualified(op, cpu))
            or not spec.supports_cpu(cpu) or tuple(spec.native_operand_order) != ('S1', 'S2', 'D', 'n')
            or not {'operand_types', 'operand_roles', 'operand_order'} <= set(spec.verified_fields)):
        return None
    book = _publication(group)
    if any(s.get('manual') == book['manual'] and s.get('revision') == book['revision']
           and s.get('pdf_page') in pages(op, group) for s in spec.contract_sources):
        return group


def _points(op, address, cpu):
    from plc.device_profiles import native_word_value_bits
    if not op.startswith('D'):
        return 1
    return 1 if address and native_word_value_bits(*address, cpu) == 32 else 2


def parameters(spec, op, args, cpu):
    if not matches(spec, op, args, cpu):
        return None
    from plc.validation import parse_device_address, parse_indexed_device_address
    params = []
    for i in (0, 1):
        head = str(args[i]).strip().upper()
        indexed = parse_indexed_device_address(head, cpu)
        address = parse_device_address(indexed['base_text'] if indexed else head, cpu)
        width = _points(op, address, cpu)
        bits = 32 if op.startswith('D') else 16
        span = dict(unit='word', device_unit_bits=bits // width, element_bits=bits,
                    stride_words=width, element_count_operand='n')
        if width == 1:
            span['count_operand'] = 'n'
        else:
            span['count_expression'] = dict(operator='multiply', operands=[{'parameter': 'n'}, 2])
        params.append([dict(name=spec.native_operand_order[i], direction='input', region_span=span,
                            word_device_layout=dict(kind='independent_elements', element_bits=bits,
                                                    device_unit_bits=bits // width))])
    params.append([dict(name='D', direction='output', occupied_bit_count=1,
                        bit_sequence_layout=dict(word_bits=16, bit_order='ascending', cross_word='not_stated'),
                        region_span=dict(unit='bit', count_operand='n'))])
    return [*params, []]


def _literal(value):
    from plc.fx_tables import _number
    return _number(value) if len(str(value)) <= 16 else None


def no_operation(op, args, cpu):
    # SH-080809ENG-X p.207 and the corresponding GX3 "no processing" clauses.
    return (op in NAMES and op.startswith('D') and isinstance(args, (list, tuple))
            and len(args) == 4 and _literal(args[3]) == 0
            and qualified(op, cpu) in ('ql', 'iqr', 'lh', 'mx_r', 'mx_f'))


def state_access(spec, op, args, cpu, writes, unresolved):
    if not (group := matches(spec, op, args, cpu)) or no_operation(op, args, cpu):
        return
    double = op.startswith('D')
    writes.add('M8090' if group == 'fx3' else 'SM704')
    if group == 'iqf':
        writes.add('SM8090')
    if double and group == 'ql' and unresolved is not None:
        # The caller determines the execution class for a standby program.
        unresolved.append(dict(state_parameter='block_comparison_result', access='write', unit='bits',
                               maximum_writes=1, requires=['program_execution_class'],
                               choices={'initial_or_scan': 'SM716', 'interrupt_except_I45_or_fixed_scan': 'SM717',
                                        'I45': 'SM718'}))


def operand_issue(op, args, cpu):
    if (op not in NAMES or not isinstance(args, (tuple, list)) or len(args) != 4
            or not (group := qualified(op, cpu))):
        return None
    from plc.validation import parse_device_address, device_number_format, parse_indexed_device_address
    from plc.validation import is_bit_device
    tokens = [str(x).upper().strip() for x in args]
    refs = [parse_device_address(x, cpu) for x in tokens]
    double = op.startswith('D')

    def issue(index, reason):
        book = _publication(group)
        return dict(code='PLC_BLOCK_COMPARISON_OPERAND', severity='error', operand_index=index,
                    operand=tokens[index], dimension='constraints.operand_range', message=f'{op} on {cpu}: {reason}',
                    sources=[dict(manual_number=book['manual'], revision=book['revision'],
                                  pdf_pages=list(pages(op, group)))])

    if _literal(tokens[1]) is not None:
        return issue(1, 'only S1 can repeat a comparison constant')
    if (value := _literal(tokens[0])) is not None:
        bits = 32 if double else 16
        lower = 0 if op.endswith('_U') or tokens[0].startswith('H') else -(1 << (bits - 1))
        if not lower <= value < lower + (1 << bits):
            return issue(0, 'comparison constant does not fit the selected form')
    from plc.device_profiles import has_current_value
    for i in (0, 1):
        if refs[i] and ('.' in tokens[i] or is_bit_device(tokens[i], cpu)
                        and not has_current_value(refs[i][0], cpu)):
            return issue(i, 'comparison source requires a word device')
    dest = tokens[2]
    if _literal(dest) is not None or (refs[2] and '.' not in dest and not is_bit_device(dest, cpu)):
        return issue(2, 'the destination must specify the first comparison result bit')
    if group == 'fx3':
        for i, allowed in enumerate((('T', 'C', 'D', 'R'), ('T', 'C', 'D', 'R'), ('Y', 'M', 'S', 'D'), ('D', 'R'))):
            if refs[i] and (refs[i][0] not in allowed or i != 2 and '.' in tokens[i]):
                return issue(i, 'device class not listed for this operand in FNC194–199')
        for slot in (2, 3):
            if (slot == 3 or '.' in dest) and parse_indexed_device_address(tokens[slot], cpu):
                return issue(slot, 'indexing is not permitted here')
    if group == 'iqf' and refs[2] and refs[2][0] in ('T', 'ST', 'C'):
        return issue(2, 'T, ST and C cannot receive block comparison results')
    if group == 'fx3' and not double:
        for i in (0, 1):
            if refs[i] and refs[i][0] == 'C' and refs[i][1] >= 200:
                return issue(i, '32-bit counter requires DBKCMP (K6705)')

    n = _literal(tokens[3])
    if n is None:
        return None
    if n < 0 or group in GX3 and n > 65535 or group == 'ql' and double and n > 32767:
        return issue(3, 'comparison count is outside the permitted range')
    if not n:
        return None
    for i in (0, 1, 2):
        if not refs[i]:
            continue
        prefix, start = refs[i]
        if i == 2 and '.' in dest:
            continue  # Cross-word bit continuation requires independent evidence.
        last = start + n * (1 if i == 2 else _points(op, refs[i], cpu)) - 1
        if not parse_device_address(prefix + format(last, device_number_format(prefix, cpu)), cpu):
            return issue(i, 'block extends past the device range')
        if i < 2 and refs[2] and '.' in dest and refs[2][0] == prefix and start <= refs[2][1] <= last:
            return issue(2, 'the result overlaps the comparison source at ' + tokens[i])
    return None


def comparison_addresses(cpu, op, position, address, count):
    """Expand a direct GX3 block for xref. Larger or indirect spans stay symbolic.

    This is the bounded inspection size, not an instruction operand limit.
    Timer contacts, indexed addresses and continuation to another word
    cannot be inferred from a single ordinary word or bit address.
    """
    from plc.validation import device_number_format, is_bit_device, parse_device_address
    from plc.device_identity import word_region_addresses
    from plc.device_profiles import native_word_value_bits
    if (type(count) is not int or not 1 <= count <= 1024 or position not in (0, 1, 2)
            or qualified(op, cpu) not in GX3 or not (parsed := parse_device_address(address, cpu))):
        return None
    prefix, number = parsed
    if position != 2:
        if '.' in address or is_bit_device(address, cpu):
            return None
        width = _points(op, parsed, cpu)
        if width == 1 and op.startswith('D'):
            return None  # No long-device holding area established for this form.
        try:
            words = word_region_addresses(address, count * width, cpu)
        except ValueError:
            return None
        return words if all(native_word_value_bits(prefix, number + i, cpu) == 16
                            for i in range(len(words))) else None
    if '.' in address:
        base, part = address.split('.', 1)
        if len(part) != 1 or part not in '0123456789ABCDEF' or int(part, 16) + count > 16:
            return None
        cells = tuple(base + '.' + format(int(part, 16) + i, 'X') for i in range(count))
    elif is_bit_device(address, cpu):
        from plc.device_profiles import has_current_value
        if has_current_value(prefix, cpu):
            return None
        fmt = device_number_format(prefix, cpu)
        cells = tuple(prefix + format(number + i, fmt) for i in range(count))
    else:
        return None
    return cells if all(parse_device_address(x, cpu) for x in cells) else None


def block_operand(name, args, index):
    """Identify one positional ST block after binding the native signature."""
    offset = index - (len(args) - 4)
    if name not in ST_NAMES or offset not in (0, 1, 3):
        return None
    from plc.st_semantics import literal_value
    n = args[-2]
    count = None
    if n.kind == 'atom':
        try:
            value = literal_value(n[1])
            if value is not None and type(value[0]) is int:
                count = value[0]
        except ValueError:
            pass
    return dict(op=ST_NAMES[name], position=2 if offset == 3 else offset, count=count)

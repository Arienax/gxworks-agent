# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""FNC 202 / 209 on FX3U(C), JY997D16601-R pp.83,624–625,640–641."""
import re
from collections.abc import Mapping

from plc.ql_data import _slot, native_contract

MODELS = ('FX3U', 'FX3UC')
PAGES = {'$+': (624, 625), '$+P': (624, 625), '$MOV': (640, 641), '$MOVP': (640, 641)}
WORDS = ('T', 'C', 'D', 'R')
TEXT = re.compile(r'"([^"\r\n]*)"')


def order(op):
    return ('S1', 'S2', 'D') if op in ('$+', '$+P') else ('S', 'D')


def pins(op):
    result = []
    for name in order(op):
        writing = name == 'D'
        limits = dict(device_prefixes=list(WORDS), address_forms=['buffer_memory'], index_modification=True,
                      digit_group_device_prefixes=list('YMS' if writing else 'XYMS'),
                      literal_prefixes=[] if writing else ['$'])
        if not writing:
            limits['direct_literal_character_limit'] = 32
        result.append(dict(name=name, type='STRING', direction='output' if writing else 'input',
                           passing='device_reference', range=limits, string_storage=dict(
                               terminator_byte=0, first_byte='low', element_bits=8, device_unit_bits=16,
                               includes_terminator_word=True)))
    return result


def contracts(source):
    for op, pages in PAGES.items():
        slots = [dict(_slot(key, 'write' if key == 'D' else 'read'),
                      device_prefixes=list(WORDS), address_forms=['buffer_memory'], digit_groups_max=4)
                 for key in order(op)]
        yield native_contract(op, slots, list(MODELS), op.endswith('P'), source, pages,
                              extra=('device_classes',))


def matches(spec, op, args, cpu):
    return (op in PAGES and cpu in MODELS and spec is not None and spec.supports_cpu(cpu)
            and len(args) == len(order(op)) and tuple(spec.native_operand_order) == order(op)
            and any(s.get('manual') == 'JY997D16601' and s.get('revision') == 'R'
                    and s.get('pdf_page') in PAGES[op] for s in spec.contract_sources))


def parameters(spec, op, args, cpu):
    if matches(spec, op, args, cpu):
        return [[pin] for pin in pins(op)]


def _issue(op, index, token, message):
    return dict(code='FX_STRING_OPERAND', severity='error', operand_index=index, operand=token,
                message=f'{op} {message}', dimension='constraints.operand_range',
                sources=[dict(manual_number='JY997D16601', revision='R', pdf_pages=list(PAGES[op]))])


def operand_issue(op, args, cpu):
    if op not in PAGES or cpu not in MODELS or not isinstance(args, (list, tuple)) or len(args) != len(order(op)):
        return None
    from plc.ordered_source import source_label_reference, buffer_memory_reference
    from plc.validation import parse_device_address, parse_indexed_device_address
    from plc.device_identity import digit_specified_operand_reference
    heads = []
    for i, raw in enumerate(args):
        text = str(raw).strip()
        writing = i == len(args) - 1
        if source_label_reference(text) or buffer_memory_reference(text):
            continue
        if literal := TEXT.fullmatch(text):
            if writing:
                return _issue(op, i, text, 'requires writable character storage')
            if len(literal[1]) > 32:
                return _issue(op, i, text, 'allows at most 32 characters in each direct literal')
            continue
        token = text.upper()
        if re.match(r'K\d+[A-Z]', token):
            try:
                group = digit_specified_operand_reference(token, cpu, maximum_groups=4)
            except ValueError:
                group = None
            if group and group['device_prefix'] in ('YMS' if writing else 'XYMS'):
                continue
        index = parse_indexed_device_address(token, cpu)
        base = index['base_text'] if index else token
        parsed = parse_device_address(base, cpu)
        if not parsed or parsed[0] not in WORDS or '.' in base:
            return _issue(op, i, text, 'requires a string head or an allowed double-quoted source')
        if not index:
            heads.append(parsed)
    if len(heads) == 3 and len(set(heads)) == 1:
        return _issue(op, 2, args[-1], 'cannot use one device for all three strings (K6706)')


def _memory_length(base, state, cpu):
    """Count nonzero bytes, using only observed consecutive words. Never assume a missing word is zero."""
    from plc.validation import parse_device_address
    parsed = parse_device_address(base, cpu)
    if not parsed or parsed[0] not in ('D', 'R') or '.' in base:
        return None, 'string_storage_layout'
    if not isinstance(state, Mapping):
        return None, 'string_terminator'
    prefix, start = parsed
    for offset in range(len(state) + 1):
        address = prefix + str(start + offset)
        if not parse_device_address(address, cpu):
            return None, 'string_terminator_outside_allocation'
        word = state.get(address)
        if type(word) is not int or not -32768 <= word <= 65535:
            return None, 'string_terminator'
        if not word & 255:
            return offset * 2, None
        if not word & 65280:
            return offset * 2 + 1, None
    return None, 'string_terminator'


def _area(index, text, cpu, length, requirement, *, writing):
    from plc.device_identity import word_region_addresses
    from plc.validation import parse_indexed_device_address
    area = dict(operand_index=index, head=text, unit='words', dependencies=[],
                access='write' if writing else 'read',
                count={'kind': 'null_terminated_string', 'unit_bits': 16, 'include_terminator': True})
    if indexed := parse_indexed_device_address(text, cpu):
        area.update(dependencies=[indexed['index_text']], requires=['indexed_effective_address'])
    elif requirement:
        area['requires'] = [requirement]
    elif not re.fullmatch(r'[DR][0-9]+', text):
        area['requires'] = ['string_storage_layout']
    else:
        count = length // 2 + 1
        try:
            addresses = word_region_addresses(text, count, cpu)
        except ValueError:
            area['requires'] = ['storage_region_exceeds_device_range']
        else:
            area.update(addresses=list(addresses), resolved_count=count, data_bytes=length)
    return area


def regions(spec, op, args, cpu, state):
    if not matches(spec, op, args, cpu):
        return None
    areas = []
    length = 0
    missing = None
    for i, raw in enumerate(args[:-1]):
        text = str(raw).strip()
        if literal := TEXT.fullmatch(text):
            # A multi-byte glyph cannot be sized without its project code page.
            if not literal[1].isascii() or len(literal[1]) > 32 or '\x00' in literal[1]:
                missing = 'encoded_string_length'
            else:
                length += len(literal[1])
            continue
        head = text.upper()
        size, requirement = _memory_length(head, state, cpu)
        areas.append(_area(i, head, cpu, size, requirement, writing=False))
        if size is None:
            missing = requirement
        else:
            length += size
    areas.append(_area(len(args) - 1, str(args[-1]).strip().upper(), cpu, length, missing, writing=True))
    return areas

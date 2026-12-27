# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""PID parameter storage and potential accesses. No loop execution or tuning."""
from __future__ import annotations

from collections.abc import Mapping
import re

from plc.native_storage import _families


# Physical PDF pages. The legacy English manuals describe the full 25-word
# reservation. C and S also describe when the end of that area is unused.
PAGES = {
    'fxu': (('JY992D48301-J', (228, 230)), ('JY992D59101-C', (257, 258))),
    'fx1n': (('JY992D88101-E', (246, 248)), ('JY992D62001-S', (296, 297))),
    'fx2n': (('JY992D88101-E', (246, 248, 444)), ('JY992D62001-S', (296, 297))),
    'fx3': (('JY997D16601-R', (478, 479, 480, 481)),),
    'ql': (('SH080809ENG-X', (737, 738)),),
    'iqf': (('JY997D55801-AC', (964, 965)), ('JY997D55401-AG', (577, 578, 579))),
    'iqr': (('SH081266ENG-AF', (1260, 1261, 1262)),),
    'lh': (('SH082172CHN-C', (1107, 1108, 1109)),),
    'mx_r': (('SH082644ENG-E', (1079, 1080, 1081)),),
    'mx_f': (('SH082691ENG-F', (1078, 1079, 1080)),),
}
_LEGACY = {'fxu', 'fx1n', 'fx2n'}
_GX3 = {'iqf', 'iqr', 'lh', 'mx_r', 'mx_f'}


def family(model):
    from plc.native_scope import native_exclusion
    group = _families().get(model)
    if group in PAGES and not native_exclusion('PID', model):
        return group


def word_counts(group):
    if group in _LEGACY:
        return (20, 25)
    if group == 'iqf':
        return (25, 28, 29)
    if group in ('mx_r', 'mx_f'):
        return (25, 29)
    return (20, 25, 29)


def _counts(group, action):
    possible = word_counts(group)
    if type(action) is not int or not 0 <= action <= 65535:
        return possible
    if group in _LEGACY:
        # The stack limit still applies separately. Do not assume that the
        # entire reserved area is read or written when alarms are disabled.
        mask = 0x06 if group == 'fxu' else 0x26
        return (25,) if action & mask else possible
    if action & 0x40:
        # When tuning is disabled, method selection alone is insufficient
        # to establish that the limit-cycle work area has been released.
        return (29,) if action & 0x10 else possible
    if group == 'iqf':
        return (28,) if action & 0x110 == 0x110 else (25,)
    return (25,) if group in ('mx_r', 'mx_f') or action & 0x26 else (20,)


def _source(group):
    return [dict(manual_number=k.rsplit('-', 1)[0], revision=k.rsplit('-', 1)[1], pdf_pages=list(pages))
            for k, pages in PAGES[group]]


def storage(model, head, *, device_state=None):
    """Describe the region without aliasing indexed operands to a static base."""
    from plc.validation import parse_device_address, device_number_format
    group = family(model)
    if not group or not isinstance(head, str):
        return None
    head = head.strip().upper()
    base = parse_device_address(head, model)
    if not base or base[0] not in {'D', 'SD', 'R', 'ZR', 'W', 'SW', 'RD', 'FD'} or '.' in head:
        return None
    prefix, start = base
    fmt = device_number_format(prefix, model)
    action = prefix + format(start + 1, fmt)
    value = device_state.get(action) if isinstance(device_state, Mapping) else None
    counts = _counts(group, value)
    words = [prefix + format(start + i, fmt) for i in range(max(counts))]
    return dict(head=words[0], action=action, possible_counts=list(counts),
                required=words[:min(counts)], conditional=words[min(counts):],
                internal=words[7:20], sources=_source(group))


def _word_access(group, offset):
    # Possible access, not a guarantee that every scan changes data.
    if 7 <= offset <= 19 or offset == 1 and group != 'fxu':
        return 'read_write'
    if offset == 24:
        return 'write'
    if offset in (3, 4, 6) and group != 'fxu':
        return 'read_write'  # gains/times can be returned after tuning
    return 'read'


def regions(op, operands, model, device_state=None):
    """Split S3 into individual user, internal, result and conditional words."""
    from plc.validation import parse_device_address, parse_indexed_device_address
    if op != 'PID' or len(operands) != 4 or not (group := family(model)):
        return []
    head = str(operands[2]).strip().upper()
    indexed = parse_indexed_device_address(head, model)
    region = storage(model, head, device_state=device_state) if not indexed else None
    if not region and not indexed:
        return []
    result = []
    if not region:
        result.append(dict(operand_index=2, head=head, unit='words', access='read_write',
                           count={'possible_counts': list(word_counts(group))},
                           dependencies=[indexed['index_text']], requires=['indexed_effective_address']))
    else:
        base = dict(operand_index=2, head=head, count=1, resolved_count=1, unit='words')
        for n, addr in enumerate(region['required'] + region['conditional']):
            part = dict(base, offset=n, access=_word_access(group, n), dependencies=[])
            requires = []
            if n >= len(region['required']):
                part.update(condition=dict(context='pid_control_words', device=region['action'],
                                           minimum=n + 1), dependencies=[region['action']])
                requires.append('pid_control_words')
            if parse_device_address(addr, model):
                part['addresses'] = [addr]
            else:
                requires.append('pid_conditional_range' if part.get('condition') else 'storage_region_exceeds_device_range')
            if requires:
                part['requires'] = requires
            result.append(part)
    # The user supplies the initial MV. It is not overwritten during
    # step-response auto tuning. Otherwise the controller can update MV.
    dest = str(operands[3]).strip().upper()
    if group not in _LEGACY and (direct := parse_device_address(dest, model)) and '.' not in dest:
        from plc.validation import device_number_format
        addr = direct[0] + format(direct[1], device_number_format(direct[0], model))
        result.append(dict(operand_index=3, head=dest, access='read_write', unit='words',
                           count=1, resolved_count=1, dependencies=[], addresses=[addr]))
    return result


def operand_findings(op, operands, model):
    from plc.validation import is_bit_device, parse_device_address
    if (op != 'PID' or not isinstance(operands, (list, tuple)) or len(operands) != 4
            or not (group := family(model))):
        return []
    messages = []

    def add(index, code, message, *, uncertain=False):
        messages.append(dict(code=code, message=message, operand_index=index, target=op, cpu=model,
                             severity='unverified' if uncertain else 'error',
                             status='unverified' if uncertain else 'failed', dimension='constraints.operand_range',
                             source=_source(group)[0], sources=_source(group), fact_id='pid:' + code))

    for i, value in enumerate(operands):
        if not isinstance(value, str):
            continue
        address = parse_device_address(value, model)
        if (re.fullmatch(r'(?:K[+-]?[0-9]+|H[0-9A-F]+|[+-]?[0-9]+)', value.upper())
                or address and ('.' in value or is_bit_device(value, model)
                                or group == 'iqf' and address[0] not in {'D', 'SD', 'R'}
                                or group in _LEGACY and address[0] != 'D')):
            add(i, 'PLC_PID_DEVICE', f'{model} PID requires a word device here, got {value}')
    stack = parse_device_address(operands[2], model)
    if stack and stack[0] == 'D' and group in _LEGACY:
        # S p.296 and C p.257 explicitly label S3. E p.246 and
        # J p.228 give a smaller upper limit for FX1N/FX2N.
        limit = 975 if group == 'fxu' else 7975
        if stack[1] > limit:
            add(2, 'PLC_PID_HEAD', f'{model} PID S3 cannot start above D{limit}')
        elif stack[1] > 975:
            add(2, 'PLC_PID_EDITION', 'PID S3 above D975 requires the D7975 device table of JY992D62001-S',
                uncertain=True)
    if not (block := storage(model, operands[2])):
        return messages
    for key in ('required', 'conditional'):
        bad = next((a for a in block[key] if not parse_device_address(a, model)), None)
        if bad:
            add(2, 'PLC_PID_RANGE', f"PID {block['head']} reaches {bad} outside the device range"
                + (' in some modes' if key == 'conditional' else ''), uncertain=key == 'conditional')
            break
    dest = parse_device_address(operands[3], model)
    if dest:
        for key in ('internal', 'required', 'conditional'):
            if any(parse_device_address(addr, model) == dest for addr in block[key]):
                add(3, 'PLC_PID_OVERLAP', f"PID output {operands[3]} overlaps the {key} area at {block['head']}",
                    uncertain=key != 'internal')
                break
    return messages

def st_support(model):
    if _families().get(model) in _GX3:
        return bool(family(model))
    return None

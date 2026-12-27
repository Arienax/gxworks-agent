# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Native checksum and serial buffer footprints in bytes."""

from collections.abc import Mapping
import re

from plc.native_storage import _families, _family, _publication
from plc.ql_data import _slot, native_contract
from plc.ql_operations import _packed

_CCD = ('CCD', 'CCDP')
_PAGES = {
    'CCD': dict(fx0=(253, 254), fxu=(226,), fx1n=(243,), fx2n=(243,),
                fx3=(468, 469, 470), iqf=(851, 852, 853), ql=(456, 457, 458),
                iqr=(782, 783, 784), lh=(724, 725, 726)),
    'RS': dict(fx0=(239, 240, 241), fxu=(221,), fx1n=(238,), fx2n=(238,), fx3=(458, 459)),
    'RS2': dict(fx3=(475, 476, 477), iqf=(1099, 1100)),
}
_PAGES['CCDP'] = _PAGES['CCD']
_FX_COMM = dict(manual_id='jy997d16901r', manual='JY997D16901', revision='R',
                url='https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16901/jy997d16901r.pdf')
_FX5_COMM = dict(manual_id='sh082625engh', manual='SH082625ENG', revision='H',
                 url='https://dl.mitsubishielectric.com/dl/fa/document/manual/plcf/sh082625eng/sh082625engh.pdf')


def layout(op, family):
    if op in _CCD:
        return [_slot('S'), _slot('D', 'write', count=2), _slot('N')]
    names = ('N1', 'N2', 'N3') if family == 'iqf' else ('M', 'N', 'N1')
    slots = [_slot('S'), _slot(names[0]), _slot('D', 'write'), _slot(names[1])]
    if op == 'RS2':
        slots.append(_slot(names[2]))
    return slots


def extra_sources(op, family):
    if op == 'RS':
        return _FX_COMM, (595, 596, 598, 599)
    if op == 'RS2':
        return (_FX5_COMM, (436, 437, 438, 439)) if family == 'iqf' else (_FX_COMM, (616, 617))
    return None, ()


def contracts(manuals):
    from plc.native_scope import native_exclusion
    for op, groups in _PAGES.items():
        for family, pages in groups.items():
            if family == 'ql':
                continue
            cpus = sorted(m for m, key in _families().items() if key == family and not native_exclusion(op, m))
            if not cpus:
                continue
            row = native_contract(op, layout(op, family), cpus, op == 'CCDP', manuals[family], pages)
            source, extra = extra_sources(op, family)
            row['sources'].extend(dict(source, pdf_page=p, models=cpus) for p in extra)
            yield row


def qualified(op, model):
    if op not in _PAGES or not model or (family := _family(model)) not in _PAGES[op]:
        return None
    from plc.native_scope import native_exclusion
    return family if not native_exclusion(op, model) else None


def matches(spec, op, model):
    if not (family := qualified(op, model)) or not spec or not spec.supports_cpu(model):
        return False
    book = _publication(family)
    return ({'operand_types', 'operand_roles', 'operand_order'} <= set(spec.verified_fields)
            and any(s.get('manual') == book['manual'] and s.get('revision') == book['revision']
                    and s.get('pdf_page') in _PAGES[op][family] for s in spec.contract_sources))


def selector(op, model):
    family = qualified(op, model)
    if not family or op == 'RS2':
        return None
    if family in ('iqr', 'lh', 'ql'):
        return 'SM772'
    return 'SM8161' if family == 'iqf' else 'M8161'


def parameters(spec, op, args, model):
    if not matches(spec, op, model) or len(args) != len(spec.operands):
        return None
    names = spec.native_operand_order
    result = [[] for _ in args]
    family = _family(model)
    flag = selector(op, model)
    for i in ((0,) if op in _CCD else (0, 2)):
        n = names[2] if op in _CCD else names[i + 1]
        word = dict(device_unit_bits=16, single_scalar=False)
        pin = dict(name=names[i], direction='input' if i == 0 else 'output',
                   passing='device_reference', word_device_layout=word)
        if op == 'RS2' and family == 'fx3':
            # JY997D16901-R pp.616-617 explicitly excludes the 8-bit mode.
            word.update(word_count=_packed(n))
        else:
            word.update(head_storage_only=True)
            size = dict(OFF=dict(word_count=_packed(n)), ON=dict(word_count=n))
            if flag:
                size['selector'] = flag
            else:
                # In FX5 the port parameter, not a special relay, selects
                # the packing. Do not fabricate a dependency on SM8161.
                size['serial_channel'] = str(args[4]).upper()
            pin['conditional_read_layout' if i == 0 else 'conditional_write_layout'] = size
        result[i].append(pin)
    if op in _CCD:
        result[1].append(dict(name=names[1], word_device_layout=dict(
            word_count=2, device_unit_bits=16, single_scalar=False)))
    return result


def selected_regions(regions, op, model, state):
    if not state or not isinstance(state, Mapping):
        return regions
    if op == 'RS2' and _family(model) == 'iqf' and isinstance(state.get('serial_data_bits'), Mapping):
        result = []
        for region in regions:
            condition = region.get('condition', {})
            channel = condition.get('channel')
            width = state['serial_data_bits'].get(channel)
            if (condition.get('context') != 'serial_data_bits' or type(width) is not int
                    or width not in (8, 16)):
                result.append(region)
            elif width == condition['equals']:
                required = [key for key in region['requires'] if key != 'serial_data_bits:' + channel]
                result.append(dict(region, requires=required))
        return result
    from plc.native_bcd import selector as string_selector
    if not (flag := selector(op, model) or string_selector(op, model)):
        return regions
    value = state.get(flag)
    if type(value) not in (bool, int) or value not in (0, 1):
        return regions
    result = []
    for region in regions:
        cond = region.get('condition', {})
        if cond.get('context') != 'device_state' or cond.get('device') != flag:
            result.append(region)
        elif bool(value) == cond['equals']:
            result.append(dict(region, requires=[k for k in region.get('requires', ()) if k != 'device_value:' + flag]))
    return result


def no_operation(op, args, model):
    if op in _CCD and isinstance(args, (tuple, list)) and len(args) == 3 and qualified(op, model) in ('iqr', 'lh'):
        from plc.fx_tables import _number
        return _number(args[2]) == 0
    return False


def channels(model):
    # Ch2 for the FX3G additionally needs the 40 or 60 point main unit.
    return {'FX3S': (1,), 'FX3G': (0, 1, 2), 'FX3GC': (0, 1, 2),
            'FX3U': (1, 2), 'FX3UC': (1, 2), 'FX5S': (2, 3, 4), 'FX5UJ': (2, 3, 4),
            'FX5U': (1, 2, 3, 4), 'FX5UC': (1, 3, 4)}.get(model, ())


def channel_requirement(model, args, context):
    from plc.fx_tables import _number
    if (model != 'FX3G' or not isinstance(args, (tuple, list)) or len(args) != 5
            or _number(args[4]) != 2):
        return None
    observed = set()
    for profile in (context, context.get('hardware'), context.get('hardware_profile')):
        if not isinstance(profile, Mapping):
            continue
        for key in ('cpu_full_model', 'hardware_variant'):
            value = profile.get(key)
            if value in (None, ''):
                continue
            match = re.fullmatch(r'FX3G-(14|24|40|60)M[RT](?:/[-A-Z0-9]+)?', str(value).strip().upper())
            observed.add(match[1] if match else None)
    points = next(iter(observed)) if len(observed) == 1 else None
    if points in ('40', '60'):
        return None
    return dict(target='RS2', cpu=model, operand_index=4, operand=args[4], phase='input',
                dimension='constraints.cpu_availability', fact_id='native_ld:RS2:FX3G_CH2',
                code='RS2_MAIN_UNIT_POINTS', status='failed' if points else 'unverified',
                severity='error' if points else 'unverified',
                reason='channel_unavailable' if points else 'cpu_full_model_required',
                source=dict(manual_number='JY997D16601', revision='R', pdf_pages=[475, 476]),
                message='RS2 channel 2 requires the 40- or 60-point FX3G main unit')


def operand_issue(op, args, model):
    if not isinstance(args, (list, tuple)) or not (family := qualified(op, model)):
        return None
    if len(layout(op, family)) != len(args) or family == 'ql':
        return None
    from plc.fx_tables import _number

    def issue(i, reason):
        source = _publication(family)
        refs = [dict(manual_number=source['manual'], revision=source['revision'], pdf_pages=list(_PAGES[op][family]))]
        if op == 'RS':
            refs.append(dict(manual_number=_FX_COMM['manual'], revision='R', pdf_pages=[596]))
        return dict(code='NATIVE_BYTE_OPERAND', severity='error', message=f'{op} on {model}: {reason}',
                    dimension='constraints.operand_range', operand_index=i, operand=args[i], sources=refs)

    if op in _CCD:
        n = _number(args[2])
        lo, hi = (0, 65535) if family in ('iqr', 'lh') else (1, 32767 if family == 'iqf' else 256)
        if n is not None and not lo <= n <= hi:
            return issue(2, f'check code length must be {lo}..{hi} bytes')
        return None
    maximum = 256 if family in ('fx0', 'fxu', 'fx1n') else 4096
    send, receive = _number(args[1]), _number(args[3])
    for i, n in ((1, send), (3, receive)):
        if n is not None and not 0 <= n <= maximum:
            return issue(i, f'the buffer length must be 0..{maximum} bytes')
    if family == 'fx2n' and send is not None and receive is not None and send + receive > 8000:
        return issue(3, 'send and receive combined cannot exceed 8000 bytes')
    if op == 'RS2' and (allowed := channels(model)):
        channel = _number(args[4])
        if channel not in allowed:
            return issue(4, 'channel must be one of ' + ', '.join(map(str, allowed)))
        if family == 'iqf':
            for i in (0, 2):
                if re.fullmatch(r'(?:T|ST|C)[0-9]+(?:Z[0-9]+)?', str(args[i]).strip().upper()):
                    return issue(i, 'T, ST and C cannot be used as a serial data buffer')
    return None

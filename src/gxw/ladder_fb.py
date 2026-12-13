# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Join simple Ladder FB statement blocks to saved callable definitions.

The input/output moves are part of the source. Keep them in order, and attach
an independent view of the call. Never infer a call from an ordinary CALL.
"""
from __future__ import annotations

import re

from .callable_sources import ProjectCallableSources, interface
from .models import GXWFormatError
from .protection import GXWProtectionError
from .text_pou import parse_st_pou

_START = re.compile(r';FB BLK START ([^()]+)\(([^()]+)\)')
_PIN = re.compile(r';FB (?:IN_([^:]+):([^:]+)|OUT_([^:]+):([^:]+))')
_TYPES = {'BOOL': 'B', 'INT': 'W', 'WORD': 'W', 'DINT': 'D', 'DWORD': 'D', 'REAL': 'E'}
_MOVES = {'W': {'MOV'}, 'D': {'DMOV'}, 'E': {'EMOV', 'DEMOV'}}
_INLINE_ST = re.compile(r'I\+ST_([0-9a-fA-F]{16})')
_STB_HEADER = (
    '(* IST HEADER START *)',
    'IF NOT __IST_EN_IN THEN __IST_EN_OUT:=FALSE; RETURN; END_IF;',
    '(* VERSION=1:TYPE=STB *)',
    '(* IST HEADER END *)',
)


def _statement(row):
    return row.get('text') if row.get('kind') == 'statement' else None


def _ranges(records):
    start = None
    for i, row in enumerate(records):
        text = _statement(row) or ''
        if text.startswith(';FB BLK START '):
            if start is not None:
                yield start, i - 1
            start = i
        elif text == ';FB BLK END' and start is not None:
            yield start, i
            start = None
    if start is not None:
        yield start, len(records) - 1


def call_aliases(listing, sources):
    """Limit synthetic _pin names to their exact declaration-checked FB block."""
    from .token_listing import TokenText
    rows = [dict(kind=r.role, text=r.text) if isinstance(r, TokenText) else {} for r in listing.records]
    aliases = {}
    for start, end in _ranges(rows):
        match = _START.fullmatch(_statement(rows[start]))
        if not match:
            raise GXWFormatError('invalid FB block identity')
        call = dict(definition=match[1], instance=match[2])
        pins, _, _ = _pins(rows[start:end+1], call, sources)
        names = {'_' + name for _, name in pins} | {'_true'}
        for record in listing.records[start:end+1]:
            for token in record.tokens:
                if token.raw[1] == 0xdf:
                    aliases[token.offset] = names
    return aliases


def _pins(block, call, sources):
    tags = [_statement(row) for row in block]
    if tags[-1] != ';FB BLK END' or tags.count(';FB START') != 1 or tags.count(';FB END') != 1:
        raise GXWFormatError('incomplete or repeated FB statement boundaries')
    start, end = tags.index(';FB START'), tags.index(';FB END')
    if start + 3 > end or tags[start+1:start+3] != [
            ';FB_NAME ' + call['definition'], ';INSTANCE_NAME ' + call['instance']]:
        raise GXWFormatError('FB definition or instance differs between the block and interface')
    entry = sources.label(call['instance'])
    if not entry or entry[1].data_type.casefold() != call['definition'].casefold():
        raise GXWFormatError('missing or mismatched FB instance declaration')
    table, definition = sources.definition(call['definition'], 'FUNCTION_BLOCK')
    owners = [key for key, group in sources.source_groups.items() if group['labels'] == table]
    if len(owners) != 1 or sources.declaration_kind(entry[1]) != 'function_block':
        raise GXWFormatError('no unique project FB source for this instance')
    call.update(instance_table=entry[0], definition_table=table, source_name=owners[0])
    inputs, outputs = interface(definition, graphical=True)
    expected = {}
    for direction, formals in (('input', inputs), ('output', outputs)):
        for formal in formals:
            key = direction, formal['name'].casefold()
            if key in expected:
                raise GXWFormatError('duplicate FB formal')
            expected[key] = formal
    pins = {}
    for text in tags[start+3:end]:
        match = _PIN.fullmatch(text or '')
        if not match:
            raise GXWFormatError('unrecognized FB pin record')
        itype, iname, oname, otype = match.groups()
        name, code = iname or oname, itype or otype
        key = ('input' if iname else 'output', name.casefold())
        formal = expected.get(key)
        if key in pins or not formal or _TYPES.get(formal['declared_type'].upper()) != code:
            raise GXWFormatError('ambiguous or mismatched FB pin: ' + name)
        pins[key] = dict(direction=key[0], formal=name, data_type=formal['declared_type'],
                         in_out=formal['class_code'] == 5, actual=None, record_indices=[])
    if pins.keys() != expected.keys():
        raise GXWFormatError('FB statement pins differ from the current declaration')
    call['bindings'] = list(pins.values())
    return pins, block[1:start], block[end+1:-1]


def _assign(rows, pins, direction):
    """Bind exact LD/OUT and unconditional typed moves, without crossing gaps."""
    inputs = direction == 'input'
    issues = []
    for index in range(0, len(rows), 2):
        pair = rows[index:index+2]
        if len(pair) != 2 or pair[0].get('op') != 'LD' or len(pair[0]['args']) != 1:
            issues.append(f"unresolved {direction} circuit at record {rows[index]['record_index']}")
            break
        load, write = pair
        op = write.get('op')
        args = write.get('args', [])
        if op == 'OUT' and len(args) == 1:
            src, dst = load['args'][0], args[0]
        elif load['args'] == ["'_TRUE"] and len(args) == 2:
            src, dst = args
        else:
            issues.append(f"unresolved {direction} transfer at record {write['record_index']}")
            break
        alias, actual = (dst, src) if inputs else (src, dst)
        pin = pins.get((direction, alias[2:].casefold())) if alias.startswith("'_") else None
        code = _TYPES[pin['data_type'].upper()] if pin else None
        if not pin or op not in ({'OUT'} if code == 'B' else _MOVES[code]):
            issues.append(f"unmatched {direction} transfer at record {write['record_index']}")
            continue
        if pin['record_indices']:
            pin['actual'] = None
            issues.append('multiple transfers for ' + pin['formal'])
        else:
            pin['actual'] = actual
        pin['record_indices'].extend(row['record_index'] for row in pair)
    return issues


def _inline_st_outputs(call, pins, sources):
    """A generated STB can share caller labels without a second move.

    This is source binding, not a claim that the ST assigns every IN_OUT.
    Keep the input evidence separate from explicit output record indices.
    """
    match = _INLINE_ST.fullmatch(call['definition'])
    if (not match or call['instance'] != '__IST_' + match[1]
            or call['instance_table'] != sources.local_table):
        return
    enable = pins.get(('input', '__ist_en_in'))
    eno = pins.get(('output', '__ist_en_out'))
    if (not enable or not enable['actual'] or not eno
            or any(p['in_out'] or p['data_type'] != 'BOOL' for p in (enable, eno))):
        return
    raw = sources.source_streams.get(call['source_name'])
    if not raw:
        return
    try:
        text = parse_st_pou(raw).text
    except GXWProtectionError:
        raise
    except GXWFormatError:
        return
    if not text or tuple(text.splitlines()[:4]) != _STB_HEADER:
        return
    call['inline_st'] = True
    eno['binding_kind'] = 'unconnected'
    for (direction, name), pin in pins.items():
        if direction != 'output' or not pin['in_out']:
            continue
        paired = pins['input', name]
        actual = paired['actual']
        if not actual or actual.casefold() != "'" + name:
            continue
        label = sources.label(actual[1:])
        if (not label or label[0] != sources.local_table or label[1].array_marker
                or label[1].class_code not in (1, 3, 4, 5)
                or label[1].data_type.upper() != pin['data_type'].upper()):
            continue
        pin.update(actual=actual, binding_kind='shared_in_out',
                   input_record_indices=list(paired['record_indices']))


def ladder_fb_calls(project, source_name, records, networks):
    blocks = list(_ranges(records))
    if not blocks:
        return []
    calls = []
    sources = None
    network_ids = {row['record_index']: net['id'] for net in networks for row in net['raw_instructions']}
    for first, last in blocks:
        block = records[first:last+1]
        match = _START.fullmatch(_statement(block[0]))
        transfers = [row['record_index'] for row in block if row.get('op') or row.get('kind') == 'opaque']
        call = dict(start_record_index=first, end_record_index=last, binding_status='unresolved',
                    network_ids=list(dict.fromkeys(network_ids[i] for i in transfers or [first])),
                    bindings=[], issues=[])
        calls.append(call)
        try:
            if not match:
                raise GXWFormatError('invalid FB block identity')
            call.update(definition=match[1], instance=match[2])
            if sources is None:
                sources = ProjectCallableSources.from_project(project.raw, source_name)
            pins, before, after = _pins(block, call, sources)
            call['issues'].extend(_assign(before, pins, 'input'))
            call['issues'].extend(_assign(after, pins, 'output'))
            if not after and not call['issues']:
                _inline_st_outputs(call, pins, sources)
            for pin in call['bindings']:
                if pin['actual'] is None and pin.get('binding_kind') != 'unconnected':
                    call['issues'].append('no unique ' + pin['direction'] + ' transfer for ' + pin['formal'])
            call['binding_status'] = 'partial' if call['issues'] else 'bound'
        except GXWProtectionError:
            raise
        except GXWFormatError as exc:
            call['issues'].append(str(exc))
    return calls

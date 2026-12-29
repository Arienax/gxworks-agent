# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""String length, access, and stored source width are separate questions."""
import pytest

from gxw.token_encoder import encode_instruction
from gxw.models import GXWFormatError
from plc.instruction_binding import scan_operand_access
from plc.instruction_constraints import check_instruction_constraints
from plc.instruction_steps import instruction_step_width, stored_header_width
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
from plc.ir import analyze_instruction_access as access, analyze_instruction_access_regions as regions
from plc.scan_flow import _storage


@pytest.mark.parametrize('cpu', ('FX3U', 'FX3UC'))
@pytest.mark.parametrize('edge', ['', 'P'])
def test_string_transfer_accepts_overlap_and_stops_in_either_byte(cpu, edge):
    op = '$MOV' + edge
    args = ['D10', 'D11']
    for last, length in [(0x0043, 3), (0x5A00, 2), (0, 2), (-1, 4)]:
        state = {'D10': 0x4241, 'D11': last, 'D12': 0}
        expected = length // 2 + 1
        source = {f'D{10+i}' for i in range(expected)}
        dest = {f'D{11+i}' for i in range(expected)}
        raw = regions(op, args, plc_model=cpu, device_state=state)
        assert [r['data_bytes'] for r in raw] == [length, length]
        assert scan_operand_access(op, args, cpu, device_state=state)[:3] == (source, dest, {0:expected, 1:expected})
        assert _storage(op, args, cpu, device_state=state)[:2] == (source, dest)
    assert access(op, ['D1', 'D3'], plc_model=cpu) == (['D1'], ['D3'])
    assert scan_operand_access(op, args, cpu)[2] == {0:None, 1:None}
    assert all('string_terminator' in r['requires'] for r in regions(op, args, plc_model=cpu))
    assert registry.resolve_source_form(op, 2, cpu=cpu).execution_form == ('pulse' if edge else 'continuous')


@pytest.mark.parametrize('cpu', ('FX3U', 'FX3UC'))
@pytest.mark.parametrize('edge', ['', 'P'])
def test_concatenation_does_not_copy_the_first_terminator(cpu, edge):
    op = '$+' + edge
    args = ['D1', 'D3', 'D10']
    for first, second, n in [(0, 0, 1), (65, 66, 2), (0x4142, 0x4344, 3), (65, 0x4344, 2)]:
        state = {'D1': first, 'D2': 0, 'D3': second, 'D4': 0}
        source = {'D1', 'D3'} | ({'D2'} if first > 255 else set()) | ({'D4'} if second > 255 else set())
        dest = {f'D{10+i}' for i in range(n)}
        assert _storage(op, args, cpu, device_state=state)[:2] == (source, dest)
    mixed = ['"D77"', 'D3', 'D10']
    assert access(op, mixed, plc_model=cpu, device_state={'D3': 66}) == (['D3'], ['D10', 'D11', 'D12'])
    assert access(op, ['"D1"', '"D2"', 'D4'], plc_model=cpu) == ([], ['D4', 'D5', 'D6'])
    assert access(op, ['D1Z0', 'D2', 'D3V1'], plc_model=cpu) == (['D1', 'D2', 'V1', 'Z0'], ['D3'])


@pytest.mark.parametrize('op,args', [
    ('$MOV', ['K16', 'D0']), ('$MOVP', ['M0','D1']), ('$+', ['D0','D1','"a"']),
    ('$+', ['D2','D02','D2']), ('$+P', ['D0','D1','D2.1']), ('$MOV', ['D0','K4X0']),
    ('$MOV', ['"' + 'B'*33 + '"','D0']),
])
def test_bad_string_form_is_a_concrete_error(op, args):
    checked = check_instruction_constraints(op, {'$OPERANDS':args}, plc_model='FX3U', language='ladder')
    assert checked['status']=='failed', checked


def test_termination_observation_is_not_an_assumption_about_any_following_byte():
    args = ['D1','D8']
    state = {f'D{i}': 0x4141 for i in range(1,21)}
    state['D21'] = 0
    r = regions('$MOV', args, plc_model='FX3U', device_state=state)
    assert [x['resolved_count'] for x in r] == [21, 21]
    for unknown in (True, 65536, None):
        state['D20'] = unknown
        assert all('resolved_count' not in a for a in regions('$MOV', args, plc_model='FX3U', device_state=state))
    assert regions('$MOV', ['"字"','D8'], plc_model='FX3U')[0]['requires'] == ['encoded_string_length']
    assert regions('$MOV', ['"AB"','R32767'], plc_model='FX3U')[-1]['requires'] == [
        'storage_region_exceeds_device_range']


@pytest.mark.parametrize('op,args,expected', [
    ('$+', ['"A"','"B"','D30'], 7), ('$+P', ['D2','"ABC"','D10'], 9),
    ('$+', ['"ABC"','"XYZ"','D10'], 11), ('$+P', ['"中文"','D5','D10'], 9),
    ('$+', ['"' + 'x'*32 + '"', '"' + 'y'*31 + '"', 'D20'], 67), ('$MOVP', ['"ABC"','D10'], 7),
])
def test_fx_string_storage_measures_each_source_before_rounding(op, args, expected):
    for model in ('FX3U', 'FX3UC', 'FX3U/FX3UC'):
        width = instruction_step_width(op, args, plc_model=model)
        assert width.steps is None and 'text_encoding' in width.requirements
        assert instruction_step_width(op, args, plc_model=model, text_encoding='cp936').steps == expected
        saved = encode_instruction(op, args, profile='fx3u', plc_model=model, text_encoding='cp936')
        assert stored_header_width(saved[:saved[0]]) == expected
    with pytest.raises(GXWFormatError):
        encode_instruction(op, args[:-1]+['"C"'], profile='fx3u', plc_model='FX3U', text_encoding='cp936')


def test_fixed_width_belongs_only_to_registers_and_the_observed_cpu():
    assert instruction_step_width('$+', ['D0', 'D1', 'D2'], plc_model='FX3U').steps==7
    for op, args in [('$+', ['"A"','D0','D1']), ('$+P', ['D5','"B"','D0'])]:
        assert instruction_step_width(op,args,plc_model='FX3G',text_encoding='cp936').steps is None
        with pytest.raises(GXWFormatError):
            encode_instruction(op,args,profile='fx3g',plc_model='FX3G',text_encoding='cp936')
    with pytest.raises(GXWFormatError):
        encode_instruction('$+', ['"'+ '字'*17+'"','D0','D1'], profile='fx3u',plc_model='FX3U',text_encoding='cp936')

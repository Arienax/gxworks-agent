# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

import pytest

from gx3.stdb import parse_st
from plc.st_frontend import STParseError, parse_body, parse_source
from plc.st_semantics import literal_value
from plc.st_validation import inspect_st_program


@pytest.mark.parametrize(('literal', 'value'), [
    ('E1.5', 1.5), ('REAL#1.5', 1.5), ('WORD#16#00FF', 255), ('16#00FF', 255),
    ('H00FF', 255), ('K10', 10), ('10', 10), ('T#5s', 5000), ('TIME#500ms', 500),
])
def test_gx3_preserves_literal_tokens(literal, value):
    source = f'D100 := {literal};'
    node = parse_body(source).body[0][2]
    assert node[:2] == ('atom', literal)
    assert source[node.span.start:node.span.end] == literal
    assert literal_value(node[1])[0] == value


def test_gx3_projection_preserves_character_and_byte_positions():
    source = '// Ω\r\n/* 資料 */ D20:E:= E1.5; M0 := W0.F; M1 := D0.a;'
    assignment, word_bit, data_bit = parse_body(source).body
    target, real = assignment[1:]
    assert target[1] == 'D20:E' and real[1] == 'E1.5'
    assert source[real.span.start:real.span.end] == 'E1.5'
    assert source.encode()[target.span.start_byte:target.span.end_byte] == b'D20:E'
    assert target.span.start_byte > target.span.start
    assert (target.span.line, target.span.column) == (2, 10)
    assert word_bit[2][1] == 'W0.F' and data_bit[2][1] == 'D0.A'
    assert parse_body('VAR D0:U; END_VAR D20 := D0:U;').declarations[0].data_type == 'U'
    assert parse_body('VAR tagged:WORD:=D0:U; END_VAR').declarations[0].initial[1] == 'D0:U'
    assert parse_body('VAR_MOTOR := D0:U;').body[0][2][1] == 'D0:U'
    assert parse_source('/* header */ PROGRAM Demo D0 := 1; END_PROGRAM').units[0].name == 'Demo'


@pytest.mark.parametrize('gx3', [False, True])
def test_large_st_body_preserves_last_statement_span(gx3):
    prefix = '// 资料\r\n' + 'D0 := D0 + 1;\r\n' * 3600
    source = prefix + 'D1 := D0;'
    parsed = parse_body(source, gx3=gx3)
    assert len(parsed.body) == 3601
    span = parsed.body[-1].span
    assert (span.start, span.line, span.column) == (len(prefix), 3602, 1)
    assert (span.start_byte, span.end_byte) == (len(prefix.encode('utf-8')), len(source.encode('utf-8')))


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_native_verified_empty_body_and_typed_conversion(cpu):
    for source in ('', '// Note', '(* Note *)'):
        assert inspect_st_program(source, plc_model=cpu)['status'] == 'passed'
    assert inspect_st_program('// Note', plc_model=cpu, language='inline_st')['syntax'] == 'failed'
    assert inspect_st_program('D0 := REAL_TO_INT(D10:E);', plc_model=cpu)['status'] == 'passed'
    assert inspect_st_program('D0 := REAL_TO_INT(D10:U);', plc_model=cpu)['status'] == 'unverified'
    assert inspect_st_program('// Note', plc_model='FX3U')['syntax'] == 'failed'


@pytest.mark.parametrize('marker', ['(* outer (* inner *) rest *)', '/* outer /* inner */ rest */'])
@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_only_active_block_comment_delimiters_are_checked(marker, cpu):
    with pytest.raises(STParseError, match='Nested ST block comment') as caught:
        parse_body(f'// Ω\n{marker}\nD0 := 10;')
    assert caught.value.offset == len('// Ω\n') + marker.index(marker[:2], 2)
    assert inspect_st_program(marker + ' D0 := 10;', plc_model=cpu)['syntax'] == 'failed'
    for source in ('(* /* protected *) D0 := 10;', '/* (* protected */ D0 := 10;', '// (* /*\nD0 := 10;'):
        assert inspect_st_program(source, plc_model=cpu)['status'] == 'passed'
    assert parse_body(f'label := "{marker}";').body[0][2][1] == f'"{marker}"'


_LABELS = 'VAR bits:WORD; mask:WORD; speed:INT; flag:BOOL; END_VAR\n'


@pytest.mark.parametrize('body', [
    'bits := bits + mask;', 'bits := bits AND mask;', 'bits := bits OR mask;', 'bits := bits XOR mask;',
    'flag := bits = WORD#16#00FF;', 'flag := speed = INT#10;', 'speed := WORD_TO_INT(bits);',
    'D20:D := INT_TO_DINT(speed);', 'D20:E := INT_TO_REAL(speed);', 'D100 := D0:U;',
    'bits := WORD#16#00FF;', 'bits := 16#00FF;', 'bits := H00FF;', 'bits := K10;', 'bits := 10;',
    'D20:E := ABS(E1.5);', 'D20:E := ABS(REAL#1.5);',
])
@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_gx3_verified_types_pass_without_findings(body, cpu):
    report = inspect_st_program(_LABELS + body, plc_model=cpu)
    assert report['dialect'] == 'gx3_strict'
    assert report['counts'] == {'error': 0, 'warning': 0, 'unverified': 0}, report['findings']


@pytest.mark.parametrize(('body', 'code', 'fix'), [
    ('bits := bits + speed;', 'GX3_MIXED_WORD_INT', 'WORD_TO_INT'),
    ('flag := bits = INT#10;', 'GX3_MIXED_WORD_INT', 'WORD_TO_INT'),
    ('bits := speed;', 'GX3_ASSIGNMENT_TYPE', 'INT_TO_WORD'),
    ('speed := bits;', 'GX3_ASSIGNMENT_TYPE', 'WORD_TO_INT'),
    ('speed := D20:D;', 'GX3_ASSIGNMENT_TYPE', 'DINT_TO_INT'),
    ('D20:U := INT#10;', 'GX3_ASSIGNMENT_TYPE', 'INT_TO_WORD'),
])
def test_gx3_type_errors_have_explicit_conversion_suggestions(body, code, fix):
    report = inspect_st_program(_LABELS + body, plc_model='FX5U')
    finding, = report['findings']
    assert (finding['code'], finding['severity']) == (code, 'error')
    assert fix in finding['suggested_fix']


@pytest.mark.parametrize('rhs', ['speed', 'speed + 5', 'D15'])
def test_implicit_int_to_real_is_only_a_warning(rhs):
    report = inspect_st_program(_LABELS + f'D20:E := {rhs};', plc_model='FX5U')
    assert report['valid'] and report['counts'] == {'error': 0, 'warning': 1, 'unverified': 0}
    assert 'INT_TO_REAL' in report['findings'][0]['suggested_fix']


def test_r04_untyped_destination_accepts_word_and_rejects_dint():
    assert inspect_st_program('D100 := D0:U;', plc_model='R04CPU')['status'] == 'passed'
    report = inspect_st_program('D100 := D0:D;', plc_model='R04CPU')
    assert report['counts']['error'] == 1 and report['findings'][0]['code'] == 'GX3_ASSIGNMENT_TYPE'


@pytest.mark.parametrize('direction, warnings', [('=>', 0), (':=', 1)])
def test_ton_output_association(direction, warnings):
    body = f'TimerInstance(IN := X0, PT := TIME#500ms, Q {direction} ReadyFlag);'
    output = parse_body(body).body[0][1][2][2]
    assert output[:3] == ('named', 'Q', direction)
    source = 'VAR TimerInstance:TON; ReadyFlag:BOOL; END_VAR TimerInstance.PT := T#5s; ' + body
    report = inspect_st_program(source, plc_model='FX5U')
    assert report['counts'] == {'error': 0, 'warning': warnings, 'unverified': 0}
    if warnings:
        assert '0x11042FD0' in report['findings'][0]['message']


@pytest.mark.parametrize('argument, errors', [('Acc', 0), ('RecordData.Speed', 0), ('D30', 0),
                                              ('INT#1', 1), ('1 + 2', 1), ('InitialValue', 1), ('X0', 1)])
def test_known_in_out_requires_a_writable_actual(argument, errors):
    source = f'''TYPE MachineData : STRUCT Speed : INT; END_STRUCT; END_TYPE
    FUNCTION_BLOCK UpdateData VAR_IN_OUT Value : INT; END_VAR END_FUNCTION_BLOCK
    PROGRAM Main
    VAR Acc : INT; RecordData : MachineData; Inst : UpdateData; END_VAR
    VAR CONSTANT InitialValue : INT := 4; END_VAR
    Inst(Value := {argument});
    END_PROGRAM'''
    report = inspect_st_program(source, plc_model='FX5U')
    assert report['counts'] == {'error': errors, 'warning': 0, 'unverified': 0}, report['findings']
    if errors:
        assert report['findings'][0]['code'] == 'ST_WRITE_TARGET'


@pytest.mark.parametrize('dimensions, indices, error_dim', [
    ('0..2, 1..3', '2, 3', None), ('0..2, 1..3', '2, 0', 2),
    ('0..1, 0..1, 0..1', '0, 1, 0', None), ('0..1, 0..1, 0..1', '0, 1, 9', 3),
    ('0..1, 0..1, 0..1', 'D30, D31, D32', None), ('0..1, 0..1, 0..1', 'idx, idx, idx', None),
])
def test_array_indices_preserve_dimensions_and_check_known_bounds(dimensions, indices, error_dim):
    source = f'VAR Buf : ARRAY[{dimensions}] OF INT; idx : INT; END_VAR Buf[{indices}] := INT#9;'
    target = parse_body(source).body[0][1]
    assert [item[1] for item in target[2]] == [token.upper() for token in indices.split(', ')]
    report = inspect_st_program(source, plc_model='FX5U')
    assert report['counts'] == {'error': int(error_dim is not None), 'warning': 0, 'unverified': 0}
    if error_dim:
        finding, = report['findings']
        assert finding['code'] == 'GX3_ARRAY_BOUNDS' and f'dimension {error_dim}' in finding['message']
        assert finding['offset'] == target[2][error_dim - 1].span.start


@pytest.mark.parametrize('language', ['st', 'inline_st'])
@pytest.mark.parametrize('address, fx5_errors, r04_errors', [
    ('M8000', 1, 0), ('D8000', 1, 0), ('SM8000', 0, 1), ('SD8000', 0, 1),
    ('LT0', 1, 0), ('LTS0', 1, 0), ('LST0', 1, 1), ('LSTS0', 1, 1),
    ('SM400', 0, 0), ('SM412', 0, 0), ('LC0', 0, 0), ('D0.0', 0, 0), ('W0.F', 0, 0),
])
def test_gx3_device_rules_are_cpu_specific(language, address, fx5_errors, r04_errors):
    dest = 'D50' if address in {'D8000', 'SD8000'} else 'M50'
    for cpu, errors in [('FX5U', fx5_errors), ('R04CPU', r04_errors)]:
        report = inspect_st_program(f'{dest} := {address};', plc_model=cpu, language=language)
        assert report['counts'] == {'error': errors, 'warning': 0, 'unverified': 0}, report['findings']
        assert address in report['devices']
    if address in {'LST0', 'LSTS0'}:
        report = inspect_st_program(f'M50 := {address};', plc_model='R04CPU', language=language,
                                    project_context={'device_points': {'LST': 5}})
        assert report['status'] == 'unverified' and report['findings'][0]['code'] == 'GX3_LST_ALLOCATION_COVERAGE'


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
@pytest.mark.parametrize('body', [
    'OUT_T(X1, TC0, 10);', 'OUT_T(X1, TC0, K10);', 'OUTH(X1, TC0, 10);',
    'D50 := ADD(INT#2, INT#3);', 'D50 := ADD(INT#1, INT#2, INT#3);',
    'D50 := ADD_E(TRUE, M0, INT#4, INT#5);', 'D50 := MOVE_E(TRUE, M0, INT#2);', 'MOV(TRUE, D0, D1);',
])
def test_verified_gx3_instruction_calls(body, cpu):
    report = inspect_st_program(body, plc_model=cpu)
    assert report['counts'] == {'error': 0, 'warning': 0, 'unverified': 0}, report['findings']


@pytest.mark.parametrize('target, status', [('FX5U', 'passed'), ('FX5UC', 'passed'), ('R04CPU', 'failed'),
                                             ('R08CPU', 'unverified')])
def test_ouths_does_not_borrow_evidence_across_cpus(target, status):
    report = inspect_st_program('OUTHS(X1, TC0, K10);', plc_model=target)
    assert report['status'] == status, report['findings']


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_inline_st_control_flow_and_runtime_coverage(cpu):
    source = '''IF D0.0 THEN D10 := 1; ELSIF W0.F THEN D10 := 2; ELSE D10 := 3; END_IF;
    FOR D5 := 0 TO 2 DO D10 := D5; END_FOR;
    CASE D5 OF 0: D10 := 5; 1: D10 := 6; END_CASE;
    D10 := WORD_TO_INT(D0:U); M50 := LC0; OUT_T(X1, TC0, 10);'''
    report = inspect_st_program(source, plc_model=cpu, language='inline_st')
    assert report['status'] == 'passed', report['findings']
    assert report['evidence']['language'] == 'inline_st'
    assert report['runtime'] == report['coverage']['inline_st_runtime'] == 'unverified'
    assert {'if', 'for', 'case', 'assign', 'invoke'} <= set(report['coverage']['statements'])
    rejected = inspect_st_program('D10 := D0:U + INT#1;', plc_model=cpu, language='inline_st')
    assert rejected['counts']['error'] == 1 and rejected['findings'][0]['code'] == 'GX3_MIXED_WORD_INT'


@pytest.mark.parametrize('arity', [1, 28, 29])
@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_unverified_add_arity(arity, cpu):
    report = inspect_st_program('D20 := ADD(' + ', '.join(['INT#3'] * arity) + ');', plc_model=cpu)
    assert report['status'] == 'unverified' and report['counts']['error'] == 0


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
@pytest.mark.parametrize('source', ['VAR textValue : WSTRING[16]; END_VAR textValue := "abc";',
                                    'VAR counterInstance : CTU; END_VAR counterInstance(CU := X1);',
                                    'VAR wide : WSTRING; END_VAR', 'textValue := "abc";'])
def test_unverified_wstring_and_counter_interfaces(source, cpu):
    report = inspect_st_program(source, plc_model=cpu)
    assert report['status'] == 'unverified' and report['counts']['error'] == 0


@pytest.mark.parametrize('name', ['OrdinaryLabel', 'a', 't1', 'AND', 'INT', 'EN', 'ENO',
                                  'M0', 'D10', 'X10', 'X1F', 'SM400', 'LT0', 'W0'])
@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_unverified_declaration_spellings(name, cpu):
    report = inspect_st_program(f'VAR {name} : INT; END_VAR', plc_model=cpu)
    assert report['status'] == 'unverified' and report['syntax'] == 'passed'


@pytest.mark.parametrize('cpu', ['FX3U', 'Q03UDV', 'L02'])
def test_gx2_does_not_apply_gx3_strong_types(cpu):
    report = inspect_st_program(_LABELS + 'bits := bits + speed;', plc_model=cpu)
    assert report['dialect'] == 'gx2_legacy' and report['counts']['error'] == 0
    assert inspect_st_program('D0 := E1.5;', plc_model=cpu)['syntax'] == 'failed'


def test_gx3_offline_parser_retains_new_legal_syntax_and_device_references():
    source = '/* 中文 */ D20:E := E1.5; D10 := D0:U; Timer1(Q => W0.F);'
    parsed = parse_st(source, {'TIMER1': {'Q': 'VAR_OUTPUT'}})
    assert parsed['analysis_state'].status == 'checked'
    assert len(parsed['ast']) == 3
    assert [(row['symbol'], row['access']) for row in parsed['references']] == [
        ('D20', 'write'), ('D0', 'read'), ('D10', 'write'), ('TIMER1', 'call'), ('W0.F', 'write'),
    ]

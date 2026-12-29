# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import pytest

from gx3.stdb import parse_st
from plc.st_frontend import STParseError, parse_body, parse_source
from plc.st_semantics import literal_value
from plc.st_validation import inspect_st_program


def test_iqf_long_counter_current_value_is_dword_and_contact_is_bool():
    for text in ("D20:UD := LCN0; M0 := LCN0 = DWORD#10; M1 := LC1;",
                 "D20:D := DWORD_TO_DINT(LCN0); M0 := DWORD_TO_DINT(LCN0) = DINT#10;",
                 "M0 := LCN0 = 10;", "M0 := LC0 = 10;", "M0 := LC0 = TRUE;",
                 "LCN0 := D20:UD;", "LCN0 := 10;"):
        assert inspect_st_program(text, plc_model="FX5U")["status"] == "passed"
    for text in ("LCN0 := D20:U;", "LCN1 := D4;", "M0 := LCN0 = D0;",
                 "M0 := D0 = LCN0;", "M0 := LCN0 = D2:U;"):
        report = inspect_st_program(text, plc_model="FX5U")
        assert report["valid"] and report["counts"] == {"error": 0, "warning": 1, "unverified": 0}
        assert report["findings"][0]["code"] == "GX3_COUNTER_WIDTH"
    for text in ("D20 := LCN0;", "D20:U := LCN0;", "D20:D := LCN0;", "D20:D := LC0;",
                 "LCN0 := D20:D;", "LCN0 := INT#10;",
                 "M0 := LC0 = DINT#10;", "M0 := LCN0 = INT#10;", "M0 := DINT#10 = LCN0;"):
        report = inspect_st_program(text, plc_model="FX5U")
        assert report["status"] == "failed" and report["findings"][0]["code"] == "GX3_COUNTER_TYPE"


@pytest.mark.parametrize("op", ["+", "-", "*", "/", "MOD"])
def test_iqf_counter_arithmetic_requires_compatible_operands_and_target(op):
    ok = inspect_st_program(f"D20:UD := LCN0 {op} 1;", plc_model="FX5U")
    assert ok["status"] == "passed"
    for text in (f"D20 := LCN0 {op} 1;", f"D20:D := LCN0 {op} DINT#1;",
                 f"D20:UD := LCN0 {op} DINT#1;"):
        report = inspect_st_program(text, plc_model="FX5U")
        assert not report["valid"] and report["counts"]["error"] == 1
        assert report["findings"][0]["code"] == "GX3_COUNTER_TYPE"


def test_iqf_nested_counter_results_and_explicit_conversions():
    for text in ("D20:UD := (1 + LCN0) - 1;", "D20:UD := LCN0 + LCN1;",
                 "D20:UD := LCN0 + D2:UD;", "M0 := (LCN0 + 1) > 10;", "M0 := LCN0 > DWORD#10;",
                 "M0 := (LCN0 + 1) = D2:UD;",
                 "D20:D := DWORD_TO_DINT(LCN0) + DINT#1;", "D20:D := DWORD_TO_DINT(LCN0 + 1);"):
        assert inspect_st_program(text, plc_model="FX5U")["status"] == "passed", text
    for text in ("D20 := (1 + LCN0) - 1;", "D20:D := LCN0 + 1;", "D20:UD := DINT#1 + LCN0;",
                 "D20:UD := LCN0 + D2:D;", "D20:UD := LCN0 + DWORD#1;", "D20:UD := LCN0 + dword#1;",
                 "D20:UD := LCN0 + WORD#1;", "D20:UD := LCN0 + word#1;", "D20:UD := LCN0 + INT#1;",
                 "M0 := (LCN0 + 1) > DWORD#10;", "M0 := (LCN0 + 1) > dword#10;", "M0 := (LCN0 + 1) = DWORD#10;"):
        report = inspect_st_program(text, plc_model="FX5U")
        assert not report["valid"] and report["findings"][0]["code"] == "GX3_COUNTER_TYPE", text
    report = inspect_st_program("D20:UD := LCN0 + D0;", plc_model="FX5U")
    assert report["valid"] and report["counts"]["warning"] == 1
    assert report["findings"][0]["code"] == "GX3_COUNTER_WIDTH"


def test_generated_boolean_state_retains_read_order_and_leaves_external_reads_alone():
    from gx3.st_generation import lower_local_writes

    declarations = dict(local_labels=[dict(pou='ProgPou', declarations=[
        dict(name='bRun', data_type='BOOL'), dict(name='iRunNext', data_type='INT')])])
    text = ("IF X0 THEN bRun := TRUE; END_IF;\nIF bRun THEN bRun := X1 AND bRun; END_IF;\n"
            "Y1 := bRun; (* bRun := TRUE; *)")
    result, labels = lower_local_writes(text, 'R04CPU', declarations, [])
    assert result.startswith('iRunNext2 := BOOL_TO_INT(bRun);')
    assert 'IF (iRunNext2 <> 0) THEN iRunNext2 := BOOL_TO_INT(X1 AND (iRunNext2 <> 0));' in result
    assert result.endswith('bRun := (iRunNext2 <> 0);\nY1 := bRun; (* bRun := TRUE; *)')
    assert len(declarations['local_labels'][0]['declarations']) == 2
    assert lower_local_writes(result, 'R04CPU', labels, []) == (result, labels)
    for untouched in (text + ' RETURN;', text + ' fbMode(bRun);',
                      'Y1 := FALSE; Y2 := Y01; Y1 := TRUE;', 'M0 := FALSE; M0 := X2;',
                      'IF X0 THEN Y1 := TRUE; ELSIF X2 THEN Y1 := FALSE; END_IF;'):
        assert lower_local_writes(untouched, 'R04CPU', declarations, []) == (untouched, declarations)


@pytest.mark.parametrize('struct', [False, True])
def test_boolean_table_publication_requires_complete_traversals_and_preserves_observers(struct):
    from application.gx3_authoring import _context, _prepare_st

    dtype, field = ('T_Device', '.bGranted') if struct else ('BOOL', '')
    declarations = dict(local_labels=[dict(pou='ProgPou', declarations=[
        dict(name='iPos', data_type='INT'), dict(name='iSel', data_type='INT'),
        dict(name='aTable', data_type=f'ARRAY[1..4] OF {dtype}')])])
    if struct:
        declarations['structs'] = [dict(name=dtype, fields=[dict(name='bGranted', data_type='BOOL')])]
    text = (f'FOR iPos := 1 TO 4 DO IF X1 THEN aTable[iPos]{field} := FALSE; END_IF; END_FOR;\n'
            f'IF X0 THEN aTable[iSel]{field} := TRUE; END_IF;\n'
            f'FOR iPos := 1 TO 4 DO Y0 := aTable[iPos]{field}; END_FOR;')

    def prepare(code):
        return _prepare_st(code, 'FX5U', 'st', _context(), declarations, fresh=True)
    result, labels, _, check = prepare(text)
    assert check['status'] == 'passed' and 'bit_write_review' not in check, check
    assert check['source_corrections'][0]['code'] == 'GX3_SINGLE_TABLE_WRITE'
    assert result.count('FOR iPos') == 2 and result.count(f'aTable[iPos]{field} :=') == 1
    assert f'BOOL_TO_INT(aTable[iPos]{field})' in result
    assert labels['local_labels'][0]['declarations'][-1]['data_type'] == 'ARRAY[1..4] OF INT'
    for unsafe in (text.replace('TO 4', 'TO 3'), text.replace('Y0 :=', 'EXIT; Y0 :='),
                   text.replace('Y0 := aTable[iPos]', 'Y0 := aTable[iSel]')):
        original, _, _, review = prepare(unsafe)
        assert original == unsafe
        assert review['bit_write_review']['targets'][0]['target'] == 'ATABLE[*]' + field.upper()


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_repeated_bit_assignments_are_static_hints_grouped_by_target(cpu):
    text = ('PROGRAM Main\nVAR bOk : BOOL; idx : INT; END_VAR\n'
            'bOk := FALSE;\nIF X0 THEN bOk := TRUE; END_IF;\n'
            'idx := 1; idx := 2; Y0 := X0; Y0 := X1; Y0 := bOk;\nEND_PROGRAM')
    report = inspect_st_program(text, plc_model=cpu)
    assert report['status'] == 'passed' and report['native_compile'] == 'unverified'
    assert report['counts']['warning'] == 0
    assert report['repeated_bit_writes'] == [
        dict(target='BOK', count=2, lines=[3, 4]), dict(target='Y0', count=3, lines=[5, 5, 5])]


def test_gx3_body_with_trailing_program_end_points_to_the_supplied_token():
    text = "(* 温度 *)\nD10 := D0;\nend_program; // done"
    report = inspect_st_program(text, plc_model="FX5U")
    finding, = report["findings"]
    assert finding["code"] == "ST_SYNTAX" and finding["offset"] == text.index("end_program")
    assert "删除" in finding["suggested_fix"] and "END_PROGRAM" in finding["suggested_fix"]
    for valid in ("D10 := D0; // END_PROGRAM", "PROGRAM Main\nD10 := D0;\nEND_PROGRAM"):
        assert inspect_st_program(valid, plc_model="FX5U")["status"] == "passed"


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


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_selection_and_shift_signatures_check_results_and_reference_directions(cpu):
    from plc.st_references import STAnalysis
    from plc.st_validation import inspect_analysis

    source = ('VAR iRaw: INT; iResult: INT; wBits: WORD; END_VAR '
              'iResult := MIN(iRaw, INT#10); iResult := MAX(10, D1); '
              'iResult := LIMIT(0, D0, 10); iResult := SEL(M0, INT#2, iRaw); '
              'wBits := SHL(D0:U, 1); wBits := SHR(D0:U, 1);')
    analysis = STAnalysis(source, cpu)
    assert inspect_analysis(analysis)['findings'] == []
    assert {r['access'] for r in analysis.references if r['symbol'] == 'IRAW'} == {'read'}
    calls = [analysis.resolve(r) for r in analysis.references if r['access'] == 'call']
    assert len(calls) == 6 and all(r['cpu_form'] == 'bound' for r in calls)
    library = STAnalysis(source, cpu, interfaces={'MIN': {'Value': 'VAR_INPUT', 'Result': 'VAR_OUTPUT'}})
    assert next(r['access'] for r in library.references if r['symbol'] == 'IRAW') == 'unknown'
    invalid = inspect_st_program('VAR wBits: WORD; END_VAR wBits := MIN(INT#1, INT#2);', plc_model=cpu)
    assert invalid['findings'][0]['code'] == 'GX3_ASSIGNMENT_TYPE'
    for text in ('MIN(INT#1)', 'SEL(INT#1, INT#2, INT#3)', 'SHL(WORD#1, INT#1)', 'MAX(UnknownLabel, 1)'):
        result = inspect_st_program('D0 := ' + text + ';', plc_model=cpu)
        assert result['status'] == 'unverified'
        assert 'positional' in result['findings'][-1]['suggested_fix']


def test_unverified_overloads_do_not_replace_user_functions_or_expand_cpu_scope():
    report = inspect_st_program('D0 := MIN(INT#1, INT#2);', plc_model='FX5UJ')
    assert report['findings'][0]['code'] == 'GX3_CALL_COVERAGE'
    text = ('FUNCTION F_Select : INT VAR_INPUT iRaw : INT; END_VAR F_Select := iRaw; END_FUNCTION '
            'PROGRAM Main D0 := F_Select(iRaw := 1); END_PROGRAM')
    assert inspect_st_program(text, plc_model='FX5U')['calls'][0]['kind'] == 'function'


def test_gx3_aggregate_assignment_checks_shape_and_structure_identity():
    source = '''TYPE ST_Input : STRUCT reading : INT; END_STRUCT;
                     ST_Output : STRUCT reading : WORD; END_STRUCT; END_TYPE
    PROGRAM Main VAR
      signals : ARRAY[0..2,1..3] OF INT; copySignals : ARRAY [1..3, 1..3] OF INT;
      shortSignals : ARRAY[0..1,1..3] OF INT; sensor : ST_Input; display : ST_Output;
    END_VAR
    signals := copySignals; signals := shortSignals; display := sensor;
    END_PROGRAM'''
    report = inspect_st_program(source, plc_model='FX5U')
    assert [f['code'] for f in report['findings']] == ['GX3_AGGREGATE_TYPE'] * 2


def test_gx3_saved_array_dimensions_function_result_and_fb_enable():
    from gx3.st_context import GX3STContext
    def row(i, name, dtype, category='', **extra):
        return dict(RowID=i, name=name, type=dtype, type_code=0, device='', related_labels=[]) | {
            'class': category, **extra}
    groups = {
        1: dict(LabelID=1, scope='local', rows=[
            row(1, 'samples', 'INT', 'VAR', dimensions=[dict(start=1, count=2), dict(start=-1, count=3)]),
            row(2, 'unitMonitor', 'FB_Monitor', 'VAR', type_code=99, related_labels=[2])]),
        2: dict(LabelID=2, scope='function_block', rows=[
            row(-2, 'EN', 'BOOL'), row(-3, 'ENO', 'BOOL'), row(1, 'reading', 'INT', 'VAR_INPUT')]),
        3: dict(LabelID=3, scope='function', rows=[
            row(-1, 'F_Adjust', 'INT'), row(1, 'iRaw', 'INT', 'VAR_INPUT')]),
    }
    sources = [dict(member=name + '.db', name=name, kind=kind, language='ST') for name, kind in
               [('ProgPou', 'PROGRAM'), ('FB_Monitor', 'FUNCTION_BLOCK'), ('F_Adjust', 'FUNCTION')]]
    context = GX3STContext(dict(cpu='FX5U', sources=sources, labels=dict(groups=groups))).for_source(sources[0])
    text = 'unitMonitor(EN := TRUE, reading := F_Adjust(samples[1,0]));'
    assert not inspect_st_program(text, plc_model='FX5U', project_context=context)['findings']
    result = inspect_st_program(text.replace('[1,0]', '[1,2]'), plc_model='FX5U', project_context=context)
    assert result['findings'][0]['code'] == 'GX3_ARRAY_BOUNDS'
    result = inspect_st_program('VAR mask:WORD; END_VAR mask := F_Adjust(1);', plc_model='FX5U', project_context=context)
    assert result['findings'][0]['code'] == 'GX3_ASSIGNMENT_TYPE'


def test_r04_untyped_destination_accepts_word_and_rejects_dint():
    assert inspect_st_program('D100 := D0:U;', plc_model='R04CPU')['status'] == 'passed'
    report = inspect_st_program('D100 := D0:D;', plc_model='R04CPU')
    assert report['counts']['error'] == 1 and report['findings'][0]['code'] == 'GX3_ASSIGNMENT_TYPE'


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU', 'FX5UC', 'R08ENCPU'])
def test_ton_argument_feedback_and_struct_terminator_location(cpu):
    from application.gx3_authoring import GX3Authoring
    body = 'VAR tHold: TON; END_VAR\ntHold(IN := TRUE, PT := INT#10);'
    result = GX3Authoring(None).validate_gx3_st(plc_model=cpu, st_text=body)
    problem, = result['diagnostics']
    assert problem['code'] == 'GX3_TON_ARGUMENT_TYPE' and problem['line'] == 2
    assert cpu in problem['suggestion'] and 'T#500ms' in problem['suggestion']
    invalid = 'TYPE Status : STRUCT bOK: BOOL; END_STRUCT END_TYPE PROGRAM Main M0 := TRUE; END_PROGRAM'
    result = GX3Authoring(None).validate_gx3_st(plc_model=cpu, st_text=invalid)
    assert 'END_STRUCT;' in result['diagnostics'][0]['suggestion']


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
                                             ('R08CPU', 'failed'), ('L04HCPU', 'failed'), ('MXF100S-8', 'failed')])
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
def test_gx2_rejects_bit_string_arithmetic_with_its_own_diagnostics(cpu):
    report = inspect_st_program(_LABELS + 'bits := bits + speed;', plc_model=cpu)
    assert report['dialect'] == 'gx2_legacy' and report['counts']['error'] == 1
    assert report['findings'][0]['code'] == 'ST_TYPE' and 'GX Works2' in report['findings'][0]['message']
    assert inspect_st_program('D0 := E1.5;', plc_model=cpu)['syntax'] == 'failed'


def test_gx3_offline_parser_retains_new_legal_syntax_and_device_references():
    source = '/* 中文 */ D20:E := E1.5; D10 := D0:U; Timer1(Q => W0.F);'
    parsed = parse_st(source, {'TIMER1': {'Q': 'VAR_OUTPUT'}})
    assert parsed['analysis_state'].status == 'checked'
    assert len(parsed['ast']) == 3
    assert [(row['symbol'], row['access']) for row in parsed['references']] == [
        ('D20', 'write'), ('D0', 'read'), ('D10', 'write'), ('TIMER1', 'call'), ('W0.F', 'write'),
    ]


def _scope_project(*, cpu='FX5U', text='shared := shared + 1;'):
    from gx3.models import AnalysisState

    def group(table, owner, device, scope='local'):
        def row(number, name, data_type='', device=''):
            return dict(RowID=number, name=name, type=data_type, device=device, type_code=0,
                        related_labels=[], **{'class': 'VAR'})
        return dict(scope=scope, LabelID=table, rows=[row(-1, owner), row(1, 'shared', 'INT', device)])

    sources = []
    for name, language in [('First', 'ST'), ('Second', 'ST'), ('Rungs', 'LD'), ('Other', 'ST')]:
        block = dict(id='body', source=text, **parse_st(text))
        source = dict(name=name, member=name + '.db', language=language, blocks=[])
        if language == 'LD':
            source['inline_st'] = {'body': dict(block, rung_ids=['network'])}
        else:
            source['blocks'].append(block)
        sources.append(source)
    groups = {1: group(1, 'Global', 'D100', 'global'), 2: group(2, 'First', ''),
              3: group(3, 'Second', 'D7'), 4: group(4, 'Rungs', 'D9')}
    return dict(cpu=cpu, labels=dict(groups=groups), sources=sources, memory=[], comments=[],
                analysis_state=AnalysisState())


def test_st_and_inline_select_same_declaration_for_validation_and_both_sides_of_assignment():
    from gx3.analysis import build_gx3_xref
    from gx3.st_context import GX3STContext
    from plc.st_validation import inspect_analysis

    project = _scope_project()
    context = GX3STContext(project)
    xref = build_gx3_xref(project, st_context=context)
    for source, (table, device) in zip(project['sources'], [(2, None), (3, 'D7'), (4, 'D9'), (1, 'D100')]):
        inline = source['language'] == 'LD'
        block = source['inline_st']['body'] if inline else source['blocks'][0]
        analysis = context.block(source, block, 'inline_st' if inline else 'st')
        report = inspect_analysis(analysis)
        assert report['status'] == 'passed', report
        refs = [r for r in xref['references'] if r['member'] == source['member']]
        assert {r['access'] for r in refs} == {'read', 'write'}
        for ref in refs:
            assert ref['binding']['table'] == table and ref['binding']['row_id'] == 1
            assert ref['device'] == device
            assert ref['binding']['address_status'] == ('bound' if device else 'unverified')
            assert block['source'][ref['offset']:ref['end_offset']] == 'shared'
        writer = next(r for r in refs if r['access'] == 'write')
        assert writer['input_devices'] == ([device] if device else [])
        assert writer['unresolved_inputs'] == ([] if device else ['SHARED'])
    assert {ref['pou'] for ref in xref['devices']['D100']} == {'Other'}


@pytest.mark.parametrize('problem', ['duplicate', 'mapping', 'owner', 'type', 'cpu'])
def test_uncertain_label_never_inherits_a_global_device(problem):
    from gx3.analysis import build_gx3_xref
    from gx3.st_context import GX3STContext
    from plc.st_validation import inspect_analysis

    project = _scope_project(text='// 位置\nshared := 1;')
    group = project['labels']['groups'][2]
    row = group['rows'][1]
    if problem == 'duplicate':
        group['rows'].append(dict(row, RowID=2))
    elif problem == 'owner':
        project['sources'][1]['name'] = 'First'
    elif problem == 'type':
        row['type'] = ''
    else:
        row['device'] = 'D8000' if problem == 'cpu' else 'unmapped'
    context = GX3STContext(project)
    source = project['sources'][0]
    analysis = context.block(source, source['blocks'][0], 'st')
    report = inspect_analysis(analysis)
    ref = build_gx3_xref(project, st_context=context)['references'][0]
    assert ref['device'] is None
    finding = next(row for row in report['findings'] if row.get('access') == 'write')
    assert finding['binding'] == ref['binding']
    assert (finding['line'], finding['column']) == (2, 1)
    assert analysis.source[finding['offset']:finding['end_offset']] == 'shared'
    if problem == 'duplicate':
        assert ref['binding']['status'] == 'ambiguous' and len(ref['binding']['candidates']) == 2
    if problem == 'cpu':
        assert finding['code'] == 'GX3_DEVICE_UNAVAILABLE'


@pytest.mark.parametrize('cpu, form', [('FX5U', 'bound'), ('R04CPU', 'unavailable'), ('R08CPU', 'unavailable')])
def test_xref_uses_the_same_cpu_for_ouths(cpu, form):
    from gx3.analysis import build_gx3_xref
    project = _scope_project(cpu=cpu, text='OUTHS(X1, TC0, K10);')
    ref = build_gx3_xref(project)['references'][0]
    assert ref['access'] == 'call' and ref['binding']['cpu_form'] == form
    report = inspect_st_program('OUTHS(X1, TC0, K10);', plc_model=cpu)
    if form != 'bound':
        assert report['findings'][-1]['binding'] == ref['binding']


def test_indexed_st_elements_do_not_claim_the_array_base_as_their_effective_device():
    from gx3.analysis import build_gx3_xref

    project = _scope_project(text='shared[1] := D3; D4 := shared[2];')
    row = project['labels']['groups'][1]['rows'][1]
    row['type'] = 'ARRAY[0..3] OF INT'
    refs = [ref for ref in build_gx3_xref(project)['references'] if ref['pou'] == 'Other']
    uses = [ref for ref in refs if ref['symbol'] == 'SHARED']
    assert len(uses) == 2 and all(ref['device'] is None and ref['binding']['table'] == 1 for ref in uses)
    writer = next(ref for ref in refs if ref['device'] == 'D4')
    assert writer['input_devices'] == [] and writer['unresolved_inputs'] == ['SHARED']


def test_embedded_st_declarations_do_not_leak_between_units_or_hide_the_whole_block():
    from gx3.analysis import build_gx3_xref

    project = _scope_project(text='PROGRAM A VAR shared:INT; END_VAR shared := 1; END_PROGRAM '
                                  'PROGRAM B shared := 2; END_PROGRAM')
    refs = [ref for ref in build_gx3_xref(project)['references'] if ref['pou'] == 'Other']
    assert [(ref['binding']['unit'], ref['binding']['scope'], ref['device']) for ref in refs] == [
        ('A', 'local', None), ('B', 'global', 'D100')]


@pytest.mark.parametrize('cpu,family', [
    ('R04CPU', 'ST'), ('R00CPU', 'LC'), ('L04HCPU', 'ST'),
    ('MXF100-8', 'ST'), ('MXF100S-8', 'ST'), ('MXR300-16', 'ST'),
])
def test_structured_device_views_track_current_allocation(cpu, family):
    for supplied, expected in (({}, 'unverified'), ({family: 0}, 'failed'), ({family: 32}, 'passed')):
        report = inspect_st_program(f'M0 := {family}S0;', plc_model=cpu,
                                    project_context={'device_points': supplied})
        assert report['status'] == expected, report['findings']
        if expected != 'passed':
            assert report['findings'][0]['code'] == 'PLC_TC_ALLOCATION'


def test_r04_nonzero_lst_allocation_does_not_cover_the_next_timer():
    report = inspect_st_program('M0 := LSTS32;', plc_model='R04CPU',
                                project_context={'device_points': {'LST': 32}})
    assert report['status'] == 'failed'
    assert report['findings'][0]['code'] == 'PLC_TC_ALLOCATION'


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'])
def test_st_direct_word_views_and_shift_pin_access(cpu):
    from gx3.analysis import build_gx3_xref
    from plc.st_references import STAnalysis, reference_impact

    source = ('/* 保留行列 */ W1F:UD := SHL(W0F:UD, 22); '
              'D20:U := SHR(D2:U, 22); D32:U := SHL_E(M0, M1, D22:U, 8); '
              'D50:UD := SHR_E(M0, M2, D32:UD, 6);')
    report = inspect_st_program(source, plc_model=cpu)
    assert report['status'] == 'passed', report['findings']
    assert [r['effective_count'] for r in report['calls']] == [22, 6, 8, 6]
    devices = build_gx3_xref(_scope_project(cpu=cpu, text=source))['devices']
    for word in ('W10', 'D33'):
        assert devices[word][0]['access'] == 'read'
    for word in ('W20', 'D51', 'M1', 'M2'):
        assert {r['access'] for r in devices[word]} == {'write'}
    assert devices['W20'][0]['input_devices'] == ['WF', 'W10']
    assert devices['D51'][0]['input_devices'] == ['M0', 'D32', 'D33']
    assert 'D3' not in devices and 'W21' not in devices
    ref = devices['W20'][0]
    assert source[ref['offset']:ref['end_offset']] == 'W1F:UD'
    impact = reference_impact(STAnalysis('D8:U := D0:U;', cpu), STAnalysis('D8:UD := D0:UD;', cpu))
    assert {row['device'] for row in impact['added']} == {'D1', 'D9'}


def test_st_double_precision_and_terminal_range_are_cpu_specific():
    from gx3.analysis import build_gx3_xref

    source = 'D8:ED := D0:ED;'
    devices = build_gx3_xref(_scope_project(cpu='R04CPU', text=source))['devices']
    assert devices['D11'][0]['input_devices'] == ['D0', 'D1', 'D2', 'D3']
    assert 'D4' not in devices and 'D12' not in devices
    for cpu in ('R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'):
        assert inspect_st_program(source, plc_model=cpu)['status'] == 'passed'
    assert inspect_st_program('D7998:UD := D0:UD;', plc_model='FX5U')['status'] == 'passed'
    for code in (source, 'D7999:UD := D2:UD;', 'D8:U := D0:UD;', 'D8:U := SHR_E(M0, TRUE, D0:U, 1);'):
        report = inspect_st_program(code, plc_model='FX5U')
        assert report['status'] == 'failed', report['findings']
    assert inspect_st_program('D0:UD := D2:UD;', plc_model='FX3U')['syntax'] == 'failed'
    bad = inspect_st_program('D0:U := SHL_E(M0, BOOL#7, D2:U, 8);', plc_model='FX5U')
    assert bad['status'] == 'failed' and bad['findings'][0]['code'] == 'ST_LITERAL'
    for cpu in ('FX5U', 'R04CPU'):
        report = inspect_st_program('D0:U := SHL(INT_TO_WORD(D2), 8);', plc_model=cpu)
        assert report['status'] == 'passed' and report['calls'][-1]['effective_count'] == 8


def test_resaved_enabled_shift_keeps_hidden_eno_output():
    from gx3.stdb import st_interfaces

    def group(name):
        return dict(scope='function', LabelID=3,
                    rows=[{'RowID': i, 'name': field, 'class': 'VAR_INPUT' if i > 0 else '',
                           'related_labels': [], 'type': 'BOOL' if i < -1 else 'unknown_type:218'}
                          for i, field in [(-1, name), (1, 'IN'), (2, 'N'), (-2, 'EN'), (-3, 'ENO')]])

    for name in ('SHL_E', 'SHR_E'):
        signatures = st_interfaces({'groups': {3: group(name)}})
        parsed = parse_st(f'D10:UD := {name}(M0,M1,D0:UD,6);', signatures)
        assert [(i['symbol'], i['access']) for i in parsed['references'] if i['access'] != 'call'] == [
            ('M0', 'read'), ('M1', 'write'), ('D0', 'read'), ('D10', 'write')]
    assert st_interfaces({'groups': {3: group('SHR')}})['SHR'] == {'IN': 'VAR_INPUT', 'N': 'VAR_INPUT'}


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU', 'R08CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'])
def test_gx3_timer_counter_st_eno_coil_and_preset(cpu):
    from plc.st_references import STAnalysis
    source = ('M10 := OUT_T(M0,TC1,32767); M11 := OUTH(M1,TC2,D30); '
              'M12 := OUT_C(M2,CC1,65535); M13 := OUT_C(M3,LCC2,D40:D);')
    if cpu != 'FX5U':
        source += ' M14 := OUT_T(M4,LTC3,D50:D);'
    report = inspect_st_program(source, plc_model=cpu)
    assert report['status'] == 'passed', report['findings']
    assert [c['preset_bits'] for c in report['calls']][:4] == [16, 16, 16, 32]
    saved = {name: {'COIL': 'VAR_INPUT', 'VALUE': 'VAR_INPUT'} for name in ('OUT_T', 'OUTH', 'OUT_C')}
    for labels in (None, saved):
        refs = STAnalysis(source, cpu, interfaces=labels).references
        roles = {r['symbol']: r['access'] for r in refs}
        assert all(roles[k] == 'write' for k in ('M10', 'TC1', 'TC2', 'CC1', 'LCC2'))
        assert all(roles[k] == 'read' for k in ('M0', 'D30', 'D40'))
    for body in ('OUT_T(M0,CC0,1)', 'OUT_C(M0,TC0,1)', 'OUT_T(M0,M1,1)', 'OUT_C(M0,CC0,65536)',
                 'OUT_C(M0,LCC0,4294967296)', 'OUT_C(M0,CC0,-1)', 'OUT_C(M0,CC0,- 1)', 'OUTH(M0,TC0,65536)',
                 'OUT_T(M0,TC0,M2)', 'OUT_C(M0,CS0,1)'):
        report = inspect_st_program(body + ';', plc_model=cpu)
        assert report['status'] == 'failed', (body, report['findings'])
    middle = inspect_st_program('OUTH(M0,TC0,32768);', plc_model=cpu)
    assert middle['status'] == ('passed' if cpu.startswith('MX') else 'failed')
    bound = inspect_st_program('OUT_T(M0,TC5,1);', plc_model=cpu, project_context={'device_points': {'T': 5}})
    assert any(f['code'] == 'PLC_TC_ALLOCATION' and f['severity'] == 'error' for f in bound['findings'])
    incomplete = STAnalysis('OUT_T(M0,TC1);', cpu, interfaces=saved)
    assert all(r['access'] == 'unknown' for r in incomplete.references if r['symbol'] in ('M0','TC1'))


@pytest.mark.parametrize('cpu,minimum', [('FX5U', 25), ('FX5UC', 25), ('R04CPU', 20),
                                          ('L04HCPU', 20), ('MXR300-16', 25), ('MXF100-8', 25)])
def test_gx3_pid_result_and_work_area(cpu, minimum):
    from plc.st_references import STAnalysis
    code = 'M1 := PID(M0,D0,D1,D10,D50);'
    env = {'cpu_version':'17', 'software_version':'1.020W'}
    report = inspect_st_program(code, plc_model=cpu, project_context=env)
    assert report['status'] == 'passed', report['findings']
    area = report['calls'][-1]['control_area']
    assert len(area['required']) == minimum and area['conditional'][-1] == 'D38'
    inputs = {'S1':'VAR_INPUT','S2':'VAR_INPUT','S3':'VAR_INPUT','D':'VAR_OUTPUT'}
    for labels in (None, {'PID':inputs}):
        a = STAnalysis(code, cpu, interfaces=labels)
        refs = {r['symbol']:r for r in a.references}
        assert refs['M1']['access'] == 'write'
        assert refs['D50']['access'] == 'read_write'
        assert a.resolve(refs['D10'])['control_area']['internal'] == ['D'+str(i) for i in range(17,30)]
    for last, reason in (('D50,M2','GX3_PID_ARITY'), ('D17','PLC_PID_OVERLAP'), ('X0','ST_WRITE_TARGET')):
        report = inspect_st_program(code.replace('D50',last), plc_model=cpu, project_context=env)
        assert report['status'] == 'failed' and reason in {x['code'] for x in report['findings']}


def test_st_pid_exclusions_and_prerequisites_do_not_depend_on_ld_context():
    code = 'M1 := PID(M0,D0,D1,D10,D50);'
    for cpu in ('R08PCPU', 'R08SFCPU', 'R08PSFCPU'):
        assert inspect_st_program(code, plc_model=cpu)['status'] == 'failed'
    assert inspect_st_program(code, plc_model='R00CPU')['status'] == 'passed'
    assert inspect_st_program(code, plc_model='R04CPU')['status'] == 'unverified'
    assert inspect_st_program(code, plc_model='R04CPU', project_context={'cpu_version':'16'})['status'] == 'failed'
    assert inspect_st_program(code.replace('D1,','W1,'), plc_model='FX5U')['status'] == 'failed'


@pytest.mark.parametrize('cpu', ['FX5U', 'FX5S', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'])
def test_gx3_numeric_conversion_enable_width_and_saved_interface(cpu):
    from plc.st_references import STAnalysis
    source = ('M1 := UINT2FLT(M0,D0:U,D20:E); M2 := FLT2INTP(M0,D20:E,D30); '
              'M3 := INT2UDINT(M0,D30,D40:UD);')
    if not cpu.startswith('FX5'):
        source += ' M4 := DBL2DINT(M0,D50:ED,D60:D);'
    report = inspect_st_program(source, plc_model=cpu, project_context={'software_version': '1.035M'})
    assert report['status'] == 'passed', report['findings']
    assert [(r['source_bits'], r['target_bits']) for r in report['calls'][:3]] == [(16, 32), (32, 16), (16, 32)]
    interface = {r['name']: {'S': 'VAR_INPUT', 'D': 'VAR_OUTPUT'} for r in report['calls']}
    for declarations in (None, interface):
        analysis = STAnalysis(source, cpu, interfaces=declarations)
        refs = analysis.references
        assert all(analysis.resolve(r)['status'] == 'bound' for r in refs if r['access'] == 'call')
        assert [r['access'] for r in refs if r['symbol'] == 'D20'] == ['write', 'read']
        assert {r['symbol'] for r in refs if r['access'] == 'read'} >= {'M0', 'D0', 'D20', 'D30'}
        assert {r['symbol'] for r in refs if r['access'] == 'write'} >= {'M1', 'D20', 'D30', 'D40'}
    short = STAnalysis('UINT2FLT(D0:U,D20:E);', cpu, interfaces=interface)
    assert [(r['symbol'], r['access']) for r in short.references if r['symbol'].startswith('D')] == [
        ('D0', 'read'), ('D20', 'write')]
    incomplete = STAnalysis('UINT2FLT(D0:U);', cpu, interfaces=interface)
    assert all(r['access'] == 'unknown' for r in incomplete.references if r['symbol'].startswith('D'))


def test_gx3_conversion_version_and_explicit_operand_width():
    source = 'M1 := UINT2FLT(M0,D0:U,D20:E);'
    for cpu in ('FX5U', 'R04CPU'):
        def review(text, version='1.130A'):
            return inspect_st_program(text, plc_model=cpu, project_context={'software_version': version})
        assert review(source)['status'] == 'passed'
        assert review(source, '1.034L')['status'] == 'failed'
        assert review(source, '')['status'] == 'unverified'
        for call, code in [('M0,D0:UD,D20:E', 'GX3_CONVERSION_TYPE'), ('M0,D0:U,123', 'ST_WRITE_TARGET'),
                           ('M0,D0:U', 'GX3_CONVERSION_TYPE'), ('D0:U', 'GX3_CONVERSION_ARITY')]:
            result = review(f'M1 := UINT2FLT({call});')
            assert result['status'] == 'failed' and code in {f['code'] for f in result['findings']}


@pytest.mark.parametrize('cpu', ['FX5U', 'FX5S', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'])
def test_gx3_sequence_builtin_destinations_after_save(cpu):
    from plc.st_references import STAnalysis
    edges = 'LDP LDF LDPI LDFI ANDP ANDF ANDPI ANDFI ORP ORF ORPI ORFI'.split()
    writes = 'OUT SET RST PLS PLF'.split()
    operations = 'INV MEP MEF'.split()
    if not cpu.startswith('MX'):
        operations.extend(('MPS', 'MRD', 'MPP'))
    code = [f'M{100+i} := {op}({"TRUE" if i < 4 else "M0"},M{i+1});' for i, op in enumerate(edges)]
    code += [f'M{130+i} := {op}(M0,M{31+i});' for i, op in enumerate(writes)]
    code += [f'M{150+i} := {op}(M0);' for i, op in enumerate(operations)]
    code += ['M190 := LDP(M41);', 'SET(M42);']
    source = '\n'.join(code)
    report = inspect_st_program(source, plc_model=cpu, project_context={'software_version': '1.105K'})
    assert report['status'] == 'passed', report['findings']
    saved = {o: {'S': 'VAR_INPUT'} for o in edges}
    saved.update({o: {'D': 'VAR_OUTPUT'} for o in writes})
    saved.update({o: {} for o in operations})
    for declarations in (None, saved):
        analysis = STAnalysis(source, cpu, interfaces=declarations)
        refs = analysis.references
        assert all(analysis.resolve(r)['status'] == 'bound' for r in refs if r['access'] == 'call')
        assert not any(r['access'] == 'unknown' for r in refs)
        assert {r['symbol'] for r in refs if r['access'] == 'write'} >= {'M31', 'M32', 'M33', 'M34', 'M35', 'M42'}
        assert {r['symbol'] for r in refs if r['access'] == 'read'} == {
            'M0', 'M41', *('M' + str(i) for i in range(1, 13))}
    mismatch = STAnalysis('SET(M0,M1);', cpu, interfaces={'SET': {'S': 'VAR_INPUT', 'T': 'VAR_INPUT'}})
    assert {r['access'] for r in mismatch.references if r['symbol'] == 'M1'} == {'read'}


def test_gx3_edge_start_enable_and_writable_coils():
    for cpu in ('FX5U', 'R04CPU', 'L04HCPU'):
        for op in ('LDP', 'LDF', 'LDPI', 'LDFI'):
            check = inspect_st_program(f'M10 := {op}(M0,M1);', plc_model=cpu)
            assert any(r['code'] == 'GX3_EDGE_START_ENABLE' and r['severity'] == 'error'
                       for r in check['findings'])
        for source in ('SET(M0,X0);', 'RST(TRUE);', 'M9 := OUT(M0, M1 AND M2);'):
            check = inspect_st_program(source, plc_model=cpu)
            assert 'ST_WRITE_TARGET' in {r['code'] for r in check['findings']}
    for cpu in ('MXR300-16', 'MXF100-8'):
        assert inspect_st_program('M0 := MPS(M1);', plc_model=cpu)['status'] == 'unverified'


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_instruction_only_optional_enable_and_physical_positions(cpu):
    from plc.st_references import STAnalysis
    source = ('M101 := UINT2FLT(D0:U,D20:E); M102 := FLT2INTP(D20:E,D30); '
              'M103 := OUT_C(CC1,65535); M104 := OUT_T(TC0,32767); '
              'M105 := PID(D0,D1,D50,D100); M106 := MOV(D0,D2); '
              'M107 := INV(); M108 := MEP(); M109 := MEF();')
    context = {'software_version': '1.105K', 'cpu_version': '17'}
    report = inspect_st_program(source, plc_model=cpu, project_context=context)
    assert report['status'] == 'passed', report['findings']
    assert len(report['calls']) == 9 and all(r['implicit_en'] for r in report['calls'])
    assert report['calls'][-1]['operands'] == []
    analysis = STAnalysis(source, cpu, project_context=context)
    refs = {r['symbol']: r for r in analysis.references}
    assert analysis.resolve(refs['D50'])['control_area']['internal'][0] == 'D57'
    assert refs['D100']['access'] == 'read_write'
    assert all(refs[d]['access'] == 'write' for d in ('D30', 'CC1', 'TC0', 'D2'))
    assert all(analysis.resolve(r)['status'] == 'bound' for r in refs.values() if r['access'] == 'call')
    issue = inspect_st_program('OUT_C(CC1,65536);', plc_model=cpu, project_context=context)
    assert issue['status'] == 'failed'
    assert any(r.get('operand_index') == 1 for r in issue['findings'])


def test_implicit_en_software_condition_and_function_distinction():
    for version, expected in [('1.100E', 'failed'), ('', 'unverified'), ('1.105K', 'passed'), ('1.130', 'passed')]:
        context = {'software_version': version}
        result = inspect_st_program('M10 := LDF(M2);', plc_model='FX5U', project_context=context)
        assert result['status'] == expected, result
        assert inspect_st_program('M10 := LDF(TRUE,M2);', plc_model='FX5U', project_context=context)['status'] == 'passed'
    assert inspect_st_program('M1 := LDP(SM400,M2);', plc_model='FX5U')['status'] == 'passed'
    assert inspect_st_program('M1 := LDP(SM401,M2);', plc_model='FX5U')['status'] == 'failed'
    for head, warnings in [('OR', 4), ('AND', 0)]:
        code = ' '.join(f'M{i} := {head}{suffix}(M15);' for i, suffix in enumerate(('P', 'F', 'PI', 'FI')))
        report = inspect_st_program(code, plc_model='FX5U', project_context=context)
        assert report['counts'] == {'warning': warnings, 'error': 0, 'unverified': 0}
    assert inspect_st_program('D1:U := SHL_E(M0,D0:U,2);', plc_model='FX5U',
                              project_context=context)['status'] == 'unverified'


@pytest.mark.parametrize('cpu', ['R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_special_counter_st_order_input_pair_and_current_value(cpu):
    from plc.st_references import STAnalysis
    code = 'M1 := UDCNT1(M0,XF,5,C0); M2 := UDCNT2(M0,X2,D0,C1);'
    report = inspect_st_program(code, plc_model=cpu)
    assert report['status'] == 'passed', report['findings']
    assert report['calls'][0]['count_inputs'] == ['XF', 'X10']
    iface = {n: {'S1': 'VAR_INPUT', 'S2': 'VAR_INPUT', 'D': 'VAR_OUTPUT'} for n in ('UDCNT1', 'UDCNT2')}
    for saved in (None, iface):
        analysis = STAnalysis(code, cpu, interfaces=saved)
        refs = {r['symbol']: r for r in analysis.references}
        assert refs['C0']['access'] == refs['C1']['access'] == 'read_write'
        assert refs['D0']['access'] == 'read'
        assert analysis.resolve(refs['XF'])['occupied_devices'] == ['XF', 'X10']
        assert analysis.resolve(refs['M2'], 'X2')['occupied_devices'] == ['X2', 'X3']
    assert inspect_st_program('UDCNT1(M0,X0,C0,D0);', plc_model=cpu)['status'] == 'failed'


def test_high_speed_transfer_st_distinguishes_n_and_destination():
    from plc.st_references import STAnalysis
    code = 'M5 := DHCMOVP(M1,D4:D,D30:U,D12:D);'
    for cpu in ('FX5U', 'MXF100-8'):
        assert inspect_st_program(code, plc_model=cpu)['status'] == 'passed'
        analysis = STAnalysis(code, cpu)
        refs = {r['symbol']: r for r in analysis.references}
        assert refs['D30']['access'] == 'read'
        assert refs['D4']['access'] == ('read' if cpu == 'FX5U' else 'read_write')
        assert refs['D12']['access'] == 'write'
        assert analysis.resolve(refs['D12'])['occupied_devices'] == ['D12', 'D13']
        invalid = inspect_st_program(code.replace('D30:U', '2'), plc_model=cpu)
        assert any(f.get('operand_index') == 2 for f in invalid['findings'])


@pytest.mark.parametrize('cpu', ['FX5U', 'FX5UC', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_standard_bit_functions_have_an_explicit_eno_and_result_width(cpu):
    from gx3.analysis import build_gx3_xref

    source = ('D40:UD := ROL_E(M0,M1,D0:UD,33); D50:U := ROR(D2:U,22); '
              'D52:U := SHL_E(M0,M2,D4:U,D6:U); D54:UD := NOT_E(M0,M3,D8:UD); '
              'D56:U := AND_E(M0,M4,D10:U,D11:U); M60 := OR_E(M0,M5,M10,M11,M12); '
              'M61 := XOR_E(M0,M6,' + ','.join(f'M{i}' for i in range(20, 48)) + ');')
    report = inspect_st_program(source, plc_model=cpu)
    assert report['status'] == 'passed', report['findings']
    assert [r.get('effective_count') for r in report['calls'][:3]] == [1, 6, None]
    devices = build_gx3_xref(_scope_project(cpu=cpu, text=source))['devices']
    for n in range(1, 7):
        assert [r['access'] for r in devices[f'M{n}']] == ['write'] * 4  # three POUs and one inline block
    assert devices['D41'][0]['input_devices'] == ['M0', 'D0', 'D1']
    assert devices['D55'][0]['input_devices'] == ['M0', 'D8', 'D9']
    assert devices['M61'][0]['input_devices'] == ['M0'] + [f'M{i}' for i in range(20, 48)]
    assert devices['D52'][0]['input_devices'] == ['M0', 'D4', 'D6']


def test_bit_function_arity_and_hidden_pins_do_not_cross_other_interfaces():
    from gx3.stdb import st_interfaces
    from plc.gx3_st_devices import positional_accesses

    for call in ('AND_E(M0,M1,M2)', 'OR_E(M0,M1,' + ','.join(['M3'] * 29) + ')',
                 'XOR_E(M0,M1,D2:UD,D3:U)', 'NOT_E(M0,M1,M2,M3)', 'ROR_E(M0,D0:U,1)',
                 'AND(M0,M1)', 'XOR(M0,M1,M2)'):
        result = inspect_st_program(f'M40 := {call};', plc_model='FX5U')
        assert result['status'] != 'passed', call
    assert inspect_st_program('M40 := AND_E(M0,TRUE,M2,M3);', plc_model='FX5U')['status'] == 'failed'
    pins = [(-1, 'AND_E'), (-2, 'EN'), (-3, 'ENO')] + [(i, f'IN{i}') for i in range(1, 29)]
    rows = [dict(RowID=i, name=n, related_labels=[], **{'class': 'VAR_INPUT' if i > 0 else ''}) for i, n in pins]
    group = dict(scope='function', LabelID=1, rows=rows)
    interface = st_interfaces({'groups': {1: group}})['AND_E']
    assert interface['ENO'] == 'VAR_OUTPUT'
    assert positional_accesses('R04CPU', 'AND_E', interface, 4) == ('read', 'write', 'read', 'read')
    assert positional_accesses('R04CPU', 'AND_E', interface, 31) == ()
    rows[-1]['name'] = 'EXTERNAL'
    foreign = st_interfaces({'groups': {1: group}})['AND_E']
    assert 'ENO' not in foreign and positional_accesses('R04CPU', 'AND_E', foreign, 4) is None
    assert positional_accesses('FX3U', 'AND_E', None, 4) is None

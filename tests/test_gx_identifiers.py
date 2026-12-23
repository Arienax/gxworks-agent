# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX label alphabets, source coordinates and authoring across both project formats."""
import string
from xml.etree import ElementTree as ET

from hypothesis import example, given, settings, strategies as st
import pytest

from gxw.declarations import check_label_name
from gxw.models import GXWFormatError
from plc.identifiers import GX2_IDENTIFIER, GX3_IDENTIFIER
from plc.st_frontend import STParseError, parse_body, parse_source
from plc.st_references import STReferences


def test_bmp_label_characters_at_start_and_after_first():
    # GX3 Operating Manual App. 4. Check character admissibility separately
    # from whole-name conflicts (a single device, mnemonic, "_" etc.).
    for point in range(65536):
        char = chr(point)
        ascii_start = char in string.ascii_letters + '_'
        usable = not (char.isspace() or 0xd800 <= point <= 0xdfff or point >= 0xfffe)
        for pattern, first in ((GX2_IDENTIFIER, 0xa1), (GX3_IDENTIFIER, 0xc0)):
            start = ascii_start or (point >= first and usable)
            assert bool(pattern.fullmatch(char + 'Tag')) == start, hex(point)
            assert bool(pattern.fullmatch('Tag' + char)) == (start or char in string.digits), hex(point)


@pytest.mark.parametrize('gx3,first,width', [(False, 0xa1, 32), (True, 0xc0, 128)])
def test_every_admissible_non_ascii_bmp_character_survives_st_parsing(gx3, first, width):
    # Use real declaration spans. GX2 project encoding is checked separately.
    chars = ''.join(chr(code) for code in range(first, 0xfffe)
                    if not 0xd800 <= code <= 0xdfff and not chr(code).isspace())
    names = [chars[i:i + width] for i in range(0, len(chars), width)]
    unit = parse_body('VAR\n' + ''.join(f'{n} : INT;\n' for n in names) + 'END_VAR\nD0 := 1;', gx3=gx3)
    assert [row.name for row in unit.declarations] == names


@pytest.mark.parametrize('gx3', [False, True])
@settings(max_examples=55, deadline=None)
@example(name='计数１')
@example(name='e\u0301tage')
@example(name='温度℃')
@example(name='PROGRAMΔ')
@given(name=st.text(st.characters(min_codepoint=0xc0, max_codepoint=0xfffd,
                                  exclude_categories=('Cs', 'Zs', 'Zl', 'Zp')), min_size=1, max_size=18))
def test_st_spelling_and_references_survive_the_ascii_grammar(gx3, name):
    source = f"(* 记录🙂 *)\nVAR {name} : INT; END_VAR\n{name} := D0;\nD2 := {name};"
    parsed = parse_source(source, gx3=gx3)
    unit, = parsed.units
    declaration, = unit.declarations
    assert declaration.name == name
    for node in (declaration, unit.body[0][1], unit.body[1][2]):
        span = node.span
        assert source[span.start:span.end] == name
        assert source.encode()[span.start_byte:span.end_byte].decode() == name
    refs = STReferences(gx3=gx3).collect(parsed)
    assert [(row['line'], row['column'], row['access']) for row in refs
            if source[row['offset']:row['end_offset']] == name] == [(3, 1, 'write'), (4, 7, 'read')]


@pytest.mark.parametrize('gx3', [False, True])
def test_identifier_rules_do_not_restrict_st_string_content(gx3):
    assert parse_body("文本 := '字🙂·';", gx3=gx3).body[0][2][1] == "'字🙂·'"


@pytest.mark.parametrize('gx3', [False, True])
@pytest.mark.parametrize('bad', ['1起动', '温 度', '温\u3000度', '中\ud800', '中\ufffe', '开🙂关', '𠀀'])
def test_invalid_st_identifier_is_a_diagnostic(gx3, bad):
    with pytest.raises(STParseError):
        parse_body(f'{bad} := TRUE;', gx3=gx3)


def test_mixed_gx3_tokens_and_error_offsets():
    unit = parse_body('电机D0 := D0:U; 设备VAR_RETAIN := W0.F; 数据.开关 := X0;')
    assert [s[1][1] for s in unit.body] == ['电机D0', '设备VAR_RETAIN', '数据.开关']
    assert [s[2][1] for s in unit.body] == ['D0:U', 'W0.F', 'X0']
    text = '启用 := TRUE; /* 缺结尾'
    with pytest.raises(STParseError) as error:
        parse_body(text)
    assert error.value.offset == text.index('/*')


@pytest.mark.parametrize('gx3', [False, True])
def test_full_width_digits_in_labels_are_not_literals_or_device_numbers(gx3):
    parsed = parse_source('１ := K１; D１ := １;', gx3=gx3)
    assert [(row['symbol'], row['access']) for row in STReferences(gx3=gx3).collect(parsed)] == [
        ('K１', 'read'), ('１', 'write'), ('１', 'read'), ('D１', 'write')]


def test_gx2_codepage_and_language_limits():
    from plc.identifiers import gx2_reference

    assert not gx2_reference('温度').search('温度℃')
    assert gx2_reference('温度℃').search('工位.温度℃')
    assert check_label_name('温度℃', 936) == '温度℃'
    assert check_label_name('中' * 32, 936) == '中' * 32
    assert check_label_name('ポンプ１', 932) == 'ポンプ１'
    assert check_label_name('中' * 16, 936, ladder=True) == '中' * 16
    assert check_label_name('A' * 16, 936, ladder=True, short=True) == 'A' * 16
    with pytest.raises(GXWFormatError, match='32 characters'):
        check_label_name('中' * 33, 936)
    with pytest.raises(GXWFormatError, match='32 bytes'):
        check_label_name('中' * 16 + 'A', 936, ladder=True)
    with pytest.raises(GXWFormatError, match='16 bytes'):
        check_label_name('中' * 9, 936, ladder=True, short=True)
    for name, page in [('펌프', 936), ('启动', 932), ('计数', 1252), ('波〜', 932)]:
        with pytest.raises(GXWFormatError, match='codepage'):
            check_label_name(name, page)


def test_gx2_complete_st_and_asc():
    from gxworks2.st_asc import ASCError, plan_asc
    from plc.st_candidate import prepare_source_candidate

    text = ('PROGRAM 主程序\nVAR\n    计数器 : INT;\nEND_VAR\n'
            '计数器 := D0;\nD2 := 计数器;\nEND_PROGRAM')
    candidate, check = prepare_source_candidate(text, plc_model='FX3U')
    assert check['status'] != 'failed'
    assert candidate['inline_locals'] == ['计数器']
    plan = plan_asc(candidate, 'FX3U')
    assert plan.program == '主程序' and plan.data.decode('gbk').count('计数器') == 3
    other, _ = prepare_source_candidate(text.replace('计数器', '펌프'), plc_model='FX3U')
    with pytest.raises(ASCError, match='936'):
        plan_asc(other, 'FX3U')
    with pytest.raises(ValueError, match='32 characters'):
        prepare_source_candidate(text.replace('计数器', '值' * 33), plc_model='FX3U')


def test_gx2_st_fb_saved_with_chinese_identifiers():
    from gxw.fb_authoring import definition_snapshot
    from gxw.fb_registration import create_st_fb
    from gxw.project_templates import blank_fbd_baseline

    raw = blank_fbd_baseline('FX3U')
    command = dict(operation='create_st_fb', source_name='计数模块', st_text='计数值 := 计数值 + 1;',
                   declarations=[dict(name='计数值', data_type='INT', class_name='VAR_RETAIN')])
    result = create_st_fb(raw, command, save_policy='checked')
    block, = [d for d in definition_snapshot(result.data)['definitions'] if d['name'] == '计数模块']
    assert block['declarations'][0]['name'] == '计数值'
    assert block['st_text'] == command['st_text']
    with pytest.raises(GXWFormatError, match='codepage'):
        create_st_fb(raw, dict(command, source_name='펌프'), save_policy='checked')


def test_gx2_fbd_chinese_labels_bind_after_saving_and_renaming():
    from gxw.object_model import generate_object_project, read_project_context
    from gxw.project_templates import blank_fbd_baseline

    raw = blank_fbd_baseline('FX3U')
    context = read_project_context(raw)
    draft = context.empty_model()
    table = context.sources.local_table
    draft.update(nodes=[dict(id='signal', template='input', symbol='温度℃', x=2, y=2),
                        dict(id='coil', template='output', symbol='运行', x=14, y=2)],
                 wires=[{'from': 'signal.OUT', 'to': 'coil.IN'}])
    draft['declaration_edits'] = {table: {'upserts': [
        dict(name=name, data_type='BOOL') for name in ('温度', '温度℃', '运行')]}}
    first = generate_object_project(draft, baseline=raw).data
    model = read_project_context(first).object_model()
    model['declaration_edits'] = {table: {'renames': {'温度': '备用'}}}
    saved = read_project_context(generate_object_project(model, baseline=first).data)
    assert [node.symbol for node in saved.program.nodes] == ['温度℃', '运行']
    assert {row.name for row in saved.declarations[table].rows} == {'备用', '温度℃', '运行'}


def test_fbd_display_cells_and_opposing_pins():
    from plc.fbd_text import text_cells, widest_pin_row

    assert text_cells('电机A１') == 7
    assert text_cells('ポンプ모터') == 10
    assert text_cells('e\u0301') == 1
    assert widest_pin_row([(2, '输入端'), (2, '输出端'), (3, '就绪')]) == 12
    assert widest_pin_row([(2, '允许'), (3, '反馈'), (4, '设定值'), (4, '设定值')]) == 12


def test_gx2_fbd_opposite_chinese_pins_have_space_and_stay_connected_after_save():
    from dataclasses import replace
    from gxw.connectivity import build_connectivity_graph
    from gxw.fb_registration import create_st_fb
    from gxw.models import NodeKind
    from gxw.object_model import generate_object_project, read_project_context
    from gxw.project_templates import blank_fbd_baseline
    from gxw.topology import layout_metrics

    blank = blank_fbd_baseline('FX3U')
    program = read_project_context(blank).program.logical_name
    cmd = dict(operation='create_st_fb', source_name='信号处理', st_text='输出端 := 输入端;',
               declarations=[dict(name='输入端', data_type='BOOL', class_name='VAR_INPUT'),
                             dict(name='输出端', data_type='BOOL', class_name='VAR_OUTPUT')])
    source = create_st_fb(blank, cmd, save_policy='checked').data
    networks = [dict(calls=[dict(id=f'fb{i}', type='信号处理', instance='通道' + tag,
                                 arguments={'输入端': f'X{i}', '输出端': f'Y{i}'})])
                for i, tag in enumerate('甲乙')]
    raw = generate_object_project(dict(program=program, networks=networks), baseline=source).data
    saved = read_project_context(raw, program)
    for i, view in enumerate(saved.program.block_views()):
        block, = [n for n in view.nodes if n.kind == NodeKind.FUNCTION_BLOCK]
        width = block.bbox.right - block.bbox.left
        assert width >= 8 and [p.local_x for p in block.ports] == [0, width]
        graph = build_connectivity_graph(view)
        by_name = {n.symbol: n for n in view.nodes}
        assert graph.ports_connected(by_name[f'X{i}'].offset, 0, block.offset, 0)
        assert graph.ports_connected(block.offset, 1, by_name[f'Y{i}'].offset, 0)
        assert layout_metrics(view, sources=saved.sources)[0]['text_collisions'] == 0
        # The old five-grid box put the input and output names on top of each other.
        narrow = replace(block, bbox=replace(block.bbox, right=block.bbox.left + 5),
                         ports=(block.ports[0], replace(block.ports[1], local_x=5)))
        old = replace(view, nodes=tuple(narrow if n == block else n for n in view.nodes))
        assert layout_metrics(old, sources=saved.sources)[0]['text_collisions'] == 1


def test_gx2_ladder_fb_saved_with_chinese_identifiers():
    from gxw.offline_edit import edit_offline_project
    from gxw.offline_project import inspect_offline_project, read_offline_project, read_ordered_program
    from tests.test_gxw_offline_project import _simple_labelled_copy

    raw = _simple_labelled_copy()
    command = dict(operation='create_ladder_fb', name='启停模块',
                   declarations=[dict(name='请求', class_name='VAR_INPUT', data_type='BOOL'),
                                 dict(name='运行', class_name='VAR_OUTPUT', data_type='BOOL')],
                   instructions=[dict(op='LD', args=["'请求"]), dict(op='OUT', args=["'运行"])],
                   calls=[dict(instance='电机甲', arguments={'请求': 'X0', '运行': 'Y0'})])
    edit = dict(source_name='MAIN.Program.pou', command=command)
    result = edit_offline_project(raw, [edit], save_policy='checked', target_model='FX3U')
    body = read_ordered_program(read_offline_project(result.data), '启停模块.Program.pou')
    assert [row['args'] for row in body['source_records']] == [["'请求"], ["'运行"]]
    main = inspect_offline_project(result.data, edit['source_name'])
    call, = main['fb_calls']
    assert call['instance'] == '电机甲'
    assert [pin['actual'] for pin in call['bindings']] == ['X0', 'Y0']
    command['calls'][0]['instance'] = '机' * 9
    with pytest.raises(GXWFormatError, match='16 bytes'):
        edit_offline_project(raw, [edit], save_policy='checked', target_model='FX3U')
    command['calls'] = []
    command['declarations'][0]['name'] = '入' * 9
    command['instructions'][0]['args'] = ["'" + '入' * 9]
    with pytest.raises(GXWFormatError, match='16 bytes'):
        edit_offline_project(raw, [edit], save_policy='checked', target_model='FX3U')


def test_gx3_compiled_program_names_are_length_prefixed_utf16():
    from gx3.metadata import _program_names

    for name in ['信号处理', '圧力Δ', '电' * 128, 'ProgPou', '123']:
        field = (name + '\0').encode('utf-16le')
        qpg = b'\x04\x00\x00\x11\x00\x00\xff\xff' + len(field).to_bytes(2, 'little') + field + bytes(32)
        prm = b'\x01\x00\x0e\x00' + (len(field) // 2).to_bytes(2, 'little') + field
        assert list(_program_names(qpg, qpg=True)) == [name]
        assert list(_program_names(prm, qpg=False)) == [name]
        assert not list(_program_names(prm[:-1], qpg=False))


def test_gx3_declarations_and_xml():
    from application.gx3_authoring import GX3Authoring
    from gx3.labels import validate_declaration_name
    from gxworks3.project_xml import declaration_import_xml
    from tests.test_gx3_mcp_authoring import _project_xml

    args = dict(structs=[dict(name='设备状态', fields=[dict(name='压力值', data_type='INT')])],
                global_labels=[dict(name='总表', data_type='设备状态')],
                local_labels=[dict(pou='ProgPou', declarations=[dict(name='压力Δ', data_type='INT')])])
    report = GX3Authoring(None).validate_gx3_st(plc_model='FX5U', st_text='压力Δ := D0; 总表.压力值 := 压力Δ;', **args)
    assert report['status'] == 'passed', report
    xml = ET.fromstring(declaration_import_xml(_project_xml(), 'FX5U', **args))
    assert {'压力Δ', '压力值', '总表'} <= {n.get('name') for n in xml.findall('.//{*}variable')}
    assert xml.find(".//{*}derived[@name='设备状态']") is not None
    assert validate_declaration_name('值' * 128, 'FX5U') == '值' * 128
    for name in ['值' * 129, 'IF', '_', 'D0', '中·文', '中🙂', '1标签', '未 完', 'a\0', 'a\udc00']:
        with pytest.raises(ValueError, match='identifier'):
            validate_declaration_name(name, 'FX5U')
    with pytest.raises(ValueError, match='Duplicate'):
        declaration_import_xml(_project_xml(), 'FX5U', global_labels=[
            dict(name=n, data_type='INT') for n in ('电机A', '电机a')])


def test_gx3_caller_names_and_fbd_pins():
    from application.gx3_fbd_context import build_gx3_fbd_context
    from gx3.fbd_edits import EMPTY_CANVAS, _block_specs, edit_canvas
    from gx3.fbd_layout import layout_fbddb
    from gx3.ld_mld import plan_ladder_rungs

    fb = dict(name='信号处理', pou_type='function_block', st_text='输出端 := 输入端;',
              local_labels=[{'name': '输入端', 'data_type': 'BOOL', 'class': 'VAR_INPUT'},
                            {'name': '输出端', 'data_type': 'BOOL', 'class': 'VAR_OUTPUT'}])
    context = build_gx3_fbd_context('FX5U', None, '调用信号处理', new_pous=[fb])
    assert context['blocks'][0]['name'] == '信号处理'
    network = dict(nodes=[dict(key='使能', kind='inVariable', symbol='TRUE'),
                          dict(key='开始', kind='inVariable', symbol='启动条件'),
                          dict(key='处理', kind='block', type_name='信号处理', instance_name='通道甲'),
                          dict(key='结果', kind='outVariable', symbol='设备.运行')],
                   connections=[dict(source=dict(node='使能'), target=dict(node='处理', port='EN')),
                                dict(source=dict(node='开始'), target=dict(node='处理', port='输入端')),
                                dict(source=dict(node='处理', port='输出端'), target=dict(node='结果'))])
    layout = layout_fbddb([network], specs=_block_specs([fb]))
    xml, refs, _ = edit_canvas(EMPTY_CANVAS, 0, layout['edits'], [dict(name='通道甲', data_type='信号处理')],
                               [fb], cpu='FX5U', version=None)
    assert set(refs) == {'使能', '开始', '处理', '结果'}
    assert all(n in xml for n in ['输入端', '输出端', '通道甲', '信号处理', '启动条件', '设备.运行'])
    nodes = {n['key']: n for n in layout['nodes']}
    assert nodes['处理']['width'] >= 22 and nodes['开始']['width'] > 13
    canvas = ET.fromstring(xml)
    for key, node in nodes.items():
        written = canvas.find(f".//*[@localId='{refs[key]}']")
        assert int(written.get('width')) == node['width']
    output = canvas.find(".//outputVariables/variable[@formalParameter='输出端']/connectionPointOut/relPosition")
    assert int(output.get('x')) == nodes['处理']['width']
    assert layout['metrics']['node_overlaps'] == layout['metrics']['wire_node_collisions'] == 0
    call = dict(instance='通道甲', inputs={'输入端': '启动条件'}, outputs={'输出端': '设备.运行'})
    report, plan = plan_ladder_rungs([dict(fb_call=call)], plc_model='FX5U')
    assert report['status'] == 'passed'
    assert plan.instructions[0].inputs == (('输入端', '启动条件'),)
    assert plan.instructions[0].outputs == (('输出端', '设备.运行'),)
    report, plan = plan_ladder_rungs([dict(fb_call=dict(call, instance='错误🙂'))], plc_model='FX5U')
    assert report['error_count'] and plan is None
    for symbol in ['温度组[索引].有效', '通道.0', '温度组[🙂]']:
        report, plan = plan_ladder_rungs([dict(fb_call=dict(call, inputs={'输入端': symbol}))], plc_model='FX5U')
        assert (plan is None) == ('🙂' in symbol), report

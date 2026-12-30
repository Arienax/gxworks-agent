# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Process-language routing and read-only native operand/effect discovery."""
from contextlib import closing
from types import SimpleNamespace
import sqlite3

import pytest

from knowledge.capability_discovery import coverage_order, functional_queries
from knowledge.instruction_effects import Effect, NATIVE, verified_effects
from knowledge.query_vocabulary import literal_targets, process_intents, selection_requested


@pytest.mark.parametrize("text, role, bits, trigger, direction", [
    ("上升沿把 16 位测量值传入D12", "move", 16, "pulse", ""),
    ("32 位原位递增，禁止脉冲执行", "increment", 32, "level", ""),
    ("不使用递增，改用双字原位减一", "decrement", 32, "", ""),
    ("把同一数值写入连续的五个字", "fill", 0, "", ""),
    ("将 D50 到 D69 成批复制到 D120", "block_move", 0, "", ""),
    ("把两个寄存器相加", "addition", 0, "", ""),
    ("求两个双字整数的和", "addition", 32, "", ""),
    ("求 2 个 16 位有符号整数之差", "subtraction", 16, "", ""),
    ("单字寄存器左移一位", "shift", 16, "", "left"),
    ("连续执行两个32位整数求差", "subtraction", 32, "level", ""),
    ("移位寄存器左移并补入新值", "range_shift", 0, "", "left"),
    ("位寄存器左移并补入新值", "range_shift", 1, "", "left"),
    ("字区移位寄存器向右移位", "range_shift", 16, "", "right"),
    ("判断数据是否越过上下限", "zone_compare", 0, "", ""),
])
def test_process_language_extracts_constraints_without_mnemonics(text, role, bits, trigger, direction):
    intent, = process_intents(text).values()
    assert (intent.role, intent.bits, intent.trigger, intent.direction) == (role, bits, trigger, direction)
    if trigger == "pulse":
        assert "edge" not in {q["function"] for q in functional_queries(text)}


def test_scoped_qualifiers_and_separate_edge_detection():
    intents = process_intents("先对双字原位加一，然后按电平复制单字到 D24，同时做上下限判断")
    assert list(intents) == ["increment", "move", "compare"]
    assert intents["increment"].bits == 32 and not intents["increment"].trigger
    assert (intents["move"].bits, intents["move"].target, intents["move"].trigger) == (16, "D24", "level")
    assert intents["compare"].bits == 0 and not intents["compare"].target
    assert "edge" in {q["function"] for q in functional_queries("检测上升沿，双字原位加一")}
    total = process_intents("将累计值转存到另一区")["move"]
    assert total.preferred == 32 and not total.bits
    assert process_intents("32位浮点寄存器相加")["addition"].encoding == "real"


@pytest.mark.parametrize("text", [
    "流程、历史、报警、步骤", "保存一条记录，增加一个报警灯", "不做移位", "禁止原位加一",
    "不要比较方案", "本次不使用复制寄存器", "不要批量传送",
])
def test_negations_and_ordinary_quantities_do_not_assign_roles(text):
    from knowledge.analysis_router import route_analysis_request
    from knowledge.structured_facts import _instruction_alias_occurs
    assert not process_intents(text)
    assert not selection_requested(text)
    assert not _instruction_alias_occurs(route_analysis_request(text).query_text, "加一")
    assert _instruction_alias_occurs("原位加一", "加一")


def test_parallel_moves_and_shifts_keep_their_own_qualifiers_and_targets():
    text = "把D0按16位传送到D10，并把D20按32位双字传送到D30；同时把M0向左移位且把M20向右移位"
    intents = process_intents(text)
    assert [(i.role, i.bits, i.target, i.direction) for i in intents.values()] == [
        ("move", 16, "D10", ""), ("move", 32, "D30", ""),
        ("shift", 0, "", "left"), ("shift", 0, "", "right")]
    assert set(intents) <= {q["function"] for q in functional_queries(text)}
    for join in ("和将", "与把", "及将", "并把", "且将", "以及 将"):
        moves = process_intents(f"将D0按16位传送到D10{join}D20按32位双字传送到D30")
        assert [(i.bits, i.target) for i in moves.values()] == [(16, "D10"), (32, "D30")]
    assert list(process_intents("计算 D0 和 D1 之和")) == ["addition"]
    assert list(process_intents("计算 D0 与 D1 之差")) == ["subtraction"]


def test_plain_event_count_does_not_override_hardware_and_readout_requests():
    assert list(process_intents("不做移位，只需计数")) == ["counter"]
    for text in ("对高速输入计数", "读取当前计数", "清除累计计数", "用C6计数", "递减计数", "可逆计数", "双向计数"):
        assert "counter" not in process_intents(text)


def test_selection_is_distinct_from_comparing_numbers():
    assert selection_requested("用这条指令，比较其他传送方案")
    assert selection_requested("列出同类指令备选")
    assert not selection_requested("使用区间比较指令比较 D10 和上下限")
    assert not selection_requested("不要对比选型，直接生成")


@pytest.fixture
def spelling_index(monkeypatch):
    from knowledge import structured_facts
    from knowledge.runtime_fact_publication import _SCHEMA_SQL, _index_instruction_names
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY

    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        db.executescript(_SCHEMA_SQL)
        for cpu, op, token in [('FX5U', 'CHECK.ONE', 'CHECK_ONE'), ('FX5U', 'CHECK.TWO', 'CHECK_TWO'),
                               ('FX5UC', 'CHECK.OTHER', 'CHECK_ONE'), ('FX5UC', 'CHECK.TWO', 'CHECK_TWO'),
                               ('FX5U', 'TEST.EXAMPLE', 'ALPHA'), ('FX5UC', 'TEST.OTHER', 'ALPHA')]:
            key = cpu + ':' + op
            db.execute('INSERT INTO facts VALUES (?,?,?,?,?,?)', (key, 'instruction', op, cpu, key, '{}'))
            scope = {'models': [cpu], 'forms': [op]}
            _index_instruction_names(db, key, {'target_model': cpu, 'opcode': op, 'facts': [
                _fact('identity.form', {'st_name': token}, scope=scope),
                _fact('parameters.st_signature', {'call_form': token.lower()}, scope={**scope, 'languages': ['st']}),
            ]})
        # Simulate an unscoped catalogue recognizing the spelling on another CPU.
        original = DEFAULT_INSTRUCTION_REGISTRY.resolve_fact_form

        def resolve(name, *, cpu=None):
            if name.upper() == 'CHECK_ONE' and not cpu:
                return SimpleNamespace(base_mnemonic='CHECK_ONE')
            return original(name, cpu=cpu)

        monkeypatch.setattr(DEFAULT_INSTRUCTION_REGISTRY, 'resolve_fact_form', resolve)
        monkeypatch.setattr(structured_facts, '_runtime', lambda kind=None: (
            (None, None, db, {}, {'owner_store_serialization': 'instruction-owner-store-v1'})
            if kind == 'instruction' else (None, None, None, None, {})))
        yield structured_facts


@pytest.mark.parametrize('text, cpu, expected', [
    ('CHECK_ONE', 'FX5U', ['CHECK.ONE']), ('check_one', 'FX5UC', ['CHECK.OTHER']),
    ('CHECK.ONE CHECK_ONE', 'FX5U', ['CHECK.ONE']), ('CHECK.ONE.', 'FX5U', ['CHECK.ONE']),
    ('不要 CHECK_ONE，改用 CHECK_TWO', 'FX5U', ['CHECK.TWO']),
    ('CHECK_TWO', 'FX3U', []), ('CHECK_TWO_MORE', 'FX5U', []), ('CHECK.I', 'FX5U', []),
    ('CHECK_ONE', 'FX5U', []), ('CHECK.TWO', 'FX5U', []), ('ＣＨＥＣＫ＿ＴＷＯ', 'FX5U', ['CHECK.TWO']),
    ('CHECK＿ONE', 'FX5U', []), ('ok:=check_two(EN)', 'FX5U', ['CHECK.TWO']),
    ('ok:=CHECK.ONE(EN)', 'FX5U', ['CHECK.ONE']),
    ('CHECK_ONE CHECK_TWO', 'FX5U', ['CHECK.ONE', 'CHECK.TWO']),
])
def test_declared_owner_spelling_matches_whole_names_per_model(spelling_index, text, cpu, expected):
    result = spelling_index.structured_fact_targets(text, plc_model=cpu, language='st')
    assert sorted(row['opcode'] for row in result['instructions']) == expected


def test_alias_does_not_pick_an_arbitrary_model_or_drop_operands(spelling_index):
    assert not spelling_index._declared_instruction_alias_targets('CHECK_ONE')
    assert len(spelling_index._declared_instruction_alias_targets('CHECK_TWO')) == 1
    instances = [{'opcode': 'CHECK_ONE', 'operands': ['D0']}, {'opcode': 'CHECK.ONE', 'operands': ['D2']}]
    spec = {'selected_approach': {'generation_contract': {'instruction_instances': instances}}}
    query = spelling_index.structured_fact_targets('CHECK_ONE CHECK.ONE', spec, plc_model='FX5U')
    assert [(r['opcode'], r['operands'], r['instance_source']) for r in query['instructions']] == [
        ('CHECK.ONE', ['D0'], 'generation_contract'), ('CHECK.ONE', ['D2'], 'generation_contract')]


@pytest.mark.parametrize('alias, owner', [('CHECK_ONE', 'CHECK.ONE'), ('ALPHA', 'TEST.EXAMPLE')])
@pytest.mark.parametrize('query, expected', [
    ('', 'selected'), ('{alias}', 'named'), ('{owner}', 'named'),
    ('不要 {alias}，改用 {owner}', 'named'), ('不要 {owner}，改用 {alias}', 'named'),
    ('不要 {alias}', 'excluded'), ('不要 {owner}', 'excluded'),
    ('不要 {alias}，改用 CHECK_TWO', 'replaced'), ('不要 {owner}，改用 CHECK_TWO', 'replaced'),
])
def test_confirmed_alias_keeps_its_instance_and_honors_exclusions(spelling_index, alias, owner, query, expected):
    spec = {'selected_approach': {'generation_contract': {
        'instruction_instances': [{'opcode': alias, 'operands': ['D0']}]}}}
    query = query.format(alias=alias, owner=owner)
    result = spelling_index.structured_fact_targets(query, spec, plc_model='FX5U', language='st')
    if expected == 'excluded':
        assert result['instructions'] == [] and result['_instruction_origins'] == {}
    elif expected == 'replaced':
        row, = result['instructions']
        assert row['opcode'] == 'CHECK.TWO' and 'operands' not in row and 'instance_source' not in row
        assert result['_instruction_origins'] == {'CHECK.TWO': 'named'}
    else:
        row, = result['instructions']
        assert row['opcode'] == row['base_opcode'] == owner
        assert row['operands'] == ['D0'] and row['instance_source'] == 'generation_contract'
        assert result['_instruction_origins'] == {owner: expected}
    assert result['_excluded_instructions'] == ([owner] if expected in ('excluded', 'replaced') else [])


@pytest.mark.parametrize('alias, owner', [('CHECK_ONE', 'CHECK.ONE'), ('ALPHA', 'TEST.EXAMPLE')])
def test_owner_merge_deduplicates_only_identical_calls(spelling_index, alias, owner):
    spec = {'selected_approach': {
        'generation_contract': {'instruction_instances': [{'opcode': alias, 'operands': ['D0']}]},
        'implementation_preferences': {'instruction_instances': [
            {'opcode': owner, 'operands': ['D0']}, {'opcode': owner, 'operands': ['D2']}]}}}
    result = spelling_index.structured_fact_targets(f'不要 {alias}，改用 {owner}', spec, plc_model='FX5U', language='st')
    assert [(r['opcode'], r['operands'], r['instance_source']) for r in result['instructions']] == [
        (owner, ['D0'], 'generation_contract'), (owner, ['D2'], 'implementation_preferences')]
    assert result['_instruction_origins'] == {owner: 'named'}


@pytest.mark.parametrize('cpu, expected', [('FX5UC', 'TEST.OTHER'), ('FX3U', 'ALPHA'), (None, 'ALPHA')])
def test_selected_plain_alias_respects_model_and_preserves_unmapped_names(spelling_index, cpu, expected):
    spec = {'selected_approach': {'generation_contract': {'instruction_instances': [
        {'opcode': 'ALPHA', 'operands': ['D0']}, {'opcode': 'UNMAPPED.OP', 'operands': ['D1']}]}}}
    result = spelling_index.structured_fact_targets('', spec, plc_model=cpu, language='st')
    assert [(r['opcode'], r['operands'], r['instance_source']) for r in result['instructions']] == [
        (expected, ['D0'], 'generation_contract'), ('UNMAPPED.OP', ['D1'], 'generation_contract')]
    assert result['_instruction_origins'] == {expected: 'selected', 'UNMAPPED.OP': 'selected'}


@pytest.mark.parametrize('failure', [None, sqlite3.OperationalError, OSError])
@pytest.mark.parametrize('alias', ['CHECK_ONE', 'ALPHA'])
def test_missing_owner_index_keeps_literal_exclusions(spelling_index, monkeypatch, failure, alias):
    def unavailable(kind=None):
        if failure:
            raise failure('index unavailable')
        return None, None, None, None, {}

    monkeypatch.setattr(spelling_index, '_runtime', unavailable)
    spec = {'selected_approach': {'generation_contract': {'instruction_instances': [
        {'opcode': alias, 'operands': ['D0']}, {'opcode': 'UNMAPPED.OP', 'operands': ['D2']}]}}}
    result = spelling_index.structured_fact_targets(f'不要 {alias}', spec, plc_model='FX5U', language='st')
    row, = result['instructions']
    assert (row['opcode'], row['operands'], row['instance_source']) == ('UNMAPPED.OP', ['D2'], 'generation_contract')
    assert result['_instruction_origins'] == {'UNMAPPED.OP': 'selected'}


def test_alias_is_not_a_width_decision_and_explicit_calls_stay_named():
    alias = {"opcode": "A", "requested_alias": "加一", "target_resolution": "declared_manual_alias"}
    named = {"opcode": "B"}
    targets = {"instructions": [alias, named], "_instruction_origins": {"A": "named", "B": "selected"}}
    result = literal_targets(targets, "对32位整数原位加一")
    assert result["instructions"] == [named] and result["_instruction_origins"] == {"B": "selected"}
    assert targets["instructions"] == [alias, named]


def test_roles_precede_repeated_variants_and_preserve_named_targets():
    cards = [{"id": str(n), "functions": roles} for n, roles in enumerate([
        ["addition"], ["addition"], ["explicit", "move"], ["move"], ["increment", "compare"], ["compare"]])]
    result = coverage_order(cards, ["addition", "move", "increment", "compare"])
    assert [card["id"] for card in result] == ["2", "0", "4", "1", "3", "5"]


def _fact(dimension, value, **changes):
    return {"dimension": dimension, "value": value, "status": "source_verified",
            "verification": "source_checked", "sources": [{"id": "manual"}], **changes}


def _table(*directions, bits=16):
    return _fact("parameters.typed_operands", {
        "representation": NATIVE, "operand_count": len(directions),
        "operands": [{"direction": direction, "type": {"kind": "int", "bits": bits}}
                     for direction in directions]})


def _owner(opcode="COPY", cpu="FX3U"):
    return {"target_model": cpu, "opcode": opcode, "facts": [
        _fact("effects.transfer", {"operation": "copy"}),
        _table("input", "output"), _fact("execution.form", {"form": "continuous"})]}


def _state(device, value):
    return {"context": "device_state", "device": device, "equals": value}


def test_effect_index_does_not_turn_packed_digits_into_binary_arithmetic():
    owner = _owner()
    source = owner["facts"][1]["value"]["operands"][0]
    source["type"]["encoding"] = "bcd"
    effect, = verified_effects(owner, "FX3U", "COPY")
    assert (effect.bits, effect.encoding) == (16, "bcd")
    source["encoding"] = "binary"
    conflict, = verified_effects(owner, "FX3U", "COPY")
    assert conflict.encoding == ""


def test_relation_interface_separates_axis_numbers_from_pulse_outputs():
    from plc.instruction_relations import same_relation_interface

    axis = {'value': {'operand_specification': 'fx5_axis_number'}}
    output = {'value': {'operand_specification': 'fx3_compatible_Y'}}
    assert not same_relation_interface(axis, output)
    assert not same_relation_interface(output, axis)
    assert same_relation_interface(output, output)
    assert same_relation_interface(axis, {'value': {}})
    assert not same_relation_interface(axis, {'value': {'instruction_variant': 'pulse'}})


def test_blank_variant_matches_an_omitted_label_but_not_a_named_overload():
    operation = _fact("effects.shift", {"direction": "left"})
    table = _table("in_out", "input")
    owner = {"facts": [operation, table]}
    original = verified_effects(owner, "FX3U", "TEST")
    assert original and original[0].direction == "left"
    table["value"]["instruction_variant"] = ""
    assert verified_effects(owner, "FX3U", "TEST") == original
    operation["value"]["instruction_variant"] = "pulse"
    assert not verified_effects(owner, "FX3U", "TEST")
    table["value"]["instruction_variant"] = "pulse"
    assert verified_effects(owner, "FX3U", "TEST") == original


def test_relation_intersection_separates_device_identity_from_state():
    from plc.instruction_relations import fact_context_intersection

    on = {"conditions": [_state("M8023", True)]}
    assert fact_context_intersection(on, {"conditions": [_state("m8023", False)]}) is None
    assert fact_context_intersection(on, {"conditions": [_state("M8023", 1)]}) is None
    assert fact_context_intersection(on, on) == ({}, on["conditions"])
    assert fact_context_intersection(on, {"conditions": [_state("M8024", False)]}) == (
        {}, [_state("M8023", True), _state("M8024", False)])
    assert fact_context_intersection({"conditions": [_state("M8023", False), _state("M8023", True)]}, {}) is None


def test_relation_intersection_also_recognizes_literal_on_off_selectors():
    from plc.instruction_relations import fact_context_intersection

    off = {"conditions": [{"type": "device_state", "device": "M8161", "state": "OFF"}]}
    on = {"conditions": [{"type": "device_state", "device": "m8161", "state": "ON"}]}
    assert fact_context_intersection(off, on) is None
    assert fact_context_intersection(off, {"conditions": [_state("M8161", True)]}) is None
    assert fact_context_intersection(off, {"conditions": [_state("M8161", False)]})
    assert fact_context_intersection(on, {"conditions": [_state("M8023", False)]})


def test_distinct_device_classes_cannot_share_one_operand():
    from plc.instruction_relations import fact_context_intersection

    def device(name, *classes):
        return {"conditions": [{"operand": name, "device_kind": list(classes)}]}

    timer = device("d", "T", "ST")
    assert fact_context_intersection(timer, device("D", "C", "LC")) is None
    assert fact_context_intersection(timer, device("d", "ST"))
    assert fact_context_intersection(timer, device("s", "C"))
    assert fact_context_intersection(
        {"conditions": [*timer["conditions"], *device("d", "ST", "C")["conditions"]]},
        device("d", "C", "T")) is None


def test_effect_index_joins_roles_and_triggers_with_their_own_mode():
    owner = _owner()
    operation, table, execution = owner["facts"]
    for fact in owner["facts"]:
        fact["conditions"] = [_state("M10", False)]
    other = _table("input", "output", bits=32)
    other["conditions"] = [_state("M10", True)]
    owner["facts"].extend([other, _fact("execution.form", {"form": "pulse"},
                                       conditions=[_state("M10", True)])])
    assert verified_effects(owner, "FX3U", "COPY") == (Effect("COPY", "move", 16, "IO", "level", "", "binary"),)
    operation["conditions"].append(_state("M10", True))
    assert not verified_effects(owner, "FX3U", "COPY")


def test_effect_index_respects_variant_and_required_operands():
    owner = _owner()
    operation, table, _ = owner["facts"]
    table["value"]["instruction_variant"] = "data"
    operation["value"]["instruction_variant"] = "step"
    assert not verified_effects(owner, "FX3U", "COPY")
    operation["value"]["instruction_variant"] = "data"
    for p, name in zip(table["value"]["operands"], ("s", "d")):
        p["name"] = name
    operation["conditions"] = [{"kind": "operand_form", "required_operands": ["s1", "s2", "d"]}]
    assert not verified_effects(owner, "FX3U", "COPY")
    operation["conditions"][0]["required_operands"] = ["S", "D"]
    assert verified_effects(owner, "FX3U", "COPY")


def test_verified_effects_need_scoped_native_ordered_tables():
    owner = _owner()
    expected = (Effect("COPY", "move", 16, "IO", "level", "", "binary"),)
    assert verified_effects(owner, "FX3U", "COPY") == expected
    assert not verified_effects(owner, "FX5U", "COPY")
    assert not verified_effects(owner, "FX3U", "OTHER")
    assert not verified_effects({**owner, "call_available": False}, "FX3U", "COPY")
    for invalid in ({"scope": {"languages": ["st"]}}, {"scope": {"models": ["FX5U"]}},
                    {"scope": {"forms": ["OTHER"]}}, {"status": "declared_unverified"},
                    {"verification": "unchecked"}, {"sources": []},
                    {"conditions": [{"context": "project_mode", "equals": "structured"}]}):
        for position in (0, 1):
            bad = _owner()
            bad["facts"][position].update(invalid)
            assert not verified_effects(bad, "FX3U", "COPY")
    owner["facts"].append(_table("input", "output", bits=0))
    assert verified_effects(owner, "FX3U", "COPY") == expected
    for table in (_table("input"), _table("output", "input"), _table("input", "output", "input")):
        assert not verified_effects({"facts": [owner["facts"][0], table]}, "FX3U", "COPY")


@pytest.mark.parametrize("operation,role,names,ports,basis", [
    ("comparison", "compare", ("S1", "S2", "D"), "IIO", "native_compare_diagram"),
    ("interval_comparison", "zone_compare", ("S1", "S2", "S3", "D"), "IIIO", "native_compare_diagram"),
    ("addition", "addition", ("S1", "S2", "D"), "IIO", "native_instruction_diagram"),
    ("subtraction", "subtraction", ("S", "D"), "IB", "native_instruction_diagram"),
    ("transfer", "move", ("S", "D"), "IO", "native_instruction_diagram"),
])
def test_recall_joins_diagrams_only_to_their_native_operand_order(operation, role, names, ports, basis):
    table = _table(*[dict(I="input", O="output", B="in_out")[p] for p in ports], bits=32)
    operands = table["value"]["operands"]
    for p, name in zip(operands, names):
        p.update(name=name.lower(), value_type={"kind": "real", "bits": 32})
    reads = list(names[:len(ports.rstrip("O"))])
    writes = ["D"]
    if basis == "native_compare_diagram":
        reads = [{"operand": symbol, "words": 2} for symbol in reads]
        writes = [{"operand": "D", "unit": "bit", "count": 3}]
    relation = _fact("effects.documented_processing", dict(
        operation=operation, basis=basis, reads=reads, writes=writes, operand_bits=32))
    owner = {"facts": [table, relation]}
    assert verified_effects(owner, "Q03UDV", "TEST") == (Effect("TEST", role, 32, ports, "", "", "real"),)
    relation["value"]["operand_bits"] = 16
    assert not verified_effects(owner, "Q03UDV", "TEST")
    relation["value"]["operand_bits"] = 32
    operands[0]["name"] = "OTHER"
    assert not verified_effects(owner, "Q03UDV", "TEST")
    operands[0]["name"] = names[0]
    relation["value"]["basis"] = "other"
    assert not verified_effects(owner, "Q03UDV", "TEST")


def test_simple_word_shift_beats_an_equal_width_register_chain():
    from knowledge.operation_recall import _rank
    from knowledge.query_vocabulary import ProcessIntent

    word = Effect("SFL", "shift", 16, "BI", "level", "left", "binary")
    chain = Effect("WSFL", "range_shift", 16, "IBII", "level", "left", "binary")
    intent = ProcessIntent("shift", direction="left")
    assert _rank(word, intent, "FX3U") > _rank(chain, intent, "FX3U")
    assert _rank(word, ProcessIntent("range_shift"), "FX3U") is None


def test_related_shift_in_first_batch_does_not_hide_the_scalar_form(monkeypatch):
    from knowledge import operation_recall as recall
    from knowledge.query_vocabulary import ProcessIntent

    hints = ["WSFL"] + [f"unused{i}" for i in range(11)] + ["SFL"]
    monkeypatch.setattr(recall, "_lexical_hints", lambda *args: hints)
    data = {
        "SFL": Effect("SFL", "shift", 16, "BI", "level", "left", "binary"),
        "WSFL": Effect("WSFL", "range_shift", 16, "IBII", "level", "left", "binary"),
    }
    monkeypatch.setattr(recall, "_profiles", lambda rows, members:
                        [data[r["instruction_opcode"]] for r in rows])
    request = SimpleNamespace(needs={"left": ProcessIntent("shift", direction="left")},
                              model="FX3U", members=("FX3U",), index={}, excluded=set(),
                              lanes={}, satisfied=set())

    def lookup(names):
        return [{"instruction_opcode": name} for name in names if name in data]

    records = recall.OperationRecall.recall(request, "left", [], lookup)
    assert [r["instruction_opcode"] for r in records] == ["SFL", "WSFL"]


def test_region_and_expression_evidence_describe_distinct_operations():
    operation = _fact("effects.range_shift", {"relation": {"direction": "right"}})
    table = _table("input", "in_out", "input", "input")
    pulse = _fact("execution.trigger", {"trigger": "execution_condition_rising_edge"})
    assert verified_effects({"facts": [operation, table, pulse]}, "FX5U", "TEST") == (
        Effect("TEST", "range_shift", 16, "IBII", "pulse", "right", "binary"),)
    expr = {"op": "sub", "args": [{"op": "parameter"}, {"op": "constant", "value": 1}]}
    facts = [_fact("effects.expression_write", {"outputs": [{"expression": expr}]}), _table("in_out", bits=32)]
    assert verified_effects({"facts": facts}, "Q03UDV", "TEST")[0].role == "decrement"
    expr["args"][1]["value"] = 2
    assert not verified_effects({"facts": facts}, "Q03UDV", "TEST")


def test_index_is_bounded_versioned_read_only_and_optional(tmp_path, monkeypatch):
    from knowledge import effect_index as idx, mode
    from plc import instructions
    from scripts import build_instruction_effect_index as builder

    signature = ("bundle", "original")
    side = tmp_path / "ops.sqlite"
    monkeypatch.setenv("GXW2_INSTRUCTION_EFFECT_INDEX", str(side))
    monkeypatch.setattr(mode, "is_references_only", lambda: False)
    registry = SimpleNamespace(selected_owner_database_path=lambda: tmp_path / "never_read.sqlite",
                               selected_owner_signature=lambda: signature)
    monkeypatch.setattr(instructions, "DEFAULT_INSTRUCTION_REGISTRY", registry)
    assert idx.indexed_effects("FX3U", {"move"}) == {} and not side.exists()
    with closing(sqlite3.connect(":memory:")) as source, closing(sqlite3.connect(side)) as index:
        source.execute("CREATE TABLE runtime_owner_index(vendor,target_model,opcode,owner)")
        count = idx.MAX_ROWS + 3
        source.executemany("INSERT INTO runtime_owner_index VALUES ('mitsubishi','FX3U',?,?)",
                           [(f"OP{i}", f"OP{i}") for i in range(count)])
        monkeypatch.setattr(builder, "hydrate_owner_packet", lambda db, key: {"value": _owner(key)})
        assert builder._write(source, index, signature, ("FX3U",)) == (count, count)
    before = side.read_bytes()
    found = idx.indexed_effects("FX3U", {"move", "compare"})
    assert set(found) == {"move"} and len(found["move"]) == idx.MAX_ROWS
    assert not idx.indexed_effects("FX3U/FX3UC", {"move"})
    assert side.read_bytes() == before and not (tmp_path / "never_read.sqlite").exists()
    assert idx._lookup.cache_info().maxsize == 128
    signature = ("bundle", "replacement")
    assert not idx.indexed_effects("FX3U", {"move"})
    signature = ("bundle", "original")
    monkeypatch.setattr(idx, "MAX_BYTES", len(before) - 1)
    assert not idx.indexed_effects("FX3U", {"move"})
    side.write_bytes(b"broken")
    assert not idx.indexed_effects("FX3U", {"move"})


def test_ql_addition_index_keeps_the_last_pulsed_double_precision_alternative(tmp_path):
    from knowledge.effect_index import FORMAT, _lookup

    side = tmp_path / "ql.sqlite"
    with closing(sqlite3.connect(side)) as db:
        db.execute("CREATE TABLE publication(format, bundle, source)")
        db.execute("INSERT INTO publication VALUES (?, 'revision', 'source')", (FORMAT,))
        db.execute("CREATE TABLE effects(member, role, opcode, bits, ports, trigger, direction, encoding)")
        for prefix, bits, encoding in (("", 16, "binary"), ("D", 32, "binary"), ("B", 16, "bcd"),
                                       ("DB", 32, "bcd"), ("E", 32, "real"), ("ED", 64, "real")):
            for ports in (("BI", "IB", "IIO") if prefix == "D" else ("IB", "IIO")):
                for suffix, trigger in (("+", "level"), ("+P", "pulse")):
                    db.execute("INSERT INTO effects VALUES ('L02','addition',?,?,?,?,'',?)",
                               (prefix + suffix, bits, ports, trigger, encoding))
        db.commit()
    # Historical D+ had two conflicting 2-operand descriptions. Both fit
    # under the lookup bound until the owner itself can be corrected.
    rows = _lookup(side, (1,), ("revision", "source"), "L02", "addition")
    assert len(rows) == 26
    assert {e.ports for e in rows if e.opcode == "ED+P"} == {"IB", "IIO"}


def test_pooled_owner_queries_seek_bindings_before_entity_and_fts_limits(monkeypatch):
    from knowledge import core, scope
    from knowledge.exact_search_storage import create_search_pool, insert_chunk
    from knowledge.runtime_fact_publication import _SCHEMA_SQL
    from knowledge.fact_corpus import PUBLICATION_STATUS

    def unexpected_partition(*args, **kwargs):
        raise AssertionError("A pooled owner lookup must not enumerate binding partitions")

    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript(_SCHEMA_SQL)
        create_search_pool(db)
        db.execute("INSERT INTO meta VALUES ('owner_store_serialization', 'instruction-owner-store-v1')")
        # Distractors exceed both per-term and FTS limits, including wrong
        # language and publication state on the right CPU.
        for i in range(83):
            model = "FX3U" if i < 80 else "FX5U"
            kind = "language" if i == 80 else "instruction"
            status = "unreviewed" if i == 81 else PUBLICATION_STATUS
            insert_chunk(db, (f"row{i:03d}", "transfer", "{}", '["' + model + '"]',
                              "COPY", kind, "authored_fact", status), rowid=i + 1)
            db.execute("INSERT INTO entity_index VALUES ('COPY', ?)", (f"row{i:03d}",))
            db.execute("INSERT INTO chunks_fts(rowid,text) VALUES (?, 'transfer')", (i + 1,))
        schema = core._schema(db)
        monkeypatch.setattr(scope, "source_subquery", unexpected_partition)
        options = dict(plc_model="FX5U", task_type="generate", source_lanes=("fact",),
                       exclude_structured_kinds=("language",))
        hits = core._entity_references(db, schema, ["copy", "UNKNOWN"], **options)
        assert [r[1] for r in hits] == ["row082"]
        refs = core._fts_references(db, schema, "transfer", 1, **options)
        assert [r[1] for r in refs] == [83]
        assert not core._fts_references(db, schema, "transfer", 1, exclude_chunk_types=("instruction",), **options)
        options["source_lanes"] = ("example",)
        assert not core._entity_references(db, schema, ["COPY"], **options)


def test_missing_signatures_do_not_materialize_unrelated_owners(monkeypatch):
    from application.capability_context import _call_contract_units
    from plc import instructions

    def resolve(name, *, cpu):
        assert cpu == "Q03UDV" and name in {"UNKNOWN", "ALIAS"}
        if name == "ALIAS":
            return SimpleNamespace(opcode="CANONICAL", spec=SimpleNamespace(st_call={"name": name}))

    registry = SimpleNamespace(resolve_st_call=resolve, describe_call=lambda op, cpu:
                               {"opcode": op, "target_model": cpu} if op == "CANONICAL" else {})
    monkeypatch.setattr(instructions, "DEFAULT_INSTRUCTION_REGISTRY", registry)
    calls = _call_contract_units([{"instruction_opcode": "UNKNOWN"}], plc_model="Q03UDV",
                                 explicit=[{"opcode": "ALIAS"}])
    assert [row[0] for row in calls] == ["call-contract:Q03UDV:CANONICAL"]


@pytest.fixture
def scoped_recall():
    from knowledge.mode import is_references_only
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    if is_references_only() or not registry.has_selected_owner_store:
        pytest.skip("Requires an installed instruction owner publication")
    from knowledge.retriever import discover_capabilities
    from knowledge.structured_facts import structured_fact_targets

    def recall(text, cpu="FX3U", *, analysis=False):
        targets = structured_fact_targets(text, plc_model=cpu, language="ladder")
        return discover_capabilities(text, plc_model=cpu, for_analysis=analysis,
                                     explicit_targets=literal_targets(targets, text)["instructions"])
    return recall


def _names(result):
    return [c["name"] for c in result["candidates"] if c["kind"] == "instruction"]


@pytest.mark.parametrize("cpu,language,stage,text,expected", [
    ("FX3U", "ladder", "analysis", "双轴相对定位 X0 Y0 Y4 X1 Y1 Y5", ["RELATIVE_POSITIONING"]),
    ("FX3U", "ladder", "generate", "双轴相对定位 X0 Y0 Y4 X1 Y1 Y5", ["RELATIVE_POSITIONING"]),
    ("FX3UC", "ladder", "generate", "双轴相对定位 X0 Y0 Y4 X1 Y1 Y5", ["RELATIVE_POSITIONING"]),
    ("FX3U", "ladder", "edit", "改为 dual-axis relative positioning x10 y12 y16 x11 y13 y17",
     ["RELATIVE_POSITIONING"]),
    ("FX5U", "ladder", "generate", "双轴绝对定位，完成后再启动其他设备", ["ABSOLUTE_POSITIONING"]),
    ("FX3U", "st", "edit", "先回原点再做相对定位，两轴都到位后继续",
     ["RELATIVE_POSITIONING", "ZERO_RETURN", "WAIT_ALL_DONE"]),
])
def test_motion_query_is_shared_by_analysis_generation_and_edit(cpu, language, stage, text, expected):
    from application.generation_context import _build_knowledge_context
    from knowledge.evidence import KnowledgeQuery
    from knowledge.fact_queries import positioning_targets
    from knowledge.mode import is_references_only
    from knowledge.structured_facts import structured_fact_targets
    from shared.model_context import technical_knowledge_coverage

    planned = positioning_targets(text, plc_model=cpu, language=language)
    assert [t["target"] for t in planned] == expected
    assert structured_fact_targets(text, plc_model=cpu, language=language)["positioning"] == planned
    assert [q["positioning_target"] for q in functional_queries(text) if q.get("positioning_target")] == expected
    # The compiled packet can include implementation options and examples.
    query = KnowledgeQuery("DVIT\n" + text, precompiled=True, metadata={
        "target_mode": language, "capability_requirement": text,
    })
    context = _build_knowledge_context(query, plc_model=cpu, task_type=stage)
    manifest = context.manifest
    assert "failure" not in manifest
    report = manifest["motion_retrieval"]
    assert report["targets"] == expected
    assert technical_knowledge_coverage(context)["motion_retrieval"]["targets"] == expected
    assert report["read_pages"] == []
    assert any(expected[0].lower() in ref["motion_topics"] for ref in report["manual_locations"])
    # A homing owner's resource-conflict rule may refer to the interrupt
    # instruction. That mention cannot become a retrieved call or chapter.
    assert "DVIT" not in str(report)
    assert not any(r.get("instruction_opcode") in {"DVIT", "DDVIT"} for r in manifest["records"])
    if is_references_only():
        assert not report["verified_rules"] and not manifest["records"]
        assert {"target": expected[0], "reason": "manual_not_read"} in report["unresolved"]
        return
    assert manifest["structured_facts"]["targets"]["positioning"] == planned
    assert not manifest["structured_facts"]["targets"]["instructions"]
    assert {r["target"] for r in report["verified_rules"]} == set(expected) - {"WAIT_ALL_DONE"}
    assert all(r["source_refs"] and r["opcode"] for r in report["verified_rules"])
    assert all(r["target"] not in {s["target"] for s in report["verified_rules"]} for r in report["unresolved"])
    discovery = manifest["capability_discovery"]
    assert discovery["candidates"] and all("explicit" not in c["functions"] for c in discovery["candidates"])
    assert all(c["_origin"] == "candidate" for c in discovery["candidates"])
    if "WAIT_ALL_DONE" in expected:
        assert any(item["target"] == "WAIT_ALL_DONE" for item in report["unresolved"])


def test_english_axis_move_is_not_a_move_instruction():
    from knowledge.analysis_router import instruction_reference_text
    from knowledge.structured_facts import structured_fact_targets
    for suffix in ("", " X0 Y0 Y4 X1 Y1 Y5"):
        plan = structured_fact_targets("sequential two-axis move" + suffix, plc_model="FX3U", language="ladder")
        assert not plan["instructions"]
        assert plan["positioning"][0]["qualifiers"]["sequential"]
    assert "MOVE D0 D2" in instruction_reference_text("sequential two-axis move, then MOVE D0 D2")
    combined = structured_fact_targets("sequential two-axis move, then MOV D0 D2", plc_model="FX3U")
    assert "MOV" in {r["opcode"] for r in combined["instructions"]}


@pytest.mark.parametrize("text", [
    "A轴和B轴相对定位", "Axis A and axis B, relative positioning",
    "Dual-axis relative positioning x0 y0 and x1 y1",
    "DUAL-AXIS RELATIVE POSITIONING X0 AND X1 CONTROL Y0 AND Y1",
])
def test_motion_labels_and_wiring_lists_do_not_name_instructions(text):
    from knowledge.manual_locator import locate_manuals
    from knowledge.query_vocabulary import exact_instruction_targets
    from knowledge.structured_facts import structured_fact_targets
    plan = structured_fact_targets(text, plc_model="FX3U", language="ladder")
    assert not exact_instruction_targets(plan)["instructions"]
    result = locate_manuals(text, plc_model="FX3U", language="ladder", top_k=1)
    assert "relative_positioning" in result["references"][0]["motion_topics"]


def test_motion_lookup_keeps_real_calls_and_final_punctuation():
    from knowledge.fact_queries import scoped_fact_targets
    from knowledge.structured_facts import structured_fact_targets
    for text, expected in [("Dual-axis relative positioning with DRVI. No interrupt input.", {"DRVI"}),
                           ("双轴定位，LD X0 AND X1", {"LD", "AND"})]:
        plan = structured_fact_targets(text, plc_model="FX3U", language="ladder")
        targets = scoped_fact_targets(text, plan, plc_model="FX3U", language="ladder")
        assert set(targets["_instruction_origins"]) == expected
        assert all(origin == "named" for origin in targets["_instruction_origins"].values())


@pytest.mark.parametrize("edit", ["不需要定位控制", "no servo or positioning"])
def test_withdrawing_motion_in_an_edit_does_not_restore_the_previous_instruction(edit):
    from application.generation_context import _build_knowledge_context
    from knowledge.analysis_router import route_analysis_request
    spec = {"summary": "双轴相对定位", "selected_approach": {
        "name": "相对定位", "generation_guide": "用 DRVI 实现相对定位",
        "instruction_choices": [{"opcode": "DRVI", "role": "定位"}]}}
    route = route_analysis_request(edit, confirmed_context=spec)
    assert not route.motion.active and "DRVI" not in route.query_text
    result = _build_knowledge_context(edit, task_type="edit", plc_model="FX3U", confirmed_context=spec)
    manifest = result.manifest
    assert "motion_retrieval" not in manifest
    assert not any(r.get("instruction_opcode") == "DRVI" for r in manifest["records"])
    assert not manifest.get("capability_discovery", {}).get("candidates")


def test_motion_wiring_contract_and_qualifiers_remain_separate():
    from knowledge.evidence import KnowledgeQuery
    from knowledge.fact_queries import positioning_targets, scoped_fact_targets
    profile = {"output_type": "transistor"}
    q = KnowledgeQuery("FX3U-2HSY-ADP direction output fixed pair", metadata={"hardware_context": profile})
    assert positioning_targets(q, plc_model="FX3U", language="ladder") == [
        {"target": "DIRECTION_OUTPUT_ASSIGNMENT", "plc_model": "FX3U",
         "products": ["FX3U-2HSY-ADP"], "hardware_context": profile}]
    mixed = positioning_targets("双轴相对定位，Y0 的方向输出要固定配对吗？", plc_model="FX3U")
    assert {t["target"] for t in mixed} == {"DIRECTION_OUTPUT_ASSIGNMENT", "RELATIVE_POSITIONING"}
    assert next(t for t in mixed if t["target"] == "RELATIVE_POSITIONING")["qualifiers"]["multiple_axes"]
    mixed = positioning_targets("双轴定位，Y0 的方向输出必须固定配对吗？", plc_model="FX3U")
    assert {t["target"] for t in mixed} == {"DIRECTION_OUTPUT_ASSIGNMENT", "POSITIONING"}
    assert not positioning_targets("DRVI direction signal ON/OFF timing", plc_model="FX3U")
    assert positioning_targets("双轴相对定位", plc_model="FX3U")[0]["language"] == "ladder"
    assert positioning_targets("ST 双轴相对定位", plc_model="FX3U")[0]["language"] == "st"
    assert positioning_targets("SFC 双轴相对定位", plc_model="FX3U")[0]["language"] == "sfc"
    text = "Y0 pulse output: must direction output be fixed to Y4?"
    plan = {"positioning": positioning_targets(text, plc_model="FX3U", confirmed_spec={"hardware_context": profile})}
    assert scoped_fact_targets(text, plan, plc_model="FX3U")["positioning"] == plan["positioning"]


def test_process_search_keeps_confirmed_calls_separate_from_user_literals():
    from application.generation_context import _build_knowledge_context
    from knowledge.mode import is_references_only
    spec = {"selected_approach": {"generation_contract": {"required_opcodes": ["BMOV"]}}}
    context = _build_knowledge_context("双轴相对定位", plc_model="FX3U", confirmed_context=spec)
    manifest = context.manifest
    assert manifest["motion_retrieval"]["targets"] == ["RELATIVE_POSITIONING"]
    assert not manifest["motion_retrieval"]["intent"]["literals"]
    if is_references_only():
        assert any("BMOV" in row["matched_targets"] for row in manifest["manual_references"])
    else:
        assert any(row.get("instruction_opcode") == "BMOV" and row["_origin"] == "selected"
                   for row in manifest["records"])
        assert all("explicit" not in row["functions"] for row in manifest["capability_discovery"]["candidates"])


def test_motion_fact_gap_uses_the_requested_cpu_and_reports_missing_chapters():
    from types import SimpleNamespace
    from agent_runtime.manual_tools import _search_plc_manual
    from agent_runtime.tool_errors import ToolPreconditionError
    from knowledge.manual_locator import official_manual
    from knowledge.scope import scope_matches
    model = "R04CPU"
    context = SimpleNamespace(plc_model=model, project={}, project_id=None, version=None,
                              manual_fact_gap={"status": "no_facts_for_model", "missing_members": [model]})
    result = _search_plc_manual(context, {"query": "双轴相对定位 X0 Y0 Y4 X1 Y1 Y5", "language": "ladder"})
    assert result["mode"] == "references_only" and result["references"]
    assert all(scope_matches(official_manual(r["manual_id"])["plc_models"], model) for r in result["references"])
    with pytest.raises(ToolPreconditionError) as error:
        _search_plc_manual(context, {"query": "双轴相对定位", "language": "ladder"})
    assert error.value.code == "KNOWLEDGE_UNAVAILABLE"
    for report in (result["motion_retrieval"], error.value.details["motion_retrieval"]):
        assert {"target": "RELATIVE_POSITIONING", "reason": "no_matching_chapter"} in report["unresolved"]
        assert not report["verified_rules"] and not report["read_pages"]


@pytest.mark.parametrize("origin", ["advisory", "candidate"])
def test_motion_advisory_identity_never_becomes_an_explicit_requirement(origin):
    from application.generation_context import _build_knowledge_context
    from knowledge.evidence import KnowledgeQuery
    from knowledge.query_vocabulary import exact_instruction_targets
    text = "双轴相对定位，路径必须是直线"
    supplied = {"instructions": [{"opcode": "DVIT"}, {"opcode": "DRVI", "_origin": origin}],
                "_instruction_origins": {"DVIT": origin}}
    assert not exact_instruction_targets(supplied)["instructions"]
    query = KnowledgeQuery("DRVI DVIT", precompiled=True, metadata={
        "target_mode": "ladder", "capability_requirement": text, "structured_fact_targets": supplied})
    context = _build_knowledge_context(query, plc_model="FX3U", task_type="generate")
    report = context.manifest["motion_retrieval"]
    assert not context.manifest.get("structured_facts", {}).get("targets", {}).get("instructions")
    assert not any(r["target"] == "PATH_INTERPOLATION" for r in report["verified_rules"])
    assert any(r["target"] == "PATH_INTERPOLATION" for r in report["unresolved"])
    assert "DVIT" not in str(report)
    candidates = context.manifest.get("capability_discovery", {}).get("candidates", [])
    assert not any("explicit" in c["functions"] or "path_interpolation" in c["functions"] for c in candidates)
    assert len(supplied["instructions"]) == 2


def test_direct_python_motion_lookup_keeps_compiled_examples_out_of_exact_targets():
    from knowledge.evidence import KnowledgeQuery
    from knowledge.retriever import build_knowledge_context, retrieve_fact_aware_knowledge
    from knowledge.structured_facts import structured_fact_targets
    text = "双轴相对定位 X0 Y0 Y4 X1 Y1 Y5"
    query = KnowledgeQuery("DVIT", precompiled=True,
                           metadata={"capability_requirement": text, "target_mode": "ladder"})
    plan = structured_fact_targets(query, plc_model="FX3U")
    assert "DVIT" not in plan["_instruction_origins"]
    rows = retrieve_fact_aware_knowledge(query, plc_model="FX3U", language="ladder")
    assert all(r.get("instruction_opcode") != "DVIT" for r in rows)
    context = build_knowledge_context(query, plc_model="FX3U", language="ladder")
    report = context.manifest["motion_retrieval"]
    assert report["targets"] == ["RELATIVE_POSITIONING"]
    assert "DVIT" not in str(report)
    assert not context.manifest.get("structured_facts", {}).get("targets", {}).get("instructions")


def test_direct_and_application_motion_lookup_respect_withdrawal_in_a_legacy_plan():
    from application.generation_context import _build_knowledge_context
    from knowledge.evidence import KnowledgeQuery
    from knowledge.fact_queries import positioning_targets
    from knowledge.mode import is_references_only
    from knowledge.retriever import build_knowledge_context
    old = {"instructions": [{"opcode": "DRVI"}, {"opcode": "MOV"}],
           "_instruction_origins": {"DRVI": "selected", "MOV": "named"},
           "positioning": positioning_targets("双轴相对定位", plc_model="FX3U")}
    query = KnowledgeQuery("DRVI MOV", precompiled=True, metadata={
        "capability_requirement": "不要定位控制，改为 MOV D0 D1", "target_mode": "ladder",
        "structured_fact_targets": old})
    for build in (build_knowledge_context, _build_knowledge_context):
        context = build(query, task_type="generate", plc_model="FX3U")
        manifest = context.manifest
        assert "failure" not in manifest and "motion_retrieval" not in manifest
        if is_references_only():
            assert any("MOV" in ref["matched_targets"] for ref in manifest["manual_references"])
        else:
            assert {r["opcode"] for r in manifest["structured_facts"]["targets"]["instructions"]} == {"MOV"}
            assert not any(row.get("instruction_opcode") == "DRVI" for row in manifest["records"])
    assert query.metadata["structured_fact_targets"] == old


def test_motion_selected_call_and_named_call_are_distinct(scoped_recall):
    from application.capability_context import augment_generation_knowledge
    from knowledge.fact_queries import positioning_targets
    from knowledge.retriever import discover_capabilities
    from knowledge.structured_facts import resolve_positioning_records, structured_fact_targets
    for text, expected in (("两轴相对定位", "selected"), ("两轴相对定位，用 drvi", "explicit")):
        spec = {"selected_approach": {"instruction_choices": [{"opcode": "DRVI", "role": "相对定位"}]}}
        manifest = augment_generation_knowledge(text, plc_model="FX3U", confirmed_spec=spec).manifest
        candidate = next(c for c in manifest["capability_discovery"]["candidates"] if c["name"] == "DRVI")
        assert set(candidate["functions"]) & {"selected", "explicit"} == {expected}
    plan = structured_fact_targets("双轴相对定位", plc_model="FX3U", language="ladder")
    rows = resolve_positioning_records(positioning_targets("双轴相对定位", plc_model="FX3U"), plc_model="FX3U")
    assert rows and all(r.get("_origin") == "candidate" for r in rows)
    discovery = discover_capabilities("双轴相对定位", plc_model="FX3U", explicit_targets=plan["instructions"])
    assert discovery["candidates"] and all("explicit" not in c["functions"] for c in discovery["candidates"])
    plan = structured_fact_targets("两轴相对定位，不用 DRVI", plc_model="FX3U", language="ladder")
    rows = resolve_positioning_records(plan["positioning"], plc_model="FX3U")
    assert all(row.get("instruction_opcode") not in {"DRVI", "DVIT"} for row in rows)
    assert not resolve_positioning_records(plan["positioning"], plc_model="FX5U")
    assert not resolve_positioning_records(plan["positioning"], plc_model="FX3U", language="st")
    assert "DRVI" not in _names(scoped_recall("双轴相对定位，不用 DRVI"))
    assert "DRVI" not in _names(scoped_recall("双轴定位，不要相对定位"))
    assert "DRVA" not in _names(scoped_recall("双轴定位，不要绝对定位"))


def test_motion_coverage_never_uses_a_heading_or_unverified_owner_as_a_rule():
    import json
    from knowledge.motion_evidence import instruction_rules
    goals = [{"target": "RELATIVE_POSITIONING"}]
    fact = {"dimension": "effects.documented_operation", "status": "source_verified",
            "selection_applicability": "applicable", "verification": "source_checked",
            "scope": {"forms": ["EXAMPLE"], "models": ["FX3U"], "languages": ["ladder"]},
            "value": {"operation": "positioning", "reference": "relative"},
            "sources": [{"manual_id": "test", "revision": "A", "pdf_pages": [42]}]}

    def rules(cpu="FX3U", **changes):
        packet = {"kind": "instruction", "content_origin": "authored_fact",
                  "value": {"opcode": "EXAMPLE", "facts": [{**fact, **changes}]}}
        row = {"instruction_opcode": "EXAMPLE", "section": "Relative positioning", "text": json.dumps(packet)}
        return instruction_rules(row, goals, plc_model=cpu, language="ladder")

    assert rules()[0]["opcode"] == "EXAMPLE"
    assert not rules(status="declared_unverified") and not rules(verification="not_checked")
    assert not rules(selection_applicability="unverified") and not rules(sources=[])
    assert not rules(scope={**fact["scope"], "languages": ["st"]})
    assert not rules(scope={**fact["scope"], "models": ["FX5U"]})
    assert not rules(cpu="FX3U/FX3UC")
    assert not rules(value={"operation": "interrupt_positioning", "reference": "relative"})
    assert not rules(value={"operation": "positioning", "reference": "absolute"})
    goals = [{"target": "POSITIONING", "qualifiers": {"excluded_actions": ["relative_positioning"]}}]
    assert not rules()
    assert rules(value={"operation": "positioning", "reference": "absolute"})
    goals = [{"target": "PATH_INTERPOLATION", "qualifiers": {"path": "linear"}}]
    assert not rules(value={"operation": "path_interpolation"})
    assert not rules(value={"operation": "path_interpolation", "path": "circular"})
    assert rules(value={"operation": "path_interpolation", "path": "linear"})


@pytest.mark.parametrize("first, second, keys, names", [
    ("16 位传送", "32 位双字传送", ("move:16", "move:32"), ("MOV", "DMOV")),
    ("左移", "右移", ("shift:left", "shift:right"), ("SFL", "SFR")),
])
def test_repeated_process_intents_get_separate_forms(scoped_recall, first, second, keys, names):
    from application.capability_context import augment_generation_knowledge
    from shared.model_context import technical_context_units
    for parts, order in (((first, second), keys), ((second, first), keys[::-1])):
        text = " + ".join(parts)
        assert tuple(process_intents(text)) == order
        assert [row["function"] for row in functional_queries(text)] == list(order)
        result = scoped_recall(text)
        matches = {c["name"]: c["functions"] for c in result["candidates"] if c["kind"] == "instruction"}
        for name, key in zip(names, keys):
            assert matches[name] == [key]
        units = technical_context_units(augment_generation_knowledge(text, plc_model="FX3U"))
        delivered = {op for unit in units if unit.get("kind") == "instruction"
                     for op in unit.get("targets", [unit["target"]])}
        assert set(names) <= delivered
    assert len(process_intents(first + " + " + first)) == 1


def test_fx3_counter_exact_generation_delivers_width_and_direction(scoped_recall):
    from application.generation_context import _build_knowledge_context
    from knowledge.capability_discovery import process_behavior_preferences
    from knowledge.fact_dependencies import related_device_facts
    from knowledge.structured_facts import authored_packet, resolve_device_records
    from shared.model_context import technical_context_units
    assert process_behavior_preferences("可逆计数")["counter"] == {"counter:up_down"}
    for cpu in ("FX3U", "FX3U/FX3UC"):
        context = _build_knowledge_context("使用 C200 可逆计数", plc_model=cpu)
        for term in ("word_value_regions", "minimum_operand_bits", "32", "M8200", "counter_direction_control",
                     "down_counting", "up_counting"):
            assert term in context
        assert "M8234" not in context
        values = [row["value"] for row in technical_context_units(context)
                  if row.get("kind") == "device_family" and row.get("target") == "C"]
        assert any(value.get("address") == "C200" and any(region.get("minimum_operand_bits") == 32
                   for region in value.get("word_value_regions", [])) for value in values)
        assert all(value.get("bits") != 16 and (value.get("first"), value.get("last")) != (0, 99)
                   for value in values)
    generic = _build_knowledge_context("可逆计数", plc_model="FX3U")
    assert "counter_direction_control" in generic and "minimum_operand_bits" in generic
    assert all(unit["value"].get("bits") != 16 for unit in technical_context_units(generic)
               if unit.get("kind") == "device_family" and unit.get("target") == "C")
    for number in (200, 234, 235, 245, 246, 255):
        rows = resolve_device_records([f"C{number}"], plc_model="FX3U", task_type="generate")
        values = [authored_packet(row)["value"] for row in rows]
        assert any(region["minimum_operand_bits"] == region["bits"] == 32
                   for value in values for region in value.get("word_value_regions", [])
                   if region.get("minimum_operand_bits") == 32)
        packets = [authored_packet(row) for row in related_device_facts(rows, plc_model="FX3U")]
        assert [p["target"] for p in packets if p["kind"] == "device"] == [f"M{8000 + number}"]


def test_no_arity_hint_does_not_authorize_an_ambiguous_or_oversized_form(monkeypatch):
    from application.compact_bindings import CompactBindings

    bindings = CompactBindings("FX3U")
    generic = SimpleNamespace(data_type="any", word_count=1)
    spec = SimpleNamespace(native_operand_order=(), operands=(generic,), native_overloads=(),
                           verified_fields=(), min_operands=None, max_operands=None,
                           definition_facts=(object(),), accepts_arity=lambda count: True)
    monkeypatch.setattr(bindings, "_form", lambda *args: SimpleNamespace(spec=spec))
    for names in (None, ("S", "S"), tuple(f"S{i}" for i in range(33))):
        monkeypatch.setattr(bindings, "_fact_names", lambda *args: names)
        assert bindings.instruction_forms(["COPY"]) == []
    monkeypatch.setattr(bindings, "_fact_names", lambda *args: ("S", "D"))
    assert bindings.instruction_forms(["COPY"])[0]["form_ref"] == "FX3U:COPY:2"


def test_conditional_shift_form_retains_the_same_hardware_check_as_positional_binding(scoped_recall):
    from application.compact_bindings import CompactBindingError, CompactBindings
    from shared.model_context import model_knowledge_value, model_review_view

    cpu = "Q03UDV"
    opcode = _names(scoped_recall("把历史字寄存器向右移位并补入新数据", cpu))[0]
    assert opcode == "WSFR"
    bindings = CompactBindings(cpu)
    accepted, condition = bindings.positional_binding(opcode, 4)
    assert accepted and condition["status"] == "unverified"
    form, = bindings.instruction_forms([opcode])
    assert form["applicability"] == condition
    assert [param["name"] for param in form["parameters"]] == ["S", "D", "N1", "N2"]
    minimum = condition["cpu_serial_first_five_minimum"]
    public = model_review_view(model_knowledge_value(form))
    assert public["applicability"]["cpu_serial_first_five_minimum"] == minimum
    assert public["applicability"]["cpu_serial_check_required"] is True
    for serial, status in ((minimum - 1, "failed"), (minimum, "passed")):
        checked = CompactBindings(cpu, {"hardware_profile": {"cpu_serial_first_five": serial}})
        resolved, = checked.instruction_forms([opcode])
        assert resolved["applicability"]["status"] == status
        assert "cpu_serial_check_required" not in resolved["applicability"]
        assert checked.accepts_positional(opcode, 4) == (status == "passed")
        if status == "failed":
            with pytest.raises(CompactBindingError) as error:
                checked.call({"form_ref": form["form_ref"], "parameters": []}, "output")
            assert error.value.binding_diagnostic["reason"] == "cpu_serial_below_minimum"


@pytest.mark.parametrize("cpu, text, expected", [
    ("FX3U", "32 位原位加一，上升沿触发", "DINCP"),
    ("FX3U", "上升沿时把16位数据传入D8", "MOVP"),
    ("FX3U", "不要脉冲执行，16 位原位加一", "INC"),
    ("FX3U", "把历史字寄存器向右移位并补入新数据", "WSFR"),
    ("FX3U", "位寄存器左移，目标软元件 M30，按电平执行", "SFTL"),
    ("FX3U", "将连续四字数据块复制到D200", "BMOV"),
    ("FX3U", "判断数值处于哪个区间", "ZCP"),
    ("FX3U", "不做移位，只需计数", "INC"),
    ("FX5U", "将一个双字复制到 D52，要求脉冲执行", "DMOVP"),
    ("Q03UDV", "对连续区域做同值填充，双字", "DFMOV"),
    ("Q03UDV", "32 位整数求和", "D+"),
    ("Q03UDV", "求两个整数的差", "-"),
])
def test_selected_owner_ranks_source_checked_forms(scoped_recall, cpu, text, expected):
    result = scoped_recall(text, cpu)
    assert _names(result)[0] == expected
    assert result["candidates"][0]["sources"]
    assert set(result["recall_lanes"].values()) <= {"effect_index", "scoped_lexical"}


def test_incompatible_devices_and_explicit_prohibitions_do_not_reenter(scoped_recall):
    assert not _names(scoped_recall("把字区历史记录向左移位，补入新值，禁止 WSFL"))
    assert not _names(scoped_recall("按字移位寄存器左移，目标 M64"))
    assert not _names(scoped_recall("保存一条记录，增加一个报警灯"))
    assert _names(scoped_recall("不要脉冲执行，16 位原位加一")) == ["INC"]
    assert _names(scoped_recall("32 位整数求和，电平执行")) == ["DADD"]
    assert _names(scoped_recall("先求和再原位加一，同时做区间判定"))[:3] == ["ADD", "INC", "ZCP"]


def test_comparison_retains_alternatives_while_direct_preserves_the_named_role(scoped_recall):
    assert _names(scoped_recall("用 WSFL 实现移位")) == ["WSFL"]
    assert _names(scoped_recall("用 ZCP 指令比较数值")) == ["ZCP"]
    for text, analysis in [("用 WSFL 实现移位", True), ("比较 WSFL 和其他移位方案", False)]:
        names = _names(scoped_recall(text + "，禁止 SFL 和 SFR", analysis=analysis))
        assert names[0] == "WSFL" and len(names) > 1 and not {"SFL", "SFR"} & set(names)
    assert "DMOV" in _names(scoped_recall("使用 MOV 指令", analysis=True))


def test_hints_do_not_authorize_a_different_owner_effect(scoped_recall, tmp_path, monkeypatch):
    from knowledge import operation_recall
    monkeypatch.setenv("GXW2_INSTRUCTION_EFFECT_INDEX", str(tmp_path / "missing.sqlite"))
    result = scoped_recall("把同一个值填满连续区域")
    assert result["recall_lanes"]["fill"] == "scoped_lexical"
    assert _names(result)[0] == "FMOV"
    wrong = Effect("MOV", "increment", 16, "B", "level", "", "binary")
    monkeypatch.setattr(operation_recall, "indexed_effects", lambda model, roles: {"increment": [wrong]})
    names = _names(scoped_recall("原位递增"))
    assert names[0] == "INC" and "MOV" not in names

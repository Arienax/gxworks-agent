# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Offline unit tests: routing and the actual assembled system prompt."""
import copy
import json
from types import SimpleNamespace

import pytest

from knowledge.analysis_router import route_analysis_request
from application.analysis_context import assemble_analysis_prompt, minimal_analysis_profile
from application.prompts import ANALYSIS_SYSTEM_PROMPT

SFTL_REQUEST = """FX3U，使用三路并行 SFTL，不要重新设计。
SFTL M10 M100 K128 K1
SFTL M11 M300 K128 K1
SFTL M12 M500 K128 K1
同一个 encoder pulse 用 LDP M8012 同步触发，每100ms移位一次。
M108、M331、M555 分别控制 Y003、Y005、Y007。
X001置位M0，X003复位M0；停止后关闭Y输出，移位链是否清零尚未决定。
"""
PROFILE = {"FX3U": {
    "addressing": "octal", "soft_limits": {"X": "X000-X367", "Y": "Y000-Y367", "M": "M0-M7679", "D": "D0-D7999"},
    "special_m": {"clock_01s": "M8012", "init_pulse_on": "M8002"},
    "special_m_reference": {"clock": {"M8012": "100ms周期时钟，ON 50ms/OFF 50ms，只读。"}},
    "special_d": {"unrelated": "D8345"},
    "positioning": {"irrelevant_motion_table": "do not inject into a shift chain"},
    "analog_output": {"irrelevant_analog_table": "not needed for preset speed terminals"},
    "hsc": {"irrelevant_counter_table": "not needed for a shift chain"},
}}
KNOWN = {"SFTL", "SFTLP", "WSFL", "LDP", "MOV", "PLSY", "DPLSY", "PLSV", "DRVI", "DDRVI", "DRVA", "ZRN", "DSZR", "DVIT", "TO", "OR", "SET"}


def resolve(opcode):
    opcode = str(opcode).upper()
    if opcode not in KNOWN:
        return None
    base = {"SFTLP": "SFTL", "DPLSY": "PLSY", "DDRVI": "DRVI"}.get(opcode, opcode)
    return SimpleNamespace(base_mnemonic=base)


def route(text, spec=None, analysis_mode="direct"):
    return route_analysis_request(text, spec, analysis_mode=analysis_mode, resolve_opcode=resolve)


def build(text=SFTL_REQUEST, spec=None, evidence="FACT_EVIDENCE", profile=PROFILE, analysis_mode="direct"):
    calls, audits = [], []
    def knowledge(query, **kwargs):
        calls.append((query, kwargs))
        return evidence
    assembled = assemble_analysis_prompt(
        text, plc_model="FX3U", confirmed_context=spec, analysis_mode=analysis_mode,
        model_loader=lambda: profile, knowledge_builder=knowledge, resolve_opcode=resolve,
        audit=lambda *args, **kwargs: audits.append((args, kwargs)),
    )
    return assembled, calls, audits


@pytest.mark.parametrize("mode", ["direct", "design"])
def test_analysis_proposal_receives_the_shared_core_timing_guidance(mode):
    from plc.timing import scan_timing_guidance
    assembled, _, _ = build("X0启动后完整计时，连续循环。", analysis_mode=mode)
    assert scan_timing_guidance("FX3U") in assembled.system_prompt
    assert assembled.route.include_design is (mode == "design")


@pytest.mark.parametrize("mode", ["direct", "design"])
def test_semantic_field_example_uses_the_current_array_protocol(mode):
    from application.analysis_results import current_analysis_protocol_violations
    import re
    assembled, _, _ = build(analysis_mode=mode)
    example = json.loads(re.search(r'字段示例：(\{"implementation_semantics".*?\})。', assembled.system_prompt).group(1))
    assert isinstance(example["implementation_semantics"], list)
    assert current_analysis_protocol_violations({"approaches": [example]}) == []


def test_first_analysis_delivers_literal_target_shapes_and_generic_selection_rules():
    from plc.specification.explicit_constraint_claims import explicit_constraint_protocol
    assembled, _, _ = build()
    prompt = assembled.system_prompt
    assert explicit_constraint_protocol() in prompt
    assert "device.values 只放具体设备" in prompt
    assert "category 仅用于 clear" in prompt
    assert "无明确结构用 []" in prompt and "不强配标签" in prompt
    assert "decision_basis" in prompt
    assert "只问会改变程序行为且无法由已有事实确定的现场条件" in prompt
    assert "未知参数不构成逐项展开的理由" in prompt
    assert "SFTL" not in prompt and "Encoder shift" not in prompt


def test_first_analysis_delivers_exact_transition_field_names():
    from plc.execution_intent import execution_intent_claim_violations
    assembled, _, _ = build()
    literal = assembled.system_prompt.split("execution_intent_claims 项的合法示例：", 1)[1].split("。", 1)[0]
    example = json.loads(literal)
    assert example["trigger"] == {"kind": "transition", "source_devices": ["X0"], "from": 0, "to": 1}
    assert execution_intent_claim_violations([example]) == []


def test_direct_sftl_does_not_explore_despite_missing_stop_parameter():
    result = route(SFTL_REQUEST)
    assert result.mode == "direct"
    assert result.opcodes == ("SFTL", "LDP")
    assert not result.include_design
    assert result.topics == ()


@pytest.mark.parametrize("text,expected", [
    ("D400=hour(0至23)，D401=minute(0至59)", ()),
    ("时间hour，当前时间由外部设备提供", ()),
    ("时间hour\nD401\n时间minute\nD402\n时间second", ()),
    ("hour", ("HOUR",)),
    ("使用 hour 指令", ("HOUR",)),
    ("HOUR D0 D10 D20", ("HOUR",)),
])
def test_time_field_hour_is_not_an_accumulation_instruction(text, expected):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    result = route_analysis_request(text, resolve_opcode=DEFAULT_INSTRUCTION_REGISTRY.resolve_form)
    assert result.opcodes == expected


@pytest.mark.parametrize("text", [
    "采用 SFTL 实现，长度还没给", "使用sftl实现三路同步移位", "SFTL M10 M100 K128 K1",
    "只整理以下需求为规格，传感器地址未给", "不要重新设计，只补充参数",
])
def test_fixed_or_extract_requests_do_not_require_complete_parameters_to_route(text):
    assert route(text).mode == "direct"


@pytest.mark.parametrize("text", [
    "FX3U 三工位依次执行，包含顺序和延时，如何组织控制架构", "设计一个普通起保停",
    "比较 SFTL 和 WSFL 方案", "使用 SFTL 或 WSFL 哪种方案更好", "推荐控制架构",
])
def test_keywords_never_open_design_without_explicit_mode(text):
    assert not route(text).include_design
    assert not route(text, analysis_mode="direct").include_design
    assert route(text, analysis_mode="design").include_design


def test_ordinary_how_to_implement_does_not_reopen_an_explicit_plan():
    assert route("使用 SFTL M10 M100 K128 K1，如何实现？").mode == "direct"


def test_only_explicit_mode_can_reopen_selected_approach():
    selected = {"selected_approach": {"name": "SFTL chain"}}
    assert route("参数改成K64", selected).mode == "pinned"
    assert not route("比较一下其他方案", selected).include_design
    assert route("参数改成K64", selected, analysis_mode="design").include_design


def test_unselected_candidates_history_and_model_questions_cannot_route():
    spec = {
        "selected_approach": {"name": "三路移位", "generation_guide": "SFTL M10 M100 K128 K1"},
        "approaches": [{"name": "变频器伺服三泵", "generation_guide": "PLSY ZRN DSZR"}],
        "missing_info": [{"question": "变频器型号？"}],
        "engineering_context": {"requests": [{"text": "以前想比较伺服变频器三泵方案"}]},
        "reasoning_content": "必须比较所有架构",
    }
    result = route("周期修改为100ms", spec)
    assert result.mode == "pinned"
    assert result.topics == ()
    assert "PLSY" not in result.opcodes
    assert "以前" not in result.query_text


@pytest.mark.parametrize("text", [
    "M8012 clock pulse drives SFTL M10 M100 K128 K1", "编码器脉冲触发三路移位，不涉及伺服",
    "普通电机启停，没有变频器，不需要运动控制", "步进状态机依次经过三个阶段",
])
def test_input_pulses_and_sequence_steps_are_not_output_motion(text):
    assert "motion" not in route(text).topics
    assert "vfd" not in route(text).topics


@pytest.mark.parametrize("text, actions", [
    ("双轴相对定位", {"relative_positioning"}),
    ("DuAl-AxiS Incremental Positioning X10 Y10 Y14 X11 Y11 Y15", {"relative_positioning"}),
    ("两轴绝对移动", {"absolute_positioning"}),
    ("axis A and axis B, absolute positioning", {"absolute_positioning"}),
    ("两根轴先后运动", {"positioning"}),
    ("Sequential two-axis move", {"positioning"}),
    ("两轴回零后再相对移动", {"zero_return", "relative_positioning"}),
    ("Home both axes, then jog independently", {"zero_return", "jog"}),
    ("两轴输出脉冲", {"pulse_output"}),
    ("two-axis variable-speed pulse output", {"variable_speed_pulse_output"}),
    ("两轴加减速脉冲输出", {"ramped_pulse_output"}),
    ("两轴中断定位", {"interrupt_positioning"}),
    ("双轴相对定位，不用中断定位，也不用 DRVI", {"relative_positioning"}),
    ("不需要相对定位，改为双轴绝对定位", {"absolute_positioning"}),
])
def test_motion_request_has_shared_operations_without_implied_opcode(text, actions):
    from application.generation_context import generation_lookup_requested
    from knowledge.fact_queries import positioning_targets, query_is_positioning
    from knowledge.query_vocabulary import process_intents
    result = route(text)
    assert result.motion.multiple_axes and not result.motion.literals
    assert "motion" in result.topics and query_is_positioning(text)
    assert set(result.motion.actions) == actions
    assert generation_lookup_requested(text, "FX3U")
    assert actions <= set(process_intents(text))
    assert {g["target"] for g in positioning_targets(text)} == {r.upper() for r in result.motion.roles}


@pytest.mark.parametrize("text", [
    "步进顺控", "步进顺序控制（非步进电机）", "Step sequence state machine",
    "D0 寄存器清零，D10 回零后重新登记", "no servo or positioning", "Two axes, no servo or positioning.",
    "不需要定位控制", "双轴不需要定位控制", "不使用 DRVI 和 DVIT",
    "无中断输入，只要两个电机共同启动", "以太网时钟同步", "机械手码垛",
])
def test_motion_exclusions_do_not_plan_positioning(text):
    from knowledge.fact_queries import positioning_targets, query_is_positioning
    from knowledge.capability_discovery import functional_queries
    assert "motion" not in route(text).topics
    assert not query_is_positioning(text) and positioning_targets(text) == []
    assert not any(q.get("positioning_target") for q in functional_queries(text))


@pytest.mark.parametrize("text, modes", [
    ("双轴独立点位，共同启动，全部到位后推进", {"independent_point_to_point", "simultaneous_start", "wait_all_done"}),
    ("two axes, independent point-to-point, co-start and wait-all-done",
     {"independent_point_to_point", "simultaneous_start", "wait_all_done"}),
    ("两轴各自独立，等全部完成才推进", {"independent_point_to_point", "wait_all_done"}),
    ("two axes moving independently", {"independent_point_to_point"}),
    ("双轴同时启动", {"simultaneous_start"}),
    ("two axes, simultaneous start", {"simultaneous_start"}),
    ("双轴路径是直线", {"path_interpolation"}),
    ("Dual-axis circular interpolation", {"path_interpolation"}),
    ("两轴主从同步", {"master_slave"}),
    ("synchronous gearing", {"master_slave"}),
    ("master-slave cam", {"master_slave"}),
    ("双轴同步", set()),
])
def test_motion_coordination_is_composable_and_never_implies_interpolation(text, modes):
    motion = route(text).motion
    assert set(motion.coordination) == modes
    assert motion.ambiguous == (not modes)
    assert motion.needs_clarification == (not modes)
    assert not motion.literals


def test_motion_sequence_conditions_and_clarification_have_separate_scope():
    from knowledge.motion_intent import motion_intent
    text = "A轴先回原点，编码器反馈到位后再启动B轴相对移动，X3中断输入"
    intent = motion_intent(text)
    assert intent.axes == ("A轴", "B轴")
    assert intent.sequential and intent.feedback and intent.completion and intent.interrupt_condition
    assert "interrupt_positioning" in intent.actions
    assert motion_intent("sequential two-axis move").sequential
    assert motion_intent("双轴定位，先A轴后B轴").sequential
    assert motion_intent("A轴到位后B轴启动").sequential
    assert not motion_intent("双轴相对定位，无中断输入").interrupt_condition
    assert motion_intent("双轴同步到位").simultaneous_arrival
    assert not motion_intent("双轴同步到位").needs_clarification
    assert motion_intent("同步").ambiguous and not motion_intent("同步").needs_clarification
    assert motion_intent("机械手双轴相对定位") == motion_intent("码垛双轴相对定位")
    assert motion_intent("双轴路径是直线").path == "linear"
    assert motion_intent("circular interpolation").path == "circular"
    straight, _, _ = build("双轴轨迹为直线")
    start, _, _ = build("两轴共同启动")
    vague, _, _ = build("双轴同步")
    assert "不能证明满足轨迹约束" in straight.system_prompt
    assert "不能证明满足轨迹约束" not in start.system_prompt
    assert "同步”的含义影响选型" in vague.system_prompt


@pytest.mark.parametrize("text", ["不用 DRVI, DVIT，改用 DRVA", "no DRVI, DVIT. Use DRVA instead"])
def test_negated_opcode_list_keeps_the_next_choice(text):
    from knowledge.analysis_router import excluded_instruction_names
    result = route(text)
    assert result.opcodes == ("DRVA",)
    assert result.motion.literals == ("DRVA",)
    assert set(result.motion.excluded_literals) == {"DRVI", "DVIT"}
    assert {"DRVI", "DVIT"} <= excluded_instruction_names(text)


def test_negated_old_hardware_is_not_reintroduced_from_baseline():
    selected = {"selected_approach": {"name": "变频器多段速控制"}}
    assert "vfd" not in route("不用变频器，改为普通接触器启停", selected).topics


def test_negative_old_opcode_does_not_erase_the_new_choice():
    result = route("不用 SFTL 改用 WSFL 实现")
    assert result.mode == "direct"
    assert result.opcodes == ("WSFL",)


def test_lowercase_english_prepositions_are_not_fixed_opcodes():
    result = route("use a motor to open or close the gate")
    assert result.mode == "direct"
    assert result.opcodes == ()


def test_direct_prompt_contains_facts_not_generic_architecture_rules():
    result, calls, audits = build()
    prompt = result.system_prompt
    assert "Analysis mode: direct" in prompt
    assert "Direct substate: pinned" not in prompt
    for forbidden in ("PLC workflow router", "Scan cycle and output ownership review", "Analysis mode: design",
                      "Relevant questions: VFD", "Relevant questions: motion", "Relevant questions: pump",
                      "irrelevant_motion_table", "irrelevant_analog_table", "D8345"):
        assert forbidden not in prompt
    assert "M8012" in prompt and "100ms周期时钟" in prompt
    assert calls == [("FX3U\nSFTL LDP M8012", {
        "plc_model": "FX3U", "task_type": "analysis", "confirmed_context": None,
        "include_design": False, "design_query": None,
    })]
    assert calls[0][0].metadata["capability_requirement"] == result.route.query_text
    assert any(args[0] == "system_prompt" and kw["reason"] == "analysis_direct" for args, kw in audits)


def test_open_design_has_a_separate_design_query():
    result, calls, _ = build("比较 SFTL 与 WSFL 分拣架构", analysis_mode="design")
    assert "Analysis mode: design / open" in result.system_prompt
    assert calls[0][1]["include_design"] is True
    assert "分拣架构" in calls[0][1]["design_query"]
    assert "SFTL WSFL" in calls[0][0]


def test_pulse_family_does_not_inject_all_homing_families():
    result, _, _ = build("采用 PLSY K1000 K2000 Y0 驱动步进电机")
    assert "Selected pulse family" in result.system_prompt
    for item in ("Selected zero-return family", "Selected DOG-search family", "Selected positioning family"):
        assert item not in result.system_prompt
    assert "DRVI" not in result.system_prompt


def test_vfd_terminals_do_not_inject_motion_or_analog_tables():
    result, _, _ = build("变频器多段速：Y0 STF，Y1 RH，Y2 RM")
    assert "Relevant questions: VFD" in result.system_prompt
    assert "Relevant questions: motion" not in result.system_prompt
    assert "irrelevant_analog_table" not in result.system_prompt


def test_no_evidence_does_not_restore_the_large_profile():
    result, _, _ = build(evidence="")
    assert "M8012" in result.system_prompt
    assert "irrelevant_motion_table" not in result.system_prompt
    assert "D8345" not in result.system_prompt


def test_full_contract_guide_and_raw_user_request_are_preserved_without_mutation():
    spec = {
        "selected_approach": {
            "name": "三路移位", "generation_guide": SFTL_REQUEST,
            "generation_contract": {"required_opcodes": ["SFTL"], "required_devices": ["M100", "M300", "M500"],
                                    "instruction_instances": [{"opcode": "SFTL", "operands": ["M10", "M100", "K128", "K1"]}]},
        },
        "parameters": {"stop_clears_chain": None},
        "engineering_context": {"requests": [{"text": SFTL_REQUEST}], "proposals": [{"huge": "unselected"}],
                                "analysis_evidence": {"huge": "retrieval manifest"}},
        "approaches": [{"name": "unselected architecture"}],
    }
    original = copy.deepcopy(spec)
    result, _, _ = build("只补充停止参数", spec)
    snapshot = json.loads(result.system_prompt.split("# Confirmed project specification\n", 1)[1])
    assert snapshot["selected_approach"] == spec["selected_approach"]
    assert snapshot["intent_context"]["requests"] == spec["engineering_context"]["requests"]
    assert "approaches" not in snapshot
    assert "engineering_context" not in snapshot
    assert "proposals" not in snapshot["intent_context"]
    assert spec == original


def test_fx5u_profile_does_not_inherit_fx3u_special_devices():
    registry = {"FX5U": {"addressing": "octal", "special_m": {"clock": "SM8012"},
                        "soft_limits": {"X": "octal X range"}}}
    result = minimal_analysis_profile("FX5U", registry, route("使用 SFTL M10 M100 K128 K1 和 SM8012"))
    assert result["addressing"] == "octal"
    assert "SM8012" in result["special_devices"]
    assert "M8012" not in result["special_devices"]


def test_missing_model_profile_does_not_borrow_fx3u_data():
    result = minimal_analysis_profile("UNKNOWN", PROFILE, route(SFTL_REQUEST))
    assert result["model"] == "UNKNOWN"
    assert "profile_status" in result
    assert "special_devices" not in result


@pytest.mark.parametrize("model,expected", [
    ("FX3U", {"D": 10, "M": 10, "X": 8, "Y": 8}),
    ("FX5U", {"D": 10, "M": 10, "X": 8, "Y": 8}),
])
def test_first_profile_scopes_radix_to_the_actual_device_family(model, expected):
    registry = {model: {"addressing": "octal"}}
    profile = minimal_analysis_profile(model, registry, route("D0 分类，M100~M227 共128 bit"))
    assert profile["device_address_radix"] == expected
    assert "X/Y only" in profile["addressing_scope"]


def test_core_shape_and_required_parameter_instructions_remain():
    assembled, _, _ = build("起保停", evidence="")
    core = assembled.system_prompt.split("# Analysis mode:", 1)[0]
    # Includes explicit source/selection boundaries and contact interpretation.
    assert len(core) < 2800
    assert assembled.contract_stage == "requirements"
    assert "# Operation effect candidates" not in core
    assert "transition_group" not in core
    example = ANALYSIS_SYSTEM_PROMPT.split("返回纯JSON（不要```json包裹），格式：\n", 1)[1].split("\n# suggested_io", 1)[0]
    assert isinstance(json.loads(example), dict)
    assert "必要数值仍为 required，内部地址无需必填" in ANALYSIS_SYSTEM_PROMPT
    assert "default 不是已确认答案" in ANALYSIS_SYSTEM_PROMPT
    assert "完整操作数" in ANALYSIS_SYSTEM_PROMPT
    assert set(json.loads(example)) == {
        "summary", "approaches", "execution_intent_claims", "explicit_constraint_claims", "missing_info", "suggested_io", "hardware_config", "assumptions",
    }


def test_bound_first_prompt_requires_claim_devices_in_the_quoted_span():
    assembled, _, _ = build("X001 启动、X003 停止；当 M0=ON 时 Y002 运行。", evidence="")
    assert assembled.contract_stage == "bound"
    assert "必须含该 claim 全部设备（可用等价地址）" in assembled.system_prompt
    assert "不能借另一句的地址补证据" in assembled.system_prompt
    assert "按钮用途不确定触发沿或有效电平" in assembled.system_prompt
    assert "未确认时不声明 transition 或 level" in assembled.system_prompt


@pytest.mark.parametrize("baseline,expected", [
    (None, "requirements"),
    ({"io_table": [], "io_bindings": [{"address": "X0"}]}, "requirements"),
    ({"io_table": [{"address": "X0"}]}, "bound"),
    ({"io_table": [{"address": "X0"}], "parameters": [{"id": "stop", "required": True, "value": "",
      "io_binding": {"binding_id": "stop", "kind": "X"}}]}, "requirements"),
])
def test_analysis_information_stage_uses_current_facts_not_historical_bindings(baseline, expected):
    assembled, _, _ = build("起保停", baseline, evidence="")
    assert assembled.contract_stage == expected
    assert ("# Operation effect candidates" in assembled.system_prompt) == (expected == "bound")
    assert assembled.route.mode != "design"


def test_requirements_contract_retains_explicit_process_and_low_level_restrictions():
    text = "启动后运行十秒再停止，停止优先；必须使用 SET。"
    assembled, _, _ = build(text, evidence="")
    assert assembled.contract_stage == "requirements"
    assert "# Explicit low-level claims" in assembled.system_prompt
    assert "保留所有明确工艺要求" in assembled.system_prompt


def test_partly_fixed_request_can_delegate_the_remaining_design():
    assert route("使用 SFTL，其他控制结构由你设计", analysis_mode="design").include_design
    assert not route("使用 SFTL，其他控制结构由你设计").include_design


def test_model_capability_catalog_is_not_hardware_intent():
    spec = {"selected_approach": {"name": "SFTL chain"},
            "hardware_profile": {"capabilities": "可选变频器、伺服定位、三泵轮换"},
            "hardware_context": {"available_options": "PLSY ZRN DSZR"}}
    assert route("只修改K128", spec).topics == ()


def test_unknown_instruction_is_not_a_new_rejection_or_silent_deletion():
    result, calls, _ = build("只提取规格：MYINSTR D0 D2")
    assert result.route.mode == "direct"
    assert "MYINSTR D0 D2" in calls[0][0]


@pytest.mark.parametrize("text", [
    "三气缸顺序控制", "三泵启停", "十步顺控", "SET/RST 状态机", "SFTL 移位",
    "复杂伺服定位，采用 DRVI D0 K1000 Y0 Y1，目标还没给", "优化模拟量通信架构",
])
@pytest.mark.parametrize("selected", [None, {"selected_approach": {"name": "现有实现"}}])
def test_modes_change_exploration_not_the_fact_route(text, selected):
    direct, direct_calls, _ = build(text, selected, analysis_mode="direct")
    design, design_calls, _ = build(text, selected, analysis_mode="design")
    assert direct_calls[0][1]["include_design"] is False
    assert direct_calls[0][1]["design_query"] is None
    assert design_calls[0][1]["include_design"] is True
    assert ("capability_requirement" in direct_calls[0][0].metadata) == (selected is None)
    assert design_calls[0][0].metadata["capability_requirement"] == design.route.query_text
    assert ("# Pre-selection evidence" in direct.system_prompt) == (selected is None)
    assert "# Pre-selection evidence" in design.system_prompt
    assert direct.route.topics == design.route.topics
    assert direct.route.opcodes == design.route.opcodes
    assert direct.route.devices == design.route.devices
    assert "Analysis mode: direct" in direct.system_prompt
    assert ("Direct substate: pinned / extract" in direct.system_prompt) == bool(selected)
    assert "Analysis mode: design" not in direct.system_prompt
    assert "Direct substate: pinned" not in design.system_prompt
    assert "Analysis mode: direct" not in design.system_prompt


def test_direct_is_compact_without_losing_structured_engineering_facts():
    from application.prompts import ANALYSIS_DIRECT_PROMPT, ANALYSIS_PINNED_PROMPT
    assert "exactly one approach" in ANALYSIS_DIRECT_PROMPT
    assert "只提交选中的一项" in ANALYSIS_DIRECT_PROMPT
    assert "implementation_semantics" in ANALYSIS_DIRECT_PROMPT
    assert "不编造已确认答案" in ANALYSIS_DIRECT_PROMPT
    assert "沿用已有 generation_guide 和 instruction_choices" in ANALYSIS_PINNED_PROMPT


def test_direct_core_does_not_duplicate_unknown_io_or_generic_plc_explanations():
    assert "未知地址不填 suggested_io" in ANALYSIS_SYSTEM_PROMPT
    assert "不同时预分配一个“建议地址”" in ANALYSIS_SYSTEM_PROMPT
    assert "原始用户请求由应用另行保留" in ANALYSIS_SYSTEM_PROMPT
    assert "PLC 常识、常规扫描行为" in ANALYSIS_SYSTEM_PROMPT
    example = ANALYSIS_SYSTEM_PROMPT.split("返回纯JSON（不要```json包裹），格式：\n", 1)[1].split("\n# suggested_io", 1)[0]
    assert "execution_intent_claims" in json.loads(example)
    assert not {"control_type", "flowchart_steps", "format_diagnostics", "execution_semantics"} & set(json.loads(example))


@pytest.mark.parametrize("analysis_mode", ["direct", "design"])
def test_old_display_metadata_is_not_reintroduced_by_confirmed_baseline(analysis_mode):
    spec = {
        "selected_approach": {"name": "保留的实现", "generation_guide": "保留专有语义"},
        "control_type": ["old_type"], "flowchart_steps": [{"type": "step", "label": "old_display"}],
        "format_diagnostics": [{"message": "old_diagnostic"}],
        "execution_semantics": [{"semantic": "RISING_EDGE", "devices": ["X1"], "evidence": "X1上升沿"}],
        "engineering_context": {"requests": [{"text": "原始请求"}]},
    }
    before = copy.deepcopy(spec)
    result, _, _ = build("保留原有行为", spec, analysis_mode=analysis_mode)
    snapshot = json.loads(result.system_prompt.split("# Confirmed project specification\n", 1)[1])
    assert not {"control_type", "flowchart_steps", "format_diagnostics"} & snapshot.keys()
    assert snapshot["execution_semantics"] == spec["execution_semantics"]
    assert snapshot["selected_approach"] == spec["selected_approach"]
    assert snapshot["intent_context"]["requests"] == spec["engineering_context"]["requests"]
    assert spec == before


def test_design_structure_vocabulary_comes_from_core_contract():
    from application.prompts import ANALYSIS_DESIGN_PROMPT
    from plc.specification.approach import SUPPORTED_STRUCTURES
    vocabulary = ANALYSIS_DESIGN_PROMPT.split("结构名：", 1)[1].split("。", 1)[0]
    assert vocabulary.split("、") == sorted(SUPPORTED_STRUCTURES)


@pytest.mark.parametrize("text,rotation", [
    ("三泵分别由三个液位开关控制", False),
    ("三泵按累计运行时间交替工作", True),
    ("交替启动两台泵", True),
    ("pump rotation", True),
])
def test_pump_count_never_injects_a_rotation_implementation(text, rotation):
    result, _, _ = build(text)
    assert ("pump" in result.route.topics) is rotation
    assert "Relevant questions: pump" not in result.system_prompt
    assert "位移链/指针" not in result.system_prompt


def test_generic_debug_prompt_does_not_force_a_model_specific_checklist():
    from application.prompts import DEBUG_REPORT_SYSTEM_PROMPT, SIMULATOR_TEST_SUITE_SYSTEM_PROMPT
    assert "M8029 placement" not in DEBUG_REPORT_SYSTEM_PROMPT
    assert "FX3U 32-bit" not in DEBUG_REPORT_SYSTEM_PROMPT
    # The native simulator's real capability/scope restrictions are unchanged.
    assert "FX3U GX Simulator2" in SIMULATOR_TEST_SUITE_SYSTEM_PROMPT
    assert "Never write Y/T/C/S or M8xxx/D8xxx" in SIMULATOR_TEST_SUITE_SYSTEM_PROMPT

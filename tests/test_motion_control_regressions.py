# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import copy
import json

import pytest

from plc.specification.confirmed import build_review_draft, validate_spec_draft
from plc.hardware_profiles import build_hardware_profile, ensure_hardware_questions
from knowledge.patterns import (
    KnowledgeRouter,
    build_workflow_prompt,
    classify_request,
    load_library,
)
from plc.validation import PLCJsonValidationError, validate_ladder_full


def _motion_ladder(opcode="DRVI", pulse="Y0", direction="Y7", speed="K2000"):
    operands = ["K5000", speed, pulse, direction]
    return {
        "device_comments": {},
        "rungs": [
            {
                "rung_id": 1,
                "header_element": None,
                "branches": [
                    {
                        "branch_id": 1,
                        "y_offset_level": 0,
                        "inputs": [{"type": "NO", "address": "X0", "label": "start"}],
                        "outputs": [
                            {
                                "type": "APP_INSTR",
                                "opcode": opcode,
                                "operands": operands,
                                "label": "move",
                            }
                        ],
                    }
                ],
            }
        ],
    }


def _plsy_ladder(pulse="Y0", frequency="K1000", *, opcode="PLSY"):
    return {
        "device_comments": {},
        "rungs": [
            {
                "rung_id": 1,
                "header_element": None,
                "branches": [
                    {
                        "branch_id": 1,
                        "y_offset_level": 0,
                        "inputs": [{"type": "NO", "address": "X0", "label": "start"}],
                        "outputs": [
                            {
                                "type": "APP_INSTR",
                                "opcode": opcode,
                                "operands": [frequency, "K100", pulse],
                                "label": "pulse",
                            }
                        ],
                    }
                ],
            }
        ],
    }


def _profile(**overrides):
    profile = {
        "plc_family": "FX3U",
        "output_type": "晶体管输出型",
        "motion_control_method": "pulse",
    }
    profile.update(overrides)
    return {"hardware_profile": profile}


def test_motion_design_questions_survive_generic_plc_profile_filter():
    analysis = {
        "missing_info": [
            {
                "id": "modules",
                "question": "已安装扩展模块/适配器完整型号（无则填‘无’）",
                "required": True,
            },
            {
                "id": "modules",
                "question": "定位扩展模块完整型号？",
                "required": True,
            },
            {"question": "伺服驱动器控制方式？", "required": True},
            {"question": "步进驱动器完整型号？", "required": True},
            {"question": "伺服驱动器端子映射？", "required": True},
            {"question": "脉冲输出轴？", "required": True},
            {"question": "方向输出端子？", "required": True},
            {"question": "高速输出适配器数量？", "required": True},
        ]
    }

    result = ensure_hardware_questions(analysis, "FX3U", "伺服和步进定位")

    assert [item["id"] for item in result["missing_info"]] == [
        "positioning_module_model",
        "motion_control_method",
        "motion_drive_model",
        "motion_wiring_mapping",
        "pulse_output_axis",
        "direction_output",
        "positioning_module_quantity",
    ]


def test_homing_method_is_required_only_when_homing_is_selected():
    draft = build_review_draft(
        {
            "missing_info": [
                {
                    "id": "homing_required",
                    "question": "是否需要回原点？",
                    "options": ["否（不需要）", "是（需要）"],
                    "required": True,
                },
                {
                    "id": "homing_method",
                    "question": "回原点方式？",
                    "options": ["ZRN简单回零", "DSZR带DOG搜索回零"],
                    "required": True,
                },
            ]
        }
    )
    method = next(item for item in draft["parameters"] if item["id"] == "homing_method")
    assert method["required_when"]["parameter"] == "是否需要回原点？"

    no_homing = copy.deepcopy(draft)
    next(item for item in no_homing["parameters"] if item["id"] == "homing_required")[
        "value"
    ] = "否（不需要）"
    assert validate_spec_draft(no_homing, "FX3U")["errors"] == []

    with_homing = copy.deepcopy(draft)
    next(item for item in with_homing["parameters"] if item["id"] == "homing_required")[
        "value"
    ] = "是（需要）"
    errors = validate_spec_draft(with_homing, "FX3U")["errors"]
    assert any(item["code"] == "required_parameter_missing" for item in errors)


def test_positioning_module_model_is_conditional_on_external_implementation():
    draft = build_review_draft(
        {
            "missing_info": [
                {
                    "id": "positioning_implementation",
                    "question": "运动控制实现方式？",
                    "options": ["基本单元内置高速脉冲", "外接定位模块/高速输出适配器"],
                    "required": True,
                },
                {
                    "id": "positioning_module_model",
                    "question": "定位模块/高速输出适配器完整型号？",
                    "options": ["FX3U-2HSY-ADP", "FX3U-1PG", "FX2N-10PG"],
                    "required": True,
                },
            ]
        }
    )

    base_cpu = copy.deepcopy(draft)
    next(
        item for item in base_cpu["parameters"] if item["id"] == "positioning_implementation"
    )["value"] = "基本单元内置高速脉冲"
    assert validate_spec_draft(base_cpu, "FX3U")["errors"] == []

    external = copy.deepcopy(draft)
    next(
        item for item in external["parameters"] if item["id"] == "positioning_implementation"
    )["value"] = "外接定位模块/高速输出适配器"
    errors = validate_spec_draft(external, "FX3U")["errors"]
    assert any(item["code"] == "required_parameter_missing" for item in errors)


def test_second_high_speed_adapter_is_required_only_for_y2_y3_axes():
    draft = build_review_draft(
        {
            "missing_info": [
                {
                    "id": "positioning_module_model",
                    "question": "定位模块型号？",
                    "required": True,
                },
                {
                    "id": "pulse_output_axis",
                    "question": "脉冲输出轴？",
                    "required": True,
                },
                {
                    "id": "positioning_module_quantity",
                    "question": "高速输出适配器数量？",
                    "required": True,
                },
            ]
        }
    )

    def set_value(target, item_id, value):
        next(item for item in target["parameters"] if item["id"] == item_id)[
            "value"
        ] = value

    first_adapter = copy.deepcopy(draft)
    set_value(first_adapter, "positioning_module_model", "FX3U-2HSY-ADP")
    set_value(first_adapter, "pulse_output_axis", "Y1")
    assert validate_spec_draft(first_adapter, "FX3U")["errors"] == []

    second_adapter = copy.deepcopy(draft)
    set_value(second_adapter, "positioning_module_model", "FX3U-2HSY-ADP")
    set_value(second_adapter, "pulse_output_axis", "Y3")
    errors = validate_spec_draft(second_adapter, "FX3U")["errors"]
    assert any(item["code"] == "required_parameter_missing" for item in errors)


@pytest.mark.parametrize(
    ("query", "expected", "forbidden", "expects_axis_question"),
    [
        ("FX3U步进电机运行", "pattern_h", "pattern_c", True),
        ("FX3U步进状态机运行", "pattern_c", "pattern_h", False),
        ("FX3U步进电机按三个步骤顺序定位", "pattern_h", None, True),
    ],
)
def test_stepper_motor_and_sequence_step_are_phrase_disambiguated(
    query, expected, forbidden, expects_axis_question
):
    result = classify_request(query)
    route = KnowledgeRouter.route(query)

    assert expected in result["matched_ids"]
    if forbidden:
        assert forbidden not in result["matched_ids"]
    if "步进电机按三个步骤" in query:
        assert "pattern_c" in result["matched_ids"]
    assert bool(route.open_points) is expects_axis_question


def test_workflow_prompt_no_longer_contains_stale_vfd_assumption_rule():
    vfd_prompt, _ = build_workflow_prompt("FX3U变频器20/50/60Hz多段速")
    motion_prompt, _ = build_workflow_prompt("FX3U步进电机定位")

    assert "required ``control_method``" in vfd_prompt
    assert "do not create a required hardware parameter" not in vfd_prompt
    assert "Servo / stepper motion requirement selection" in motion_prompt
    assert "not a fixed Y0->Y4" in motion_prompt


def test_motion_examples_are_schema_valid_and_do_not_reuse_m8336_as_completion():
    examples = {item["id"]: item for item in load_library()["examples"]}

    for example_id in ("example_plsy", "example_drvi", "example_zrn"):
        validate_ladder_full(json.loads(examples[example_id]["content"]), "FX3U")

    drvi = examples["example_drvi"]["content"]
    zrn = examples["example_zrn"]["content"]
    assert '"opcode":"DMOV","operands":["K5000","D8343"]' in drvi
    assert '"D8345"' not in drvi
    assert "M8336" not in zrn
    assert '"opcode":"ZRN","operands":["K5000","K500","X3","Y0"]' in zrn
    assert "M8029" in zrn


def test_direction_output_accepts_any_confirmed_nonconflicting_y_device():
    assert validate_ladder_full(_motion_ladder(direction="Y7"), "FX3U", _profile())

    with pytest.raises(PLCJsonValidationError, match="must not reuse pulse output"):
        validate_ladder_full(_motion_ladder(direction="Y0"), "FX3U", _profile())
    with pytest.raises(PLCJsonValidationError, match="FX3U input device X1 cannot be used as a write target"):
        validate_ladder_full(_motion_ladder(direction="X1"), "FX3U", _profile())


def _incremental_move(pulse, hz):
    directions = {"Y0": "Y4", "Y1": "Y5", "Y2": "Y6", "Y3": "Y7"}
    return _motion_ladder("DDRVI", pulse, directions[pulse], f"K{hz}")


def test_high_speed_output_adapter_requires_two_units_for_y3_and_200khz():
    base = _profile(output_type="晶体管输出型", modules_state="none")
    with pytest.raises(PLCJsonValidationError, match="Y0, Y1, or Y2"):
        validate_ladder_full(_incremental_move("Y3", 150000), "FX3U", base)
    from knowledge.mode import is_references_only
    expected = "exceeds the confirmed Y0 range" if is_references_only() else "operand_outside_numeric_range"
    with pytest.raises(PLCJsonValidationError, match=expected):
        validate_ladder_full(_plsy_ladder("Y0", "K150000"), "FX3U", base)

    one_adapter = _profile(
        output_type="relay",
        positioning_module_model="FX3U-2HSY-ADP",
        positioning_module_quantity=1,
    )
    assert validate_ladder_full(
        _plsy_ladder("Y0", "K150000", opcode="DPLSY"), "FX3U", one_adapter
    )
    with pytest.raises(PLCJsonValidationError, match="requires two confirmed"):
        validate_ladder_full(
            _incremental_move("Y3", 150000), "FX3U", one_adapter
        )

    adapter = _profile(
        output_type="继电器输出型",
        positioning_module_model="FX3U-2HSY-ADP",
        positioning_module_quantity=2,
    )
    assert validate_ladder_full(
        _incremental_move("Y3", 200000), "FX3U", adapter
    )
    expected = "exceeds the confirmed Y3 range" if is_references_only() else "operand_outside_numeric_range"
    with pytest.raises(PLCJsonValidationError, match=expected):
        validate_ladder_full(_incremental_move("Y3", 200001), "FX3U", adapter)


@pytest.mark.parametrize("answer,state", [
    ("", "unknown"), (None, "unknown"), ("未知", "unknown"), ("无", "none"), ("none", "none"),
    ("待定", "unknown"), ("未确认", "unknown"), ("没有确认", "unknown"), ("unknown", "unknown"),
    ("无（仅主机）", "none"), ("无，只有主机", "none"), ("无特殊模块", "none"),
    ("没有扩展模块", "none"), ("none installed", "none"), ("无扩展模块/适配器", "none"),
    ([], "none"), ("FX3U-2HSY-ADP", "configured"),
])
def test_module_answer_state_survives_profile_and_generation_projection(answer, state):
    from application.confirmed_generation_context import project_confirmed_specification
    from plc.hardware_profiles import validate_hardware_spec
    spec = {"hardware_requirements": {"hardware_dependent": True, "pulse": True}, "parameters": [
        {"id": "modules", "value": answer}, {"id": "output_type", "value": "relay"}]}
    before = copy.deepcopy(spec)
    profile = build_hardware_profile(spec)
    assert profile["modules_state"] == state
    assert profile["modules"] == ([answer] if state == "configured" else [])
    assert bool(validate_hardware_spec(spec)["errors"]) == (state == "none")
    projected = project_confirmed_specification({"hardware_profile": profile})
    assert projected["hardware_profile"]["modules_state"] == state
    assert spec == before


@pytest.mark.parametrize("answer,expected", [
    ("无高速输出适配器", []), ("没有 FX3U-2HSY-ADP", []), ("no high-speed output adapter", []),
    ("FX3U-4AD，无高速输出适配器", ["FX3U-4AD"]),
])
def test_adapter_absence_does_not_assert_absence_of_other_modules(answer, expected):
    from application.confirmed_generation_context import project_confirmed_specification
    from plc.hardware_profiles import pulse_adapter_configuration, validate_hardware_spec
    spec = {"hardware_requirements": {"hardware_dependent": True, "pulse": True}, "parameters": [
        {"id": "modules", "value": answer}, {"id": "output_type", "value": "relay"}]}
    profile = build_hardware_profile(spec)
    assert profile["modules"] == expected and profile["modules_state"] == ("configured" if expected else "unknown")
    projected = project_confirmed_specification({"hardware_profile": profile})["hardware_profile"]
    assert projected["pulse_adapter_absent"] is True
    assert pulse_adapter_configuration(projected).state == "none"
    assert validate_hardware_spec(spec)["errors"][0]["code"] == "pulse_output_conflict"
    cleared = build_hardware_profile({"hardware_profile": profile, "parameters": [{"id": "modules", "value": ""}]})
    assert pulse_adapter_configuration(cleared).state == "unknown" and "pulse_adapter_absent" not in cleared


@pytest.mark.parametrize("entries,total,state,quantity", [
    (["FX3U-2HSY-ADP"] * 2, "1", "conflict", None),
    (["FX3U-2HSY-ADP"] * 2, 2, "configured", 2),
    (["FX3U-2HSY-ADP"] * 2, "", "configured", 2),
    (["FX3U-2HSY-ADP ×1", "FX3U-2HSY-ADP ×1"], 2, "configured", 2),
    (["FX3U-2HSY-ADP"], "0", "conflict", None),
    (["FX3U-2HSY-ADP"], 2, "configured", 2),
    (["FX3U-2HSY-ADP"], "", "quantity_unknown", None),
    ([], 0, "none", 0),
])
def test_installed_entries_and_selected_model_reconcile_without_double_counting(entries, total, state, quantity):
    from plc.hardware_profiles import pulse_adapter_configuration
    profile = {"modules": entries, "modules_state": "configured" if entries else "unknown",
               "positioning_module_model": "FX3U-2HSY-ADP", "positioning_module_quantity": total}
    adapter = pulse_adapter_configuration(profile)
    assert (adapter.state, adapter.quantity) == (state, quantity)


@pytest.mark.parametrize("cpu", ["FX3U", "FX3UC"])
@pytest.mark.parametrize("facts", [
    {"modules_state": "none", "positioning_module_model": "FX3U-2HSY-ADP"},
    {"modules_state": "configured", "modules": ["FX3U-2HSY-ADP"] * 2, "positioning_module_quantity": "1"},
    {"modules": ["FX3U-2HSY-ADP"], "positioning_module_quantity": "0"},
])
def test_module_conflict_is_visible_before_cpu_path_selection(cpu, facts):
    from plc.core import PLCCore
    from plc.instruction_constraints import _documented_pulse_output_path
    spec = _profile(plc_family=cpu, **facts)
    core = PLCCore()
    candidate = core.create_program_candidate(_motion_ladder(direction="Y4"), plc_model=cpu, confirmed_spec=spec)
    finding, = candidate["diagnostics"]["motion_diagnostics"]
    assert finding["severity"] == "warning" and finding["reason"] == "pulse_adapter_configuration_conflict"
    assert all(finding["conditions"][key] == value for key, value in facts.items())
    assert core.validate_project(candidate["candidate_ir"], spec)["motion_diagnostics"] == [finding]
    assert _documented_pulse_output_path({}, {}, spec, cpu) == ("unverified", finding["reason"])


@pytest.mark.parametrize("profile,pulse,hz,severity,missing", [
    ({}, "Y3", 200000, "unverified", ["modules"]),
    ({"output_type": ""}, "Y0", 1000, "unverified", ["modules", "output_type"]),
    ({"modules_state": "none", "output_type": ""}, "Y0", 1000, "unverified", ["output_type"]),
    ({"drive_model": "FX3U-2HSY-ADP ×2", "motion_wiring_mapping": "Y3"}, "Y3", 200000, "unverified", ["modules"]),
    ({"modules": []}, "Y3", 200000, "unverified", ["modules"]),
    ({"modules": [], "schema_version": 1, "source": "user_confirmed_spec", "output_type": "relay"},
     "Y0", 1000, "unverified", ["modules"]),
    ({"modules_state": "none", "output_type": "relay"}, "Y0", 1000, "error", []),
    ({"positioning_module_quantity": 0}, "Y3", 1000, "error", []),
    ({"positioning_module_quantity": "0", "positioning_module_model": "FX3U-2HSY-ADP"}, "Y3", 1000, "error", []),
    ({"modules": ["FX3U-2HSY-ADP"]}, "Y2", 200000, "unverified", ["positioning_module_quantity"]),
    ({"modules": ["FX3U-2HSY-ADP"]}, "Y2", 100000, None, []),
    ({"positioning_module_model": "FX3U-2HSY-ADP"}, "Y3", 200000, "unverified", ["positioning_module_quantity"]),
    ({"positioning_module_model": "FX3U-2HSY-ADP"}, "Y1", 200000, None, []),
    ({"positioning_module_model": "FX3U-2HSY-ADP", "positioning_module_quantity": 1}, "Y3", 1000, "error", []),
    ({"modules": ["FX3U-2HSY-ADP ×1"]}, "Y2", 100000, None, []),
    ({"modules": ["FX3U-2HSY-ADP ×1"]}, "Y2", 200000, "error", []),
    ({"modules": ["FX3U-2HSY-ADP ×2"]}, "Y2", 200000, None, []),
    ({"modules": ["FX3U-2HSY-ADP ×2"], "positioning_module_quantity": 1}, "Y2", 200000, "warning", []),
    ({"positioning_module_model": "FX3U-2HSY-ADP", "positioning_module_quantity": "2"}, "Y3", 200000, None, []),
    ({"positioning_module_model": "FX3U-2HSY-ADP", "modules_state": "none"}, "Y3", 200000, "warning", []),
])
def test_motion_path_evidence_is_shared_and_never_invents_an_adapter(profile, pulse, hz, severity, missing):
    from plc.core import PLCCore
    spec = _profile(**profile)
    before = copy.deepcopy(spec)
    ladder = _incremental_move(pulse, hz)
    core = PLCCore()
    candidate = core.create_program_candidate(ladder, plc_model="FX3U", confirmed_spec=spec)
    full = core.validate_project(candidate["candidate_ir"], spec)
    findings = candidate["diagnostics"]["motion_diagnostics"]
    assert findings == full["motion_diagnostics"] and spec == before
    if severity is None:
        assert findings == [] and full["valid"]
        return
    finding, = findings
    assert finding["severity"] == severity and finding["missing_fields"] == missing
    assert candidate["diagnostics"]["counts"][severity] == full["counts"][severity] == 1
    if severity == "unverified":
        assert full["status"] == "unverified" and not full["counts"]["error"]
        if "modules" in missing or "positioning_module_quantity" in missing:
            assert "adapter_quantity" not in finding["conditions"]
        assert "unknown" not in finding["conditions"].values()
        assert validate_ladder_full(ladder, "FX3U", spec) is ladder
    if severity == "error":
        assert full["status"] == "failed" and not candidate["diagnostics"]["valid"]


def test_ordered_motion_review_keeps_source_operand_location():
    from plc.core import PLCCore
    from plc.ir import build_plc_ir
    from inspection.engine import run_local_inspection

    ladder = {"device_comments": {}, "rungs": [{"rung_id": 19, "ordered_instructions": [
        {"op": "LD", "args": ["X0"]}, {"op": "DRVI", "args": ["K1", "K200", "Y1", "Y1"]}]}]}
    spec = _profile(modules_state="none")
    ir = build_plc_ir(ladder, plc_model="FX3U")
    result = PLCCore().validate_project(ir, spec)
    row, = result["motion_diagnostics"]
    assert row["path"] == "$.rungs[0].ordered_instructions[1].args[3]"
    assert row["rung_id"] == 19 and row["record_index"] == 1
    review = run_local_inspection(ladder, confirmed_spec=spec)
    assert [r["motion_diagnostic"] for r in review["findings"] if r["category"] == "motion"] == [row]
    from plc.motion_diagnostics import analyze_motion
    assert analyze_motion(ladder["rungs"], "FX3U/FX3UC", spec) == [row]
    common, = analyze_motion(ladder["rungs"], "FX3U/FX3UC", {})
    assert common["reason"] == "pulse_direction_output_conflict"
    assert common["conditions"]["plc_model"] == "FX3U/FX3UC"
    unbound, = analyze_motion(_incremental_move("Y3", 200000)["rungs"], "FX3U/FX3UC",
                              {"positioning_module_model": "FX3U-2HSY-ADP", "positioning_module_quantity": 2})
    assert unbound["severity"] == "unverified" and unbound["missing_fields"] == ["plc_family"]
    compact = _profile(plc_family="FX3UC")
    explicit = analyze_motion(ladder["rungs"], "FX3UC", compact)
    assert explicit[0]["reason"] == "pulse_direction_output_conflict"
    assert analyze_motion(ladder["rungs"], "FX3U/FX3UC", compact) == explicit


@pytest.mark.parametrize("cpu,hz,expected", [
    ("FX3U", 200000, None), ("FX3UC", 100000, "error"),
    ("", 100000, "unverified"), ("", 200000, "unverified"),
])
def test_shared_menu_preserves_cpu_identity_and_checks_only_the_selected_member(cpu, hz, expected):
    from inspection.engine import run_local_inspection
    from plc.core import PLCCore
    menu = "FX3U/FX3UC"
    core = PLCCore()
    spec = _profile(plc_family=cpu, positioning_module_model="FX3U-2HSY-ADP", positioning_module_quantity=2)
    ladder = _incremental_move("Y3", hz)
    candidate = core.create_program_candidate(ladder, plc_model=menu, confirmed_spec=spec)
    assert candidate["candidate_ir"]["plc"]["cpu"] == menu
    full = core.validate_project(candidate["candidate_ir"], spec)
    rows = candidate["diagnostics"]["motion_diagnostics"]
    assert [r["severity"] for r in rows] == ([expected] if expected else [])
    assert full["motion_diagnostics"] == rows and full["counts"]["error"] == int(expected == "error")
    if not cpu:
        assert full["status"] == "unverified" and rows[0]["missing_fields"] == ["plc_family"]
    review = run_local_inspection(ladder, plc_model=menu, confirmed_spec=spec)
    assert [r["motion_diagnostic"] for r in review["findings"] if r["category"] == "motion"] == rows
    assert not [r for r in review["findings"] if r["category"] != "motion"
                and (r["severity"] == "error" or r["message"] == "pulse_cpu_required")]


def test_shared_menu_preserves_independent_failures_when_the_cpu_is_missing():
    from knowledge.mode import is_references_only
    from plc.motion_diagnostics import analyze_motion
    from plc.validation import validate_ladder_candidate_structure
    menu = "FX3U/FX3UC"
    spec = _profile(plc_family="", positioning_module_model="FX3U-2HSY-ADP", positioning_module_quantity=2)
    ladder = _incremental_move("Y3", 200001)
    row, = analyze_motion(ladder["rungs"], menu, spec)
    assert row["severity"] == "error" and set(row["conditions"]["member_reasons"]) == {"FX3U", "FX3UC"}
    with pytest.raises(PLCJsonValidationError):
        validate_ladder_full(ladder, menu, spec)
    if not is_references_only():
        # The private owner checks the displacement separately from frequency.
        ladder["rungs"][0]["branches"][0]["outputs"][0]["operands"][:2] = ["K0", "K200000"]
        with pytest.raises(PLCJsonValidationError, match="operand_outside_numeric_range"):
            validate_ladder_candidate_structure(ladder, menu)


def test_review_does_not_merge_separate_motion_conflicts_or_count_owner_repeats():
    from inspection.engine import run_local_inspection
    ladder = _motion_ladder(direction="Y0")
    second = _motion_ladder(pulse="Y1", direction="Y1")["rungs"][0]
    ladder["rungs"].append({**second, "rung_id": 17})
    review = run_local_inspection(ladder, confirmed_spec=_profile(modules_state="none"))
    errors = [f for f in review["findings"] if f["severity"] == "error"]
    assert [f["motion_diagnostic"]["rung_id"] for f in errors] == [1, 17]


@pytest.mark.parametrize("opcode", ["PLSY", "DPLSY", "PLSR", "DPLSR"])
@pytest.mark.parametrize("cpu", ["FX3U", "FX3UC"])
def test_train_instruction_outputs_follow_fnc57_and_59_not_positioning_axes(cpu, opcode):
    from plc.core import PLCCore
    spec = _profile(plc_family=cpu)
    if cpu == "FX3U":
        spec["hardware_profile"].update(positioning_module_model="FX3U-2HSY-ADP", positioning_module_quantity=2)
    for pulse in ("Y0", "Y1", "Y2", "Y3"):
        ladder = _plsy_ladder(pulse, opcode=opcode)
        if opcode.endswith("PLSR"):
            ladder["rungs"][0]["branches"][0]["outputs"][0]["operands"].insert(2, "K100")
        core = PLCCore()
        candidate = core.create_program_candidate(ladder, plc_model=cpu, confirmed_spec=spec)
        motion = candidate["diagnostics"]["motion_diagnostics"]
        assert core.validate_project(candidate["candidate_ir"], spec)["motion_diagnostics"] == motion
        if pulse in ("Y0", "Y1"):
            assert not motion
        else:
            assert motion[0]["reason"] == "pulse_output_not_supported"
            assert motion[0]["conditions"]["allowed_outputs"] == ["Y0", "Y1"]


@pytest.mark.parametrize("pulse,hz,extra,expected", [
    ("Y2", 100000, {}, None),
    ("Y3", 1000, {}, "pulse_output_not_supported"),
    ("Y0", 1000, {"positioning_module_model": "FX3U-2HSY-ADP"}, "pulse_output_adapter_not_supported_by_model"),
    ("Y1", 1000, {"output_type": "relay"}, "pulse_transistor_output_required"),
])
def test_fx3uc_confirmed_main_unit_does_not_inherit_fx3u_adapter_paths(pulse, hz, extra, expected):
    from plc.core import PLCCore
    spec = _profile(plc_family="FX3UC", **extra)
    core = PLCCore()
    candidate = core.create_program_candidate(_incremental_move(pulse, hz), plc_model="FX3UC", confirmed_spec=spec)
    items = candidate["diagnostics"]["motion_diagnostics"]
    assert items == core.validate_project(candidate["candidate_ir"], spec)["motion_diagnostics"]
    assert [item["reason"] for item in items] == ([expected] if expected else [])
    assert all(item["conditions"]["plc_model"] == "FX3UC" for item in items)


@pytest.mark.parametrize("cpu,pulse,hz", [("FX3U", "Y3", 200001), ("FX3UC", "Y2", 100001)])
def test_frequency_exceeding_every_route_is_rejected_even_before_configuration(cpu, pulse, hz):
    from knowledge.mode import is_references_only
    from plc.core import PLCCore
    from plc.motion_diagnostics import analyze_motion
    core = PLCCore()
    ladder = _incremental_move(pulse, hz)
    spec = _profile(plc_family=cpu, output_type="")
    row, = analyze_motion(ladder["rungs"], cpu, spec)
    assert row["reason"] == "pulse_frequency_outside_selected_output_path_range"
    assert row["severity"] == "error" and row["conditions"]["plc_model"] == cpu
    assert row["operand_index"] == 1 and row["missing_fields"] == []
    if is_references_only():
        candidate = core.create_program_candidate(ladder, plc_model=cpu, confirmed_spec=spec)
        assert candidate["diagnostics"]["motion_diagnostics"] == [row]
        full = core.validate_project(candidate["candidate_ir"], spec)
        assert full["motion_diagnostics"] == [row] and full["status"] == "failed"
    else:
        # The exact owner rejects this literal in the earlier structural pass.
        with pytest.raises(PLCJsonValidationError, match="operand_outside_numeric_range"):
            core.create_program_candidate(ladder, plc_model=cpu, confirmed_spec=spec)
        with pytest.raises(PLCJsonValidationError, match="operand_outside_numeric_range"):
            validate_ladder_full(ladder, cpu, spec)


@pytest.mark.parametrize("opcode,page,pulse,direction", [
    ("PLSY", 377, 2, None), ("DPLSY", 377, 2, None), ("PLSR", 385, 3, None), ("DPLSR", 385, 3, None),
    ("DRVI", 166, 2, 3), ("DDRVI", 166, 2, 3), ("DRVA", 171, 2, 3), ("DDRVA", 171, 2, 3),
    ("ZRN", 154, 3, None), ("DSZR", 143, 2, 3), ("PLSV", 187, 1, 2), ("DPLSV", 187, 1, 2),
])
def test_fx3uc_pulse_roles_have_concrete_manual_evidence(opcode, page, pulse, direction):
    from plc.core import PLCCore
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    definition = DEFAULT_INSTRUCTION_REGISTRY.resolve(opcode, cpu="FX3UC")
    assert definition.contract_coverage()["hardware_applicability"] == "source_verified"
    assert definition.pulse_output.pulse_output_operand_index == pulse
    assert definition.pulse_output.direction_output_operand_index == direction
    assert any(row.get("target_model") == "FX3UC" and row.get("pdf_page") == page
               and "hardware_applicability" in row["verified_fields"] for row in definition.contract_sources)
    args = {"ZRN": ["K1000", "K10", "X1", "Y1"], "DSZR": ["X0", "X1", "Y1", "Y6"],
            "PLSV": ["K1000", "Y1", "Y6"], "DPLSV": ["K1000", "Y1", "Y6"]}.get(opcode)
    if args is None:
        args = ["K1000", "K100", "Y1", "Y6"] if direction is not None else ["K100"] * pulse + ["Y1"]
    args[pulse] = "Y3"
    ladder = _motion_ladder(opcode)
    ladder["rungs"][0]["branches"][0]["outputs"][0]["operands"] = args
    spec = _profile(plc_family="FX3UC")
    core = PLCCore()
    candidate = core.create_program_candidate(ladder, plc_model="FX3UC", confirmed_spec=spec)
    finding, = candidate["diagnostics"]["motion_diagnostics"]
    assert finding["operand_index"] == pulse and finding["reason"] == "pulse_output_not_supported"
    assert core.validate_project(candidate["candidate_ir"], spec)["motion_diagnostics"] == [finding]


def test_documented_path_does_not_infer_absence_or_adapter_count():
    from plc.instruction_constraints import _documented_pulse_output_path
    rule = {"pulse_output_operand_index": 2, "direction_output_operand_index": 3,
            "frequency_operand_index": 1,
            "main_unit": {"pulse_devices": ["Y0", "Y1", "Y2"], "minimum_Hz": 1, "maximum_Hz": 100000},
            "high_speed_output_adapter": {"adapter_count_required": {"Y3": 2},
                                          "minimum_Hz": 1, "maximum_Hz": 200000}}
    values = {"$OPERANDS": ["K1", "K200000", "Y3", "Y6"], "$1": 200000}
    def check(**facts):
        return _documented_pulse_output_path(rule, values, _profile(**facts), "FX3U")
    assert check(modules=[])[0] == "unverified"
    assert check(modules_state="none")[0] == "failed"
    adapter = {"positioning_module_model": "FX3U-2HSY-ADP"}
    assert check(**adapter) == ("unverified", "pulse_output_adapter_quantity_required")
    assert check(**adapter, positioning_module_quantity=1)[0] == "failed"
    assert check(**adapter, positioning_module_quantity=2) == ("failed", "pulse_adapter_direction_output_pair_mismatch")
    values["$OPERANDS"][3] = "Y7"
    assert check(**adapter, positioning_module_quantity=2) == (
        "unverified", "pulse_physical_direction_routing_and_axis_configuration_required")


def _documented_move(spec, pulse, direction, hz, cpu="FX3U"):
    from plc.instruction_constraints import _documented_pulse_output_path
    rule = {"pulse_output_operand_index": 2, "direction_output_operand_index": 3,
            "frequency_operand_index": 1, "software_direction_destinations": ["Y", "M", "S", "D_word_bit"],
            "main_unit": {"pulse_devices": ["Y0", "Y1", "Y2"], "minimum_Hz": 10, "maximum_Hz": 100000},
            "high_speed_output_adapter": {"allowed": cpu == "FX3U", "minimum_Hz": 10, "maximum_Hz": 200000,
                "adapter_count_required": {"Y0": 1, "Y1": 1, "Y2": 2, "Y3": 2},
                "direction_output_pairs": {"Y0": "Y4", "Y1": "Y5", "Y2": "Y6", "Y3": "Y7"}}}
    return _documented_pulse_output_path(rule, {"$OPERANDS": ["K100", f"K{hz}", pulse, direction], "$1": hz},
                                         spec, cpu)


@pytest.mark.parametrize("pulse,correct,incorrect,count", [
    ("Y0", "Y004", "Y10", 1), ("Y1", "Y5", "Y6", 1),
    ("Y2", "Y6", "Y4", 2), ("Y3", "Y7", "M10", 2),
])
def test_adapter_direction_pairs_apply_only_to_the_selected_adapter(pulse, correct, incorrect, count):
    from plc.core import PLCCore
    core = PLCCore()
    spec = _profile(positioning_module_model="FX3U-2HSY-ADP", positioning_module_quantity=count)
    for direction in (correct, incorrect):
        ladder = _motion_ladder("DDRVI", pulse, direction, "K150000")
        candidate = core.create_program_candidate(ladder, plc_model="FX3U", confirmed_spec=spec)
        rows = candidate["diagnostics"]["motion_diagnostics"]
        full = core.validate_project(candidate["candidate_ir"], spec)
        assert rows == full["motion_diagnostics"]
        status, reason = _documented_move(spec, pulse, direction, 150000)
        if direction == correct:
            assert not rows and full["valid"] and status != "failed"
        else:
            row, = rows
            assert status == "failed" and reason == row["reason"] == "pulse_adapter_direction_output_pair_mismatch"
            assert row["severity"] == "error" and row["path"].endswith(".operands[3]")
            assert row["conditions"]["expected_direction_output"] == correct.replace("Y00", "Y")
            assert full["status"] == "failed" and not candidate["diagnostics"]["valid"]


@pytest.mark.parametrize("quantity,expected", [(None, "unverified"), (1, None), (2, "error")])
def test_y2_at_main_unit_speed_can_still_depend_on_adapter_quantity(quantity, expected):
    from plc.core import PLCCore
    spec = _profile(positioning_module_model="FX3U-2HSY-ADP", positioning_module_quantity=quantity)
    core = PLCCore()
    candidate = core.create_program_candidate(_motion_ladder("DDRVI", "Y2", "Y10", "K100000"),
                                              plc_model="FX3U", confirmed_spec=spec)
    rows = candidate["diagnostics"]["motion_diagnostics"]
    assert core.validate_project(candidate["candidate_ir"], spec)["motion_diagnostics"] == rows
    assert [r["severity"] for r in rows] == ([expected] if expected else [])
    if quantity is None:
        assert rows[0]["missing_fields"] == ["positioning_module_quantity"]
        assert _documented_move(spec, "Y2", "Y10", 100000) == ("unverified", "pulse_output_adapter_quantity_required")


@pytest.mark.parametrize("cpu", ["FX3U", "FX3UC"])
@pytest.mark.parametrize("direction", ["Y10", "M10", "S10", "D0.1", "D0", "X1", "Y000"])
def test_main_unit_direction_device_and_physical_wiring_are_separate(cpu, direction):
    from plc.motion_diagnostics import analyze_motion
    spec = _profile(plc_family=cpu, modules_state="none")
    ladder = _motion_ladder(direction=direction)
    rows = analyze_motion(ladder["rungs"], cpu, spec)
    status, reason = _documented_move(spec, "Y0", direction, 2000, cpu)
    if direction in {"D0", "X1", "Y000"}:
        assert rows[0]["severity"] == "error" and status == "failed"
        with pytest.raises(PLCJsonValidationError):
            validate_ladder_full(ladder, cpu, spec)
    else:
        assert validate_ladder_full(ladder, cpu, spec) is ladder and status != "failed"
        if direction == "Y10":
            assert rows == []
        else:
            row, = rows
            assert row["severity"] == "unverified" and row["reason"] == reason
            assert row["missing_fields"] == ["motion_wiring_mapping"] and row["operand_index"] == 3


def test_existing_wiring_text_is_retained_without_certifying_the_physical_connection():
    from plc.motion_diagnostics import analyze_motion
    spec = _profile(modules_state="none", motion_wiring_mapping="M10 to Y6")
    profile = build_hardware_profile(spec)
    assert profile["motion_wiring_mapping"] == "M10 to Y6"
    row, = analyze_motion(_motion_ladder(direction="M10")["rungs"], "FX3U", profile)
    assert row["severity"] == "unverified" and row["missing_fields"] == []


@pytest.mark.parametrize("speed,direction,expected", [
    ("K-200000", "Y7", None), ("K200000", "Y7", None),
    ("K-200001", "Y7", "pulse_frequency_outside_selected_output_path_range"),
    ("K200000", "Y6", "pulse_adapter_direction_output_pair_mismatch"),
])
def test_dplsv_uses_adapter_speed_and_physical_direction(speed, direction, expected):
    from plc.core import PLCCore
    spec = _profile(positioning_module_model="FX3U-2HSY-ADP", positioning_module_quantity=2)
    ladder = _motion_ladder("DPLSV")
    ladder["rungs"][0]["branches"][0]["outputs"][0]["operands"] = [speed, "Y3", direction]
    core = PLCCore()
    candidate = core.create_program_candidate(ladder, plc_model="FX3U", confirmed_spec=spec)
    rows = candidate["diagnostics"]["motion_diagnostics"]
    assert [r["reason"] for r in rows] == ([expected] if expected else [])
    assert core.validate_project(candidate["candidate_ir"], spec)["motion_diagnostics"] == rows


@pytest.mark.parametrize("cpu", ["FX3U", "FX3UC"])
@pytest.mark.parametrize("opcode,lower,upper", [("PLSV", -32768, 32767), ("DPLSV", -100000, 100000)])
def test_signed_variable_speed_endpoints_and_direction_operand(cpu, opcode, lower, upper):
    from plc.core import PLCCore
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    definition = DEFAULT_INSTRUCTION_REGISTRY.resolve(opcode, cpu=cpu)
    assert definition.supports_cpu(cpu) and (definition.min_operands, definition.max_operands) == (3, 3)
    assert [(p.name, p.role.value) for p in definition.operands] == [
        ("frequency", "read"), ("pulse_output", "write"), ("direction_output", "write")]
    assert definition.contract_coverage()["hardware_applicability"] == "source_verified"
    spec = _profile(plc_family=cpu, modules_state="none")
    core = PLCCore()
    for hz in (lower - 1, lower, -1, 0, 1, upper, upper + 1):
        ladder = _motion_ladder(opcode)
        ladder["rungs"][0]["branches"][0]["outputs"][0]["operands"] = [f"K{hz}", "Y0", "Y4"]
        candidate = core.create_program_candidate(ladder, plc_model=cpu, confirmed_spec=spec)
        rows = candidate["diagnostics"]["motion_diagnostics"]
        full = core.validate_project(candidate["candidate_ir"], spec)
        assert rows == full["motion_diagnostics"]
        if hz and lower <= hz <= upper:
            assert not rows and full["valid"]
        else:
            row, = rows
            assert row["reason"] == "pulse_frequency_outside_selected_output_path_range"
            assert row["operand_index"] == 0 and row["severity"] == "error" and full["status"] == "failed"


@pytest.mark.parametrize("opcode,args,index,minimum", [
    ("PLSY", ["K1", "K0", "Y0"], 0, 1), ("DPLSY", ["K1", "K0", "Y0"], 0, 1),
    ("PLSR", ["K10", "K100", "K100", "Y0"], 0, 10), ("DPLSR", ["K10", "K100", "K100", "Y0"], 0, 10),
    ("DRVI", ["K-100", "K10", "Y0", "Y4"], 1, 10), ("DDRVI", ["K-100", "K10", "Y0", "Y4"], 1, 10),
    ("DRVA", ["K100", "K10", "Y0", "Y4"], 1, 10), ("DDRVA", ["K100", "K10", "Y0", "Y4"], 1, 10),
    ("ZRN", ["K10", "K10", "X0", "Y0"], 0, 10), ("ZRN", ["K100", "K10", "X0", "Y0"], 1, 10),
])
def test_positive_frequency_minimum_excludes_zero_and_negative_constants(opcode, args, index, minimum):
    from plc.motion_diagnostics import analyze_motion
    spec = _profile(modules_state="none")
    ladder = _motion_ladder(opcode)
    output = ladder["rungs"][0]["branches"][0]["outputs"][0]
    output["operands"] = list(args)
    assert analyze_motion(ladder["rungs"], "FX3U", spec) == []
    assert validate_ladder_full(ladder, "FX3U", spec) is ladder
    for hz in {-minimum, 0, minimum - 1}:
        output["operands"][index] = f"K{hz}"
        row, = analyze_motion(ladder["rungs"], "FX3U", spec)
        assert row["reason"] == "pulse_frequency_outside_selected_output_path_range"
        assert row["operand_index"] == index and row["conditions"]["minimum_hz"] == minimum
        # A source-owned structural bound can reject the operand before the motion pass.
        with pytest.raises(PLCJsonValidationError):
            validate_ladder_full(ladder, "FX3U", spec)


@pytest.mark.parametrize("direction,expected", [("Y0", "error"), ("Y6", "unverified")])
def test_compact_motion_only_repairs_a_known_conflict(tmp_path, direction, expected):
    from application.ladder_candidate_flow import LadderCandidateFlow
    from application.ladder_model_session import LadderModelSession
    from plc.candidate_service import CandidateService
    flow = LadderCandidateFlow(candidates=CandidateService(), output_dir=tmp_path, plc_model="FX3U",
                               program_name="MAIN", revision=1, previous_ladder=None)
    spec = _profile(modules_state="none") if expected == "error" else _profile()
    flow.bind_specification(spec)
    wire = {"r": [{"b": [{"i": ["NO X0"], "o": [f"DRVI K5000 K2000 Y0 {direction}"]}]}]}
    original = copy.deepcopy(wire)
    flow.assess(wire)
    assert flow.rendered and wire == original and not flow.local_field_repair
    finding, = flow.prepared["motion_diagnostics"]
    assert finding["severity"] == expected
    session = LadderModelSession(phase="confirmed", candidate=flow)
    repair = session._repair()
    if expected == "error":
        assert repair["allowed_rung_ids"] == [1] and repair["action"] == "partial"
        assert repair["diagnostics"][0]["path"] == finding["path"]
    else:
        assert repair is None and flow.issues == [] and session.repairs == 0
        assert finding not in session._program_tool_result().get("advisories", [])
        assert flow.spec["hardware_profile"] == spec["hardware_profile"]


@pytest.mark.parametrize("severity", ["error", "unverified", "warning"])
def test_motion_generation_mcp_saved_web_and_review_agree(tmp_path, source_only_ladder, severity):
    from fastapi.testclient import TestClient
    from application.engineering_session import EngineeringSession
    from application.generation import GenerationDependencies, GenerationRequest, GenerationWorkflow
    from application.session import ProjectSession
    from inspection.engine import run_local_inspection
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    from integrations.web.app import create_app

    ladder = _motion_ladder(direction="Y0" if severity == "error" else "Y6")
    spec = _profile(modules_state="unknown" if severity == "unverified" else "none", modules=[])
    if severity == "warning":
        spec["hardware_profile"]["positioning_module_model"] = "FX3U-2HSY-ADP"
    original = copy.deepcopy(spec)
    workspace = tmp_path / "workspace"
    store = ProjectSession(base_dir=workspace, legacy_dir=tmp_path)
    web_project = store.create_project("Web motion", plc_model="FX3U")["id"]
    store.set_confirmed_spec(web_project, spec)
    web_version, directory = store.prepare_version(web_project)
    workflow = GenerationWorkflow(
        GenerationRequest("positioning", confirmed_context=spec, model_name="offline"), directory,
        dependencies=GenerationDependencies(
            stream_response=lambda *args, **kwargs: ("", json.dumps(ladder)),
            repair_response=lambda *args, **kwargs: pytest.fail("engineering findings entered format repair")))
    result = workflow.run()
    items = result["validation"]["motion_diagnostics"]
    assert [row["severity"] for row in items] == [severity]
    assert items[0]["missing_fields"] == (["modules"] if severity == "unverified" else [])
    if severity == "unverified":
        assert result["validation"]["status"] == severity
    assert bool(result.get("activation_blocked")) == (severity == "error")
    assert result["repair_attempts"] == 0 and spec == original
    saved = store.complete_version(web_project, web_version, result, activate=True)
    assert saved["validation"]["motion_diagnostics"] == items
    assert bool(store.get_project(web_project)["active_version_id"]) == (severity != "error")
    project_id = store.create_project("Motion", plc_model="FX3U")["id"]
    store.set_confirmed_spec(project_id, spec)
    with EngineeringSession(workspace, project_id=project_id, state_dir=tmp_path / "state") as session:
        adapter = LocalMCPToolAdapter(session)
        response = adapter.call_tool("create_program_candidate", {"ladder": ladder}, "motion")
        data = json.loads(response.content[0].text)
        assert not response.is_error, data
        if severity == "error":
            assert data["data"]["motion_diagnostics"] == items
        else:
            assert "motion_diagnostics" not in data["data"]
            assert items[0]["reason"] not in response.content[0].text
        version_id = data["data"]["version_id"]
        version = store.get_version(project_id, version_id)
        assert version["validation"]["motion_diagnostics"] == items
        assert bool(version.get("activation_blocked")) == (severity == "error")
        if severity == "error":
            assert version["lifecycle_status"] == "diagnostic"
            assert not store.get_project(project_id)["active_version_id"]
            with pytest.raises(ValueError, match="不能激活"):
                store.activate_version(project_id, version_id)
        else:
            assert store.get_project(project_id)["active_version_id"] == version_id
        session.version_id = version_id
        before = store.get_project(project_id)
        for tool in ("validate_current_program", "validate_project", "get_diagnostics"):
            response = adapter.call_tool(tool, {}, tool)
            envelope = json.loads(response.content[0].text)
            assert not response.is_error, envelope
            assert envelope["data"]["motion_diagnostics"] == items
            assert envelope["data"]["counts"][severity] == 1
            if severity == "unverified":
                assert envelope["data"]["status"] == "unverified"
    review = run_local_inspection(store.load_ladder(project_id, version_id), confirmed_spec=spec)
    row, = [row for row in review["findings"] if row["category"] == "motion"]
    assert row["motion_diagnostic"] == items[0]
    assert row["json_paths"] == [items[0]["path"]] and not row["fixable"]
    app = create_app(workspace, state_dir=tmp_path / "web", read_only=True, agent_token="test-motion")
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        for project, version in ((project_id, version_id), (web_project, web_version)):
            response = client.get(f"/api/projects/{project}/versions/{version}/diagnostics")
            assert response.status_code == 200, response.text
            assert response.json()["data"]["motion_diagnostics"] == items
    assert store.get_project(project_id) == before


def test_mcp_patch_saves_an_unrelated_coil_edit_with_the_original_missing_fields(tmp_path, source_only_ladder):
    from application.engineering_session import EngineeringSession
    from application.session import ProjectSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    from plc.core import PLCCore
    from plc.ir import build_plc_ir

    store = ProjectSession(base_dir=tmp_path / "workspace", legacy_dir=tmp_path)
    project = store.create_project("Coil edit", plc_model="FX3U")["id"]
    ladder = _motion_ladder(direction="Y4")
    coil = copy.deepcopy(ladder["rungs"][0])
    coil["rung_id"] = 2
    coil["branches"][0]["outputs"] = [{"type": "COIL", "address": "Y10", "label": ""}]
    ladder["rungs"].append(coil)
    program = build_plc_ir(ladder, plc_model="FX3U")
    core = PLCCore()
    original = core.validate_project(program)["motion_diagnostics"]
    version, directory = store.prepare_version(project)
    store.complete_version(project, version, {
        **store._ir_metadata(program), "target_mode": "ladder", "plc_model": "FX3U",
        "artifacts": core.compile_project(program, directory)["artifacts"]})
    coil["branches"][0]["inputs"][0]["address"] = "X2"
    patch = {"operations": [{"operation": "modify_network", "network": "N0002", "ladder": coil}]}
    with EngineeringSession(store.base_dir, project_id=project, state_dir=tmp_path / "state") as session:
        adapter = LocalMCPToolAdapter(session)
        reply = adapter.call_tool("patch_program", {"patch": patch}, "edit")
        assert not reply.is_error, reply.content[0].text
        data = json.loads(reply.content[0].text)["data"]
        assert "motion_diagnostics" not in data and "pulse_output_configuration_required" not in reply.content[0].text
        saved = store.get_version(project, data["version_id"])
        assert saved["parent_version_id"] == version and saved["validation"]["status"] == "unverified"
        assert saved["validation"]["motion_diagnostics"] == original
        assert original[0]["missing_fields"] == ["modules", "output_type"]
        session.version_id = data["version_id"]
        for tool in ("get_diagnostics", "validate_project", "validate_current_program"):
            reply = adapter.call_tool(tool, {}, tool)
            checked = json.loads(reply.content[0].text)["data"]
            assert checked["status"] == "unverified" and checked["motion_diagnostics"] == original


def test_saved_gxw_motion_is_located_against_the_ordered_source(tmp_path):
    from application.engineering_session import EngineeringSession
    from application.session import ProjectSession
    from fastapi.testclient import TestClient
    from inspection.engine import run_local_inspection
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    from integrations.web.app import create_app
    from plc.ir import ir_to_ladder

    workspace = tmp_path / "workspace"
    store = ProjectSession(base_dir=workspace, legacy_dir=tmp_path)
    project = store.create_project("Ordered", plc_model="FX3U")["id"]
    spec = _profile(positioning_module_model="FX3U-2HSY-ADP")
    store.set_confirmed_spec(project, spec)
    with EngineeringSession(workspace, project_id=project, state_dir=tmp_path / "state") as session:
        adapter = LocalMCPToolAdapter(session)
        ladder = _incremental_move("Y3", 200000)
        response = adapter.call_tool("create_program_candidate", {"ladder": ladder}, "save")
        data = json.loads(response.content[0].text)["data"]
        assert not response.is_error and data["delivery"]["actual_format"] == "gxw"
        from plc.core import PLCCore
        original, = PLCCore().create_program_candidate(
            ladder, plc_model="FX3U", confirmed_spec=spec)["diagnostics"]["motion_diagnostics"]
        assert "positioning_module_quantity" not in response.content[0].text
        version = session.version_id = data["version_id"]
        ordered = ir_to_ladder(store.load_program_ir(project, version))
        review = run_local_inspection(ordered, confirmed_spec=spec)
        saved, = [f["motion_diagnostic"] for f in review["findings"] if f["category"] == "motion"]
        assert ".ordered_instructions[" in saved["path"]
        assert store.get_version(project, version)["validation"]["motion_diagnostics"] == [saved]
        for field in ("severity", "reason", "opcode", "operands", "conditions", "missing_fields"):
            assert saved[field] == original[field]
        assert saved["missing_fields"] == ["positioning_module_quantity"]
        for tool in ("validate_current_program", "validate_project", "get_diagnostics"):
            response = adapter.call_tool(tool, {}, tool)
            assert json.loads(response.content[0].text)["data"]["motion_diagnostics"] == [saved]
    app = create_app(workspace, state_dir=tmp_path / "web", read_only=True, agent_token="test-motion")
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        result = client.get(f"/api/projects/{project}/versions/{version}/diagnostics")
        assert result.json()["data"]["motion_diagnostics"] == [saved]


def test_hardware_profile_preserves_motion_interface_and_positioning_module():
    spec = {
        "plc_model": "FX3U",
        "parameters": [
            {
                "id": "motion_control_method",
                "name": "伺服/步进驱动器控制方式",
                "value": "脉冲+方向",
            },
            {
                "id": "positioning_module_model",
                "name": "定位模块/高速输出适配器完整型号",
                "value": "FX3U-2HSY-ADP",
            },
            {
                "id": "positioning_module_quantity",
                "name": "高速输出适配器数量",
                "value": "2",
            },
        ],
    }

    profile = build_hardware_profile(spec)

    assert profile["motion_control_method"] == "pulse"
    assert profile["positioning_module_model"] == "FX3U-2HSY-ADP"
    assert profile["positioning_module_quantity"] == "2"


def test_vfd_and_servo_parameters_do_not_overwrite_each_other():
    spec = {
        "plc_model": "FX3U",
        "parameters": [
            {"id": "drive_model", "name": "VFD drive model", "value": "FR-D740"},
            {
                "id": "control_method",
                "name": "VFD command interface",
                "value": "RS485 Modbus",
            },
            {
                "id": "motion_drive_model",
                "name": "servo drive model",
                "value": "MR-J4",
            },
            {
                "id": "motion_control_method",
                "name": "servo command interface",
                "value": "pulse + direction",
            },
        ],
    }

    profile = build_hardware_profile(spec)

    assert profile["drive_model"] == "FR-D740"
    assert profile["control_method"] == "serial"
    assert profile["motion_drive_model"] == "MR-J4"
    assert profile["motion_control_method"] == "pulse"


def test_analysis_prompt_documents_instruction_aware_motion_questions():
    from application.prompts import ANALYSIS_MOTION_PROMPT, ANALYSIS_MOTION_FAMILY_PROMPTS

    pulse = ANALYSIS_MOTION_FAMILY_PROMPTS["pulse"]
    assert "PLSY/DPLSY/PLSV/DPLSV" in pulse
    assert "输出轴、频率、脉冲数或连续模式" in pulse
    assert "不追加相对/绝对、回零问题" in pulse
    assert "不套用所有定位/回零问题" in ANALYSIS_MOTION_PROMPT



def test_known_operand_count_is_checked_by_existing_registry_validation():
    from application.compact_protocol import expand_compact_ladder, compact_capability_prompt
    from plc.validation import validate_ladder_candidate_structure
    good = {"r":[{"b":[{"i":["NO M0"], "o":["ZRN K1000 K200 X0 Y0"]}]}]}
    ladder = expand_compact_ladder(good, {"plc_model": "FX3U"})
    validate_ladder_candidate_structure(ladder, plc_model="FX3U")
    bad = copy.deepcopy(ladder)
    bad["rungs"][0]["branches"][0]["outputs"][0]["operands"] = ["X0", "X0", "Y0", "K1000", "K200"]
    with pytest.raises(PLCJsonValidationError, match="exactly 4 operands"):
        validate_ladder_candidate_structure(bad, plc_model="FX3U")
    from knowledge.structured_facts import resolve_instruction_contract
    # Exact facts have one owner; the retired prompt snapshot must stay empty.
    assert compact_capability_prompt("FX3U", {}) == ""
    instruction = resolve_instruction_contract({"opcode": "ZRN"}, plc_model="FX3U")
    assert instruction["min_operands"] == instruction["max_operands"] == 4
    assert instruction["native_operand_order"] == ["S1", "S2", "S3", "D"]
    assert [r["name"] for r in instruction["operand_annotations"]] == [
        "return_speed", "creep_speed", "zero_signal", "pulse_output"]
    assert instruction["completion"]["device"] == "M8029"
    assert instruction["completion"]["placement"] == "same_rung_parallel_branch"
    assert instruction["sources"]

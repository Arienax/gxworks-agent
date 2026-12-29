# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import copy

import pytest

from plc.ir import apply_network_patch, build_plc_ir, canonical_sha256
from plc.semantics import infer_semantic_requirements
from plc.static_analysis import trace_upstream


def contact(kind, address, label=""):
    return {"type": kind, "address": address, "label": label}


def compare(expression, label=""):
    return {"type": "BLOCK_INPUT", "expression": expression, "label": label}


def instruction(opcode, operands, label=""):
    return {
        "type": "APP_INSTR",
        "opcode": opcode,
        "operands": operands,
        "label": label,
    }


def coil(address, label=""):
    return {"type": "COIL", "address": address, "label": label}


def timer(address, value, label=""):
    return {"type": "TIMER", "address": address, "value": value, "label": label}


def rung(rung_id, *, inputs=None, outputs=None, header=None, note=""):
    return {
        "rung_id": rung_id,
        "debug_note": note,
        "header_element": header,
        "shared_inputs": [],
        "branches": [
            {
                "branch_id": 1,
                "y_offset_level": 0,
                "inputs": inputs or [],
                "outputs": outputs or [],
            }
        ],
    }


def ladder(*rungs, comments=None):
    return {"device_comments": comments or {}, "rungs": list(rungs)}


def finding_codes(program):
    return [item["code"] for item in program["analysis"]["findings"]]


def test_dependency_graph_supports_forward_and_reverse_root_cause_trace():
    program = build_plc_ir(
        ladder(
            rung(1, inputs=[contact("NO", "X0")], outputs=[coil("M0")]),
            rung(
                2,
                inputs=[contact("NO", "M0")],
                outputs=[instruction("MOV", ["K1", "D0"])],
            ),
            rung(3, header=compare("= D0 K1"), outputs=[coil("Y0")]),
        )
    )

    graph = program["analysis"]["dependency_graph"]
    assert graph["forward"]["X0"] == ["M0"]
    assert "D0" in graph["forward"]["M0"]
    assert graph["forward"]["D0"] == ["Y0"]
    assert any(
        item["device"] == "M0"
        and item["relation"] == "same_scan_write_before_read"
        for item in graph["network_edges"]
    )

    trace = trace_upstream(program["analysis"], "Y0")
    assert set(trace["devices"]) == {"X0", "M0", "D0", "Y0"}
    assert trace["roots"] == ["X0"]


@pytest.mark.parametrize("model,first_scan,reset", [
    ("FX3U", "M8002", "RST"), ("FX3U", "M8002", "ZRST"), ("FX5U", "SM402", "RST")])
def test_first_scan_reset_before_single_coil_is_not_an_output_ownership_conflict(model, first_scan, reset):
    args = ["Y0"] if reset == "RST" else ["Y0", "Y1"]
    data = ladder(rung(1, inputs=[contact("NO", first_scan)], outputs=[instruction(reset, args)]),
                  rung(2, inputs=[contact("NO", "X0")], outputs=[coil("Y0")]))
    program = build_plc_ir(data, plc_model=model)
    assert "MULTIPLE_WRITER" not in finding_codes(program)
    assert len(program["analysis"]["dependency_graph"]["writers"]["Y0"]) == 2


@pytest.mark.parametrize("output_type", ["PLS", "PLF"])
@pytest.mark.parametrize("late", [False, True])
def test_initial_range_reset_with_pulse_coil_respects_scan_order(output_type, late):
    init = rung(1, inputs=[contact("NO", "M8002")], outputs=[instruction("ZRST", ["M10", "M19"])])
    owner = rung(2, inputs=[contact("NO", "X0")], outputs=[{"type": output_type, "address": "M11"}])
    program = build_plc_ir(ladder(owner, init) if late else ladder(init, owner))
    assert ("MULTIPLE_WRITER" in finding_codes(program)) is late


@pytest.mark.parametrize("guard,late", [("NO", True), ("NC", False), ("parallel", False), ("level", False)])
def test_unproven_or_late_initial_reset_keeps_ownership_warning(guard, late):
    inputs = [contact(guard, "M8002")]
    if guard == "parallel":
        inputs = [{"type": "parallel_block", "branches": [[contact("NO", "M8002")], [contact("NO", "X3")]]}]
    elif guard == "level":
        inputs = [contact("NO", "X3")]
    init = rung(2 if late else 1, inputs=inputs, outputs=[instruction("ZRST", ["Y0", "Y1"])])
    owner = rung(1 if late else 2, inputs=[contact("NO", "X0")], outputs=[coil("Y0")])
    data = ladder(owner, init) if late else ladder(init, owner)
    assert "MULTIPLE_WRITER" in finding_codes(build_plc_ir(data))


@pytest.mark.parametrize("kind,opcode,changed", [
    ("NO", "RST", True), ("NO", "SET", False), ("NC", "SET", True), ("NC", "RST", False)])
def test_repeated_guard_finds_only_a_write_that_disables_the_next_branch(kind, opcode, changed):
    data = ladder(rung(1))
    data["rungs"][0]["branches"] = [
        {"branch_id": 1, "inputs": [contact(kind, "M10"), contact("P", "X0")],
         "outputs": [instruction(opcode, ["M10"])]},
        {"branch_id": 2, "inputs": [contact(kind, "M10"), contact("P", "X0")],
         "outputs": [instruction("RST", ["M11"])]},
    ]
    program = build_plc_ir(data)
    matches = [f for f in program["analysis"]["findings"] if f["code"] == "REPEATED_GUARD_INVALIDATED"]
    assert bool(matches) is changed
    if changed:
        assert matches[0]["addresses"] == ["M10"]
        assert matches[0]["rung_ids"] == [1]
        assert any("branches[1].inputs" in path for path in matches[0]["json_paths"])


@pytest.mark.parametrize("mode", ["shared", "unrelated_write", "cancelled_write", "unknown_compare", "oversized"])
def test_repeated_guard_does_not_guess_beyond_its_local_proof(mode):
    data = ladder(rung(1))
    inputs = [contact("NO", "M10")]
    outputs = [instruction("RST", ["M10"])]
    if mode == "shared":
        data["rungs"][0]["shared_inputs"] = inputs
        inputs = []
    elif mode == "unrelated_write":
        outputs = [instruction("RST", ["M12"])]
    elif mode == "cancelled_write":
        outputs.append(instruction("SET", ["M10"]))
    elif mode == "unknown_compare":
        inputs.append(compare("= D0 K1"))
    elif mode == "oversized":
        inputs += [contact("NO", f"X{i:o}") for i in range(11)]
    data["rungs"][0]["branches"] = [
        {"branch_id": 1, "inputs": copy.deepcopy(inputs), "outputs": outputs},
        {"branch_id": 2, "inputs": copy.deepcopy(inputs), "outputs": [instruction("RST", ["M11"])]}]
    assert "REPEATED_GUARD_INVALIDATED" not in finding_codes(build_plc_ir(data))


@pytest.mark.parametrize("model,timer_address,output_type,timer_kind,expected", [
    ("FX3U", "T0", "COIL", "NC", True), ("FX3U", "T200", "COIL", "NC", True),
    ("FX3U", "T250", "COIL", "NC", False), ("FX3U", "T0", "PLS", "NC", False),
    ("FX3U", "T0", "COIL", "NO", False), ("FX5U", "T0", "COIL", "NC", True),
    ("FX3G", "T0", "COIL", "NC", True), ("FX5UC", "T0", "COIL", "NC", True),
    ("Q03UDV", "T0", "COIL", "NC", True), ("FX1N", "T250", "COIL", "NC", False),
    ("L02", "T0", "COIL", "NC", True), ("R04CPU", "T0", "COIL", "NC", True),
])
def test_timer_output_feedback_uses_known_disable_behavior_and_explicit_contacts(model, timer_address, output_type, timer_kind, expected):
    data = ladder(rung(1, inputs=[contact(timer_kind, "M10")], outputs=[timer(timer_address, "K20")]),
                  rung(2, inputs=[contact("NO", timer_address)], outputs=[{"type": output_type, "address": "M10"}]))
    assert ("TIMER_OUTPUT_FEEDBACK" in finding_codes(build_plc_ir(data, plc_model=model))) is expected


def test_timer_feedback_does_not_assume_a_contact_resets_with_another_timer_writer():
    data = ladder(
        rung(1, inputs=[contact("NC", "M10")], outputs=[timer("T0", "K20")]),
        rung(2, inputs=[contact("NO", "X0")], outputs=[timer("T0", "K20")]),
        rung(3, inputs=[contact("NO", "T0")], outputs=[coil("M10")]),
    )
    codes = finding_codes(build_plc_ir(data))
    assert "TIMER_OUTPUT_FEEDBACK" not in codes


@pytest.mark.parametrize("model,source", [
    ("FX3U", "JY997D16601-Rev.R:pdf100,101,102"),
    ("FX5U", "JY997D55801-Rev.AC:pdf138,139,140"),
])
def test_timer_feedback_cites_the_exact_cpu_runtime_source(model, source):
    data = ladder(
        rung(1, inputs=[contact("NC", "M10")], outputs=[timer("T0", "K20")]),
        rung(2, inputs=[contact("NO", "T0")], outputs=[coil("M10")]),
    )
    findings = build_plc_ir(data, plc_model=model)["analysis"]["findings"]
    finding = next(row for row in findings if row["code"] == "TIMER_OUTPUT_FEEDBACK")
    assert finding["evidence"][0] == "timer_disable_resets_contact=" + source


def test_scan_dependencies_are_facts_and_only_explicit_expectation_becomes_warning():
    data = ladder(
        rung(1, inputs=[contact("NO", "M0")], outputs=[coil("Y0")]),
        rung(2, inputs=[contact("NO", "X0")], outputs=[coil("M0")]),
    )
    ordinary = build_plc_ir(data)
    assert any(
        edge["device"] == "M0" and edge["relation"] == "read_before_later_write"
        for edge in ordinary["analysis"]["dependency_graph"]["network_edges"]
    )
    assert "SAME_SCAN_READ_BEFORE_WRITE" not in finding_codes(ordinary)

    contracted = build_plc_ir(
        data,
        analysis_config={
            "same_scan_expectations": [
                {
                    "device": "M0",
                    "reader_network": "N0001",
                    "writer_network": "N0002",
                }
            ]
        },
    )
    assert "SAME_SCAN_READ_BEFORE_WRITE" in finding_codes(contracted)


def test_multiple_set_rst_is_valid_and_hmi_owned_latch_is_not_reported():
    normal = build_plc_ir(
        ladder(
            rung(1, outputs=[instruction("SET", ["M10"])]),
            rung(2, outputs=[instruction("SET", ["M10"])]),
            rung(3, outputs=[instruction("RST", ["M10"])]),
            rung(4, outputs=[instruction("RST", ["M10"])]),
        )
    )
    assert "MULTIPLE_WRITER" not in finding_codes(normal)
    assert "LATCH_WITHOUT_RESET" not in finding_codes(normal)

    hmi_owned = build_plc_ir(
        ladder(
            rung(1, outputs=[instruction("SET", ["M20"], "由 HMI 复位")]),
            comments={"M20": "HMI 保持命令"},
        )
    )
    assert "LATCH_WITHOUT_RESET" not in finding_codes(hmi_owned)

    program_owned = build_plc_ir(
        ladder(rung(1, outputs=[instruction("SET", ["Y0"], "运行保持")]))
    )
    assert "LATCH_WITHOUT_RESET" in finding_codes(program_owned)


def test_mixed_writer_and_unprotected_direction_pair_are_reported():
    data = ladder(
        rung(1, inputs=[contact("NO", "X0")], outputs=[coil("Y0", "正转")]),
        rung(2, inputs=[contact("NO", "X1")], outputs=[instruction("SET", ["Y0"])]),
        rung(
            3,
            inputs=[contact("NO", "X2"), contact("NC", "Y0", "正转互锁")],
            outputs=[coil("Y1", "反转")],
        ),
        comments={"Y0": "正转", "Y1": "反转"},
    )
    program = build_plc_ir(data)
    assert "MULTIPLE_WRITER" in finding_codes(program)
    assert "MUTEX_NOT_ENFORCED" in finding_codes(program)
    assert program["analysis"]["mutex"][0]["source"] == "unambiguous_labels"


def test_edge_first_scan_and_timer_semantics_have_deterministic_findings():
    edge_requirement = infer_semantic_requirements("X0 上升沿，D0 加一")
    edge_program = build_plc_ir(
        ladder(
            rung(
                1,
                inputs=[contact("NO", "X0")],
                outputs=[instruction("INC", ["D0"])],
            )
        ),
        semantic_requirements=edge_requirement,
    )
    assert "EDGE_MISUSE" in finding_codes(edge_program)

    init_program = build_plc_ir(
        ladder(
            rung(
                1,
                inputs=[contact("NO", "M8000", "运行常通")],
                outputs=[instruction("MOV", ["K100", "D100"], "初始化默认参数")],
                note="上电初始化默认参数",
            )
        )
    )
    assert "INIT_VALUE_OVERWRITE_WARNING" in finding_codes(init_program)

    timer_program = build_plc_ir(
        ladder(
            rung(
                1,
                inputs=[contact("P", "X0")],
                outputs=[timer("T0", "K10")],
            )
        )
    )
    assert "TIMER_CANNOT_COMPLETE" in finding_codes(timer_program)


def test_unreachable_and_dead_end_states_respect_explicit_terminal_contract():
    data = ladder(
        rung(
            1,
            inputs=[contact("P", "M8002")],
            outputs=[instruction("MOV", ["K0", "D0"], "初始状态")],
        ),
        rung(
            2,
            header=compare("= D0 K0", "待机"),
            inputs=[contact("P", "X0")],
            outputs=[instruction("MOV", ["K1", "D0"], "进入运行")],
        ),
        rung(
            3,
            header=compare("= D0 K1", "运行"),
            inputs=[contact("NO", "X1")],
            outputs=[instruction("MOV", ["K2", "D0"], "进入停止态")],
        ),
        rung(4, header=compare("= D0 K2", "停止态"), outputs=[coil("Y0")]),
        rung(5, header=compare("= D0 K3", "备用态"), outputs=[coil("Y1")]),
    )
    program = build_plc_ir(
        data,
        analysis_config={"terminal_states": {"D0": [2]}},
    )

    state = program["analysis"]["state_analysis"][0]
    assert state["unreachable_states"] == [3]
    assert state["dead_end_states"] == [3]
    assert state["terminal_states"] == [2]
    assert "UNREACHABLE_STATE" in finding_codes(program)
    assert "DEAD_END_STATE" in finding_codes(program)


def test_network_patch_recomputes_dependency_graph_and_findings():
    program = build_plc_ir(
        ladder(rung(1, inputs=[contact("NO", "X0")], outputs=[coil("M0")])),
        revision=5,
    )
    replacement = copy.deepcopy(program["networks"][0]["ladder"])
    replacement["branches"][0]["outputs"] = [coil("Y0")]
    updated = apply_network_patch(
        program,
        {
            "base_revision": 5,
            "base_ir_sha256": canonical_sha256(program),
            "operations": [
                {
                    "operation": "modify_network",
                    "network": "N0001",
                    "ladder": replacement,
                }
            ],
        },
    )

    assert "M0" not in updated["analysis"]["dependency_graph"]["nodes"]
    assert updated["analysis"]["dependency_graph"]["forward"]["X0"] == ["Y0"]


def test_grouped_edges_keep_mixed_paths_feedback_and_verify_older_graphs(monkeypatch):
    from plc import static_analysis as static
    from plc.ir import PLCIRValidationError, validate_plc_ir

    source = ladder(
        rung(1, inputs=[contact("NO", "X0")], outputs=[coil("M0")]),
        rung(2, inputs=[contact("NO", "M0")], outputs=[instruction("BMOV", ["D0", "D2", "K4"])]),
        rung(3, header=compare("= D5 K1"), outputs=[coil("Y0")]))
    old = build_plc_ir(source)
    before = old["analysis"]["dependency_graph"]
    assert "device_edge_groups" not in before
    monkeypatch.setattr(static, "_MAX_EXPLICIT_PAIRS", 8)
    new = build_plc_ir(source)
    graph = new["analysis"]["dependency_graph"]
    assert graph["adjacency_encoding"] == "explicit_plus_groups"
    assert len(graph["device_edges"]) == 2
    assert static.dependency_edge_count(new["analysis"]) == len(before["device_edges"])
    for device in graph["nodes"]:
        assert static.adjacent_devices(graph, {device}) == set(before["forward"].get(device, ()))
        assert static.adjacent_devices(graph, {device}, reverse=True) == set(before["reverse"].get(device, ()))
        for depth in range(5):
            full = trace_upstream(before, device, max_depth=depth)
            grouped = trace_upstream(graph, device, max_depth=depth)
            for key in ("devices", "roots", "layers"):
                assert full[key] == grouped[key]
    assert trace_upstream(graph, "Y0")["edge_groups"][0]["network"] == "N0002"
    validate_plc_ir(new, validate_ladder=False)
    validate_plc_ir(old, validate_ladder=False)
    for key, action in [
        ("device_edges", lambda value: value[1].update(precision="approximate")),
        ("reverse", lambda value: value["D3"].pop()),
        ("forward", lambda value: value["D0"].pop()),
        ("writers", lambda value: value["D4"][0].update(reads=["D1"])),
        ("network_edges", lambda value: value.pop()),
    ]:
        changed = copy.deepcopy(old)
        action(changed["analysis"]["dependency_graph"][key])
        with pytest.raises(PLCIRValidationError, match="analysis"):
            validate_plc_ir(changed, validate_ladder=False)


def test_large_block_graph_does_not_repeat_addresses_or_materialize_all_pairs():
    import json
    from plc.static_analysis import build_device_dependency_graph, dependency_edge_count

    graph = build_device_dependency_graph([{
        "id": "N0001", "order": 0, "rung_id": 1,
        "reads": ["M0"] + [f"D{i}" for i in range(1024)],
        "writes": [f"D{i + 2000}" for i in range(1024)],
        "instructions": [{"op": "LD", "args": ["M0"]}, {"op": "BMOV", "args": ["D0", "D2000", "K1024"]}]}])
    assert dependency_edge_count({"dependency_graph": graph}) == 1025 * 1024
    assert not graph["device_edges"]
    assert len(json.dumps(graph)) < 500_000
    assert "D1023" in graph["writer_read_groups"][graph["writers"]["D3023"][0]["read_group"]]
    assert set(trace_upstream(graph, "D3023")["roots"]) == {"M0", *(f"D{i}" for i in range(1024))}

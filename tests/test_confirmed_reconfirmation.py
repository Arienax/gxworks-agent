# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Repeated confirmation must preserve the edited wiring through actual delivery."""
import copy
import json
from types import SimpleNamespace

import pytest

from responses_fixture import chat_body, chat_stream

from tests.test_context_compiler import wire_context

from plc.specification.confirmed import build_review_draft, canonicalize_confirmed_spec, validate_spec_draft
from test_confirmed_compatibility import _truth_table, operator_spec, profile_for


def _save_and_confirm_spec(client, url, headers, document, changes, *, version_id=None):
    saved = client.patch(url, headers=headers, json={
        "changes": changes, "expected_revision": document["draft_revision"],
    })
    assert saved.status_code == 200, saved.text
    confirmed = client.post(url + "/confirm", headers=headers, json={
        "expected_revision": saved.json()["draft_revision"], "version_id": version_id,
    })
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


@pytest.mark.parametrize("contact,active", [("常开", 1), ("常闭", 0)])
@pytest.mark.parametrize("reverse", [False, True])
def test_http_unbound_analysis_split_confirmation_save_and_regeneration(tmp_path, contact, active, reverse):
    from fastapi.testclient import TestClient
    from integrations.web.app import create_app
    from application.workbench import WorkbenchService
    from application.confirmed_generation_context import project_confirmed_specification
    from plc.specification.conditions import generation_input_conditions
    from model_runtime.provider import TextDelta, SystemMessage
    from test_web_api import ORIGIN, _complete, offline_runtime_profile
    from test_spec_choice_metadata import ENTRY_FIXTURE
    from plc.ir import ir_to_ladder

    class Provider:
        profile = offline_runtime_profile("offline-entry-replay")

        def __init__(self):
            self.requests = []
            self.stop_address = "X0"

        def stream(self, request):
            self.requests.append(request)
            if request.response_contract.name == "analysis":
                assert len(self.requests) == 1
                payload = ENTRY_FIXTURE["analysis"]
            else:
                prompt = next(m.content for m in request.messages if isinstance(m, SystemMessage))
                document = wire_context(request.messages)
                projected = document['confirmed_spec']
                stop = next((b for b in projected["io_bindings"] if b.get("role") == "stop"), None)
                assert not projected.get("execution_semantics")
                facts = generation_input_conditions(projected["io_bindings"])
                source_edit = request.response_contract.name == "gxw_existing_edit"
                if source_edit:
                    assert document["output_contract"]["tool"] == "patch_program"
                    delivered = document["input_conditions"]
                else:
                    delivered, _ = json.JSONDecoder().raw_decode(prompt.split("# Settled input predicates (not a new requirement)\n", 1)[1])
                inputs = [{"or": [["NO X1"], ["NO Y0"]]}]
                if self.stop_address is None:
                    assert stop is None
                    assert not any(p.get("role") == "stop" for p in delivered["level_predicates"])
                else:
                    assert stop["address"] == self.stop_address and stop["active_level"] == active
                    predicate = next(p for p in delivered["level_predicates"] if p.get("role") == "stop")
                    expected = ("NC " if active else "NO ") + self.stop_address
                    assert predicate["run_permit_when"] == expected
                    assert predicate["active_when"] == ("NO " if active else "NC ") + self.stop_address
                    assert predicate in facts["level_predicates"]
                    inputs.append(expected)
                payload = {"r": [{"b": [{"i": inputs, "o": ["COIL Y0"]}]}]}
                if source_edit:
                    rows = document["current_model"]["networks"][0]["raw_instructions"]
                    contact, = [row for row in rows if row["op"] in {"AND", "ANI"}]
                    assert contact["args"] == (["X0"] if self.stop_address else ["X2"])
                    assert contact["op"] == ("ANI" if active else "AND")
                    edit = {"operation": "delete", "record_index": contact["record_index"]}
                    if self.stop_address:
                        edit.update(operation="replace", instructions=[
                            {"op": contact["op"], "args": [self.stop_address]}])
                    payload = {"summary": "Update stop contact", "arguments": {"patch": {"instruction_edits": [edit]}}}
                elif request.response_contract.name != "compact_ladder":
                    # Regeneration with a saved version enters the existing edit
                    # protocol, which requests ladder_v1 rather than compact JSON.
                    from application.compact_protocol import expand_compact_ladder
                    payload = expand_compact_ladder(payload)
                    payload.update(mode="partial", delete_rung_ids=[])
            yield TextDelta(json.dumps(payload, ensure_ascii=False))

    provider = Provider()
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state", model_factory=lambda: (provider, provider.profile))
    app = create_app(service.store.base_dir, state_dir=service.state_dir, service=service, origin=ORIGIN)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", headers=headers, json={"name": "split input entry", "plc_model": "FX3U"}).json()["id"]
        _complete(client, service, client.post("/api/jobs", headers=headers, json={
            "kind": "analysis", "project_id": pid, "request_id": "entry-analysis", "analysis_mode": "direct", "text": ENTRY_FIXTURE["request"]}))
        assert len(provider.requests) == 1
        url = f"/api/projects/{pid}/spec-document"
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        document = response.json()
        draft = document["draft"]
        assert draft["io_table"] == [] and not draft.get("io_bindings")
        parameters = [
            {**p, "value": contact if p["id"] == "stop_button_polarity" else ENTRY_FIXTURE["answers"][p["id"]],
             "source": "user"}
            for p in draft["parameters"]
        ]
        if reverse:
            parameters.reverse()
        saved = _save_and_confirm_spec(client, url, headers, document, [
            {"section": "parameters", "value": parameters},
        ])
        assert len(provider.requests) == 1
        assert service.projects.raw_project(pid)["confirmed_spec"] == saved["confirmed_spec"]
        for repeat in range(2):
            if repeat:
                stop_row = next(r for r in saved["draft"]["io_table"] if r["binding_id"] == "stop_button")
                saved = _save_and_confirm_spec(client, url, headers, saved, [
                    {"section": "io_table", "id": stop_row["id"], "value": {"address": "X2"}},
                ], version_id=generation["version_id"])
                provider.stop_address = "X2"
            _, generation = _complete(client, service, client.post("/api/jobs", headers=headers, json={
                "kind": "generation", "project_id": pid, "request_id": f"entry-generate-{repeat}",
                "text": "按确认规格生成"}))
            assert generation["status"] == "saved", json.dumps(generation, ensure_ascii=False)
            ladder = ir_to_ladder(service.projects.program(pid, generation["version_id"]))
            _truth_table(ladder, "NO" if active else "NC", addresses=("X1", provider.stop_address, "Y0"))
        assert len(provider.requests) == 3
        stop_row = next(r for r in saved["draft"]["io_table"] if r["binding_id"] == "stop_button")
        _save_and_confirm_spec(client, url, headers, saved, [
            {"section": "io_table", "id": stop_row["id"], "remove": True},
        ], version_id=generation["version_id"])
        projected = project_confirmed_specification(service.projects.raw_project(pid)["confirmed_spec"])
        assert all(b.get("role") != "stop" for b in projected["io_bindings"])
        assert all(p.get("role") != "stop" for p in generation_input_conditions(projected["io_bindings"])["level_predicates"])
        assert len(provider.requests) == 3
        provider.stop_address = None
        _, after_delete = _complete(client, service, client.post("/api/jobs", headers=headers, json={
            "kind": "generation", "project_id": pid, "request_id": "entry-generate-removed",
            "text": "删除停止输入后按当前规格重新生成"}))
        assert after_delete["status"] == "saved" and len(provider.requests) == 4
        program = service.projects.program(pid, after_delete["version_id"])
        assert not {"X0", "X2"} & set(program["io_map"])
        # Editing retains historical comments; a declared-only comment is not
        # a resurrected physical binding or a runnable input reference.
        assert all(not {"X0", "X2"} & set(network["reads"] + network["writes"])
                   for network in program["networks"])


@pytest.mark.parametrize("contact", ["常开", "常闭"])
def test_combined_contact_answer_never_reverts_direct_table_edit(contact):
    from test_spec_choice_metadata import _analysis
    spec = build_review_draft(_analysis())
    for p, value in zip(spec["parameters"], ["X0", f"X1，{contact}", "Y0"]):
        p.update(value=value, source="user")
    canonical = canonicalize_confirmed_spec(spec)
    next(row for row in canonical["io_table"] if row["address"] == "X1")["address"] = "X3"
    result = canonicalize_confirmed_spec(canonical)
    assert {r["address"] for r in result["io_table"]} == {"X0", "X3", "Y0"}
    assert result["parameters"][0]["value"] == f"X3，{contact}"
    assert next(b for b in result["io_bindings"] if b["role"] == "stop")["address"] == "X3"
    assert not validate_spec_draft(result)["errors"]
    assert canonicalize_confirmed_spec(result) == result


def test_contact_polarity_edit_and_table_address_edit_are_independent():
    from test_spec_choice_metadata import _analysis
    spec = build_review_draft(_analysis())
    for p, value in zip(spec["parameters"], ["X0", "X1，常闭", "Y0"]):
        p.update(value=value, source="user")
    canonical = canonicalize_confirmed_spec(spec)
    next(row for row in canonical["io_table"] if row["address"] == "X1")["address"] = "X3"
    canonical["parameters"][0]["value"] = "X1，常开"
    result = canonicalize_confirmed_spec(canonical)
    assert result["parameters"][0]["value"] == "X3，常开"
    # Conversely a new address explicitly entered in the answer is not stale.
    result["parameters"][0]["value"] = "X4，常闭"
    changed = canonicalize_confirmed_spec(result)
    assert changed["parameters"][0]["value"] == "X4，常闭"
    assert {r["address"] for r in changed["io_table"]} == {"X0", "X4", "Y0"}


@pytest.mark.parametrize("combined", [True, False])
def test_deleted_row_is_not_recreated_or_forwarded_from_persisted_binding(combined):
    spec = operator_spec()
    if combined:
        spec["parameters"][1]["value"] = "X1，常闭"
    canonical = canonicalize_confirmed_spec(spec)
    canonical["io_table"] = [r for r in canonical["io_table"] if r["address"] != "X1"]
    result = canonicalize_confirmed_spec(canonical)
    assert {r["address"] for r in result["io_table"]} == {"X0", "Y0"}
    assert all(b["address"] != "X1" for b in result["io_bindings"])
    assert all(p.get("id") != "stop_input" for p in result["parameters"])
    assert canonicalize_confirmed_spec(result) == result


def test_shared_physical_address_aliases_follow_the_bound_row_without_stale_copy():
    from plc.specification.bindings import bind_answers
    params = [{"id": key, "name": key, "value": "X0", "source": "user",
               "io_binding": {"binding_id": key, "kind": "X"}}
              for key in ("motor1_enable", "motor2_enable")]
    rows, _, bindings, _ = bind_answers([], params)
    assert len(rows) == 1 and len(bindings) == 2
    rows[0]["address"] = "X2"
    rows, _, bindings, _ = bind_answers(rows, [], bindings)
    assert {b["address"] for b in bindings} == {"X2"}
    assert bind_answers(rows, [], bindings)[2] == bindings


def test_deleting_all_rows_does_not_preserve_an_old_active_binding_list():
    canonical = canonicalize_confirmed_spec(operator_spec())
    canonical["io_table"] = []
    result = canonicalize_confirmed_spec(canonical)
    assert result["io_table"] == [] and not result.get("io_bindings")
    assert canonicalize_confirmed_spec(result) == result


def test_reanalysis_reuses_confirmed_binding_answers_not_new_model_defaults():
    from test_spec_choice_metadata import _analysis
    spec = build_review_draft(_analysis())
    for p, value in zip(spec["parameters"], ["X0", "X1，常闭", "Y0"]):
        p.update(value=value, source="user")
    canonical = canonicalize_confirmed_spec(spec)
    next(r for r in canonical["io_table"] if r["address"] == "X0")["address"] = "X2"
    canonical = canonicalize_confirmed_spec(canonical)
    analysis = _analysis()
    analysis["missing_info"][0].update(question="Start input address?", default="X4")
    analysis["missing_info"].append({"id": "unconfirmed_input", "question": "Which input resets the counter?",
                                     "default": "X5", "required": True})
    draft = build_review_draft(analysis, canonical)
    values = {p["id"]: p["value"] for p in draft["parameters"]}
    assert values["start_input"] == "X2"
    assert values["stop_input"] == "X1，常闭" and values["output_coil"] == "Y0"
    assert values["unconfirmed_input"] == ""
    # The suggestion is still shown as a suggestion; it has not overwritten the
    # answer the user already confirmed in the previous revision.
    start = next(p for p in draft["parameters"] if p["id"] == "start_input")
    assert start["suggested_default"] == "X4"


def test_reanalysis_cannot_undo_a_confirmed_address_with_an_old_suggestion():
    from test_spec_choice_metadata import _analysis
    draft = build_review_draft(_analysis())
    for p, value in zip(draft["parameters"], ["X0", "X1，常闭", "Y0"]):
        p.update(value=value, source="user")
    canonical = canonicalize_confirmed_spec(draft)
    next(r for r in canonical["io_table"] if r["address"] == "X0")["address"] = "X2"
    canonical = canonicalize_confirmed_spec(canonical)
    review = build_review_draft(_analysis(), canonical)
    final = canonicalize_confirmed_spec(review)
    assert {r["address"] for r in final["io_table"]} == {"X2", "X1", "Y0"}
    assert all(r["source"] == "user" for r in final["io_table"])
    assert {b["binding_id"]: b["address"] for b in final["io_bindings"]} == {
        b["binding_id"]: b["address"] for b in canonical["io_bindings"]}
    assert canonicalize_confirmed_spec(final) == final


def _explicit_io_reanalysis_fixture():
    from application.analysis_results import _normalize_analysis_result
    request = """I/O 约定：
X001：启动按钮
X003：停止按钮
Y000：输送带
"""
    analysis = _normalize_analysis_result(
        {"summary": "fixture", "approaches": [], "missing_info": [], "suggested_io": {}},
        "FX3U", request,
    )
    return request, canonicalize_confirmed_spec(build_review_draft(analysis))


def _reanalyze_explicit_io(request, previous):
    from application.analysis_results import _normalize_analysis_result
    analysis = _normalize_analysis_result(
        {
            "summary": "fixture", "approaches": [], "missing_info": [],
            "suggested_io": {
                "X": {"X001": "启动按钮", "X003": "停止按钮"},
                "Y": {"Y000": "输送带"},
            },
        },
        "FX3U", request, previous,
    )
    return canonicalize_confirmed_spec(build_review_draft(analysis, previous))


def test_reanalysis_does_not_undo_direct_io_address_edit():
    from plc.specification.confirmed import preserve_io_user_edits
    request, spec = _explicit_io_reanalysis_fixture()
    before = copy.deepcopy(spec)
    next(r for r in spec["io_table"] if r["address"] == "X1")["address"] = "X20"
    spec = canonicalize_confirmed_spec(preserve_io_user_edits(before, spec))
    assert "X1" in spec["io_user_overrides"]["removed_addresses"]
    result = _reanalyze_explicit_io(request, spec)
    assert "X20" in {r["address"] for r in result["io_table"]}
    assert "X1" not in {r["address"] for r in result["io_table"]}


def test_reanalysis_does_not_undo_direct_io_address_and_label_edit():
    from plc.specification.confirmed import preserve_io_user_edits
    request, spec = _explicit_io_reanalysis_fixture()
    before = copy.deepcopy(spec)
    row = next(r for r in spec["io_table"] if r["address"] == "X1")
    row.update(address="X20", label="操作台启动")
    spec = canonicalize_confirmed_spec(preserve_io_user_edits(before, spec))
    result = _reanalyze_explicit_io(request, spec)
    assert {r["address"]: r["label"] for r in result["io_table"]}["X20"] == "操作台启动"
    assert "X1" not in {r["address"] for r in result["io_table"]}


def test_reanalysis_does_not_resurrect_deleted_confirmed_io_row():
    from plc.specification.confirmed import preserve_io_user_edits
    request, spec = _explicit_io_reanalysis_fixture()
    before = copy.deepcopy(spec)
    spec["io_table"] = [r for r in spec["io_table"] if r["address"] != "X1"]
    spec = canonicalize_confirmed_spec(preserve_io_user_edits(before, spec))
    assert "X1" in spec["io_user_overrides"]["removed_addresses"]
    result = _reanalyze_explicit_io(request, spec)
    assert "X1" not in {r["address"] for r in result["io_table"]}
    assert {"X3", "Y0"}.issubset({r["address"] for r in result["io_table"]})


def test_deleted_model_suggested_io_row_stays_deleted_on_reanalysis():
    from application.analysis_results import _normalize_analysis_result
    from plc.specification.confirmed import preserve_io_user_edits
    first = _normalize_analysis_result(
        {
            "summary": "fixture", "approaches": [], "missing_info": [],
            "suggested_io": {"M": {"M10": "模型内部状态"}},
        },
        "FX3U", "运行控制",
    )
    spec = canonicalize_confirmed_spec(build_review_draft(first))
    before = copy.deepcopy(spec)
    spec["io_table"] = [r for r in spec["io_table"] if r["address"] != "M10"]
    spec = canonicalize_confirmed_spec(preserve_io_user_edits(before, spec))
    second = _normalize_analysis_result(
        {
            "summary": "fixture", "approaches": [], "missing_info": [],
            "suggested_io": {"M": {"M10": "模型内部状态"}},
        },
        "FX3U", "继续分析", spec,
    )
    result = canonicalize_confirmed_spec(build_review_draft(second, spec))
    assert "M10" not in {r["address"] for r in result["io_table"]}


def test_user_readding_removed_address_clears_tombstone():
    from plc.specification.confirmed import preserve_io_user_edits
    _request, spec = _explicit_io_reanalysis_fixture()
    before = copy.deepcopy(spec)
    spec["io_table"] = [r for r in spec["io_table"] if r["address"] != "X1"]
    spec = canonicalize_confirmed_spec(preserve_io_user_edits(before, spec))
    assert "X1" in spec["io_user_overrides"]["removed_addresses"]
    before = copy.deepcopy(spec)
    spec["io_table"].append({"kind": "X", "address": "X1", "label": "重新启用", "source": "user"})
    spec = canonicalize_confirmed_spec(preserve_io_user_edits(before, spec))
    assert "io_user_overrides" not in spec or "X1" not in spec["io_user_overrides"].get("removed_addresses", [])


def test_reanalysis_does_not_overwrite_user_edited_label_at_same_address():
    request, spec = _explicit_io_reanalysis_fixture()
    next(r for r in spec["io_table"] if r["address"] == "Y0")["label"] = "主输送带"
    spec = canonicalize_confirmed_spec(spec)
    result = _reanalyze_explicit_io(request, spec)
    assert next(r for r in result["io_table"] if r["address"] == "Y0")["label"] == "主输送带"


def test_same_address_new_row_does_not_reactivate_deleted_owner():
    canonical = canonicalize_confirmed_spec(operator_spec())
    canonical["io_table"] = [r for r in canonical["io_table"] if r["address"] != "X0"]
    canonical["io_table"].append({"kind": "X", "address": "X0", "label": "Reset input",
                                   "binding_id": "new_reset_input", "source": "user"})
    final = canonicalize_confirmed_spec(canonical)
    assert all(b["role"] != "start" for b in final["io_bindings"])


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("contact", ["常开", "常闭"])
def test_http_reconfirmation_after_address_edit_outputs_the_new_wiring(tmp_path, streaming, contact):
    from fastapi.testclient import TestClient
    from integrations.web.app import create_app
    from application.workbench import WorkbenchService
    from model_runtime.provider import OpenAICompatibleProvider
    from test_web_api import ORIGIN, _complete, offline_runtime_profile
    from test_spec_choice_metadata import _analysis
    from plc.ir import ir_to_ladder
    calls = []

    class Endpoint:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        def with_options(self, **_options):
            return self

        def create(self, **params):
            calls.append(copy.deepcopy(params))
            assert len(calls) == 1
            projected = wire_context(params['messages'])['confirmed_spec']
            bindings = {b["role"]: b["address"] for b in projected["io_bindings"]}
            assert bindings == {"start": "X0", "stop": "X3", "output": "Y0"}
            assert next(p["value"] for p in projected["parameters"] if p["id"] == "stop_input") == f"X3，{contact}"
            stop_term = "NC X3" if contact == "常开" else "NO X3"
            raw = json.dumps({"r": [{"s": None, "b": [{"i": [stop_term,
                         {"or": [["NO X0"], ["NO Y0"]]}], "o": ["COIL Y0"]}]}]})
            if params["stream"]:
                return chat_stream(chat_body(raw), *({"content": char} for char in raw))
            return chat_body(raw)

    profile = profile_for("json_object", streaming=streaming)
    provider = OpenAICompatibleProvider(profile, "offline-fixture-key", client=Endpoint())
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state",
                               model_factory=lambda: (provider, {"model": profile["model"]}))
    app = create_app(service.store.base_dir, state_dir=service.state_dir, service=service,
                     origin=ORIGIN)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", headers=headers, json={"name": "reconfirmation fixture"}).json()["id"]
        spec = build_review_draft(_analysis())
        for p, value in zip(spec["parameters"], ["X0", f"X1，{contact}", "Y0"]):
            p.update(value=value, source="user")
        first = client.put(f"/api/projects/{pid}/spec", headers=headers,
                           json={"spec": spec, "expected_hash": None}).json()
        assert first["valid"] and calls == []
        next(r for r in first["spec"]["io_table"] if r["address"] == "X1")["address"] = "X3"
        second = client.put(f"/api/projects/{pid}/spec", headers=headers,
                            json={"spec": first["spec"], "expected_hash": first["hash"]}).json()
        assert second["valid"] and calls == []
        assert {r["address"] for r in second["spec"]["io_table"]} == {"X0", "X3", "Y0"}
        _, output = _complete(client, service, client.post("/api/jobs", headers=headers, json={
            "kind": "generation", "project_id": pid, "request_id": "reconfirmed-once",
            "text": "按确认规格生成", "response_language": "zh-CN"}))
        assert output["status"] == "saved" and len(calls) == 1
        vid = output["version_id"]
        _truth_table(ir_to_ladder(service.projects.program(pid, vid)),
                     "NO" if contact == "常开" else "NC", addresses=("X0", "X3", "Y0"))
        for artifact in ("json", "ir", "svg", "program_csv", "comment_csv"):
            assert service.projects.artifact(pid, vid, artifact).stat().st_size > 0


# Locked-spec regenerate intent
import pytest

from application.request_intent import _is_regenerate_locked_spec_request


@pytest.mark.parametrize(
    "text",
    [
        "重新生成",
        "请重新生成程序",
        "再次生成方案",
        "重试生成一次！",
        "重新按当前已确认规格生成",
    ],
)
def test_plain_regenerate_commands_reuse_locked_spec(text):
    assert _is_regenerate_locked_spec_request(text)


@pytest.mark.parametrize(
    "text",
    [
        "重新生成，并把X3改成急停",
        "重新分析需求",
        "生成一个新的多段速方案",
        "把控制方式改成RS-485后重新生成",
    ],
)
def test_requirement_changes_are_not_treated_as_plain_regenerate_commands(text):
    assert not _is_regenerate_locked_spec_request(text)


def test_http_known_address_polarity_survives_save_edit_and_generation(tmp_path):
    """Screenshot-shaped answers reach real HTTP storage/artifact paths, not a live PLC."""
    from fastapi.testclient import TestClient
    from integrations.web.app import create_app
    from application.workbench import WorkbenchService
    from model_runtime.provider import TextDelta, SystemMessage
    from test_web_api import ORIGIN, _complete, offline_runtime_profile
    from plc.ir import ir_to_ladder

    declarations = """FX3U。这里只验证启停输入与保持输出的绑定，其他行是已声明接口。
X001：启动按钮
X003：停止按钮
D0：Vision Sensor 分类结果
Y000：Entry conveyor
Y002：Exit conveyor
Y003：Sorter 1 turn
Y004：Sorter 1 belt
Y005：Sorter 2 turn
Y006：Sorter 2 belt
Y007：Sorter 3 turn
Y010：Sorter 3 belt
启动时保持Y000，停止时释放。"""
    answers = {
        "start_polarity": "常开（按下为 ON）", "stop_polarity": "常闭（按下为 OFF）",
        "classification_zero": "D0=0 表示无料，1~9表示分类结果",
    }

    class Provider:
        profile = offline_runtime_profile("offline-binding-fixture")

        def __init__(self):
            self.requests = []

        def stream(self, request):
            self.requests.append(request)
            if request.response_contract.name == "analysis":
                assert len(self.requests) == 1
                payload = {
                    "summary": "确认输入极性，启动保持输出，停止释放输出。",
                    "approaches": [{
                        "approach_id": "self_hold", "name": "直接自保持",
                        "description": "使用已确认的启停输入控制入口输送带。",
                        "pros": "", "cons": "", "generation_guide": "",
                        "decision_basis": [],
                        "implementation_semantics": [
                            {"kind": "structure", "status": "required", "value": "direct_logic"},
                            {"kind": "structure", "status": "required", "value": "self_hold"},
                        ],
                    }],
                    "missing_info": [
                        {"id": key, "question": f"{address} {label}的触点极性是？", "required": True,
                         "options": ["常开（按下为 ON）", "常闭（按下为 OFF）"],
                         "io_binding": {"binding_id": f"operator.{role}", "kind": "X", "role": role, "label": label}}
                        for key, address, role, label in (
                            ("start_polarity", "X001", "start", "启动按钮"),
                            ("stop_polarity", "X003", "stop", "停止按钮"),
                        )
                    ] + [{"id": "classification_zero", "question": "D0=0 时的含义？", "required": True,
                          "io_binding": {"binding_id": "vision.classification", "kind": "D", "label": "Vision Sensor 分类结果"}}],
                    "suggested_io": {},  # Core must preserve the user's declared rows even when the model omits them.
                }
            else:
                assert len(self.requests) == 2
                prompt = next(m.content for m in request.messages if isinstance(m, SystemMessage))
                projected = wire_context(request.messages)['confirmed_spec']
                rows = {r["address"]: r["label"] for r in projected["io_table"]}
                assert len(rows) == 11
                assert {"X1", "X5", "Y10", "D0"} <= rows.keys() and "X3" not in rows
                assert rows["X5"] == "停机输入" and rows["Y10"] == "Sorter 3 belt"
                # role is optional: a binding the model declared without a role hint
                # keeps its identity but carries no role, so only role-bearing rows
                # take part in the projection the assertions below check.
                bindings = {b["role"]: b for b in projected["io_bindings"] if b.get("role")}
                assert bindings["start"]["address"] == "X1" and bindings["start"]["active_level"] == 1
                assert bindings["stop"]["address"] == "X5" and bindings["stop"]["active_level"] == 0
                assert {p["id"]: p["value"] for p in projected["parameters"]} == answers
                assert "NO X5" in prompt.split("# Settled input predicates", 1)[1]
                payload = {"r": [{"b": [{"i": [{"or": [["NO X1"], ["NO Y0"]]}, "NO X5"], "o": ["COIL Y0"]}]}]}
            yield TextDelta(json.dumps(payload, ensure_ascii=False))

    provider = Provider()
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state",
                               model_factory=lambda: (provider, provider.profile))
    app = create_app(service.store.base_dir, state_dir=service.state_dir, service=service,
                     origin=ORIGIN)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", headers=headers, json={"name": "极性绑定回归"}).json()["id"]
        _complete(client, service, client.post("/api/jobs", headers=headers, json={
            "kind": "analysis", "project_id": pid, "request_id": "analyze-polarities",
            "text": declarations, "response_language": "zh-CN"}))
        url = f"/api/projects/{pid}/spec-document"
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        document = response.json()
        draft = document["draft"]
        assert len(draft["io_table"]) == 11
        assert all(p["value"] == "" for p in draft["parameters"])
        first = _save_and_confirm_spec(client, url, headers, document, [
            {"section": "parameters", "id": p["id"], "value": {"value": answers[p["id"]], "source": "user"}}
            for p in draft["parameters"]
        ])
        assert len(provider.requests) == 1
        stop_row = next(r for r in first["draft"]["io_table"] if r["address"] == "X3")
        _save_and_confirm_spec(client, url, headers, first, [
            {"section": "io_table", "id": stop_row["id"], "value": {"address": "X005", "label": "停机输入"}},
        ])
        assert len(provider.requests) == 1
        _, output = _complete(client, service, client.post("/api/jobs", headers=headers, json={
            "kind": "generation", "project_id": pid, "request_id": "generate-polarities",
            "text": "按确认规格生成", "response_language": "zh-CN"}))
        assert output["status"] == "saved" and len(provider.requests) == 2
        vid = output["version_id"]
        ladder = ir_to_ladder(service.projects.program(pid, vid))
        _truth_table(ladder, "NC", addresses=("X1", "X5", "Y0"))
        assert ladder["device_comments"]["X1"] == "启动按钮"
        assert ladder["device_comments"]["X5"] == "停机输入"
        assert not {"X001", "X003", "X005", "X3"} & ladder["device_comments"].keys()
        svg = service.projects.artifact(pid, vid, "svg").read_text(encoding="utf-8")
        comments = service.projects.artifact(pid, vid, "comment_csv").read_text(encoding="utf-16")
        assert "停机输入" in svg and "停机输入" in comments
        assert "触点极性是" not in comments and "按下为" not in comments


# Synthetic owner/level boundary, not a runnable servo program or private trace.
def _sensor_identity_spec():
    rows = [("origin", "原点信号", "X0，到达原点时为 ON"),
            ("start", "启动按钮", "X000，按下为 ON"),
            ("alarm", "伺服报警", "X4，报警时为 ON")]
    return {"plc_model": "FX3U", "summary": "输入身份测试", "io_table": [],
            "parameters": [{"id": "io."+key, "semantic_key": "io."+key,
                "name": label+"地址及有效电平 ON 还是 OFF？", "value": value,
                "source": "user", "required": True,
                "io_binding": {"binding_id": key, "kind": "X", "label": label}}
                for key, label, value in rows]}


def test_distinct_sensor_owners_keep_names_before_conflict_is_reported():
    from application.confirmed_generation_context import project_confirmed_specification
    from plc.specification.bindings import restore_bound_choices
    draft = _sensor_identity_spec()
    before = copy.deepcopy(draft)
    issues = validate_spec_draft(draft)
    assert [i["code"] for i in issues["errors"]] == ["conflicting_io_owners"]
    assert draft == before
    # Compatibility readers must not corrupt history even when the old save
    # predated collision validation. Never fix a physical address automatically.
    stored = canonicalize_confirmed_spec(draft)
    bindings = {b["binding_id"]: b for b in stored["io_bindings"]}
    assert bindings["origin"]["label"] == "原点信号"
    assert bindings["start"]["label"] == "启动按钮"
    assert bindings["origin"]["address"] == bindings["start"]["address"] == "X0"
    questions = copy.deepcopy(draft["parameters"])
    for q in questions:
        q["value"] = ""
    restored = restore_bound_choices(questions, stored["io_table"], stored["io_bindings"])
    assert [q["io_binding"]["label"] for q in restored] == ["原点信号", "启动按钮", "伺服报警"]
    first = project_confirmed_specification(stored)
    second = project_confirmed_specification(first)
    assert first == second
    assert len(first["io_bindings"]) == 3
    assert {b["binding_id"] for b in first["io_bindings"]} == {"origin", "start", "alarm"}
    assert all(b["active_level"] == 1 for b in first["io_bindings"])


def test_explicit_physical_row_sharing_is_not_a_blanket_address_ban():
    draft = _sensor_identity_spec()
    for p in draft["parameters"][:2]:
        p["io_binding"]["row_id"] = "physical_x0"
    draft["io_table"] = [{"row_id": "physical_x0", "kind": "X", "address": "X0", "label": "共用输入"}]
    assert not validate_spec_draft(draft)["errors"]
    canonical = canonicalize_confirmed_spec(draft)
    assert len([r for r in canonical["io_table"] if r["address"] == "X0"]) == 1
    assert canonicalize_confirmed_spec(canonical) == canonical


@pytest.mark.parametrize("text,active", [
    ("X0，到达原点时为 ON", 1), ("X0，未到达原点时为 ON", 0),
    ("X4，报警时为 ON", 1), ("X4，没有报警时为 ON", 0),
    ("X4，报警解除时为 OFF", 1), ("X4，解除报警时为 ON", 0),
    ("X5，检测到工件时为 OFF", 0), ("X5，没有检测到工件时为 OFF", 1),
    ("X3，复位时为 ON", 1), ("X3，松开时为 OFF", 1),
    ("X3, inactive=ON", 0), ("X3, active low", 0),
    ("常闭，未按下时接通，按下时断开", 0),
])
def test_input_level_normalization_is_not_limited_to_start_stop(text, active):
    from plc.specification.bindings import confirmed_input_levels
    assert confirmed_input_levels(text) == {"active_level": active, "inactive_level": 1-active}


def test_contradictory_levels_do_not_fall_back_to_contact_or_guess():
    from plc.specification.bindings import confirmed_input_levels
    assert confirmed_input_levels("常闭，报警时ON，报警时OFF") == {}
    draft = _sensor_identity_spec()
    draft["parameters"][1]["value"] = "X1，按下为ON"
    draft["parameters"][2]["value"] = "X4"
    assert [i["code"] for i in validate_spec_draft(draft)["errors"]] == ["input_level_missing"]


def test_confirmation_rejects_unfinished_choice_before_saving_or_calling_model(tmp_path):
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from integrations.web.app import create_app
    from test_web_api import ORIGIN
    def no_models():
        pytest.fail("confirmation must not resolve a provider")
    service = WorkbenchService(tmp_path/"workspace", tmp_path/"state", model_factory=no_models)
    app = create_app(service.store.base_dir, state_dir=service.state_dir, service=service,
                     origin=ORIGIN)
    draft = _sensor_identity_spec()
    choice = "由独立复位按钮输入 X 复位（请一并给出地址与极性）"
    draft["parameters"].append({"id": "servo.alarm_reset", "name": "报警复位方式",
        "required": True, "value": choice, "options": [choice, "驱动器面板复位"], "source": "user"})
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", headers=headers, json={"name":"synthetic servo identity"}).json()["id"]
        before = service.projects.raw_project(pid)
        response = client.put(f"/api/projects/{pid}/spec", headers=headers,
                              json={"spec": draft, "expected_hash": None}).json()
        assert not response["valid"]
        assert {i["code"] for i in response["issues"]["errors"]} == {"conflicting_io_owners", "parameter_details_missing"}
        assert service.projects.raw_project(pid) == before
        draft["parameters"][1]["value"] = "X1，按下为 ON"
        draft["parameters"][-1]["value"] = "X3，按下复位时为 ON"
        draft["parameters"].extend({"id":key, "semantic_key": key, "name":key,
            "value": "0", "value_kind": "number", "unit":"pulse"}
            for key in ("positioning.position_a", "positioning.position_b"))
        response = client.put(f"/api/projects/{pid}/spec", headers=headers,
                              json={"spec": draft, "expected_hash": None}).json()
        assert response["valid"], response
        assert "coincident_position_targets" in {i["code"] for i in response["issues"]["warnings"]}
        assert service.projects.raw_project(pid).get("versions", []) == []

# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""HTTP integration acceptance against temporary workspaces and offline models."""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from xml.etree import ElementTree

import pytest

pytest.importorskip("fastapi", reason="Web integration requires requirements-web.txt")
pytest.importorskip("httpx", reason="Web integration requires requirements-web.txt")
from fastapi.testclient import TestClient

import application.model_api as api
from application.workbench import WorkbenchService
from rendering.ladder_svg import AdvancedSVGLadder
from integrations.web.app import create_app
from model_runtime.provider import TextDelta
from model_profile_fixtures import offline_runtime_profile
from application.session import ProjectSession as SessionStore


ORIGIN = "http://127.0.0.1:8765"
AGENT = "agent-test"


def _ladder():
    return {
        "device_comments": {"X0": "Input", "Y0": "Output"},
        "rungs": [{"rung_id": 1, "header_element": None, "shared_inputs": [],
                   "branches": [{"branch_id": 1, "y_offset_level": 0,
                                 "inputs": [{"type": "NO", "address": "X0", "label": "Input"}],
                                 "outputs": [{"type": "COIL", "address": "Y0", "label": "Output"}]}]}],
    }


def _files(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _assert_svg_theme(svg, theme):
    root = ElementTree.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"
    assert root.find(ns + "rect").get("fill") == ("#ffffff" if theme == "light" else "#181818")
    text_colors = {node.get("fill") for node in root.iter(ns + "text")}
    assert ("#292927" if theme == "light" else "#ededeb") in text_colors
    assert ("#2f66b4" if theme == "light" else "#9bbaf4") in text_colors


def _legacy_workspace(root):
    store = SessionStore(base_dir=root, legacy_dir=root.parent)
    project = store.create_project("Legacy HTTP fixture", plc_model="FX3U")
    version, directory = store.prepare_version(project["id"])
    raw = json.dumps(_ladder(), ensure_ascii=False)
    (directory / "ladder.json").write_text(raw, encoding="utf-8")
    (directory / "ladder.svg").write_text(AdvancedSVGLadder().generate_ladder(raw), encoding="utf-8")
    store.complete_version(project["id"], version, {
        "target_mode": "ladder", "plc_model": "FX3U",
        "artifacts": {"json": "ladder.json", "svg": "ladder.svg"},
    })
    report = store.create_report(project["id"], {
        "report_type": "program_review", "base_version_id": version,
        "status": "complete", "summary": "Saved local report", "findings": [],
    })
    assert not (directory / "program.ir.json").exists()
    return store, project["id"], version, report["report_id"]


def test_saved_version_compare_and_activate_do_not_create_jobs(tmp_path):
    workspace = tmp_path / "workspace"
    store, project_id, root, _ = _legacy_workspace(workspace)
    children = []
    for address in ("X1", "X2"):
        version_id, directory = store.prepare_version(project_id)
        ladder = _ladder()
        ladder["rungs"][0]["branches"][0]["inputs"][0]["address"] = address
        (directory / "ladder.json").write_text(json.dumps(ladder), encoding="utf-8")
        store.complete_version(project_id, version_id, {
            "target_mode": "ladder", "plc_model": "FX3U", "parent_version_id": root,
            "artifacts": {"json": "ladder.json"},
        })
        children.append(version_id)

    with TestClient(_app(workspace, tmp_path / "state"), base_url=ORIGIN) as client:
        route = f"/api/projects/{project_id}"
        diff = client.get(f"{route}/versions/{children[1]}/diff", params={"base_version_id": children[0]})
        assert diff.status_code == 200, diff.text
        assert diff.json()["has_changes"] and diff.json()["base_version_id"] == children[0]
        assert "X1" in json.dumps(diff.json()["changes"]) and "X2" in json.dumps(diff.json()["changes"])
        activated = client.post(f"{route}/active-version", headers={"Origin": ORIGIN}, json={
            "version_id": root, "expected_active_version_id": children[1],
        })
        assert activated.status_code == 200, activated.text
        project = activated.json()
        assert project["active_version_id"] == root
        assert [row["parent_version_id"] for row in project["versions"] if row["id"] in children] == [root, root]
        assert client.get("/api/jobs", params={"project_id": project_id}).json()["jobs"] == []


@pytest.mark.private_materials
@pytest.mark.parametrize('mode', ['ladder', 'st', 'fbd', 'sfc'])
def test_gxw_file_http_inspection_import_download_and_idempotency_without_native(tmp_path, monkeypatch, mode):
    import base64
    import ctypes
    from tests.test_gxw_offline_application import native_source
    raw, program = native_source(mode)
    service = WorkbenchService(tmp_path / 'workspace', tmp_path / 'state',
                               model_factory=lambda: (None, {'model': 'offline-http'}))
    app = create_app(tmp_path / 'workspace', state_dir=tmp_path / 'state', service=service,
                     origin=ORIGIN)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        def forbidden(*args, **kwargs):
            raise AssertionError('offline GXW HTTP routes must not invoke a process or native library')
        monkeypatch.setattr(subprocess, 'Popen', forbidden)
        monkeypatch.setattr(subprocess, 'run', forbidden)
        monkeypatch.setattr(ctypes, 'CDLL', forbidden)
        monkeypatch.setattr(ctypes, 'WinDLL', forbidden)
        command = {'data_base64': base64.b64encode(raw).decode('ascii'),
                   'filename': mode + '.gxw', 'program': program}
        inspected = client.post('/api/gxw/inspect', json=command, headers=headers)
        assert inspected.status_code == 200, inspected.text
        assert inspected.json()['native_required'] is False
        assert inspected.json()['selected_source']['language'] == mode
        if mode == 'ladder':
            assert inspected.json()['coverage']['network_count'] == 9
            assert len(inspected.json()['device_comments']) == 22
        command['request_id'] = 'gxw-http-' + mode
        response = client.post('/api/gxw/import', json=command, headers=headers)
        assert response.status_code == 201, response.text
        result = response.json()
        assert result['status'] == 'accepted' and result['version_id'] == 'v0001'
        program_response = client.get(f"/api/projects/{result['project_id']}/versions/v0001/program")
        assert program_response.status_code == 200, program_response.text
        if mode == 'ladder':
            assert program_response.json()['analysis']['counts']['unverified'] > 0
        if mode == 'sfc':
            source = client.get('/api/sfc/source', params={'project_id': result['project_id'],
                'version_id': 'v0001', 'program': program})
            assert source.status_code == 200, source.text
            model = source.json()['model']
            assert model['graph']['source_graph']['nodes']
            assert any(node['child_names'] for node in model['graph']['source_graph']['nodes'])
            child = next(row for row in model['children'] if row['kind'] == 'zoom')
            edits = {'project_id': result['project_id'], 'version_id': 'v0001', 'program': program,
                'graph_edits': [{'kind': 'renumber', 'steps': [{'before': 1, 'after': 81}]}],
                'child_edits': [{'kind': 'zoom', 'name': child['name'], 'instructions': [
                    {'op': 'LD', 'args': ['M8000']}, {'op': 'OUT', 'args': ['Y20']}]}],
                'declaration_edits': {'Block.Labels.lh': {'upserts': [
                    {'name': 'OfflineHTTP', 'data_type': 'INT', 'class_name': 'VAR'}]}}}
            preview = client.post('/api/sfc/preview', json=edits, headers=headers)
            assert preview.status_code == 200, preview.text
            current = preview.json()
            assert current['diff']['has_changes'] and 'OfflineHTTP' in current['diff']['unified_diff']
            assert any(node.get('number') == 81 for node in current['program']['graph']['source_graph']['nodes'])
            assert current['validation']['write_backend'] == 'offline'
        duplicate = client.post('/api/gxw/import', json=command, headers=headers)
        assert duplicate.status_code == 201 and duplicate.json() == result
        assert len(service.projects.list_projects()) == 1
        downloaded = client.get(f"/api/projects/{result['project_id']}/versions/v0001/artifacts/gxw?download=true")
        assert downloaded.status_code == 200 and downloaded.content == raw
        command['request_id'] += '-new'
        imported_again = client.post('/api/gxw/import', json=command, headers=headers)
        assert imported_again.status_code == 201, imported_again.text
        assert imported_again.json()['project_id'] != result['project_id']


def _app(workspace, state, **kwargs):
    return create_app(workspace, state_dir=state, origin=ORIGIN, agent_token=AGENT, **kwargs)


@pytest.mark.private_materials
def test_gxw_project_http_joint_draft_previews_all_sources_and_saves_a_repair(tmp_path, monkeypatch):
    import base64
    import ctypes
    from tests.test_gxw_offline_application import native_source, mixed_transaction
    from gxw.offline_project import read_offline_project
    from gxw.text_pou import parse_st_pou
    raw, selected = native_source('st')
    service = WorkbenchService(tmp_path / 'workspace', tmp_path / 'state', model_factory=lambda: (None, {}))
    app = _app(tmp_path / 'workspace', tmp_path / 'state', service=service)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        def forbidden(*args, **kwargs):
            raise AssertionError('joint offline HTTP edit attempted a native operation')
        for module, name in ((subprocess, 'Popen'), (subprocess, 'run'), (ctypes, 'CDLL'), (ctypes, 'WinDLL')):
            monkeypatch.setattr(module, name, forbidden)
        imported = client.post('/api/gxw/import', json=dict(data_base64=base64.b64encode(raw).decode(),
            program=selected, request_id='http-joint-import'), headers=headers)
        assert imported.status_code == 201, imported.text
        data = imported.json(); pid, base = data['project_id'], data['version_id']
        viewed = client.get('/api/gxw/source', params=dict(project_id=pid, version_id=base, program='POU_01.Program.pou'))
        assert viewed.status_code == 200, viewed.text
        assert viewed.json()['language'] == 'fbd' and viewed.json()['source_name'] == 'POU_01.Program.pou'
        assert service.projects.raw_project(pid)['active_version_id'] == base
        command = dict(project_id=pid, version_id=base, request_id='http-joint-edit',
            program='POU_01.Program.pou', edits=mixed_transaction(raw))
        response = client.post('/api/gxw/edit', json=command, headers=headers)
        assert response.status_code == 201, response.text
        proposal = response.json()
        preview = client.get('/api/proposals/' + proposal['id'] + '/preview')
        assert preview.status_code == 200, preview.text
        diff = preview.json()['diff']
        assert {source['language'] for source in diff['source_changes']} == {'st', 'fbd'}
        assert 'JointDraft' in json.dumps(diff['declaration_changes'])
        replay = client.post('/api/gxw/edit', json=command, headers=headers)
        assert replay.status_code == 201 and replay.json()['id'] == proposal['id']
        if proposal['status'] == 'pending':
            response = client.post('/api/proposals/' + proposal['id'] + '/decision', json={'decision': 'accept'}, headers=headers)
            assert response.status_code == 200, response.text
            proposal = response.json()['proposal']
        saved = proposal['result']['version_id']
        artifact = f'/api/projects/{pid}/versions/{saved}/artifacts/gxw?download=true'
        downloaded = client.get(artifact)
        assert downloaded.status_code == 200
        assert parse_st_pou(read_offline_project(downloaded.content).streams[selected]).text == 'Counter := ;'
        assert client.get(f'/api/projects/{pid}/versions/{base}/artifacts/gxw').content == raw
        repair = client.post('/api/gxw/edit', json=dict(project_id=pid, version_id=saved, request_id='http-joint-repair',
            save_policy='checked', edits=[dict(source_name=selected, command=dict(st_text='Counter := 8;'))]), headers=headers)
        assert repair.status_code == 201, repair.text


def _complete(client, service, response):
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    service.jobs._futures[job_id].result(timeout=15)
    current = client.get("/api/jobs/" + job_id)
    assert current.status_code == 200, current.text
    assert current.json()["status"] == "completed", current.text
    return job_id, client.get("/api/jobs/" + job_id + "/output").json()


class _Provider:
    def __init__(self):
        self.requests = []
        self.wrong_language = False
        self.profile = offline_runtime_profile()

    def stream(self, request):
        self.requests.append(request)
        if request.response_contract.name == "analysis":
            payload = {
                "summary": "The input controls the output.", "approaches": [], "missing_info": [],
                "suggested_io": {"X": {"X0": "Input"}, "Y": {"Y0": "Output"}}, "assumptions": [],
            }
        else:
            payload = _ladder()
            if self.wrong_language:
                payload["device_comments"]["Y0"] = "正在检查输入并准备输出。"
        raw = json.dumps(payload, ensure_ascii=False)
        yield TextDelta(raw[:len(raw) // 2])
        yield TextDelta(raw[len(raw) // 2:])


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(api, "_build_knowledge_context", lambda *a, **k: "")
    monkeypatch.setattr(api, "_build_model_context", lambda *a, **k: "")
    monkeypatch.setattr(api, "load_full_config", lambda: {})
    monkeypatch.setattr(api, "get_active_provider", lambda: pytest.fail("Unexpected real provider"))
    assert not hasattr(api, "_save_history")


def _historical_direct_job(service, pid, text, questions, request_id="historical", **prior):
    """Load a saved pre-protocol task without asking a new model for questions."""
    from application.workspace import atomic_json
    snapshot = {"kind": "direct_generation", "project_id": pid, "text": text,
                "project": service.projects.raw_project(pid), "version_id": None,
                "version": None, "program_ir": None, **prior}
    def saved(ctx):
        atomic_json(service.state_dir / "outputs" / (ctx.job_id + ".json"), {
            "status": "needs_input", "missing_info": questions,
            "generation": {"status": "needs_input", "missing_info": questions}})
        return {"status": "needs_input", "clarification_job_id": ctx.job_id}
    job = service.jobs.submit("direct_generation", snapshot, saved, request_id=request_id)
    service.jobs._futures[job["id"]].result(timeout=10)
    return job["id"]


@pytest.mark.parametrize("shape", ["notes", "missing_notes", "legacy_envelope", "legacy_bare"])
def test_direct_http_once_saves_program_and_generator_notes(tmp_path, monkeypatch, offline, shape):
    import application.generation_agent as generator
    monkeypatch.setattr(generator, "_build_knowledge_context", lambda *a, **k: "")
    monkeypatch.setattr(api, "analyze_requirement_streaming", lambda *a, **k: pytest.fail("Direct invoked analysis"))
    notes = {"decisions": ["已自行选择内部实现"], "open_items": ["需要调整时可主动修改内部地址"]} if shape == "notes" else {"decisions": [], "open_items": []}
    class DirectProvider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            program = {"r": [{"b": [{"i": ["NO X0"], "o": ["COIL Y0"]}]}]}
            payload = {"result": {"program": program, **(notes if shape == "notes" else {})}}
            if shape.startswith("legacy"):
                payload = {"result": program} if shape == "legacy_envelope" else program
            yield TextDelta(json.dumps(payload, ensure_ascii=False))
    provider = DirectProvider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, {"model": provider.profile["model"]}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", json={"name": "Direct", "plc_model": "FX3U"}, headers=headers).json()["id"]
        command = {"kind": "direct_generation", "project_id": pid, "request_id": "direct-start",
                   "text": "X0：按钮，高电平有效。Y0：输出。按住按钮时输出，释放关闭，内部实现自行选择。"}
        job_id, output = _complete(client, service, client.post("/api/jobs", json=command, headers=headers))
        assert client.post("/api/jobs", json=command, headers=headers).json()["id"] == job_id
        assert len(provider.requests) == 1 and provider.requests[0].max_retries == 0
        assert output["version_id"] and output["status"] != "needs_input"
        saved = service.projects.raw_version(pid, output["version_id"])
        assert output["generation"]["generator_notes"] == {"source": "generator", **notes}
        assert saved["generation_handoff"]["generator_notes"] == output["generation"]["generator_notes"]
        assert saved["maintainability_review"] == output["generation"]["maintainability_review"]
        assert client.get(f"/api/projects/{pid}").json()["confirmed_spec"] is None
        assert client.get(f"/api/projects/{pid}/versions/{output['version_id']}/artifacts/program_csv").status_code == 200


def test_new_direct_question_response_fails_without_resubmission(tmp_path, monkeypatch, offline):
    import application.generation_agent as generator
    monkeypatch.setattr(generator, "_build_knowledge_context", lambda *a, **k: "")
    monkeypatch.setattr(api, "analyze_requirement_streaming", lambda *a, **k: pytest.fail("Direct invoked analysis"))
    class Provider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            yield TextDelta(json.dumps({"result": {"status": "needs_input", "missing_info": [{"id": "x", "question": "补充？"}]}}, ensure_ascii=False))
    provider = Provider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, {"model": provider.profile["model"]}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", json={"name": "Failure", "plc_model": "FX3U"}, headers=headers).json()["id"]
        command = {"kind": "direct_generation", "project_id": pid, "request_id": "direct-failure", "text": "X0控制Y0"}
        job_id = client.post("/api/jobs", json=command, headers=headers).json()["id"]
        service.jobs._futures[job_id].result(timeout=15)
        job = client.get("/api/jobs/" + job_id).json()
        assert job["status"] == "failed" and job["error_code"] == "generation_validation_failed"
        assert job["result"] is None and len(provider.requests) == 1
        assert client.get(f"/api/projects/{pid}").json()["versions"] == []
        assert client.post("/api/jobs", json=command, headers=headers).json()["id"] == job_id
        assert len(provider.requests) == 1


def test_historical_direct_turns_retain_revised_level_and_generate_once(tmp_path, monkeypatch, offline):
    import application.generation_agent as generator
    from application.generation_wire import expand_context_document
    monkeypatch.setattr(generator, "_build_knowledge_context", lambda *a, **k: "")
    class Provider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            facts = expand_context_document(json.loads(request.messages[-1].content))["confirmed_spec"]
            assert {b["address"]: b.get("active_level") for b in facts["io_bindings"] if b["kind"] == "X"} == {"X0": 0, "X1": 1}
            yield TextDelta(json.dumps({"result": {"program": {"r": [
                {"b": [{"i": ["NC X0"], "o": ["COIL Y0"]}]}]}}}))
    provider = Provider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, {"model": provider.profile["model"]}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", json={"name": "Historical", "plc_model": "FX3U"}, headers=headers).json()["id"]
        raw = "X0：按钮，高电平有效；X1：备用输入，高电平有效；Y0：指示输出。按钮有效时输出，释放关闭。"
        first = _historical_direct_job(service, pid, raw, [{"id": "level", "question": "X0的有效电平？"}])
        prior_raw = raw + '\n用户修订：{"id":"level","question":"X0的有效电平？","answer":"低电平有效"}'
        second = _historical_direct_job(service, pid, "", [{"id": "note", "question": "其他说明？"}],
            request_id="historical-second", clarification_job_id=first, raw_requirement=prior_raw,
            clarification_answers={"level": "低电平有效"}, user_fact_text=raw + "\n低电平有效")
        _, output = _complete(client, service, client.post("/api/jobs", headers=headers, json={
            "kind": "direct_generation", "project_id": pid, "request_id": "historical-resume", "text": "",
            "clarification_job_id": second, "clarification_answers": {"note": "内部实现自行选择"}}))
        assert output["version_id"] and len(provider.requests) == 1
        sent = expand_context_document(json.loads(provider.requests[0].messages[-1].content))["request"]
        assert prior_raw in sent
        assert '"answer": "内部实现自行选择"' in sent
        assert client.get(f"/api/projects/{pid}").json()["confirmed_spec"] is None


def test_direct_clarification_device_comments_survive_save_and_exports(tmp_path, monkeypatch, offline):
    import application.generation_agent as generator
    from application.generation_wire import expand_context_document
    monkeypatch.setattr(generator, "_build_knowledge_context", lambda *a, **k: "")
    questions = [
        {"id": "start_input_device", "question": "启动按钮接在哪个输入点？"},
        {"id": "start_input_wiring", "question": "启动按钮的接线形式？"},
        {"id": "stop_input_device", "question": "停止按钮接在哪个输入点？"},
        {"id": "stop_input_wiring", "question": "停止按钮的接线形式？"},
        {"id": "run_output_device", "question": "自保持输出接在哪个输出点？"},
    ]
    expected = {"X0": "启动按钮", "X1": "停止按钮", "Y0": "运行输出"}

    class Provider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            payload = {"r": [{"c": ["NO X1"], "b": [
                    {"i": [{"or": [["NO X0"], ["NO Y0"]]}], "o": ["COIL Y0"]}]}],
                    "device_comments": [{"address": address, "comment": comment}
                                        for address, comment in expected.items()]}
            yield TextDelta(json.dumps({"result": payload}, ensure_ascii=False))

    provider = Provider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, {"model": provider.profile["model"]}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", json={"name": "起保停", "plc_model": "FX3U"}, headers=headers).json()["id"]
        parent = _historical_direct_job(service, pid, "起保停", questions)
        job, output = _complete(client, service, client.post("/api/jobs", headers=headers, json={
            "kind": "direct_generation", "project_id": pid, "request_id": "comments-answer", "text": "",
            "clarification_job_id": parent, "clarification_answers": {
                "start_input_device": "X0", "start_input_wiring": "常开NO", "stop_input_device": "X1",
                "stop_input_wiring": "常闭NC", "run_output_device": "Y0"}}))
        version = output["version_id"]
        sent = expand_context_document(json.loads(provider.requests[0].messages[-1].content))
        assert '"answer": "X0"' in sent["request"]
        ladder = json.loads(service.projects.artifact(pid, version, "json").read_text(encoding="utf-8"))
        assert ladder["device_comments"] == expected
        comments = service.projects.artifact(pid, version, "comment_csv").read_text(encoding="utf-16")
        assert list(csv.reader(comments.splitlines(), delimiter="\t"))[2:] == [
            ["X000", "启动按钮"], ["X001", "停止按钮"], ["Y000", "运行输出"]]
        svg = service.projects.artifact(pid, version, "svg").read_text(encoding="utf-8")
        assert all(comment in svg for comment in expected.values())
        assert client.get(f"/api/projects/{pid}").json()["confirmed_spec"] is None
        assert "启动按钮" not in service.jobs._load(job)["snapshot"]["user_fact_text"]
        assert len(provider.requests) == 1


def test_direct_question_answers_are_complete_bound_and_kept_across_continuations(tmp_path, monkeypatch, offline):
    import application.generation_agent as generator
    from application.generation_wire import expand_context_document
    monkeypatch.setattr(generator, "_build_knowledge_context", lambda *a, **k: "")
    questions = [
        {"id": "delay", "question": "延时几秒？X7：仅为模型示例。", "required": True, "default": "5秒"},
        {"id": "stop", "question": "停止后如何处理？", "required": True, "options": ["模型建议清空"]},
        {"id": "note", "question": "补充说明？", "required": False},
    ]
    settled = {"variant": "延时处理", "premise": "答复给定 0.5 秒", "status": "known",
               "conclusion": "applicable", "references": [{"source": "answer", "ref": "delay", "quote": "0.5秒"}]}
    unsupported = {"variant": "使用原有输入", "premise": "X7 是已确认输入", "status": "known",
                   "conclusion": "excluded", "references": [
                       {"source": "request", "ref": "", "quote": "X7：仅为模型示例。"}]}
    class Provider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            selection = {"candidates": [{"method": "触点控制", "tradeoff": "沿用现场输入",
                                         "instruction_choices": [], "decision_basis": [settled, unsupported]}],
                         "selected": 0, "rationale": "沿用已确认输入"}
            payload = {"result": {"decisions": selection, "open_items": [],
                                  "program": {"r": [{"b": [{"i": ["NO X0"], "o": ["COIL Y0"]}]}]}}}
            yield TextDelta(json.dumps(payload, ensure_ascii=False))
    provider = Provider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, {"model": provider.profile["model"]}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", json={"name": "Questions", "plc_model": "FX3U"}, headers=headers).json()["id"]
        command = {"kind": "direct_generation", "project_id": pid, "request_id": "batch-start",
                   "text": "X0：启动按钮，按下为1。Y0：输出。"}
        parent = _historical_direct_job(service, pid, command["text"], questions, start_conversation=True)
        assert len(client.get(f"/api/jobs/{parent}/output").json()["missing_info"]) == 3
        answer = {**command, "text": "补充的人类说明", "clarification_job_id": parent, "request_id": "batch-answer",
                  "clarification_answers": {"delay": " 0.5秒 ", "stop": "保留跟踪，重启继续", "note": ""}}
        for invalid in [{"delay": "0.5秒"}, {"delay": " ", "stop": "保留"},
                        {**answer["clarification_answers"], "foreign": "误配问题"}]:
            response = client.post("/api/jobs", json={**answer, "clarification_answers": invalid}, headers=headers)
            assert response.status_code == 400, response.text
        assert len(provider.requests) == 0
        for changed in [{"clarification_job_id": None}, {"kind": "analysis"}]:
            assert client.post("/api/jobs", json={**answer, **changed}, headers=headers).status_code == 400
        other = client.post("/api/projects", json={"name": "Other"}, headers=headers).json()["id"]
        assert client.post("/api/jobs", json={**answer, "project_id": other}, headers=headers).status_code == 409
        answered, output = _complete(client, service, client.post("/api/jobs", json=answer, headers=headers))
        assert output["version_id"] and len(provider.requests) == 1
        notes = output["generation"]["generator_notes"]
        reviewed = notes["selection"]["candidates"][0]["decision_basis"]
        assert reviewed == [settled, {**unsupported, "status": "unknown", "conclusion": "conditional", "references": []}]
        assert any("适用条件待核对" in message for message in notes["decisions"])
        turn = json.loads((state / "staging" / answered / ".model-turn.json").read_text(encoding="utf-8"))
        retained = json.loads(turn["messages"][-1]["content"])["result"]["decisions"]
        assert retained["candidates"][0]["decision_basis"] == reviewed
        assert client.post("/api/jobs", json=answer, headers=headers).json()["id"] == answered
        snapshot = service.jobs._load(answered)["snapshot"]
        assert snapshot["clarification_answers"] == {"delay": "0.5秒", "stop": "保留跟踪，重启继续"}
        raw = expand_context_document(json.loads(provider.requests[0].messages[-1].content))["request"]
        assert '"id": "delay"' in raw and '"answer": "0.5秒"' in raw
        assert '"id": "stop"' in raw and '"answer": "保留跟踪，重启继续"' in raw
        assert "X7" in raw and "模型建议清空" not in raw
        assert "X7" not in snapshot["user_fact_text"]
        assert "0.5秒" in snapshot["user_fact_text"] and "补充的人类说明" in snapshot["user_fact_text"]
        assert snapshot["project"]["plc_model"] == "FX3U"
        assert snapshot["project"]["target_mode"] == "ladder"
        assert command["text"] in raw
        assert "needs_input" not in provider.requests[0].messages[0].content


def test_st_http_saved_version_keeps_shared_discovery_and_local_review(tmp_path, monkeypatch, offline):
    from application.generation_context import _build_knowledge_context
    from knowledge import retriever
    monkeypatch.setattr(api, "_build_knowledge_context", _build_knowledge_context)
    monkeypatch.setattr(retriever, "build_knowledge_context", lambda *a, **k: "")
    class STProvider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            yield TextDelta(json.dumps({"st_code": "Y0 := X0;"}))
    provider = STProvider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state,
        model_factory=lambda: (provider, {"model": provider.profile["model"]}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", json={"name": "ST", "plc_model": "FX3U", "target_mode": "st"},
                          headers=headers).json()["id"]
        from application.confirmed_generation_context import project_direct_user_facts
        raw = "X0输入按钮，按下为1、释放为0；Y0输出。按住按钮时输出，松开关闭。"
        service.store.set_confirmed_spec(pid, {**project_direct_user_facts(raw, "FX3U"),
            "schema_version": 4, "summary": raw, "io_table": [
            {"address": "X0", "kind": "X", "label": "输入"},
            {"address": "Y0", "kind": "Y", "label": "输出"}], "parameters": [],
            "selected_approach": {"approach_id": "user", "name": "已知工程事实"}})
        command = {"kind": "generation", "project_id": pid, "request_id": "st-review", "text": raw}
        response = client.post("/api/jobs", json=command, headers=headers)
        _, output = _complete(client, service, response)
        version = client.get(f"/api/projects/{pid}/versions/{output['version_id']}").json()
        assert len(provider.requests) == 1
        assert version["maintainability_review"] == output["generation"]["maintainability_review"]
        assert version["maintainability_review"]["model_calls"] == 0
        assert version["generation_handoff"]["capability_discovery"]["model_calls"] == 0
        assert client.get(f"/api/projects/{pid}/versions/{output['version_id']}/artifacts/st").text == "Y0 := X0;"


@pytest.mark.parametrize("change", ["cancel", "spec_conflict", "profile"])
def test_direct_cancel_state_conflict_and_frozen_provider(tmp_path, monkeypatch, offline, change):
    import application.generation_agent as generator
    monkeypatch.setattr(generator, "_build_knowledge_context", lambda *a, **k: "")
    started, release = threading.Event(), threading.Event()
    class Blocking(_Provider):
        def stream(self, request):
            self.requests.append(request)
            started.set()
            assert release.wait(10)
            yield TextDelta(json.dumps({"r": [{"b": [{"i": ["NO X0"], "o": ["COIL Y0"]}]}]}))
    provider, replacement = Blocking(), _Provider()
    selected = [provider]
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (selected[0], {"model": selected[0].profile["model"]}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post("/api/projects", json={"name": "Direct state", "plc_model": "FX3U"}, headers=headers).json()["id"]
        response = client.post("/api/jobs", json={"kind": "direct_generation", "project_id": pid,
            "text": "X0: Start; Y0: Output. Follow X0.", "request_id": "direct-state"}, headers=headers)
        assert response.status_code == 202, response.text
        job = response.json()["id"]
        try:
            assert started.wait(5)
            if change == "cancel":
                assert client.post(f"/api/jobs/{job}/cancel", headers=headers).status_code == 200
            elif change == "spec_conflict":
                service.store.set_confirmed_spec(pid, {"summary": "Changed by user", "io_table": [{"address": "X1", "kind": "X", "label": "Input"}]})
            else:
                selected[0] = replacement
                provider.profile["model"] = "mutated-profile"
        finally:
            release.set()
        service.jobs._futures[job].result(timeout=15)
        current = client.get(f"/api/jobs/{job}").json()
        assert len(provider.requests) == 1
        assert not replacement.requests
        if change == "profile":
            assert current["status"] == "completed", current
            assert provider.requests[0].model != "mutated-profile"
            assert current["result"]["version_id"]
        else:
            assert current["status"] == ("cancelled" if change == "cancel" else "failed"), current
            if change == "spec_conflict":
                assert current["error_code"] == "input_conflict"
            assert client.get(f"/api/projects/{pid}").json()["versions"] == []


@pytest.mark.parametrize("tool", ["create_program_candidate", "patch_program", "create_fbd_candidate",
                                 "import_current_program_to_gxworks2"])
@pytest.mark.parametrize("approval_mode", ["ask", "auto", "full"])
def test_web_questions_never_create_candidates_or_dispatch_actions(tmp_path, offline, tool, approval_mode):
    from model_runtime.provider import ToolCall, ToolCallEnd
    class QuestionProvider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            if len(self.requests) == 1:
                yield ToolCallEnd(ToolCall("forbidden", tool, "{}"))
            else:
                yield TextDelta("请切换到创建程序或修改程序。")
    provider = QuestionProvider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, offline_runtime_profile()))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        if approval_mode != "ask":
            service.update_approval_settings(mode=approval_mode, expected_revision=0,
                                            confirm_full_access=approval_mode == "full")
        pid = client.post("/api/projects", json={"name": "Question boundary"}, headers=headers).json()["id"]
        job_id, output = _complete(client, service, client.post("/api/jobs", json={
            "kind": "agent", "project_id": pid, "request_id": "question", "text": "当前工程状态？",
        }, headers=headers))
        assert output["audit"][0]["error_code"] == "READ_ONLY_TOOL"
        assert output["proposal_ids"] == [] and "version_id" not in output
        assert client.get(f"/api/projects/{pid}").json()["versions"] == []
        assert service.proposals.list(pid) == []
        assert len(service.jobs.list(pid)) == 1
        assert all(tool not in {schema["function"]["name"] for schema in request.tools}
                   for request in provider.requests)
        assert client.get(f"/api/jobs/{job_id}").json()["result"]["proposal_ids"] == []


@pytest.mark.parametrize("case", ["no_baseline", "empty_edit", "missing_spec", "regenerate_scope", "wrong_kind"])
def test_explicit_generation_action_rejects_invalid_inputs_before_model_calls(tmp_path, case):
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    if case == "no_baseline":
        store = SessionStore(base_dir=workspace, legacy_dir=tmp_path)
        pid = store.create_project("No baseline", plc_model="FX3U")["id"]
        version_id = None
    else:
        store, pid, version_id, _ = _legacy_workspace(workspace)
    if case == "regenerate_scope":
        store.set_confirmed_spec(pid, {"summary": "X0 controls Y0", "io_table": [
            {"address": "X0", "kind": "X", "label": "Input"},
            {"address": "Y0", "kind": "Y", "label": "Output"}], "parameters": []})
    service = WorkbenchService(workspace, state, model_factory=lambda: pytest.fail("Invalid action invoked the model"))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        command = {"kind": "agent" if case == "wrong_kind" else "generation", "project_id": pid,
            "version_id": version_id, "request_id": case, "generation_action":
            "regenerate" if case in {"missing_spec", "regenerate_scope"} else "edit",
            "text": "" if case == "empty_edit" else "Change X0 to X1"}
        if case == "regenerate_scope":
            command["change_scope"] = {"network_ids": ["N0001"]}
        response = client.post("/api/jobs", json=command, headers={"Origin": ORIGIN})
        assert response.status_code == 400, response.text
        assert service.jobs.list(pid) == []


def test_explicit_edit_uses_selected_program_even_when_fresh_generation_header_is_enabled(tmp_path, offline):
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    _, pid, version_id, _ = _legacy_workspace(workspace)
    changed = _ladder()
    changed["device_comments"]["X1"] = "Replacement input"
    changed["rungs"][0]["branches"][0]["inputs"][0]["address"] = "X1"
    class EditProvider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            yield TextDelta(json.dumps(changed))
    provider = EditProvider()
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, offline_runtime_profile()))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        job_id, output = _complete(client, service, client.post("/api/jobs", json={
            "kind": "generation", "project_id": pid, "version_id": version_id, "request_id": "explicit-edit",
            "generation_action": "edit", "text": "Replace the X0 contact with X1; preserve Y0.",
        }, headers={"Origin": ORIGIN, "X-GX-Fresh-Confirmed-Generation": "1"}))
        snapshot = service.jobs._load(job_id)["snapshot"]
        assert snapshot["fresh_confirmed_generation"] is False
        assert snapshot["version_id"] == version_id
        assert output["generation_action"] == "edit"
        old = client.get(f"/api/projects/{pid}/versions/{version_id}/program").json()
        new = client.get(f"/api/projects/{pid}/versions/{output['version_id']}/program").json()
        from plc.ir import ir_to_ladder
        assert ir_to_ladder(new)["rungs"][0]["branches"][0]["inputs"][0]["address"] == "X1"
        assert ir_to_ladder(old)["rungs"][0]["branches"][0]["inputs"][0]["address"] == "X0"
        assert service.proposals.get(output["proposal_id"])["base_version_id"] == version_id
        assert len(provider.requests) == 1


def test_legacy_workspace_http_reads_never_migrate_or_initialize_execution(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    store, project, version, report = _legacy_workspace(workspace)
    before = _files(workspace)
    service = WorkbenchService(workspace, tmp_path / "state", read_only=True,
                               model_factory=lambda: pytest.fail("Model initialized while browsing"))
    import simulator.runtime
    monkeypatch.setattr(simulator.runtime, "get_simulator_gateway_runtime",
                        lambda *a, **k: pytest.fail("Gateway initialized while browsing"))
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        paths = ["/api/projects", "/api/projects/" + project,
                 f"/api/projects/{project}/versions/{version}",
                 f"/api/projects/{project}/versions/{version}/program",
                 f"/api/projects/{project}/versions/{version}/diagnostics",
                 f"/api/projects/{project}/versions/{version}/artifacts/svg",
                 f"/api/projects/{project}/reports/{report}"]
        for path in paths:
            response = client.get(path)
            assert response.status_code == 200, (path, response.text)
            assert response.headers["cache-control"] == "no-store"
        program = client.get(paths[3]).json()
        assert program["networks"][0]["id"] == "N0001"
        svg = client.get(paths[5])
        assert "image/svg+xml" in svg.headers["content-type"]
        assert "sandbox" in svg.headers["content-security-policy"]
        assert client.get(paths[6]).json()["summary"] == "Saved local report"
    assert _files(workspace) == before
    assert not (tmp_path / "state").exists()


def test_svg_artifact_theme_changes_real_colors_without_writing_legacy_files(tmp_path):
    workspace = tmp_path / "workspace"
    _, project_id, version_id, _ = _legacy_workspace(workspace)
    before = _files(workspace)
    service = WorkbenchService(workspace, tmp_path / "state", read_only=True,
        model_factory=lambda: pytest.fail("Theme changes must not initialize a model"))
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        artifact = f"/api/projects/{project_id}/versions/{version_id}/artifacts/svg"
        program = f"/api/projects/{project_id}/versions/{version_id}/program"
        ir = client.get(program).json()
        original = client.get(artifact).content
        for theme in ("light", "dark"):
            response = client.get(artifact, params={"theme": theme})
            assert response.status_code == 200
            assert "image/svg+xml" in response.headers["content-type"]
            assert "sandbox" in response.headers["content-security-policy"]
            _assert_svg_theme(response.text, theme)
        assert client.get(artifact, params={"theme": "unknown"}).status_code == 422
        assert client.get(artifact).content == original
        assert client.get(program).json() == ir
    assert _files(workspace) == before
    assert not (tmp_path / "state").exists()


def test_candidate_and_execution_preview_theme_preserves_ir_diff_and_proposal_hash(tmp_path, monkeypatch):
    import application.execution
    monkeypatch.setattr(application.execution, "read_gx_environment", lambda: {
        "status": "ready", "passed": True, "desktop_execution_required": True,
        "gx_works2_running": True, "project_open": True, "message": "GX Works2 已运行。",
    })
    workspace = tmp_path / "workspace"
    _, project_id, version_id, _ = _legacy_workspace(workspace)
    service = WorkbenchService(workspace, tmp_path / "state",
        model_factory=lambda: pytest.fail("Preview theme changes must not initialize a model"))
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        candidate = service.agent_call({"project_id": project_id, "version_id": version_id,
            "name": "create_program_candidate", "arguments": {"ladder": _ladder()}, "call_id": "theme-candidate"})
        execution = client.post("/api/proposals", headers=headers, json={"action": "gx_import",
            "project_id": project_id, "version_id": version_id, "request_id": "theme-execution"})
        assert execution.status_code == 201, execution.text
        before = _files(workspace)
        for proposal_id in (candidate["proposal_id"], execution.json()["id"]):
            url = f"/api/proposals/{proposal_id}/preview"
            original = client.get(url)
            assert original.status_code == 200, original.text
            original = original.json()
            # Warm the managed candidate cache before checking subsequent requests.
            state_before = _files(tmp_path / "state")
            for theme in ("light", "dark"):
                response = client.get(url, params={"theme": theme})
                assert response.status_code == 200, response.text
                preview = response.json()
                _assert_svg_theme(preview["svg"], theme)
                assert {k: v for k, v in preview.items() if k != "svg"} == {k: v for k, v in original.items() if k != "svg"}
            assert _files(tmp_path / "state") == state_before
        assert _files(workspace) == before


def test_http_read_surface_imports_without_qt_model_or_automation(tmp_path):
    workspace = tmp_path / "workspace"
    _, project, version, _ = _legacy_workspace(workspace)
    script = '\nimport importlib.abc, sys\nclass BlockDesktop(importlib.abc.MetaPathFinder):\n    def find_spec(self, fullname, path=None, target=None):\n        if fullname == "main" or fullname == "qt_compat" or fullname.startswith(("PyQt", "PySide", "pywinauto")):\n            raise AssertionError("Desktop import: " + fullname)\nsys.meta_path.insert(0, BlockDesktop())\nfrom fastapi.testclient import TestClient\nfrom integrations.web.app import create_app\nfrom application.workbench import WorkbenchService\ndef forbidden():\n    raise AssertionError("Model factory invoked")\nservice = WorkbenchService(sys.argv[1], sys.argv[2], read_only=True, model_factory=forbidden)\napp = create_app(sys.argv[1], state_dir=sys.argv[2], origin="http://127.0.0.1:8765", service=service)\nwith TestClient(app, base_url="http://127.0.0.1:8765") as client:\n    assert client.get("/api/projects").status_code == 200\n    assert client.get("/api/projects/" + sys.argv[3] + "/versions/" + sys.argv[4] + "/program").status_code == 200\nassert \'ui.desktop.qt\' not in sys.modules and \'ui.desktop.main_window\' not in sys.modules\nassert \'application.model_api\' not in sys.modules\nassert "simulator.runtime" not in sys.modules\n'
    env = dict(os.environ, PYTHONPATH=str(Path("src").resolve()))
    result = subprocess.run([sys.executable, "-c", script, str(workspace), str(tmp_path / "state"), project, version],
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_local_project_creation_and_agent_api_boundaries(tmp_path):
    app = _app(tmp_path / "workspace", tmp_path / "state")
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/projects").status_code == 200
        workspace = client.get("/api/workspace")
        assert workspace.json()["read_only"] is False
        assert "set-cookie" not in workspace.headers
        assert "/api/session" not in app.openapi()["paths"]
        command = {"name": "Local project", "plc_model": "FX3U", "target_mode": "ladder"}
        created = client.post("/api/projects", json=command)
        assert created.status_code == 201, created.text
        assert created.json()["name"] == command["name"]
        assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 403
        assert client.get("/api/health", headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.options("/api/projects", headers={"Origin": ORIGIN}).status_code == 403
        assert client.post("/api/projects", json=command,
                           headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.post("/api/projects", json=command,
                           headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.get("/api/agent/tools").status_code == 403
        authorized = client.get("/api/agent/tools", headers={"Authorization": "Bearer " + AGENT})
        assert authorized.status_code == 200
        names = {tool["function"]["name"] for tool in authorized.json()["tools"]}
        assert "create_program_candidate" in names
        assert not {"approve_proposal", "write_plc", "force_device"} & names


def test_schema_failures_never_echo_secret_inputs(tmp_path):
    secret = "SECRET_DO_NOT_ECHO_624879"
    with TestClient(_app(tmp_path / "workspace", tmp_path / "state"), base_url=ORIGIN,
                    raise_server_exceptions=False) as client:
        headers = {"Origin": ORIGIN}
        cases = [("put", "/api/settings", {"api_key": {"value": secret}}),
                 ("post", "/api/projects", {"name": "test", "api_key": secret}),
                 ("post", "/api/jobs", {"kind": secret, "request_id": "invalid", "project_id": "p1"})]
        for method, path, body in cases:
            result = getattr(client, method)(path, json=body, headers=headers)
            assert result.status_code == 422, result.text
            assert secret not in result.text
            assert result.json()["error"]["code"] == "invalid_command"


def test_analysis_confirm_generate_preview_accept_and_replay_events(offline, tmp_path):
    provider = _Provider()
    workspace = tmp_path / "workspace"
    service = WorkbenchService(workspace, tmp_path / "state", model_factory=lambda: (provider, offline_runtime_profile()))
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        created = client.post("/api/projects", json={"name": "Generated project"}, headers=headers)
        assert created.status_code == 201, created.text
        project = created.json()["id"]
        command = {"kind": "analysis", "project_id": project, "request_id": "analysis-1",
                   "text": "FX3U X0 controls Y0", "response_language": "en"}
        analysis_job, analysis = _complete(client, service, client.post("/api/jobs", json=command, headers=headers))
        assert analysis["analysis"]["summary"] == "The input controls the output."
        assert analysis["spec_base_hash"] is None
        assert analysis["base_version_id"] is None
        confirmed = client.put(f"/api/projects/{project}/spec", json={"spec": analysis["spec_draft"], "expected_hash": None}, headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["valid"] is True, confirmed.text
        # Replaying an old task must carry its original basis so a client cannot
        # silently apply it as a draft against the newly confirmed specification.
        saved_project = client.get("/api/projects/" + project).json()
        replayed = client.get(f"/api/jobs/{analysis_job}/output").json()
        assert replayed["spec_base_hash"] is None
        assert saved_project["confirmed_spec_hash"] is not None
        assert client.get("/api/projects/" + project).json() == saved_project
        command.update(kind="generation", request_id="generation-1")
        submission = client.post("/api/jobs", json=command, headers=headers)
        job, generated = _complete(client, service, submission)
        repeated = client.post("/api/jobs", json=command, headers=headers)
        assert repeated.status_code == 202, repeated.text
        assert repeated.json()["id"] == job
        assert len(provider.requests) == 2
        proposal = generated["proposal_id"]
        pending = client.get("/api/proposals/" + proposal)
        assert pending.json()["status"] == "accepted"
        assert generated["version_id"] == pending.json()["result"]["version_id"]
        assert "_candidate_ir" not in pending.text
        assert "_confirmed_spec" not in pending.text
        assert client.get("/api/projects/" + project).json()["version_count"] == 1
        preview = client.get("/api/proposals/" + proposal + "/preview")
        assert preview.status_code == 200, preview.text
        assert "<svg" in preview.json()["svg"]
        assert preview.json()["ladder"]["rungs"] == _ladder()["rungs"]
        all_events = client.get(f"/api/jobs/{job}/events")
        assert all_events.status_code == 200
        ids = [int(line[4:]) for line in all_events.text.splitlines() if line.startswith("id: ")]
        assert ids == sorted(set(ids))
        assert len(ids) >= 4
        cursor = ids[len(ids) // 2]
        resumed = client.get(f"/api/jobs/{job}/events", headers={"Last-Event-ID": str(cursor)})
        resumed_ids = [int(line[4:]) for line in resumed.text.splitlines() if line.startswith("id: ")]
        assert resumed_ids == [value for value in ids if value > cursor]
        assert client.get(f"/api/jobs/{job}").json()["status"] == "completed"
        first = client.post(f"/api/proposals/{proposal}/decision", json={"decision": "accept"}, headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["proposal"]["status"] == "accepted"
        second = client.post(f"/api/proposals/{proposal}/decision", json={"decision": "accept"}, headers=headers)
        assert second.status_code == 200, second.text
        assert first.json()["proposal"]["result"] == second.json()["proposal"]["result"]
        assert client.get("/api/projects/" + project).json()["version_count"] == 1
        assert [r.response_language for r in provider.requests] == ["en", "en"]


def test_open_question_text_survives_new_and_preexisting_analysis_documents(offline, tmp_path):
    from application.workspace import atomic_json

    old_question = {"id": "Q1", "question": "What delay is needed?", "required": True,
                    "related_missing_info": "delay"}
    question = {"id": "Q1", "text": old_question["question"], "required": True,
                "related_missing_info": "delay"}

    class QuestionProvider(_Provider):
        def stream(self, request):
            self.requests.append(request)
            yield TextDelta(json.dumps({"summary": "Delay start", "approaches": [],
                                       "open_questions": [old_question]}))

    workspace, state = tmp_path / "workspace", tmp_path / "state"
    provider = QuestionProvider()
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, offline_runtime_profile()))
    headers = {"Origin": ORIGIN}
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        project = client.post("/api/projects", json={"name": "Delay start"}, headers=headers).json()["id"]
        job_id, output = _complete(client, service, client.post("/api/jobs", json={
            "project_id": project, "kind": "analysis", "analysis_mode": "design",
            "request_id": "planning-question", "text": "X0 controls Y0", "response_language": "en",
        }, headers=headers))
        assert len(provider.requests) == 1
        assert output["analysis"]["open_questions"] == output["spec_draft"]["open_questions"] == [question]

        job_path = service.state_dir / "outputs" / f"{job_id}.json"
        draft_path = service.store.project_dir(project) / "plc-spec.json"
        raw_output, raw_draft = (json.loads(path.read_bytes()) for path in (job_path, draft_path))
        for spec in (raw_output["analysis"], raw_output["spec_draft"], raw_draft):
            assert spec["open_questions"] == [question]
            spec["open_questions"] = [old_question]
        atomic_json(job_path, raw_output)
        atomic_json(draft_path, raw_draft)

        output = client.get(f"/api/jobs/{job_id}/output")
        document = client.get(f"/api/projects/{project}/spec-document")
        assert output.status_code == document.status_code == 200
        assert output.json()["analysis"]["open_questions"] == [question]
        assert output.json()["spec_draft"]["open_questions"] == [question]
        assert document.json()["draft"]["open_questions"] == [question]
        assert [row["path"] for row in document.json()["issues"]["errors"]] == ["$.open_questions[0]"]
        assert json.loads(draft_path.read_bytes())["open_questions"] == [old_question]


def test_linked_open_question_uses_the_parameter_answer_for_confirmation(tmp_path):
    from application.workspace import atomic_json

    workspace, state = tmp_path / "workspace", tmp_path / "state"
    headers = {"Origin": ORIGIN}
    with TestClient(_app(workspace, state), base_url=ORIGIN) as client:
        pid = client.post("/api/projects", json={"name": "Delay start"}, headers=headers).json()["id"]
        url = f"/api/projects/{pid}/spec-document"
        document = client.get(url).json()
        parameter = {"id": "delay", "name": "Choose a delay", "required": True, "options": ["1 s", "2 s"], "value": ""}
        duplicate = {"id": "q1", "question": "What delay is needed?", "required": True, "related_missing_info": "delay"}
        independent = {"id": "q2", "text": "Anything else?", "required": False, "related_missing_info": "other"}
        atomic_json(Path(document["path"]), {
            **document["draft"], "summary": "Delayed start",
            "requirements": [{"id": "r1", "text": "Start after the selected delay", "source": "user"}],
            "implementation_items": [{"id": "i1", "requirement_ids": ["r1"], "language": "ladder",
                                      "method": "Delay", "location": "MAIN", "state_owner": "Timer"}],
            "parameters": [parameter], "open_questions": [duplicate, independent],
        })
        document = client.get(url).json()
        assert document["draft"]["open_questions"] == [independent]
        assert [issue["path"] for issue in document["issues"]["errors"]] == ["$.parameters[0].value"]
        answered = {**parameter, "value": "2 s", "source": "user"}
        saved = client.patch(url, json={"expected_revision": document["draft_revision"], "changes": [
            {"section": "parameters", "id": "delay", "value": answered},
        ]}, headers=headers)
        assert saved.status_code == 200, saved.text
        confirmed = client.post(url + "/confirm", json={"expected_revision": saved.json()["draft_revision"]}, headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["confirmed_spec"]["parameters"][0]["value"] == "2 s"
        assert confirmed.json()["confirmed_spec"]["open_questions"] == [independent]


def test_design_confirmation_and_edits_extend_the_conversation_after_restart(offline, tmp_path):
    basis = [{"variant": "Input contact", "premise": "X0 controls Y0", "status": "known",
              "conclusion": "applicable", "references": [{"source": "request", "ref": "", "quote": "X0 controls Y0"}]}]
    class DesignProvider(_Provider):
        def stream(self, request):
            if request.response_contract.name != "analysis":
                yield from super().stream(request)
                return
            self.requests.append(request)
            yield TextDelta(json.dumps({
                "summary": "The input controls the output.",
                "approaches": [{"approach_id": "contact", "name": "Input contact",
                                "implementation_semantics": [],
                                "decision_basis": basis,
                                "generation_guide": "Drive the output from the input contact."}],
                "missing_info": [],
                "suggested_io": {"X": {"X0": "Input"}, "Y": {"Y0": "Output"}},
                "assumptions": [],
            }))

    provider = DesignProvider()
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    model_factory = lambda: (provider, offline_runtime_profile())
    headers = {"Origin": ORIGIN}
    service = WorkbenchService(workspace, state, model_factory=model_factory)
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        project = client.post("/api/projects", json={"name": "Conversation project"}, headers=headers).json()["id"]
        command = {"project_id": project, "response_language": "en"}
        analysis_id, analysis = _complete(client, service, client.post("/api/jobs", json={
            **command, "kind": "analysis", "request_id": "design", "analysis_mode": "design",
            "start_conversation": True, "text": "FX3U X0 controls Y0",
        }, headers=headers))
        assert analysis["analysis_mode"] == "design"
        document_path = f"/api/projects/{project}/spec-document"
        document = client.get(document_path).json()
        spec = client.post(document_path + "/confirm", json={
            "expected_revision": document["draft_revision"], "version_id": None,
        }, headers=headers)
        assert spec.status_code == 200, spec.text
        assert spec.json()["confirmed_spec"]["selected_approach"]["approach_id"] == "contact"
        assert spec.json()["confirmed_spec"]["selected_approach"]["decision_basis"] == basis
        command["conversation_id"] = analysis_id
        generation_id, generated = _complete(client, service, client.post("/api/jobs", json={
            **command, "kind": "generation", "request_id": "confirmed", "text": "Generate the confirmed program.",
        }, headers=headers))
        generation_packet = json.loads(provider.requests[-1].messages[-1].content)
        assert generation_packet["analysis_base"]["/confirmed_spec/selected_approach"] == "/approaches/0"
        assert "/confirmed_spec" not in generation_packet["context_changes"]["set"]
        assert not any("decision_basis" in key for key in generation_packet["context_changes"]["set"])

    service = WorkbenchService(workspace, state, model_factory=model_factory)
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        version = generated["version_id"]
        job_ids = [analysis_id, generation_id]
        for number, text in enumerate(("Keep X0 as the input.", "Keep Y0 as the output."), 1):
            edit_id, edited = _complete(client, service, client.post("/api/jobs", json={
                **command, "kind": "generation", "generation_action": "edit",
                "request_id": f"edit-{number}", "version_id": version, "text": text,
            }, headers=headers))
            assert service.jobs.get(edit_id)["conversation_id"] == analysis_id
            assert service.proposals.get(edited["proposal_id"])["base_version_id"] == version
            assert text in provider.requests[-1].messages[-1].content
            edit_packet = json.loads(provider.requests[-1].messages[-2].content)
            assert "context_changes" in edit_packet and "confirmed_spec" not in edit_packet
            assert not any(key.startswith("/confirmed_spec") for key in edit_packet["context_changes"].get("set", {}))
            job_ids.append(edit_id)
            version = edited["version_id"]

        assert len(provider.requests) == 4
        for previous, current in zip(provider.requests, provider.requests[1:]):
            assert current.messages[:len(previous.messages)] == previous.messages
            assert type(current.messages[len(previous.messages)]).__name__ == "AssistantMessage"
        assert provider.requests[1].response_contract.name == "compact_ladder"
        saved_turns = [state / "staging" / job_id / ".model-turn.json" for job_id in job_ids]
        assert all(path.is_file() for path in saved_turns)
        assert client.delete(f"/api/projects/{project}", headers=headers).is_success
        assert not any(path.exists() for path in saved_turns)


def test_agent_candidate_is_persisted_by_service_and_only_operator_accepts(tmp_path):
    workspace = tmp_path / "workspace"
    store = SessionStore(base_dir=workspace, legacy_dir=tmp_path)
    project = store.create_project("Connected agent candidate")["id"]
    before = _files(workspace)
    app = _app(workspace, tmp_path / "state")
    with TestClient(app, base_url=ORIGIN) as client:
        command = {"project_id": project, "name": "create_program_candidate", "arguments": {"ladder": _ladder()}, "call_id": "candidate-1"}
        result = client.post("/api/agent/tools/call", json=command, headers={"Authorization": "Bearer " + AGENT})
        assert result.status_code == 200, result.text
        assert result.json()["is_error"] is False, result.text
        assert result.json()["data"]["status"] == "confirmation_required"
        proposal = result.json()["proposal_id"]
        assert "_candidate_ir" not in result.text
        assert "_confirmed_spec" not in result.text
        assert _files(workspace) == before
        repeated = client.post("/api/agent/tools/call", json=command, headers={"Authorization": "Bearer " + AGENT})
        assert repeated.json()["proposal_id"] == proposal
        denied = client.post(f"/api/proposals/{proposal}/decision", json={"decision": "accept"},
                             headers={"Origin": "https://evil.example"})
        assert denied.status_code == 403
        accepted = client.post(f"/api/proposals/{proposal}/decision", json={"decision": "accept"})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["proposal"]["status"] == "accepted"
        assert store.get_project(project)["active_version_id"]
        assert len(store.get_project(project)["versions"]) == 1


def test_gx2_keyed_service_reconnect_keeps_original_proposal_and_operator_decision(tmp_path, monkeypatch):
    monkeypatch.setattr("application.gxw_delivery.installation", lambda: None)
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    store = SessionStore(base_dir=workspace, legacy_dir=tmp_path)
    project = store.create_project("Keyed GX2 operation")["id"]
    headers = {"Authorization": "Bearer " + AGENT}
    key = {"request_key": "agent-save-01"}
    command = {"project_id": project, "name": "create_program_candidate",
               "arguments": {**key, "ladder": _ladder()}, "call_id": "first"}
    route = "/api/agent/tools/call"
    with TestClient(_app(workspace, state), base_url=ORIGIN) as client:
        tools = client.get("/api/agent/tools", headers=headers).json()["tools"]
        candidate = next(row["function"] for row in tools if row["function"]["name"] == command["name"])
        assert "request_key" in candidate["parameters"]["properties"]
        first = client.post(route, json=command, headers=headers).json()
        assert first["data"]["data"]["request"]["state"] == "pending", first
        proposal = first["proposal_id"]
        assert not store.get_project(project)["versions"]

    with TestClient(_app(workspace, state), base_url=ORIGIN) as client:
        query = dict(project_id=project, name="get_operation_status", arguments=key, call_id="status")
        status = client.post(route, json=query, headers=headers).json()["data"]["data"]
        assert status["proposal_id"] == proposal and status["request"]["state"] == "pending"
        retry = client.post(route, json={**command, "call_id": "second"}, headers=headers).json()
        assert retry["call_id"] == "second" and retry["proposal_id"] == proposal
        assert retry["data"]["data"]["request"]["replayed"] and not store.get_project(project)["versions"]
        assert "_candidate_ir" not in json.dumps(retry)
        assert client.post(f"/api/proposals/{proposal}/decision", json={"decision": "accept"}).is_success
        updated = client.post(route, json=query, headers=headers).json()["data"]["data"]
        assert updated["request"]["state"] == "completed" and updated["version_id"]
        goal = updated["engineering_delivery"]
        assert goal["artifact"]["version_id"] == updated["version_id"] and goal["goal_status"] == "passed"
        checks = {"version_id": updated["version_id"], "required_checks": ["compile", "cold_reopen", "simulator2"]}
        evaluated = client.post(route, json={**query, "arguments": checks}, headers=headers).json()["data"]["data"]
        assert evaluated["engineering_delivery"]["goal_status"] == "unverified"
        conflict = client.post(route, json={**command, "call_id": "third",
            "arguments": {**command["arguments"], "program_name": "DIFFERENT"}}, headers=headers).json()
        assert conflict["data"]["error"]["code"] == "GX2_REQUEST_CONFLICT"
        assert len(store.get_project(project)["versions"]) == 1


def test_artifact_paths_cannot_escape_the_selected_version(tmp_path):
    workspace = tmp_path / "workspace"
    store, project, version, _ = _legacy_workspace(workspace)
    secret = tmp_path / "outside-secret.txt"
    secret.write_text("NEVER_RETURN_FILE_CONTENT", encoding="utf-8")
    record = store.get_project(project)
    record["versions"][0]["artifacts"]["leak"] = str(secret)
    store.save_project(record)
    with TestClient(_app(workspace, tmp_path / "state", read_only=True), base_url=ORIGIN) as client:
        for path in [f"/api/projects/{project}/versions/{version}/artifacts/leak",
                     "/api/projects/%2e%2e%5coutside-secret.txt"]:
            result = client.get(path)
            assert result.status_code in (400, 404), result.text
            assert "NEVER_RETURN_FILE_CONTENT" not in result.text
            assert str(secret) not in result.text


def test_two_tabs_cannot_accept_a_candidate_after_another_base_is_active(tmp_path):
    workspace = tmp_path / "workspace"
    store, project, version, _ = _legacy_workspace(workspace)
    with TestClient(_app(workspace, tmp_path / "state"), base_url=ORIGIN) as client:
        proposals = []
        for suffix in ("a", "b"):
            response = client.post("/api/agent/tools/call", json={
                "project_id": project, "version_id": version, "name": "create_program_candidate",
                "arguments": {"ladder": _ladder()}, "call_id": "tab-" + suffix,
            }, headers={"Authorization": "Bearer " + AGENT})
            assert response.status_code == 200, response.text
            proposals.append(response.json()["proposal_id"])
        headers = {"Origin": ORIGIN}
        first = client.post(f"/api/proposals/{proposals[1]}/decision", json={"decision": "accept"}, headers=headers)
        assert first.status_code == 200, first.text
        active = store.get_project(project)["active_version_id"]
        assert active != version
        stale = client.post(f"/api/proposals/{proposals[0]}/decision", json={"decision": "accept"}, headers=headers)
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "conflict"
        assert store.get_project(project)["active_version_id"] == active
        assert len(store.get_project(project)["versions"]) == 2


def test_refresh_during_generation_reads_same_running_job_without_restart(offline, tmp_path):
    entered, release = threading.Event(), threading.Event()
    class PausedProvider(_Provider):
        def stream(self, request):
            entered.set()
            assert release.wait(10), "Offline generation was not released"
            yield from super().stream(request)
    provider = PausedProvider()
    workspace = tmp_path / "workspace"
    store = SessionStore(base_dir=workspace, legacy_dir=tmp_path)
    project = store.create_project("Refresh during generation")["id"]
    service = WorkbenchService(workspace, tmp_path / "state", model_factory=lambda: (provider, offline_runtime_profile()))
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        response = client.post("/api/jobs", json={
            "kind": "generation", "project_id": project, "request_id": "refresh-generation",
            "text": "FX3U X0 controls Y0", "response_language": "en",
        }, headers=headers)
        try:
            assert response.status_code == 202, response.text
            job = response.json()["id"]
            assert entered.wait(5)
            current = client.get("/api/jobs/" + job)
            assert current.status_code == 200
            assert current.json()["status"] == "running"
            listed = client.get("/api/jobs", params={"project_id": project}).json()["jobs"]
            assert [item["id"] for item in listed] == [job]
            assert client.get("/api/workspace").json()["selected"] is True
            assert client.get(f"/api/jobs/{job}/output").status_code == 404
        finally:
            release.set()
        _, output = _complete(client, service, response)
        assert output["proposal_id"]
        assert len(provider.requests) == 1
        assert len(store.get_project(project)["versions"]) == 1
        assert store.get_project(project)["active_version_id"] == output["version_id"]


def test_live_activity_is_persisted_before_final_content_or_candidate_exists(offline, tmp_path):
    entered, release = threading.Event(), threading.Event()
    class PausedProvider(_Provider):
        def stream(self, request):
            yield TextDelta('{"summary":"')
            entered.set()
            assert release.wait(10)
            yield TextDelta('启停控制","approaches":[],"missing_info":[]}')
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state",
                              model_factory=lambda: (PausedProvider(), offline_runtime_profile()))
    with TestClient(_app(tmp_path / "workspace", tmp_path / "state", service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        project = service.create_project(name="Live analysis")["id"]
        response = client.post("/api/jobs", headers=headers, json={"kind": "analysis", "project_id": project,
            "request_id": "live-analysis", "text": "起保停", "response_language": "zh-CN"})
        try:
            assert response.status_code == 202
            job = response.json()["id"]
            assert entered.wait(5)
            assert client.get("/api/jobs/" + job).json()["status"] == "running"
            events = service.jobs.events(job)
            assert any(e["event_type"] == "model_progress" and e["payload"]["phase"] == "receiving" for e in events)
            assert any(e["event_type"] == "model_preview" and e["payload"].get("content") == '{"summary":"' for e in events)
            assert not any(e["event_type"] in ("content", "reasoning", "completed") for e in events)
            assert client.get(f"/api/jobs/{job}/output").status_code == 404
            assert client.get("/api/proposals").json()["proposals"] == []
        finally:
            release.set()
        _complete(client, service, response)


def test_language_preference_does_not_block_a_valid_program_autosave(offline, tmp_path):
    workspace = tmp_path / "workspace"
    store = SessionStore(base_dir=workspace, legacy_dir=tmp_path)
    project = store.create_project("Rejected language")["id"]
    provider = _Provider()
    provider.wrong_language = True
    before = _files(workspace)
    service = WorkbenchService(workspace, tmp_path / "state", model_factory=lambda: (provider, offline_runtime_profile()))
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        response = client.post("/api/jobs", json={
            "kind": "generation", "project_id": project, "request_id": "rejected-generation",
            "text": "FX3U X0 controls Y0", "response_language": "en",
        }, headers=headers)
        assert response.status_code == 202, response.text
        job = response.json()["id"]
        service.jobs._futures[job].result(timeout=15)
        state = client.get("/api/jobs/" + job).json()
        assert state["status"] == "completed"
        assert len(provider.requests) == 1
        assert provider.requests[0].enforce_response_language is False
        proposals = client.get("/api/proposals").json()["proposals"]
        assert len(proposals) == 1 and proposals[0]["status"] == "accepted"
        assert client.get(f"/api/jobs/{job}/output").status_code == 200
        assert list((tmp_path / "state" / "staging").rglob("*.svg"))
    assert _files(workspace) != before
    assert len(store.get_project(project)["versions"]) == 1


def test_retry_uses_original_command_after_project_messages_change(offline, tmp_path):
    workspace = tmp_path / "workspace"
    store = SessionStore(base_dir=workspace, legacy_dir=tmp_path)
    project = store.create_project("Stable request identity")["id"]
    provider = _Provider()
    captures = []
    def snapshot():
        captures.append(True)
        return provider, offline_runtime_profile()
    service = WorkbenchService(workspace, tmp_path / "state", model_factory=snapshot)
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        command = {"kind": "analysis", "project_id": project, "request_id": "stable-analysis-command",
                   "text": "FX3U X0 controls Y0", "response_language": "en"}
        original = client.post("/api/jobs", json=command, headers=headers)
        job, _ = _complete(client, service, original)
        with service.lock.thread_lock:
            store.add_message(project, "assistant", "Another completed conversation message.")
        retried = client.post("/api/jobs", json=command, headers=headers)
        assert retried.status_code == 202, retried.text
        assert retried.json()["id"] == job
        assert retried.json()["status"] == "completed"
        assert len(provider.requests) == len(captures) == 1
        assert len(client.get("/api/jobs").json()["jobs"]) == 1
        changed = client.post("/api/jobs", json={**command, "text": "Changed command with reused identity"}, headers=headers)
        assert changed.status_code == 409


def test_cancel_approved_job_waiting_for_engineering_lock_never_calls_executor(tmp_path, monkeypatch):
    from concurrent.futures import Future
    workspace = tmp_path / "workspace"
    _, project, version, _ = _legacy_workspace(workspace)
    service = WorkbenchService(workspace, tmp_path / "state")
    import application.execution
    monkeypatch.setattr(application.execution, "read_gx_environment", lambda: {
        "status": "ready", "passed": True, "desktop_execution_required": True,
        "gx_works2_running": True, "project_open": True, "message": "GX Works2 已运行。",
    })
    attempts, release, held = threading.Event(), threading.Event(), threading.Event()
    executor_calls, holders = [], []
    with TestClient(_app(workspace, tmp_path / "state", service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        created = client.post("/api/proposals", json={"action": "gx_import", "project_id": project,
                              "version_id": version, "request_id": "cancel-approved-import"}, headers=headers)
        assert created.status_code == 201, created.text
        proposal = created.json()["id"]
        underlying = service.lock.thread_lock

        class ObservedLock:
            def __enter__(self):
                if threading.current_thread().name.startswith("plc-job"):
                    attempts.set()
                underlying.acquire()
                return self
            def __exit__(self, *_args):
                underlying.release()

        def hold_engineering_lock():
            with underlying:
                held.set()
                assert release.wait(10), "Test did not release engineering lock"

        original_submit = service.jobs.submit
        def gated_submit(kind, snapshot, worker, request_id=None):
            holder = threading.Thread(target=hold_engineering_lock)
            holders.append(holder)
            holder.start()
            assert held.wait(5)
            return original_submit(kind, snapshot, worker, request_id=request_id)

        def fake_executor(*args, **kwargs):
            executor_calls.append((args, kwargs))
            future = Future()
            future.set_result({"status": "unavailable", "passed": False})
            return future

        monkeypatch.setattr(service.lock, "thread_lock", ObservedLock())
        monkeypatch.setattr(service.jobs, "submit", gated_submit)
        monkeypatch.setattr(service.execution, "submit_approved", fake_executor)
        try:
            approved = client.post(f"/api/proposals/{proposal}/decision", json={"decision": "accept"}, headers=headers)
            assert approved.status_code == 200, approved.text
            job = approved.json()["job"]["id"]
            # This event fires at the actual engineering-lock acquire attempt,
            # after any misplaced checkpoint before that lock would have run.
            assert attempts.wait(5)
            assert client.get("/api/jobs/" + job).json()["status"] == "running"
            cancelled = client.post(f"/api/jobs/{job}/cancel", headers=headers)
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["cancel_requested"] is True
        finally:
            release.set()
            for holder in holders:
                holder.join(timeout=5)
        service.jobs._futures[job].result(timeout=5)
        assert client.get("/api/jobs/" + job).json()["status"] == "cancelled"
        assert executor_calls == []
        assert client.get("/api/proposals/" + proposal).json()["status"] == "pending"



def test_web_generation_developer_header_is_explicit_job_input(tmp_path):
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(
        workspace, state, model_factory=lambda: pytest.fail("Header routing must not initialize a model")
    )
    captured = []
    timestamp = "2026-09-29T00:00:00+00:00"

    def capture(command):
        captured.append(command)
        return {
            "id": f"captured-{len(captured)}",
            "kind": command["kind"],
            "status": "queued",
            "last_sequence": 0,
            "project_id": command.get("project_id"),
            "version_id": command.get("version_id"),
            "created_at": timestamp,
        }

    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        service.submit = capture
        command = {
            "kind": "generation",
            "project_id": "developer-setting-test",
            "version_id": None,
            "text": "Generate",
            "response_language": "zh-CN",
        }
        for index, (wire, expected) in enumerate((("0", False), ("1", True)), start=1):
            response = client.post(
                "/api/jobs",
                json={**command, "request_id": f"developer-{index}"},
                headers={
                    **headers,
                    "X-GX-Construction-Examples": wire,
                    "X-GX-Fresh-Confirmed-Generation": wire,
                },
            )
            assert response.status_code == 202, response.text
            assert captured[-1]["construction_examples"] is expected
            assert captured[-1]["fresh_confirmed_generation"] is expected

        invalid = client.post(
            "/api/jobs",
            json={**command, "request_id": "developer-invalid"},
            headers={**headers, "X-GX-Fresh-Confirmed-Generation": "maybe"},
        )
        assert invalid.status_code == 400
        assert len(captured) == 2



@pytest.mark.parametrize("route", ["developer_header", "regenerate_action"])
def test_fresh_confirmed_ab_rerun_ignores_existing_version_and_reenters_compact_agent(tmp_path, monkeypatch, route):
    from application import generation_agent as agent_b

    workspace, state = tmp_path / "workspace", tmp_path / "state"
    provider = _Provider()
    service = WorkbenchService(
        workspace, state, model_factory=lambda: (provider, offline_runtime_profile())
    )
    monkeypatch.setattr(agent_b, "_build_knowledge_context", lambda *a, **k: "")
    spec = {
        "summary": "X0 controls Y0",
        "io_table": [
            {"address": "X0", "kind": "X", "label": "Input"},
            {"address": "Y0", "kind": "Y", "label": "Output"},
        ],
        "parameters": [],
        "selected_approach": {
            "approach_id": "direct",
            "name": "direct",
            "generation_contract": {
                "required_structures": ["direct_logic"],
                "forbidden_structures": [],
                "required_opcodes": ["OUT"],
                "forbidden_opcodes": [],
                "required_devices": ["X0", "Y0"],
                "forbidden_devices": [],
            },
        },
    }

    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        project = client.post(
            "/api/projects", json={"name": "A/B rerun", "plc_model": "FX3U"}, headers=headers
        ).json()["id"]
        service.store.set_confirmed_spec(project, spec)

        first = client.post("/api/jobs", headers={
            **headers,
            "X-GX-Construction-Examples": "0",
            "X-GX-Fresh-Confirmed-Generation": "1",
        }, json={
            "kind": "generation", "project_id": project, "request_id": "ab-off",
            "text": "Generate", "response_language": "zh-CN",
        })
        _, first_output = _complete(client, service, first)
        assert first_output["generation"]["first_pass_pipeline"]["mode"] == "confirmed_spec"
        assert first_output["generation"]["generation_handoff"]["construction_examples"]["enabled"] is False
        assert client.get(f"/api/projects/{project}").json()["version_count"] == 1

        second = client.post("/api/jobs", headers={
            **headers,
            "X-GX-Construction-Examples": "1",
            "X-GX-Fresh-Confirmed-Generation": "1" if route == "developer_header" else "0",
        }, json={
            "kind": "generation", "project_id": project, "request_id": "ab-on",
            "text": "Generate", "response_language": "zh-CN",
            **({"generation_action": "regenerate", "version_id": first_output["version_id"]}
               if route == "regenerate_action" else {}),
        })
        _, second_output = _complete(client, service, second)

        assert second_output["generation"]["first_pass_pipeline"]["mode"] == "confirmed_spec"
        if route == "regenerate_action":
            assert second_output["generation_action"] == "regenerate"
        handoff = second_output["generation"]["generation_handoff"]
        # The header enables routing, not unconditional example injection.
        # direct_logic has no high-confidence archetype in the current corpus,
        # so a fresh rerun is valid with zero routed examples.
        assert handoff["construction_examples"]["requested"] is True
        assert handoff["construction_examples"]["enabled"] is False
        assert handoff["construction_examples"]["reason"] == "no_primary_match"
        assert handoff["construction_examples"]["route"]["selected_ids"] == []
        assert handoff["confirmed_spec_sha256"] == first_output["generation"]["generation_handoff"]["confirmed_spec_sha256"]
        assert client.get(f"/api/projects/{project}").json()["version_count"] == 2

    assert len(provider.requests) == 2
    assert [request.response_contract.name for request in provider.requests] == ["compact_ladder", "compact_ladder"]
    off_prompt = provider.requests[0].messages[0].content
    on_prompt = provider.requests[1].messages[0].content
    assert "# Routed construction examples" not in off_prompt
    assert "# Routed construction examples" not in on_prompt
    assert off_prompt == on_prompt


def test_spec_draft_projection_uses_workbench_services_without_persistence(tmp_path, monkeypatch):
    app = _app(tmp_path / "workspace", tmp_path / "state", read_only=True)
    calls = []
    def row(row=None, address=None):
        calls.append((row, address))
        return {"address": address, "kind": "from-service"}
    monkeypatch.setattr(app.state.service, "edit_spec_io_row", row)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        before = _files(tmp_path)
        response = client.post("/api/spec/io-row", json={"address": "X0"}, headers=headers)
        assert response.status_code == 200 and response.json()["kind"] == "from-service"
        assert calls == [(None, "X0")]
        spec = {"operation_intents": [{"execution": {"trigger": "falling"},
                "enable": {"op": "device", "name": "X0"}, "effects": [{"kind": "range_shift", "direction": "unknown"}]}]}
        response = client.post("/api/spec/presentation", json={"spec": spec}, headers=headers)
        assert response.status_code == 200
        operation = response.json()["operation_intents"][0]
        assert operation["enable"] == "X0" and operation["effects"] == ["待核对"]
        assert operation["execution"] == "条件从成立变为断开时执行"
        assert _files(tmp_path) == before

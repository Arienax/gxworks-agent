# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Model configuration acceptance without network, real keys or user files."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.settings import SettingsService


@pytest.fixture
def settings_env(tmp_path, monkeypatch):
    import storage.config as config_manager
    import storage.credentials as credential_store
    import model_runtime.provider as model_provider
    import shared.paths as resource_paths
    config_path = tmp_path / "user" / "config.json"
    template = tmp_path / "config.default.json"
    config = {"language": "zh-CN", "activeModelProfileId": "fake", "modelProfiles": [{
        "id": "fake", "name": "Fake", "adapter": "openai_compatible", "baseUrl": "https://example.invalid/v1",
        "model": "model-a", "credentialTarget": "test-target", "capabilities": {"tools": True},
        "generationDefaults": {"temperature": 0.3}, "requestOverrides": {"extra_body": {"thinking": {"type": "enabled"}}}}]}
    template.write_text(json.dumps(config), encoding="utf-8")
    keys, writes, deletes, calls = {}, [], [], []
    def put(key, target):
        if not str(key).strip():
            raise ValueError("Empty key")
        keys[target] = str(key).strip()
        writes.append((target, key))
    def remove(target):
        keys.pop(target, None)
        deletes.append(target)
    def probe(profile, key):
        calls.append((copy.deepcopy(profile), key))
        return "连接成功，API Key 和服务地址有效。"
    monkeypatch.setattr(config_manager, "get_config_path", lambda: config_path)
    monkeypatch.setattr(config_manager, "get_observations_path", lambda: tmp_path / "observations.sqlite")
    resource_path = resource_paths.resource_path
    monkeypatch.setattr(resource_paths, "resource_path", lambda name: template if name == "config.default.json" else resource_path(name))
    monkeypatch.setattr(config_manager, "load_full_config", lambda: pytest.fail("Settings must not invoke desktop migration"))
    monkeypatch.setattr(credential_store, "read_api_key", lambda target: keys.get(target, ""))
    monkeypatch.setattr(credential_store, "write_api_key", put)
    monkeypatch.setattr(credential_store, "delete_api_key", remove)
    monkeypatch.setattr(model_provider, "test_model_profile", probe)
    monkeypatch.setattr(model_provider, "create_provider", lambda profile, key: SimpleNamespace(profile=copy.deepcopy(profile), api_key=key))
    def persist(value):
        config_path.parent.mkdir(exist_ok=True)
        config_path.write_text(json.dumps(value), encoding="utf-8")
    return SimpleNamespace(path=config_path, template=template, config=config, keys=keys, writes=writes,
                           deletes=deletes, calls=calls, persist=persist, service=SettingsService())


def _profile(settings, profile_id="fake"):
    return next(p for p in settings["profiles"] if p["id"] == profile_id)


def test_saved_generic_profile_picks_up_reasoning_preset_and_can_save_an_effort(settings_env):
    from model_runtime.catalog import resolve_capabilities
    from model_runtime.contract import CapabilityContract, contract_scope
    from model_runtime.provider import ModelRequest, OpenAICompatibleProvider, UserMessage

    env = settings_env
    model = "gpt-6-luna"
    endpoint = "https://api.openai.com/v1"
    generic_profile = {"adapter": "openai_compatible", "model": model, "baseUrl": "https://example.invalid/v1"}
    contract = CapabilityContract.from_dict(resolve_capabilities(generic_profile, api_key="key")["contract"])
    scope = contract_scope({**generic_profile, "baseUrl": endpoint}, contract.parameters, api_key="key")
    saved = {**contract.to_dict(), "scope": scope}
    selections = {"scope": scope, "parameters": {"max_completion_tokens": {"mode": "value", "value": 4096}}}
    result = env.service.create_profile(id="luna", name="Luna", model=model, base_url=endpoint,
                                        api_key="key", contract=saved, user_settings=selections)
    row = _profile(result, "luna")
    assert row["contract"]["parameters"]["reasoning_effort"]["domain"]["values"] == [
        "none", "low", "medium", "high", "xhigh", "max",
    ]
    assert row["user_settings"]["parameters"] == selections["parameters"]
    assert "gpt-6-luna" in env.path.read_text(encoding="utf-8")

    row["user_settings"]["parameters"]["reasoning_effort"] = {"mode": "value", "value": "xhigh"}
    result = env.service.update(profile={key: row[key] for key in ("id", "contract", "user_settings")})
    assert result["active_profile_id"] == "fake"
    env.service.update(active_profile_id="luna")
    frozen, _ = env.service.model_snapshot()
    provider = OpenAICompatibleProvider(frozen.profile, frozen.api_key, client=object())
    params = provider._request_params(ModelRequest((UserMessage("fixture"),), stream=False))
    assert params["reasoning"]["effort"] == "xhigh"
    assert params["max_output_tokens"] == 4096
    assert env.calls == []


@pytest.mark.parametrize("model", ["gpt-5.6-luna", "gpt-6-luna", "gpt-6.1-sol"])
def test_openai_responses_restores_max_for_saved_presets(settings_env, model):
    from model_runtime.catalog import resolve_capabilities
    from model_runtime.provider import ModelRequest, OpenAICompatibleProvider, UserMessage

    service = settings_env.service
    endpoint = "https://api.openai.com/v1"
    profile = {"adapter": "openai_compatible", "baseUrl": endpoint, "model": model}
    contract = resolve_capabilities(profile, api_key="key")["contract"]
    levels = contract["parameters"]["reasoning_effort"]["domain"]["values"]
    assert levels[-1] == "max"
    selections = {"scope": contract["scope"], "parameters": {"reasoning_effort": {"mode": "value", "value": "max"}},
                  "request_parameters": {"max_completion_tokens": 4096}}
    service.create_profile(id="openai", name="OpenAI", model=model, base_url=endpoint, api_key="key",
                           contract=contract, user_settings=selections)
    service.update(active_profile_id="openai")
    before = settings_env.path.read_bytes()
    row = _profile(service.public_settings(), "openai")
    assert "max" in row["contract"]["parameters"]["reasoning_effort"]["domain"]["values"]
    assert row["user_settings"]["parameters"]["reasoning_effort"] == selections["parameters"]["reasoning_effort"]
    saved, _ = service.model_snapshot()
    provider = OpenAICompatibleProvider(saved.profile, saved.api_key, client=object())
    wire = provider._request_params(ModelRequest((UserMessage("fixture"),), stream=True))
    assert wire["reasoning"]["effort"] == "max"
    assert wire["max_output_tokens"] == 4096
    assert settings_env.path.read_bytes() == before


def test_custom_reasoning_levels_round_trip_with_their_wire_values(settings_env):
    from model_runtime.provider import ModelRequest, OpenAICompatibleProvider, UserMessage

    service = settings_env.service
    draft = {
        "name": "Custom gateway", "base_url": "https://gateway.invalid/v1", "model": "tenant-model",
        "capability_overrides": {"parameters": {"reasoning_effort": {
            "type": "enum", "status": "supported", "source": "manual",
            "domain": {"enforcement": "hard", "values": ["quick", "deep"]},
            "ui_hint": {"reasoning_levels": {"off": None, "low": "quick", "high": "deep", "max": "deep"}},
        }}},
    }
    contract = service.detect_profile(**draft, api_key="key", mode="resolve")["discovery"]["contract"]
    service.create_profile(id="gateway", **draft, api_key="key", contract=contract)
    service.update(active_profile_id="gateway")

    def save_selection(selection):
        row = _profile(service.public_settings(), "gateway")
        row["user_settings"]["parameters"]["reasoning_effort"] = selection
        result = service.update(profile={key: row[key] for key in ("id", "contract", "user_settings")})
        assert _profile(result, "gateway")["user_settings"]["parameters"]["reasoning_effort"] == selection
        saved, _ = service.model_snapshot()
        provider = OpenAICompatibleProvider(saved.profile, saved.api_key, client=object())
        return provider._request_params(ModelRequest((UserMessage("fixture"),), stream=False))

    assert save_selection({"mode": "value", "value": "deep", "level": "max"})["reasoning_effort"] == "deep"
    assert "reasoning_effort" not in save_selection({"mode": "omit", "level": "off"})
    with pytest.raises(ValueError, match="declared reasoning level"):
        save_selection({"mode": "value", "value": "quick", "level": "max"})
    assert settings_env.calls == []


def test_custom_request_parameters_round_trip_into_the_request_body(settings_env):
    import httpx
    from openai import OpenAI
    from responses_fixture import chat_body

    from model_runtime.provider import ModelRequest, OpenAICompatibleProvider, UserMessage

    service = settings_env.service
    endpoint = "https://gateway.invalid/v1"
    draft = {"name": "Custom gateway", "base_url": endpoint, "model": "custom-model"}
    contract = service.detect_profile(**draft, api_key="key", mode="resolve")["discovery"]["contract"]
    overrides = {"temperature": 0.73, "top_k": 30, "stop": ["END"], "vendor_options": {"enabled": False}}
    selections = {"scope": contract["scope"], "parameters": {"temperature": {"mode": "omit"}},
                  "request_parameters": overrides}
    result = service.create_profile(id="gateway", **draft, api_key="key", contract=contract, user_settings=selections)
    assert _profile(result, "gateway")["user_settings"] == selections
    service.update(active_profile_id="gateway")

    receipt = service.preview_request(profile={"id": "gateway"}, scenario="text")
    rows = {row["name"]: row for row in receipt["parameters"]}
    assert rows["top_k"]["sent"] and rows["top_k"]["value"] == 30
    assert rows["vendor_options"]["sent"] and rows["vendor_options"]["redacted"]

    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(200, json=chat_body("OK"))

    def send():
        saved, _ = service.model_snapshot()
        transport = httpx.Client(transport=httpx.MockTransport(respond))
        with OpenAI(api_key=saved.api_key, base_url=endpoint, http_client=transport) as client:
            provider = OpenAICompatibleProvider(saved.profile, saved.api_key, client=client)
            list(provider.stream(ModelRequest((UserMessage("fixture"),), stream=False)))
        return sent[-1]

    body = send()
    assert {name: body[name] for name in overrides} == overrides
    for invalid in ({"messages": []}, {"input": []}, {"previous_response_id": "resp_foreign"},
                    {"reasoning_effort": "high"}, {"vendor_options": {"api_key": "private"}}):
        with pytest.raises(ValueError):
            service.update(profile={"id": "gateway", "user_settings": {**selections, "request_parameters": invalid}})
    assert _profile(service.public_settings(), "gateway")["user_settings"] == selections

    service.update(profile={"id": "gateway", "user_settings": {**selections, "request_parameters": {"top_k": 30}}})
    assert not {"temperature", "stop", "vendor_options"}.intersection(send())


def test_legacy_projection_and_model_snapshot_never_migrate(settings_env):
    env = settings_env
    legacy = {"language": "en", "base_url": "https://custom.invalid/v1", "default_model": "old-model",
              "api_key": "inline-old-secret", "request_template": {"temperature": 0.8, "max_tokens": 200}}
    env.persist(legacy)
    before = env.path.read_bytes()
    result = env.service.public_settings()
    selected = _profile(result, result["active_profile_id"])
    assert selected["model"] == "old-model" and selected["configured"]
    assert selected["user_settings"]["parameters"]["temperature"] == {
        "mode": "value", "value": 0.8
    }
    assert not {"capabilities", "generation_defaults", "request_overrides", "parameter_support"}.intersection(selected)
    provider, snapshot = env.service.model_snapshot()
    assert provider.api_key == "inline-old-secret"
    assert snapshot == {"profile_id": "custom-current", "profile_name": selected["name"], "model": "old-model", "response_language": "en"}
    assert env.path.read_bytes() == before and not env.writes and not env.deletes
    assert "inline-old-secret" not in json.dumps(result)


def test_missing_config_reads_template_without_creating_file(settings_env):
    env = settings_env
    before = env.template.read_bytes()
    assert _profile(env.service.public_settings())["model"] == "model-a"
    assert not env.path.parent.exists() and env.template.read_bytes() == before
    assert not env.writes and not env.calls


def test_explicit_save_migrates_legacy_key_to_original_profile_when_switching(settings_env):
    from storage.credentials import credential_target_for_profile
    env = settings_env
    env.persist({"base_url": "https://custom.invalid", "default_model": "old-model", "api_key": "old-key"})
    env.service.update(active_profile_id="deepseek-default", language="ja")
    saved = json.loads(env.path.read_text(encoding="utf-8"))
    assert "api_key" not in saved and "base_url" not in saved
    assert env.keys[credential_target_for_profile("custom-current")] == "old-key"
    assert credential_target_for_profile("deepseek-default") not in env.keys


def test_create_update_sample_and_delete_profile_with_isolated_key(settings_env):
    from storage.credentials import credential_target_for_profile
    env = settings_env
    created = env.service.create_profile(
        id="custom-two", name="Second", base_url="http://localhost:8080/v1",
        model="other", api_key="second-key",
    )
    assert _profile(created, "custom-two")["deletable"]
    assert env.keys[credential_target_for_profile("custom-two")] == "second-key"
    assert "second-key" not in json.dumps(created) and "credentialTarget" not in json.dumps(created)
    changed = env.service.update(
        active_profile_id="custom-two",
        profile={"id": "custom-two", "name": "Renamed"},
    )
    assert _profile(changed, "custom-two")["name"] == "Renamed"
    final = env.service.delete_profile("custom-two")
    assert not any(p["id"] == "custom-two" for p in final["profiles"])
    assert final["active_profile_id"] != "custom-two"
    assert credential_target_for_profile("custom-two") in env.deletes


def test_backend_generates_custom_id_and_credential_target(settings_env):
    result = settings_env.service.create_profile(name="Auto", base_url="https://example.invalid", model="auto")
    selected = next(p for p in result["profiles"] if p["name"] == "Auto")
    assert selected["id"].startswith("custom_")
    saved = json.loads(settings_env.path.read_text(encoding="utf-8"))
    private = next(p for p in saved["modelProfiles"] if p["id"] == selected["id"])
    assert private["credentialTarget"].endswith(selected["id"])


def test_delete_missing_profile_rejected_without_writes(settings_env):
    with pytest.raises(ValueError):
        settings_env.service.delete_profile("missing-profile")
    assert not settings_env.path.exists() and not settings_env.deletes


def test_key_commands_do_not_affect_other_profiles_or_revive_legacy_key(settings_env):
    from storage.credentials import CREDENTIAL_TARGET
    env = settings_env
    env.service.set_key("fake", "new-key")
    assert _profile(env.service.public_settings())["configured"]
    env.keys[CREDENTIAL_TARGET] = "legacy-global"
    env.service.delete_key("fake")
    assert not _profile(env.service.public_settings())["configured"]
    assert env.keys[CREDENTIAL_TARGET] == "legacy-global"
    env.persist({"base_url": "https://custom.invalid", "default_model": "old-model", "api_key": "inline-key"})
    env.service.delete_key("custom-current")
    assert not _profile(env.service.public_settings(), "custom-current")["configured"]
    assert "api_key" not in json.loads(env.path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("existing_current_key", [None, "current-key"])
def test_profile_credential_prefix_migration_does_not_revive_deleted_key(settings_env, monkeypatch, existing_current_key):
    import storage.config as config_manager
    from storage import credentials

    env = settings_env
    monkeypatch.setattr(config_manager, "read_api_key", credentials.read_api_key)
    monkeypatch.setattr(config_manager, "write_api_key", credentials.write_api_key)
    old = credentials.LEGACY_PROFILE_CREDENTIAL_PREFIX + "fake"
    current = credentials.credential_target_for_profile("fake")
    env.config["modelProfiles"][0]["credentialTarget"] = old
    env.persist(env.config)
    env.keys[old] = "old-key"
    if existing_current_key:
        env.keys[current] = existing_current_key

    assert _profile(env.service.public_settings())["configured"]
    assert not env.writes
    env.service.update(language="ja")
    assert json.loads(env.path.read_bytes())["modelProfiles"][0]["credentialTarget"] == current
    assert env.keys[current] == (existing_current_key or "old-key")
    assert env.keys[old] == "old-key"

    env.service.delete_key("fake")
    assert not _profile(env.service.public_settings())["configured"]
    assert current not in env.keys
    assert env.keys[old] == "old-key"


@pytest.mark.parametrize("values", [
    {"credentialTarget": "stolen-target"}, {"id": "different"},
    {"request_overrides": {"extra_body": {"api_key": "nested-secret"}}},
    {"generation_defaults": {"headers": {"Authorization": "Bearer secret"}}},
    {"request_overrides": {"extra_body": [{"credential_target": "secret"}]}},
    {"request_overrides": {"extra_body": {"gateway_token": "nested-secret"}}},
    {"request_overrides": {"extra_body": {"key": "nested-secret"}}},
    {"capabilities": {"private_payload": True}}, {"capabilities": {"tools": "yes"}},
    {"base_url": "https://name:password@example.invalid/v1"},
    {"base_url": "https://example.invalid/v1?api_key=secret"},
    {"generation_defaults": {"temperature": float("nan")}},
    *({"request_overrides": {"extra_body": {key: "nested-secret"}}}
      for key in ("Api.Key", "vendorPassword", "X-Authorization", "extra-headers")),
])
def test_unsafe_profile_values_rejected_before_persistence(settings_env, values):
    profile = {"id": "fake", **values}
    with pytest.raises(ValueError):
        settings_env.service.update(profile=profile)
    assert not settings_env.path.exists() and not settings_env.writes


def test_public_advanced_values_strip_nested_credentials_and_url_credentials(settings_env):
    env = settings_env
    config = copy.deepcopy(env.config)
    item = config["modelProfiles"][0]
    item["baseUrl"] = "https://name:password@example.invalid/v1?api_key=url-secret"
    item["requestOverrides"] = {"headers": {"Authorization": "header-secret"},
        "extra_body": {"thinking": {"type": "enabled"}, "apiKey": "nested-secret", "_private": "private-secret"}}
    item["capabilities"] = {"tool_stream": True, "thinking_required": True, "password": True}
    env.persist(config)
    before = env.path.read_bytes()
    public = env.service.public_settings()
    wire = json.dumps(public)
    for private in ("password", "url-secret", "header-secret", "nested-secret", "private-secret"):
        assert private not in wire
    published = _profile(public)
    assert not {"capabilities", "generation_defaults", "request_overrides", "parameter_support"}.intersection(published)
    assert env.path.read_bytes() == before


def test_test_connection_uses_unsaved_draft_and_key_without_any_mutation(settings_env, monkeypatch):
    import model_runtime.provider as model_provider
    env = settings_env
    monkeypatch.setattr(model_provider, "create_provider",
        lambda *args, **kwargs: pytest.fail("connection test must not run capability discovery"))
    result = env.service.test_connection(
        "fake", profile={"id": "fake", "model": "draft-model"},
        api_key="temporary-secret",
    )
    assert result["status"] == "connected"
    assert result["message"] == "连接成功，API Key 和服务地址有效。"
    profile, key = env.calls[0]
    assert key == "temporary-secret" and profile["model"] == "draft-model"
    assert not env.path.exists() and not env.writes and not env.deletes
    assert _profile(env.service.public_settings())["model"] == "model-a"


def test_test_connection_does_not_echo_provider_errors(settings_env, monkeypatch):
    import model_runtime.provider as model_provider
    env = settings_env
    def failed(*args):
        raise model_provider.ModelProviderError("Authentication Bearer very-private-key D:\\private\\config.json", code="authentication")
    monkeypatch.setattr(model_provider, "test_model_profile", failed)
    result = env.service.test_connection("fake", api_key="very-private-key")
    assert result["status"] == "failed" and result["error_code"] == "authentication"
    assert "very-private-key" not in json.dumps(result) and "private" not in result["message"]
    assert not env.path.exists()


def test_settings_change_does_not_modify_existing_provider_snapshot(settings_env):
    env = settings_env
    env.keys["test-target"] = "key-a"
    provider, snapshot = env.service.model_snapshot()
    env.service.update(
        profile={"id": "fake", "model": "model-b"},
        api_key="key-b", language="ja",
    )
    assert provider.profile["model"] == "model-a" and provider.profile["generationDefaults"]["temperature"] == 0.3
    assert provider.api_key == "key-a" and snapshot["response_language"] == "zh-CN"
    assert "key-a" not in json.dumps(snapshot)


def test_local_settings_commands_check_origin_and_redact_secrets(settings_env, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from integrations.web.app import create_app
    origin = "http://127.0.0.1:8765"
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state", settings=settings_env.service)
    app = create_app(service.store.base_dir, service=service, origin=origin, agent_token="agent")
    with TestClient(app, base_url=origin) as client:
        commands = [("post", "/api/settings/profiles", {"id": "new", "name": "New", "model": "new", "base_url": "https://example.invalid"}),
                    ("put", "/api/settings/profiles/fake/key", {"api_key": "secret"}),
                    ("delete", "/api/settings/profiles/fake/key", None),
                    ("delete", "/api/settings/profiles/fake", None),
                    ("post", "/api/settings/profiles/fake/test", {"api_key": "secret"})]
        for method, path, body in commands:
            assert client.request(method, path, json=body, headers={"Origin": "https://other.example"}).status_code == 403
        headers = {"Origin": origin}
        result = client.put("/api/settings/profiles/fake/key", json={"api_key": "secret"}, headers=headers)
        assert result.status_code == 200 and "secret" not in result.text
        result = client.post("/api/settings/profiles/fake/test", json={}, headers=headers)
        assert result.status_code == 200 and result.json()["status"] == "connected"
        result = client.post("/api/settings/profiles", json={"name": "New", "model": "new", "base_url": "https://example.invalid",
            "credentialTarget": "secret-target"}, headers=headers)
        assert result.status_code == 422 and "secret-target" not in result.text
        result = client.put("/api/settings", json={"profile": {"id": "fake", "request_overrides": {
            "extra_body": {"api_key": "nested-secret"}}}}, headers=headers)
        assert result.status_code == 422 and "nested-secret" not in result.text


def test_read_only_server_rejects_even_explicit_connection_test(settings_env, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from integrations.web.app import create_app
    origin = "http://127.0.0.1:8765"
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state", read_only=True, settings=settings_env.service)
    with TestClient(create_app(service.store.base_dir, service=service, origin=origin), base_url=origin) as client:
        response = client.post("/api/settings/profiles/fake/test", json={"api_key": "secret"},
            headers={"Origin": origin})
        assert response.status_code == 403
    assert not settings_env.calls and not settings_env.path.exists()


def test_browser_demo_uses_real_settings_with_only_temporary_io(tmp_path, monkeypatch):
    import storage.config as config_manager
    import storage.credentials as credential_store
    import model_runtime.provider as model_provider
    from scripts.web_demo import isolated_demo_settings
    def forbidden(*args, **kwargs):
        pytest.fail("Demo touched a real credential or network dependency")
    for module in (credential_store, config_manager):
        monkeypatch.setattr(module, "read_api_key", forbidden)
        monkeypatch.setattr(module, "write_api_key", forbidden)
    monkeypatch.setattr(credential_store, "delete_api_key", forbidden)
    monkeypatch.setattr(model_provider, "test_model_profile", forbidden)
    with isolated_demo_settings(tmp_path, lambda profile, key: SimpleNamespace(profile=profile, api_key=key)) as service:
        assert type(service) is SettingsService
        assert _profile(service.public_settings(), "offline")["configured"]
        service.create_profile(
            id="demo-custom", name="Custom demo", model="demo-model",
            base_url="https://example.invalid", api_key="only-in-demo-memory",
        )
        service.update(active_profile_id="demo-custom")
        assert service.model_snapshot()[0].api_key == "only-in-demo-memory"
        assert service.test_connection("demo-custom")["status"] == "connected"
        assert service.test_connection("demo-custom", api_key="demo-fail")["error_code"] == "authentication"
        service.delete_key("demo-custom")
        assert not _profile(service.public_settings(), "demo-custom")["configured"]
        service.delete_profile("demo-custom")
        assert config_manager.get_config_path() == tmp_path / "demo-config.json"
    assert "only-in-demo-memory" not in (tmp_path / "demo-config.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("index_state", ["bundled", "missing", "lfs_pointer", "corrupt"])
def test_browser_demo_main_analysis_confirm_generation_autosaves_with_private_audit(monkeypatch, tmp_path, index_state):
    # Generation must remain usable when optional manual resources are absent
    # or a source checkout still contains Git LFS pointers.
    if index_state != "bundled":
        from knowledge import index_access
        path = tmp_path / "manual.sqlite"
        if index_state == "lfs_pointer":
            path.write_text("version https://git-lfs.github.com/spec/v1\noid sha256:" + "0" * 64 + "\nsize 123456\n")
        elif index_state == "corrupt":
            path.write_bytes(b"SQLite format 3\0" + b"broken database page" * 32)
        monkeypatch.setattr(index_access, "index_path", lambda: path)

    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    import model_runtime.provider as model_provider
    import uvicorn
    from fastapi.testclient import TestClient
    from scripts import web_demo
    import sys
    def forbidden_client(*args, **kwargs):
        pytest.fail("Demo generation tried to instantiate a network model")
    monkeypatch.setattr(model_provider.OpenAICompatibleProvider, "_create_client", forbidden_client)
    def run_locally(app, **kwargs):
        origin = "http://127.0.0.1:8765"
        with TestClient(app, base_url=origin, headers={"Origin": origin}) as client:
            service = app.state.service
            project = service.projects.list_projects()[0]
            command = {"project_id": project["id"], "version_id": "v0001", "response_language": "zh-CN",
                       "attachment_ids": [], "run_id": None, "deep": True, "text": "生成电机启动、停止及保护控制。"}
            analysis = service.submit({**command, "kind": "analysis", "request_id": "demo-analysis"})
            service.jobs._futures[analysis["id"]].result(timeout=10)
            assert service.jobs.get(analysis["id"])["status"] == "completed"
            output = service.output(analysis["id"])
            assert output["spec_draft"]
            assert output["spec_base_hash"] is not None
            url = f"/api/projects/{project['id']}/spec-document"
            document = client.get(url)
            assert document.status_code == 200, document.text
            confirmed = client.post(url + "/confirm", json={
                "expected_revision": document.json()["draft_revision"], "version_id": command["version_id"],
            })
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["confirmed_spec"]["requirements"][0]["id"] == "R-1"
            job = service.submit({**command, "kind": "generation", "request_id": "demo-generation"})
            service.jobs._futures[job["id"]].result(timeout=30)
            completed = service.jobs.get(job["id"])
            assert completed["status"] == "completed", completed
            proposal_id = completed["result"]["proposal_id"]
            proposal = service.proposals.get(proposal_id)
            assert proposal["status"] == "accepted" and proposal["action"] == "accept_local"
            assert proposal["summary"]["approval"]["source"] == "local_autosave"
            assert completed["result"]["version_id"] == proposal["result"]["version_id"]
            audit = service.proposals.read_private(proposal_id)
            artifact = audit['artifacts']['ir']
            frozen = json.loads((Path(audit['staging_dir']) / artifact['path']).read_text(encoding='utf-8'))
            assert frozen['networks']
            assert service.store.load_program_ir(project['id'], proposal['result']['version_id']) == frozen
            assert 'staging_dir' not in json.dumps(proposal)
            assert len(service.store.get_project(project["id"])["versions"]) == 2
    monkeypatch.setattr(uvicorn, "run", run_locally)
    monkeypatch.setattr(sys, "argv", ["web_demo.py", "--model-delay", "0"])
    web_demo.main()


def test_demo_failure_diagnostics_only_contain_exception_types_and_code_locations(capsys):
    from scripts.web_demo import _demo_exception_diagnostic
    import model_runtime.provider as model_provider
    try:
        try:
            raise model_provider.ModelProviderError("Bearer sdk-secret-and-private-path", code="authentication")
        except Exception as error:
            raise RuntimeError("Wrapper may also contain sdk-secret-and-private-path") from error
    except Exception as error:
        _demo_exception_diagnostic(error)
    stderr = capsys.readouterr().err
    assert "RuntimeError" in stderr and "ModelProviderError" in stderr
    assert "test_application_settings.py" in stderr
    assert "sdk-secret" not in stderr and "Bearer" not in stderr


def test_first_unsaved_profile_can_detect_without_writing_settings_or_credentials(settings_env, monkeypatch):
    from test_model_capabilities import Endpoint
    from model_runtime.provider import OpenAICompatibleProvider
    import model_runtime.provider as model_provider
    env = settings_env
    endpoint = Endpoint()
    monkeypatch.setattr(model_provider, "create_provider", lambda p, k: OpenAICompatibleProvider(p, k, client=endpoint))
    result = env.service.detect_profile(name="First", base_url="https://gateway.invalid/custom/v2/",
                                       model="tenant-alias", api_key="temporary-key")
    assert result["status"] == "resolved"
    assert result["discovery"]["contract"]["parameters"]["reasoning_effort"]["status"] == "unknown"
    assert endpoint.calls == []
    assert not env.path.exists() and not env.writes and not env.deletes
    assert "temporary-key" not in json.dumps(result)


def test_detect_does_not_reuse_saved_key_for_changed_endpoint(settings_env):
    env = settings_env
    env.keys["test-target"] = "do-not-send-to-another-host"
    result = env.service.detect_profile(id="fake", base_url="https://other.invalid/v1", mode="list")
    assert result["status"] == "failed" and result["error_code"] == "missing_key"
    assert not env.calls and not env.path.exists()


def test_legacy_parameter_support_is_read_only_migration_input(settings_env):
    from model_runtime.legacy_migration import capability_scope
    env = settings_env
    config = copy.deepcopy(env.config)
    source = config["modelProfiles"][0]
    support = {"scope": capability_scope(source), "parameters": {
        "reasoning_effort": {
            "status": "supported", "source": "probe", "values": ["low", "high"]
        }
    }}
    source["parameterSupport"] = support
    env.persist(config)

    published = _profile(env.service.public_settings())
    assert "parameter_support" not in published
    assert published["contract"]["parameters"]["reasoning_effort"]["source"] == "probe"

    with pytest.raises(ValueError):
        env.service.update(profile={"id": "fake", "parameter_support": support})

    env.service.update(profile={"id": "fake", "model": "different"})
    saved = json.loads(env.path.read_text(encoding="utf-8"))
    stored = next(item for item in saved["modelProfiles"] if item["id"] == "fake")
    assert not {"parameterSupport", "generationDefaults", "requestOverrides", "capabilities"}.intersection(stored)


def test_local_discovery_http_accepts_an_unsaved_profile(settings_env, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from integrations.web.app import create_app
    from model_runtime.provider import OpenAICompatibleProvider
    from test_model_capabilities import Endpoint
    import model_runtime.provider as model_provider
    monkeypatch.setattr(model_provider, "create_provider", lambda p, k: OpenAICompatibleProvider(p, k, client=Endpoint()))
    env = settings_env
    origin = "http://127.0.0.1:8765"
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state", settings=env.service)
    app = create_app(service.store.base_dir, service=service, origin=origin, agent_token="agent")
    body = {"profile": {"name": "Unsaved", "base_url": "https://gateway.invalid/custom/v2/",
                        "model": "tenant-alias", "api_key": "private-draft-key"}}
    with TestClient(app, base_url=origin) as client:
        assert client.post("/api/settings/detect", json=body, headers={"Origin": "https://other.example"}).status_code == 403
        response = client.post("/api/settings/detect", json=body)
        assert response.status_code == 200 and response.json()["status"] == "resolved"
        assert "private-draft-key" not in response.text
    assert not env.path.exists() and not env.writes


def test_manual_override_is_validated_before_configuration_write(settings_env):
    env = settings_env
    with pytest.raises(ValueError):
        env.service.update(profile={'id':'fake','capability_overrides':{'parameters':{
            'unsafe':{'type':'string','status':'unknown','wire_path':['messages']}}}})
    assert not env.path.exists() and not env.writes and not env.deletes


@pytest.mark.parametrize("scenario,tools,stream,structured", [
    ("text", False, False, False), ("tools", True, True, False), ("structured", False, False, True),
])
def test_request_preview_uses_builder_without_client_credentials_or_writes(settings_env, monkeypatch, scenario, tools, stream, structured):
    from model_runtime.provider import OpenAICompatibleProvider
    env = settings_env
    monkeypatch.setattr(OpenAICompatibleProvider, "_create_client", lambda *_: pytest.fail("Preview constructed a transport"))
    draft = {"name":"Unsaved", "model":"unknown", "base_url":"https://example.invalid/v1"}
    receipt = env.service.preview_request(profile=draft, scenario=scenario)
    assert receipt["model"] == "unknown"
    assert receipt["features"] == {"tools":tools, "streaming":stream, "structured_output":structured, "images":False}
    assert receipt["effect_confirmed"] is False
    assert not env.path.exists() and not env.calls and not env.writes


def test_save_backup_and_switch_have_independent_zero_generation_effects(settings_env):
    env = settings_env
    env.service.create_profile(id="backup",name="Backup",model="other-exact-id",base_url="https://other.invalid/v1")
    saved = env.service.update(profile={"id":"backup","name":"Edited backup"})
    assert saved["active_profile_id"] == "fake"
    before = copy.deepcopy(saved["profiles"])
    switched = env.service.update(active_profile_id="backup")
    assert switched["active_profile_id"] == "backup" and switched["profiles"] == before
    assert not env.calls


def test_connection_receipt_is_scoped_and_key_presence_is_not_a_check(settings_env):
    env = settings_env
    env.service.set_key("fake", "synthetic-key")
    assert _profile(env.service.public_settings())["checks"] == {}
    assert env.service.test_connection("fake")["status"] == "connected"
    checked = _profile(env.service.public_settings())
    assert checked["checks"]["connection"] > 0 and "generation" not in checked["checks"]
    env.service.update(profile={"id":"fake", "model":"changed"})
    assert _profile(env.service.public_settings())["checks"] == {}

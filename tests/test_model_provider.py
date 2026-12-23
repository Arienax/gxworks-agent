# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import base64
import copy
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from responses_fixture import chat_body, chat_call, chat_stream, function_item, response_body, stream_body

import application.model_api as api
from storage.config import DEFAULT_MODEL_PROFILES
from model_runtime.provider import (
    AssistantMessage,
    ImageAttachment,
    ModelProviderError,
    ModelRequest,
    OpenAICompatibleProvider,
    ReasoningDelta,
    SystemMessage,
    TextDelta,
    ToolCall,
    ToolCallEnd,
    ToolCallStart,
    Usage,
    UserMessage,
    collect_response,
    create_provider,
)


def test_fbd_response_language_allows_declared_symbols_in_chinese_prose():
    from model_runtime.responses import ResponseContract, inspect_response

    payload = {'summary': '确认延时后将 PartCount 写入 ConfirmedCount，与 DelayReady 联锁。',
               'model': {'declaration_edits': {'Global1.gh': {'upserts': [
                   {'name': name} for name in ('PartCount', 'ConfirmedCount', 'DelayReady')]}}}}
    contract = ResponseContract('fbd', 'json', ('summary',))
    assert not inspect_response(json.dumps(payload), 'zh-CN', contract)
    payload['summary'] = 'Transfer PartCount when DelayReady permits the operation.'
    assert inspect_response(json.dumps(payload), 'zh-CN', contract)[0].reason == 'latin_prose'


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("case", [
    {"id": "nested-claim", "raw_response": '{"answer":"合成回答一",'
     '"evidence_sufficient":true,"claims":[{"claim":"嵌套合成声明",'
     '"source_ids":["synthetic:1"]}],"missing_evidence":[]}"}'},
    {"id": "unicode-claims", "raw_response": '{"answer":"合成回答",'
     '"evidence_sufficient":false,"claims":[{"claim":"值保持不变",'
     '"source_ids":["synthetic:2"]},{"claim":"第二项","source_ids":[]}],'
     '"missing_evidence":["未知条件"]}"}'},
], ids=lambda case: case["id"])
def test_complete_json_with_stray_wrapper_tail_is_recovered_before_publication(case, stream):
    from model_runtime.responses import ResponseContract

    raw = case["raw_response"]
    expected, end = json.JSONDecoder().raw_decode(raw)
    with pytest.raises(json.JSONDecodeError):
        json.loads(raw)
    usage = Usage(input_tokens=10, output_tokens=20, total_tokens=30)
    calls = []

    class Provider:
        def stream(self, request):
            calls.append(request)
            # The wrapper tail may arrive in a separate transport delta.
            yield TextDelta(raw[:end])
            yield TextDelta(raw[end:])
            yield usage

    published = []
    response = collect_response(Provider(), ModelRequest((UserMessage("本地手册问答"),),
        stream=stream, response_contract=ResponseContract("manual_answer", "json", ("answer",))),
        on_content_chunk=published.append)
    assert json.loads(response.message.content) == expected
    assert response.message.content == raw[:end]
    assert published == [raw[:end]] and len(calls) == 1
    assert response.raw_attempts[0].message.content == raw
    assert response.usage == usage


@pytest.mark.parametrize("raw", [
    '{"answer":"保留原文"}{"answer":"另一答案"}',
    '{"answer":"保留原文"}[]', '{"answer":"保留原文"}""',
    '{"answer":"保留原文"} null', '{"answer":"保留原文"}说明',
    '{"answer":"缺少结束', '{"answer":"保留原文"',
    '[{"answer":"数组"}]"}',
])
def test_tail_recovery_does_not_discard_another_answer_or_infer_missing_fields(raw):
    from model_runtime.responses import recover_json_object_tail
    assert recover_json_object_tail(raw) == (raw, False)


def test_json_tail_recovery_preserves_generated_nested_values():
    from hypothesis import given, strategies as st
    from model_runtime.responses import recover_json_object_tail

    values = st.recursive(st.none() | st.booleans() | st.integers() | st.text(),
        lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(), inner, max_size=4),
        max_leaves=12)

    @given(st.dictionaries(st.text(), values, max_size=5), st.sampled_from(['"}', '}', '];', '，']))
    def check(payload, suffix):
        original = json.dumps(payload, ensure_ascii=False)
        repaired, changed = recover_json_object_tail(original + suffix)
        assert changed and repaired == original
        assert json.loads(repaired) == payload

    check()





class _Responses:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class _Client:
    def __init__(self, responses, models=()):
        self.responses = _Responses(responses)
        self.chat = SimpleNamespace(completions=_Responses(responses))
        self.models = SimpleNamespace(
            list=lambda: SimpleNamespace(
                data=[SimpleNamespace(id=value) for value in models]
            )
        )
        self.options = []

    def with_options(self, **kwargs):
        self.options.append(copy.deepcopy(kwargs))
        return self


def _profile(profile_id):
    return copy.deepcopy(
        next(item for item in DEFAULT_MODEL_PROFILES if item["id"] == profile_id)
    )


def _official_profile():
    return {"adapter": "openai_compatible", "baseUrl": "https://api.openai.com/v1", "model": "gpt-6-luna"}


@pytest.mark.parametrize("profile_id", ["deepseek-default", "zhipu-glm-5.3-flash"])
def test_openai_compatible_profiles_normalize_sync_reasoning_tools_and_usage(profile_id):
    response = chat_body("已完成检查。", reasoning="先读取网络，再查看诊断。",
        calls=[chat_call("call_1", "read_network", '{"network_id":"N0001"}'),
               chat_call("call_2", "get_diagnostics", "{}")],
        usage={"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18})
    client = _Client([response])
    provider = OpenAICompatibleProvider(_profile(profile_id), "key", client=client)
    request = ModelRequest(
        (SystemMessage("system"), UserMessage("检查")),
        stream=False,
    )

    collected = collect_response(provider, request)

    assert collected.message.content == "已完成检查。"
    assert collected.message.reasoning == "先读取网络，再查看诊断。"
    assert [item.name for item in collected.message.tool_calls] == [
        "read_network",
        "get_diagnostics",
    ]
    assert collected.usage == Usage(11, 7, 18)
    assert client.chat.completions.calls[0]["stream"] is False
    assert client.responses.calls == []


def test_responses_stream_publishes_text_and_completes_interleaved_calls_once():
    calls = [function_item("call_1", "read_network", '{"network_id":"N0001"}'),
             function_item("diag_1", "get_diagnostics", "{}")]
    response = response_body("开始执行", summary="分析完成。", calls=calls,
        usage={"input_tokens": 20, "output_tokens": 10, "total_tokens": 30})
    events = stream_body(response,
        {"type": "response.created"},
        {"type": "response.reasoning_summary_text.delta", "delta": "分析"},
        {"type": "response.function_call_arguments.delta", "output_index": 2, "delta": "{"},
        {"type": "response.reasoning_summary_text.delta", "delta": "完成。"},
        {"type": "response.function_call_arguments.delta", "output_index": 3, "delta": "{}"},
        {"type": "response.output_text.delta", "delta": "开始执行"})
    provider = OpenAICompatibleProvider(_official_profile(), "key", client=_Client([events]))

    received = list(provider.stream(ModelRequest((UserMessage("检查"),), stream=True)))

    assert [event.text for event in received if isinstance(event, ReasoningDelta)] == ["分析", "完成。"]
    assert [event.text for event in received if isinstance(event, TextDelta)] == ["开始执行"]
    assert [event.name for event in received if isinstance(event, ToolCallStart)] == ["read_network", "get_diagnostics"]
    assert [event.tool_call for event in received if isinstance(event, ToolCallEnd)] == [
        ToolCall("call_1", "read_network", '{"network_id":"N0001"}'),
        ToolCall("diag_1", "get_diagnostics", "{}"),
    ]
    assert [event for event in received if isinstance(event, Usage)] == [Usage(20, 10, 30)]


def test_luna_responses_tool_followup_preserves_dsh_wire_prefix():
    import httpx
    from openai import OpenAI
    from agent_runtime.messages import ToolResult

    url = "https://api.openai.com/v1"
    key = "sk-offline-fixture"
    profile = {"adapter": "openai_compatible", "baseUrl": url, "model": "gpt-6-luna"}
    sent = []
    commentary = response_body("正在检查。")["output"][0]
    commentary["phase"] = "commentary"
    tool_call = function_item("call_check", "check", "{}")
    first_output = response_body(encrypted="encrypted-fixture", calls=[commentary, tool_call],
        usage={"input_tokens": 30, "output_tokens": 10, "total_tokens": 40,
               "input_tokens_details": {"cached_tokens": 12}, "output_tokens_details": {"reasoning_tokens": 6}})

    def respond(request):
        assert request.url.path == "/v1/responses"
        sent.append(json.loads(request.content))
        if len(sent) == 1:
            events = stream_body(first_output,
                {"type": "response.output_item.added", "output_index": 1, "item": commentary},
                {"type": "response.output_text.delta", "output_index": 1, "item_id": commentary["id"],
                 "content_index": 0, "delta": "正在检查。"})
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                text="".join("data: " + json.dumps(event) + "\n\n" for event in events))
        return httpx.Response(200, json=response_body('{"summary":"完成。"}'))

    tool = {"type": "function", "function": {"name": "check", "parameters": {"type": "object"}}}
    messages = (SystemMessage("检查"), UserMessage("读取工程"))
    with OpenAI(api_key=key, base_url=url, http_client=httpx.Client(transport=httpx.MockTransport(respond))) as client:
        provider = OpenAICompatibleProvider(profile, key, client=client)
        first = collect_response(provider, ModelRequest(messages, tools=(tool,), options={"reasoning_effort": "high"}))
        assert first.message.content == "" and first.message.tool_calls[0].id == "call_check"
        assert first.usage.reasoning_tokens == 6
        assert first.usage.raw_usage["input_tokens_details"]["cached_tokens"] == 12
        result = ToolResult("call_check", "check", '{"ok":true}')
        fmt = {"type": "json_schema", "json_schema": {"name": "result", "strict": True,
               "schema": {"type": "object", "properties": {"summary": {"type": "string"}},
                          "required": ["summary"], "additionalProperties": False}}}
        second = collect_response(provider, ModelRequest((*messages, first.message, result), tools=(tool,),
            stream=False, options={"reasoning_effort": "max", "response_format": fmt}))

    assert second.message.content == '{"summary":"完成。"}'
    initial, followup = sent
    assert initial["store"] is followup["store"] is False
    assert initial["reasoning"] == followup["reasoning"] == {"effort": "medium", "summary": "auto"}
    assert initial["tools"][0]["name"] == "check" and initial["tools"][0]["strict"] is False
    assert initial["input"][-1] == {"type": "configuration_update", "reasoning": {"effort": "high"}}
    assert followup["input"][:len(initial["input"])] == initial["input"]
    replay = followup["input"][len(initial["input"]):]
    assert replay[0]["encrypted_content"] == "encrypted-fixture" and replay[1]["phase"] == "commentary"
    assert replay[2]["call_id"] == replay[3]["call_id"] == "call_check"
    assert replay[-1] == {"type": "configuration_update", "reasoning": {"effort": "max"}}
    assert followup["text"]["format"] == {"type": "json_schema", **fmt["json_schema"]}


def test_provider_request_path_has_no_legacy_parameter_or_capability_branch():
    import inspect
    from model_runtime.provider import OpenAICompatibleProvider

    request_source = inspect.getsource(OpenAICompatibleProvider._request_params)
    runtime_source = inspect.getsource(OpenAICompatibleProvider._runtime_profile)

    assert "apply_parameter_contract" not in request_source
    assert 'profile.get("capabilities")' not in request_source
    assert "contract_capability_available(" in request_source
    assert "resolve_request(" in request_source
    assert "materialize_runtime_profile(" in runtime_source


def test_parameter_precedence_and_capability_constraints_for_built_in_profiles():
    tool = {
        "type": "function",
        "function": {"name": "get_diagnostics", "parameters": {"type": "object"}},
    }
    deepseek = OpenAICompatibleProvider(
        _profile("deepseek-default"), "key", client=_Client([iter([])])
    )
    # The catalog declares temperature incompatible with enabled thinking.
    # The provider must now enforce that contract instead of falling through a
    # legacy raw-parameter path.
    with pytest.raises(ModelProviderError) as conflict:
        deepseek._request_params(
            ModelRequest(
                (UserMessage("检查"),),
                tools=(tool,),
                options={"temperature": 0.2},
                stream=True,
            )
        )
    assert conflict.value.code == "invalid_request"

    deepseek_params = deepseek._request_params(
        ModelRequest(
            (UserMessage("检查"),),
            tools=(tool,),
            options={"response_format": None, "tool_choice": "auto"},
            stream=True,
        )
    )
    assert "temperature" not in deepseek_params
    assert "response_format" not in deepseek_params
    assert "tool_choice" not in deepseek_params
    assert deepseek_params["thinking"] == {"type": "enabled"}
    assert deepseek_params["tools"] == [tool]

    glm = OpenAICompatibleProvider(
        _profile("zhipu-glm-5.3-flash"), "key", client=_Client([iter([])])
    )
    glm_params = glm._request_params(
        ModelRequest(
            (UserMessage("检查"),),
            tools=(tool,),
            options={"temperature": 0.15, "reasoning_effort": "high"},
            stream=True,
        )
    )
    # Fresh built-ins no longer carry legacy tuning defaults. Explicit
    # low-level request values are validated by the catalog contract.
    assert glm_params["temperature"] == 0.15
    assert "top_p" not in glm_params
    assert glm_params["reasoning_effort"] == "high"
    assert glm_params["tool_stream"] is True
    assert glm_params["tools"] == [tool]


@pytest.mark.parametrize(
    "profile_id",
    ["deepseek-v4-flash-vision-exp", "zhipu-glm-5.3-flash"],
)
def test_multimodal_profiles_encode_local_images_as_openai_compatible_blocks(
    profile_id,
):
    image = ImageAttachment(
        "接线图.png",
        "image/png",
        b"\x89PNG\r\n\x1a\nfixture",
    )
    provider = OpenAICompatibleProvider(
        _profile(profile_id), "key", client=_Client([iter([])])
    )

    params = provider._request_params(
        ModelRequest(
            (UserMessage("请识别图中的输入输出", (image,)),),
            stream=True,
        )
    )

    blocks = next(message for message in params["messages"] if message["role"] == "user")["content"]
    assert blocks[0] == {"type": "text", "text": "请识别图中的输入输出"}
    assert blocks[1]["type"] == "image_url"
    data_url = blocks[1]["image_url"]["url"]
    assert data_url.startswith("data:image/png;base64,")
    assert base64.b64decode(data_url.split(",", 1)[1]) == image.data


@pytest.mark.parametrize("profile_id", ["deepseek-default", "deepseek-v4-flash"])
def test_text_profiles_reject_images_before_calling_the_sdk(profile_id):
    provider = OpenAICompatibleProvider(
        _profile(profile_id), "key", client=_Client([iter([])])
    )
    image = ImageAttachment("图.png", "image/png", b"image")

    with pytest.raises(ModelProviderError) as captured:
        provider._request_params(
            ModelRequest((UserMessage("识别", (image,)),), stream=True)
        )

    assert captured.value.code == "image_not_supported"
    assert "不支持图片输入" in str(captured.value)


@pytest.mark.parametrize(("profile_id", "effort"), [("zhipu-glm-5.3", "low"), ("zhipu-glm-5.2", "high")])
def test_glm_profiles_keep_chat_tool_definitions_and_effort(profile_id, effort):
    tool = {"type": "function", "function": {"name": "get_diagnostics", "parameters": {"type": "object"}}}
    provider = OpenAICompatibleProvider(_profile(profile_id), "key", client=_Client([]))
    params = provider._request_params(ModelRequest((UserMessage("检查"),), tools=(tool,),
                                                   options={"reasoning_effort": effort}, stream=True))
    assert params["model"] == _profile(profile_id)["model"]
    assert params["reasoning_effort"] == effort
    assert params["tools"] == [tool]
    assert params["tool_stream"] is True


@pytest.mark.parametrize("mode", ["disabled", "enabled"])
def test_legacy_zai_thinking_modes_stay_on_the_chat_wire(mode):
    profile = {"adapter": "openai_compatible", "baseUrl": "https://api.z.ai/api/coding/paas/v4", "model": "glm-5.2"}
    provider = OpenAICompatibleProvider(profile, "key", client=object())
    params = provider._request_params(ModelRequest((UserMessage("fixture"),),
        options={"extra_body": {"thinking": {"type": mode, "clear_thinking": True}}}, stream=True))
    assert params["thinking"] == {"type": mode, "clear_thinking": True}
    assert "reasoning" not in params


@pytest.mark.parametrize("terminal", [None, "incomplete"])
def test_responses_stream_does_not_accept_partial_program_or_retry(terminal):
    delta = {"type": "response.output_text.delta", "delta": '{"program":'}
    response = (stream_body(response_body('{"program":', status=terminal), delta)
                if terminal else iter([delta]))
    client = _Client([response])
    provider = OpenAICompatibleProvider(_official_profile(), "key", client=client)
    accepted = []
    with pytest.raises(ModelProviderError) as rejected:
        collect_response(provider, ModelRequest((UserMessage("生成"),)), on_content_chunk=accepted.append)
    assert rejected.value.code == "protocol"
    assert accepted == [] and len(client.responses.calls) == 1


@pytest.mark.parametrize("profile_id", ["deepseek-default", "zhipu-glm-5.3-flash"])
def test_hidden_reasoning_replays_only_to_vendor_in_multiround_tool_requests(profile_id, monkeypatch):
    import agent_runtime.agent as plc_agent
    from agent_runtime.messages import ToolResult
    from agent_runtime.runtime import public_tool_result_data
    from application.projects import public
    from model_runtime.provider import strip_legacy_provider_fields

    private = "The internal analysis requires a tool before answering."
    arguments = '{"network_id":"N0001"}'
    call = chat_call("call_1", "read_network", arguments)
    client = _Client([
        chat_stream(chat_body(calls=[call]), {"reasoning_content": private[:19]},
                    {"reasoning_content": private[19:], "tool_calls": [call]}),
        chat_stream(chat_body("网络已经检查完成。", reasoning=private)),
    ])
    provider = OpenAICompatibleProvider(_profile(profile_id), "offline-key", client=client)
    invoked = []
    class Runtime:
        def list_tools(self, context):
            return [{"type": "function", "function": {"name": "read_network", "parameters": {
                "type": "object", "properties": {"network_id": {"type": "string"}}}}}]
        def invoke(self, call, context):
            invoked.append(call)
            return ToolResult(call.id, call.name, '{"ok":true,"data":{"network_id":"N0001"}}',
                              {"ok": True, "data": {"network_id": "N0001"}})
    accepted = []
    def collect_observed(*args, **kwargs):
        result = collect_response(*args, **kwargs)
        accepted.append(result)
        return result
    monkeypatch.setattr(plc_agent, "collect_response", collect_observed)
    displayed_reasoning, displayed_content, progress = [], [], []
    result = plc_agent.run_tool_agent("读取当前网络。", context=SimpleNamespace(program_ir=None, version=None, ladder=None),
        runtime=Runtime(), provider=provider, response_language="zh-CN", on_reasoning_chunk=displayed_reasoning.append,
        on_content_chunk=displayed_content.append, on_progress=progress.append)
    assert result.content == "网络已经检查完成。" and result.rounds == 2
    assert displayed_reasoning == [] and displayed_content == [result.content]
    assert len(invoked) == 1 and invoked[0].arguments == arguments
    assert len(client.chat.completions.calls) == 2 and client.responses.calls == []
    second_wire = client.chat.completions.calls[1]["messages"]
    assistant = next(item for item in second_wire if item["role"] == "assistant")
    assert assistant["reasoning_content"] == private and assistant["tool_calls"] == [call]
    assert next(item for item in second_wire if item["role"] == "tool")["tool_call_id"] == "call_1"
    assert "_provider_reasoning" not in json.dumps(second_wire)
    for collected in accepted:
        assert collected.message.reasoning == "" and collected.message._provider_reasoning == private
        assert private not in repr(collected) and private not in repr(collected.message)
        message = asdict(collected.message)
        assert "_provider_reasoning" not in strip_legacy_provider_fields(message)
        assert private not in json.dumps(strip_legacy_provider_fields(message))
        # HTTP project projections and MCP tool projections independently strip
        # private fields, including after generic dataclass conversion.
        assert private not in json.dumps(public({"message": message}))
        assert private not in json.dumps(public_tool_result_data(ToolResult("probe", "probe", "", {"message": message})))
    assert private not in json.dumps(asdict(result)) + json.dumps(progress + displayed_content)


def test_private_reasoning_cannot_be_injected_from_message_dictionaries():
    from model_runtime.provider import coerce_message
    message = coerce_message({"role": "assistant", "content": "公开正文。", "_provider_reasoning": "Untrusted replay."})
    assert message.reasoning == "" and message._provider_reasoning == ""
    provider = OpenAICompatibleProvider(_profile("deepseek-default"), "offline-key", client=_Client([]))
    wire = provider._request_params(ModelRequest((message,), response_language="zh-CN"))
    assistant = next(item for item in wire["messages"] if item["role"] == "assistant")
    assert "reasoning_content" not in assistant and "Untrusted replay." not in json.dumps(wire)


def test_custom_openai_compatible_profile_needs_no_new_provider_code():
    profile = {
        "id": "custom",
        "name": "自定义服务",
        "adapter": "openai_compatible",
        "baseUrl": "https://example.invalid/v1",
        "model": "custom-model",
        "generationDefaults": {"temperature": 0.3},
        "capabilities": {},
        "requestOverrides": {"extra_body": {"vendor_flag": True}},
    }
    provider = create_provider(profile, "key", client=_Client([iter([])]))

    params = provider._request_params(ModelRequest((UserMessage("hi"),), stream=True))

    assert isinstance(provider, OpenAICompatibleProvider)
    assert params["model"] == "custom-model"
    assert params["temperature"] == 0.3
    assert params["vendor_flag"] is True


@pytest.mark.parametrize(
    ("status", "expected_code", "retryable"),
    [(401, "authentication", False), (404, "responses_unavailable", False),
     (429, "rate_limit", True), (503, "unavailable", True)],
)
def test_provider_normalizes_transport_errors(status, expected_code, retryable):
    error = RuntimeError("transport failed")
    error.status_code = status
    provider = OpenAICompatibleProvider(_official_profile(), "key", client=_Client([error]))

    with pytest.raises(ModelProviderError) as captured:
        list(provider.stream(ModelRequest((UserMessage("hi"),), stream=True)))

    assert captured.value.code == expected_code
    assert captured.value.retryable is retryable
    assert captured.value.status_code == status


def test_local_progress_storage_permission_is_not_model_authentication():
    provider = OpenAICompatibleProvider(
        _profile("deepseek-default"), "key", client=_Client([PermissionError("local storage denied")])
    )
    with pytest.raises(ModelProviderError) as captured:
        list(provider.stream(ModelRequest((UserMessage("hi"),), stream=True)))
    assert captured.value.code == "provider_error"
    assert captured.value.status_code is None


def test_chat_provider_rejects_protocol_response_without_content_or_tool_calls():
    provider = OpenAICompatibleProvider(
        _profile("deepseek-default"),
        "key",
        client=_Client([chat_body()]),
    )

    with pytest.raises(ModelProviderError, match="候选") as captured:
        list(provider.stream(ModelRequest((UserMessage("hi"),), stream=False)))

    assert captured.value.code == "protocol"


def test_request_timeout_and_retry_options_are_applied_to_client():
    client = _Client([chat_stream(chat_body("完成。"))])
    provider = OpenAICompatibleProvider(_profile("deepseek-default"), "key", client=client)

    list(
        provider.stream(
            ModelRequest(
                (UserMessage("hi"),),
                stream=True,
                timeout=12.5,
                max_retries=0,
            )
        )
    )

    assert client.options == [{"timeout": 12.5, "max_retries": 0}]


def test_new_history_messages_strip_legacy_provider_fields_before_request():
    from application.generation_wire import context_system_prompt
    messages = api._build_clean_messages(
        [
            {
                "role": "assistant",
                "content": "可见正文",
                "reasoning_content": "旧厂商字段",
                "choices": ["旧响应"],
            }
        ],
        "system",
    )

    assert messages == [
        {"role": "system", "content": context_system_prompt("system")},
        {"role": "assistant", "content": "可见正文"},
    ]


def test_model_api_exposes_canonical_calls_without_global_history(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert not any(name.startswith("call_deepseek_") for name in vars(api))
    assert not hasattr(api, "_save_history")
    assert not hasattr(api, "HISTORY_FILE")
    with pytest.raises(ValueError, match="project application service"):
        api._prepare_api_call("request", None, None, "ladder", persist_history=True)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("profile_id", ["zhipu-glm-5.3-flash"])
@pytest.mark.parametrize("stream", [True, False])
def test_real_request_parameters_keep_language_and_native_schema_before_acceptance(
    monkeypatch, profile_id, stream
):
    from model_runtime.provider import ResponseRejectedError
    from model_runtime.responses import ResponseContract

    raw = json.dumps({"summary": "仍然返回中文。"}, ensure_ascii=False)
    wire_response = chat_stream(chat_body(raw)) if stream else chat_body(raw)
    client = _Client([wire_response])
    profile = _profile(profile_id)
    profile["capabilityOverrides"] = {
        "capabilities": {
            "structured_output": {
                "status": "supported",
                "modes": ["json_schema"],
            }
        }
    }
    provider = OpenAICompatibleProvider(profile, "offline-key", client=client)
    monkeypatch.setattr(api, "get_active_provider", lambda: provider)
    native_format = {"type": "json_schema", "json_schema": {
        "name": "summary", "strict": True, "schema": {
            "type": "object", "properties": {"summary": {"type": "string"}},
            "required": ["summary"], "additionalProperties": False,
        },
    }}
    displayed = []
    with pytest.raises(ResponseRejectedError) as error:
        api._request_model(
            [{"role": "system", "content": "JSON only. 中文示例。"},
             {"role": "user", "content": "请分析 X0"}],
            stream=stream, response_language="en",
            response_contract=ResponseContract("test", "json", ("summary",)),
            options={"response_format": native_format},
            on_content_chunk=displayed.append,
        )
    assert displayed == []
    assert error.value.raw_response.message.content == raw
    assert len(client.chat.completions.calls) == 1
    params = client.chat.completions.calls[0]
    assert params["response_format"] == native_format
    assert params["stream"] == stream
    assert "response_language" not in params  # It is not an OpenAI wire option.
    assert "English (en)" in params["messages"][0]["content"]
    assert params["messages"][1]["content"] == "请分析 X0"


@pytest.mark.parametrize("stream", [True, False])
def test_deepseek_catalog_rejects_undeclared_json_schema_before_sdk(stream):
    native_format = {"type": "json_schema", "json_schema": {
        "name": "summary", "strict": True, "schema": {
            "type": "object", "properties": {"summary": {"type": "string"}},
            "required": ["summary"], "additionalProperties": False,
        },
    }}
    client = _Client([])
    provider = OpenAICompatibleProvider(_profile("deepseek-default"), "offline-key", client=client)

    with pytest.raises(ModelProviderError) as error:
        provider._request_params(
            ModelRequest(
                (UserMessage("fixture"),),
                stream=stream,
                options={"response_format": native_format},
            )
        )

    assert error.value.code == "invalid_request"
    assert client.responses.calls == []


def test_ladder_generation_replaces_stale_native_schema_with_current_opcode_contract(monkeypatch):
    captured = {}
    profile = _profile("zhipu-glm-5.3-flash")
    from model_runtime.contract import (
        CapabilityContract, CapabilityDescriptor, contract_scope,
    )
    capabilities = {
        "structured_output": CapabilityDescriptor.from_dict({
            "status": "supported",
            "source": "manual",
            "modes": ["json_schema"],
        })
    }
    contract = CapabilityContract(
        contract_scope(profile, {}, api_key=None),
        capabilities,
        {},
    )
    profile["capabilityContract"] = contract.to_dict()
    profile["userModelSettings"] = {
        "scope": profile["capabilityContract"]["scope"],
        "parameters": {},
    }
    monkeypatch.setattr(
        api, "_workflow_provider",
        lambda: SimpleNamespace(profile=profile, api_key=None),
    )
    monkeypatch.setattr(
        api,
        "_prepare_api_call",
        lambda *args, **kwargs: ([{"role": "system", "content": "system"}], [], False),
    )

    def request(messages, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            message=SimpleNamespace(
                reasoning="",
                content='{"device_comments":{},"rungs":[]}',
            )
        )

    monkeypatch.setattr(api, "_request_model", request)
    api.stream_model_response(
        "X0 controls Y0", "offline", "low", "ladder", plc_model="FX3U"
    )

    native = captured["options"]["response_format"]
    assert native["type"] == "json_schema"
    assert native["json_schema"]["name"] == "ladder_candidate"
    schema = native["json_schema"]["schema"]

    def app_instr_rule(value):
        if isinstance(value, dict):
            properties = value.get("properties")
            if isinstance(properties, dict):
                opcode_rule = properties.get("opcode")
                if isinstance(opcode_rule, dict) and isinstance(opcode_rule.get("enum"), list):
                    return value
            for child in value.values():
                found = app_instr_rule(child)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = app_instr_rule(child)
                if found is not None:
                    return found
        return None

    rule = app_instr_rule(schema)
    assert rule is not None
    allowed = set(rule["properties"]["opcode"]["enum"])
    assert "MOV" in allowed
    assert "NOT_A_REAL_OPCODE" not in allowed
    assert "FLDE" not in allowed
    assert "OUT" not in allowed


def test_workflow_response_format_overrides_stale_profile_request_override():
    profile = _profile("zhipu-glm-5.3-flash")
    stale = {
        "type": "json_schema",
        "json_schema": {
            "name": "stale",
            "strict": True,
            "schema": {"type": "object"},
        },
    }
    profile.setdefault("requestOverrides", {})["response_format"] = stale
    profile["capabilityOverrides"] = {
        "capabilities": {
            "structured_output": {
                "status": "supported",
                "modes": ["json_schema"],
            }
        }
    }
    provider = OpenAICompatibleProvider(profile, "key", client=_Client([iter([])]))
    requested = {
        "type": "json_schema",
        "json_schema": {
            "name": "current",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    }
    params = provider._request_params(
        ModelRequest(
            (UserMessage("generate"),),
            options={"response_format": requested},
            stream=True,
        )
    )
    assert params["response_format"] == requested

    params = provider._request_params(
        ModelRequest(
            (UserMessage("plain"),),
            options={"response_format": None},
            stream=True,
        )
    )
    assert "response_format" not in params


@pytest.mark.parametrize("with_tools", [False, True])
def test_usage_receipt_matches_final_wire_and_does_not_claim_tool_execution(with_tools):
    from model_runtime.usage import usage_scope
    profile = _profile("deepseek-default")
    profile.update(baseUrl="https://example.invalid/v1", model="unknown")
    profile["name"] = "Frozen profile"
    profile["generationDefaults"] = {"temperature": .733}
    client = _Client([chat_body("OK")])
    provider = OpenAICompatibleProvider(profile, "secret-only-for-transport", client=client)
    records = []
    tool = {"type":"function", "function":{"name":"search_plc_manual", "description":"private-tool-prose", "parameters":{"type":"object"}}}
    req = ModelRequest((UserMessage("private-engineering-prompt"),), stream=False, tools=(tool,) if with_tools else ())
    preview = OpenAICompatibleProvider.preview_request(profile, provider.api_key, req)
    with usage_scope(lambda kind, data: records.append((kind,data))):
        list(provider.stream(req))
    assert len(records) == 1 and records[0][0] == "model_request"
    receipt = records[0][1]
    assert receipt == preview
    wire = client.chat.completions.calls[0]
    assert receipt["model"] == wire["model"]
    assert receipt["features"]["tools"] == bool(wire.get("tools")) == with_tools
    temperature = next(row for row in receipt["parameters"] if row["name"] == "temperature")
    assert temperature["value"] == wire["temperature"] == .733
    assert temperature["sent"] and receipt["effect_confirmed"] is False
    encoded = json.dumps(receipt)
    for secret in (provider.api_key,"private-engineering-prompt","private-tool-prose","search_plc_manual"):
        assert secret not in encoded


def test_usage_receipt_hides_free_text_parameter_values():
    from application.model_detection import resolve_profile_contract
    from model_runtime.usage import public_usage
    profile = {"id":"private", "name":"Private", "adapter":"openai_compatible", "model":"unknown", "baseUrl":"https://example.invalid/v1",
               "capabilityOverrides":{"parameters":{"custom_text":{"type":"string","status":"unknown"}}}}
    contract = resolve_profile_contract(profile, "private-key")["contract"]
    profile.update(capabilityContract=contract, userModelSettings={"scope":contract["scope"],"parameters":{
        "custom_text":{"mode":"value","value":"private-key"}, "temperature":{"mode":"value","value":.4}}})
    receipt = OpenAICompatibleProvider.preview_request(profile,"private-key",ModelRequest((UserMessage("private-prompt"),),stream=False))
    custom = next(row for row in receipt["parameters"] if row["name"] == "custom_text")
    assert custom["redacted"] and custom["sent"] and custom["value"] is None
    assert "private-key" not in json.dumps(receipt) and "private-prompt" not in json.dumps(receipt)
    assert public_usage({**receipt,"messages":["private-prompt"],"api_key":"private-key"}) == receipt


@pytest.mark.parametrize('location', ['message', 'tool', 'response_schema'])
def test_final_provider_budget_rejects_complete_oversized_wire_before_transport(location):
    from model_runtime.context_budget import final_request_budget
    profile = _profile('deepseek-default')
    # This explicit application-side capacity is independent of catalog defaults.
    profile['context_window'] = 20000
    profile['capabilityOverrides'] = {'capabilities': {'structured_output': {'status': 'supported', 'modes': ['json_schema']}}}
    profile['userModelSettings'] = {'parameters': {}}
    client = _Client([])
    provider = OpenAICompatibleProvider(profile, 'key', client=client)
    long_value = '完整事实 不可截断 ' * 12000
    tools, options, content = (), {}, 'Read the complete engineering context.'
    if location == 'message':
        content = long_value
    elif location == 'tool':
        tools = ({'type': 'function', 'function': {'name': 'read', 'description': long_value,
                 'parameters': {'type': 'object', 'properties': {}}}},)
    else:
        options = {'response_format': {'type': 'json_schema', 'json_schema': {'name': 'output',
            'schema': {'type': 'object', 'description': long_value, 'properties': {}}}}}
    request = ModelRequest((UserMessage(content),), tools=tools, options=options, stream=False)
    with pytest.raises(ModelProviderError) as failure:
        list(provider.stream(request))
    assert failure.value.code == 'context_budget_exceeded'
    assert client.responses.calls == []


def test_unknown_external_model_capacity_is_not_guessed_by_final_wire_accounting():
    from model_runtime.context_budget import final_request_budget
    options = {'messages': [{'role': 'user', 'content': '模型条件' * 4000}],
               'tools': [{'type': 'function', 'function': {'name': 'read', 'description': '接口'}}]}
    result = final_request_budget({}, options)
    assert result['fits'] is None and result['context_window'] is None
    assert result['utf8_bytes'] == len(json.dumps(options, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    assert result['estimated_input_tokens'] > 6000

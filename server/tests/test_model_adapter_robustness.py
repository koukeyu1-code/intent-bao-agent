from __future__ import annotations

import json

import httpx
import pytest

from app.model_adapters import (
    MAX_OUTPUT_TOKEN_BUDGET,
    MIN_OUTPUT_TOKEN_BUDGET,
    ModelAdapterError,
    ModelContext,
    OllamaIntentModelAdapter,
)


def _adapter(handler: httpx.MockTransport) -> OllamaIntentModelAdapter:
    return OllamaIntentModelAdapter(
        base_url="http://127.0.0.1:11434",
        model_name="qwen-test:latest",
        transport=handler,
    )


def _context() -> ModelContext:
    return ModelContext(
        package_id="package-1",
        customer_id="customer-a",
        material_summaries=[
            {
                "id": "material-1",
                "type": "人工纪要",
                "name": "minutes.txt",
                "content": "产品负责人：建议把Mini LED纳入下一代产品路线图。",
            }
        ],
        master_data={
            "technologies": [{"id": "tech-mini-led", "name": "Mini LED"}],
            "generic_platforms": [
                {"id": "platform-27-5k", "name": "27 5K产品平台"}
            ],
            "customer_functions": [
                {"id": "function-product", "name": "产品"}
            ],
        },
    )


def _valid_content() -> str:
    return json.dumps(
        {
            "observations": [
                {
                    "technology_id": "tech-mini-led",
                    "generic_platform_id": "platform-27-5k",
                    "function_id": "function-product",
                    "speaker_name": "赵总",
                    "speaker_role": "产品规划负责人",
                    "speaker_organization": "产品部",
                    "quote": "建议把Mini LED纳入下一代产品路线图。",
                    "attitude_level": 5,
                    "adoption_stage": "产品项目规划",
                    "support_reason": "主动建议进入路线图",
                    "resistance_reason": None,
                    "bottlenecks": [],
                    "decision_influence": "推动",
                    "confidence": 0.93,
                    "uncertainty_reason": None,
                }
            ]
        },
        ensure_ascii=False,
    )


def _ok_response(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "message": {"role": "assistant", "content": content},
            "prompt_eval_count": 100,
            "eval_count": 50,
            "done_reason": "stop",
        },
    )


def test_simple_generation_schema_is_compact_and_guided() -> None:
    schema = OllamaIntentModelAdapter._simple_generation_schema()
    assert schema["type"] == "object"
    assert schema["required"] == ["observations"]
    item = schema["properties"]["observations"]["items"]
    assert item["required"] == [
        "technology_id",
        "quote",
        "source_ref",
        "confidence",
        "attitude_level",
    ]
    assert item["additionalProperties"] is False
    assert item["properties"]["attitude_level"]["enum"] == [1, 2, 3, 4, 5, None]
    assert "样品／技术验证" in item["properties"]["adoption_stage"]["enum"]
    assert "推动" in item["properties"]["decision_influence"]["enum"]
    assert set(item["properties"]) == {
        "technology_id",
        "generic_platform_id",
        "function_id",
        "speaker_name",
        "speaker_role",
        "speaker_organization",
        "quote",
        "source_ref",
        "quote_occurrence",
        "attitude_level",
        "adoption_stage",
        "support_reason",
        "resistance_reason",
        "bottlenecks",
        "decision_influence",
        "confidence",
        "uncertainty_reason",
    }
    assert "$defs" not in schema


def test_output_token_budget_is_bounded() -> None:
    budget = OllamaIntentModelAdapter._output_token_budget("")
    assert budget == MIN_OUTPUT_TOKEN_BUDGET
    huge = OllamaIntentModelAdapter._output_token_budget("x" * 10_000_000)
    assert huge == MAX_OUTPUT_TOKEN_BUDGET
    assert MIN_OUTPUT_TOKEN_BUDGET <= huge <= MAX_OUTPUT_TOKEN_BUDGET


def test_output_token_budget_env_override(monkeypatch) -> None:
    monkeypatch.setenv("INTENT_BAO_LLM_MAX_OUTPUT_TOKENS", "6144")
    huge = OllamaIntentModelAdapter._output_token_budget("x" * 10_000_000)
    assert huge == 6144
    small = OllamaIntentModelAdapter._output_token_budget("")
    assert small == MIN_OUTPUT_TOKEN_BUDGET
    monkeypatch.setenv("INTENT_BAO_LLM_MAX_OUTPUT_TOKENS", "not-a-number")
    assert (
        OllamaIntentModelAdapter._output_token_budget("x" * 10_000_000)
        == MAX_OUTPUT_TOKEN_BUDGET
    )
    monkeypatch.setenv("INTENT_BAO_LLM_MAX_OUTPUT_TOKENS", "50")
    assert (
        OllamaIntentModelAdapter._output_token_budget("x" * 10_000_000)
        == MIN_OUTPUT_TOKEN_BUDGET
    )


@pytest.mark.parametrize(
    "content,expected",
    [
        (
            '```json\n{"observations": []}\n```',
            '{"observations": []}',
        ),
        (
            '先思考一下：<think>分析中</think>然后输出：\n{"a": 1}\n结束',
            '{"a": 1}',
        ),
        ('{"observations": []}', '{"observations": []}'),
        ("不是JSON", "不是JSON"),
    ],
)
def test_extract_json_object_strips_fences_and_prose(
    content: str, expected: str
) -> None:
    assert OllamaIntentModelAdapter._extract_json_object(content) == expected


def test_analyze_falls_back_when_grammar_is_rejected() -> None:
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return httpx.Response(
                400,
                json={"error": "Failed to initialize samplers: failed to parse grammar"},
            )
        assert "format" not in body
        assert body["options"]["num_predict"] >= MIN_OUTPUT_TOKEN_BUDGET
        assert body["think"] is False
        return _ok_response(_valid_content())

    result = _adapter(httpx.MockTransport(handler)).analyze(_context())
    assert len(calls) == 2
    assert result["observations"][0]["attitude_level"] == 5
    assert result["done_reason"] == "stop"
    assert result["num_predict"] >= MIN_OUTPUT_TOKEN_BUDGET


def test_analyze_sends_think_disabled_for_direct_json_output() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return _ok_response(_valid_content())

    result = _adapter(httpx.MockTransport(handler)).analyze(_context())
    assert captured["think"] is False
    assert captured["options"]["temperature"] == 0
    assert result["observations"][0]["attitude_level"] == 5


def test_analyze_falls_back_when_structured_output_is_invalid() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _ok_response("这不是合法的JSON")
        return _ok_response(f"```json\n{_valid_content()}\n```")

    result = _adapter(httpx.MockTransport(handler)).analyze(_context())
    assert calls == 2
    assert result["observations"][0]["function_id"] == "function-product"


def test_analyze_raises_combined_error_after_all_attempts_fail() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _ok_response('{"observations": [{"unknown_field": true}]}')

    adapter = _adapter(httpx.MockTransport(handler))
    with pytest.raises(ModelAdapterError) as raised:
        adapter.analyze(_context())
    message = str(raised.value)
    assert "意向抽取失败" in message
    assert "结构契约" in message


def test_compact_catalog_keeps_technology_ownership_and_preserves_duplicate_names():
    from app.model_adapters import _platform_catalog
    master = {
        "technologies": [{"id": "a"}, {"id": "b"}],
        "platforms": [
            {"id": "P1", "name": "通用"},
            {"id": "a1", "name": "32 UHD", "technology_id": "a"},
            {"id": "b1", "name": "32 UHD", "technology_id": "b"},
            {"id": "a2", "name": "重复项", "technology_id": "a"},
            {"id": "a3", "name": "重复项", "technology_id": "a"},
        ],
    }
    catalog, refs = _platform_catalog(master)
    assert refs == {"P2": {"a": "a1", "b": "b1"}}
    assert {row["id"] for row in catalog["platforms"]} == {"P1", "P2", "a2", "a3"}
    assert len(master["platforms"]) == 5


@pytest.mark.parametrize("quote,ref,expected", [
    ("认可32 UHD", None, "b1"), ("认可132 UHD", None, None),
    ("客户讨论了32 UHD和27 QHD", None, None), ("认可32 UHD", "P1", "b1"),
    ("客户无明确规格", "P2", None),
])
def test_resolve_platform_from_quote_or_local_reference(quote, ref, expected):
    ctx = _context()
    ctx.master_data = {
        "technologies": [{"id": "a"}, {"id": "b"}],
        "platforms": [
            {"id": "a1", "name": "32 UHD", "technology_id": "a"},
            {"id": "b1", "name": "32 UHD", "technology_id": "b"},
            {"id": "a2", "name": "24 FHD", "technology_id": "a"},
            {"id": "b2", "name": "27 QHD", "technology_id": "b"},
        ],
    }
    response = json.loads(_valid_content())
    response["observations"][0].update(technology_id="b", generic_platform_id=ref, quote=quote)
    result = _adapter(httpx.MockTransport(lambda _: _ok_response(json.dumps(response)))).analyze(ctx)
    assert result["observations"][0]["generic_platform_id"] == expected


@pytest.mark.parametrize("material_type,content", [
    ("人工纪要", "采购周工：请尽快安排样品验证。\n研发黄工：信号质量还要继续评估。"),
    ("转写片段", "[00:00:07.000-00:00:13.000] 研发黄工：信号质量还要继续评估。"),
    ("转写稿", "产品负责人：希望将新方案纳入规划。"),
])
def test_short_signed_speech_always_uses_verbatim_content(material_type, content):
    ctx = _context()
    ctx.material_summaries[0].update(type=material_type, content=content)
    messages = _adapter(httpx.MockTransport(lambda _: _ok_response(_valid_content())))._build_messages(ctx)
    payload = json.loads(messages[1]["content"].split("\n", 1)[1])
    material, = payload["materials"]
    assert material["source_ref"] == "S1"
    assert material.get("content") == content
    assert "utterances" not in material
    assert "@Q" not in messages[0]["content"]
    assert ctx.material_summaries[0]["content"] == content


@pytest.mark.parametrize("content", [
    "甲：同意安排下周的产品评审。\n乙：同意安排下周的产品评审。",
    "乙：同意安排下周的产品评审。稍后再讨论。",
    "甲：原文带有@Q1这样的标记。",
    "无署名的条目不生成短编号。",
])
def test_verbatim_prompt_preserves_ambiguous_source_and_free_text(content):
    ctx = _context()
    ctx.material_summaries[0]["content"] = content
    messages = _adapter(httpx.MockTransport(lambda _: _ok_response(_valid_content())))._build_messages(ctx)
    payload = json.loads(messages[1]["content"].split("\n", 1)[1])
    assert payload["materials"][0]["content"] == content

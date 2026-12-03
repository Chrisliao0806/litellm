"""The gateway hook's policy selection and per-route rewrites (hooks/)."""

import pytest

from tars_reasoning import (
    ReasoningRejected,
    apply_reasoning,
    resolve_level,
)

TOGGLEABLE = {
    "supported": True,
    "mode": "toggleable",
    "user_configurable": True,
    "levels": ["off", "low", "medium", "high"],
    "default": "medium",
}
ALWAYS_ON = {**TOGGLEABLE, "mode": "always_on", "levels": ["low", "medium", "high"], "default": "medium"}
HEADER = "x-tars-reasoning-effort"


def run(call_type, body, model, policy=TOGGLEABLE, level=None):
    headers = {HEADER: level} if level else {}
    return apply_reasoning(call_type=call_type, body=dict(body), litellm_model=model, policy=policy, headers=headers)


class TestResolveLevel:
    def test_requested_level_inside_the_policy_is_kept(self):
        assert resolve_level(TOGGLEABLE, "high") == "high"

    def test_level_outside_the_policy_falls_back_to_default(self):
        assert resolve_level(TOGGLEABLE, "max") == "medium"

    def test_no_request_takes_the_default(self):
        assert resolve_level(TOGGLEABLE, None) == "medium"

    def test_not_user_configurable_always_takes_the_default(self):
        assert resolve_level({**TOGGLEABLE, "user_configurable": False}, "low") == "medium"

    def test_always_on_cannot_be_turned_off(self):
        assert resolve_level({**ALWAYS_ON, "levels": ["off", "low"], "default": "low"}, "off") == "low"

    def test_unsupported_model_has_no_level(self):
        assert resolve_level({"supported": False}, "high") is None
        assert resolve_level(None, "high") is None

    def test_policy_without_levels_is_rejected(self):
        with pytest.raises(ReasoningRejected):
            resolve_level({**ALWAYS_ON, "levels": [], "default": None}, "low")


class TestChatRoute:
    def test_openai_takes_reasoning_effort_and_off_becomes_none(self):
        assert run("acompletion", {}, "openai/gpt-6-sol", level="high")["reasoning_effort"] == "high"
        assert run("acompletion", {}, "openai/gpt-6-sol", level="off")["reasoning_effort"] == "none"

    def test_off_effort_override_is_honoured(self):
        policy = {**TOGGLEABLE, "off_effort": "minimal"}
        assert run("acompletion", {}, "azure/x", policy, "off")["reasoning_effort"] == "minimal"

    def test_body_reasoning_effort_is_read_without_the_header(self):
        body = run("acompletion", {"reasoning_effort": "low"}, "openai/gpt-6-sol")
        assert body["reasoning_effort"] == "low"

    def test_disallowed_body_effort_is_replaced(self):
        body = run("acompletion", {"reasoning_effort": "max"}, "openai/gpt-6-sol")
        assert body["reasoning_effort"] == "medium"

    def test_deepseek_turns_thinking_off_explicitly(self):
        body = run("acompletion", {}, "deepseek/deepseek-flash", level="off")
        assert body == {"thinking": {"type": "disabled"}}
        body = run("acompletion", {}, "deepseek/deepseek-flash", level="medium")
        assert body == {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}

    def test_vllm_off_disables_the_chat_template_thinking(self):
        body = run("acompletion", {"chat_template_kwargs": {"x": 1}}, "hosted_vllm/Qwen", level="off")
        assert body["chat_template_kwargs"] == {"x": 1, "enable_thinking": False}

    def test_vllm_reasoning_effort_style_sends_effort_and_budget(self):
        policy = {**TOGGLEABLE, "param_style": "reasoning_effort", "thinking_token_budget": 4096}
        body = run("acompletion", {}, "hosted_vllm/gemma-4", policy, "high")
        assert body == {"reasoning_effort": "high", "thinking_token_budget": 4096}

    def test_unsupported_model_loses_caller_reasoning_params(self):
        body = run("acompletion", {"reasoning_effort": "high", "messages": []}, "openai/gpt-4.1-mini", {"supported": False})
        assert body == {"messages": []}


class TestResponsesRoute:
    def test_effort_is_rewritten_and_summary_kept(self):
        body = run("aresponses", {"reasoning": {"effort": "max", "summary": "auto"}}, "openai/gpt-6-sol")
        assert body["reasoning"] == {"effort": "medium", "summary": "auto"}


class TestAnthropicRoute:
    def test_adaptive_thinking_with_effort(self):
        body = run("anthropic_messages", {"temperature": 0.2, "max_tokens": 1000}, "anthropic/claude", level="high")
        assert body["thinking"] == {"type": "adaptive", "display": "summarized"}
        assert body["output_config"] == {"effort": "high"}
        assert "temperature" not in body

    def test_budget_policy_uses_enabled_thinking_and_raises_max_tokens(self):
        policy = {**TOGGLEABLE, "thinking_token_budget": 8000}
        body = run("anthropic_messages", {"max_tokens": 4000}, "anthropic/claude", policy, "low")
        assert body["thinking"] == {"type": "enabled", "budget_tokens": 8000}
        assert body["max_tokens"] > 8000
        assert "output_config" not in body

    def test_off_removes_caller_thinking(self):
        body = run(
            "anthropic_messages",
            {"thinking": {"type": "enabled", "budget_tokens": 99999}, "output_config": {"effort": "max", "format": {}}},
            "anthropic/claude",
            level="off",
        )
        assert "thinking" not in body
        assert body["output_config"] == {"format": {}}


class TestGoogleRoute:
    def test_gemini_3_gets_a_thinking_level(self):
        body = run("agenerate_content", {"generationConfig": {"temperature": 1}}, "gemini/gemini-3.6-flash", level="high")
        assert body["generationConfig"] == {
            "temperature": 1,
            "thinkingConfig": {"includeThoughts": True, "thinkingLevel": "HIGH"},
        }

    def test_off_pins_the_lowest_level_without_thoughts(self):
        body = run(
            "agenerate_content_stream",
            {"generationConfig": {"thinkingConfig": {"thinkingBudget": 32000, "includeThoughts": True}}},
            "vertex_ai/gemini-3.8-flash",
            level="off",
        )
        assert body["generationConfig"]["thinkingConfig"] == {"includeThoughts": False, "thinkingLevel": "LOW"}

    def test_gemini_2_uses_a_budget(self):
        body = run("agenerate_content", {}, "gemini/gemini-2.5-flash", level="medium")
        assert body["generationConfig"]["thinkingConfig"]["thinkingBudget"] == 8192


def test_other_call_types_are_untouched():
    body = {"input": "x", "reasoning_effort": "high"}
    assert run("aembedding", body, "openai/text-embedding-3-large") == body


def test_nested_caller_objects_are_not_mutated():
    config = {"thinkingConfig": {"thinkingLevel": "HIGH"}}
    run("agenerate_content", {"generationConfig": config}, "gemini/gemini-3.6-flash", level="low")
    assert config == {"thinkingConfig": {"thinkingLevel": "HIGH"}}


def test_template_kwargs_left_empty_are_not_sent_to_a_cloud_provider():
    body = run("acompletion", {"chat_template_kwargs": {"enable_thinking": False}}, "gemini/gemma-4-31b-it", level="off")
    assert "chat_template_kwargs" not in body


class TestPolicyFromTheTarsBlock:
    """tars_policy reads model_info.tars with pwc_tars's own reasoning policy code."""

    def test_a_model_without_a_tars_block_is_not_governed(self):
        from tars_policy import policy_for

        assert policy_for({"id": "x"}) is None
        assert policy_for({"tars": "not json"}) is None

    def test_the_thinking_block_resolves_as_pwc_tars_does(self):
        from tars_policy import policy_for

        thinking = {"supported": True, "mode": "toggleable", "levels": ["off", "low", "high"], "default": "low",
                    "admin_enabled": False, "param_style": "reasoning_effort"}
        policy = policy_for({"tars": {"thinking": thinking}})
        assert policy["levels"] == ["off"]
        assert policy["default"] == "off"
        assert policy["param_style"] == "reasoning_effort"

    def test_a_tars_block_without_thinking_means_no_reasoning(self):
        from tars_policy import policy_for

        policy = policy_for({"tars": {}})
        assert policy["supported"] is False
        assert resolve_level(policy, "high") is None

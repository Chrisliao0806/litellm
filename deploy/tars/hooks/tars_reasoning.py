"""TARS reasoning policy, enforced at the LiteLLM gateway.

``tars_policy`` resolves a model's ``model_info.tars.thinking`` with
``tars_reasoning_policy``. This module only selects a level from that resolved
policy and writes it into the request in the shape the route's provider
expects, so every caller is held to the same rule whichever SDK or route it uses.

Callers state the level they want in the ``x-tars-reasoning-effort`` header;
on the OpenAI routes ``reasoning_effort`` / ``reasoning.effort`` is read as a
fallback. Whatever reasoning parameters the caller sent are replaced.

Kept free of LiteLLM imports so it can be tested on its own.
"""

from __future__ import annotations

from typing import Any, Mapping, MutableMapping, Optional

REASONING_HEADER = "x-tars-reasoning-effort"
OFF = "off"
LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
ALWAYS_ON = "always_on"

# Claude, Gemini and vLLM accept three levels; the TARS ladder folds onto them.
PROVIDER_EFFORT = {
    "minimal": "low",
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "high",
    "max": "high",
}
DEEPSEEK_EFFORT = {
    "minimal": "low",
    "low": "low",
    "medium": "high",
    "high": "high",
    "xhigh": "high",
    "max": "max",
}
# Gemini 2.x predates thinkingLevel; budgets follow Google's own mapping.
GEMINI_LEGACY_BUDGETS = {"low": 1024, "medium": 8192, "high": 24576}
# The lowest level every Gemini model accepts: "off" pins it here instead of
# leaving the choice to Gemini's dynamic default.
GEMINI_OFF_LEVEL = "low"
ANTHROPIC_ANSWER_TOKENS = 8192

CHAT_CALLS = frozenset({"completion", "acompletion", "text_completion", "atext_completion"})
RESPONSES_CALLS = frozenset({"responses", "aresponses"})
ANTHROPIC_CALLS = frozenset({"anthropic_messages"})
GOOGLE_CALLS = frozenset(
    {
        "generate_content",
        "agenerate_content",
        "generate_content_stream",
        "agenerate_content_stream",
    }
)


class ReasoningRejected(ValueError):
    """The model's policy leaves no usable reasoning level."""


def provider_of(litellm_model: str) -> str:
    """Classify a deployment's ``litellm_params.model`` by how it takes reasoning."""
    prefix = (litellm_model or "").split("/", 1)[0].lower()
    if prefix in ("openai", "azure", "azure_ai"):
        return "openai"
    if prefix == "anthropic":
        return "anthropic"
    if prefix in ("gemini", "vertex_ai"):
        return "google"
    if prefix == "deepseek":
        return "deepseek"
    if prefix in ("hosted_vllm", "vllm", "ollama", "ollama_chat"):
        return "vllm"
    return "other"


def requested_level(
    headers: Optional[Mapping[str, Any]], body: Mapping[str, Any], call_type: str
) -> Optional[str]:
    """The level the caller asked for, or None to take the policy default."""
    for name, value in (headers or {}).items():
        if str(name).lower() == REASONING_HEADER and isinstance(value, str) and value.strip():
            return value.strip().lower()
    if call_type in CHAT_CALLS:
        effort = body.get("reasoning_effort")
        return _as_level(effort)
    if call_type in RESPONSES_CALLS:
        reasoning = body.get("reasoning")
        if isinstance(reasoning, Mapping):
            return _as_level(reasoning.get("effort"))
    return None


def _as_level(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    lowered = value.strip().lower()
    return OFF if lowered == "none" else lowered or None


def resolve_level(policy: Optional[Mapping[str, Any]], requested: Optional[str]) -> Optional[str]:
    """Select the level a request runs at.

    ``policy`` is ``gateway_reasoning_policy()`` (``ReasoningPolicy.to_public_dict()`` plus budget and style):
    its levels already carry the admin switch and the ``max_level`` cap, and
    its default is already resolved. Returns None for a model without
    reasoning support.
    """
    if not policy or policy.get("supported") is not True:
        return None
    levels = [level for level in policy.get("levels") or () if level in LEVELS]
    if not levels:
        raise ReasoningRejected("此模型目前沒有可用的思考強度（可能已由管理員關閉）")
    always_on = policy.get("mode") == ALWAYS_ON
    if (
        policy.get("user_configurable") is not False
        and requested in levels
        and not (always_on and requested == OFF)
    ):
        return requested
    default = policy.get("default")
    if default in levels:
        return default
    raise ReasoningRejected("此模型的思考設定沒有可用的預設強度")


def apply_reasoning(
    *,
    call_type: str,
    body: MutableMapping[str, Any],
    litellm_model: str,
    policy: Optional[Mapping[str, Any]],
    headers: Optional[Mapping[str, Any]] = None,
) -> MutableMapping[str, Any]:
    """Rewrite ``body`` in place so it carries exactly the reasoning the policy allows.

    Only the reasoning keys are replaced, each with a new object, so nested
    values the caller still holds are never mutated.
    """
    route = _route_of(call_type)
    if route is None:
        return body
    level = resolve_level(policy, requested_level(headers, body, call_type))
    settings = _Settings(
        provider=provider_of(litellm_model),
        model=litellm_model,
        level=level,
        budget=_budget(policy),
        param_style=(policy or {}).get("param_style"),
        off_effort=(policy or {}).get("off_effort"),
    )
    route(body, settings)
    return body


class _Settings:
    __slots__ = ("provider", "model", "level", "budget", "param_style", "off_effort")

    def __init__(self, *, provider, model, level, budget, param_style, off_effort):
        self.provider = provider
        self.model = (model or "").lower()
        self.level = level
        self.budget = budget
        self.param_style = param_style
        self.off_effort = off_effort

    @property
    def thinking_on(self) -> bool:
        return self.level is not None and self.level != OFF


def _budget(policy: Optional[Mapping[str, Any]]) -> Optional[int]:
    value = (policy or {}).get("thinking_token_budget")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _route_of(call_type: str):
    if call_type in CHAT_CALLS:
        return _apply_chat
    if call_type in RESPONSES_CALLS:
        return _apply_responses
    if call_type in ANTHROPIC_CALLS:
        return _apply_anthropic
    if call_type in GOOGLE_CALLS:
        return _apply_google
    return None


def _openai_effort(s: _Settings) -> str:
    if s.level == OFF:
        return s.off_effort or "none"
    return s.level


def _template_kwargs(body: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    kwargs = dict(body.get("chat_template_kwargs") or {})
    body["chat_template_kwargs"] = kwargs
    return kwargs


def _apply_chat(body: MutableMapping[str, Any], s: _Settings) -> None:
    for key in ("reasoning_effort", "thinking", "reasoning", "thinking_token_budget"):
        body.pop(key, None)
    if isinstance(body.get("chat_template_kwargs"), Mapping):
        _template_kwargs(body).pop("enable_thinking", None)
    if s.provider != "vllm" or s.level is None:
        _drop_empty(body, "chat_template_kwargs")
    if s.level is None:
        return
    if s.provider == "openai":
        body["reasoning_effort"] = _openai_effort(s)
    elif s.provider == "deepseek":
        effort = DEEPSEEK_EFFORT.get(s.level)
        body["thinking"] = {"type": "enabled" if effort else "disabled"}
        if effort:
            body["reasoning_effort"] = effort
    elif s.provider == "anthropic":
        if s.thinking_on:
            if s.budget:
                body["thinking"] = {"type": "enabled", "budget_tokens": s.budget}
            else:
                body["reasoning_effort"] = PROVIDER_EFFORT[s.level]
            body.pop("temperature", None)
    elif s.provider == "google":
        body["reasoning_effort"] = PROVIDER_EFFORT.get(s.level, GEMINI_OFF_LEVEL)
    elif s.provider == "vllm":
        _apply_vllm(body, s)


def _drop_empty(body: MutableMapping[str, Any], key: str) -> None:
    if key in body and not body[key]:
        body.pop(key)


def _apply_vllm(body: MutableMapping[str, Any], s: _Settings) -> None:
    if s.param_style == "reasoning_effort" and s.thinking_on:
        body["reasoning_effort"] = PROVIDER_EFFORT[s.level]
        if s.budget:
            body["thinking_token_budget"] = s.budget
        _drop_empty(body, "chat_template_kwargs")
        return
    _template_kwargs(body)["enable_thinking"] = s.thinking_on


def _apply_responses(body: MutableMapping[str, Any], s: _Settings) -> None:
    reasoning = body.get("reasoning")
    reasoning = dict(reasoning) if isinstance(reasoning, Mapping) else {}
    reasoning.pop("effort", None)
    body.pop("reasoning_effort", None)
    if s.level is None:
        if reasoning:
            body["reasoning"] = reasoning
        else:
            body.pop("reasoning", None)
        return
    reasoning["effort"] = _openai_effort(s)
    body["reasoning"] = reasoning


def _apply_anthropic(body: MutableMapping[str, Any], s: _Settings) -> None:
    body.pop("thinking", None)
    output_config = body.get("output_config")
    if isinstance(output_config, Mapping):
        output_config = {k: v for k, v in output_config.items() if k != "effort"}
        if output_config:
            body["output_config"] = output_config
        else:
            body.pop("output_config", None)
    if not s.thinking_on:
        return
    if s.budget:
        body["thinking"] = {"type": "enabled", "budget_tokens": s.budget}
        max_tokens = body.get("max_tokens")
        if not isinstance(max_tokens, int) or max_tokens <= s.budget:
            body["max_tokens"] = s.budget + ANTHROPIC_ANSWER_TOKENS
    else:
        body["thinking"] = {"type": "adaptive", "display": "summarized"}
        body["output_config"] = {**(body.get("output_config") or {}), "effort": PROVIDER_EFFORT[s.level]}
    body.pop("temperature", None)


def _apply_google(body: MutableMapping[str, Any], s: _Settings) -> None:
    config_key = "generation_config" if "generation_config" in body else "generationConfig"
    config = dict(body.get(config_key) or {})
    previous = config.pop("thinkingConfig", None) or config.pop("thinking_config", None) or {}
    if s.level is None:
        if config:
            body[config_key] = config
        return
    include = previous.get("includeThoughts", previous.get("include_thoughts"))
    thinking: dict = {"includeThoughts": s.thinking_on and (include is None or bool(include))}
    level = PROVIDER_EFFORT.get(s.level, GEMINI_OFF_LEVEL)
    if "gemini-2" in s.model:
        thinking["thinkingBudget"] = GEMINI_LEGACY_BUDGETS[level]
    else:
        thinking["thinkingLevel"] = level.upper()
    config["thinkingConfig"] = thinking
    body[config_key] = config

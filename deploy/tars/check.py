"""Fails the image build when the TARS hooks no longer fit this LiteLLM.

Runs in ``docker build`` (rerun it in a container with ``python /app/tars/check.py``).
A LiteLLM upgrade rarely breaks the hook loudly: a renamed call type or callback
parameter just means requests pass through unrewritten. So this checks what the
hook relies on against the LiteLLM installed in the image, then runs one rewrite
per route through the real hook modules and reasoning policy.
"""

from __future__ import annotations

import inspect
import sys

HEADER = "x-tars-reasoning-effort"
THINKING = {
    "supported": True,
    "mode": "toggleable",
    "levels": ["off", "low", "medium", "high"],
    "default": "medium",
    "max_level": "high",
    "admin_enabled": True,
    "user_configurable": True,
}


def _litellm_surface() -> list[str]:
    import litellm.proxy.proxy_server as proxy_server
    from litellm.integrations.custom_logger import CustomLogger
    from litellm.router import Router
    from litellm.types.utils import CallTypes

    import tars_hooks
    from tars_reasoning import ANTHROPIC_CALLS, CHAT_CALLS, GOOGLE_CALLS, RESPONSES_CALLS

    problems = []
    hook = tars_hooks.proxy_handler_instance
    if not isinstance(hook, CustomLogger):
        problems.append("tars_hooks.proxy_handler_instance is not a CustomLogger")
    expected = set(inspect.signature(CustomLogger.async_pre_call_hook).parameters)
    accepted = set(inspect.signature(type(hook).async_pre_call_hook).parameters)
    if not expected <= accepted:
        problems.append(f"async_pre_call_hook now takes {sorted(expected)}; the hook takes {sorted(accepted)}")
    known = {call.value for call in CallTypes}
    missing = sorted((CHAT_CALLS | RESPONSES_CALLS | ANTHROPIC_CALLS | GOOGLE_CALLS) - known)
    if missing:
        problems.append(f"call types the hook routes on are gone from CallTypes: {missing}")
    if not hasattr(proxy_server, "llm_router"):
        problems.append("litellm.proxy.proxy_server.llm_router is gone (the hook finds deployments through it)")
    if not (hasattr(Router, "registry") or hasattr(Router, "get_model_list")):
        problems.append("Router has neither registry() nor get_model_list()")
    return problems + _daily_limit_surface() + _budget_status()


def _daily_limit_surface() -> list[str]:
    """What the tokens-per-day limit reads: the customer and its limit on each request, the
    usage on each finished call, and the table a restarted gateway starts from."""
    import os

    import litellm.proxy
    import litellm.proxy.proxy_server as proxy_server
    from litellm.integrations.custom_logger import CustomLogger
    from litellm.proxy._types import UserAPIKeyAuth
    from litellm.types.utils import StandardLoggingPayload

    import tars_hooks

    problems = []
    hook = tars_hooks.daily_token_limit_instance
    if not isinstance(hook, CustomLogger):
        problems.append("tars_hooks.daily_token_limit_instance is not a CustomLogger")
    for name in ("async_pre_call_hook", "async_log_success_event"):
        expected = set(inspect.signature(getattr(CustomLogger, name)).parameters)
        accepted = set(inspect.signature(getattr(type(hook), name)).parameters)
        if not expected <= accepted:
            problems.append(f"{name} now takes {sorted(expected)}; the daily limit takes {sorted(accepted)}")
    for field in ("end_user_id", "end_user_tpd_limit"):
        if field not in UserAPIKeyAuth.model_fields:
            problems.append(f"UserAPIKeyAuth.{field} is gone (the daily limit reads it on each request)")
    logged = getattr(StandardLoggingPayload, "__annotations__", {})
    for field in ("end_user", "prompt_tokens", "completion_tokens"):
        if field not in logged:
            problems.append(f"StandardLoggingPayload.{field} is gone (the daily limit counts finished calls by it)")
    if not hasattr(proxy_server, "prisma_client"):
        problems.append("litellm.proxy.proxy_server.prisma_client is gone (recorded usage is read through it)")
    schema_path = os.path.join(os.path.dirname(litellm.proxy.__file__), "schema.prisma")
    try:
        with open(schema_path, encoding="utf-8") as handle:
            schema = handle.read()
    except OSError:
        problems.append(f"cannot read {schema_path}")
        return problems
    start = schema.find("model LiteLLM_DailyEndUserSpend {")
    table = schema[start : schema.find("}", start)] if start >= 0 else ""
    if not table:
        problems.append("the LiteLLM_DailyEndUserSpend table is gone (recorded usage is read from it)")
    for column in ("end_user_id", "date", "prompt_tokens", "completion_tokens"):
        if table and column not in table:
            problems.append(f"LiteLLM_DailyEndUserSpend.{column} is gone")
    return problems


def _budget_status() -> list[str]:
    """A spent budget must answer with the status config.yaml sets, or callers keep retrying it."""
    from unittest.mock import patch

    import litellm

    if not hasattr(litellm, "budget_exceeded_status_code"):
        return ["litellm.budget_exceeded_status_code is gone (config.yaml sets the over-budget status through it)"]
    with patch.object(litellm, "budget_exceeded_status_code", 429):
        status = litellm.BudgetExceededError(current_cost=1.0, max_budget=1.0).status_code
    return [] if status == 429 else [f"a spent budget answers {status}, not the configured 429"]


def _rewrites() -> list[str]:
    from tars_policy import policy_for
    from tars_reasoning import apply_reasoning

    policy = policy_for({"tars": {"thinking": THINKING}})
    if policy is None:
        return ["policy_for ignored a model_info.tars.thinking block"]

    def rewrite(call_type: str, model: str) -> dict:
        return apply_reasoning(
            call_type=call_type, body={}, litellm_model=model, policy=policy, headers={HEADER: "high"}
        )

    cases = [
        ("acompletion", "openai/gpt-6-sol", lambda b: b.get("reasoning_effort") == "high"),
        ("aresponses", "openai/gpt-6-sol", lambda b: (b.get("reasoning") or {}).get("effort") == "high"),
        ("anthropic_messages", "anthropic/claude", lambda b: (b.get("output_config") or {}).get("effort") == "high"),
        (
            "agenerate_content",
            "gemini/gemini-3.6-flash",
            lambda b: (b.get("generationConfig") or {}).get("thinkingConfig", {}).get("thinkingLevel") == "HIGH",
        ),
    ]
    problems = []
    for call_type, model, expected in cases:
        body = rewrite(call_type, model)
        if not expected(body):
            problems.append(f"{call_type} {model}: unexpected rewrite {body}")
    return problems


def main() -> int:
    problems = _litellm_surface() + _rewrites()
    for problem in problems:
        print(f"FAIL {problem}", file=sys.stderr)
    if problems:
        return 1
    print("tars hooks fit this LiteLLM")
    return 0


if __name__ == "__main__":
    sys.exit(main())

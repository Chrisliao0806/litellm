"""LiteLLM proxy callbacks of the TARS gateway, registered in ``config.yaml``.

``proxy_handler_instance`` holds every TARS model to its reasoning policy: a model
with a ``model_info.tars`` block is held to the policy its ``thinking`` declares
(see ``tars_policy``); models without one pass through untouched.

``daily_token_limit_instance`` holds a customer to the ``tpd_limit`` of its budget
(see ``tars_daily_tokens``), which LiteLLM stores but checks for batches only.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger

from tars_daily_tokens import DailyTokenLimiter, DailyTokenLimitExceeded, positive_int
from tars_policy import policy_for, tars_settings
from tars_reasoning import ReasoningRejected, apply_reasoning

logger = logging.getLogger("tars_hooks")


def _deployments(alias: str) -> list:
    from litellm.proxy.proxy_server import llm_router

    if llm_router is None or not alias:
        return []
    try:
        return list(llm_router.registry().deployments(alias) or [])
    except AttributeError:
        return list(llm_router.get_model_list(model_name=alias) or [])


def _tars_deployment(alias: str) -> Optional[Mapping[str, Any]]:
    for deployment in _deployments(alias):
        if tars_settings(deployment.get("model_info")) is not None:
            return deployment
    return None


def _request_headers(data: Mapping[str, Any]) -> Mapping[str, Any]:
    request = data.get("proxy_server_request") or {}
    headers = request.get("headers") if isinstance(request, Mapping) else None
    if isinstance(headers, Mapping):
        return headers
    metadata = data.get("metadata") or data.get("litellm_metadata") or {}
    headers = metadata.get("headers") if isinstance(metadata, Mapping) else None
    return headers if isinstance(headers, Mapping) else {}


class TarsPolicyHook(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data: dict, call_type):
        alias = data.get("model")
        deployment = _tars_deployment(alias) if isinstance(alias, str) else None
        if deployment is None:
            return data
        model_info = deployment.get("model_info") or {}
        litellm_params = deployment.get("litellm_params") or {}
        try:
            apply_reasoning(
                call_type=str(getattr(call_type, "value", call_type)),
                body=data,
                litellm_model=str(litellm_params.get("model") or ""),
                policy=policy_for(model_info),
                headers=_request_headers(data),
            )
        except ReasoningRejected as exc:
            raise HTTPException(status_code=400, detail={"error": str(exc), "model": alias}) from exc
        return data


async def _recorded_tokens(customer: str, day: str) -> Optional[int]:
    """Tokens LiteLLM's daily-usage table holds for a customer on a UTC day; None when unreadable."""
    from litellm.proxy.proxy_server import prisma_client

    if prisma_client is None:
        return None
    try:
        rows = await prisma_client.db.litellm_dailyenduserspend.find_many(
            where={"end_user_id": customer, "date": day}
        )
    except Exception:  # noqa: BLE001 - the limit then holds on what this process has seen
        logger.exception("Could not read the daily usage of customer %s", customer)
        return None
    return sum(int(row.prompt_tokens or 0) + int(row.completion_tokens or 0) for row in rows)


def _finished_call(kwargs: Mapping[str, Any]) -> tuple[Optional[str], int]:
    """The customer a finished call ran for and the tokens it used."""
    payload = kwargs.get("standard_logging_object")
    if not isinstance(payload, Mapping):
        return None, 0
    customer = payload.get("end_user")
    tokens = (positive_int(payload.get("prompt_tokens")) or 0) + (positive_int(payload.get("completion_tokens")) or 0)
    return (customer if isinstance(customer, str) and customer else None), tokens


class DailyTokenLimitHook(CustomLogger):
    """Refuses a customer's calls once it has used the ``tpd_limit`` of its budget for the UTC day."""

    def __init__(self) -> None:
        super().__init__()
        self._limiter = DailyTokenLimiter()

    async def async_pre_call_hook(self, user_api_key_dict, cache, data: dict, call_type):
        limit = positive_int(getattr(user_api_key_dict, "end_user_tpd_limit", None))
        customer = getattr(user_api_key_dict, "end_user_id", None)
        if limit is None or not isinstance(customer, str) or not customer:
            return data
        try:
            await self._limiter.check(
                customer=customer, limit=limit, now=datetime.now(timezone.utc), load=_recorded_tokens
            )
        except DailyTokenLimitExceeded as exc:
            raise HTTPException(
                status_code=429,
                detail={"error": str(exc), "limit": exc.limit, "used": exc.used},
                headers={"retry-after": str(max(1, int((exc.resets_at - datetime.now(timezone.utc)).total_seconds())))},
            ) from exc
        return data

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        customer, tokens = _finished_call(kwargs)
        self._limiter.record(customer, tokens, datetime.now(timezone.utc))


proxy_handler_instance = TarsPolicyHook()
daily_token_limit_instance = DailyTokenLimitHook()

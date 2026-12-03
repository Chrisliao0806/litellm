"""Which reasoning policy a LiteLLM model is held to.

A model carries TARS's settings in ``model_info.tars`` (edited as JSON in
LiteLLM's model form); ``tars_reasoning_policy`` reads its ``thinking`` block,
and that reading is final: callers only request a level.

A model without a ``tars`` block is not TARS's to govern and passes through.
Kept free of LiteLLM imports so it can be tested on its own.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional

from tars_reasoning_policy import gateway_reasoning_policy

TARS_BLOCK = "tars"


def tars_settings(model_info: Optional[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """The model's ``tars`` block, or None when it has none (or not a JSON object)."""
    block = (model_info or {}).get(TARS_BLOCK)
    if isinstance(block, str):
        try:
            block = json.loads(block)
        except ValueError:
            return None
    return block if isinstance(block, Mapping) else None


def policy_for(model_info: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """The resolved reasoning policy, or None for a model TARS does not govern."""
    settings = tars_settings(model_info)
    if settings is None:
        return None
    return gateway_reasoning_policy(config=dict(settings))

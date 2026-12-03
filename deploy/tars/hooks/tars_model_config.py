"""Parse a model's ``model_info.tars`` block into a plain dict.

The block arrives as a JSON mapping, a JSON string, or empty. Shared by the
reasoning policy so the rules for "what counts as valid" stay in one place;
pwc_tars parses the same block (mirrored into ``model_profile.config``) with
its own copy of this parser.
"""

import json
from typing import Any, Mapping, Optional


def parse_model_config(*, config: Any) -> dict[str, Any]:
    """Parse a model config without exposing validation details.

    Args:
        config: A config mapping, JSON string, or empty value.

    Returns:
        A copied config dictionary, or an empty dictionary for invalid input.
    """
    parsed, _ = parse_model_config_with_issues(config=config)
    return parsed


def parse_model_config_with_issues(*, config: Any) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Parse a model config and retain validation details.

    Args:
        config: A config mapping, JSON string, or empty value.

    Returns:
        The parsed dictionary and any issues encountered during parsing.
    """
    if isinstance(config, Mapping):
        return dict(config), ()
    if not config:
        return {}, ()
    try:
        parsed = json.loads(config)
    except (TypeError, json.JSONDecodeError) as exc:
        return {}, (f"invalid JSON; using an empty config ({exc})",)
    if not isinstance(parsed, dict):
        return {}, (
            f"expected a JSON object, got {type(parsed).__name__}",
        )
    return parsed, ()


def normalize_model_config(*, config: Any) -> tuple[Optional[Any], Optional[str]]:
    """Validate a caller-supplied model config before it is stored.

    Readers treat an unparsable config as empty, so a malformed value is
    accepted silently at write time and only shows up later as a model that
    quietly lost its settings. This is the write-side guard: it rejects
    anything the parser could not read back, and renders a mapping as JSON
    text so the column always holds a JSON string.

    Args:
        config: The config supplied by the caller, or ``None`` when the
            request does not touch the field.

    Returns:
        A ``(config, error)`` pair. ``error`` is ``None`` when the config is
        valid, in which case ``config`` is the value to store.
    """
    if config is None:
        return None, None

    if isinstance(config, Mapping):
        return json.dumps(dict(config), ensure_ascii=False), None

    if isinstance(config, str):
        # An empty config is a valid "no settings" value; keep it untouched.
        if not config.strip():
            return config, None
        try:
            parsed = json.loads(config)
        except json.JSONDecodeError as exc:
            return None, f"config is not valid JSON: {exc}"
        if not isinstance(parsed, dict):
            return None, (
                f"config must be a JSON object, got {type(parsed).__name__}"
            )
        # Keep the caller's own formatting so the admin UI round-trips it.
        return config, None

    return None, (
        f"config must be a JSON object or JSON string, got {type(config).__name__}"
    )

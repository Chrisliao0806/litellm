"""The reasoning policy every TARS model is held to.

A model's ``model_info.tars.thinking`` block declares both what the model can
do and what administrators allow. This gateway is the authority on reading it:
whatever a caller asks for, the hook resolves the level here. It began as
pwc_tars's ``apps.utils.reasoning_policy``; pwc_tars keeps that copy only to
decide what its own pickers offer, so a change of rules lands here first and is
mirrored there when pwc_tars's pickers should follow.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any, Mapping, Optional

from tars_model_config import parse_model_config, parse_model_config_with_issues

logger = logging.getLogger(__name__)

REASONING_OFF_EFFORT_KEY = "reasoning_off_effort"


def resolve_reasoning_off_effort(*, config: Any) -> Optional[str]:
    """The effort a model is sent for ``off`` instead of ``"none"``.

    Only for a model that lists ``off`` but rejects ``"none"``; normally unset.
    """
    value = parse_model_config(config=config).get(REASONING_OFF_EFFORT_KEY)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


REASONING_MODE_TOGGLEABLE = "toggleable"
REASONING_MODE_ALWAYS_ON = "always_on"
_REASONING_MODES = {REASONING_MODE_TOGGLEABLE, REASONING_MODE_ALWAYS_ON}
REASONING_EFFORT_LEVELS = (
    "off",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
_REASONING_EFFORT_SET = frozenset(REASONING_EFFORT_LEVELS)


def is_thinking_enabled(
    *,
    mode: Optional[str] = None,
    effort: Optional[str] = None,
) -> bool:
    """Return whether a request will run with model thinking turned on.

    Args:
        mode: Reasoning mode declared by the model profile, if any.
        effort: Reasoning effort already resolved for the request.

    Returns:
        Whether the model is expected to think on this request.
    """
    if mode == REASONING_MODE_ALWAYS_ON:
        return True
    return bool(effort) and effort != "off"


class ReasoningPolicyError(ValueError):
    """Raised when policy cannot resolve a usable reasoning effort."""


@dataclass(frozen=True)
class ReasoningPolicy:  # pylint: disable=too-many-instance-attributes
    """Validated view of one ``config.thinking`` declaration."""

    supported: bool = False
    mode: str = REASONING_MODE_TOGGLEABLE
    admin_enabled: bool = True
    user_configurable: bool = True
    levels: tuple[str, ...] = ("off",)
    default: str = "off"
    max_level: str = "off"
    thinking_token_budget: Optional[int] = None
    issues: tuple[str, ...] = field(default=(), repr=False, compare=False)

    @property
    def effective_levels(self) -> tuple[str, ...]:
        """Return declared levels capped by ``max_level``."""
        if self.max_level not in self.levels:
            return self.levels
        return self.levels[: self.levels.index(self.max_level) + 1]

    @property
    def model_available(self) -> bool:
        """Always-on models cannot run when their reasoning policy is disabled."""
        if not (self.supported and self.mode == REASONING_MODE_ALWAYS_ON):
            return True

        return self.admin_enabled and any(
            level != "off" for level in self.effective_levels
        )

    def resolve_effort(self, *, requested_effort: Optional[str]) -> Optional[str]:
        """Resolve a request effort using model capability and admin policy.

        Args:
            requested_effort: Effort selected by the caller, if any.

        Returns:
            The permitted effort, or ``None`` for a non-reasoning model.

        Raises:
            ReasoningPolicyError: If an always-on policy cannot select an effort.
        """
        if not self.supported:
            return None
        if not self.admin_enabled:
            if self.mode == REASONING_MODE_ALWAYS_ON:
                raise ReasoningPolicyError("此模型的 reasoning 功能已由管理員關閉")
            return "off"

        levels = self.effective_levels or (
            ("off",) if self.mode == REASONING_MODE_TOGGLEABLE else ()
        )
        requested_allowed = self.user_configurable and requested_effort in levels
        effort = requested_effort if requested_allowed else self.default
        if effort not in levels:
            effort = "off" if "off" in levels else (levels[0] if levels else None)

        if self.mode == REASONING_MODE_ALWAYS_ON and effort == "off":
            effort = next((level for level in levels if level != "off"), None)
        if effort is None:
            raise ReasoningPolicyError("此專用 reasoning 模型沒有可用的思考強度")
        return effort

    def to_public_dict(self) -> dict[str, Any]:
        """Return the normalized policy consumed by model-selection clients."""
        if not self.supported:
            return {
                "supported": False,
                "mode": self.mode,
                "admin_enabled": self.admin_enabled,
                "user_configurable": self.user_configurable,
                "levels": ["off"],
                "default": "off",
                "max_level": "off",
            }

        levels = self.effective_levels
        if not self.admin_enabled:
            levels = ("off",) if self.mode == REASONING_MODE_TOGGLEABLE else ()
            default = "off" if levels else None
        else:
            try:
                default = self.resolve_effort(requested_effort=None)
            except ReasoningPolicyError as exc:
                logger.warning(
                    "Unable to serialize reasoning policy: %s; "
                    "marking the policy as unusable",
                    exc,
                )
                # An always-on policy cannot safely fall back to "off".  Keep
                # both fields empty so callers can recognize that no usable
                # reasoning effort exists without failing the whole model list.
                levels = ()
                default = None
            except Exception:
                logger.exception(
                    "Unexpected error while serializing reasoning policy; "
                    "marking the policy as unusable"
                )
                # Preserve a serializable, explicitly unusable policy even for
                # unexpected failures, so one bad profile cannot break the list.
                levels = ()
                default = None
        return {
            "supported": True,
            "mode": self.mode,
            "admin_enabled": self.admin_enabled,
            "user_configurable": self.user_configurable,
            "levels": list(levels),
            "default": default,
            "max_level": levels[-1] if levels else None,
        }


def resolve_reasoning_policy(*, config: Any) -> ReasoningPolicy:
    """Parse and validate a model's ``config.thinking`` declaration.

    Args:
        config: Raw model config mapping, JSON string, or empty value.

    Returns:
        A normalized policy containing any validation issues.
    """
    parsed_config, parse_issues = parse_model_config_with_issues(config=config)
    issues = list(parse_issues)
    thinking = parsed_config.get("thinking")
    if not isinstance(thinking, Mapping):
        if "thinking" in parsed_config and thinking is not None:
            issues.append(
                f"thinking must be an object, got {type(thinking).__name__}"
            )
        return ReasoningPolicy(issues=tuple(issues))

    mode = str(thinking.get("mode") or REASONING_MODE_TOGGLEABLE)
    if mode not in _REASONING_MODES:
        issues.append(
            f"invalid mode {mode!r}; using {REASONING_MODE_TOGGLEABLE!r}"
        )
        mode = REASONING_MODE_TOGGLEABLE

    raw_levels = thinking.get("levels")
    if thinking.get("supported") is True and raw_levels is None:
        issues.append(
            "supported models must declare levels; using safe defaults"
        )
    elif raw_levels is not None and not isinstance(raw_levels, (list, tuple)):
        issues.append(
            f"levels must be an array, got {type(raw_levels).__name__}; "
            "using safe defaults"
        )
    declared_levels = raw_levels if isinstance(raw_levels, (list, tuple)) else ()
    invalid_levels = [
        level
        for level in declared_levels
        if not isinstance(level, str) or level not in _REASONING_EFFORT_SET
    ]
    if invalid_levels:
        issues.append(f"ignoring invalid levels {invalid_levels!r}")
    declared_level_set = {
        level
        for level in declared_levels
        if isinstance(level, str) and level in _REASONING_EFFORT_SET
    }
    levels = tuple(
        level for level in REASONING_EFFORT_LEVELS
        if level in declared_level_set
    )
    if not levels:
        levels = ("off",) if mode == REASONING_MODE_TOGGLEABLE else ()
    elif mode == REASONING_MODE_TOGGLEABLE and "off" not in levels:
        # Toggleable policies must retain an off state.
        levels = ("off", *levels)

    default = str(thinking.get("default") or (levels[0] if levels else "off"))
    if default not in levels:
        issues.append(f"invalid default {default!r}; using a safe fallback")
        default = "off" if "off" in levels else (levels[0] if levels else "off")
    raw_max_level = thinking.get("max_level")
    if raw_max_level is None:
        max_level = levels[-1] if levels else default
    else:
        max_level = str(raw_max_level)
        if max_level not in levels:
            issues.append(f"invalid max_level {max_level!r}; applying a safe cap")
            max_level = "off" if "off" in levels else (levels[0] if levels else default)

    raw_budget = thinking.get("thinking_token_budget")
    budget = (
        raw_budget
        if isinstance(raw_budget, int)
        and not isinstance(raw_budget, bool)
        and raw_budget > 0
        else None
    )
    if raw_budget is not None and budget is None:
        issues.append(
            f"invalid thinking_token_budget {raw_budget!r}; ignoring it"
        )

    for flag_name in ("supported", "admin_enabled", "user_configurable"):
        value = thinking.get(flag_name)
        if flag_name in thinking and not isinstance(value, bool):
            issues.append(
                f"{flag_name} must be a boolean, got {value!r}"
            )

    if (
        thinking.get("supported") is True
        and mode == REASONING_MODE_ALWAYS_ON
        and thinking.get("admin_enabled", True) is False
    ):
        issues.append("always-on reasoning is disabled by the administrator")
    if thinking.get("supported") is True and mode == REASONING_MODE_ALWAYS_ON:
        if not any(level != "off" for level in levels):
            issues.append("always-on reasoning has no usable effort level")

    return ReasoningPolicy(
        supported=thinking.get("supported") is True,
        mode=mode,
        admin_enabled=thinking.get("admin_enabled", True) is not False,
        user_configurable=thinking.get("user_configurable", True) is not False,
        levels=levels,
        default=default,
        max_level=max_level,
        thinking_token_budget=budget,
        issues=tuple(issues),
    )


def log_reasoning_policy_issues_if_any(
    *,
    policy: ReasoningPolicy,
    model_name: str
) -> None:
    """Log policy issues, if any, with the model and suggested column.

    Args:
        policy: Normalized policy containing issues to report.
        model_name: Model whose configuration was parsed.
    """
    for issue in policy.issues:
        logger.warning(
            "Invalid reasoning policy for model %r: %s; please check model_profile.config",
            model_name,
            issue
        )


def log_reasoning_effort_adjustment_if_any(
    *,
    policy: ReasoningPolicy,
    model_name: str,
    requested_effort: Any,
    resolved_effort: Optional[str],
) -> None:
    """Log when model-profile policy changes an explicit client effort.

    Args:
        policy: Normalized model-profile reasoning policy.
        model_name: Model selected for the request.
        requested_effort: Raw effort supplied by the client.
        resolved_effort: Effort accepted by the backend, if any.
    """
    if requested_effort in (None, "") or requested_effort == resolved_effort:
        return
    if not policy.supported and requested_effort == "off":
        return
    logger.warning(
        "Reasoning effort adjusted for model %r: requested=%r, resolved=%r; "
        "request conflicts with model_profile.config",
        model_name,
        requested_effort,
        resolved_effort,
    )


def apply_reasoning_policy(
    *,
    runtime_config: Any,
    profile_config: Any,
    requested_effort: Optional[str],
) -> Optional[dict[str, Any]]:
    """Apply profile policy to runtime model settings.

    Args:
        runtime_config: User or system settings used for model execution.
        profile_config: Model-profile settings containing capability policy.
        requested_effort: Reasoning effort selected by the caller.

    Returns:
        Resolved model settings, or ``None`` when no settings remain.

    Raises:
        ReasoningPolicyError: If an always-on policy cannot select an effort.
    """
    resolved = parse_model_config(config=runtime_config)
    profile = parse_model_config(config=profile_config)
    policy = resolve_reasoning_policy(config=profile)

    if isinstance(profile.get("thinking"), Mapping):
        resolved["thinking"] = dict(profile["thinking"])
    else:
        # Reasoning capability belongs exclusively to model_profile.config.
        resolved.pop("thinking", None)

    effort = policy.resolve_effort(requested_effort=requested_effort)
    if effort is not None:
        resolved["reasoning_effort"] = effort
        if effort != "off" and policy.thinking_token_budget is not None:
            resolved["thinking_token_budget"] = policy.thinking_token_budget
        else:
            resolved.pop("thinking_token_budget", None)
    else:
        resolved.pop("reasoning_effort", None)
        resolved.pop("thinking_token_budget", None)

    return resolved or None


def gateway_reasoning_policy(*, config: Any) -> dict[str, Any]:
    """The policy the hook holds a model to, from its ``model_info.tars`` block.

    Keep this module and its imports free of anything beyond the standard
    library: ``check.py`` and the tests load it without LiteLLM.
    """
    policy = resolve_reasoning_policy(config=config)
    info = policy.to_public_dict()
    thinking = parse_model_config(config=config).get("thinking")
    param_style = thinking.get("param_style") if isinstance(thinking, Mapping) else None
    info["thinking_token_budget"] = policy.thinking_token_budget
    info["param_style"] = param_style if isinstance(param_style, str) else None
    info["off_effort"] = resolve_reasoning_off_effort(config=config)
    return info

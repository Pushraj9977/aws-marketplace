"""
base_resources.py: Identify the shared base ("dev") resources that tenants are cloned from.

A plain substring check is unsafe: a customer called "Devon Health" owns resources whose
names contain "dev". Standard library only, so operator scripts can import it too.
"""
from __future__ import annotations

import re
from typing import Any

ENV_TAG = "amplify:environment-name"
CLONE_API_PREFIX = "catalyst-api-"


def is_base_function(function_name: str, env_name: str) -> bool:
    """True for "<base>-<env>", where <base> has no hyphen (e.g. staffApi-dev)."""
    return re.fullmatch(rf"[A-Za-z0-9_]+-{re.escape(env_name)}", function_name) is not None


def clone_function_name(source_name: str, source_env: str, target_env: str) -> str:
    """staffApi-dev -> staffApi-<target_env>, replacing only the suffix."""
    return f"{source_name.removesuffix(f'-{source_env}')}-{target_env}"


def select_base_api(apis: list[dict[str, Any]], env_name: str) -> dict[str, Any] | None:
    """
    Pick the base AppSync API for env_name. Tags win over names.

    Tenant APIs (catalyst-api-<tenant>) are never eligible, even if tagged by mistake.
    Returns None if there is no candidate; raises ValueError if the choice is ambiguous.
    """
    canonical = f"{CLONE_API_PREFIX}{env_name}"
    eligible = [
        a for a in apis
        if a["name"] == canonical or not a["name"].startswith(CLONE_API_PREFIX)
    ]
    candidates = [a for a in eligible if (a.get("tags") or {}).get(ENV_TAG) == env_name]
    if not candidates:
        candidates = [
            a for a in eligible
            if a["name"] == canonical or is_base_function(a["name"], env_name)
        ]
    if len(candidates) > 1:
        candidates = [a for a in candidates if a["name"] == canonical] or candidates
    if len(candidates) > 1:
        names = sorted(a["name"] for a in candidates)
        raise ValueError(f"Multiple base AppSync APIs match '{env_name}': {names}")
    return candidates[0] if candidates else None

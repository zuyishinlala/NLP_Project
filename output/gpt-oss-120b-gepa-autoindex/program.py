"""
Improved representation module for BFCL.

- `transform_tools`  : sanitises the tool specifications while keeping the
  schema (names, types, required fields, enums) unchanged.
- `transform_observation` : normalises a tool result, removes noisy
  auxiliary fields, and presents a compact JSON string that the model can
  reason over deterministically.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List


# --------------------------------------------------------------------------- #
# Utility helpers
# --------------------------------------------------------------------------- #
def _compact_whitespace(text: str) -> str:
    """Collapse any run of whitespace to a single space and strip."""
    return re.sub(r"\s+", " ", text).strip()


def _is_primitive(value: Any) -> bool:
    """True for JSON‑primitive values (including None)."""
    return isinstance(value, (str, int, float, bool)) or value is None


def _is_primitive_list(value: Any) -> bool:
    """True if value is a list whose every element is a primitive."""
    if not isinstance(value, list):
        return False
    return all(_is_primitive(v) for v in value)


# --------------------------------------------------------------------------- #
# Tool transformation
# --------------------------------------------------------------------------- #
def transform_tools(tools: List[Dict]) -> List[Dict]:
    """
    Return a new list of tool specifications that is schema‑identical to the
    input but with all free‑form description strings normalised (whitespace
    reduced).  This strips no structural information, satisfying the strict
    contract that the schema (names, types, required fields, enums, etc.) stays
    exactly the same.
    """
    transformed: List[Dict] = []

    for tool in tools:
        # Deep‑copy via serialization to avoid mutating the caller's objects.
        tool_copy: Dict = json.loads(json.dumps(tool))

        # ---- function description -------------------------------------------------
        func = tool_copy.get("function", {})
        if "description" in func and isinstance(func["description"], str):
            func["description"] = _compact_whitespace(func["description"])

        # ---- parameter property descriptions ---------------------------------------
        parameters = func.get("parameters", {})
        if isinstance(parameters, dict):
            properties = parameters.get("properties", {})
            for prop in properties.values():
                if isinstance(prop, dict) and "description" in prop:
                    prop["description"] = _compact_whitespace(prop["description"])

        # ---- response description -------------------------------------------------
        response = func.get("response", {})
        if isinstance(response, dict):
            # response may contain nested 'properties' similar to parameters
            resp_props = response.get("properties", {})
            for resp_prop in resp_props.values():
                if isinstance(resp_prop, dict) and "description" in resp_prop:
                    resp_prop["description"] = _compact_whitespace(resp_prop["description"])

        transformed.append(tool_copy)

    return transformed


# --------------------------------------------------------------------------- #
# Observation transformation
# --------------------------------------------------------------------------- #
def transform_observation(result: str, tool_name: str) -> str:  # noqa: D401
    """
    Normalise a tool's raw JSON result.

    1. Parse the JSON (fallback to the raw string if parsing fails).
    2. If an ``error`` field is present, return only that field.
    3. Keep keys whose values are JSON‑primitives or lists of primitives.
       All other (nested) structures are dropped as they are usually noisy
       auxiliary data that the model does not need for the next turn.
    4. Return the compact JSON string (no extra whitespace).

    The function guarantees a non‑empty string for any non‑empty input.
    """
    # ------------------------------------------------------------------- #
    # 1. Parse the incoming result.
    # ------------------------------------------------------------------- #
    try:
        obj: Any = json.loads(result) if isinstance(result, str) else result
    except Exception:
        # Not JSON – return the trimmed original string.
        return result.strip() or ""

    # ------------------------------------------------------------------- #
    # 2. Surface explicit errors.
    # ------------------------------------------------------------------- #
    if isinstance(obj, dict) and "error" in obj:
        # Preserve only the error message.
        return json.dumps({"error": obj["error"]}, separators=(",", ":"))

    # ------------------------------------------------------------------- #
    # 3. Filter to primitive values or primitive lists.
    # ------------------------------------------------------------------- #
    if isinstance(obj, dict):
        filtered: Dict[str, Any] = {}
        for key, value in obj.items():
            if _is_primitive(value) or _is_primitive_list(value):
                filtered[key] = value
        # If filtering removed everything (unlikely), fall back to the original.
        if not filtered:
            filtered = obj
        normalized = json.dumps(filtered, separators=(",", ":"))
    else:
        # For non‑dict results (e.g., a plain string or number) just dump them.
        normalized = json.dumps(obj, separators=(",", ":"))

    return normalized

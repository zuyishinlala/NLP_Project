"""BFCL representation helpers.

The functions below normalise tool specifications and wrap tool results
in a deterministic JSON envelope. They respect the strict contract:
* the list length and each tool's name are unchanged;
* every tool keeps the outer ``type == "function"`` wrapper;
* parameters, required fields, property keys, types and enum values are
  preserved; only whitespace in free‑form description strings is collapsed.
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, List, Dict


def _compact_text(text: str) -> str:
    """Collapse any whitespace sequence to a single space and strip ends."""
    return " ".join(text.split())


def transform_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Return a deterministic, noise‑reduced version of the supplied BFCL tool
    specifications while keeping the exact schema required by the evaluator.

    Changes performed:
    * Preserve ``type == "function"`` and the original tool name.
    * Collapse whitespace in ``function.description`` and in each property
      description.
    * Sort the ``required`` list and the ``properties`` dictionary alphabetically.
    * Leave all other fields (enum, unit, default, response, etc.) untouched.
    """
    transformed: List[Dict[str, Any]] = []

    for tool in tools:
        # Deep‑copy to avoid mutating the caller's data.
        t = deepcopy(tool)

        # The outer structure must stay the same.
        # Ensure the mandatory keys exist; if they don't, we simply pass the tool through.
        if t.get("type") != "function" or "function" not in t:
            transformed.append(t)
            continue

        func = t["function"]

        # ---- description ----
        if isinstance(func.get("description"), str):
            func["description"] = _compact_text(func["description"])

        # ---- parameters ----
        params = func.get("parameters")
        if isinstance(params, dict):
            # Preserve the overall ``type`` (usually "object").
            # Sort the required list for determinism.
            if isinstance(params.get("required"), list):
                params["required"] = sorted(params["required"])

            # Sort properties alphabetically.
            props = params.get("properties")
            if isinstance(props, dict):
                sorted_props: Dict[str, Any] = {}
                for name in sorted(props.keys()):
                    prop_spec = deepcopy(props[name])

                    # Compact any description present on the property.
                    if isinstance(prop_spec.get("description"), str):
                        prop_spec["description"] = _compact_text(prop_spec["description"])

                    # Preserve enum, unit, default, etc. unchanged.
                    sorted_props[name] = prop_spec
                params["properties"] = sorted_props

        # Replace the (now normalised) function dict.
        t["function"] = func
        transformed.append(t)

    return transformed


def transform_observation(result: Any, tool_name: str) -> str:
    """
    Wrap a raw tool result in a JSON envelope that tells the model
    which tool produced it. The envelope is serialized to a compact,
    key‑sorted JSON string, guaranteeing a single, sortable, non‑empty
    ``str`` output.

    Example output:
    >>> transform_observation({"balance": 31500.0}, "get_account_info")
    '{"result":{"balance":31500.0},"tool":"get_account_info"}'
    """
    envelope = {"tool": tool_name, "result": result}
    # ``separators`` removes whitespace; ``sort_keys`` ensures deterministic order.
    return json.dumps(envelope, sort_keys=True, separators=(",", ":"))

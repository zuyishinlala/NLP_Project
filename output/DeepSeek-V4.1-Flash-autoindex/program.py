"""Scope-aware representation program for BFCL tools and observations.

Deterministic, stdlib-only transforms:

- ``transform_tools`` de-noises tool descriptions, prepends a compact scope
  tag (lookup vs. action), and appends a ``[requires: ...]`` clause listing
  the required parameters so the model can detect underdetermination.
- ``transform_observation`` normalizes every tool result into a canonical
  ``{"ok": bool, "data": ..., "error": str|None}`` envelope, extracts
  prerequisite hints from error prose, parses file-op sentence results into
  structured ``{source, destination}`` data, and hoists commonly compared
  identity fields (``id``, ``status``, etc.) to the top of ``data``.
"""

import json
import re
from collections import OrderedDict


# ---------------------------------------------------------------------------
# transform_tools
# ---------------------------------------------------------------------------

_BOILERPLATE_PATTERNS = [
    r"Note that the provided function is in Python 3 syntax\.?",
    r"Note that this function is in Python 3 syntax\.?",
    r"Note that the provided function is written in Python 3 syntax\.?",
    r"\(Python 3 syntax\)\.?",
]

_BOILERPLATE_RE = re.compile(
    r"\s*(" + "|".join(_BOILERPLATE_PATTERNS) + r")\s*",
    re.IGNORECASE,
)

_LOOKUP_VERBS = (
    "search", "get", "retrieve", "list", "fetch", "find", "lookup",
    "look up", "display", "read", "show", "query", "check", "view",
    "cat", "ls", "grep", "return",
)

_ACTION_VERBS = (
    "create", "add", "set", "update", "delete", "remove", "place",
    "execute", "start", "stop", "enable", "disable", "write", "move",
    "copy", "rename", "send", "submit", "book", "buy", "sell", "fill",
    "register", "insert", "append", "modify",
)

_LOOKUP_TAG = (
    "[scope: parameterized lookup — returns stored data or performs a "
    "specific query; it does not answer open-ended factual, aggregate, "
    "ranking, or general-knowledge questions unless all required "
    "arguments are supplied]"
)

_ACTION_TAG = (
    "[scope: action — mutates state or triggers a transaction; only call "
    "when the user explicitly requests this action with the required "
    "arguments]"
)


def _strip_boilerplate(text):
    if not isinstance(text, str):
        return ""
    cleaned = _BOILERPLATE_RE.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _classify(description, required):
    desc_lower = (description or "").lower()
    has_lookup = any(v in desc_lower for v in _LOOKUP_VERBS)
    has_action = any(v in desc_lower for v in _ACTION_VERBS)
    if has_action and not has_lookup:
        return _ACTION_TAG
    if has_lookup and not has_action:
        return _LOOKUP_TAG
    # Ambiguous: prefer action when required args exist, else lookup.
    if required:
        return _ACTION_TAG
    return _LOOKUP_TAG


def _required_clause(required):
    if not required:
        return ""
    req = [str(r) for r in required]
    return " [requires: " + ", ".join(req) + "]"


def _rewrite_description(desc, required):
    cleaned = _strip_boilerplate(desc)
    if not cleaned:
        cleaned = "Tool with no description provided."
    tag = _classify(cleaned, required)
    clause = _required_clause(required)
    return f"{tag} {cleaned}{clause}"


def _rewrite_param_description(desc, prop_type):
    if not isinstance(desc, str):
        desc = ""
    cleaned = re.sub(r"\s+", " ", desc).strip()
    if not cleaned:
        type_hint = f" ({prop_type})" if prop_type else ""
        return f"Parameter value{type_hint}."
    if prop_type and prop_type.lower() not in cleaned.lower():
        cleaned = f"{cleaned} ({prop_type})"
    return cleaned


def transform_tools(tools):
    out = []
    for tool in tools:
        if not isinstance(tool, dict):
            out.append(tool)
            continue
        new_tool = dict(tool)
        fn = new_tool.get("function")
        if not isinstance(fn, dict):
            out.append(new_tool)
            continue
        new_fn = dict(fn)

        params = new_fn.get("parameters")
        required = []
        if isinstance(params, dict):
            req_val = params.get("required")
            if isinstance(req_val, list):
                required = list(req_val)

        new_fn["description"] = _rewrite_description(
            fn.get("description", ""), required
        )

        if isinstance(params, dict):
            new_params = dict(params)
            props = new_params.get("properties")
            if isinstance(props, dict):
                new_props = OrderedDict()
                for pkey, pval in props.items():
                    if isinstance(pval, dict):
                        new_pv = dict(pval)
                        ptype = new_pv.get("type")
                        if isinstance(new_pv.get("description"), str):
                            new_pv["description"] = _rewrite_param_description(
                                new_pv["description"], ptype
                            )
                        new_props[pkey] = new_pv
                    else:
                        new_props[pkey] = pval
                new_params["properties"] = dict(new_props)
            new_fn["parameters"] = new_params

        resp = new_fn.get("response")
        if isinstance(resp, dict):
            new_resp = dict(resp)
            rprops = new_resp.get("properties")
            if isinstance(rprops, dict):
                new_rprops = {}
                for rkey, rval in rprops.items():
                    if isinstance(rval, dict):
                        new_rv = dict(rval)
                        if isinstance(new_rv.get("description"), str):
                            cleaned = re.sub(
                                r"\s+", " ", new_rv["description"]
                            ).strip()
                            new_rv["description"] = cleaned or "Response field."
                        new_rprops[rkey] = new_rv
                    else:
                        new_rprops[rkey] = rval
                new_resp["properties"] = new_rprops
            new_fn["response"] = new_resp

        new_tool["function"] = new_fn
        out.append(new_tool)

    return out


# ---------------------------------------------------------------------------
# transform_observation
# ---------------------------------------------------------------------------

_MAX_STR = 400

_QUOTED = r"['\"]([^'\"]+)['\"]"

_COPY_RE = re.compile(
    r"^\s*" + _QUOTED + r"\s+(?:has been\s+)?copied to\s+" + _QUOTED,
    re.IGNORECASE,
)
_MOVE_RE = re.compile(
    r"^\s*" + _QUOTED + r"\s+(?:has been\s+)?moved to\s+" + _QUOTED,
    re.IGNORECASE,
)
_RENAME_RE = re.compile(
    r"^\s*" + _QUOTED + r"\s+(?:has been\s+)?renamed to\s+" + _QUOTED,
    re.IGNORECASE,
)

_HINT_RE = re.compile(
    r"([A-Z][^.!?]*?(?:must be|needs? to be|should be|is required to be|"
    r"has to be|please\s+\w+|lock|unlock|press|insert|provide)[^.!?]*[.!?])",
    re.IGNORECASE,
)

_HOIST_KEYS = (
    "id",
    "status",
    "current_working_directory",
    "cwd",
    "watchlist",
    "balance",
    "order_id",
    "destination",
    "source",
)


def _clip(value):
    if isinstance(value, str):
        if len(value) > _MAX_STR:
            return value[:_MAX_STR] + "..."
        return value
    if isinstance(value, list):
        return [_clip(v) for v in value]
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    return value


def _extract_hint(text):
    if not isinstance(text, str):
        return None
    match = _HINT_RE.search(text)
    if match:
        return match.group(1).strip()
    return text.strip()[:200] or None


def _parse_sentence_result(sentence):
    if not isinstance(sentence, str):
        return None
    for pattern, kind in (
        (_COPY_RE, "copy"),
        (_MOVE_RE, "move"),
        (_RENAME_RE, "rename"),
    ):
        m = pattern.match(sentence)
        if m:
            return OrderedDict(
                [
                    ("operation", kind),
                    ("source", m.group(1)),
                    ("destination", m.group(2)),
                ]
            )
    return None


def _hoist_fields(data):
    if not isinstance(data, dict):
        return data
    ordered = OrderedDict()
    for k in _HOIST_KEYS:
        if k in data:
            ordered[k] = data[k]
    for k, v in data.items():
        if k not in ordered:
            ordered[k] = v
    return ordered


def _build_envelope(data, ok=True, error=None, hint=None):
    env = OrderedDict()
    env["ok"] = ok
    env["data"] = _clip(data) if data is not None else None
    env["error"] = error
    if hint:
        env["hint"] = hint
    return json.dumps(env, ensure_ascii=False)


def transform_observation(result, tool_name):
    # Total handling: None / empty / primitive / list / dict / str.
    if result is None:
        return _build_envelope(
            None,
            ok=False,
            error="no result returned by tool",
        )

    if isinstance(result, str):
        stripped = result.strip()
        if not stripped:
            return _build_envelope(
                None, ok=False, error="empty result returned by tool"
            )
        # Try parsing as JSON first — many tools return serialized JSON.
        parsed = None
        if stripped[0] in "{[":
            try:
                parsed = json.loads(stripped)
            except (ValueError, TypeError):
                parsed = None
        if parsed is not None:
            return transform_observation(parsed, tool_name)
        # Sentence-style file-op detection.
        file_data = _parse_sentence_result(stripped)
        if file_data is not None:
            return _build_envelope(file_data, ok=True)
        # Treat as freeform error if it mentions error-like keywords.
        low = stripped.lower()
        is_err = any(
            kw in low
            for kw in ("error", "fail", "cannot", "unable", "not allowed",
                       "denied", "invalid", "missing")
        )
        if is_err:
            hint = _extract_hint(stripped)
            return _build_envelope(
                None, ok=False, error=stripped, hint=hint
            )
        return _build_envelope(stripped, ok=True)

    if isinstance(result, list):
        # A list of results — pass through as data.
        return _build_envelope(result, ok=True)

    if isinstance(result, dict):
        # Error payload.
        if "error" in result and result.get("error") is not None:
            err_val = result.get("error")
            err_text = (
                err_val if isinstance(err_val, str)
                else json.dumps(err_val, ensure_ascii=False)
            )
            hint = _extract_hint(err_text)
            # Preserve any other data fields alongside the error.
            data = None
            extras = {k: v for k, v in result.items() if k != "error"}
            if extras:
                data = _hoist_fields(extras)
            return _build_envelope(
                data, ok=False, error=err_text, hint=hint
            )

        # Unwrap single-key "result" payload when it's a sentence.
        if len(result) == 1 and "result" in result:
            inner = result["result"]
            if isinstance(inner, str):
                file_data = _parse_sentence_result(inner.strip())
                if file_data is not None:
                    return _build_envelope(file_data, ok=True)
            return _build_envelope(inner, ok=True)

        # General dict result: hoist identity fields.
        hoisted = _hoist_fields(result)
        # If there's a nested "result" sentence alongside other keys, still
        # keep it as-is — hoisting is orthogonal.
        return _build_envelope(hoisted, ok=True)

    # Fallback: any other primitive type.
    return _build_envelope(result, ok=True)

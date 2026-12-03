"""Improved representation program for BFCL tool calling.

transform_tools:
  - Strips duplicated boilerplate sentences from tool descriptions
    (e.g. the "Note that the provided function is in Python 3 syntax."
    trailer and the shared category prefix before "Tool description:").
  - Surfaces parameter constraints (required/optional, types, enums,
    defaults) inline in the description, derived only from the schema.
  - Appends generic scope cues: do not call for general-knowledge /
    factual questions, do not guess or invent parameter values, and
    pass user-quoted text through verbatim for free-text parameters.
  The schema itself (names, types, required set, properties keys,
  items types, enum values) is left byte-for-byte intact.

transform_observation:
  - Parses JSON tool results and renders them deterministically
    (sorted keys, one field per line) with state-critical fields
    (IDs, status, paths, directories, balances, ...) surfaced first
    under a "Key fields" header, so later turns can find them easily.
  - Condenses exact duplicate payloads (same tool, same JSON) into a
    compact one-line form plus a repeat marker, trimming token bloat
    in long multi-turn rollouts while preserving all values.
  - Non-JSON results are passed through unchanged.
"""

import copy
import json
import re

# --------------------------------------------------------------------------
# transform_tools
# --------------------------------------------------------------------------

_TOOL_DESC_MARKER = "Tool description:"

_BOILER_PATTERNS = (
    re.compile(r"\s*Note that the provided function is in Python 3 syntax\.?",
               re.IGNORECASE),
    re.compile(r"\s*The provided function is in Python 3 syntax\.?",
               re.IGNORECASE),
)

_SCOPE_MARKER = "Scope: only call this function"
_SCOPE_GUIDANCE = (
    "Scope: only call this function when the user's request explicitly requires "
    "this specific capability. Do NOT call it to answer general-knowledge or "
    "factual questions, and do NOT call it if any required parameter value would "
    "have to be guessed or invented; respond in plain text instead."
)

_VERBATIM_MARKER = "Verbatim: when the user quotes exact text"
_VERBATIM_GUIDANCE = (
    "Verbatim: when the user quotes exact text for a free-text parameter, pass "
    "that text through unchanged, with no additions, omissions, or reformatting."
)

_PARAM_MARKER = "Parameters:"

_FREE_TEXT_RE = re.compile(
    r"\b(message|content|body|text|query|prompt|note|comment|sentence|wording|"
    r"email|letter|reply|answer|summary|caption|description)\b",
    re.IGNORECASE,
)


def _clean_description(desc):
    """Remove boilerplate and normalize whitespace; keep semantic content."""
    if not desc:
        return ""
    text = desc.strip()
    # Drop the shared category prefix that precedes the tool-specific text.
    if _TOOL_DESC_MARKER in text:
        text = text.split(_TOOL_DESC_MARKER)[-1].strip()
    for pattern in _BOILER_PATTERNS:
        text = pattern.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _ptype(prop):
    """Human-readable type string derived from the schema (read-only)."""
    if not isinstance(prop, dict):
        return ""
    t = prop.get("type", "")
    if t == "array":
        items = prop.get("items") or {}
        it = items.get("type", "")
        return "array of %s" % it if it else "array"
    return str(t)


def _param_lines(params):
    """Deterministic per-parameter constraint summary from the schema."""
    if not isinstance(params, dict):
        return []
    props = params.get("properties") or {}
    if not props:
        return []
    required = params.get("required") or []
    lines = []
    for name in sorted(props.keys()):
        prop = props.get(name) or {}
        bits = []
        if name in required:
            bits.append("REQUIRED")
        else:
            bits.append("optional")
        t = _ptype(prop)
        if t:
            bits.append("type: %s" % t)
        enum = prop.get("enum")
        if isinstance(enum, list):
            bits.append("must be one of: %s" %
                        ", ".join(json.dumps(v) for v in enum))
        if "default" in prop:
            bits.append("default: %s" % json.dumps(prop["default"]))
        lines.append("- %s (%s)" % (name, "; ".join(bits)))
    return lines


def _is_free_text_param(name, prop):
    """True for unconstrained string params that carry user-supplied text."""
    if not isinstance(prop, dict):
        return False
    if prop.get("type") != "string":
        return False
    if "enum" in prop:
        return False
    if _FREE_TEXT_RE.search(name or ""):
        return True
    return bool(_FREE_TEXT_RE.search(prop.get("description") or ""))


def transform_tools(tools):
    """Clean descriptions and add generic scope/verbatim guidance.

    Structural schema fields are copied untouched; only description
    strings are rewritten.
    """
    out = []
    for tool in tools:
        if not isinstance(tool, dict):
            out.append(tool)
            continue
        new_tool = copy.deepcopy(tool)
        func = new_tool.get("function")
        if not isinstance(func, dict):
            out.append(new_tool)
            continue

        # --- main description -------------------------------------------------
        desc = _clean_description(func.get("description", "") or "")
        if _PARAM_MARKER not in desc:
            lines = _param_lines(func.get("parameters") or {})
            if lines:
                desc = (desc + "\n" if desc else "") + _PARAM_MARKER + "\n" + \
                    "\n".join(lines)
        if _SCOPE_MARKER not in desc:
            desc = (desc + "\n" if desc else "") + _SCOPE_GUIDANCE
        func["description"] = desc

        # --- per-parameter verbatim guidance ----------------------------------
        params = func.get("parameters")
        props = params.get("properties") if isinstance(params, dict) else None
        if isinstance(props, dict):
            for pname, prop in props.items():
                if _is_free_text_param(pname, prop):
                    pdesc = (prop.get("description") or "").strip()
                    if _VERBATIM_MARKER not in pdesc:
                        if pdesc:
                            pdesc = pdesc + " "
                        prop["description"] = pdesc + _VERBATIM_GUIDANCE
        # Also surface the verbatim rule globally when relevant.
        has_free_text = any(_is_free_text_param(n, p) for n, p in props.items()) \
            if isinstance(props, dict) else False
        if has_free_text and _VERBATIM_MARKER not in func["description"]:
            func["description"] = func["description"] + "\n" + _VERBATIM_GUIDANCE

        out.append(new_tool)
    return out


# --------------------------------------------------------------------------
# transform_observation
# --------------------------------------------------------------------------

# Tokens that mark state-critical fields the model must carry across turns.
_KEY_TOKENS = frozenset((
    "id", "ids", "uuid", "guid", "identifier", "identifiers",
    "status", "state",
    "path", "paths", "directory", "directories", "dir", "dirs",
    "cwd", "pwd", "working", "current",
    "filename", "filenames", "file", "files",
    "success", "error", "errors", "code",
    "balance", "amount", "price", "total", "currency",
    "symbol", "ticker", "quantity", "count", "size",
    "name", "created", "updated", "timestamp", "date",
    "order", "transaction", "account", "user", "message",
))

_SEEN_PAYLOADS = {}  # tool_name -> set of canonical payload strings


def _is_key_field(key):
    tokens = re.split(r"[^a-z0-9]+", str(key).lower())
    return any(t in _KEY_TOKENS for t in tokens)


def _order_fields(obj):
    """Recursively order dicts: key fields first, then the rest, sorted."""
    if isinstance(obj, dict):
        keys = list(obj.keys())
        key_fields = [k for k in keys if _is_key_field(k)]
        other = sorted(k for k in keys if not _is_key_field(k))
        result = {}
        for k in key_fields + other:
            result[k] = _order_fields(obj[k])
        return result
    if isinstance(obj, list):
        return [_order_fields(item) for item in obj]
    return obj


def _canonical(obj):
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, default=str)
    except Exception:
        return None


def transform_observation(result, tool_name):
    """Render observations as prioritized, deterministic JSON."""
    if not isinstance(result, str):
        result = str(result)
    if not result.strip():
        return result

    try:
        parsed = json.loads(result)
    except Exception:
        # Not JSON: pass through unchanged (values fully preserved).
        return result

    if isinstance(parsed, str):
        # A plain JSON-encoded string; original form is already optimal.
        return result

    canon = _canonical(parsed)
    if canon is None:
        return result

    seen = _SEEN_PAYLOADS.setdefault(tool_name, set())
    if canon in seen:
        # Exact repeat of an earlier payload from the same tool: emit a
        # compact one-line form (all values preserved) plus a repeat marker.
        compact = json.dumps(_order_fields(parsed), sort_keys=True,
                             separators=(", ", ": "), ensure_ascii=False,
                             default=str)
        return ("[Result from %s — identical to an earlier result from this "
                "tool; values unchanged]\n%s" % (tool_name, compact))
    seen.add(canon)

    try:
        ordered = _order_fields(parsed)
        body = json.dumps(ordered, indent=2, sort_keys=False,
                          ensure_ascii=False, default=str)
    except Exception:
        return result

    header = "[Result from %s]" % tool_name
    return header + "\n" + body

"""Improved representation program for BFCL tool calling.

Deterministic, task-agnostic transformations:

transform_tools:
  - Strips the boilerplate "Note that the provided function is in Python 3
    syntax." sentence from every tool description.
  - Appends a short generic scope guard that discourages (a) calling tools
    for general questions answerable without them and (b) fabricating
    required parameter values, and reminds the model that some environments
    carry persistent state across calls.

transform_observation:
  - Returns an explicit success acknowledgment for empty/None results so
    the model does not stall or redundantly re-call.
  - Flags error-bearing results with an unmistakable "ERROR:" prefix while
    preserving the original message verbatim.
  - Pretty-prints JSON results so state fields (e.g., working directory,
    listings) are visually salient, and surfaces state-change keys on a
    prominent first line.
  - Never alters returned values/IDs; only formatting and short preambles
    are added.
"""

import copy
import json
import re

# ---------------------------------------------------------------------------
# transform_tools helpers
# ---------------------------------------------------------------------------

_NOTE_RE = re.compile(
    r"\s*Note\s+that\s+the\s+provided\s+function\s+is\s+in\s+Python\s*3\s*syntax\.?",
    re.IGNORECASE,
)

_SCOPE_SUFFIX = (
    " Call this function only when the user's request requires this specific "
    "operation and every required parameter value is explicitly stated or "
    "unambiguously implied by the request; never fabricate required values. "
    "If the request is a general question answerable without this function, "
    "reply in text without calling any function. Note that some environments "
    "keep persistent state (such as a current working directory) across "
    "calls; if a call changes such state, account for it in later calls."
)


def _clean_text(text):
    """Collapse whitespace and strip the Python-3-syntax boilerplate note."""
    if not isinstance(text, str):
        return text
    cleaned = _NOTE_RE.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _transform_tool(tool):
    """Return a copy of one tool with cleaned/augmented descriptions.

    The structural contract (names, types, required sets, property keys,
    enum values, ...) is untouched; only description strings are edited.
    """
    new_tool = copy.deepcopy(tool)
    func = new_tool.get("function")
    if not isinstance(func, dict):
        return new_tool

    desc = func.get("description")
    if isinstance(desc, str):
        cleaned = _clean_text(desc)
        func["description"] = (cleaned + _SCOPE_SUFFIX) if cleaned else _SCOPE_SUFFIX.strip()

    params = func.get("parameters")
    if isinstance(params, dict):
        props = params.get("properties")
        if isinstance(props, dict):
            for prop in props.values():
                if isinstance(prop, dict):
                    pdesc = prop.get("description")
                    if isinstance(pdesc, str):
                        prop["description"] = _clean_text(pdesc)

    response = func.get("response")
    if isinstance(response, dict):
        rprops = response.get("properties")
        if isinstance(rprops, dict):
            for prop in rprops.values():
                if isinstance(prop, dict):
                    rdesc = prop.get("description")
                    if isinstance(rdesc, str):
                        prop["description"] = _clean_text(rdesc)

    return new_tool


def transform_tools(tools):
    """Clean descriptions and append a generic scope guard to each tool.

    Returns a list of the same length with identical tool names and
    parameter schemas; only description strings are rewritten.
    """
    if not isinstance(tools, list):
        return tools
    return [_transform_tool(t) for t in tools]


# ---------------------------------------------------------------------------
# transform_observation helpers
# ---------------------------------------------------------------------------

_STATE_KEYS = {
    "current_working_directory",
    "current_directory",
    "working_directory",
    "cwd",
    "current_path",
    "new_directory",
    "directory",
    "current_folder",
}

_ERROR_LEAD_RE = re.compile(r"^\s*(error|exception|traceback)\b", re.IGNORECASE)


def _is_error_key(key):
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return lowered == "error" or "error" in lowered


def _find_state_key(obj):
    if not isinstance(obj, dict):
        return None
    for key in obj:
        if isinstance(key, str) and key.lower() in _STATE_KEYS:
            return key
    # Fallback: compound keys such as "current_working_directory" variants.
    for key in obj:
        if isinstance(key, str) and "working_directory" in key.lower():
            return key
    return None


def _dumps(obj):
    """Pretty-print a parsed JSON object deterministically."""
    try:
        return json.dumps(obj, indent=2, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(obj)


def transform_observation(result, tool_name):
    """Normalize an observation string without altering its content values.

    - None / empty -> explicit success acknowledgment.
    - Error-bearing results -> 'ERROR:' flagged, message preserved verbatim.
    - JSON results -> pretty-printed; state-change keys surfaced first.
    - Non-JSON text -> whitespace-normalized and returned as-is.
    """
    if result is None:
        return "[Success] {} completed with no output.".format(tool_name or "the call")

    if not isinstance(result, str):
        # Defensive: coerce to a string representation without losing content.
        try:
            result = json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError):
            result = str(result)

    text = result.strip()
    if not text:
        return "[Success] {} completed with no output.".format(tool_name or "the call")

    # Try to parse as JSON for structured normalization.
    parsed = None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        parsed = None

    if isinstance(parsed, dict):
        # Flag errors unmistakably while preserving the payload.
        if any(_is_error_key(k) for k in parsed):
            return "ERROR: " + _dumps(parsed)

        # Surface persistent-state keys prominently (e.g., after cd/mkdir).
        state_key = _find_state_key(parsed)
        if state_key is not None:
            head = "Current state: {} = {}".format(state_key, _dumps(parsed[state_key]))
            rest = {k: v for k, v in parsed.items() if k != state_key}
            if rest:
                return head + "\n" + _dumps(rest)
            return head

        return _dumps(parsed)

    if isinstance(parsed, list):
        return _dumps(parsed)

    # Plain text: keep verbatim (after whitespace normalization), but flag
    # obvious error messages.
    if _ERROR_LEAD_RE.match(text):
        return "ERROR: " + text

    return text

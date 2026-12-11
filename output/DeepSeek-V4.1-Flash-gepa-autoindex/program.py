"""Representation program: schema scope annotation + observation structuring."""

import json
import re

_BOILERPLATE = re.compile(
    r"\s*Note that the provided function is in Python 3 syntax\.", re.IGNORECASE
)

_MUTATOR_VERBS = (
    "start", "stop", "press", "release", "lock", "unlock",
    "fill", "drain", "book", "cancel", "post", "create", "delete",
    "open", "close", "turn", "set", "enable", "disable", "run",
)

_REVERSE_PAIRS = (
    ("press", "release"), ("release", "press"),
    ("lock", "unlock"), ("unlock", "lock"),
    ("start", "stop"), ("stop", "start"),
    ("book", "cancel"), ("cancel", "book"),
    ("fill", "drain"), ("drain", "fill"),
    ("open", "close"), ("close", "open"),
    ("enable", "disable"), ("disable", "enable"),
    ("add", "remove"), ("remove", "add"),
)

_ERROR_KEYS = ("error", "Error", "ERROR", "err", "message")


def _strip_boilerplate(text):
    if not isinstance(text, str):
        return text
    return _BOILERPLATE.sub("", text).strip()


def _first_clause(text):
    if not isinstance(text, str):
        return ""
    text = text.strip()
    if not text:
        return ""
    # Cut at first sentence-ending punctuation or newline
    m = re.split(r"(?<=[.!?])\s|\n", text, maxsplit=1)
    return m[0].strip() if m else text


def _infer_return_hint(desc):
    if not isinstance(desc, str):
        return None
    d = desc.lower()
    hints = []
    if "distance" in d:
        hints.append("distance")
    if "duration" in d or "time" in d or "how long" in d:
        hints.append("time/duration")
    if "price" in d or "cost" in d or "fare" in d:
        hints.append("price/cost")
    if "weather" in d or "temperature" in d or "forecast" in d:
        hints.append("weather information")
    if "content" in d or "contents" in d:
        hints.append("file content")
    if "list" in d or "enumerate" in d:
        hints.append("listing")
    if "status" in d:
        hints.append("status")
    if "info" in d:
        hints.append("information")
    if "convert" in d or "conversion" in d:
        hints.append("converted value")
    if not hints:
        return None
    # dedupe preserve order
    seen = set()
    out = []
    for h in hints:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return ", ".join(out)


def _enum_params(properties):
    out = []
    if not isinstance(properties, dict):
        return out
    for pname, pschema in properties.items():
        if isinstance(pschema, dict) and isinstance(pschema.get("enum"), list):
            vals = pschema["enum"]
            if vals:
                out.append((pname, vals))
    return out


def _param_with_default(properties):
    out = []
    if not isinstance(properties, dict):
        return out
    for pname, pschema in properties.items():
        if isinstance(pschema, dict) and "default" in pschema:
            out.append((pname, pschema["default"]))
    return out


def _annotate_tool(tool):
    if not isinstance(tool, dict):
        return tool
    fn = tool.get("function")
    if not isinstance(fn, dict):
        return tool

    desc = _strip_boilerplate(fn.get("description", ""))
    first = _first_clause(desc)

    params = fn.get("parameters", {}) or {}
    props = params.get("properties", {}) or {}
    required = params.get("required", []) or []

    lines = []
    if first:
        lines.append(first if first.endswith(".") else first + ".")

    ret_hint = _infer_return_hint(desc)
    if ret_hint:
        lines.append("Returns: " + ret_hint + ".")

    # Negative scope
    if required:
        req_str = ", ".join(str(r) for r in required)
        lines.append(
            "Does NOT: return or answer anything not directly derivable from the "
            "required parameters (" + req_str + ")."
        )

    # Enum strictness
    for pname, vals in _enum_params(props):
        try:
            vstr = ", ".join(json.dumps(v) for v in vals)
        except Exception:
            vstr = ", ".join(str(v) for v in vals)
        lines.append("Strict allowed values for '" + str(pname) + "': " + vstr + ".")

    # Defaults
    for pname, dflt in _param_with_default(props):
        try:
            dstr = json.dumps(dflt)
        except Exception:
            dstr = str(dflt)
        lines.append(
            "Default for '" + str(pname) + "' is " + dstr +
            " when omitted; do NOT invent alternate values."
        )

    # Narrow-input scoping
    narrow = False
    if len(required) <= 2 and required:
        narrow = True
    lines.append(
        "Only call when the user's request matches this tool's exact input type "
        "and returned attribute; if the request asks for a different attribute "
        "(e.g., duration, method, plural/class of the named entity, or unrelated "
        "topic), do not call this tool — reply in text instead."
    )

    new_desc = desc
    if lines:
        new_desc = (desc + "\n\n" + "\n".join(lines)) if desc else "\n".join(lines)
    fn["description"] = new_desc

    # Clean parameter descriptions (strip boilerplate in each)
    if isinstance(props, dict):
        for pname, pschema in props.items():
            if isinstance(pschema, dict) and isinstance(pschema.get("description"), str):
                cleaned = _strip_boilerplate(pschema["description"])
                if cleaned != pschema["description"]:
                    pschema["description"] = cleaned

    return tool


def transform_tools(tools):
    if not isinstance(tools, list):
        return tools
    out = []
    for t in tools:
        try:
            out.append(_annotate_tool(t))
        except Exception:
            out.append(t)
    return out


# ---------------------------------------------------------------------------
# Observation transformation
# ---------------------------------------------------------------------------

_ERR_STARTER = re.compile(
    r"^(error|err|failed|failure|cannot|could not|unable to|invalid|denied|"
    r"not allowed|not permitted|must |you must|please )",
    re.IGNORECASE,
)


def _try_parse_json(text):
    if not isinstance(text, str):
        return None
    s = text.strip()
    if not s:
        return None
    if not (s.startswith("{") or s.startswith("[")):
        return None
    try:
        return json.loads(s)
    except Exception:
        return None


def _extract_error_string(obj):
    if isinstance(obj, dict):
        for k in _ERROR_KEYS:
            if k in obj and isinstance(obj[k], str) and obj[k].strip():
                return obj[k]
        # any string value starting with error-ish
        for v in obj.values():
            if isinstance(v, str) and _ERR_STARTER.match(v.strip()):
                return v
    elif isinstance(obj, str):
        if _ERR_STARTER.match(obj.strip()):
            return obj
    return None


_PREREQ_PATTERNS = [
    re.compile(r"must\s+([a-zA-Z0-9 _\-/]+?)\s+before", re.IGNORECASE),
    re.compile(r"(?:needs?\s+to\s+be|must\s+be)\s+([a-zA-Z0-9 _\-/]+)", re.IGNORECASE),
    re.compile(r"(?:requires?|required)\s+([a-zA-Z0-9 _\-/]+)", re.IGNORECASE),
    re.compile(r"(?:please\s+)?([a-zA-Z0-9 _\-/]+?)\s+first", re.IGNORECASE),
]


def _extract_prerequisites(err):
    prereq = []
    if not isinstance(err, str):
        return prereq
    for pat in _PREREQ_PATTERNS:
        for m in pat.finditer(err):
            frag = m.group(1).strip().strip(".,;:")
            if frag and len(frag) < 120 and frag.lower() not in ("it", "the", "a", "an"):
                if frag not in prereq:
                    prereq.append(frag)
    return prereq


_OFFENDER_PATTERN = re.compile(
    r"(unlocked|missing|absent|locked|empty|open|invalid|unknown|not\s+found)"
    r"[^:\n]*:\s*(.+)$",
    re.IGNORECASE,
)


def _extract_do_not(err):
    out = []
    if not isinstance(err, str):
        return out
    for m in _OFFENDER_PATTERN.finditer(err):
        state = m.group(1).lower()
        items = m.group(2).strip().strip(".")
        if not items:
            continue
        out.append("leaving/continuing with '" + state + "' state: " + items)
    return out


_CD_ERROR = re.compile(
    r"cd:\s*['\"]?([^'\":\n]+)['\"]?\s*:\s*no such file or directory",
    re.IGNORECASE,
)


def _build_error_observation(err_str, original):
    payload = {}
    if isinstance(original, dict):
        try:
            payload = json.loads(json.dumps(original))
        except Exception:
            payload = dict(original) if isinstance(original, dict) else {}
    if not isinstance(payload, dict):
        payload = {}
    payload["error"] = err_str
    prereq = _extract_prerequisites(err_str)
    if prereq:
        payload["prerequisite_actions_required"] = prereq
    payload["current_state_unchanged"] = True
    do_not = _extract_do_not(err_str)
    if do_not:
        payload["do_not"] = do_not
    payload["hint_retry"] = (
        "After satisfying the prerequisites above, retry the same tool call."
    )
    m = _CD_ERROR.search(err_str)
    if m:
        payload["note"] = (
            "target directory '" + m.group(1).strip() +
            "' may already be the current location or may not exist; verify "
            "with a status/listing call before retrying cd."
        )
    return json.dumps(payload)


def _state_summary_for(obj):
    """Compact summary of scalar/short fields from a successful dict observation."""
    if not isinstance(obj, dict):
        return None
    scalars = {}
    for k, v in obj.items():
        if isinstance(v, (str, int, float, bool)) or v is None:
            if isinstance(v, str) and len(v) > 200:
                continue
            scalars[k] = v
        elif isinstance(v, list) and len(v) <= 5 and all(
            isinstance(x, (str, int, float, bool)) for x in v
        ):
            scalars[k] = v
    return scalars if scalars else None


def _contains_reverse_call(reverse_name, text):
    if not isinstance(text, str) or not reverse_name:
        return False
    return re.search(r"\b" + re.escape(reverse_name) + r"\b", text) is not None


def _reverse_tool_name(tool_name, all_names=None):
    if not isinstance(tool_name, str):
        return None
    low = tool_name.lower()
    for a, b in _REVERSE_PAIRS:
        if low.startswith(a) and a in low[: len(a) + 2]:
            # Swap prefix; keep remainder + capitalization heuristic
            rest = tool_name[len(a):]
            cand = b + rest
            if isinstance(all_names, list):
                # try to match an existing tool name (any case)
                lowset = {n.lower(): n for n in all_names}
                if cand.lower() in lowset:
                    return lowset[cand.lower()]
                # also try b + rest with common casing
            return cand
    return None


def _post_condition_for(tool_name, all_names):
    if not isinstance(tool_name, str):
        return None
    low = tool_name.lower()
    for verb in _MUTATOR_VERBS:
        if low.startswith(verb):
            rev = _reverse_tool_name(tool_name, all_names)
            msg = (
                "State established by '" + tool_name + "' should persist. "
                "Do NOT call a reversal tool"
            )
            if rev:
                msg += " (e.g., '" + rev + "')"
            msg += " unless the user explicitly requests it."
            return msg
    return None


_SORT_KEYS = ("sorted_content", "sorted", "sorted_result", "sorted_text")


def _sort_clarification(obj, tool_name):
    if not isinstance(obj, dict):
        return None
    low = tool_name.lower() if isinstance(tool_name, str) else ""
    if "sort" not in low:
        return None
    for sk in _SORT_KEYS:
        if sk in obj:
            # Compare against any obvious input-ish sibling
            for ik in ("content", "text", "input", "original", "file_content"):
                if ik in obj and isinstance(obj[ik], str) and isinstance(obj[sk], str):
                    if obj[ik] == obj[sk]:
                        return (
                            "sorted_content equals the input; the input may have "
                            "fewer than 2 line breaks so line-sorting is a no-op. "
                            "Confirm with the user before treating this as sorted."
                        )
    return None


def transform_observation(result, tool_name):
    if result is None:
        return "" if result is None else str(result)
    if isinstance(result, str) and not result.strip():
        return result

    # Try parse JSON-ish
    parsed = _try_parse_json(result) if isinstance(result, str) else result

    # Error normalization
    err = _extract_error_string(parsed)
    if err is not None:
        try:
            return _build_error_observation(err, parsed if isinstance(parsed, dict) else {})
        except Exception:
            return result if isinstance(result, str) else json.dumps(parsed)

    # Successful observations: additive augmentation of dict payloads
    if isinstance(parsed, dict):
        augmented = json.loads(json.dumps(parsed))  # deep copy safely
        summary = _state_summary_for(parsed)
        if summary:
            augmented["_state_summary"] = summary
        post = _post_condition_for(tool_name, None)
        if post:
            # Suppress if a reverse-call already appears in original (defensive)
            rev = _reverse_tool_name(tool_name, None)
            if not (rev and _contains_reverse_call(rev, result if isinstance(result, str) else "")):
                augmented["post_condition_reminder"] = post
        clar = _sort_clarification(parsed, tool_name)
        if clar:
            augmented["_clarification"] = clar
        try:
            return json.dumps(augmented)
        except Exception:
            return result if isinstance(result, str) else json.dumps(parsed)

    if isinstance(parsed, list):
        # Non-dict success: keep as-is (stringified)
        try:
            return json.dumps(parsed)
        except Exception:
            return result if isinstance(result, str) else str(result)

    # Fallback: return original (stringified if needed)
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result)
    except Exception:
        return str(result)

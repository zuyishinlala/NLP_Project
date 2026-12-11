"""Representation program: boilerplate stripping, scope cues, tagged observations."""

import json
import re

_BOILERPLATE_PATTERNS = [
    r"Note that the provided function is in Python 3 syntax\.?",
    r"Note that the provided function is in Python 3 syntax",
    r"Note that the provided function is in Python 3 syntax\.",
    r"This tool belongs to the Gorilla file system\. It is a simple file system that allows users to perform basic file operations such as navigating directories, creating files and directories, reading and writing to files, etc\.?",
]

_BOILERPLATE_RE = re.compile("|".join(_BOILERPLATE_PATTERNS), re.IGNORECASE)


def _clean_text(text):
    if not isinstance(text, str):
        return text
    cleaned = _BOILERPLATE_RE.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _scope_cue(fn):
    params = fn.get("parameters", {}) or {}
    required = params.get("required", []) or []
    props = params.get("properties", {}) or {}

    lines = []

    # T2a: negative-scope cue
    lines.append(
        "Only call this function when the user's request is directly answerable by "
        "this function's exact parameters; if required parameters cannot be determined "
        "from the request, do not call it."
    )

    # T2b: required params + defaults/enums emphasis
    if required:
        lines.append(
            "Required parameters (must be supplied from the user's request; do not invent "
            "values for missing required fields): " + ", ".join(required) + "."
        )
    else:
        lines.append(
            "This function has no required parameters."
        )

    default_bits = []
    enum_bits = []
    for name, spec in props.items():
        if not isinstance(spec, dict):
            continue
        if "default" in spec:
            try:
                default_repr = json.dumps(spec["default"])
            except Exception:
                default_repr = str(spec["default"])
            default_bits.append(f"{name}={default_repr}")
        if isinstance(spec.get("enum"), list) and spec["enum"]:
            enum_bits.append(f"{name} in {spec['enum']}")

    if default_bits:
        lines.append(
            "Defaults (only used if the user does not specify; do not fabricate): "
            + ", ".join(default_bits) + "."
        )
    if enum_bits:
        lines.append("Allowed values: " + "; ".join(enum_bits) + ".")

    return " ".join(lines)


def _transform_function(fn):
    if not isinstance(fn, dict):
        return fn

    desc = fn.get("description", "")
    cleaned = _clean_text(desc)
    cue = _scope_cue(fn)
    if cleaned:
        new_desc = cleaned + " " + cue
    else:
        new_desc = cue
    fn["description"] = new_desc

    params = fn.get("parameters")
    if isinstance(params, dict):
        props = params.get("properties")
        if isinstance(props, dict):
            for _pname, pspec in props.items():
                if isinstance(pspec, dict) and isinstance(pspec.get("description"), str):
                    pspec["description"] = _clean_text(pspec["description"])

    resp = fn.get("response")
    if isinstance(resp, dict):
        rprops = resp.get("properties")
        if isinstance(rprops, dict):
            for _rname, rspec in rprops.items():
                if isinstance(rspec, dict) and isinstance(rspec.get("description"), str):
                    rspec["description"] = _clean_text(rspec["description"])

    return fn


def transform_tools(tools):
    out = []
    for tool in tools:
        if not isinstance(tool, dict):
            out.append(tool)
            continue
        fn = tool.get("function")
        if isinstance(fn, dict):
            _transform_function(fn)
        out.append(tool)
    return out


_ERROR_KEYS = ("error", "error_message", "exception", "traceback", "Error")


def transform_observation(result, tool_name):
    if result is None:
        return json.dumps(
            {
                "status": "empty",
                "note": "the operation produced no output; verify the tool used is correct and complete",
            }
        )

    if isinstance(result, str):
        stripped = result.strip()
        if stripped == "":
            return json.dumps(
                {
                    "status": "empty",
                    "note": "the operation produced no output; verify the tool used is correct and complete",
                }
            )
        # Try to parse a JSON payload to inspect for error keys / wrap in status
        try:
            parsed = json.loads(result)
        except Exception:
            return result
        if isinstance(parsed, dict):
            wrapped = _wrap_dict(parsed)
            return json.dumps(wrapped)
        if isinstance(parsed, list):
            return json.dumps({"status": "ok", "result": parsed})
        return result

    if isinstance(result, dict):
        return json.dumps(_wrap_dict(result))

    if isinstance(result, (list, tuple)):
        return json.dumps({"status": "ok", "result": list(result)})

    try:
        return json.dumps({"status": "ok", "result": result})
    except Exception:
        return str(result)


def _wrap_dict(d):
    has_error = any(k in d for k in _ERROR_KEYS)
    if has_error:
        out = {"status": "error"}
        for k, v in d.items():
            if k == "status":
                continue
            out[k] = v
        return out
    out = {"status": "ok"}
    for k, v in d.items():
        if k == "status":
            continue
        out[k] = v
    return out

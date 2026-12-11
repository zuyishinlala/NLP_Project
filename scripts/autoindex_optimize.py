"""Optimize executable BFCL input-representation programs via AutoIndex-style Diagnose -> Synthesize -> Select.

Instead of only tuning a system prompt, this searches over deterministic Python programs
defining `transform_tools(tools)` and `transform_observation(result, tool_name)` that
clean, compact, normalize, or clarify tool schemas and multi-turn tool outputs at zero
runtime LLM cost while preserving BFCL's schema invariants.

Layers onto GEPA prompt optimization via `--seed-prompt-from output/<model>/report.json`,
and supports cross-model transfer via `--eval-program output/<src>-autoindex/program.py`.

Every finished rollout and reflection reply is saved to <run folder>/checkpoint.jsonl; rerunning
the same command after a crash replays them and only calls ARC for unfinished work.

Run: .venv/bin/python -m scripts.autoindex_optimize --model GLM-5.3 --regression-penalty 0.5
Writes output/<model>-autoindex/{program.py,report.json,log.txt,checkpoint.jsonl}.
"""

import argparse
import ast
import builtins
import copy
import hashlib
import json
import random
import re
import threading
from pathlib import Path

import openai

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client, create_arc_client
from scripts.gepa_optimize import (
    CATEGORIES,
    SEED,
    BFCLSystemPromptAdapter,
    category_accuracy,
    format_history_summary,
    heuristic_score,
    load_examples,
    make_reflection_lm,
    start_run_log,
)

ALLOWED_IMPORTS = frozenset(
    {"re", "json", "copy", "math", "collections", "itertools", "string", "textwrap", "typing"}
)
BANNED_NAMES = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "breakpoint",
        "input",
        "type",
        "object",
        "super",
        "memoryview",
    }
)
SAMPLE_OBSERVATIONS = (
    ("startEngine", '{"error": "All doors must be locked and brake pedal pressed before starting engine."}'),
    ("ls", '{"current_directory_content": ["a.txt", "b.txt", "notes.md"]}'),
    ("get_stock_info", '{"price": 123.45, "percent_change": 0.5}'),
    ("unknown_tool", "Error during execution: invalid parameter value"),
    ("empty_tool", ""),
)
EDGE_CASE_TOOLS = (
    [{"type": "function", "function": {"name": "noop", "parameters": {"type": "object", "properties": {}}}}],
)


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Checkpoint:
    """Appends each finished rollout and reflection reply to a JSONL file, and replays them on restart.

    Same idea as OPRO's Checkpoint (scripts/opro_optimize.py on the evaluation branch), but rollouts are
    also keyed by program and keep their trace record, which the diagnosis step reads. With the seeded
    search, replayed results and replies lead to the same choices, so a rerun after a dropped connection
    continues where it stopped and only calls ARC for work that never finished.
    """

    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        self.rollouts, self.replies, self.used = {}, {}, {}
        if path.exists():
            text = path.read_text(encoding="utf-8")
            if text and not text.endswith("\n"):  # end a line cut off by a crash so the next record is not glued to it
                self._append_raw("\n")
            for line in text.splitlines():
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:  # a line cut off by a crash mid-write
                    continue
                if record["kind"] == "rollout":
                    self.rollouts[(record["prompt"], record["program"], record["id"])] = record
                else:
                    self.replies.setdefault(record["key"], []).append(record["reply"])

    def _append_raw(self, text):
        with self.lock, open(self.path, "a", encoding="utf-8") as file:
            file.write(text)

    def wrap_run_one(self, run_one):
        def cached(example, system_prompt, program=None):
            key = (_hash(system_prompt), _hash(program.code) if program is not None else "", example["entry"]["id"])
            saved = self.rollouts.get(key)
            if saved is None:
                # Errors (ARC timeouts, a crashing program) propagate and are not saved, so they are retried on resume.
                rollout = (run_one(example, system_prompt) if program is None
                           else run_one(example, system_prompt, program=program))
                saved = {"kind": "rollout", "prompt": key[0], "program": key[1], "id": key[2],
                         "category": rollout["category"], "score": rollout["score"], "record": rollout["record"]}
                self._append_raw(json.dumps(saved) + "\n")
                with self.lock:
                    self.rollouts[key] = saved
            return {k: saved[k] for k in ("id", "category", "score", "record")}
        return cached

    def wrap_lm(self, lm):
        def cached(prompt):
            key = _hash(prompt if isinstance(prompt, str) else json.dumps(prompt))
            saved = self.replies.setdefault(key, [])
            index = self.used.get(key, 0)
            if index < len(saved):
                reply = saved[index]
            else:
                reply = lm(prompt)  # an APIError here is not saved, so the call is retried on resume
                self._append_raw(json.dumps({"kind": "reply", "key": key, "reply": reply}) + "\n")
                saved.append(reply)
            self.used[key] = index + 1
            return reply
        return cached


class RepresentationProgramError(ValueError):
    """Raised when a candidate representation program fails validation or runtime checks."""
IDENTITY_PROGRAM = '''"""Identity representation program (unmodified BFCL tools and observations)."""


def transform_tools(tools):
    return tools


def transform_observation(result, tool_name):
    return result
'''

REPRESENTATION_DIAGNOSIS_PROMPT = """You are the Analysis Agent in an AutoIndex-style optimization loop for BFCL tool calling.

The model and system prompt are fixed. You can ONLY improve how tool schemas (`transform_tools`) and multi-turn tool outputs (`transform_observation`) are represented before the model sees them.

## Current Representation Program
```python
{current_code}
```

## Previous Rounds (including any rejected code errors)
{history_summary}

## Rollouts to Analyze (current failures + off-policy replays)
{rollouts_text}

Produce a concise, grounded diagnostic report (do NOT write code yet):
1. Identify 2-4 recurring representation bottlenecks visible in the failures:
   - Tool schema issues (e.g., noisy boilerplate diluting key behavior, unclear parameter constraints/defaults/units, missing negative scope cues causing false-positive calls on irrelevance).
   - Multi-turn observation issues (e.g., raw error JSON where prerequisites/missing arguments should be highlighted, noisy or repetitive JSON output obscuring key IDs/status fields).
2. Note any regressions or rejected-program errors from earlier rounds so the Code Agent avoids repeating them.
3. Propose 1-3 general, deterministic Python transformations for `transform_tools` and/or `transform_observation`.
Do NOT hardcode task-specific file names, people, IDs, or values."""

REPRESENTATION_SYNTHESIS_PROMPT = """You are the Code Agent in an AutoIndex-style optimization loop for BFCL tool calling.

Write an improved Python representation program implementing:
- `transform_tools(tools: list[dict]) -> list[dict]`
- `transform_observation(result: str, tool_name: str) -> str`

## Current Representation Program
```python
{current_code}
```

## Diagnostic Report from Analysis Agent
{diagnosis}

## Sample Compiled Tool Dict (input shape to `transform_tools`)
```json
{sample_tool}
```

## Strict Contract (violations are rejected automatically)
- Only pure stdlib imports allowed: {allowed_imports}. No I/O, network, `eval`, `exec`, or dunder access.
- `transform_tools` MUST return a list of the exact same length with the exact same tool names (`tool["function"]["name"]`), `type == "function"`, and for every tool the exact same `parameters.type`, `parameters.required` set, `parameters.properties` keys, property `type`s, array `items.type`, and `enum` values.
- You MAY rewrite/compact/clarify `function["description"]`, parameter `description` strings, `response` descriptions, or reorder tools.
- `transform_observation` MUST return a non-empty `str` (when input is non-empty) and preserve exact values/IDs returned by tools.
- Keep transformations general across unseen tasks; do not hardcode specific task answers or entity names.

Return ONLY the complete Python module inside a single ```python ... ``` code block."""


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and name == "__future__" and set(fromlist or ()) == {"annotations"}:
        return builtins.__import__(name, globals, locals, fromlist, level)
    if level != 0 or name.split(".")[0] not in ALLOWED_IMPORTS:
        raise ImportError(f"Import not allowed in representation program: {name!r}")
    return builtins.__import__(name, globals, locals, fromlist, level)


SAFE_BUILTINS = {
    "__import__": _safe_import,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "chr": chr,
    "dict": dict,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "ord": ord,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "Exception": Exception,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "AttributeError": AttributeError,
}


def validate_program_ast(code):
    """Reject syntax errors, disallowed imports, dangerous builtins, and dunder escapes."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("Program code is empty.")
    try:
        tree = ast.parse(code)
    except SyntaxError as error:
        raise ValueError(f"SyntaxError: {error}") from error

    defined = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_IMPORTS:
                    raise ValueError(f"Disallowed import: {alias.name!r}")
        elif isinstance(node, ast.ImportFrom):
            is_future_annotations = (
                node.level == 0
                and node.module == "__future__"
                and all(alias.name == "annotations" for alias in node.names)
            )
            if not is_future_annotations and (
                node.level != 0 or not node.module or node.module.split(".")[0] not in ALLOWED_IMPORTS
            ):
                raise ValueError(f"Disallowed from-import: {node.module!r}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError(f"Disallowed dunder attribute access: {node.attr!r}")
        elif isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            raise ValueError(f"Disallowed identifier: {node.id!r}")
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            defined.add(node.name)
    if not (defined & {"transform_tools", "transform_observation"}):
        raise ValueError("Program must define transform_tools and/or transform_observation.")


def validate_transformed_tools(original, transformed):
    """Ensure BFCL tool names, parameter keys, types, enums, and required lists stay intact."""
    if not isinstance(transformed, list) or len(transformed) != len(original):
        raise ValueError(
            f"transform_tools must return a list of length {len(original)}, got {type(transformed).__name__}."
        )
    orig_by_name = {t["function"]["name"]: t["function"] for t in original}
    new_by_name = {}
    for item in transformed:
        if not isinstance(item, dict) or item.get("type") != "function" or not isinstance(item.get("function"), dict):
            raise ValueError("Every transformed tool must be a dict with type='function' and a 'function' dict.")
        fn = item["function"]
        name = fn.get("name")
        if not isinstance(name, str) or name in new_by_name:
            raise ValueError(f"Invalid or duplicate tool name: {name!r}")
        new_by_name[name] = fn
    if set(new_by_name) != set(orig_by_name):
        raise ValueError("Tool name set changed.")

    for name, orig_fn in orig_by_name.items():
        new_fn = new_by_name[name]
        if "description" in new_fn and not isinstance(new_fn["description"], str):
            raise ValueError(f"Tool {name!r} description must be a str.")
        orig_params = orig_fn.get("parameters") or {}
        new_params = new_fn.get("parameters") or {}
        if not isinstance(new_params, dict):
            raise ValueError(f"Tool {name!r} parameters must be a dict.")
        if new_params.get("type") != orig_params.get("type"):
            raise ValueError(f"Tool {name!r} parameters.type changed.")
        if set(new_params.get("required") or []) != set(orig_params.get("required") or []):
            raise ValueError(f"Tool {name!r} required parameter set changed.")
        orig_props = orig_params.get("properties") or {}
        new_props = new_params.get("properties") or {}
        if not isinstance(new_props, dict) or set(new_props) != set(orig_props):
            raise ValueError(f"Tool {name!r} parameter keys changed.")
        for key, orig_prop in orig_props.items():
            new_prop = new_props[key]
            if not isinstance(new_prop, dict):
                raise ValueError(f"Tool {name!r} parameter {key!r} must be a dict.")
            if new_prop.get("type") != orig_prop.get("type"):
                raise ValueError(f"Tool {name!r} parameter {key!r} type changed.")
            if "enum" in orig_prop and new_prop.get("enum") != orig_prop["enum"]:
                raise ValueError(f"Tool {name!r} parameter {key!r} enum changed.")
            if isinstance(orig_prop.get("items"), dict):
                if not isinstance(new_prop.get("items"), dict) or (
                    new_prop["items"].get("type") != orig_prop["items"].get("type")
                ):
                    raise ValueError(f"Tool {name!r} parameter {key!r} items.type changed.")
            if "description" in new_prop and not isinstance(new_prop["description"], str):
                raise ValueError(f"Tool {name!r} parameter {key!r} description must be a str.")


class RepresentationProgram:
    """Validated, executable tool-schema and observation transformation program."""

    def __init__(self, code, transform_tools_fn=None, transform_observation_fn=None):
        self.code = code
        self._transform_tools = transform_tools_fn or (lambda tools: tools)
        self._transform_observation = transform_observation_fn or (lambda result, tool_name="": result)

    def apply_tools(self, tools):
        try:
            transformed = self._transform_tools(copy.deepcopy(tools))
            validate_transformed_tools(tools, transformed)
            return transformed
        except Exception as error:
            raise RepresentationProgramError(f"transform_tools failed: {error}") from error

    def apply_observation(self, result, tool_name=""):
        text = result if isinstance(result, str) else json.dumps(result, default=str)
        try:
            out = self._transform_observation(text, tool_name)
            if not isinstance(out, str):
                raise ValueError(f"transform_observation must return str, got {type(out).__name__}.")
            if text.strip() and not out.strip():
                raise ValueError("transform_observation returned empty text for non-empty input.")
            if len(out) > max(len(text) * 4, 20000):
                raise ValueError(f"transform_observation expanded output excessively ({len(out)} chars).")
            return out
        except Exception as error:
            raise RepresentationProgramError(f"transform_observation failed: {error}") from error


def compile_program(code):
    """Validate and compile a representation program in a restricted namespace."""
    validate_program_ast(code)
    # shortcut: in-process AST + restricted-builtins sandbox; run candidate code in a resource-limited subprocess if untrusted external code is ever evaluated.
    namespace = {"__builtins__": dict(SAFE_BUILTINS)}
    try:
        exec(compile(code, "<representation_program>", "exec"), namespace)
    except Exception as error:
        raise RepresentationProgramError(f"Program execution failed at import time: {error}") from error
    tools_fn = namespace.get("transform_tools")
    obs_fn = namespace.get("transform_observation")
    if tools_fn is not None and not callable(tools_fn):
        raise RepresentationProgramError("transform_tools is not callable.")
    if obs_fn is not None and not callable(obs_fn):
        raise RepresentationProgramError("transform_observation is not callable.")
    return RepresentationProgram(code, tools_fn, obs_fn)


def compile_tool_batches(examples):
    """Compile BFCL OpenAI tool dicts for each example without invoking any LLM."""
    from bfcl_eval.constants.enums import ModelStyle
    from bfcl_eval.model_handler.api_inference.openai_completion import OpenAICompletionsHandler

    # Use _compile_tools directly without instantiating an OpenAI client.
    handler = object.__new__(OpenAICompletionsHandler)
    handler.model_style = ModelStyle.OPENAI_COMPLETIONS
    batches = []
    for example in examples:
        entry = example.get("entry")
        if entry and "function" in entry:
            batches.append(handler._compile_tools({}, copy.deepcopy(entry))["tools"])
    return batches


def verify_program(code, tool_batches, sample_observations=SAMPLE_OBSERVATIONS):
    """Compile and dry-run a candidate program on real tool schemas and sample observations."""
    program = compile_program(code)
    total_chars = 0
    for tools in tool_batches:
        transformed = program.apply_tools(tools)
        total_chars += len(json.dumps(transformed))
    for edge_tools in EDGE_CASE_TOOLS:
        program.apply_tools(edge_tools)
    for tool_name, obs in sample_observations:
        program.apply_observation(obs, tool_name)
    avg_tool_chars = total_chars / max(1, len(tool_batches))
    return program, avg_tool_chars


def extract_python_code(reply):
    """Extract Python code from a fenced ```python ... ``` (or fallback ``` ... ```) block."""
    if not reply:
        return ""
    match = re.search(r"```(?:python|py)\s*\n(.*?)```", reply, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    match = re.search(r"```\s*\n(.*?)```", reply, flags=re.DOTALL)
    return match.group(1).strip() if match else reply.strip()


def _format_program_history(history, baseline):
    base = format_history_summary(history, baseline)
    rejected = []
    for h in history:
        for c in h.get("candidates", []):
            if c.get("rejected_reason"):
                rejected.append(f"- Round {h['round']} rejected: {c['rejected_reason']}")
    return base if not rejected else base + "\nRejected candidates:\n" + "\n".join(rejected[-6:])


def diagnose_representation_failures(reflection_lm, current_code, rollouts, history_summary=""):
    """Analysis Agent: cluster tool-schema and observation failure patterns."""
    blocks = []
    for idx, r in enumerate(rollouts, 1):
        rec = r["record"]
        blocks.append(
            f"### Example {idx} (category={r.get('category', '?')}, score={r['score']})\n"
            f"Inputs: {rec['Inputs']}\n"
            f"Outputs: {rec['Generated Outputs']}\n"
            f"Feedback: {rec['Feedback']}"
        )
    prompt = REPRESENTATION_DIAGNOSIS_PROMPT.format(
        current_code=current_code,
        history_summary=history_summary or "(none)",
        rollouts_text="\n\n".join(blocks),
    )
    try:
        return (reflection_lm(prompt) or "").strip()
    except openai.APIError as error:
        print(f"  diagnosis call failed: {error!r}", flush=True)
        return ""


def propose_programs(reflection_lm, current_code, diagnosis, sample_tool, k):
    """Code Agent: synthesize K candidate representation programs from the diagnosis."""
    prompt = REPRESENTATION_SYNTHESIS_PROMPT.format(
        current_code=current_code,
        diagnosis=diagnosis or "No diagnosis available; improve tool clarity and observation readability.",
        sample_tool=json.dumps(sample_tool, indent=2),
        allowed_imports=", ".join(sorted(ALLOWED_IMPORTS)),
    )
    codes = []
    for _ in range(k):
        try:
            code = extract_python_code(reflection_lm(prompt))
        except openai.APIError as error:
            print(f"  code synthesis call failed, skipping candidate: {error!r}", flush=True)
            continue
        if code and code != current_code:
            codes.append(code)
    return list(dict.fromkeys(codes))


def optimize_program(
    adapter,
    reflection_lm,
    train,
    val,
    seed_prompt="",
    seed_code=IDENTITY_PROGRAM,
    rounds=5,
    k=3,
    minibatch_size=16,
    regression_penalty=0.5,
    replay_size=8,
    promotion_margin=0.02,
    seed=SEED,
    categories=CATEGORIES,
    tool_batches=None,
):
    """AutoIndex-style closed loop: Diagnose -> Synthesize -> Verify (dry-run + screen + val) -> Select."""
    rng = random.Random(seed)
    batches = compile_tool_batches(train) if tool_batches is None else tool_batches
    sample_tool = batches[0][0] if batches and batches[0] else {"type": "function", "function": {"name": "example", "description": "", "parameters": {"type": "object", "properties": {}, "required": []}}}

    incumbent_program, base_tool_chars = verify_program(seed_code, batches)
    baseline = category_accuracy(adapter.evaluate(val, seed_prompt, program=incumbent_program), categories)
    best = {
        "code": seed_code,
        "program": incumbent_program,
        "avg_tool_chars": base_tool_chars,
        "val_accuracy": baseline,
        "score": heuristic_score(baseline, baseline, regression_penalty),
    }
    history = []
    buffer = []

    for round_idx in range(rounds):
        minibatch = rng.sample(train, min(minibatch_size, len(train)))
        rollouts = adapter.evaluate(minibatch, seed_prompt, program=best["program"])
        for r in rollouts:
            r["behavior_code"] = best["code"]
        failures = [r for r in rollouts if r["score"] < 1]
        past = [r for r in buffer if r["behavior_code"] != best["code"]]
        replay = rng.sample(past, min(replay_size, len(past)))
        buffer.extend(rollouts)

        entry = {
            "round": round_idx,
            "minibatch_failures": len(failures),
            "replayed": len(replay),
            "diagnosis": "",
            "candidates": [],
            "promoted": False,
        }
        history.append(entry)
        print(
            f"Round {round_idx}: {len(failures)}/{len(minibatch)} minibatch failures, "
            f"best score {best['score']:.4f}, avg_tool_chars={best['avg_tool_chars']:.0f}"
        )
        if not failures:
            continue

        best_correct = sum(r["score"] for r in rollouts)
        print(f"  diagnosing {len(failures)} failures + {len(replay)} replayed rollouts", flush=True)
        diagnosis = diagnose_representation_failures(
            reflection_lm,
            best["code"],
            failures + replay,
            _format_program_history(history[:-1], baseline),
        )
        entry["diagnosis"] = diagnosis
        print(f"  synthesizing {k} candidate programs", flush=True)

        for code in propose_programs(reflection_lm, best["code"], diagnosis, sample_tool, k):
            try:
                candidate_program, avg_chars = verify_program(code, batches)
            except Exception as error:
                entry["candidates"].append({"code": code, "rejected_reason": str(error)})
                print(f"  candidate rejected in dry-run verification: {error}", flush=True)
                continue

            print(
                f"  verified program (avg_tool_chars={avg_chars:.0f}); screening on {len(minibatch)} train questions",
                flush=True,
            )
            try:
                correct = sum(r["score"] for r in adapter.evaluate(minibatch, seed_prompt, program=candidate_program))
                if correct <= best_correct:
                    entry["candidates"].append(
                        {
                            "code": code,
                            "avg_tool_chars": avg_chars,
                            "minibatch_correct": correct,
                            "screened_out": True,
                        }
                    )
                    print(f"  candidate screened out on minibatch ({correct:.0f} vs {best_correct:.0f} correct)")
                    continue

                print(f"  passed screen ({correct:.0f} vs {best_correct:.0f}); running {len(val)} val questions", flush=True)
                accuracy = category_accuracy(adapter.evaluate(val, seed_prompt, program=candidate_program), categories)
            except RepresentationProgramError as error:
                entry["candidates"].append({"code": code, "rejected_reason": str(error)})
                print(f"  candidate rejected during rollout: {error}", flush=True)
                continue

            candidate = {
                "code": code,
                "program": candidate_program,
                "avg_tool_chars": avg_chars,
                "minibatch_correct": correct,
                "val_accuracy": accuracy,
                "score": heuristic_score(accuracy, baseline, regression_penalty),
            }
            entry["candidates"].append({k_: v for k_, v in candidate.items() if k_ != "program"})
            print(f"  candidate score {candidate['score']:.4f} {accuracy}")

        scored = [c for c in entry["candidates"] if "score" in c]
        top = max(scored, key=lambda c: c["score"], default=None)
        if top and top["score"] > best["score"] + promotion_margin:
            top_program, _ = verify_program(top["code"], batches)
            best = {**top, "program": top_program}
            entry["promoted"] = True

    return best, baseline, base_tool_chars, history


def load_seed_prompt(path):
    if not path:
        return ""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "best_system_prompt" not in data:
        raise ValueError(f"Expected 'best_system_prompt' key in {path}")
    return data["best_system_prompt"] or ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="GLM-5.3")
    parser.add_argument("--reflection-model", help="ARC model for Diagnose/Synthesize; defaults to --model.")
    parser.add_argument("--categories", nargs="+", default=list(CATEGORIES))
    parser.add_argument("--seed-prompt-from", type=Path,
                        help="Optional GEPA report.json whose best_system_prompt is kept fixed underneath the program.")
    parser.add_argument("--eval-program", type=Path,
                        help="Skip search and evaluate an existing program.py on held-out test (cross-model transfer).")
    parser.add_argument("--output-suffix",
                        help="Run folder suffix, e.g. -autoindex-on-gepa; keeps runs seeded from different prompts apart.")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--candidates", type=int, default=3)
    parser.add_argument("--regression-penalty", type=float, default=0.5)
    parser.add_argument("--replay-size", type=int, default=8)
    parser.add_argument("--promotion-margin", type=float, default=0.02)
    parser.add_argument("--minibatch-size", type=int, default=16)
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    categories = tuple(args.categories)
    seed_prompt = load_seed_prompt(args.seed_prompt_from)
    if args.output_suffix:
        suffix = args.output_suffix
    elif args.eval_program:
        suffix = "-autoindex-transfer"
    elif args.seed_prompt_from:
        suffix = "-autoindex-layered"
    else:
        suffix = "-autoindex"
    run_dir = PROJECT_ROOT / "output" / f"{args.model}{suffix}"
    start_run_log(run_dir, append=True)  # a resumed run keeps the earlier log

    settings = load_settings()
    configure_bfcl_client(settings)  # must run before bfcl_eval is imported
    train, val, test = load_examples(categories)
    print(f"Split sizes: train={len(train)} val={len(val)} test={len(test)}")
    adapter = BFCLSystemPromptAdapter(args.model, args.workers)
    checkpoint = Checkpoint(run_dir / "checkpoint.jsonl")
    print(f"Checkpoint: {len(checkpoint.rollouts)} rollouts and "
          f"{sum(map(len, checkpoint.replies.values()))} reflection replies already saved", flush=True)
    adapter.run_one = checkpoint.wrap_run_one(adapter.run_one)

    test_batches = compile_tool_batches(test)
    identity_prog, base_test_chars = verify_program(IDENTITY_PROGRAM, test_batches)

    if args.eval_program:
        code = args.eval_program.read_text(encoding="utf-8")
        transfer_prog, opt_test_chars = verify_program(code, test_batches)
        baseline_test = category_accuracy(adapter.evaluate(test, seed_prompt, program=identity_prog), categories)
        program_test = category_accuracy(adapter.evaluate(test, seed_prompt, program=transfer_prog), categories)
        report = {
            "model": args.model,
            "categories": list(categories),
            "seed_prompt_from": str(args.seed_prompt_from) if args.seed_prompt_from else None,
            "evaluated_program": str(args.eval_program),
            "avg_test_tool_chars": {"baseline": base_test_chars, "optimized": opt_test_chars},
            "test_accuracy": {"baseline": baseline_test, "optimized": program_test},
        }
        (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return

    client = create_arc_client(settings).with_options(timeout=600, max_retries=1)
    reflection_model = args.reflection_model or args.model
    reflection_lm = checkpoint.wrap_lm(make_reflection_lm(client, reflection_model))

    best, baseline_val, base_train_chars, history = optimize_program(
        adapter,
        reflection_lm,
        train,
        val,
        seed_prompt=seed_prompt,
        rounds=args.rounds,
        k=args.candidates,
        minibatch_size=args.minibatch_size,
        regression_penalty=args.regression_penalty,
        replay_size=args.replay_size,
        promotion_margin=args.promotion_margin,
        categories=categories,
    )

    _, opt_test_chars = verify_program(best["code"], test_batches)
    baseline_test = category_accuracy(adapter.evaluate(test, seed_prompt, program=identity_prog), categories)
    optimized_test = (
        category_accuracy(adapter.evaluate(test, seed_prompt, program=best["program"]), categories)
        if best["code"] != IDENTITY_PROGRAM
        else baseline_test
    )
    (run_dir / "program.py").write_text(best["code"].rstrip() + "\n", encoding="utf-8")
    report = {
        "model": args.model,
        "reflection_model": reflection_model,
        "categories": list(categories),
        "seed_prompt_from": str(args.seed_prompt_from) if args.seed_prompt_from else None,
        "avg_train_tool_chars": {"baseline": base_train_chars, "optimized": best["avg_tool_chars"]},
        "avg_test_tool_chars": {"baseline": base_test_chars, "optimized": opt_test_chars},
        "val_accuracy": {"baseline": baseline_val, "optimized": best["val_accuracy"]},
        "test_accuracy": {"baseline": baseline_test, "optimized": optimized_test},
        "best_program_code": best["code"],
        "history": history,
    }
    (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

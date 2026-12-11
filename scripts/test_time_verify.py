"""Test-time end-of-turn verification and bounded self-correction for BFCL multi-turn tasks.

Intercepts multi-turn rollouts right when the assistant returns plain text (signaling turn
completion) and asks a conservative verifier whether any tool error was left unresolved or
any requested tool action was omitted. If flagged, the harness injects a targeted nudge and
grants at most --max-retries extra attempt(s) inside the same turn before BFCL advances.

Run val sanity check:
  .venv/bin/python -m scripts.test_time_verify --model DeepSeek-V4.1-Flash --base-method two_stage --split val --repeats 1
Run 3-repeat held-out test evaluation (paired against output/eval/<model>/rollouts.jsonl):
  .venv/bin/python -m scripts.test_time_verify --model DeepSeek-V4.1-Flash --base-method two_stage --split test --repeats 3
"""

import argparse
import json
import re
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client
from scripts.autoindex_optimize import compile_program
from scripts.evaluate_prompts import _hash, load_methods, sign_test
from scripts.gepa_optimize import BFCLSystemPromptAdapter, load_examples, start_run_log


VERIFIER_SYSTEM_PROMPT = (
    "You are a strict, conservative post-turn verifier for a multi-turn tool-calling assistant. "
    "Respond with ONLY a single-line JSON object."
)

VERIFIER_USER_TEMPLATE = """Review the assistant's completed turn below and decide whether a retry is clearly needed before moving to the next user turn.

## Available Tools
{tools_summary}

## Earlier Turns (context only — already completed)
{prior_summary}

## Current Turn Transcript (user request, tool calls, and tool outputs)
{turn_summary}

## Deterministic Execution Alerts
{alerts}

## Assistant's Draft Final Reply (ending this turn)
{draft_reply}

Check each item carefully BEFORE deciding "ok":
1. Sub-requests & manual workarounds: List every distinct action, state change, lookup, unit conversion, or calculation the user requested in THIS turn. Did the assistant call an available tool for EVERY one of them rather than doing it mentally in text, stopping after a preparatory lookup, or asking the user back when an available tool can handle it?
2. Tool errors: Did ANY tool call in THIS turn return an error/failure (missing file/dir, auth/login needed, locked/unlocked doors, invalid ID/argument, etc.) that was NOT fixed by a later successful call?
3. Refusal or wrong arguments: Did the assistant ask the user for info/credentials that an available tool can provide, or pass clearly wrong arguments to a read-only lookup?

Set "ok": false ONLY if a concrete defect from (1)–(3) clearly happened in THIS turn.
Set "ok": true if every requested item is satisfied (or genuinely no available tool can satisfy it).
NEVER flag "ok": false for reply wording/style, optional extra checks, or to re-run/re-send a state-changing call (send message, post tweet, create ticket, book/cancel order) that already returned success — re-running creates duplicate records.

Respond with ONLY one JSON object with keys in this exact order ("analysis" FIRST so you check every item before deciding):
{{"analysis": "<concise check of sub-requests, tool calls, and any errors>", "ok": true, "feedback": ""}}
or
{{"analysis": "<concise check showing the exact gap or unresolved error>", "ok": false, "feedback": "<one concise sentence naming the exact missing tool call(s) or error recovery step>"}}"""


def summarize_tools(tools, max_desc_chars=140):
    """Compact one-line-per-tool summary so the verifier sees all capabilities without 20KB schema bloat."""
    lines = []
    for tool in tools or []:
        fn = tool.get("function", tool) if isinstance(tool, dict) else {}
        name = fn.get("name", "?")
        params = fn.get("parameters") or {}
        props = params.get("properties") or {}
        required = set(params.get("required") or [])
        sig = ", ".join(p if p in required else f"{p}?" for p in props)
        desc = " ".join(str(fn.get("description") or "").split())[:max_desc_chars]
        lines.append(f"- {name}({sig}): {desc}")
    return "\n".join(lines) or "(none)"


def _format_one_message(msg, max_content_chars=800):
    """Render either a dict message or an OpenAI ChatCompletionMessage into plain text."""
    if isinstance(msg, dict):
        role = msg.get("role", "")
        content = msg.get("content") or ""
        tool_calls = msg.get("tool_calls")
    else:
        role = getattr(msg, "role", "")
        content = getattr(msg, "content", None) or ""
        tool_calls = getattr(msg, "tool_calls", None)

    parts = []
    if tool_calls:
        rendered = []
        for tc in tool_calls:
            fn = tc.get("function", {}) if isinstance(tc, dict) else getattr(tc, "function", None)
            name = fn.get("name", "?") if isinstance(fn, dict) else getattr(fn, "name", "?")
            args = fn.get("arguments", "") if isinstance(fn, dict) else getattr(fn, "arguments", "")
            rendered.append(f"{name}({args})")
        parts.append(f"{role} tool_calls: {', '.join(rendered)}")
    if content:
        text = str(content)
        if len(text) > max_content_chars:
            text = text[:max_content_chars] + "...[truncated]"
        parts.append(f"{role}: {text}")
    return "\n".join(parts)


def format_messages(messages, max_total_chars=4000, max_content_chars=800):
    lines = [line for m in (messages or []) if (line := _format_one_message(m, max_content_chars))]
    text = "\n".join(lines)
    if len(text) > max_total_chars:
        # Keep the tail so the most recent user turn and tool errors stay visible.
        text = "...[earlier context truncated]\n" + text[-max_total_chars:]
    return text or "(none)"


def parse_verdict(text):
    """Parse verifier JSON output; default safely to ok=True on malformed or empty feedback."""
    raw = (text or "").strip()
    if not raw:
        return {"ok": True, "feedback": ""}

    # Strip optional markdown code fences before looking for a JSON object.
    match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict) and isinstance(data.get("ok"), bool):
                feedback = str(data.get("feedback") or "").strip()
                if not data["ok"] and not feedback:
                    return {"ok": True, "feedback": ""}
                return {"ok": data["ok"], "feedback": feedback}
        except json.JSONDecodeError:
            pass

    upper = raw.upper()
    if upper.startswith("RETRY:"):
        feedback = raw.split(":", 1)[1].strip()
        if feedback:
            return {"ok": False, "feedback": feedback}
    return {"ok": True, "feedback": ""}


def execution_alerts(turn_messages):
    """Deterministic signals grounded in the turn's actual tool calls and tool outputs."""
    saw_tool_call = False
    saw_tool_error = False
    for msg in turn_messages or []:
        if isinstance(msg, dict):
            role = msg.get("role", "")
            content = str(msg.get("content") or "")
            tool_calls = msg.get("tool_calls")
        else:
            role = getattr(msg, "role", "")
            content = str(getattr(msg, "content", None) or "")
            tool_calls = getattr(msg, "tool_calls", None)
        if tool_calls:
            saw_tool_call = True
        if role == "tool" and re.search(r'"error"\s*:|\berror\b|\bfailed\b|\binvalid\b|\bnot found\b', content, re.I):
            saw_tool_error = True
    alerts = []
    if not saw_tool_call:
        alerts.append(
            "- ALERT: The assistant made ZERO tool calls in this turn and tried to reply in text. "
            "Check carefully whether ANY available tool matches the user's request (including unit conversions, "
            "math/calculations, lookups, status checks, or actions) instead of answering manually or refusing."
        )
    if saw_tool_error:
        alerts.append(
            "- ALERT: At least one tool output in this turn contained an error. "
            "Verify whether the error/precondition was actually resolved by a later successful tool call."
        )
    return "\n".join(alerts) or "(none)"


class TurnVerifier:
    """Stateless end-of-turn critic (CRITIC / Reflexion / SETS-style) shared across worker threads."""

    def __init__(self, model, max_retries=1, trigger="always"):
        self.model = model
        self.max_retries = max_retries
        self.trigger = trigger

    def should_verify(self, turn_messages):
        if self.trigger == "alerts_only":
            return execution_alerts(turn_messages) != "(none)"
        return True

    def format_nudge(self, feedback):
        return (
            f"Before finishing this turn, check this potential issue: {feedback}\n"
            "Only if a required tool call was missed or a tool error remains unresolved, "
            "make the minimal missing tool call(s) now (do not repeat state-changing calls "
            "that already succeeded). Otherwise, confirm your final answer."
        )

    def verify_turn(self, client, turn_messages, draft_reply, tools, prior_messages=()):
        prompt = VERIFIER_USER_TEMPLATE.format(
            tools_summary=summarize_tools(tools),
            prior_summary=format_messages(prior_messages, max_total_chars=2000, max_content_chars=300),
            turn_summary=format_messages(turn_messages, max_total_chars=4000, max_content_chars=800),
            alerts=execution_alerts(turn_messages),
            draft_reply=(draft_reply or "(empty)")[:1500],
        )
        t0 = time.monotonic()
        # shortcut: disables thinking for vLLM ARC models so the 8000-token non-streaming cap isn't exhausted.
        response = client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": VERIFIER_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=512,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        latency = time.monotonic() - t0
        content = response.choices[0].message.content or ""
        verdict = parse_verdict(content)
        usage = getattr(response, "usage", None)
        verdict["input_tokens"] = getattr(usage, "prompt_tokens", 0) or 0
        verdict["output_tokens"] = getattr(usage, "completion_tokens", 0) or 0
        verdict["latency"] = latency
        return verdict


def _load_jsonl(path):
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:  # truncated line from a mid-write crash
                continue
    return rows


def evaluate_rollouts(adapter, examples, system_prompt, program, verifier, repeats, rollouts_path, workers):
    """Run (repeat, example) jobs with JSONL checkpointing, skipping already-saved rows."""
    rows = _load_jsonl(rollouts_path)
    done = {(r["repeat"], r["id"]) for r in rows}
    jobs = [(repeat, ex) for repeat in range(repeats) for ex in examples if (repeat, ex["entry"]["id"]) not in done]
    print(f"{rollouts_path.name}: {len(done)} rollouts saved, {len(jobs)} to run", flush=True)

    kwargs = {}
    if program is not None:
        kwargs["program"] = program
    if verifier is not None:
        kwargs["verifier"] = verifier

    write_lock = threading.Lock()
    with open(rollouts_path, "a", encoding="utf-8") as out:
        def one(job):
            repeat, example = job
            rollout = adapter.run_one_reconnecting(example, system_prompt, **kwargs)
            stats = rollout.get("verifier") or {}
            row = {
                "repeat": repeat,
                "id": rollout["id"],
                "category": rollout["category"],
                "score": rollout["score"],
                "checks": stats.get("checks", 0),
                "retries": stats.get("retries", 0),
                "verifier_input_tokens": stats.get("input_tokens", 0),
                "verifier_output_tokens": stats.get("output_tokens", 0),
                "verifier_latency": round(stats.get("latency", 0.0), 3),
                "feedbacks": stats.get("feedbacks", []),
                "error": "" if rollout["score"] >= 1.0 else str(rollout.get("record", {}).get("Feedback", ""))[:400],
            }
            with write_lock:
                out.write(json.dumps(row) + "\n")
                out.flush()
            return row

        with ThreadPoolExecutor(workers) as pool:
            for i, row in enumerate(pool.map(one, jobs), 1):
                rows.append(row)
                if i % 10 == 0 or i == len(jobs):
                    print(f"  {i}/{len(jobs)} rollouts done", flush=True)
    return rows


def _example_means(rows, category):
    by_id = {}
    for r in rows:
        if r["category"] == category:
            by_id.setdefault(r["id"], []).append(r["score"])
    return {eid: statistics.fmean(scores) for eid, scores in by_id.items()}


def summarize_rows(rows, categories, repeats, baseline_rows_by_name=None):
    baseline_rows_by_name = baseline_rows_by_name or {}
    summary = {}
    for category in categories:
        cat_rows = [r for r in rows if r["category"] == category]
        runs = []
        for repeat in range(repeats):
            scores = [r["score"] for r in cat_rows if r["repeat"] == repeat]
            if scores:
                runs.append(sum(scores) / len(scores))
        total_checks = sum(r.get("checks", 0) for r in cat_rows)
        total_retries = sum(r.get("retries", 0) for r in cat_rows)
        n = max(1, len(cat_rows))
        entry = {
            "mean": statistics.fmean(runs) if runs else None,
            "std": statistics.stdev(runs) if len(runs) > 1 else None,
            "runs": runs,
            "avg_checks": total_checks / n,
            "avg_retries": total_retries / n,
            "retry_rate": total_retries / total_checks if total_checks else 0.0,
            "avg_verifier_input_tokens": sum(r.get("verifier_input_tokens", 0) for r in cat_rows) / n,
            "avg_verifier_output_tokens": sum(r.get("verifier_output_tokens", 0) for r in cat_rows) / n,
            "avg_verifier_latency_s": sum(r.get("verifier_latency", 0.0) for r in cat_rows) / n,
        }
        mine = _example_means(cat_rows, category)
        for label, base_rows in baseline_rows_by_name.items():
            base = _example_means(base_rows, category)
            shared = sorted(set(mine) & set(base))
            if shared:
                entry[f"vs_{label}"] = sign_test([mine[i] for i in shared], [base[i] for i in shared])
                entry[f"rescued_vs_{label}"] = [i for i in shared if mine[i] > base[i]]
                entry[f"regressed_vs_{label}"] = [i for i in shared if mine[i] < base[i]]
        summary[category] = entry
    return summary


def load_saved_eval_rows(model, prompt_text, program_code):
    eval_path = PROJECT_ROOT / "output" / "eval" / model / "rollouts.jsonl"
    if not eval_path.exists():
        return []
    target_hash = _hash(prompt_text, program_code)
    return [r for r in _load_jsonl(eval_path) if r.get("prompt_hash") == target_hash]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="DeepSeek-V4.1-Flash")
    parser.add_argument("--base-method", default="none",
                        help="Base method from scripts.evaluate_prompts.load_methods (e.g., none, two_stage, autoindex_on_gepa, gepa_autoindex).")
    parser.add_argument("--verifier-model", help="ARC model used as verifier; defaults to --model (self-verification).")
    parser.add_argument("--max-retries", type=int, default=1, help="Max corrective retries per turn.")
    parser.add_argument("--trigger", choices=("always", "alerts_only"), default="always",
                        help="'always' checks every end-of-turn reply; 'alerts_only' checks only turns with a tool error or zero tool calls.")
    parser.add_argument("--split", choices=("val", "test"), default="val")
    parser.add_argument("--categories", nargs="+", default=["multi_turn_base"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    verifier_model = args.verifier_model or args.model
    tag = (
        f"{args.base_method}"
        + (f"-by-{verifier_model}" if verifier_model != args.model else "")
        + (f"-{args.trigger}" if args.trigger != "always" else "")
        + f"-{args.split}"
    )
    run_dir = PROJECT_ROOT / "output" / "verify" / args.model / tag
    start_run_log(run_dir, append=True)

    configure_bfcl_client(load_settings())  # must run before bfcl_eval is imported
    methods = load_methods(args.model)
    if args.base_method not in methods:
        raise SystemExit(f"Unknown --base-method {args.base_method!r} for {args.model}. Available: {sorted(methods)}")
    base_prompt, base_program_code = methods[args.base_method]
    compiled_program = compile_program(base_program_code) if base_program_code is not None else None

    categories = tuple(args.categories)
    _, val, test = load_examples(categories)
    examples = val if args.split == "val" else test
    print(
        f"Running test-time verification: model={args.model} verifier={verifier_model} "
        f"base={args.base_method} trigger={args.trigger} split={args.split} ({len(examples)} ex) "
        f"repeats={args.repeats} max_retries={args.max_retries}",
        flush=True,
    )

    adapter = BFCLSystemPromptAdapter(args.model, args.workers)
    verifier = TurnVerifier(verifier_model, max_retries=args.max_retries, trigger=args.trigger)

    baselines = {}
    if args.split == "val":
        # Run paired unverified baseline on val so rescues/regressions are directly measured.
        base_rows = evaluate_rollouts(
            adapter, examples, base_prompt, compiled_program, None,
            args.repeats, run_dir / "base_rollouts.jsonl", args.workers,
        )
        baselines["base"] = base_rows
    else:
        none_rows = load_saved_eval_rows(args.model, "", None)
        if none_rows:
            baselines["none"] = none_rows
        if args.base_method != "none":
            base_rows = load_saved_eval_rows(args.model, base_prompt, base_program_code)
            if base_rows:
                baselines["base"] = base_rows

    verified_rows = evaluate_rollouts(
        adapter, examples, base_prompt, compiled_program, verifier,
        args.repeats, run_dir / "rollouts.jsonl", args.workers,
    )

    summary = summarize_rows(verified_rows, categories, args.repeats, baselines)
    report = {
        "model": args.model,
        "verifier_model": verifier_model,
        "base_method": args.base_method,
        "trigger": args.trigger,
        "max_retries": args.max_retries,
        "split": args.split,
        "repeats": args.repeats,
        "example_count": len(examples),
        "results": summary,
    }
    if args.split == "val" and "base" in baselines:
        report["base_val_results"] = summarize_rows(baselines["base"], categories, args.repeats)
    (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for category, stats in summary.items():
        line = (
            f"{category}: mean={stats['mean']:.4f} ± {stats['std'] or 0:.4f} "
            f"(runs={[round(r, 4) for r in stats['runs']]}) | "
            f"checks/ex={stats['avg_checks']:.2f} retries/ex={stats['avg_retries']:.2f} "
            f"retry_rate={stats['retry_rate']:.1%}"
        )
        for label in ("none", "base"):
            key = f"vs_{label}"
            if key in stats:
                st = stats[key]
                line += f" | vs_{label} {st['wins']}+/{st['losses']}- (p={st['p_value']:.3f})"
        print(line, flush=True)


if __name__ == "__main__":
    main()

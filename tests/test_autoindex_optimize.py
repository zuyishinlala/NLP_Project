import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.autoindex_optimize import (
    Checkpoint,
    IDENTITY_PROGRAM,
    RepresentationProgramError,
    compile_program,
    compile_tool_batches,
    extract_python_code,
    load_seed_prompt,
    optimize_program,
    validate_program_ast,
    verify_program,
)
from scripts.gepa_optimize import BFCLSystemPromptAdapter, load_examples


SAMPLE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "alpha_tool",
            "description": "This tool belongs to FooAPI. Tool description: Compute alpha. Note that the provided function is in Python 3 syntax.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Input value."},
                    "mode": {"type": "string", "enum": ["fast", "exact"], "description": "Mode."},
                },
                "required": ["x"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "beta_tool",
            "description": "Compute beta.",
            "parameters": {
                "type": "object",
                "properties": {"items": {"type": "array", "items": {"type": "string"}, "description": "Items."}},
                "required": ["items"],
            },
        },
    },
]


@patch.dict(os.environ, {"OPENAI_API_KEY": "test"})
class AutoIndexOptimizeTests(unittest.TestCase):
    def test_ast_allows_future_annotations_and_typing(self):
        code = (
            "from __future__ import annotations\n"
            "from typing import Any\n"
            "def transform_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:\n"
            "    return tools\n"
            "def transform_observation(result: str, tool_name: str) -> str:\n"
            "    return result\n"
        )
        prog = compile_program(code)
        self.assertEqual(len(prog.apply_tools(SAMPLE_TOOLS)), 2)

    def test_ast_rejects_disallowed_imports_builtins_and_dunders(self):
        bad_programs = [
            "import os\ndef transform_tools(tools): return tools",
            "from subprocess import run\ndef transform_tools(tools): return tools",
            "def transform_tools(tools):\n    eval('1+1')\n    return tools",
            "def transform_tools(tools):\n    open('/etc/passwd')\n    return tools",
            "def transform_tools(tools):\n    _ = ().__class__.__bases__\n    return tools",
            "def helper(x): return x",  # missing required entrypoints
            "def transform_tools(tools: return tools",  # syntax error
        ]
        for code in bad_programs:
            with self.assertRaises(ValueError, msg=f"Should reject: {code!r}"):
                validate_program_ast(code)

    def test_schema_validator_allows_description_rewrite_and_blocks_contract_breakage(self):
        good_code = """
import re

def transform_tools(tools):
    out = []
    for t in reversed(tools):
        desc = t["function"].get("description", "")
        desc = re.sub(r"Note that the provided function is in Python 3 syntax\\.", "", desc).strip()
        t["function"]["description"] = desc
        out.append(t)
    return out

def transform_observation(result, tool_name):
    return result
"""
        original_snapshot = copy.deepcopy(SAMPLE_TOOLS)
        prog = compile_program(good_code)
        transformed = prog.apply_tools(SAMPLE_TOOLS)
        self.assertEqual(SAMPLE_TOOLS, original_snapshot)  # input must not be mutated
        self.assertEqual([t["function"]["name"] for t in transformed], ["beta_tool", "alpha_tool"])
        self.assertNotIn("Python 3 syntax", transformed[1]["function"]["description"])

        broken_programs = [
            # Drops a tool
            "def transform_tools(tools): return tools[:1]",
            # Renames a tool
            "def transform_tools(tools):\n    tools[0]['function']['name'] = 'renamed'\n    return tools",
            # Changes a parameter type
            "def transform_tools(tools):\n    tools[0]['function']['parameters']['properties']['x']['type'] = 'string'\n    return tools",
            # Changes required set
            "def transform_tools(tools):\n    tools[0]['function']['parameters']['required'] = ['x', 'mode']\n    return tools",
            # Alters enum values
            "def transform_tools(tools):\n    tools[0]['function']['parameters']['properties']['mode']['enum'] = ['fast']\n    return tools",
            # Blanks out observation
            "def transform_observation(result, tool_name): return '   '",
        ]
        for code in broken_programs:
            prog = compile_program(code)
            with self.assertRaises(RepresentationProgramError, msg=f"Should reject runtime break: {code!r}"):
                prog.apply_tools(SAMPLE_TOOLS)
                prog.apply_observation('{"ok": 1}', "alpha_tool")

    def test_verify_program_runs_on_real_bfcl_tool_schemas(self):
        train, _, _ = load_examples()
        batches = compile_tool_batches(train[:20])
        _, base_chars = verify_program(IDENTITY_PROGRAM, batches)

        compact_code = """
import re

def transform_tools(tools):
    for t in tools:
        desc = t["function"].get("description", "")
        desc = re.sub(r"^This tool belongs to [^.]*\\.\\s*Tool description:\\s*", "", desc)
        desc = desc.replace(" Note that the provided function is in Python 3 syntax.", "")
        t["function"]["description"] = desc.strip()
    return tools

def transform_observation(result, tool_name):
    return result
"""
        _, compact_chars = verify_program(compact_code, batches)
        self.assertLess(compact_chars, base_chars)

    def test_extract_python_code_prefers_python_fence(self):
        reply = "Notes:\n```json\n{\"a\": 1}\n```\nSolution:\n```python\ndef transform_tools(tools):\n    return tools\n```"
        self.assertEqual(extract_python_code(reply), "def transform_tools(tools):\n    return tools")

    def test_optimize_program_rejects_invalid_candidates_and_promotes_winner(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        examples = [{"category": c, "id": i} for c in ("multi_turn_base", "irrelevance") for i in range(3)]
        rollout_codes = []

        def fake_run_one(example, system_prompt, program=None):
            code = program.code if program else ""
            rollout_codes.append(code)
            score = float("COMPACT" in code)
            record = {"Inputs": "q", "Generated Outputs": "a", "Feedback": "compact tools"}
            return {"id": example["id"], "category": example["category"], "score": score, "record": record}

        good_program = (
            "```python\n"
            "def transform_tools(tools):\n"
            "    for t in tools:\n"
            "        t['function']['description'] = 'COMPACT ' + t['function'].get('description', '')\n"
            "    return tools\n"
            "def transform_observation(result, tool_name):\n"
            "    return result\n"
            "```"
        )
        replies = iter([
            "Diagnosis: tool descriptions contain noisy boilerplate.",
            "```python\nimport os\ndef transform_tools(tools): return tools\n```",  # AST-rejected
            "```python\ndef transform_tools(tools): return []\n```",  # schema-rejected
            good_program,  # valid & winning
        ])

        with patch.object(adapter, "run_one", side_effect=fake_run_one):
            best, baseline, _, history = optimize_program(
                adapter,
                lambda prompt: next(replies),
                examples,
                examples,
                rounds=1,
                k=3,
                minibatch_size=4,
                tool_batches=[SAMPLE_TOOLS],
            )

        self.assertEqual(baseline, {"multi_turn_base": 0.0, "irrelevance": 0.0})
        self.assertTrue(history[0]["promoted"])
        self.assertIn("COMPACT", best["code"])
        self.assertIn("boilerplate", history[0]["diagnosis"])
        # First two candidates failed dry-run verification and never triggered API rollouts.
        rejected = [c for c in history[0]["candidates"] if "rejected_reason" in c]
        self.assertEqual(len(rejected), 2)
        self.assertFalse(any("import os" in code for code in rollout_codes))

    def test_load_seed_prompt_reads_gepa_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "report.json"
            p.write_text(json.dumps({"best_system_prompt": "Rule 1."}), encoding="utf-8")
            self.assertEqual(load_seed_prompt(p), "Rule 1.")

            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"other": 1}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_seed_prompt(bad)


    def test_resume_after_dropped_connection_replays_saved_work(self):
        # Separate train and val examples: the checkpoint reuses any rollout it has already seen.
        train, val = ([{"category": c, "entry": {"id": f"{split}_{c}_{i}"}}
                       for c in ("multi_turn_base", "irrelevance") for i in range(3)] for split in ("train", "val"))
        good = ("```python\ndef transform_tools(tools):\n    for t in tools:\n"
                "        t['function']['description'] = 'COMPACT'\n    return tools\n```")
        lm_calls = []

        def lm(prompt):
            lm_calls.append(1)
            return good if "You are the Code Agent" in prompt else "Diagnosis: noisy descriptions."

        def fake_run_one(example, system_prompt, program=None):
            score = float("COMPACT" in program.code)
            record = {"Inputs": "q", "Generated Outputs": "a", "Feedback": "compact tools"}
            return {"id": example["entry"]["id"], "category": example["category"], "score": score, "record": record}

        def run(path, run_one):
            adapter = BFCLSystemPromptAdapter("m", 1)
            checkpoint = Checkpoint(path)
            adapter.run_one = checkpoint.wrap_run_one(run_one)
            return optimize_program(adapter, checkpoint.wrap_lm(lm), train, val, rounds=1, k=1,
                                    minibatch_size=4, tool_batches=[SAMPLE_TOOLS])

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.jsonl"
            calls = []

            def dropping_run_one(example, system_prompt, program=None):
                if len(calls) == 12:  # 6 val + 4 minibatch + 2 of the candidate's screening rollouts
                    raise ConnectionError("VPN dropped")
                calls.append(1)
                return fake_run_one(example, system_prompt, program)

            with self.assertRaises(ConnectionError):
                run(path, dropping_run_one)
            with open(path, "a") as file:
                file.write('{"kind": "rollout", "prom')  # a line cut off mid-write
            self.assertEqual(len(lm_calls), 2)  # diagnosis + one program

            resumed = []

            def counting_run_one(example, system_prompt, program=None):
                resumed.append(1)
                return fake_run_one(example, system_prompt, program)

            best, _, _, history = run(path, counting_run_one)
            self.assertTrue(history[0]["promoted"])
            self.assertIn("COMPACT", best["code"])
            self.assertEqual(len(lm_calls), 2)  # both replies replayed, none requested again
            self.assertEqual(len(resumed), 2 + 6)  # rest of the screening + the candidate's val run
            saved = Checkpoint(path).rollouts
            self.assertEqual(len(saved), 12 + len(resumed))
            self.assertTrue(all(r["record"]["Feedback"] == "compact tools" for r in saved.values()))


if __name__ == "__main__":
    unittest.main()

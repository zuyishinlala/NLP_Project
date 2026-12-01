import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.evaluate_prompts import evaluate
from scripts.gepa_optimize import BFCLSystemPromptAdapter


def _examples(n=2):
    return [{"category": c, "entry": {"id": f"{c}_{i}"}, "ground_truth": None}
            for c in ("multi_turn_base", "irrelevance") for i in range(n)]


class EvaluatePromptsTests(unittest.TestCase):
    def test_repeats_resume_and_shared_prompts(self):
        calls = []

        def run_one(example, system_prompt):
            calls.append((example["entry"]["id"], system_prompt))
            # The first multi-turn example fails on the first pass only, so repeats disagree.
            fail = example["entry"]["id"] == "multi_turn_base_0" and calls.count(calls[-1]) == 1
            return {"id": example["entry"]["id"], "category": example["category"],
                    "score": 0.0 if fail else 1.0, "record": {}}

        adapter = BFCLSystemPromptAdapter("m", 1)
        prompts = {"none": "", "opro": ""}  # an empty optimized prompt must not be run twice
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "run_one", side_effect=run_one):
            path = Path(tmp) / "rollouts.jsonl"
            summary = evaluate(adapter, prompts, _examples(), 2, path, 1)
            self.assertEqual(len(calls), 8)  # 1 unique prompt x 2 repeats x 4 examples
            mt = summary["none"]["test_accuracy"]["multi_turn_base"]
            self.assertEqual(mt["runs"], [0.5, 1.0])
            self.assertEqual(mt["mean"], 0.75)
            self.assertAlmostEqual(mt["std"], 0.3536, places=4)
            self.assertEqual(summary["opro"]["test_accuracy"], summary["none"]["test_accuracy"])

            # A truncated last line (crash mid-write) is skipped; only the lost rollout is redone.
            lines = path.read_text().splitlines()
            path.write_text("\n".join(lines[:-1]) + "\n" + lines[-1][:10])
            evaluate(adapter, prompts, _examples(), 2, path, 1)
            self.assertEqual(len(calls), 9)
            self.assertEqual(sum(1 for l in path.read_text().splitlines() if l.startswith("{") and l.endswith("}")), 8)


if __name__ == "__main__":
    unittest.main()

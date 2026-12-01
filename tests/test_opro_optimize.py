import itertools
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.gepa_optimize import BFCLSystemPromptAdapter
from scripts.opro_optimize import Checkpoint, build_meta_prompt, optimize, parse_instruction


def _examples(n=4):
    return [
        {"category": c, "id": f"{c}_{i}",
         "entry": {"id": f"{c}_{i}", "question": [[{"role": "user", "content": "q"}]], "function": []},
         "ground_truth": [["f()"]]}
        for c in ("multi_turn_base", "irrelevance") for i in range(n)
    ]


def _fake_run_one(example, system_prompt):
    # "careful" fixes multi-turn, "decline" fixes irrelevance; a prompt with both gets everything right.
    word = "careful" if example["category"] == "multi_turn_base" else "decline"
    return {"id": example["id"], "category": example["category"], "score": float(word in system_prompt), "record": {}}


class OproOptimizeTests(unittest.TestCase):
    def test_parse_instruction(self):
        self.assertEqual(parse_instruction("blah <INS>\n Be careful.\n</INS> tail"), "Be careful.")
        self.assertIsNone(parse_instruction("no tags here"))
        self.assertIsNone(parse_instruction(None))

    def test_meta_prompt_shows_top_prompts_ascending_without_failures(self):
        trajectory = [{"system_prompt": p, "score": s} for p, s in [("", 0.1), ("mid", 0.5), ("best", 0.9), ("low", 0.2)]]
        meta = build_meta_prompt(trajectory, _examples(1), max_history=3)
        self.assertNotIn("(no system prompt)", meta)  # lowest score dropped by max_history
        self.assertLess(meta.index("text:\nlow"), meta.index("text:\nmid"))
        self.assertLess(meta.index("text:\nmid"), meta.index("text:\nbest"))
        self.assertIn("score:\n90", meta)
        self.assertIn("Expected function calls per turn", meta)
        self.assertIn("call no function", meta)

    def test_new_categories_add_behavior_but_leave_original_meta_prompt_unchanged(self):
        trajectory = [{"system_prompt": "", "score": 0.5}]
        original = build_meta_prompt(trajectory, _examples(1))
        self.assertNotIn("also tested", original)  # saved OPRO checkpoints replay these exact meta-prompts
        miss = {"category": "multi_turn_miss_param", "entry": {"question": [], "function": []}, "ground_truth": []}
        meta = build_meta_prompt(trajectory, [miss], categories=("multi_turn_base", "multi_turn_miss_param"))
        self.assertLess(meta.index("Ask the user for it"), meta.index("Below are some previous"))
        self.assertIn("Expected behavior: A user turn leaves out", meta)
        self.assertNotIn("not available yet", meta)  # only the categories being trained on

    def test_loop_climbs_and_picks_final_prompt_on_val(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        replies = iter(["<INS>Be careful.</INS>", "<INS>Be careful.</INS>", "no tags",
                        "<INS>Be careful and decline unfit requests.</INS>"])
        metas = []

        def optimizer_lm(meta):
            metas.append(meta)
            return next(replies)

        with patch.object(adapter, "run_one", side_effect=_fake_run_one):
            best, baseline_val, trajectory, history = optimize(
                adapter, optimizer_lm, _examples(), _examples(), rounds=2, k=2, score_per_category=2, finalists=2,
            )
        self.assertEqual(baseline_val, {"multi_turn_base": 0.0, "irrelevance": 0.0})
        self.assertEqual(best["system_prompt"], "Be careful and decline unfit requests.")
        self.assertEqual(best["val_accuracy"], {"multi_turn_base": 1.0, "irrelevance": 1.0})
        self.assertEqual([h["new_prompts"] for h in history], [1, 1])  # duplicate and untagged replies dropped
        self.assertEqual(len(trajectory), 3)  # no-prompt baseline + 2 new prompts
        self.assertIn("text:\nBe careful.\nscore:\n50", metas[2])  # step 2 sees step 1's scored prompt

    def test_no_prompt_is_kept_when_nothing_beats_it_on_val(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        with patch.object(adapter, "run_one", side_effect=_fake_run_one):
            best, _, _, _ = optimize(adapter, lambda meta: "<INS>Be sloppy.</INS>", _examples(), _examples(),
                                     rounds=1, k=1, score_per_category=2)
        self.assertEqual(best["system_prompt"], "")

    def test_resume_after_dropped_connection_continues_where_it_stopped(self):
        counter = itertools.count()

        def optimizer_lm(meta):  # temperature-1 sampling: a new call never repeats an old reply
            return f"<INS>Be careful, attempt {next(counter)}.</INS>"

        def run(path, run_one):
            adapter = BFCLSystemPromptAdapter("m", 1)
            checkpoint = Checkpoint(path)
            adapter.run_one = checkpoint.wrap_run_one(run_one)
            return optimize(adapter, checkpoint.wrap_lm(optimizer_lm, "m"), _examples(), _examples(),
                            rounds=2, k=2, score_per_category=2, finalists=2)[2]

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.jsonl"
            calls = []

            def dropping_run_one(example, system_prompt):
                if len(calls) == 10:
                    raise ConnectionError("VPN dropped")
                calls.append(1)
                return _fake_run_one(example, system_prompt)

            with self.assertRaises(ConnectionError):
                run(path, dropping_run_one)
            with open(path, "a") as file:
                file.write('{"kind": "rollout", "prom')  # a line cut off mid-write
            replies_before = next(counter)

            resumed_calls = []

            def counting_run_one(example, system_prompt):
                resumed_calls.append(1)
                return _fake_run_one(example, system_prompt)

            trajectory = run(path, counting_run_one)
            # The 10 finished rollouts were replayed, and round 0's saved replies regenerated the same prompts.
            self.assertEqual([t["system_prompt"] for t in trajectory if t["round"] == 0],
                             ["Be careful, attempt 0.", "Be careful, attempt 1."])
            self.assertEqual(next(counter), replies_before + 3)  # only round 1's two replies were new
            full = Checkpoint(path)
            self.assertEqual(len(full.rollouts), 10 + len(resumed_calls))


if __name__ == "__main__":
    unittest.main()

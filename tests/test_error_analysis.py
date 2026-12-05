import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.error_analysis import helped, jaccard, load_scores, noise_floor, trace_sections
from scripts.evaluate_prompts import _hash


def _row(text, repeat, id_, score, **extra):
    return {"prompt_hash": _hash(text), "repeat": repeat, "id": id_,
            "category": id_.rsplit("_", 1)[0], "score": score, **extra}


class ErrorAnalysisTests(unittest.TestCase):
    def test_scores_noise_and_helped(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            methods = {"none": {"system_prompt": ""}, "opro": {"system_prompt": ""},  # identical: merged
                       "two_stage": {"system_prompt": "Act."}}
            (run / "report.json").write_text(json.dumps({"methods": methods}))
            rows = [_row("", 0, "multi_turn_base_1", 0.0), _row("", 1, "multi_turn_base_1", 1.0),
                    _row("", 0, "multi_turn_base_2", 0.0), _row("", 1, "multi_turn_base_2", 0.0),
                    _row("Act.", 0, "multi_turn_base_1", 1.0), _row("Act.", 1, "multi_turn_base_1", 1.0),
                    _row("Act.", 0, "multi_turn_base_2", 0.0), _row("Act.", 1, "multi_turn_base_2", 0.0)]
            (run / "rollouts.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n" + '{"cut')
            scores, _, names = load_scores(run)
        self.assertEqual(set(scores), {"none, opro", "two_stage"})
        self.assertEqual(noise_floor(scores["none, opro"], "multi_turn_base"), (1, 2))
        self.assertEqual(helped(scores, scores["none, opro"], "multi_turn_base"), {"two_stage": {"multi_turn_base_1"}})
        self.assertEqual(jaccard({1, 2}, {2, 3}), 1 / 3)

    def test_labels_are_kept_and_counted(self):
        names = {_hash(""): "none", _hash("Act."): "two_stage"}
        rec = {"Inputs": "i", "Generated Outputs": "o", "Feedback": "f"}
        rows = [_row("", 0, "multi_turn_base_3", 0.0, error_type="multi_turn:instance_state_mismatch", record=rec),
                _row("Act.", 0, "multi_turn_base_3", 0.0, error_type=None, record=rec),
                _row("Act.", 0, "multi_turn_base_4", 1.0, error_type=None, record=rec)]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            lines = trace_sections(rows, names, out)
            self.assertIn("| none | 1 | 0 | 1 |", lines)
            with open(out / "labels.csv", newline="") as f:
                sheet = list(csv.reader(f))
            self.assertEqual(len(sheet), 3)  # header + 2 failures
            sheet[1][4] = "missing_step"
            with open(out / "labels.csv", "w", newline="") as f:
                csv.writer(f).writerows(sheet)
            lines = trace_sections(rows, names, out)  # a rerun must keep the hand labels
            self.assertIn("| none | 1 |", lines)
            self.assertIn("multi_turn_base_3 | two_stage", (out / "to_label.md").read_text())


if __name__ == "__main__":
    unittest.main()

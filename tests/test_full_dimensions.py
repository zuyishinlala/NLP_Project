import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import full_dimensions
from scripts.gepa_optimize import ALL_CATEGORIES


class FullDimensionsTests(unittest.TestCase):
    def test_transfer_only_evaluates(self):
        [(description, argv)] = full_dimensions.commands("transfer", "m", ["opro"], 1, 5)
        self.assertEqual(argv[-8:], ["--model", "m", "--phase", "transfer", "--repeats", "1", "--workers", "5"])

    def test_trained_retrains_on_all_categories_into_new_folders_and_skips_finished(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(full_dimensions, "PROJECT_ROOT", Path(tmp)):
            done = Path(tmp) / "output" / "opro" / "m-all5"
            done.mkdir(parents=True)
            (done / "report.json").write_text("{}")
            steps = full_dimensions.commands("trained", "m", list(full_dimensions.TRAINING), 3, 5)
        names = [d for d, _ in steps]
        self.assertEqual(names, ["train gepa_inspired", "train two_stage", "train gepa_full", "train autoindex",
                                 "evaluate trained"])
        for _, argv in steps[:-1]:
            i = argv.index("--categories")
            self.assertEqual(tuple(argv[i + 1:i + 6]), ALL_CATEGORIES)
            suffix = argv[argv.index("--output-suffix") + 1]
            self.assertTrue(suffix.endswith("-all5"), suffix)  # never the saved runs' folders


if __name__ == "__main__":
    unittest.main()

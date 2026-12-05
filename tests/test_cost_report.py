import unittest

from scripts.cost_report import loop_rollouts, opro_rollouts


class CostReportTests(unittest.TestCase):
    def test_loop_rollouts(self):
        # val 10; round 1: minibatch 16, one candidate screened out (16), one passed (16 + 10),
        # one that failed verification (never run); round 2: minibatch only.
        report = {"history": [{"candidates": [{"minibatch_correct": 3, "screened_out": True},
                                              {"minibatch_correct": 9}, {"error": "bad program"}]},
                              {}]}
        self.assertEqual(loop_rollouts(report, 10), 10 + 16 + 16 + 26 + 16)

    def test_opro_rollouts(self):
        # 20 new prompts: 21 prompts on the 32-example scoring set, then none + 3 finalists on val.
        self.assertEqual(opro_rollouts({"history": [{"new_prompts": 8}, {"new_prompts": 12}]}, 88), 32 * 21 + 88 * 4)


if __name__ == "__main__":
    unittest.main()

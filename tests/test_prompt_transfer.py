import unittest

from scripts.prompt_transfer import transfer_matrix


class FakeAdapter:
    # Each model only scores on examples when the prompt contains its own name.
    def __init__(self, model):
        self.model = model

    def evaluate(self, examples, prompt):
        return [{"category": e["category"], "score": float(self.model in prompt)} for e in examples]


class PromptTransferTests(unittest.TestCase):
    def test_every_prompt_runs_on_every_target_and_saves_after_each(self):
        test = [{"category": "multi_turn_base"}, {"category": "irrelevance"}]
        prompts = {"no prompt": "", "A": "for A", "B": "for B"}
        saves = []
        matrix = transfer_matrix(FakeAdapter, prompts, ["A", "B"], test, on_cell_done=lambda m: saves.append(1))
        self.assertEqual(len(saves), 6)  # one save per (target, prompt) cell
        self.assertEqual(matrix["A"]["A"], {"multi_turn_base": 1.0, "irrelevance": 1.0})
        self.assertEqual(matrix["A"]["B"], {"multi_turn_base": 0.0, "irrelevance": 0.0})
        self.assertEqual(matrix["B"]["no prompt"], {"multi_turn_base": 0.0, "irrelevance": 0.0})
        self.assertEqual(matrix["B"]["B"], {"multi_turn_base": 1.0, "irrelevance": 1.0})

    def test_rerun_skips_finished_cells(self):
        test = [{"category": "multi_turn_base"}, {"category": "irrelevance"}]
        prompts = {"no prompt": "", "A": "for A"}
        finished = {"A": {"no prompt": {"multi_turn_base": 0.5, "irrelevance": 0.5}}}
        made = []

        def make(model):
            made.append(model)
            return FakeAdapter(model)

        matrix = transfer_matrix(make, prompts, ["A"], test, matrix=finished)
        self.assertEqual(matrix["A"]["no prompt"], {"multi_turn_base": 0.5, "irrelevance": 0.5})  # kept, not rerun
        self.assertEqual(matrix["A"]["A"], {"multi_turn_base": 1.0, "irrelevance": 1.0})
        self.assertEqual(transfer_matrix(make, prompts, ["A"], test, matrix=matrix), matrix)
        self.assertEqual(made, ["A"])  # the fully finished second call builds no adapter

    def test_accuracy_covers_the_requested_categories(self):
        test = [{"category": "multi_turn_miss_func"}, {"category": "multi_turn_miss_param"}]
        matrix = transfer_matrix(FakeAdapter, {"A": "for A"}, ["A"], test,
                                 categories=("multi_turn_miss_func", "multi_turn_miss_param"))
        self.assertEqual(matrix["A"]["A"], {"multi_turn_miss_func": 1.0, "multi_turn_miss_param": 1.0})


if __name__ == "__main__":
    unittest.main()

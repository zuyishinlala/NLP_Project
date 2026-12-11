# ARC BFCL Evaluation

Run the official BFCL evaluator with a model hosted by Virginia Tech ARC.

> **Dataset version:** The evaluator in this project uses the dataset packaged
> with `bfcl-eval` (BFCL v4). The `bfcl_dataset/` directory contains BFCL's
> upstream dataset files; it is not a project-authored dataset, and the v4
> evaluator does not read those local files.

## Setup

Create and activate a virtual environment, then install the dependencies:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Create a personal API key at [llm.arc.vt.edu](https://llm.arc.vt.edu) under
**User profile → Settings → Account → API keys**. Add it to a `.env` file in
the project root:

```dotenv
ARC_LLM_API_KEY=your-personal-arc-api-key
```

Keep `.env` private. It is ignored by Git; do not commit or share the key.

## Run the evaluation

Run a limited number of examples per selected category:

```bash
.venv/bin/python main.py --samples 1 --model gpt-oss-120b --workers 1
```

For example, `--samples 3` selects up to three examples from each selected
category. If a category contains fewer examples, the runner uses all available
examples; it never indexes beyond the category's data. Omit `--samples` to run
all examples in each selected category. Repeating the same partial run reuses
already generated responses; add `--overwrite` to generate them again.
ARC HTTP 403 errors (not on the VT VPN) and dropped connections stop generation
and are raised instead of being recorded as wrong model results; rerun the same
command to resume. Other inference failures retain BFCL's per-example handling.

Run the default categories from the bundled BFCL v4 dataset files under
`data/` (all available categories unless you narrow them with `--categories`):

```bash
.venv/bin/python main.py --model gpt-oss-120b --workers 5
```

Choose a subset or another ARC model as needed:

```bash
.venv/bin/python main.py \
  --model DeepSeek-V4.1-Flash \
  --categories live_simple memory web_search \
  --workers 5
```

Evaluate all three example ARC models sequentially on the default categories:

```bash
.venv/bin/python scripts/evaluate_models.py
```

Run all three models on one category at a time:

```bash
.venv/bin/python scripts/evaluate_simple_python.py
.venv/bin/python scripts/evaluate_multiple.py
.venv/bin/python scripts/evaluate_parallel.py
.venv/bin/python scripts/evaluate_irrelevance.py
.venv/bin/python scripts/evaluate_multi_turn_base.py
.venv/bin/python scripts/evaluate_multi_turn_long_context.py
.venv/bin/python scripts/evaluate_multi_turn_miss_func.py
.venv/bin/python scripts/evaluate_multi_turn_miss_param.py
```

The supported model names can change; consult the
[ARC LLM API documentation](https://www.docs.arc.vt.edu/ai/011_llm_api_arc_vt_edu.html).
The evaluator limits workers to 10 to stay within ARC's per-model concurrency
limit.

## Current results

The following BFCL v4 non-live scores are from the saved evaluation outputs.
Each category score covers the full category: 400 `simple_python`, 200
`multiple`, 200 `parallel`, and 240 `irrelevance` examples per model. The
scores are copied from BFCL's generated `data_non_live.csv`.

| Rank | Model | Simple Python | Multiple | Parallel | Irrelevance |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | ARC GLM-5.3 (FC) | 95.00% | 95.00% | 92.00% | 69.58% |
| 2 | ARC DeepSeek-V4.1-Flash (FC) | 94.25% | 92.50% | 91.50% | 72.92% |
| 3 | ARC gpt-oss-120b (FC) | 88.00% | 84.50% | 0.00% | 87.08% |

These are a snapshot of the local results and may change after a new evaluation.

### Multi-turn results

The following BFCL v4 multi-turn scores are from
[data_multi_turn.csv](./bfcl_official_results/score/data_multi_turn.csv).

| Rank | Model | Base | Missing function | Missing parameter | Long context |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | ARC GLM-5.3 (FC) | 73.00% | 56.00% | 57.00% | 65.00% |
| 2 | ARC DeepSeek-V4.1-Flash (FC) | 65.00% | 54.00%* | 50.50% | 58.00% |
| 3 | ARC gpt-oss-120b (FC) | 64.00% | 52.50% | 51.00% | 54.50% |

\* Rerun on 2026-12-03. The first run scored 23.50% because 103 of 200
examples hit a dropped connection and were recorded as wrong; the rerun had no
inference errors. Ranks are by the mean of the four columns (GLM-5.3 62.75%,
DeepSeek-V4.1-Flash 56.88%, gpt-oss-120b 55.50%).

### Use a custom dataset

Pass `--dataset-dir` with a BFCL v4 data directory. It must contain prompt
files named `BFCL_v4_<category>.json` and, for scored categories other than
`irrelevance`, matching answer files under `possible_answer/`:

```text
/path/to/custom-bfcl-data/
├── BFCL_v4_simple_python.json
├── BFCL_v4_multiple.json
└── possible_answer/
    ├── BFCL_v4_simple_python.json
    └── BFCL_v4_multiple.json
```

For example:

```bash
.venv/bin/python main.py \
  --dataset-dir /path/to/custom-bfcl-data \
  --categories simple_python multiple \
  --model gpt-oss-120b
```

The custom data and answer files must follow the installed BFCL evaluator's
v4 schema. The local BFCL v3 files are not directly compatible with this v4
runner.

BFCL writes generated responses and scores to `bfcl_official_results/`. Small
sample runs can produce official per-category scores, but BFCL may be unable to
calculate leaderboard latency statistics when a category has only one sample.

## Optimize a system prompt by reflection

`scripts/gepa_optimize.py` improves a system prompt for `multi_turn_base` and
`irrelevance`. Each category is split with a fixed seed into 40% train, 20%
validation, and 40% held-out test. Each round runs the current best prompt on a
train minibatch, gives the failure traces and BFCL's checker messages to a
reflection model, which proposes K new prompts (using
[GEPA](https://github.com/gepa-ai/gepa)'s reflection template). Every train
rollout goes into a replay buffer tagged with the prompt that produced it, and
each reflection also sees `--replay-size` rollouts from earlier prompts, so the
proposer learns from off-policy data as well as the current prompt's failures
(`--replay-size 0` turns this off). Each candidate is first rerun on the same
train minibatch, and only candidates that get more examples right than the
current prompt are scored on validation, which skips some of the expensive
validation runs. The validation score is the mean per-category accuracy, minus
an optional penalty for each category that drops below the no-prompt baseline.
A candidate replaces the best prompt only if it beats it by more than
`--promotion-margin` (default 0.02, about 2 more correct validation examples in
either category), so small-sample noise is not promoted.

```text
BFCL questions (multi_turn_base + irrelevance)
    │
    ├── TRAIN 40%   seen by the reflection model
    ├── VAL   20%   only used to score candidates
    └── TEST  40%   used once, at the end

Start:
    no prompt → score on VAL → this is the first "best"

Repeat --rounds times (default 5):

    1. Run best prompt on --minibatch-size TRAIN questions (default 16)
           │
           ├── collect current failures   (none → skip to next round)
           ├── sample --replay-size rollouts made by EARLIER prompts
           └── save these TRAIN rollouts to the replay buffer

    2. Reflection model reads:
           best prompt
           current failures (inputs, model output, BFCL checker feedback)
           replayed rollouts (each with the prompt used and its score)
           → writes --candidates new prompts (default 3)

    3. Quick screen: rerun each candidate on the same TRAIN questions
           not more correct than best → discard

    4. Run surviving candidates on all VAL questions
           score = mean accuracy − --regression-penalty × drop below baseline

    5. Top candidate's score > best score + --promotion-margin (default 0.02)?
           yes → new best prompt
           no  → keep old best

Final:
    TEST with no prompt  vs.  TEST with best prompt
    → output/<model>/report.json and output/<model>/log.txt
```

```bash
.venv/bin/python -m scripts.gepa_optimize --model GLM-5.3 --rounds 5 --candidates 3 --regression-penalty 0.5
```

The held-out test split is evaluated only once, at the end, for both the
best prompt and the no-prompt baseline. The results, including every round's
candidates, go to `output/<model>/report.json`, and everything printed during the
run (also shown in the terminal) goes to `output/<model>/log.txt`. A new run for
the same model overwrites both. A custom
system prompt is not the official BFCL setup, so report these scores separately
from the leaderboard numbers above.

### Full GEPA search

`scripts/gepa_full.py` uses the same split, BFCL scoring, reflection model call,
and final test comparison, but replaces the loop above with `gepa.optimize()`.
Instead of one best prompt, it keeps a Pareto set: any prompt that is best on at
least one validation question. It picks the next prompt to improve from that
set, accepts a new prompt only if it does better on the same train minibatch,
and can merge two prompts (`--no-merge` turns this off). It has no replay
buffer, regression penalty, or promotion margin. It runs until `--budget`
rollouts are used. The default of 1300 is about what one default
`gepa_optimize.py` run uses, so the two methods can be compared at equal cost.

```bash
.venv/bin/python -m scripts.gepa_full --model GLM-5.3
```

Results go to `output/<model>-gepa/report.json`. GEPA's
checkpoint is saved in `output/<model>-gepa/gepa_state/`, so running the same
command again after a crash resumes the search instead of starting over.

### AutoIndex-inspired extensions

Two extensions adapt ideas from [AutoIndex](https://arxiv.org/abs/2607.18603)
onto the same 40/20/40 split and BFCL scoring:

1. **Decoupled Diagnose → Synthesize reflection (`--two-stage`)** in
   `scripts/gepa_optimize.py`: separates error clustering (Analysis step, seeing
   sanitized multi-turn logs without BFCL's `handler_log` wrappers) from prompt
   rewriting (Synthesis step, seeing only the diagnosis and current prompt), with
   optional `--max-prompt-chars` length capping to prevent prompt bloat. Writes
   to `output/<model>-two-stage/`:

```bash
.venv/bin/python -m scripts.gepa_optimize --model GLM-5.3 --two-stage --max-prompt-chars 4000 --regression-penalty 0.5
```

2. **Executable input-representation programs (`scripts/autoindex_optimize.py`)**:
   keeps the model (and optionally a GEPA-optimized system prompt via
   `--seed-prompt-from`) fixed and searches over deterministic Python programs
   defining `transform_tools(tools)` and `transform_observation(result, tool_name)`.
   Candidate programs are AST-checked, sandboxed, and dry-run verified against
   BFCL's schema invariants (exact tool names, parameter keys, types, enums, and
   `required` sets) before spending any API rollouts, and also track average tool
   schema character count before/after transformation. Writes `program.py`,
   `report.json`, and `log.txt` to `output/<model>-autoindex/` (or
   `output/<model>-autoindex-layered/` when `--seed-prompt-from` is set, and
   `output/<model>-autoindex-transfer/` when `--eval-program` is set):

```bash
# Layer onto an existing GEPA prompt (or omit --seed-prompt-from for baseline)
.venv/bin/python -m scripts.autoindex_optimize \
  --model GLM-5.3 \
  --seed-prompt-from output/GLM-5.3/report.json \
  --regression-penalty 0.5

# Test cross-model transfer of a learned program on held-out test
.venv/bin/python -m scripts.autoindex_optimize \
  --model GLM-5.3 \
  --eval-program output/DeepSeek-V4.1-Flash-autoindex/program.py

# Keep runs seeded from different prompts apart (default folder is -autoindex-layered)
.venv/bin/python -m scripts.autoindex_optimize \
  --model GLM-5.3 \
  --seed-prompt-from output/GLM-5.3-gepa/report.json \
  --output-suffix=-autoindex-on-gepa
```

3. **Joint full GEPA + representation program (`scripts/gepa_full.py --with-program`)**:
   each GEPA candidate is a system prompt plus a representation program. GEPA's
   round-robin selector updates one at a time: the prompt with GEPA's usual
   reflection, the program with the AutoIndex Diagnose → Synthesize steps (a
   program that fails the dry-run check is discarded before any rollout). The
   Pareto set and merging cover both parts. Writes `report.json`, `program.py` and
   `gepa_state/` to `output/<model>-gepa-autoindex/`:

```bash
.venv/bin/python -m scripts.gepa_full --model GLM-5.3 --with-program
```

### GEPA-inspired results (`gepa_optimize.py`)

These numbers come from `scripts/gepa_optimize.py` (the reflective hill climbing
above), not the full GEPA search. Each model was optimized with the
`gepa_optimize` command above (5 rounds, 3 candidates, replay
size 8, regression penalty 0.5), using the same model as the reflection model.
Test is the held-out split: 80 `multi_turn_base` and 96 `irrelevance` examples.
Each model's best prompt and full history are in its `report.json`, and the run
log is in `log.txt`: [GLM-5.3](./output/GLM-5.3/),
[DeepSeek-V4.1-Flash](./output/DeepSeek-V4.1-Flash/), and
[gpt-oss-120b](./output/gpt-oss-120b/).

GEPA-inspired test accuracy:

| Model | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 75.00% → 78.75% | 75.00% → 90.62% |
| ARC DeepSeek-V4.1-Flash (FC) | 65.00% → 80.00% | 81.25% → 92.71% |
| ARC gpt-oss-120b (FC) | 66.25% → 66.25% | 90.62% → 90.62% |

GEPA-inspired validation accuracy, which chose the best prompt:

| Model | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 75.00% → 80.00% | 72.92% → 89.58% |
| ARC DeepSeek-V4.1-Flash (FC) | 60.00% → 72.50% | 79.17% → 91.67% |
| ARC gpt-oss-120b (FC) | 55.00% → 55.00% | 93.75% → 93.75% |

- **DeepSeek-V4.1-Flash** improved on both categories (+12 and +11 correct test
  examples), well beyond sampling noise.
- **GLM-5.3** improved on irrelevance (+15 examples). Its multi-turn gain (+3
  examples) is within sampling noise.
- **gpt-oss-120b** did not improve: no candidate was promoted, so the optimized
  prompt is empty. As the reflection model, it copied the trace log format into
  its candidates and told the model to write tool calls as JSON text instead of
  native function calls, which dropped multi-turn accuracy to as low as 0%.
- Both successful prompts add the same irrelevance rule (only call a function
  that can actually fulfil the request), but their multi-turn rules point in
  opposite directions: GLM-5.3's prompt asks for fewer calls (no extra status
  checks or verification), while DeepSeek's asks it to finish the whole task
  and verify the result. Each prompt fixes its own model's mistakes, so a
  prompt optimized for one model should not be assumed to help another.

### Full GEPA results (`gepa_full.py`)

These numbers come from `scripts/gepa_full.py` (`gepa.optimize()`). Each model was optimized with `scripts.gepa_full` at the default budget of 1300
rollouts (each run used 1312–1408), using the same model as the reflection model.
The reflection prompt now forbids output-format rules, JSON layouts, and tool-call
examples: an earlier run without this rule produced prompts that made
gpt-oss-120b and GLM-5.3 write tool calls as JSON text that BFCL never executed,
so their multi-turn accuracy collapsed. The `gepa_optimize.py` results above were
produced before this rule was added. Each model's best prompt and every
candidate are in its `report.json`: [GLM-5.3](./output/GLM-5.3-gepa/),
[DeepSeek-V4.1-Flash](./output/DeepSeek-V4.1-Flash-gepa/), and
[gpt-oss-120b](./output/gpt-oss-120b-gepa/).

Full GEPA test accuracy (same 80 `multi_turn_base` and 96 `irrelevance` examples):

| Model | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 72.50% → 85.00% | 75.00% → 83.33% |
| ARC DeepSeek-V4.1-Flash (FC) | 70.00% → 77.50% | 82.29% → 95.83% |
| ARC gpt-oss-120b (FC) | 70.00% → 68.75% | 89.58% → 92.71% |

Full GEPA validation accuracy, which chose the best prompt:

| Model | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 65.00% → 85.00% | 75.00% → 87.50% |
| ARC DeepSeek-V4.1-Flash (FC) | 60.00% → 72.50% | 77.08% → 89.58% |
| ARC gpt-oss-120b (FC) | 47.50% → 70.00% | 91.67% → 95.83% |

- The no-prompt baseline differs between runs by a few points (for example,
  gpt-oss-120b multi-turn test is 66.25% above and 70.00% here), so compare the
  gain over each run's own baseline, not the absolute numbers.
- **GLM-5.3** improved on both categories (+10 and +8 correct test examples). Its
  multi-turn gain is larger than `gepa_optimize.py`'s (+3), its irrelevance gain
  smaller (+15 there). Its best prompt is long (12,815 characters).
- **DeepSeek-V4.1-Flash** improved on both categories (+6 and +13 examples),
  about the same overall gain as `gepa_optimize.py` (+12 and +11).
- **gpt-oss-120b** improved strongly on validation (+9 multi-turn examples) but
  not on test (−1 and +3 examples). With 8 full validation runs to choose from,
  the best prompt fits the 88 validation questions rather than the task.
- At equal cost, neither search method is clearly better: the differences are
  within a few test examples and each method was run with one seed.

#### gpt-oss-120b with DeepSeek-V4.1-Flash as the reflection model

To test whether gpt-oss-120b failed because it writes weak prompts as the
reflection model, it was optimized again with DeepSeek-V4.1-Flash rewriting the
prompt (1328 rollouts, 8 full validation runs). Results are in
[output/gpt-oss-120b-gepa-reflect-DeepSeek/](./output/gpt-oss-120b-gepa-reflect-DeepSeek/).

```bash
.venv/bin/python -m scripts.gepa_full --model gpt-oss-120b --reflection-model DeepSeek-V4.1-Flash
```

| Reflection model | Split | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | --- | ---: | ---: |
| gpt-oss-120b | Test | 70.00% → 68.75% | 89.58% → 92.71% |
| DeepSeek-V4.1-Flash | Test | 70.00% → 76.25% | 88.54% → 93.75% |
| gpt-oss-120b | Validation | 47.50% → 70.00% | 91.67% → 95.83% |
| DeepSeek-V4.1-Flash | Validation | 52.50% → 62.50% | 93.75% → 97.92% |

- With DeepSeek writing the prompt, gpt-oss-120b improved on both test
  categories (+5 and +5 correct examples, against −1 and +3), and the
  validation and test gains agree instead of the earlier overfitting.
- Re-running the test split with the same prompt moved multi-turn accuracy by
  3–5 examples, so the test split was evaluated a second time to check this gain.

Second, independent test evaluation of the same two prompts on gpt-oss-120b
(results in [output/prompt_transfer.json](./output/prompt_transfer.json)):

```bash
.venv/bin/python -m scripts.prompt_transfer --models gpt-oss-120b --prompts "no prompt" gpt-oss-120b-by-DeepSeek
```

| Test run | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| First (end of the GEPA run) | 70.00% → 76.25% (+5) | 88.54% → 93.75% (+5) |
| Second | 71.25% → 76.25% (+4) | 90.62% → 93.75% (+3) |

- The gain reproduced on both categories (+7 examples, against +10 the first
  time). The optimized prompt scored exactly the same both times; only the
  no-prompt baseline moved.
- This shows the gain is not luck of one test evaluation. It does not show that
  a new GEPA search would find an equally good prompt, which needs runs with
  other seeds. The gain is a few examples per category, so it is a small,
  consistent improvement, not a large one.
- Three later repeats of the same prompt on the same split did not reproduce the
  multi-turn gain (65.00–70.00%, see
  [Repeated test evaluation](#repeated-test-evaluation-evaluate_promptspy)).

### Two-stage Diagnose → Synthesize results (`gepa_optimize.py --two-stage`)

Each model ran 5 rounds, 3 candidates, replay size 8, regression penalty 0.5,
`--two-stage`, and `--max-prompt-chars 4000`, using the same model for both
Diagnosis and Synthesis. Reports and logs are in
[GLM-5.3-two-stage](./output/GLM-5.3-two-stage/),
[DeepSeek-V4.1-Flash-two-stage](./output/DeepSeek-V4.1-Flash-two-stage/), and
[gpt-oss-120b-two-stage](./output/gpt-oss-120b-two-stage/).

Two-stage test accuracy (same 80 `multi_turn_base` and 96 `irrelevance` examples):

| Model | Prompt chars | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: | ---: |
| ARC GLM-5.3 (FC) | 2,593 | 81.25% → 73.75% | 75.00% → 89.58% |
| ARC DeepSeek-V4.1-Flash (FC) | 3,728 | 71.25% → 82.50% | 80.21% → 90.62% |
| ARC gpt-oss-120b (FC) | 1,989 | 71.25% → 68.75% | 89.58% → 83.33% |

Two-stage validation accuracy:

| Model | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 65.00% → 70.00% | 72.92% → 91.67% |
| ARC DeepSeek-V4.1-Flash (FC) | 62.50% → 77.50% | 75.00% → 89.58% |
| ARC gpt-oss-120b (FC) | 52.50% → 65.00% | 93.75% → 89.58% |

- **DeepSeek-V4.1-Flash** achieved its highest multi-turn test accuracy across
  all methods (**82.50%**, confirmed at **83.75% / 93.75%** on an independent
  test rerun in `DeepSeek-V4.1-Flash-autoindex-layered`), with a 3,728-char
  prompt (less than half of full GEPA's 8,599 chars). Rounds 2–4 rejected 9
  bloated rewrites (`4,093–5,088 > 4,000` chars) at zero rollout cost.
- **GLM-5.3** matched single-stage irrelevance (**+14.58pp**) at 2,593 chars
  (5× shorter than full GEPA's 12,815 chars), while multi-turn regressed from an
  unusually high baseline sample (`81.25%` vs `72.50%–75.00%` in prior runs).
- **gpt-oss-120b** eliminated the 0% trace-format collapse and promoted in Round
  1 (+12.50pp val multi-turn), but still overfit the 88 validation questions
  (dropping on test).

### AutoIndex representation program results (`autoindex_optimize.py`)

Standalone runs searched over executable `transform_tools` +
`transform_observation` Python modules (3 rounds, 3 candidates, regression
penalty 0.5, no system prompt). The layered run initialized from DeepSeek's
winning two-stage prompt. Cross-model transfer runs evaluated a learned
`program.py` directly on another model's held-out test split with no system
prompt and zero retraining.

Held-out test accuracy (same 80 `multi_turn_base` and 96 `irrelevance` examples):

| Setup | Target model | Source program | Avg test tool chars | Multi-turn base (base → program) | Irrelevance (base → program) |
| --- | --- | --- | ---: | ---: | ---: |
| Standalone | ARC DeepSeek-V4.1-Flash | [DeepSeek](./output/DeepSeek-V4.1-Flash-autoindex/program.py) | 11,188 → 13,422 | 70.00% → 65.00% | 77.08% → 88.54% |
| Standalone | ARC gpt-oss-120b | [gpt-oss-120b](./output/gpt-oss-120b-autoindex/program.py) | 11,188 → 11,182 | 65.00% → 67.50% | 90.62% → 89.58% |
| Standalone | ARC GLM-5.3 | [GLM-5.3](./output/GLM-5.3-autoindex/program.py) | 11,188 → 13,442 | 75.00% → 76.25% | 77.08% → **92.71%** |
| Layered (on full GEPA prompt) | ARC GLM-5.3 | [GLM-5.3](./output/GLM-5.3-autoindex-on-gepa/program.py) | 11,188 → 16,955 | 87.50% → 85.00% | 87.50% → 92.71% |
| Layered (on full GEPA prompt) | ARC DeepSeek-V4.1-Flash | [DeepSeek](./output/DeepSeek-V4.1-Flash-autoindex-on-gepa/program.py) | 11,188 → 14,044 | 80.00% → 78.75% | 94.79% → 95.83% |
| Layered (on full GEPA prompt) | ARC gpt-oss-120b | [none promoted](./output/gpt-oss-120b-autoindex-on-gepa/report.json) | 11,188 → 11,188 | 76.25% → 76.25% | 93.75% → 93.75% |
| Layered (on two-stage prompt) | ARC DeepSeek-V4.1-Flash | [none promoted](./output/DeepSeek-V4.1-Flash-autoindex-layered/report.json) | 11,188 → 11,188 | 83.75% → 83.75% | 93.75% → 93.75% |
| Cross-model transfer | ARC GLM-5.3 | [DeepSeek](./output/GLM-5.3-autoindex-transfer/report.json) | 11,188 → 13,422 | **72.50% → 81.25%** | **76.04% → 86.46%** |
| Cross-model transfer | ARC gpt-oss-120b | [DeepSeek](./output/gpt-oss-120b-autoindex-transfer/report.json) | 11,188 → 13,422 | 68.75% → 66.25% | **90.62% → 93.75%** |
| Cross-model transfer | ARC DeepSeek-V4.1-Flash | [gpt-oss-120b](./output/DeepSeek-V4.1-Flash-autoindex-transfer/report.json) | 11,188 → 11,182 | 70.00% → 67.50% | 77.08% → 79.17% |

- **Strong cross-model transfer of DeepSeek's scope-aware program:** DeepSeek's
  learned [program.py](./output/DeepSeek-V4.1-Flash-autoindex/program.py) strips
  Python-syntax boilerplate, prepends `[scope: parameterized lookup]` /
  `[scope: action]` + `[requires: ...]` tags to tool descriptions, and wraps
  multi-turn observations in canonical `{"ok", "data", "error"}` envelopes with
  prerequisite hints. Transferred zero-shot with **no system prompt** onto
  **GLM-5.3**, it boosted both categories (**+8.75pp** multi-turn, **+10.42pp**
  irrelevance) without a single GLM optimization rollout. Transferred onto
  **gpt-oss-120b**, it reached **93.75%** irrelevance (its highest irrelevance
  score across all methods).
- **Standalone vs. layered:** On `gpt-oss-120b`, standalone AutoIndex was the
  only method optimized with gpt-oss itself as the reflection model to improve
  held-out multi-turn accuracy (`65.00% → 67.50%`); full GEPA with DeepSeek as
  the reflection model improved it more (+5 and +4 examples over two test runs, see
  [above](#gpt-oss-120b-with-deepseek-v41-flash-as-the-reflection-model)),
  learning a minimal whitespace-compacting + key-sorting + `{"tool", "result"}`
  envelope transform ([program.py](./output/gpt-oss-120b-autoindex/program.py)).
  Layering on top of DeepSeek's already-strong two-stage prompt (`83.75% /
  93.75%`) yielded no further promotion, suggesting input-representation programs
  and system prompts overlap substantially on `multi_turn_base` + `irrelevance`
  while representation programs transfer much better across models.
- **Layered on full GEPA prompts:** with each model's full GEPA prompt fixed
  ("base" in those rows is that prompt with no program), the program search
  raised irrelevance a little and lowered multi-turn a little on GLM-5.3 and
  DeepSeek, and kept no program for gpt-oss-120b.
- These are single test runs. The [repeated test runs](#repeated-test-evaluation-evaluate_promptspy)
  below supersede them: there, no gpt-oss-120b method improves multi-turn
  significantly, and the GLM-5.3 transfer gain on multi-turn does not reproduce.

#### Joint full GEPA + program results (`gepa_full.py --with-program`)

Default budget (1300 rollouts), each model as its own reflection model. Prompts
and programs are in `output/<model>-gepa-autoindex/` (logs and `gepa_state/`
are not committed).

| Model | Program kept | Prompt chars | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | --- | ---: | ---: | ---: |
| ARC GLM-5.3 | identity (prompt only) | 4,853 | 75.00% → 83.75% | 73.96% → 87.50% |
| ARC DeepSeek-V4.1-Flash | [custom](./output/DeepSeek-V4.1-Flash-gepa-autoindex/program.py) | 3,683 | 61.25% → 76.25% | 79.17% → 95.83% |
| ARC gpt-oss-120b | [custom](./output/gpt-oss-120b-gepa-autoindex/program.py) | 6,896 | 67.50% → 73.75% | 91.67% → 90.62% |

## Optimize a system prompt with OPRO

`scripts/opro_optimize.py` searches for a system prompt with
[OPRO](https://arxiv.org/abs/2309.03409) (Yang et al., 2023) instead of
reflection. It uses the same categories, splits, BFCL scoring and score
formula as the GEPA script, so the two methods can be compared directly. The
difference is what the optimizer model sees: GEPA reads individual failure
traces and checker messages, while OPRO sees only earlier prompts and their
scores, plus a few task examples.

```text
Start:
    pick a fixed scoring set: --score-per-category TRAIN questions per category (default 16)
    no prompt → score on the scoring set → first entry in the trajectory

Repeat --rounds times (default 5):

    1. Meta-prompt = top --max-history prompts with scores, lowest first (default 20)
                   + --exemplars TRAIN questions with expected behavior (default 3)
    2. Optimizer model writes --candidates new prompts at temperature 1 (default 8)
    3. Score each new prompt on the scoring set and add it to the trajectory

Final:
    top --finalists train-scored prompts (default 3) → score on VAL
    best VAL score > no prompt + --promotion-margin (default 0.02)? → chosen prompt
    TEST with no prompt  vs.  TEST with chosen prompt
    → output/opro/<model>/report.json and output/opro/<model>/log.txt
```

```bash
.venv/bin/python -m scripts.opro_optimize --model GLM-5.3 --rounds 5 --candidates 8 --regression-penalty 0.5
```

With the defaults, each round scores 8 prompts on 32 questions (256 rollouts),
which is more than a GEPA round, so start with fewer rounds or candidates.
Results are written under `output/opro/` and never overwrite the GEPA results
in `output/<model>/`.

Every finished rollout and optimizer reply is saved immediately to
`output/opro/<model>/checkpoint.jsonl`. If the run stops (for example, the VPN
drops), rerun the same command: saved work is replayed instead of sent to ARC
again, and the replayed replies regenerate the same candidate prompts, so the
run continues where it stopped. Only rollouts that were in flight are redone.
To start over, delete `output/opro/<model>/`.

### OPRO results

Each model was optimized with 5 rounds, 4 candidates per round, regression
penalty 0.5, and itself as the optimizer model. Each model's best prompt and
full trajectory are in `output/opro/<model>/report.json`; logs and checkpoints
are not committed. Test is the same held-out split as GEPA: 80
`multi_turn_base` and 96 `irrelevance` examples.

| Model | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 77.50% → 80.00% | 73.96% → 91.67% |
| ARC DeepSeek-V4.1-Flash (FC) | 63.75% → 73.75% | 78.12% → 93.75% |
| ARC gpt-oss-120b (FC) | 73.75% → 73.75% | 88.54% → 88.54% |

Validation accuracy, which chose the final prompt:

| Model | Multi-turn base (no prompt → optimized) | Irrelevance (no prompt → optimized) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 65.00% → 75.00% | 70.83% → 89.58% |
| ARC DeepSeek-V4.1-Flash (FC) | 57.50% → 77.50% | 75.00% → 89.58% |
| ARC gpt-oss-120b (FC) | 55.00% → 55.00% | 93.75% → 93.75% |

Optimized test accuracy, GEPA-inspired vs. OPRO:

| Model | Multi-turn base (GEPA-inspired / OPRO) | Irrelevance (GEPA-inspired / OPRO) |
| --- | ---: | ---: |
| ARC GLM-5.3 (FC) | 78.75% / 80.00% | 90.62% / 91.67% |
| ARC DeepSeek-V4.1-Flash (FC) | 80.00% / 73.75% | 92.71% / 93.75% |
| ARC gpt-oss-120b (FC) | 66.25% / 73.75% | 90.62% / 88.54% |

- Both methods give GLM-5.3 and DeepSeek-V4.1-Flash the same large
  irrelevance gain (+15 to +17 test examples), and both prompts add the rule to
  call a function only when it fits the request.
- Only DeepSeek-V4.1-Flash gains clearly on multi-turn, and more with GEPA
  (+12 examples) than with OPRO (+8). GEPA's optimizer reads individual failure
  traces, while OPRO's sees only prompts and scores, which may matter for
  multi-turn errors such as wrong arguments or missing steps. With 80 test
  examples this difference is suggestive, not conclusive.
- gpt-oss-120b did not improve with either method: no OPRO candidate beat the
  no-prompt baseline on validation, and its own candidates' train scores fell
  from 0.78 in round 0 to 0.53 in later rounds. Its two rows above are both
  no-prompt scores.
- No-prompt test accuracy varies between the GEPA and OPRO runs on the same
  split (for example, gpt-oss-120b multi-turn 66.25% vs. 73.75%), so
  differences of a few examples between the methods are within run-to-run
  noise. As with GEPA, report these scores separately from the
official leaderboard numbers.

## Repeated test evaluation (`evaluate_prompts.py`)

Rollouts vary between runs even at temperature 0.001, so one test run cannot
separate methods that differ by a few examples. `scripts/evaluate_prompts.py`
reruns the same held-out test split (80 `multi_turn_base`, 96 `irrelevance`)
for every saved method, without rerunning any optimization:

```bash
.venv/bin/python -m scripts.evaluate_prompts --model GLM-5.3 --repeats 3 --workers 3
# Only some methods (plus "none", which the sign tests need):
.venv/bin/python -m scripts.evaluate_prompts --model GLM-5.3 --methods gepa_full opro
```

Each finished rollout is appended to `output/eval/<model>/rollouts.jsonl`, so
rerunning the command after a dropped connection redoes only the rollouts in
flight. Methods with the same prompt and program share rollouts. The report is
`output/eval/<model>/report.json`.

Methods (each a system prompt plus an optional representation program):

| Method | Source |
| --- | --- |
| `none` | No system prompt |
| `bfcl` | BFCL's own hand-written prompt (classic style, minus its call-format parts) |
| `gepa_inspired` | `output/<model>/` |
| `gepa_full` | `output/<model>-gepa/` |
| `opro` | `output/opro/<model>/` |
| `two_stage` | `output/<model>-two-stage/` |
| `autoindex` | `output/<model>-autoindex/`: program only |
| `autoindex_transfer` | `output/<model>-autoindex-transfer/`: another model's program |
| `autoindex_on_two_stage` | `output/<model>-autoindex-layered/`: two-stage prompt + program |
| `autoindex_on_gepa` | `output/<model>-autoindex-on-gepa/`: full GEPA prompt + program |
| `gepa_autoindex` | `output/<model>-gepa-autoindex/`: joint prompt + program search |
| `gepa_full_reflect_deepseek` | `output/<model>-gepa-reflect-DeepSeek/` (gpt-oss-120b only) |

A method whose search kept the identity program is scored as its prompt alone,
so it is listed under "prompt". Each cell is mean ± sample standard deviation
of test accuracy over 3 repeats, then a paired two-sided sign test against
`none` over examples, each scored by its mean across repeats: examples better
(+) and worse (−) than `none`, and p. **Bold**: p < 0.05.

**ARC GLM-5.3 (FC)**

| Method | Group | Multi-turn base | Irrelevance |
| --- | --- | ---: | ---: |
| none | prompt | 79.58% ± 1.44 | 76.04% ± 2.08 |
| bfcl | prompt | 75.42% ± 1.91 (3+/10−, p=0.092) | 76.39% ± 1.20 (6+/6−, p=1.000) |
| gepa_inspired | prompt | 78.75% ± 2.17 (9+/10−, p=1.000) | **90.28% ± 0.60 (17+/0−, p<0.001)** |
| gepa_full | prompt | 84.17% ± 1.91 (12+/7−, p=0.359) | **84.03% ± 1.20 (12+/3−, p=0.035)** |
| opro | prompt | 75.83% ± 1.91 (7+/11−, p=0.481) | **91.32% ± 0.60 (17+/0−, p<0.001)** |
| two_stage | prompt | **72.92% ± 1.44 (3+/15−, p=0.008)** | **90.62% ± 1.04 (17+/0−, p<0.001)** |
| gepa_autoindex | prompt | 85.42% ± 1.44 (13+/5−, p=0.096) | **86.81% ± 0.60 (14+/0−, p<0.001)** |
| autoindex | program | 80.83% ± 1.44 (8+/4−, p=0.388) | **93.06% ± 0.60 (19+/0−, p<0.001)** |
| autoindex_transfer | program | 79.17% ± 0.72 (7+/8−, p=1.000) | **85.07% ± 1.20 (11+/0−, p<0.001)** |
| autoindex_on_gepa | program | 85.42% ± 0.72 (12+/4−, p=0.077) | **92.01% ± 0.60 (18+/0−, p<0.001)** |

**ARC DeepSeek-V4.1-Flash (FC)**

| Method | Group | Multi-turn base | Irrelevance |
| --- | --- | ---: | ---: |
| none | prompt | 67.08% ± 2.60 | 77.78% ± 1.20 |
| bfcl | prompt | 67.50% ± 5.73 (12+/13−, p=1.000) | **88.54% ± 2.08 (18+/1−, p<0.001)** |
| gepa_inspired | prompt | **80.83% ± 1.91 (22+/3−, p<0.001)** | **92.01% ± 0.60 (21+/0−, p<0.001)** |
| gepa_full | prompt | **80.42% ± 1.44 (25+/6−, p<0.001)** | **94.79% ± 1.04 (22+/0−, p<0.001)** |
| opro | prompt | **76.67% ± 1.91 (23+/10−, p=0.035)** | **94.10% ± 0.60 (21+/0−, p<0.001)** |
| two_stage, autoindex_on_two_stage | prompt | **84.17% ± 1.91 (27+/6−, p<0.001)** | **93.40% ± 0.60 (21+/0−, p<0.001)** |
| gepa_autoindex | program | **78.75% ± 2.17 (24+/5−, p<0.001)** | **95.14% ± 0.60 (22+/0−, p<0.001)** |
| autoindex | program | 69.58% ± 1.44 (16+/11−, p=0.442) | **87.50% ± 1.04 (15+/2−, p=0.002)** |
| autoindex_transfer | program | 64.58% ± 0.72 (8+/13−, p=0.383) | 79.51% ± 1.20 (7+/4−, p=0.549) |
| autoindex_on_gepa | program | **80.00% ± 1.25 (24+/10−, p=0.024)** | **95.83% ± 0.00 (22+/0−, p<0.001)** |

**ARC gpt-oss-120b (FC)**

| Method | Group | Multi-turn base | Irrelevance |
| --- | --- | ---: | ---: |
| none, gepa_inspired, opro | prompt | 67.08% ± 1.91 | 88.54% ± 1.04 |
| bfcl | prompt | 67.08% ± 2.60 (15+/15−, p=1.000) | 92.71% ± 1.04 (7+/2−, p=0.180) |
| gepa_full, autoindex_on_gepa | prompt | 68.33% ± 4.73 (15+/13−, p=0.851) | **93.75% ± 1.04 (9+/0−, p=0.004)** |
| gepa_full_reflect_deepseek | prompt | 67.50% ± 2.50 (18+/12−, p=0.362) | 92.71% ± 0.00 (7+/1−, p=0.070) |
| two_stage | prompt | 68.75% ± 2.50 (14+/11−, p=0.690) | 84.72% ± 0.60 (3+/6−, p=0.508) |
| gepa_autoindex | program | 72.08% ± 1.91 (19+/10−, p=0.136) | **92.71% ± 1.04 (8+/1−, p=0.039)** |
| autoindex | program | 68.75% ± 1.25 (10+/8−, p=0.815) | 90.62% ± 0.00 (5+/1−, p=0.219) |
| autoindex_transfer | program | 66.67% ± 4.73 (9+/7−, p=0.804) | **94.44% ± 0.60 (8+/0−, p=0.008)** |

Rows that share a line had identical prompts and programs (gpt-oss-120b's
GEPA-inspired and OPRO searches kept the empty prompt).

`gepa_full_reflect_deepseek` (gpt-oss-120b with DeepSeek writing the prompt)
scored 76.25% multi-turn in both earlier test runs
([above](#gpt-oss-120b-with-deepseek-v41-flash-as-the-reflection-model)), but
65.00%, 67.50% and 70.00% in these three repeats, with the same prompt and test
split. Over all five runs its multi-turn gain over `none` is not established;
its irrelevance gain (92.71%) is consistent but not significant here (p=0.070).

- **Irrelevance gains are real.** Almost every optimized method beats `none`
  significantly, with at most a few examples getting worse. The largest means
  are DeepSeek `autoindex_on_gepa` (95.83%), gpt-oss-120b `autoindex_transfer`
  (94.44%) and GLM-5.3 `autoindex` (93.06%).
- **Multi-turn gains depend on the model.** DeepSeek-V4.1-Flash gains
  significantly with every reflection-based prompt (+10 to +17 points), most
  with two-stage. On GLM-5.3 the best methods (`gepa_autoindex`,
  `autoindex_on_gepa`, `gepa_full`, 84–85%) are not significant, and two-stage
  significantly hurts. On gpt-oss-120b nothing is significant; the joint search
  is closest (72.08%, p=0.136).
- **Adding a program to a full GEPA prompt** helps GLM-5.3 on irrelevance
  (84.03% → 92.01%), roughly ties on DeepSeek, and found no program for
  gpt-oss-120b. Programs alone and transferred programs mostly help irrelevance only.
- The sign tests compare each method with `none`, not with each other; a claim
  that one optimizer beats another needs a direct paired test. Each optimizer
  was also run with one seed.

### Error analysis (`error_analysis.py`)

The repeated runs keep only scores. To see why rollouts fail, add `--traces` to a run that adds a repeat:
the scores still go to `output/eval/<model>/`, and each new rollout is also saved with its trace and BFCL
error type to `output/eval/<model>-traces/rollouts.jsonl`. For example, a 5th repeat of two methods on
multi-turn only:

```bash
.venv/bin/python -m scripts.evaluate_prompts --model DeepSeek-V4.1-Flash --traces --repeats 5 \
    --categories multi_turn_base --methods two_stage gepa_full
.venv/bin/python -m scripts.error_analysis --model DeepSeek-V4.1-Flash
```

`error_analysis.py` makes no model calls. It writes `output/error_analysis/<model>/`: `summary.md` (noise
floor, which examples each method helps and how much those sets overlap, irrelevance requests no method
reliably declines, and BFCL error types per method from the traces run), `labels.csv` plus `to_label.md`
for hand-labeling failed multi-turn traces (rerunning tabulates the labels and never overwrites them), and
`diagnoses.md` (the two-stage and AutoIndex optimizers' own failure diagnoses).

A run limited by `--methods` or `--categories` rewrites `report.json` with only those; rerun the full
command afterwards (it finds every rollout saved and runs nothing) to restore the full report.

### Cost (`cost_report.py`)

Since the 4th repeat, every rollout also saves the server-reported input and output tokens, latency and
number of model calls. `cost_report.py` makes no model calls; it puts each method's search cost (rollouts
spent before the final test run, from its saved report) next to its accuracy and tokens per test example:

```bash
.venv/bin/python -m scripts.cost_report   # writes output/cost/report.json and report.md
```

Search rollouts for a layered method add the rollouts that found its fixed prompt. Tokens are averaged over
the rollouts that measured them (the 4th repeat; for GLM's `none`, `two_stage` and `gepa_full` on multi-turn
also a 5th, traced repeat). Accuracy is the 4-repeat mean. Latency is in `report.json` but is wall-clock
under 3 parallel workers on a shared server, so it is not compared here.

- A multi-turn example takes about 11 to 13 model calls whatever the method, so a long system prompt is paid
  on every call: `gepa_full` adds about 40 to 50% input tokens over no prompt, `autoindex_on_gepa` up to
  96% (GLM), while `two_stage` adds 7 to 12%. On GLM, `gepa_autoindex` matches the best multi-turn accuracy
  (85.0%) for 10% more tokens; on DeepSeek, `two_stage` is both the most accurate and among the cheapest.
- On irrelevance, prompts shorten answers: gpt-oss drops from 777 output tokens with no prompt to 190 to 370
  with the BFCL, GEPA and two-stage prompts, i.e. it declines without long reasoning.
- Searches cost 230 to 1,400 rollouts each; AutoIndex searches are the cheapest (232 to 528).

![DeepSeek-V4.1-Flash multi-turn accuracy against search cost and extra input tokens](output/cost/cost_figure.png)

DeepSeek-V4.1-Flash, `multi_turn_base`, 4-repeat means: `two_stage` is the most accurate method and one of the
cheapest both to search for and to run.

#### GLM-5.3

| Method | Search rollouts | Prompt chars | multi_turn_base acc % | multi_turn_base in / out tokens | irrelevance acc % | irrelevance in / out tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | 0 | 0 | 78.4 | 55,074 / 2,251 | 76.6 | 270 / 449 |
| bfcl | 0 | 689 | 76.6 | 57,253 / 2,213 | 76.3 | 411 / 421 |
| gepa_inspired | 1360 | 3,422 | 80.0 | 57,083 / 2,216 | 90.4 | 955 / 458 |
| gepa_full | 1384 | 12,815 | 83.8 | 83,827 / 2,628 | 84.4 | 2,873 / 582 |
| opro | 1024 | 3,997 | 75.6 | 61,136 / 2,839 | 91.9 | 1,053 / 677 |
| two_stage | 800 | 2,593 | 73.1 | 58,935 / 2,807 | 90.9 | 776 / 635 |
| autoindex | 272 | 0 | 79.7 | 65,835 / 2,345 | 93.2 | 354 / 516 |
| autoindex_transfer | 0 | 0 | 79.4 | 63,863 / 2,338 | 85.4 | 307 / 572 |
| autoindex_on_gepa | 512 (+1384 prompt) | 12,815 | 85.0 | 107,873 / 2,533 | 91.9 | 2,951 / 502 |
| gepa_autoindex | 1372 | 4,853 | 85.0 | 60,633 / 2,381 | 87.0 | 1,231 / 502 |

#### DeepSeek-V4.1-Flash

| Method | Search rollouts | Prompt chars | multi_turn_base acc % | multi_turn_base in / out tokens | irrelevance acc % | irrelevance in / out tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | 0 | 0 | 65.9 | 62,072 / 1,778 | 77.9 | 405 / 476 |
| bfcl | 0 | 689 | 68.4 | 61,802 / 1,582 | 88.5 | 546 / 250 |
| gepa_inspired | 888 | 4,101 | 81.2 | 79,778 / 1,863 | 92.4 | 1,203 / 297 |
| gepa_full | 1312 | 8,599 | 80.0 | 87,252 / 1,926 | 94.3 | 2,116 / 307 |
| opro | 1024 | 2,839 | 75.9 | 63,648 / 1,493 | 94.0 | 933 / 280 |
| two_stage | 792 | 3,728 | 83.8 | 66,470 / 1,596 | 93.5 | 1,115 / 384 |
| autoindex | 528 | 0 | 68.4 | 69,854 / 1,814 | 87.0 | 442 / 358 |
| autoindex_transfer | 0 | 0 | 65.6 | 63,549 / 1,757 | 80.2 | 405 / 414 |
| autoindex_on_two_stage | 632 (+792 prompt) | 3,728 | 83.8 | 66,470 / 1,596 | 93.5 | 1,115 / 384 |
| autoindex_on_gepa | 408 (+1312 prompt) | 8,599 | 79.4 | 101,974 / 1,940 | 95.8 | 2,177 / 264 |
| gepa_autoindex | 1320 | 3,683 | 78.4 | 104,541 / 1,674 | 95.1 | 1,244 / 274 |

#### gpt-oss-120b

| Method | Search rollouts | Prompt chars | multi_turn_base acc % | multi_turn_base in / out tokens | irrelevance acc % | irrelevance in / out tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | 0 | 0 | 68.4 | 36,123 / 886 | 89.1 | 201 / 777 |
| bfcl | 0 | 689 | 65.9 | 38,139 / 920 | 92.7 | 343 / 188 |
| gepa_inspired | 760 | 0 | 68.4 | 36,123 / 886 | 89.1 | 201 / 777 |
| gepa_full | 1408 | 6,609 | 67.8 | 53,633 / 1,186 | 93.8 | 1,647 / 270 |
| gepa_full_reflect_deepseek | 1328 | 9,097 | 69.7 | 58,187 / 998 | 93.0 | 1,988 / 283 |
| opro | 1024 | 0 | 68.4 | 36,123 / 886 | 89.1 | 201 / 777 |
| two_stage | 936 | 1,989 | 69.4 | 40,383 / 1,020 | 84.6 | 593 / 365 |
| autoindex | 392 | 0 | 69.7 | 38,188 / 925 | 90.4 | 202 / 775 |
| autoindex_transfer | 0 | 0 | 67.5 | 46,195 / 939 | 94.0 | 239 / 815 |
| autoindex_on_gepa | 232 (+1408 prompt) | 6,609 | 67.8 | 53,633 / 1,186 | 93.8 | 1,647 / 270 |
| gepa_autoindex | 1301 | 6,896 | 71.6 | 54,619 / 1,035 | 92.7 | 1,779 / 318 |

## All five categories (`full_dimensions.py`)

Every optimizer above trained on `multi_turn_base` and `irrelevance` only. BFCL has three more multi-turn
categories: `multi_turn_miss_func` (a needed function is missing until a later turn), `multi_turn_miss_param`
(the request lacks a parameter the model must ask for) and `multi_turn_long_context` (long tool outputs).
Each has 200 examples split 80/40/80 the same way, so the held-out test set is 80 examples per category.
`full_dimensions.py` runs two phases, one at a time:

```bash
# transfer: every saved method on the three new categories, nothing trained
.venv/bin/python -m scripts.full_dimensions --phase transfer --models GLM-5.3 --repeats 1 --workers 3
# trained: retrain optimizers on all five categories into run folders ending in -all5, then evaluate
.venv/bin/python -m scripts.full_dimensions --phase trained --models DeepSeek-V4.1-Flash \
    --methods two_stage gepa_full --repeats 1 --workers 3
```

Results go to `output/eval/<model>/report-transfer.json` and `report-trained.json`; the rollouts share
`output/eval/<model>/rollouts.jsonl` with the repeated runs, and traces are saved for error analysis.
Rerunning with `--repeats 3` adds two more repeats without redoing the first. Retraining is checkpointed
and resumes after a crash. Pass `--repeats 1` to the trained phase explicitly (its default is 3).
New-category rollouts take about twice as long as `multi_turn_base` ones, so a retraining run took
4 to 7 hours on DeepSeek.

### Transfer results (1 repeat)

Accuracy (%) on the held-out test set, 80 examples per category. **Bold** with ↑/↓: a paired sign test
against `none` gives p < 0.05. With one repeat, a single example is 1.25 points, and on
`multi_turn_base` repeats of the same method varied by about ±5 points. Methods that kept the same prompt
and program share rollouts ("same as").

##### GLM-5.3

| Method | miss_func | miss_param | long_context |
| --- | ---: | ---: | ---: |
| none | 63.7 | 56.2 | 67.5 |
| bfcl | 65.0 | 56.2 | 66.2 |
| gepa_inspired | 72.5 | 60.0 | 72.5 |
| gepa_full | 70.0 | 57.5 | 71.2 |
| opro | 71.2 | 51.2 | 68.8 |
| two_stage | 61.3 | 58.8 | 66.2 |
| autoindex | 70.0 | 55.0 | 66.2 |
| autoindex_transfer | 72.5 | 62.5 | 73.8 |
| autoindex_on_gepa | 70.0 | 61.3 | **81.2**↑ |
| gepa_autoindex | 73.8 | 48.8 | 76.2 |

##### DeepSeek-V4.1-Flash

| Method | miss_func | miss_param | long_context |
| --- | ---: | ---: | ---: |
| none | 57.5 | 52.5 | 55.0 |
| bfcl | 62.5 | 48.8 | 61.3 |
| gepa_inspired | 66.2 | 53.8 | **70.0**↑ |
| gepa_full | 58.8 | 61.3 | **72.5**↑ |
| opro | 65.0 | 61.3 | **78.8**↑ |
| two_stage | **72.5**↑ | 57.5 | **81.2**↑ |
| autoindex | 61.3 | 51.2 | 58.8 |
| autoindex_transfer | 62.5 | 47.5 | 62.5 |
| autoindex_on_two_stage | same as two_stage | | |
| autoindex_on_gepa | **72.5**↑ | 63.7 | 67.5 |
| gepa_autoindex | 63.7 | 53.8 | **73.8**↑ |

##### gpt-oss-120b

| Method | miss_func | miss_param | long_context |
| --- | ---: | ---: | ---: |
| none | 57.5 | 51.2 | 63.7 |
| bfcl | 56.2 | 51.2 | **52.5**↓ |
| gepa_inspired | same as none | | |
| gepa_full | 50.0 | 50.0 | 63.7 |
| gepa_full_reflect_deepseek | 60.0 | 61.3 | 67.5 |
| opro | same as none | | |
| two_stage | 61.3 | 51.2 | 58.8 |
| autoindex | 63.7 | 50.0 | 58.8 |
| autoindex_transfer | 60.0 | 50.0 | 56.2 |
| autoindex_on_gepa | same as gepa_full | | |
| gepa_autoindex | 63.7 | 56.2 | 65.0 |

- **DeepSeek-V4.1-Flash: prompts tuned on base multi-turn carry over.** `two_stage`, its best method on
  `multi_turn_base`, is also best here: +15 points on miss_func and +26 on long_context, both significant.
  Every reflection prompt gains significantly on long_context. AutoIndex programs alone do not.
- **GLM-5.3: small gains.** Only `autoindex_on_gepa` on long_context is significant (+13.7). `two_stage`,
  which hurt GLM on `multi_turn_base`, again does not help.
- **gpt-oss-120b: no transfer.** Nothing improves significantly; the BFCL prompt hurts long_context
  (-11.2). `gepa_full_reflect_deepseek` gains 10 points on miss_param, but not significantly.
- miss_param is the hardest category for every model and no method improves it significantly.

### Retraining on all five categories (1 repeat)

`two_stage` and `gepa_full` were retrained on all five categories (folders ending in `-all5`) for
DeepSeek-V4.1-Flash and gpt-oss-120b, then evaluated on the same test examples as the transferred
prompts. GLM-5.3 retraining was stopped part way (its checkpoints are kept locally, so rerunning the
trained-phase command resumes it). Accuracy (%) of the first repeat; significance as above.

| DeepSeek-V4.1-Flash | base | irrelevance | miss_func | miss_param | long_context |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 70.0 | 77.1 | 57.5 | 52.5 | 55.0 |
| two_stage (transferred) | **82.5**↑ | **92.7**↑ | **72.5**↑ | 57.5 | **81.2**↑ |
| two_stage, retrained | **86.2**↑ | **88.5**↑ | 62.5 | 61.3 | **77.5**↑ |
| gepa_full (transferred) | **81.2**↑ | **94.8**↑ | 58.8 | 61.3 | **72.5**↑ |
| gepa_full, retrained | **73.8**↑ | **91.7**↑ | 56.2 | 61.3 | **67.5**↑ |

| gpt-oss-120b | base | irrelevance | miss_func | miss_param | long_context |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 65.0 | 89.6 | 57.5 | 51.2 | 63.7 |
| two_stage (transferred) | 68.8 | 84.4 | 61.3 | 51.2 | 58.8 |
| two_stage, retrained | same as none (kept the empty prompt) | | | | |
| gepa_full (transferred) | 73.8 | **93.8**↑ | 50.0 | 50.0 | 63.7 |
| gepa_full, retrained | 68.8 | 90.6 | 50.0 | 53.8 | 63.7 |

- **Retraining on the new categories did not beat transfer.** On DeepSeek, retrained `two_stage` is
  mixed against the transferred prompt (+3.7 base, +3.8 miss_param, -10 miss_func, -3.7 long_context),
  and retrained `gepa_full` is lower than the transferred one on most categories. The prompts learned
  on base multi-turn already cover most of what the new categories reward.
- On gpt-oss, retrained `two_stage` found no prompt that beat no prompt on validation and kept the empty
  prompt; retrained `gepa_full` changes nothing significantly, as with the transferred prompts.
- Caveats: one repeat and one search seed per method. For saved methods, the `base` and `irrelevance`
  columns are their first repeat, so they differ from the 4-repeat means above; the sign tests use all
  saved repeats.

## Test a direct ARC chat request

ARC accepts API requests only from the VT campus network or VPN; elsewhere
every call returns HTTP 403. The standalone API example uses the same `.env`
configuration:

```bash
.venv/bin/python arc_llm_example.py
```

## Project files

```text
.
├── .env                       # Local ARC API key; never commit
├── main.py                    # BFCL CLI entry point
├── core/
│   └── config.py               # Loads and validates application settings
├── llm/
│   ├── client.py               # Creates ARC client; configures BFCL's API client
│   └── schemas.py              # Validated evaluation options and categories
├── evaluators/
│   └── bfcl_runner.py          # Adapts the official BFCL runner to ARC
├── arc_llm_example.py          # Minimal direct ARC API example
├── requirements.txt            # Python dependencies
├── bfcl_dataset/               # Upstream BFCL dataset files; not read by this v4 runner
└── bfcl_official_results/      # Generated BFCL v4 results and scores
```

BFCL's OpenAI-compatible handler reads credentials from variables named
`OPENAI_API_KEY` and `OPENAI_BASE_URL`. The project sets these at runtime using
the ARC key and ARC endpoint; no OpenAI account or key is used.

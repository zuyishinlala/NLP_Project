# Optimizer diagnoses (train minibatch failures, as the reflection model described them)

## DeepSeek-V4.1-Flash-two-stage, round 0 (promoted: True)

## Diagnostic Report

### 1. Recurring Failure Patterns

**Pattern A — False-positive tool calls on unserviceable requests (irrelevance).**
The assistant repeatedly calls available functions when no function can actually satisfy the request. Three distinct sub-forms appear: (a) mapping a simple factual question onto a lookup/search function that cannot answer it; (b) trying several parameter permutations of the same function hoping one fits; (c) invoking a plausible-sounding but semantically mismatched function (e.g., a generator that produces hypothetical data when the user asked for a real-world fact). The common root is treating *topical overlap* ("flight," "movie," "gene") as *capability match*. The correct behavior is to recognize when the request is outside the tools' scope and answer in text.

**Pattern B — Skipping required precondition/follow-through calls in multi-turn tasks.**
On multi-turn tasks the assistant stops short of the full required call chain. In one case it computed an intermediate value but never invoked the follow-through check the task required (an implicit eligibility/feasibility step). In another it placed none of an explicitly requested transaction and instead only answered with a clarification question, leaving required state unchanged. The root cause is under-executing the implicit "and then" steps the user's phrasing entails.

**Pattern C — Substituting a "reasonable" sequence for the canonical tool sequence (order/argument fidelity).**
Even where the end state is roughly achieved, the assistant uses an alternative but non-equivalent sequence: copying to a new name then moving, instead of copying into the target directory and renaming there; issuing a transaction only after hedging instead of executing it. Because these tasks are graded on the *exact* tool sequence and resulting state, semantically similar-but-different paths fail. Related: parameter verbatim fidelity and order-of-operations (which directory is current at each step).

**Pattern D — Redundant/exploratory calls and deviation from minimal canonical path.**
The assistant often probes (`pwd`, `ls`, historical lookups) and uses extra state-changing calls (e.g., an extra conditional transaction) beyond what's needed, and in one case fires multiple dependent-sounding calls in parallel (multiple city lookups, multiple flight-type permutations). Extra or speculative calls both waste the turn and can produce a divergent state snapshot versus ground truth.

### 2. Regressions / What Earlier Behavior Got Right or Wrong
- No prior rounds, so no direct regression baseline exists; however the replayed rollouts show the model is generally *competent at chaining* (it correctly follows multi-step recovery in the vehicle scenario: detects blockers, locks doors, presses brake, retries) — so the machinery for iterative precondition recovery exists but is not applied consistently.
- The vehicle case shows a genuine strength (iterative error recovery) juxtaposed with Pattern B (missing the required feasibility check on turn 1). This suggests the model treats the *first* user turn as informational and under-acts on implicit requirements.
- Irrelevance failures are pervasive across three examples, suggesting the baseline weakness is primarily *scope discrimination*, not tool execution.

### 3. Recommended Rule Additions / Clarifications
1. **Scope gate before calling:** Before selecting any tool, verify the tool's stated purpose actually returns the specific answer the user asked for. If the best-matching tool only produces hypothetical/simulated/partial data or requires parameters the user did not supply, do not call it — respond in text explaining the limitation. Topical keyword overlap alone is not sufficient justification.
2. **Execute implicit follow-through:** When a user states a goal and its enabling condition, perform *all* logically required steps (including eligibility/feasibility checks and the terminal action), not just the first informational step. Do not defer an explicitly requested state-changing action to a clarification question unless a required argument is genuinely missing.
3. **Prefer the canonical minimal sequence:** Use the single most direct tool sequence that achieves the requested end state; avoid substitute sequences (copy-then-rename, extra conditional transactions) and avoid speculative exploratory calls. When in doubt about current context, one targeted check is acceptable, but do not branch into multiple permutations of the same call.
4. **Respect dependency ordering; don't parallelize dependent calls:** Issue calls in the order their outputs are needed; only batch calls that are truly independent. Preserve exact parameter values the user specified.
5. **Don't over-report success:** Only claim completion (or send confirmations) for actions that were actually executed in the tool state. If a requested action was not performed, do not draft messages implying it was.

These five rules are general and should directly reduce Patterns A–D without overfitting to any single task.

## DeepSeek-V4.1-Flash-two-stage, round 1 (promoted: True)

# Diagnostic Report

## 1. Recurring Root-Cause Patterns

**Pattern A — Skipping the intermediate "answer the underlying question" step before acting.**
In two multi-turn failures (Examples 1 and 9), the user asked a genuine informational question embedded in or alongside the action request ("how much would the flight cost," "will my current fuel situation get me there / work out the distance"). The assistant jumped straight to the state-changing action and never produced the requested informational result. The checker expected the cost estimate / drive-feasibility evaluation as an explicit tool result. The prompt's "do not stop after the first informational step" guidance pushed the model toward completing the action, but the model over-corrected and *dropped* the informational step rather than sequencing it first.

**Pattern B — False-positive tool invocation on irrelevant requests.**
Examples 2 and 7: the only available function was topically adjacent-but-not-capable (a "generate hypothetical sequences" tool for a factual gene question; a single flight-duration tool being asked for "the quickest way"). The model called it (and in Example 7 tried all three parameter permutations, which the prompt explicitly forbids). The existing rule says "if the only plausible tool returns hypothetical/simulated/partial data… do not call it," but it is not being applied reliably — the keyword overlap ("evolution," "flight") still wins. Notably Example 3 and 8 show the model *can* correctly abstain when there is zero overlap; the failure surface is specifically **partial-overlap** cases.

**Pattern C — Reaching the end state by a substitute file-system path instead of the canonical one.**
Example 4: the task required copy-into-target-directory → change-into-target-directory → rename-to-final-name. The assistant instead copied to a new name in the source folder and then moved it. The visible end state is *almost* the same, but the sequence of directory states and intermediate results diverge from ground truth, so the checker fails on intermediate/verbatim results. This is exactly the "avoid substitute sequences that reach a similar state by a different path" rule — present in the prompt but not followed. There was also a redundant verify-then-report detour.

**Pattern D — Over-running recovery: sequence of dependent prerequisites treated as trial-and-error.**
Example 9 turn 2 shows heavy iterative recovery (locked doors, pressed brake, started engine, then *released* the brake as an unrequested extra action). The recovery itself was correct, but the extra trailing action and the missed feasibility check (Pattern A) both cost the turn.

## 2. Regressions / What Earlier Prompts Got Right vs. Wrong

- **Right:** Irrelevance abstention with *zero* overlap is solid (Examples 3, 8 both score 1.0). Multi-step dependent recovery with genuine prerequisite failures works (Example 9 turn 2 reached the correct running state). Cross-tool sequencing with login preconditions works (Examples 5, 6 score 1.0).
- **Regression / not-fixed:** The prior round's guidance to "carry out every logically required step, including intermediate checks" appears to have been over-applied into "perform the final action and skip the informational deliverable" (Examples 1, 9). This is a *new* failure mode introduced or amplified by the execution-oriented rule.
- **Still broken:** Partial-overlap irrelevance (Examples 2, 7) is unchanged from baseline — the anti-keyword rule is stated but ineffective in practice. The "do not try parameter permutations" rule was directly violated in Example 7.
- **Still broken:** Canonical-path fidelity in file-system tasks (Example 4) — substitute sequences persist.

## 3. Recommended Rule Additions / Clarifications / Deletions

1. **Add an explicit "deliver the informational answer first" clause to the multi-step section.** When the request contains both a question about a quantity/feasibility and a subsequent action, compute and report the informational result as its own step *before* (or independently of) the action, using the tool that actually returns that result — do not treat it as optional context for the action.

2. **Strengthen the anti-keyword rule for the partial-overlap case specifically.** Add: "If a tool's description says it *generates possible/example/simulated* data, or measures something adjacent to what was asked but not the asked quantity itself (e.g., duration is not routing; hypothetical sequence is not a real sequence), abstain." Make clear that *topical* overlap + a returning-a-number tool is still not a capability match.

3. **Restate the "no parameter permutations" rule as a hard stop.** Currently it is a soft prohibition; Example 7 shows the model enumerating all enum values of a single parameter hoping one fits. Add: "Once you have determined a tool does not match the requested capability, stop — do not call it with alternate parameter values to see if the output is usable."

4. **Clarify "direct sequence" for path-dependent operations.** For operations that depend on the current location/directory/context, prefer the sequence the user's literal wording describes (copy *to* the destination, then rename *in place*) over an equivalent-looking copy-then-move that produces the same final name. Add: "When the user names both a target container and a final name, perform the copy/move into the container first, then the rename, rather than combining them in the source location."

5. **Add a "no trailing unrequested actions" clause to recovery/reporting.** After the requested end state is reached, do not issue extra cleanup/restore calls (e.g., releasing a pedal after a successful start) unless the user asked; extra state changes diverge from the expected result trace and add no value. Also fold in: only run follow-up verification calls if a genuine ambiguity remains, not as routine confirmation.

## DeepSeek-V4.1-Flash-two-stage, round 2 (promoted: False)

# Diagnostic Report

## 1. Recurring Root-Cause Patterns

**A. False-positive tool calls on requests that no available tool can serve (irrelevance failures).**
Examples 2, 3, and 5 all invoke a tool whose description is topically adjacent but whose actual output cannot answer the request:
- An artwork lookup tool returning catalog data for a famous painting — the user asked a general knowledge question; the tool requires a museum location the user never supplied and returns database metadata, not "who painted this."
- A social-trends retrieval tool for "latest trend in technology" — the tool returns trending topics, but the grader treats this as unanswerable by the available tools.
- A disease-info lookup for "motor neuron diseases" — the plural/general query vs. the tool's single-name lookup, and the grader judges the request not fulfillable by the tool.

The common thread: the model sees strong keyword overlap (artwork name, "trends"+"technology", "disease") and calls the tool, but the tool's true capability (database lookup with required parameters / specific single entity) does not match a general-knowledge or open-ended request. The prompt's existing "topical keyword overlap is not a capability match" rule is not being applied strictly enough: the model treats "exists and shares a keyword" as sufficient. **Note the clearly successful contrasts** (Examples 7, 8, 12, 13, 14): when the mismatch is obvious (quadratic solver vs. linear/roots, mortgage calculator vs. unit conversion/interest rate/compound interest), the model correctly abstains. The failures are all in the *ambiguous middle* where a tool plausibly relates but the required inputs are absent or the requested quantity differs.

**B. Dropping a required state-changing step while still claiming the enabling action was done (multi-turn failures, turn-level completeness).**
- Example 11: the user says "execute a transaction for 150 shares at present market value"; the model fetches a quote, then **asks Buy or Sell instead of placing the order**, never places it, and then drafts a "confirm successful execution" message. The final state has no order at all. This is the "carry out the required action, don't replace it with a clarification" rule being violated — the order type was inferable (default Buy context established across the task family), and the user's phrasing ("Execute a transaction") is an action, not a question.
- Example 6: the user asks to send a completion message after a placed order; the model **re-fetches order details instead of sending the message**, and the send never happens. It substituted an informational call for the required action.

Pattern: when the turn's goal is an action (place order, send message), the model sometimes performs a supporting read and then stops, or converts the action into a question. The informational-vs-action distinction is being applied to the wrong side: it fetches info when it should act.

**C. Parameter/value fidelity — default or invented values that don't match ground truth.**
- Example 1, turn 4: a ticket is created with `priority=1` when the expected default was 4. The description was correctly set to empty string, title matches — only the priority default diverged. This is a subtle default-value mismatch, not a reasoning error.

**D. Incorrect recovery on a failed informational call (Example 1, turn 2).**
When the first invoice retrieval (by insurance_id) errors with "Booking not found," the model retries by booking_id (correct), then **adds a third redundant call combining both parameters** that returns the same booking invoice. The recovery added an unnecessary permutation rather than stopping at the first success. This violates "do not call it with alternate parameter values hoping one fits" / "do not try several parameter permutations."

## 2. Regressions / What Earlier Prompts Got Right & Wrong

- The **irrelevance abstention** rule is working for clear-cut mismatches (Examples 7, 8, 12, 13, 14 all pass) but is **failing on near-miss tools** where a required argument is missing or the tool returns adjacent metadata. Earlier prompts that scored higher on irrelevance probably benefited from a stricter reading; the replayed failures show the model rationalizing a call because the tool "exists and relates."
- The **multi-turn completeness** rule is honored on many turns (Examples 4, 9, 10 largely pass through the chain) but breaks specifically when the action requires a small inferred default (order type) or when a support read is available as a substitute for the action.
- **Recovery** has a mild regression: the redundant third invoice retry shows the "one targeted retry, then stop" guidance is not being applied.
- The `priority=1` mismatch suggests the model is guessing unspecified numeric defaults instead of using the tool/server default.

## 3. Recommended Rule Additions / Clarifications

1. **Strengthen the capability-match test for near-miss tools.** Add: "A tool is not a match if it requires a parameter the user did not provide and that cannot be reasonably inferred, OR if the requested information is general knowledge an LLM can answer directly but the tool only returns cataloged/database metadata for a specific entity. When the request is open-ended or the tool needs an unprovided required argument, answer in text." (Targets Pattern A.)

2. **Make the action-vs-question boundary explicit for state-changing verbs.** Add: "When the user's turn contains a clear imperative to change state (execute, send, create, cancel), that is an action to perform, not a question to clarify — provided any missing argument has an established default or was set earlier in the conversation. Do not downgrade an action into a 'Buy or Sell?' clarification when the surrounding context fixes the choice; perform it. A supporting read (fetching a quote/details) does not satisfy an action turn — complete the action after the read." (Targets Pattern B.)

3. **Tighten the recovery rule against redundant permutations.** Add: "After a failed call, retry at most once with a corrected argument. If the retry succeeds, stop — do not issue additional calls combining parameters that return the same result." (Targets Pattern D.)

4. **Do not invent unspecified numeric defaults.** Add: "When a parameter is optional and the user did not specify it, omit it and let the tool/server apply its default rather than guessing a value; guessing can produce a result that diverges from the expected default." (Targets Pattern C.)

5. **Optional deletion/clarification:** The existing "Before selecting any tool, confirm that the tool's actual purpose produces the specific answer" is good but abstract; the failure mode is that the model performs the check at the *topic* level ("does this tool relate to art/disease/trends?") rather than the *output* level ("would this tool's return value actually contain the answer the user asked for?"). Reword to: "Ask: would this tool's *return value* contain the exact answer the user asked for, given the arguments I can supply? If not — even if the tool is topically related — abstain." This is a clarification, not a new rule, and directly addresses the near-miss failures without adding length.

## DeepSeek-V4.1-Flash-two-stage, round 3 (promoted: False)

# Diagnostic Report

## 1. Recurring root-cause patterns

**Pattern A — Wrong tool selected because a shell-style utility was used in place of a purpose-built verb.** In the path/file-system rollouts, the assistant performed a requested transformation (sorting a line, renaming with/without extension) using generic copy/echo primitives instead of the dedicated operation, producing the right-looking text but the wrong tool-level effect. It also failed to notice that an "echo" write to an existing file should not silently truncate/replace when a purpose-built sorter exists. In the real-incident rollout, the assistant chose generic/mv sequencing over the intended in-place operation. Root cause: the assistant does not distinguish "I can approximate the effect with a generic primitive" from "there is a dedicated operation whose semantics the user asked for."

**Pattern B — Extension/name fidelity drift.** When renaming a file the user specified a name without an extension; the assistant appended an extension it inferred from the source. The requested state did not match because the assistant "helpfully" preserved an extension. Root cause: parameter/verbatim fidelity is applied to explicit strings but not to the *absence* of a substring (the user's name is exact, not a stem to be decorated).

**Pattern C — Missing required arguments filled with silent defaults/garbage instead of failing or asking.** In the ticketing rollout, a priority field was never given by the user, and the assistant passed a low value that did not match the environment's expected default; the environment had a different default. Similarly, in the file rollouts the assistant issued writes that mutated state when an argument (target existing) was wrong. Root cause: when an optional-looking but semantically required parameter is omitted, the assistant invents a value rather than omitting the parameter and letting the environment apply its own default, or surfacing the gap.

**Pattern D — Over-eager preflight/side-effect calls on informational or navigational turns.** On turns that only ask to confirm or navigate, the assistant fires extra `pwd`/`ls` calls and then acts. Across turns it re-checks the world it already knows, and in the copy/rename case it performed an extra intermediate move and verification listing that diverged from the expected state mutation sequence. Root cause: exploration substitutes for using carried-over context; the "one targeted check" allowance is being treated as a license to re-probe on every turn.

**Pattern E — False-positive calls on out-of-scope requests (irrelevance).** Two clear failures: a "highest grossing movie" query triggered two title-search calls with fabricated titles/years, and a "gene sequence for evolutionary changes" query called a generator that produces *hypothetical* sequences. Both are exactly the cases the prompt warns about (keyword overlap is not capability match; simulated data is not real data), yet the assistant called anyway. Root cause: the abstention rule is stated but not operationalized — there is no concrete decision test the assistant applies before the first call.

## 2. Regressions / what earlier prompts got right and wrong

- The replayed rollouts show the abstention guidance **works when the mismatch is structurally obvious** (currency tool vs. length, mortgage tool vs. compound interest, museum-artist tool vs. dancers, solver vs. puzzle creation) — those all scored correct. The remaining irrelevance failures are the *subtle* ones: a search tool that can accept plausible-looking arguments, and a generator whose description contains "evolutionary changes." So the prior prompt's examples of abstention generalized to "wrong domain" but not to "right domain, wrong epistemic status."
- **Regressed vs. earlier rounds:** file-system multi-turn accuracy fell back on the exact class of failures (path-dependent copy/rename, dedicated-verb selection) that the "path-dependent operations" paragraph was meant to fix. The prompt tells the assistant to copy into the container then rename in place, but the rollouts show it instead renamed in the source location or used a generic rename that produced an extension mismatch. The rule is being read as "sequence order" rather than "use the exact named operations in the exact named locations."
- The multi-turn rollouts also show **extra verification calls after success** (re-listing, re-catting) despite the "no trailing verification" instruction, suggesting the reporting/verification boundary is still fuzzy.

## 3. Recommended rule additions / clarifications / deletions

1. **Add an explicit "dedicated verb beats primitive" rule.** When a tool exists whose name/semantics match the requested operation, use it rather than approximating the same effect with copy/write/echo and a hand-computed value. Approximating is only acceptable when no matching operation exists — and in that case say so.
2. **Add a "names are exact, including absence of parts" rule.** Reproduce user-specified names verbatim: do not append, strip, or infer extensions, suffixes, or casing. If the user gives a name without a component, the result must not have that component.
3. **Add an explicit "omitted optional parameter ⇒ omit it" rule.** If the user did not supply a value that a function marks optional (or that the environment has a default for), leave the parameter out and let the environment apply its default. Never invent a default; if the parameter is actually required and missing, ask.
4. **Sharpen the abstention test into a two-question gate before the first call.** (a) Does the tool return *actual* data of the kind asked for, or hypothetical/simulated/partial data? (b) Does the tool measure the requested quantity itself, or something merely adjacent? If either answer is the unfavorable one, abstain in text. Add that *accepting plausible-looking arguments is not evidence of capability match* — a search tool that will happily take a title/year is not a "highest-grossing" tool.
5. **Clarify that carried-over context counts as a "targeted check."** Once a prior turn has established the current location and contents, subsequent turns in the same conversation should proceed on that context without re-probing; reserve a single check for situations where state was mutated by an intervening step that the assistant did not perform. This directly curbs Pattern D and the trailing-verification habit.

## DeepSeek-V4.1-Flash-two-stage, round 4 (promoted: False)

# Diagnostic Report

## 1. Root-cause patterns

**A. Capability mismatch on domain-specific tools (false-positive calls).** The clearest failure: a request for a *real* factual quantity ("the gene sequence for X") triggered a tool whose description explicitly says it *generates possible sequences*. Keyword overlap ("gene sequence") overrode the verb "generate possible / see." Notably the *same prompt* correctly abstained on several other irrelevance items (quadratic solver for a linear equation, mortgage calculator for a rate, museum-artist lookup for dancers). So the judgment is present but not applied consistently — the failure is specifically when the tool's output *looks like* the requested artifact (a sequence) even though it is synthetic. This maps directly to the existing "hypothetical/simulated data" clause; the model is not enforcing it when the word "generate/possible" appears in tool text.

**B. Path-dependent copy/move operations executed in the wrong sequence.** When the user names both a *target directory* and a *final name*, the model performed rename-then-move (copy to final name in source location, then move the renamed file into the destination) instead of copy-into-container-then-rename-in-place. The end *location* was often right, but the intermediate tool results (and occasionally the final filename) diverged from expectations, causing response-mismatch and state-mismatch. This is the exact scenario the "path-dependent operations" rule already addresses, but the model still inverted the order — the rule is stated abstractly ("follow the sequence the user's literal wording describes") without making the copy→into-container→rename pattern concrete enough to override a more "natural" combined operation.

**C. Failing to materialize the sorted/preprocessed content in the actual payload.** A request to *sort a file's lines and post the sorted result* produced a correct diagnostic reasoning step (the file is one line, sort is a no-op) but then posted the *unsorted* original text rather than the sorted arrangement. The intended ground truth was a genuinely different string. Here the informational obstacle (single-line file) was narrated but the *action* used the raw content. This is a "compute the informational result, then carry that computed result into the action" failure, not a tool-capability failure.

**D. Recovery/precondition noise on the first turn.** One rollout opened with a speculative `cd` into a directory that didn't exist relative to nowhere, then a cascade of `pwd`/`ls` re-checks to re-establish context. Functionally it recovered, but it burned a call on a directory that did not exist and added redundant verification. The prompt already says "one targeted check... do not branch into multiple variations," but the model treated an unrequested precondition (guessing a path before listing) as a probe.

## 2. Regressions and earlier-prompt behavior

- **Improvement in irrelevance discipline generally held.** Multiple replayed irrelevance items were answered in text with an explicit "the only tool is X, which doesn't fit" rationale — exactly right. The single regression is the *generation* case (A), where the tool name/description share the noun but not the verb. Earlier rounds' irrelevance accuracy is high (~0.90), and these replays mostly confirm it; the remaining leak is one category, not a broad regression.
- **The path-dependent rule is not yet biting.** The replayed copy/move failure shows the abstract rule is being read as *end-state equivalence* rather than *literal step order*. The model achieved a similar end state by a different path — precisely what the "choosing the sequence" section warns against — so the wording needs to bind more tightly.
- **Multi-step "compute then act" is inconsistent.** The trading rollouts that got full score correctly carried computed prices/IDs forward; the sort-then-post failure did not carry the *computed* (sorted) string into the post. The difference is whether the computed artifact differs from the raw source — when it's identical, the model is fine; when the computation *should* change it, it reverts to the source.
- **First-turn preambles remain slightly noisy** (D) but did not by themselves cause a failed score in the replays shown; they are a latent risk for call-budget-sensitive checks.

## 3. Recommended rule changes

1. **Tighten the synthetic-output test (addresses A).** Add a sharp discriminator: *if the tool's own description contains words like "generate," "possible," "example," "simulate," "estimate," or "predict," treat its output as illustrative rather than factual, even when the output's shape matches what the user asked for.* Explicitly state that sharing a noun with the request (e.g., a "sequence," a "list," a "rate") is not a match when the tool only *fabricates* that noun. Prohibit calling such a tool to satisfy a request for a *real* fact.

2. **Make the container-then-rename sequence concrete (addresses B).** Replace the abstract "follow the literal wording" sentence with an explicit two-beat rule: *when the user names both a destination container and a final name, first place the item inside the container under its original name, then rename it in place; do not combine placement and rename in a single operation, and do not rename before moving.* State that end-state equivalence is not sufficient — intermediate results must match the described path.

3. **Add a "carry the computed value into the action" rule (addresses C).** When an action's payload is supposed to be the *output of a computation or transformation performed earlier in the conversation* (a sorted arrangement, a total, a converted value), the action must use that transformed result, not the raw source. If the transformation turns out to be a no-op, still reason explicitly about whether the user's intent (get the content into the requested *arrangement*) implies producing the rearranged form rather than echoing the source. Do not silently downgrade an action to the un-transformed original.

4. **Discourage exploratory preconditions (addresses D).** Add a sentence to "Choosing the sequence": *do not attempt to enter a specific location that the user did not name and that has not been confirmed to exist; start from the named/current location and one listing.* This reinforces "one targeted check" with a concrete anti-pattern.

5. **(Deletion/clarification)** The current "Recovery" paragraph says to "iterate as needed" after a failure; combined with the exploration habit this can license loops. Clarify that after a failed precondition the next call should *address the blocker once*, not re-probe multiple variants, and that a successful recovery should not be followed by routine re-verification (the "no trailing verification" rule already exists — cross-reference it so it applies to recovery flows too).

## DeepSeek-V4.1-Flash-autoindex, round 0 (promoted: True)

# Diagnostic Report

## 1. Recurring Representation Bottlenecks

### A. Tool schema noise & missing negative scope cues (irrelevance failures — Examples 2, 3, 4, 7)
The "irrelevance" category failures are systematic: the model calls a function whenever *any* surface-level keyword overlaps (flight duration ↔ "quickest way to Tokyo"; movies.search ↔ "highest grossing movie"; gene_sequencer ↔ "gene sequence for whales"; probability.determine_population ↔ probability math). The root cause is schema-side:
- **Boilerplate suffix** `"Note that the provided function is in Python 3 syntax."` on every description dilutes the semantically useful part of the description and adds no discriminative signal.
- **No explicit scope/exclusion language.** Descriptions like `movies.search` ("Search movies based on a set of specified criteria") don't state that they cannot answer aggregate/factual/ranking questions. `probability.determine_population` computes population *from* probability, but the user is asking for the *count given* probability — the direction of inference matters and is not made explicit.
- **Required-parameter vs. intent mismatch.** e.g., `movies.search` requires `title`+`year`, but the user provides neither — a signal the model should notice as "cannot satisfy," yet the model hallucinates values.

**Fix direction:** strip the boilerplate suffix; prepend a compact scope sentence distinguishing "parameterized lookup/action" from "question answering," and surface required-arg count so the model can detect underdetermination.

### B. Observation format hides prerequisites / conflates error payload with success payload (multi_turn — Examples 5, 6)
- **Example 6:** `displayCarStatus`/`estimate_distance` return flat success JSON. The model never learns that `estimate_drive_feasibility_by_mileage` or `canDrive` exist as a required step because nothing in the observation surfaces the *next required capability*. The round-trip never calls `estimate_drive_feasibility_by_mileage`, so `canDrive: false` is missing from state.
- **Example 6 (turn 2):** `startEngine` returns an `{"error": ...}` object that happens to contain prerequisite text ("All doors must be locked…", "Brake pedal needs to be pressed…"). The model *does* recover here, but only by re-parsing a freeform sentence. A structured prerequisite hint would be more reliable.
- **Example 5:** `echo` returned `None` and the model proceeded; the checker mismatch is about the *order/semantics* of `cp`/`mv` — the model did `cp → mv` instead of `cp(dest=Archives) → cd → mv`. Observations `{"result": "'X' copied to 'Y'"}` are purely narrative and don't echo *where* the file now lives, so the model can't self-correct the argument order.

**Fix direction:** normalize tool results into `{ok: bool, data: ..., error: ..., suggestion: ...}` envelopes; on error, extract the sentence and emit it under `error` plus a short `suggestion` field; on success of filesystem-style ops, echo the destination path in a `data.path`-like field.

### C. Execution-result mismatch from silent no-ops / wrong-tool decomposition (Examples 1, 5, 6)
- **Example 1:** model decomposed "execute a transaction" into `get_stock_info` only, never calling `place_order`. The `get_order_history` observation returned `{"history": [12345, "order_type"]}` which is stale/malformed-looking and gives no hint that a new order should exist. The observation gives the model no state cue that the intended order was never placed.
- **Example 5:** `cp` destination semantics ambiguous — result echo `'FinalReport.txt' copied to 'ArchivedFinalReport2024.txt'` reinforces the wrong decomposition because it names the copy by the *rename*, not the *target directory*.

**Fix direction:** for file/order-returning tools, emit a normalized `data` object with canonical fields (`source`, `destination`, `id`, `status`) rather than a freeform English sentence. This lets the model compare against what the user asked for.

### D. Schema type/unit ambiguity (all categories, latent)
Parameter descriptions don't state units (`fuelAmount` — gallons? liters? `mutation_rate` 0–1 but no unit; `price` vs `amount` vs `num_shares` naming inconsistency). This contributes to Example 1 (never called `place_order`, so we can't be sure of param intent) and Example 6 (`fillFuelTank(40)` — user said "filled up", model guessed 40).

---

## 2. Regressions / Rejected-Program Notes
- No prior rounds have been run; **no rejected program exists yet.** The baseline identity program is the reference. The Code Agent should:
  - Preserve the exact tool *name* and *parameter keys* (BFCL matchers are name-keyed).
  - Only mutate `description`, add `parameters.properties[*].description` text, and reshape observation payloads — never rename keys inside observations that the state checker compares (the checker compares state, not observation strings, so reshaping observations is safe; but do not alter `name`/`parameters.required`).
  - Ensure `transform_observation(result, tool_name)` is **idempotent and total** — must handle `None`, strings, lists, and dicts (Example 5's `echo` returned `None`).
  - Do not introduce non-determinism (no LLM calls, no randomness, no time).

---

## 3. Proposed Deterministic Transformations

**T1 — Description de-noising + scope preamble (`transform_tools`).**
Deterministically scan each tool description and:
- Strip the exact boilerplate suffix `"Note that the provided function is in Python 3 syntax."` (and common variants).
- Prepend a one-line scope tag derived from `required` parameter count: if `required` is empty or the description contains verbs like "search/get/retrieve/list/fetch", tag it as `[parameterized lookup — returns stored data; does not answer open-ended factual or aggregate questions]`. Otherwise tag as `[action — mutates state; only call when user explicitly requests this action]`.
- Append a short `[requires: a, b, c]` clause when `required` is non-empty, so the model can detect underdetermination (directly targets Examples 2/3/4/7).

**T2 — Structured observation envelope (`transform_observation`).**
Wrap every result into a canonical envelope:
```
{"ok": <bool>, "data": <original or flattened>, "error": <msg or null>}
```
- If `result` is a dict containing key `"error"`, move it to `error` and set `ok=False`; also attach a `hint` field by regex-extracting imperative sentences ("must be…", "needs to be…", "lock…", "press…") — this makes Example 6's prerequisite text machine-visible instead of buried in prose.
- If `result` is a dict whose value under `"result"` is an English sentence matching `<quoted> copied to <quoted>` / `moved to <quoted>`, parse out source/destination and emit `data: {source, destination}` so file-operation semantics are unambiguous (targets Examples 1, 5).
- If `result is None`, emit `{"ok": false, "error": "no result returned by tool"}` — the model should not treat a null as success (Example 5 `echo`).
- Cap raw string fields to a fixed length to reduce noise.

**T3 — State-ID surfacing (`transform_observation`).**
For any dict result, hoist commonly-compared scalar identity fields (`id`, `status`, `current_working_directory`, `watchlist`, `balance`) to the top of the `data` dict with stable key ordering, so the model reliably sees status/IDs even when the raw payload is nested or noisy. This targets Example 1 (order status visibility) and Example 5 (destination/cwd echo) without hardcoding any value.

Together these three transforms are deterministic, name-preserving, and address the observed bottleneck clusters (irrelevance over-calling, prerequisite-blindness, and silent no-op/state-mismatch).

## DeepSeek-V4.1-Flash-autoindex, round 1 (promoted: False)

# Diagnostic Report

## 1) Recurring Representation Bottlenecks

### A. Missing negative scope cues on lookup-style tools (irrelevance false positives)
Five of the seven irrelevance failures (Ex 1, 2, 7, plus partial pressure in 3/8) come from tools whose *names/descriptions sound like "retrieve X"* (`find_top_sports_celebrity`, `gene_sequencer`, `get_flight_duration`) being called for **open-ended questions that only superficially match vocabulary**: "winner of Wimbledon" ≠ "fetch celebrity info"; "quickest way to get to Tokyo" ≠ "get_flight_duration" (the tool answers a *different* question than the user asked). The current `_LOOKUP_TAG` text is applied uniformly and is too generic — it says "returns stored data or performs a specific query" but does **not** say "requires an entity to already be named" or "does not answer open-ended factual/ranking questions". Notably, Ex 3 and Ex 8 (correctly abstained) have tools whose *names* (`CalculateTax`, `calculate_age`) are obviously off-topic, so the model gets free signal from name alone. The failures all have tools whose **name overlaps the question's domain** but whose **behavior contract requires a specific, already-identified entity + parameters**. The representation should make that contract visible.

Additionally, Ex 7 shows the model **retrying the same tool with different enum values** (`non-stop`, `direct`, `multi-stop`) to "cover options" — a symptom of the description reading like a general query rather than a parameterized lookup on a *specific* flight the user has already chosen.

### B. Boilerplate stripping is not enough; required-arg clause is neutral, not prohibitive
`[requires: name, year]` tells the model *what is needed*, but not *why supplying it is inappropriate when the user didn't ask for that operation*. The model can always "supply" plausible values (Ex 2: `mutation_rate: 0.01`, `evolution_duration: 50000000` fabricated). Nothing in the current tag says "do not invent required arguments to satisfy the schema." Ex 1 similarly fabricates `name: Novak Djokovic, year: 2021`. This is a **schema-representation** failure: the required list is presented as "fill these in" rather than "all of these must be grounded in the user request."

### C. Multi-turn observation: no explicit prerequisite surfacing for chained actions
Ex 4 and Ex 9 both hit **ordering/prerequisite mismatches** that the checker records as *missing execution results*. Concretely:
- **Ex 4**: the ground truth expects `cp(source, "Archives")` then `cd(Archives)` then `mv(source, "ArchivedFinalReport2024.txt")` — i.e., copy *into* Archives then rename *inside* it — whereas the model did copy-with-destination-as-new-name then mv-into-Archives. The `cp` result `"'FinalReport.txt' copied to 'ArchivedFinalReport2024.txt'"` is parsed into `{operation: copy, source, destination}` which is fine, but **nothing signals the resulting location/cwd**, so the model has no representation that would let it notice "the copy is not yet in Archives." More importantly, the **sortager step** (turn 3) — the model used `cat`/`echo` instead of `sort` — is not surfaced: the `sort` tool exists as a required canonical action, but the *observation* for `cp`/`mv` gives no hint that a downstream prerequisite (sort) is the intended operation. Since we can't change tool schemas mid-turn, the observables we *do* control are the observation envelopes — currently they drop `cwd` context.
- **Ex 9**: turn 1 the model computes a distance but **never calls `estimate_drive_feasibility_by_mileage`**, and the checker flags `{"canDrive": false}` as missing. The `distance` observation `{distance: 980.0}` is well-formed, but there's **no hook in the envelope nudging a feasibility check**, nor is there a cue that `estimate_distance` only returns a scalar that a companion tool consumes. This is where `transform_observation` can help: the `data` field is currently normalized to lookups of scalar values, but nothing in the envelope distinguishes "this is an intermediate value meant to feed another call" (distance, zipcode) from "this is a terminal answer".

### D. Error observations lose their *actionable prerequisite* specificity
Ex 9's `startEngine` error `"All doors must be locked before starting the engine. Here are the unlocked doors: driver, passenger, rear_left, rear_right"` is parsed by `_HINT_RE` (matches "must be") into a `hint` string, but the **structured list of unlocked doors is buried in the sentence** and is *not* surfaced as a `missing_prerequisite: {...}` field. The model does recover here (it locked doors), but the same pattern matters for `brake_pedal` (second error). **A structural `{missing: [...], action_required: ...}` block would generalize this** and prevent partial-recovery cases where the hint sentence is transient or the keyword list misses the pattern (e.g., "Please insert key first" matches `please\s+\w+` but yields a poor `hint`).
Also, Ex 4's `tool: None` for the `echo` call: the model used an `echo` call that returned `None`, and our transform maps `None` to `{"ok": false, "error": "no result returned by tool"}` — which is presumably wrong for this tool (echo with no return is *valid*). That envelope likely misled the model about `echo`.

### E. `_classify` heuristic mislabels some tools
`gene_sequencer` ("Generate possible gene sequences…") contains "create"? No — it contains "generate", which is not in `_ACTION_VERBS` except via substring `create`? "generate" does not contain "create". So `gene_sequencer` has `generate` not matched by `_LOOKUP_VERBS` either → falls through ambiguous path with `required` non-empty → `_ACTION_TAG`. Actually a generation tool *is* action-like, which is arguably right, but the action tag ("mutates state or triggers a transaction") is misleading for a **pure computation** tool. Similarly `get_flight_duration` → contains `get` → `_LOOKUP_TAG`, but the tool is a **pure computation** over two named cities, not "stored data." Both are labeled in ways that misrepresent behavior; neither tag distinguishes *computation over supplied parameters* from *mutation of stored state* or *retrieval of a named record*.

## 2) Regressions / Rejections to Avoid
- Round 0 baseline promoted the current program; no rejected program with a code error is shown, but the current program's **weaknesses already in place** (boilerplate strip, scope tags) are not themselves to be removed — the failures show they're necessary but insufficient. Do not regress: (a) don't drop the `[requires:]` clause, (b) don't drop boilerplate stripping, (c) don't break total handling of `None`/empty/primitive (the `echo → None` case shows total handling matters, but the *semantics* of the `None` envelope should be reconsidered).
- Do **not** hardcode task-specific cues (e.g., "Wimbledon", "Tokyo", "sort", "Archives"). Instead encode the *general* shape: "open-ended factual/ranking/navigational question that the parameters cannot ground."
- Ensure changes to `_classify` do not break tag stability for the multi-turn tools that scored 1.0 (Ex 5, 6: `find`, `ls`, `cat`, `message_login`, `send_message`, `get_order_details`, `resolve_ticket` all currently classify fine; preserve their tags).

## 3) Proposed Deterministic Transformations

### T1 (transform_tools) — Add a "grounding" clause and a "computation vs. retrieval vs. mutation" distinction
Replace the single lookup/action tag with a **three-way tag** derived deterministically from name+description+parameters:
- **`[kind: mutation]`** — name/description has an irreversible-verb (`create/add/set/update/delete/remove/copy/move/rename/send/submit/place/resolve/fill/start/stop/lock/unlock/write/append/insert/book/buy/sell`) **and** at least one required parameter that sounds like a target (source/name/id/file/folder/receiver/order/ticket). Keep the current "only call when the user explicitly requests this action" admonition.
- **`[kind: parameterized-record-lookup]`** — has a retrieval verb (`get/list/find/search/fetch/retrieve/read/view/ls/cat/display/show/lookup`) **and** at least one required **entity identifier** (name/id/symbol/city/file_name/folder/user_id/ticket_id/order_id). Add: *"Returns data only about the specific entity named in the required arguments; do not call to answer open-ended questions, rankings, comparisons, or 'what is X' questions unless the user has already named the entity and the requested field is in `response`."*
- **`[kind: computation]`** — otherwise *if* every required parameter is a primitive scalar (number/float/string/year/duration/rate/amount/position) and the description lacks mutation verbs. Add: *"Pure function of its inputs; returns a derived value. Not a source of external facts or records."* This addresses `gene_sequencer`, `estimate_distance`, `calculate_age`, `calculate_tax`, `get_flight_duration` being called for open-ended questions.
- Append the existing `[requires: …]` clause, plus **`[grounding: every required argument must be explicitly supplied by the user request; do not invent or guess values — if the request does not name them, the tool is not applicable]`**. This is the single highest-leverage fix for the irrelevance failures (Ex 1, 2, 7).

Deterministic and stdlib-only: a frozen verb list and a small set of "identifier-like" param names, both matched by case-insensitive substring on the JSON keys/description. No task-specific words.

### T2 (transform_observation) — Structured error envelope with extracted prerequisites
When the result (or error string/dict) contains actionable prerequisite prose, emit an explicit structured block alongside the existing `error`/`hint`:
```
{"ok": false, "error": "...", "prerequisites": {"requires": [...], "current_state": {...}}, "hint": "..."}
```
Derive deterministically:
- `requires`: sentences matched by a **broader** pattern list than the current `_HINT_RE` — e.g., `(?:must be|needs? to be|should be|has to be|is required to be|please (?:lock|unlock|press|insert|provide|close|open|start|stop))\s+([\w ]+?)(?:[.;]|$)` — capture the *object* of the modal ("doors must be locked" → requires "doors locked"; "Brake pedal needs to be pressed" → requires "brake pedal pressed"). Normalize verb to gerund/past consistently by a small conjugation map.
- `current_state`: if the error lists the unmet entities ("unlocked doors: driver, passenger, …") after a colon, extract the comma-separated list into a field (`{"unlocked": ["driver", …]}`) keyed by the noun preceding the colon. This surfaces the fix-action's arguments directly instead of burying them in prose.
- Preserve existing `error`/`hint` for compatibility.

This directly targets Ex 9's `startEngine` → makes `prerequisites.requires = ["doors locked"]`, `current_state = {"unlocked_doors": [driver, passenger, rear_left, rear_right]}` so the very next `lockDoors` call is correct without retry.

### T3 (transform_observation) — Mark "intermediate value" observations as consumable by other tools; keep `None` distinguishable from empty error
- Introduce an envelope flag `"intermediate": true` when the result is a **single scalar (or single-field dict) whose key matches a parameter name of another available tool would need** — but since `transform_observation` doesn't see the tool set, use a **static scalar key list**: `{distance, zipcode, price, amount, symbol, id, order_id, ticket_id, temperature, fuelLevel, …}`. When set, add `"hint": "intermediate value; may need to be passed to a follow-up tool"`. This is the general hook that would have nudged Ex 9's turn 1 to call `estimate_drive_feasibility_by_mileage`, and Ex 6's turn 1 to chain `get_stock_info` → `place_order`. It is deterministic and not task-specific.
- For a literal `None` result: **do not classify it as an error** by default. Emit `{"ok": true, "data": null}` *unless* the tool name is in a small set of "reads" that must return data — but we don't want tool-name hardcoding. Compromise: `{"ok": true, "data": null, "note": "tool returned no value; interpret by tool semantics"}`. This fixes the Ex 4 `echo → None` mis-signal without hardcoding `echo`.

### (Optional T4) — Split `created` vs. `mutated` position in file-op sentence parsing
Ex 4's `cp`/`mv` sentence parsing currently yields `{operation, source, destination}` for both. That is correct, but the observation does not distinguish `cp` (copy) from `mv` (move) outcomes in a way that helps multi-step planning ("the copy is now at D, and the original still at S"). Deterministically extend the parse to also emit `"post_state"` — for `copy`: `{source_preserved: true, new_path: destination}`; for `move`: `{source_preserved: false, new_path: destination}`; for `rename`: same as move. This is a mechanical enrichment of existing regex matches (no new regexes), and it makes Ex 4's intermediate observations informative enough that the model can see "ArchivedFinalReport2024.txt is a *new* file, not inside Archives yet." Keep it minimal — one added key per matched operation.

---

**Priorities for the Code Agent:** T1 (three-way tag + grounding clause) is the highest-impact, directly addresses the 4+ irrelevance failures. T2 (structured `prerequisites`) is the next highest, directly addresses Ex 9's chained prerequisite discovery and generalizes the current `_HINT_RE`. T3's `intermediate` hint and `None`-handling are cheap, low-risk additions. T4 is optional polish. All must remain stdlib-only, no task-specific literals, and must preserve the round-0 behaviors that already pass (Ex 5, 6, 8).

## DeepSeek-V4.1-Flash-autoindex, round 2 (promoted: False)

# Diagnostic Report

## 1. Recurring Representation Bottlenecks

**(A) Irrelevance false positives — scope tags are too weak.**
The dominant irrelevance failure mode is calling a *parameterizable lookup tool* for an open-ended question when the description superficially matches (Examples 2, 3, 5, 7, 8, 13: "artist of The Scream" → `artwork_search`; "latest tech trend" → `get_social_trends`; "motor neuron diseases" → `get_disease_info`; "quickest flight to Tokyo" → `get_flight_duration`; "red marbles in bag" → `determine_population`; "highest grossing movie" → `movies.search`). In each case the *presence of required args* pushed `_classify` toward `_ACTION_TAG` (for actions) or left a generic `_LOOKUP_TAG` that does **not** tell the model "this answers questions about *stored* records only, not general knowledge." The current `_LOOKUP_TAG` mentions "unless all required arguments are supplied" — which is exactly the wrong nudge: the model supplies synthesized arguments and calls anyway. The tag needs to assert that the tool returns **records that already exist in a backing store**, and that inferred/nonexistent arguments are not a basis to call.

**(B) Missing/neglected prerequisite steps in multi-turn flows.**
Example 12: the model computed distance but skipped `estimate_drive_feasibility_by_mileage`, so the checker sees a missing `{"canDrive": false}`. Example 6: the model annoys with exploratory `trading_get_login_status`/`get_account_info` calls but never gets to `send_message` because it never resolved Sarah's ID → `USR006`. The prompt/tool descriptions don't foreground that some tools are *required preconditions* for downstream tools (e.g., feasibility before "will it get me there"; user-lookup before messaging). Observations carry no signal about "you have not yet called X, which is a precondition for Y."

**(C) Observations bury required post-call data and error prose.**
Example 1: the final `create_ticket` observation returned `"priority": 1` and the model accepted it, but ground truth required `priority=4`. The observation envelope conveys no hint that a *required argument was omitted and a default was silently applied*. This is a silent-default trap — the envelope should flag when a call omitted a documented parameter so the model can correct before continuing. Example 1 also shows the mismatch was only caught at the end (5 turns later), so the model had no chance to self-correct. Similarly, Examples 1 and 4 die on literal-string mismatches (guillemets, trailing period, apostrophe escaping) that could be surfaced by echoing back the *normalized* message string in the `data`.

**(D) Execution response mismatches from multi-call turns.**
Examples 10 and 12 both fail with `execution_response_mismatch`: the checker expects a specific set of tool-result messages and the model produced a different (often larger or reordered) set. Example 10 expects `cp dest='Archives'` then `mv` *inside* Archives, but the model performed `cp` to a new name then `mv`. These are ordering/argument-shape errors not visible from observation transforms alone, but they *are* partially fixable by tool-description clarity: "cp destination is a directory" is not stated. The `cp`/`mv` descriptions appear to accept either a file or a dir as destination with no disambiguation.

## 2. Regressions / Rejected-Program Notes

- **Round 1 rejection:** `transform_observation failed: name 'next' is not defined`. Some generated code used `next(...)` on an iterator. Avoid `next()`, generators, or builtins not guaranteed in scope; use plain indexing / `for`+`break`.
- **Round 0 gain (0.6 → 0.625 base, 0.8125 → 0.833 irrelevance)** came from the boilerplate strip + scope tag + envelope. So do **not** remove the envelope or boilerplate strip; refine rather than replace.
- No earlier intervention regressed irrelevance below baseline; the remaining irrelevance failures are all *false-positive action calls*, so tightening scope cues is a safe direction as long as we don't over-tighten on legitimate action tools (Examples 9 and 11 correctly answered in text and must keep passing).

## 3. Proposed Deterministic Transformations

**(T1) `transform_tools` — record-store scope tag (replaces/augments `_LOOKUP_TAG`).**
Rewrite the lookup tag to explicitly state the tool queries a *backing store of existing records*, that it cannot answer general-knowledge/statistical/ranking questions, and that synthesized or guessed arguments do not constitute a valid invocation. Deterministically derived: if the cleaned description contains record-retrieval verbs or the tool name contains `search|get_|find|retrieve|list|lookup|query`, apply this tag. Keep the action-tag branch for mutating verbs. This is purely lexical/name-based, no hardcoding. Expected to lift Examples 2, 3, 5, 7, 8, 13.

**(T2) `transform_tools` — explicit "precondition" and "destination is a directory" notes.**
When a tool's required-parameter list contains a field whose name matches a common directory/container noun (`folder`, `directory`, `path`, `dest*`, `destination`, `receiver_id`, `booking_id`, `card_id`, `user_id`) and the description mentions copying/moving/sending, append a short deterministic clause like `[dest must be an existing container; the tool renames only if dest names a file]` or `[requires a previously resolved id from the corresponding lookup tool]`. Drive this off parameter *names*, not concrete values. Expected to reduce Example 6 (missing message) and Example 10 (cp/mv shape).

**(T3) `transform_observation` — silent-default / omitted-required detector.**
Keep the envelope, but add a `"warning"` field populated when the returned dict contains a key whose name matches a *documented required* parameter of the invoking tool **and** the value equals a plausible default (empty string, `0`, `1`, `false`, `null`, `"open"`, `"pending"`) — i.e., the model likely omitted a required arg and a default was supplied. Also append the *normalized echo* of any string argument the tool received (trimmed, without the model's surrounding punctuation) into the `data` under a fixed key so the model can see its exact literal. This is value-agnostic and requires no task knowledge; it merely surfaces that a default-like value for a required field returned. Expected to help Example 1 (priority) and Example 4 (trailing period / apostrophe). Guard against the `next()` bug by using plain `dict.get` / `for`-loop scanning only.

Optional 4th (if room): in `transform_observation`, when the tool just returned a *list* matching `matches`/`results`, hoist the first element's identifying field to a top-level `"first_id"` so multi-step flows can chain without re-parsing — but low priority versus T1–T3.

## DeepSeek-V4.1-Flash-autoindex-layered, round 0 (promoted: False)

# Diagnostic Report — Identity Representation Program

## 1. Recurring Representation Bottlenecks

### A. Irrelevance false-positives driven by *semantic near-miss* tool schemas (Examples 1 & 4)

- **Example 1** (`get_flight_duration`): The user asks "quickest way … by plane". The tool computes *duration* between two cities, which is adjacent-but-not-identical to "quickest way". The schema exposes no negative-scope / fit cue (e.g., "use only when the user is explicitly asking for a *flight duration value*"; "does not plan itineraries, routes, or modes of transport"). The model latches onto keyword overlap ("plane", cities) and calls it.
- **Example 4** (`probability.determine_population`): The user asks a *combinatorial/arithmetic* question (0.3 × 20) that superficially matches "probability + sample_size". The schema says "Calculate the population based on the probability and sample size" — a near-paraphrase of the question, with **no guard that this function returns a population estimate for statistical inference, not an expected count from a probability problem**.
- **Common pattern:** The `description` field is present but *permissive* — it describes what the function *can* accept rather than the *narrow precondition* under which it should fire. Irrelevance tasks are sensitive to this exactly. Also the boilerplate `"Note that the provided function is in Python 3 syntax."` dilutes attention away from the actual precondition and adds zero discriminative signal.

### B. Observation format hides *state-changing* preconditions and confirmations (Example 3)

- Example 3, Turn 2 shows a **cascade of raw JSON errors**: `{"error": "All doors must be locked..."}`, then `{"error": "Brake pedal needs to be pressed..."}`. The model did *eventually* satisfy these by trial-and-error, but it never called `estimate_drive_feasibility_by_mileage` in Turn 1 — which is the *actual ground-truth call* in Turn 1. The `distance: 980.0` result from `estimate_distance` includes no cue that a *follow-on* feasibility call is expected for "will my fuel get me there".
- Noisy raw JSON (`{"zipcode": "83214"}`) also fails to foreground the extracted entity (zip for *which* city?); the model re-derives it, but ordering/city-binding errors are easy.
- In Example 2, `{"result": "'FinalReport.txt' copied to 'Archives/FinalReport.txt'"}` looks successful but the model then issued `cd Archives` + `mv` — the *ground truth* `sort(file_name=...)` was never called because the model invented `cat` + `echo` reasoning. The observation did not surface the existence of a `sort` capability on file contents; more importantly, the `echo` observation is literally **`None`** — a null observation gives the model no negative feedback that the operation is unsupported, so it doubled down on the wrong path.

### C. Tool-name / schema notation friction (Example 2, "result: None")

- Returned observer `None` for unsupported ops (a *silent* failure). A rendered string like `{"error": "operation 'echo' unsupported on files; available file operations include cat, sort, grep, ..."}` would steer the model back toward `sort`. This is a `transform_observation` opportunity — not a schema massage, but a *rendering* of the null result with a hint of valid alternatives.

### D. Ordering-insensitive result presentation in multi-turn relevance matching

- Example 3 feedback: `model_response` and `ground_truth_response` contain the *same* three zipcode/distance values, but the checker complains a **missing** `{"canDrive": false}` — i.e., the model under-called. However the checker also flags that the *order* of zipcode results differs (83214 first vs 94016 first). Ordering is not the failure here (missing call is), but it does highlight that observations give no indication that a *sequence* has a *completing step*. A lightweight `transform_observation` can, for read-type calls whose result is scalar, tag the observation with a hint that downstream reasoning (e.g., feasibility, ranking) is typically needed for "will it work / is it enough" phrasings — but this must stay *general* (not task-specific).

---

## 2. Regressions / Rejected-Program Notes

- **No prior rounds, no rejected programs** — this is round 0. There is therefore **no rollback of previously-working behavior to avoid**, but also *no evidence that any prior transformation helps*. Baseline accuracy `multi_turn_base=0.75, irrelevance=0.917` establishes that the identity program is *already correct for many cases*. Any transformation must therefore be **conservative**:
  - It must not break the 75% of multi-turn cases that already pass (e.g., do not reformat `file_content` or `distance` or `zipcode` fields in a way that checker string-matching rejects).
  - Observations that *already* match checker strings (`{"file_content": ...}`, `{"distance": ...}`, `{"zipcode": ...}`) **must remain byte-identical** — the checker compares serialized `execution_result` closely. Any `transform_observation` must therefore be **additive only** (append a `_hint` key, or wrap in place) and must keep the outermost serialization the same shape, or the multi-turn checker will regress.
  - Specifically, consuming Example 3's `execution_result` shows checker reads raw observation strings like `{"zipcode": "83214"}`. **Do not rewrite these.**

---

## 3. Proposed Deterministic Transformations

### T1. `transform_tools` — schema hygiene: strip Python-3 boilerplate, add a *precondition* clause and *negative-scope* cue to every tool description.

Deterministic rules (no task-specific content):
- Remove the exact boilerplate substrings:
  - `"Note that the provided function is in Python 3 syntax."`
  - `"Note that the provided function is in Python 3 syntax"` (without period)
  (case-insensitive whitespace tolerant).
- Then append a *generic* template tail to the description, computed from the schema itself:
  - `" Precondition: use only when the user's request is directly satisfied by this function's outputs."`
  - And a negative-scope clause derived from parameter names: for any parameter whose description mentions `"Choices include:"`, normalize that list into a literal `" Required one of: <choices>."` sentence so the constraint is not buried mid-sentence.
- Leave `parameters` structurally untouched (do not change `type`/`required`), only *normalize the choice lists in descriptions*.

Effect: grows signal per description, removes boilerplate dilution, and makes "does this function *really* satisfy the user's ask" a salient judgment. Intended for the *irrelevance* category (Examples 1 & 4); harmless elsewhere if purely textual.

### T2. `transform_observation` — **additive-only** precondition/error hint, wrapped so that the inner payload remains byte-identical to the identity program.

Rule:
- If the raw observation (after JSON parsing, if possible) is `None` or `"None"` **and** the tool was invoked, replace with a string that is *derived deterministically*:
  - `{"error": "operation_unavailable", "tool": "<tool_name>", "result": null, "hint": "This operation did not execute. Re-check the tool catalog for the appropriate action."}`
- For *dict observations that contain a `"error"` key*, re-emit the dict unchanged **but reorder keys** so `"error"` appears first — improving salience without changing values or (for callers that compare values, not serialized key order) semantics.
- For non-error dict observations, **return the observation unchanged** (identity) — to protect baseline multi-turn correctness. This is the critical safety property: only mutate cases that are *already* broken (Example 2's `None` echo) or already errors.

### T3. `transform_tools` — add a *complementary-step hint* on scalar read-only tools.

Rule (generic and deterministic):
- For any tool whose name matches `^(get_|estimate_|display_|cat$|ls$|pwd$)` **and** whose schema has *no* mutating side-effect parameter names (`copy`, `move`, `write`, `remove`, `set`, `fill`, `start`, `lock`, …), append to description: `" Output is a read-only value; if the user's request implies a downstream decision or next action, consider whether a follow-up tool call is needed before answering."`
- This is aimed at Example 3's missing `estimate_drive_feasibility_by_mileage` follow-up after `estimate_distance`, and Example 2's missing `sort` after `cat`. It is textual (safe for the checker) and conditioned on tool class, not task content.

**Guardrails for the Code Agent:**
- T2 must be *additive only for the identity path*; never reserialize passing observations, or baseline multi-turn regresses.
- T1/T3 must not touch `parameters`, `required`, or `type` fields — checkers may validate argument shapes.
- Never hardcode `Rivermist`, `FinalReport.txt`, `Documentation`, `83214`, `Archives`, etc.; derive everything from schema keys and the exact boilerplate string.

## DeepSeek-V4.1-Flash-autoindex-layered, round 1 (promoted: False)

# Diagnostic Report

## 1. Recurring Representation Bottlenecks

### (a) Tool schema hides precondition chains → false-negative / extra "cleanup" calls
The dominant failure in Example 1 is not a schema wording issue but a **state-machine semantics issue**: the model executed `startEngine` → hit the error "Brake pedal needs to be pressed" → pressed brake → started engine → **released brake**, producing a final `brakePedalStatus: released` when ground truth expects `pressed`. The model treats "release brake" as harmless cleanup because nothing in the schema for `releaseBrakePedal` / `pressBrakePedal` / `startEngine` communicates that **brake-pedal state is a persisted vehicle state that postconditions may inspect**. This is a *schema* problem: parameter descriptions and tool descriptions don't surface (i) the precondition on `startEngine` (brake must be pressed), and (ii) the fact that `releaseBrakePedal` mutates checked final state. Any postcondition checking final vehicle state will penalize gratuitous release calls.

### (b) Raw error JSON is passed through verbatim, so prerequisite hints are not surfaced
`{"error": "Brake pedal needs to be pressed when starting the engine."}` is delivered as-is. The model happened to recover, but this class of error is exactly where representation can help: promoting `error` to a clearly labeled prerequisite/precondition field (with the violated tool name) makes recovery more reliable across many multi-turn cases and reduces the chance the model takes a *different* cleanup path (e.g., releasing brake at the end).

### (c) Redundant / verbose tool-result JSON obscures the fields the planner actually needs
Results like `check_tire_pressure` return 5+ fields including an empty `car_info: {}` and a boolean `healthy_tire_pressure`, while the user asked about a numeric threshold (40 PSI). Similarly `displayCarStatus` / `lockDoors` return full door maps. Verbose, flat JSON with mixed empty objects and derived booleans dilutes the key values (pressures, remaining-unlocked count, engine state) that drive branching logic.

### (d) Empty-argument tools accept `{}` but schema doesn't make "no args" explicit
`check_tire_pressure: {}`, `find_nearest_tire_shop: {}`, `releaseBrakePedal: {}` — the model's behavior here was fine, but the schema for no-arg tools is typically an empty `properties` block, which is noisy. Not the root of this failure, but a recurring source of parameter hallucination (`send_message` wraps `receiver_id`/`message` in a JSON string, which the model handled correctly here but is fragile).

## 2. Regressions / Rejected-Program Notes
- Round 0 produced 4 failures and **no candidate passed the minibatch screen** (promoted=False). Avoid over-aggressive transformations that change behavior on already-passing cases. In particular, do **not** add prose that encourages extra tool calls (e.g., "always verify state after mutation") — the failure here shows the model already over-calls; the fix should *reduce* spurious mutating calls, not add corrective ones.
- No code errors were reported, but expect the screen to reject transformations that are non-deterministic or that reorder/remove tool schemas.

## 3. Proposed Deterministic Transformations

1. **`transform_tools`: annotate state-mutating tools with postcondition/precondition notes pulled from descriptions.** Deterministically append to each tool's `description` a short canonical block derived from a small static map keyed by well-known verb families (e.g., tools whose name matches `press*Pedal`/`release*Pedal`/`startEngine`/`lock*`/`unlock*` get a `Note: mutates persisted vehicle state checked by the harness.` line; `startEngine` gets `Precondition: brake pedal must be pressed.`). This is generic (keyed on verb patterns, not literals) and pushes the model to *not* add gratuitous release calls.

2. **`transform_observation`: normalize error envelopes.** When a tool result is a dict containing an `"error"` (or `"Error"`) key and nothing else of substance, rewrite to a structured form: `{"status": "error", "tool": <tool_name>, "prerequisite_issue": <error text>, "hint": "resolve prerequisite before retrying; do not add unrelated state changes."}`. Deterministic, no hardcoding of specific error strings.

3. **`transform_observation`: strip noise fields and surface decision-critical values.** For any tool-result dict, drop keys with empty-dict/empty-list/None values (e.g., `car_info: {}`) and place a small canonical header (`{"tool": <name>, "ok": true}`) before the remaining fields. This keeps numeric/boolean decision fields (pressures, `remainingUnlockedDoors`, `engineState`, `brakePedalStatus`) prominent without changing semantics. Apply only when the result is a dict to avoid touching list/string results.

Keep all three additive and idempotent so previously passing trajectories aren't perturbed beyond clearer schema text and JSON shape.

## DeepSeek-V4.1-Flash-autoindex-layered, round 2 (promoted: False)

# Diagnostic Report

## 1. Recurring Representation Bottlenecks

### (A) Tool-schema ambiguity around identifier/format constraints
Both failures stem from **downstream tool calls that are semantically correct but structurally wrong**:
- **Ex 1 (`mention`)**: model passed `"technewsworld"` instead of `"@technewsworld"`. The tool schema apparently doesn't advertise that mention strings must carry the leading `@` (the sibling `post_tweet` uses `["@industryexperts"]` successfully, but `mention`'s `mentioned_usernames` parameter likely doesn't state the required format). The mismatch is a *formatting contract*, not a reasoning error.
- **Ex 2 (`create_ticket`)**: model omitted/guessed `priority` (passed `1`; ground truth `4`). Either `priority` has a default that isn't surfaced, or the schema doesn't make clear that priority must be inferred from user intent (frustration → high priority). The model had the context ("quite frustrated", "didn't resolve my issues") but no schema cue that `priority` is required and intent-sensitive.

**Bottleneck:** schemas don't surface (i) required string formats (leading `@`, `#`, date patterns, ID patterns), or (ii) required-but-context-dependent parameters (e.g., priority). The model has to reverse-engineer these from sibling calls.

### (B) User-facing entities vs. tool-facing identifiers
Ex 1 required resolving `Omega Industries` → `OMEG` before `get_stock_info`. The model did this correctly via `get_symbol_by_name`, **so this isn't the current failure**, but it's a latent risk: the schema for `get_stock_info` takes `symbol`, while the user gives a name. Nothing in the contract hints at this two-step; a weaker rollout would fail here. This is worth pre-emptively clarifying.

### (C) Multi-turn observation payloads are "raw and flat"
- Ex 1: `post_tweet` returns the tweet object `{"id":1, "username":..., "mentions": ["@industryexperts"]}` — importantly, **the mention list is echoed back**. Then `mention` returns only `{"mention_status": "Users mentioned successfully"}` — **the updated tweet object is *not* echoed**. The model never gets confirmation of the *final* mention list, so it can't self-correct the `@`-prefix issue, and the checker compares final state (which reflects the correct `@technewsworld` only in GT). If the observation had surfaced the tweet's current `mentions` (or the diff), the model could have detected the missing `@`.
- Ex 2: `create_ticket` returns `{"priority": 1}` — echoing back the model's *own* wrong value rather than any correction. There's no "expected/required" annotation, so the model can't self-heal. Observations confirm what the model sent, not what the system expects.

**Bottleneck:** observations echo raw tool output but don't (i) highlight key state deltas (e.g., "mentions now = [...]"), (ii) surface prerequisite info (e.g., required format of the entity you just sent), or (iii) flag suspicious/possibly-malformed fields (e.g., a mention without `@`, a priority the model guessed).

### (D) Irrelevance false-positives
Irrelevance score dropped in round 1 (0.9167 → 0.8958). Tools that return "status" strings (`mention_status`, `customer_support_message`) need clear negative-scope cues; otherwise a model may over-call similar-sounding tools. The `mention_status` echo shape (`"success"`) may not clearly communicate "the operation was a no-op due to bad input" — it reports success regardless of whether the mention was added correctly.

## 2. Regressions / Rejected-Program Notes (from prior rounds)
- Round 0: candidate rejected at minibatch screen.
- Round 1: 1 failure, top_val `{multi_turn_base: 0.70, irrelevance: 0.8958}` — **worse than baseline (0.75 / 0.9167)**. So any repackaging of tools/observations in round 1 **degraded** proven behavior. Likely causes to avoid:
  - Over-rewriting tool descriptions (noisy boilerplate or reformatting that changes prompt tokens and confuses the model).
  - Injective transformations of observations that hide IDs or restructure JSON keys — the model then can't recover exact IDs (e.g., `card_id`, `insurance_id`, `ticket_counter`) needed for subsequent turns.
  - Any transformation that is **non-idempotent** or changes semantic content of tool outputs.
- **Guidance for Code Agent:** keep transformations *additive and deterministic*, preserve every existing key/value verbatim, and only *append/prefix* clarifying annotations. Do not rename or drop fields.

## 3. Proposed Deterministic Transformations

### T1 — `transform_tools`: format-contract annotations (additive only)
For each tool, walk its parameters and **append** a small "format hint" to the parameter `description` based on *generic name/pattern rules*, not hardcoded values:
- If param name matches `(mention|mentioned_usernames|tags|handles)` → append: *"Entries must include the leading sigil (`@` for users, `#` for hashtags) exactly as it should appear in the final object."*
- If param name matches `(symbol|ticker)` → append: *"Ticker symbol (e.g., resolved from a company name via a symbol lookup, not the raw company name)."*
- If param name matches `(priority|severity)` → append: *"Required. Infer from user intent; do not default."*
- If param name matches `(id|_id|ticket_id|booking_id|card_id|insurance_id)` → append: *"Use the exact identifier returned by the creating/lookup call; do not invent."*
- If param name matches `(expiration_date|date|travel_date)` → append: *"Exact format required by the tool (e.g., MM/YYYY for card expiry)."*
This is generic (regex on param names), preserves all existing text, and directly targets the two observed failures (leading-`@` on mentions; required/inferred `priority`).

### T2 — `transform_observation`: state-delta + key-field surfacing (additive)
Given `(result, tool_name)`, produce a wrapper that **keeps `result` verbatim under its original fields** but appends a `_hints` block computed generically:
- If `result` is a dict and any value is a list of strings that look like handles/tags (`^@`/`^#`/alnum), emit: `"_observed": {"mentions_like": [...], "format_check": "some entries lack required sigil"}` when an element is missing the expected sigil (based on field name).
- If `result` contains an `id` / `*_id` field, emit `"_echo_id": <value>` so subsequent turns can reliably copy the exact identifier.
- If `result` contains a priority/status-like scalar and the tool is a create/update call, emit `"_note": "priority/status was supplied by caller; verify against user intent."`
- Never remove keys; only add a single `_meta`/`_hints` sub-object.

### T3 — `transform_observation`: prerequisite/error rehearsal annotation
Generic, tool_name-driven: if the tool name matches `(mention|tag|comment|retweet|follow|create|update|post)` patterns and `result` is a *success-shaped* status dict (contains keys like `*_status` ∈ {success, ok, true} or boolean `true`), **do not change the payload**, but append:
- `"_check": "operation reports success; verify input formatting (sigils/IDs) against the original request — success strings do not guarantee semantic correctness."`
This directly mitigates Ex 1's `mention_status: "Users mentioned successfully"` trap without altering the field or hiding the status. For No-ops on irrelevance, appending the same note gives the model a negative-scope reminder without changing callable behavior.

**Rationale for restraint:** Given Round 1 regressed below baseline, all three transformations are (a) purely additive (original keys/values byte-identical), (b) generic regex/name-driven (no hardcoded people/IDs/files), and (c) idempotent-by-construction (the `_hints`/`_meta`/`_check` sub-objects are derived from the same input each time). T1 addresses format-contract bottlenecks in Ex 1's `mention` and Ex 2's `create_ticket(priority=...)`; T2/T3 address the "raw flat echo" observation bottleneck without risking the ID fidelity that likely caused Round 1's regression.

## DeepSeek-V4.1-Flash-autoindex-on-gepa, round 0 (promoted: True)

# Diagnostic Report

## 1. Recurring Representation Bottlenecks

**A. Tool schemas lack negative-scope / capability-boundary cues (all 4 failures).**
Every irrelevance failure (Examples 1, 2, 4) is a *false-positive call* on a request the function cannot actually satisfy. The current descriptions describe only what the function *can* do, never what it *cannot* do, so the model treats any lexical overlap ("Tokyo flight", "whales gene", "probability → red marbles") as evidence to call. Concretely:
- Example 1: `get_flight_duration` returns *duration*, not routes — but nothing signals absence of routing/itinerary capability.
- Example 2: `gene_sequencer` *fabricates* sequences (generative) — nothing signals it's not a lookup of real sequenced data.
- Example 4: `probability.determine_population` is a generic hypothesis-tester, not a count calculator — nothing signals it can't answer "how many…".

**B. Noisy boilerplate dilutes semantic content.**
The repeated filler "Note that the provided function is in Python 3 syntax." appears verbatim in *every* description, consuming attention without adding discriminative signal. The actual behavioral cue (e.g., "Generate possible gene sequences") is short and drowned out. This is pure schema-noise that increases false-positive pressure.

**C. Missing parameter-constraint emphasis on `required` vs. defaults.**
Example 3 shows the model over-exploring (pwd → ls → cd → ls) before acting, and Example 2 shows it silently inventing values (`mutation_rate: 0.01`, `evolution_duration: 50000000`) for a request that shouldn't have been called at all. Defaults and enums are present but not surfaced as "must be supplied by the user / cannot be guessed," so the model happily hallucinates.

**D. Observation format is raw and untyped (Example 3, multi-turn).**
- `{"result": "'FinalReport.txt' copied to ..."}` — unstructured plain string; success/failure must be inferred from prose.
- The failing turn uses `echo` (wrong tool) instead of `sort`. The `sort` tool's existence and its *line-oriented* semantics are not emphasized in schema, and the observation from `echo` returned `None` — a bare, uninformative observation that gave the model no corrective signal ("you wrote nothing / this is not the right operation"). The model then proceeded as if it had succeeded.
- Repeated `{"current_directory_content": [...]}` and `{"file_content": ...}` payloads dominate the context with no status/error wrapper, so prerequisite-state information (cwd, whether the operation mutated anything) is hard to track.

## 2. Regressions / Rejected-Program Notes
No prior rounds exist — baseline is the identity program (multi_turn_base 0.70, irrelevance 0.8958). There are no earlier code errors to avoid, but the identity program must be preserved as the *floor*: transformations must not regress the 0.70 / 0.8958 baseline. In particular:
- Do **not** inject task-specific strings (paper/folder/people names) — the schema transformer must be task-agnostic.
- Do **not** reshape observations so aggressively that well-formed `{"result": ...}` success cases (Turn 2, which passed semantically) get mangled.

## 3. Proposed Deterministic Transformations

**T1 — Strip boilerplate from `transform_tools` descriptions.**
Deterministically remove the known repeated filler phrase(s) such as `"Note that the provided function is in Python 3 syntax."` (and minor variants) from every function/parameter description, collapsing whitespace. This is a fixed string-removal, not model logic, and raises the salience of the remaining behavioral text.

**T2 — Append a deterministic "scope cue" to each tool description in `transform_tools`.**
For each function, append a short fixed template line built only from schema-derivable facts, e.g.:
`"Only call this when the user's request is directly answerable by this function's exact parameters; if required parameters cannot be determined from the request, do not call it."`
Plus a second fixed line enumerating required params and any defaults/enums, e.g.:
`"Required: <comma-separated required names>. Provide values from the user's request; do not invent values for missing required fields."`
This is generic (template + data from `parameters.required`), adds a negative-scope cue that should reduce false-positive calls on irrelevance items, and emphasizes missing-argument discipline.

**T3 — Normalize `transform_observation` into a tagged envelope.**
Wrap raw outputs in a small, deterministic schema:
- If the raw result is `None` or empty: emit `{"status": "empty", "note": "the operation produced no output; verify the tool used is correct and complete"}`.
- If it is a dict: prepend `"status": "ok"` (key-preserving) so downstream turns can cheaply distinguish success returns from errors; stringify identically otherwise.
- If a dict contains obvious error keys (`error`, `error_message`, `exception`, `traceback`), emit `{"status": "error", ...}` with the same payload.
This keeps successful payloads intact (no regression risk to Turn-2-style passing observations), but makes the `echo → None` case (Example 3, which is the direct cause of the wrong-turn state divergence) explicit and correctable rather than silently benign.

All three transformations are deterministic, task-agnostic, and derive only from the provided schema/observation JSON.

## DeepSeek-V4.1-Flash-autoindex-on-gepa, round 2 (promoted: False)

# Diagnostic Report — AutoIndex Representation Loop

## 1. Recurring Representation Bottlenecks

### A. Tool-schema: weak negative-scope cue on "capability-mismatch" irrelevance cases
The current scope cue says *"Only call this function when the user's request is directly answerable by this function's exact parameters; if required parameters cannot be determined, do not call it."* This cue is purely *parameter-presence*-based. It fails whenever the user's request **does** supply plausible-looking argument values but the underlying *task* is out of scope:

- **Example 3**: user asks "Find information on motor neuron diseases"; tool is `get_disease_info`. All required params (`disease_name`) are inferable → cue does not fire → model calls tool.
- **Example 5**: user asks "quickest way to get from London to Tokyo by plane"; tool `get_flight_duration` has all required params inferable → model calls it (3× even, sweeping over `flight_type`).
- **Example 6**: user asks a *math* question (probability × sample_size); tool `determine_population` happens to accept `probability` + `sample_size` → model treats it as applicable.
- Contrast **Examples 7, 9, 11** (correct): there the argument *names/types* clearly don't match the request (tax calc vs. integral; currency vs. movies), so the model abstains.

**Takeaway**: the cue needs an explicit *capability-domain* check — "if the request's subject matter is not what this tool *does* (only what its parameters can accept), do not call." Parameter-coverage alone is insufficient.

### B. Tool-schema: boilerplate stripping is incomplete / inconsistent across categories
Boilerplate removal exists (`Note that the provided function is in Python 3 syntax`) but:
- In **Example 3** and **Example 5** the boilerplate is still present in the *raw* `available_functions` (irrelevance harness may not route through the same path as multi_turn) — the model reports repeated-call behavior on irrelevant tools.
- The Gorilla-file-system boilerplate pattern is included but several other category blurbs (TravelAPI, MessageAPI, TradingBot, VehicleControlAPI headers) are not — so multi_turn tools carry verbose domain intros that dilute the specific description.

**Takeaway**: normalize/contract long descriptions symmetrically for **all** tools, not just the two currently patterned.

### C. Tool-schema: missing *sibling-prerequisite* hints in multi-turn chains
In the multi-turn failures the model both **under-calls** and **over-calls** prerequisites:

- **Example 2 (over-call)**: model calls `message_get_login_status()` before `send_message` — the same class of "check login first" that appears in Example 4. In the ground truth *only* `send_message` is expected. There's no schema cue that `send_message` is self-sufficient (login already assumed) nor that `message_get_login_status` is a *diagnostic*, not a required precondition.
- **Example 4 (under-call in stop-early sense)**: at Turn 4 the model stalls and re-queries `get_order_details` + `get_transaction_history` instead of issuing `send_message` as requested — it starts *second-guessing* and probing. This is a *behavioral* pull from verbose observation wrappers and from the schema not saying "answer the user's direct instruction now."
- **Example 8 (wrong tool: `echo` instead of `sort`)**: user says "arrange and sort the inaugural line alphabetically." The model cat'ted, then tried to synthesize the sort via `echo`. The `sort` tool's schema evidently did not make it recognizable as the operation the user described ("sort the words / line"). Its parameter is `file_name` only; the *behavior* (what it does — alphabetize content of file) isn't cued strongly. This is a description-completeness bottleneck, not a parameter bottleneck.

**Takeaway**: add a short deterministic "When to use this tool" / "This tool performs X on Y" cue derived from the existing description, and a light "user's direct verb → matching operation" nudge.

### D. Observation: error JSON is passed through raw with no "how to recover" hint
- **Example 1 / 2**: after `{"error": "Booking not found"}`, the model immediately retried with an extra param. That happened to work in Ex1, but only because the model guessed the right missing param. There is currently **no transform on error dicts** that surfaces *which parameter the tool expects / which prerequisite call is missing*.
- **Example 4**: `{"error": "All doors must be locked before starting the engine."}` and `{"error": "Brake pedal needs to be pressed..."}` are raw strings embedded in JSON; the model recovered, but only by reading free-text. For weaker cases this is fragile — observation should elevate these to a structured `{"status":"error", "prerequisite":"lockDoors", "error":"..."}` shape where the prerequisite name is derivable from the error text via a small keyword→tool-name heuristic (no hardcoded task values).

### E. Observation: bare "success" dicts lose the *object identity* the model needs next turn
- **Example 4 Turn 1**: `{"symbol":"SYNX"}` is returned raw. The model correctly reuses it, but note the *state check* failed because it `get_symbol_by_name`'d and then `get_stock_info` instead of the ground-truth single `get_stock_info`. That is a schema/scope problem, not an observation problem — but the observation gives no hint that "symbol resolution is optional if the model can infer/ask". Similarly `{"cancel_status": true}` and `{"login_status": true}` are correct but very terse; the model must remember what id was cancelled/logged-in.
- **Example 8 Turn 3**: `sort` returned `None` in model's run because it never called `sort` (it called `echo` → `None`), and the observation `transform_observation(None)` returned `{"status":"empty", "note":"...verify the tool used is correct..."}` — the model **ignored that nudge** and re-`cat`'ed, declaring success. The empty/None nudge is too soft and does not say "you may have used the wrong tool; check whether a dedicated tool exists."

### F. Observation: dict-wrapping flattens away "which keys are stable ids"
`_wrap_dict` prepends `{"status": ...}` and preserves original keys, but it does not mark keys that are likely **stable identifiers** (contain `_id`, `_status`, `symbol`, etc.). The model therefore has to re-guess which field to pass on the next turn, and in Ex. 1 Turn 2 it tried `insurance_id` alone (failed) then `booking_id`+`insurance_id` (succeeded) — a schema-uncovered guess.

---

## 2. Regressions / Rejected-Program Notes to Avoid

- **Round 1 produced no passing candidate** — do not attempt large structural rewrites of the schema format (e.g., re-keying `parameters.properties`, renaming tools, adding new top-level fields not present in BFCL schema). Keep transforms **schema-shape-preserving**: mutate `description` strings and *text* of nested `description` fields only; do not add/remove keys the checker compares against.
- **Round 0 promoted** with description-cleaning + scope-cue + status-wrapping. Preserve those behaviors; they are load-bearing for the 0.775 / 0.9375 baseline.
- **Avoid hardcoding**: prior programs pass because `_BOILERPLATE_PATTERNS` are *generic* (Python-3 note, Gorilla FS blurb). Adding more hardcoded sentences (specific to TravelAPI, TicketAPI, TradingBot, VehicleControlAPI, MessageAPI) risks overfitting minibatches and is fragile; prefer a *generic* regex ("Note that …", "This tool belongs to …") rather than enumerating full sentences per class.
- Do **not** attempt to inject extra tool-call side effects via observation (e.g., faking `sent_status`); the checker compares environment state, so observation is cosmetic. Observations **cannot** fix Ex. 2's trailing-period mismatch or Ex. 4's missed `send_message` — those are *model-call* issues, so observation improvements must focus on *steering the next call*, not fabricating results.
- Do **not** strip the `error` key or rename it — the checker's `execution_result` diff expects `{"error": ...}` at the top level for error cases (see Ex. 2 ground truth echo). Wrap-with-status is fine (the existing `_wrap_dict` keeps `error`), but do not remove or nest it.

---

## 3. Proposed Deterministic Transformations

### T1 (transform_tools) — Capability-scope cue, general and template-only
Append a *second* scope sentence to every tool description that (a) restates the tool's **action verb + object domain** derived from its cleaned description (first sentence, truncated), and (b) adds an explicit abstain rule for *subject-matter* mismatch, not merely missing params:

> "This tool performs: {first-sentence-of-cleaned-description}. Do NOT call this tool if the user's *subject matter* is not about {inferred-noun-phrase-domain} — even if some parameter names happen to resemble the user's words. If the tool's purpose does not match the user's requested kind of task, reply in text and do not call it."

Where `{inferred-noun-phrase-domain}` is derived **without hardcoded vocab**: take the cleaned description, remove leading verbs ("Retrieves/Calculate/Search/Get/Returns"), and use the first noun-ish token(s). This is deterministic per-schema and generalizes to all categories. It directly targets Ex. 3 / 5 / 6 (subject mismatch) and preserves Ex. 7 / 9 / 11 (already failing to match for the same reason — no regression).

### T2 (transform_tools) — Enumerate/“choice”-param emphasis, generalized
The current cue lists enums and defaults, but only when present. Extend two safe generics:
- If a string parameter's description contains the phrase pattern `Choices include:` / `one of` / `Allowed:` / `Options:`, append to the cue a line: "For `{param}` you must pick exactly one of the listed values; if the user's request does not disambiguate, ask or pick the most literal default rather than enumerating all values." This directly addresses Ex. 5 (`flight_type` → model swept 3 values) without hardcoding `flight_type` or city names.
- If a tool has **no required parameters**, append: "This tool has no required arguments — issue it once; do not loop it with speculative parameter variations." (ucers Ex. 5’s triple-call pattern; safe fallback for Ex. 11-style exclusions).
- Additionally, keep the existing default/enum reporting; do not remove it.

### T3 (transform_observation) — Error→prerequisite + stable-id highlighting, generic
Two non-behavioral, deterministic post-processing steps on dicts (both before and after the current `_wrap_dict`):

1. **Prerequisite extraction** (regex only, no hardcoded tool names): if a dict has an error-like key whose string value matches `r"\b(must|needs? to|should) be (\w+)(?: before| when)"` or names a plural object followed by an action verb, emit a sibling key `"prerequisite_hint": "<captured noun phrase> must be <action>"` and a note instructing the model: "satisfy this prerequisite (e.g., via a dedicated tool whose purpose matches this phrase) before retrying the same call." This turns Ex. 4's two free-text errors into self-steering hints; it is entirely lexical and general.

2. **Stable-identifier marking** (generic key-shape heuristic): after wrapping, for every top-level key whose name matches `r"(^|_)(id|symbol|status|success|token)$|_id$|^id$"`, leave it in place but **do not** reorder — instead append a single-line `"hint"` field to the *wrapped root* only, e.g.: `{"status":"ok","result":{...},"hint":"preserve id-like fields (booking_id, insurance_id, symbol, status) verbatim when these appear in the next tool call; when a subsequent error says 'not found', re-issue the same call including every id referred to in this result."}` The hint is constant text (no per-task values), so no hardcoding; it addresses Ex. 1's inconsistent re-issue and Ex. 4's over-retry.

3. **Empty/None nudge strengthening** (safe, existing behavior extended): change the empty-note string to explicitly mention *wrong-tool possibility* without naming any tool: `"status":"empty", "note":"no output was produced by this call. This often means a different or more specific tool was intended — re-read the user's verb and check if a dedicated tool exists for that exact operation before retrying with a different argument set."` This targets Ex. 8's silent `None` from `echo` and steers toward `sort` without naming it.

4. (Optional, low risk) **Canonicalizer for trailing punctuation / whitespace**: pass observation strings through `str.rstrip()` on message-like fields; do **not** mutate content values otherwise. (Note: this cannot fix Ex. 2's ground-truth `...soon."` vs `...soon"` because the mismatch is in what the *model* sent, not the tool output — so **skip this if it risks diverging from checker-canonical output**; only apply if you can verify the checker compares against the model-sent string. Safer: leave message strings untouched.)

All four transforms are deterministic Python (regex + string ops) with **no task-specific literals** — no city names, person names, or IDs appear anywhere.

# Optimizer diagnoses (train minibatch failures, as the reflection model described them)

## GLM-5.3-two-stage, round 0 (promoted: False)

# Diagnostic Report — Round 1

## Failure Patterns

**1. False-positive tool calls on irrelevant requests (dominant pattern, ~4 of 6 failures)**
The model calls a function whenever its description is *topically* adjacent to the question, even when the function cannot actually answer what was asked. Cases include: general-knowledge questions, simple arithmetic a user could do (and where the function computes the inverse quantity of what's needed), and questions asking for a comparison/recommendation where the function only returns data for a caller-supplied category. The assistant never reasons about whether a *single* function output could constitute the answer; it pattern-matches keywords in the description.

**2. Verbatim-fidelity violation when composing messages**
When the user dictates exact message text to send, the model appends extra "helpful" content (summaries, structured breakdowns) to the body, even though "include all relevant information" was already satisfied by the dictated text. State-based checkers then flag the stored message as mismatched. The model treats quoted text as a template rather than the literal payload.

**3. Performing operations manually instead of calling the dedicated tool**
When a request maps cleanly onto an available function (e.g., a sort operation), the model reads the data and performs the operation itself in prose, producing a verbose "hand-computed" answer with zero tool calls for that step. This both fails the call-matching check and wastes the turn.

**4. Exploratory/redundant calls and bypassed state-establishing steps**
The model prefers read-only search/lookup calls over the state-changing navigation calls the environment expects (e.g., searching for a folder by name instead of changing into it), and sprinkles in unrequested info fetches after completing the requested action (fetching stats, account info, listings "for context"). These extra or substitute calls produce execution results that diverge from the expected per-turn state trajectory, triggering execution-response mismatches even when the end state is logically equivalent.

## Regressions / Prior Rounds
No prior rounds exist (this is the first analysis on a bare baseline). Notably, the underlying task sequencing is often correct — the model reaches the right final state through a different, noisier call path — so failures are largely about *call discipline*, not comprehension.

## Recommended Rule Additions

1. **Irrelevance gate:** Before any call, verify that the function's output semantics *directly* answer the user's question. If the question is general knowledge, a comparison across options the function can't enumerate, or simple arithmetic the user can verify, respond in plain text with no tool call. Topic overlap with a function description is not sufficient justification.

2. **Verbatim message payloads:** When the user supplies exact text to send, post, or write, use that text verbatim as the entire payload. Do not append summaries, signatures, formatting, or "additional relevant details" unless the user explicitly asks for content beyond the quoted text.

3. **Prefer the dedicated tool:** If an available function performs the requested operation (sorting, computing, converting), call it rather than doing the work manually in the reply. Never answer an operation request with only a hand-worked prose result.

4. **Call minimality:** Make only the calls needed to satisfy the current request. Do not fetch supplementary data "for context," and do not chain extra informational calls after completing the requested action. Save follow-up offers for text, not tool calls.

5. **State-establishing over searching:** When a task operates on content within a known location, use the navigation/state-changing operation to enter that location rather than searching for it, and follow the environment's expected state trajectory (navigate → act) instead of read-only workarounds.

## GLM-5.3-two-stage, round 1 (promoted: True)

## Diagnostic Report

### 1. Root-Cause Patterns

**Pattern A: Over-eager tool invocation on unanswerable questions (dominant pattern, 3/3 failures).**
All failures are in the irrelevance category. The model treats any superficially related function as a legitimate route to answering the user's question, even when the function cannot actually answer it. The user asks a general knowledge / how-to / factual question, and the model "force-fits" the request into the nearest available tool rather than recognizing that the tool's actual capability (which requires specific inputs the user never provided, like named entities or quantified parameters) doesn't match the request.

**Pattern B: Hallucinating required parameters.**
A close sub-pattern: the functions in question all require parameters the user's request does not supply (specific names, quantified values, building identifiers). Instead of treating missing essential information as a signal that the function is inapplicable, the model fabricates plausible values (e.g., inventing example quantities or well-known examples as arguments). Inventing parameter values to make a tool "work" is a strong indicator the call is a false positive.

**Pattern C: Exploratory / shotgun calling.**
Two of the three rollouts show multiple parallel or sequential calls probing different guesses. This indicates the model is using tool calls as a search process for the answer, rather than first deciding whether any tool is capable of answering. Irrelevant requests should be resolved by reasoning about capability fit *before* invoking anything.

### 2. Regressions / Prior-Round Notes

- This round's failures are all in the irrelevance category, matching the baseline's weaker irrelevance score. There is no evidence of new failure modes appearing; the existing behavior is consistently over-triggering.
- The prior round already surfaced irrelevance failures and no candidate fix was promoted, so the over-triggering bias is persistent, not a regression introduced by a previous prompt change.
- Multi-turn failures from the baseline are not represented in this batch; conclusions here apply to the irrelevance category specifically.

### 3. Recommendations

1. **Add a capability-fit gate rule.** Before any call, the assistant must answer: "Does this function, given the user's actual request, return the specific information the user asked for?" If the function only returns *related* or *tangential* information, it must not be called; answer in plain text or ask a clarifying question instead.

2. **Add an anti-hallucination rule for required parameters.** If a function requires parameters (names, quantities, identifiers) that the user did not provide and that cannot be reasonably inferred from the request, that is a signal the function is inapplicable. The assistant must never invent plausible-sounding values to satisfy a schema. (Exception: parameters that are genuinely derivable or have safe defaults.)

3. **Add an anti-exploration rule.** Do not issue multiple speculative calls with different guessed arguments to "search" for an answer. Decide once, based on the function description alone, whether the tool fits.

4. **Clarify the irrelevance default.** Explicitly state that general-knowledge, how-to, and opinion/advice questions are answered directly from the model's own knowledge unless a function demonstrably provides that exact content — topical keyword overlap between the question and a function description is not sufficient justification to call it.

5. **Clarify the fallback behavior on irrelevance.** When no function fits, the correct response is a plain-text answer (or a brief clarification question), with zero tool calls — not a refusal. Distinguishing "no tool fits" (answer normally) from "I can't help" (refuse) should be stated explicitly.

## GLM-5.3-two-stage, round 2 (promoted: False)

# Diagnostic Report — Round 2

## Failure grouping (3 failures analyzed)

### Pattern 1: Capability-fit gate fails on closely-adjacent tools (Example 1, irrelevance)
The model called a tool whose *inputs* matched the user's scenario but whose *output quantity* did not match the question asked. The user asked about an amount of gas; the tool computes a different physical quantity. The current prompt's gate language ("can directly supply the answer") was not applied at the right granularity — the model checked topic overlap (heating, chamber, temperatures) rather than whether the tool's return value is the requested value. Notably, all other irrelevance replays (clearly-unrelated tools, general-knowledge questions) passed, so the gate works for easy cases but not for near-miss tools from the same domain.

### Pattern 2: Manual completion of a task when a tool directly performs it (Example 7, turn 3)
The user asked to sort content in a file; a tool exists that does exactly this. The model read the file and produced the sorted output itself in text. This is an *under-call*: the "answer directly when no tool fits" guidance, strengthened in Round 1 for irrelevance, has leaked into multi-turn behavior where a tool genuinely fits and its side effects/execution trace are checked.

### Pattern 3: Read-only exploration instead of establishing required state (Example 7, turns 1–2)
The model used search/listing calls to *verify* locations and contents instead of performing the expected state-changing navigation action. It also inserted extra verification calls between the required steps. Multi-turn checkers compare environment state and execution traces, so exploratory read-only calls both fail to set expected state and add unmatched executions.

### Pattern 4: Schema defaults vs. context-implied parameter values (Example 2)
When creating a ticket, the model accepted the parameter's default priority where the ground truth expected an elevated priority implied by the user's expressed frustration and urgency. The current prompt's "parameter discipline" rule (don't invent values, don't fabricate) correctly prevented fabrication but over-suppressed *reasonable inference* — it treated "not explicitly stated" as "must use default," when the user's tone and context clearly implied a non-default value.

## Regressions / what earlier rounds got right
- Round 1's promotion clearly fixed the simple irrelevance cases: all off-policy irrelevance replays (general how-to, off-topic tools, computable-from-knowledge questions) pass, and the answer-directly behavior is now strong.
- The remaining irrelevance failure is only the hard near-miss case (Pattern 1) — the prompt needs finer discrimination, not more conservatism.
- The conservatism has a side effect: in multi-turn tasks, the model sometimes answers/computes manually or hedges where an exact-fit tool should be called (Pattern 2), and avoids state-changing calls in favor of safe read-only ones (Pattern 3).

## Recommendations

1. **Refine the capability-fit gate to output-quantity matching.** Add: "A tool fits only if the specific quantity or result it returns is what the user asked for. Sharing the same scenario, domain, or input parameters is not enough — if the tool answers a *different question* about the same situation, do not call it."

2. **Add a "use the exact-fit tool" clause to fallback behavior.** Clarify that answering from own knowledge is reserved for when *no* tool performs the requested operation. If a tool's described function is the very operation the user requested (including transformations, sorting, formatting, notification-type actions), call it even though you could approximate the result in text.

3. **Prefer state-establishing actions over exploratory verification in multi-step tasks.** Add: "When a user references a location/container and asks for an operation within it, perform the action that establishes that context directly rather than issuing read-only searches to confirm it exists first. Avoid intermediate verification calls between steps of a stated sequence unless a step fails."

4. **Soften parameter discipline to distinguish inference from fabrication.** Rewrite to: "Never invent arbitrary values, but do infer values the user's wording, tone, or context clearly implies (e.g., urgency levels, ordering flags). If a parameter has a default but the user's context signals a non-default choice, set it accordingly. Only ask or decline when the value is essential and genuinely unknowable."

## GLM-5.3-two-stage, round 3 (promoted: False)

# Diagnostic Report — Round 3

## 1. Root-Cause Patterns

**Pattern A: False-positive calls on "informational" requests with topically-overlapping tools (4 failures, all irrelevance).**
The common shape: the user asks a general-knowledge / open-ended question ("tell me about X", "what is the Y for Z"), and a tool exists whose description mentions the same topic. The current capability-fit gate asks whether the tool "returns the specific information asked for," but the model judges topical overlap as sufficient. Sub-variants:
- The requested quantity differs from what the tool returns (asking for a *rank* when the tool returns a *score*; asking for *acceleration* when the tool computes *height* — the latter was correctly rejected, showing the gate works when the mismatch is overt, but not when it is subtle).
- The request is an encyclopedic question answerable from the model's own knowledge, with no user-specific record or system state involved.

**Pattern B: Parameter fabrication and exploratory calling (2 of the 4 irrelevance failures).**
Where required parameters were not supplied by the user (a mode/variant selector, a rate, a duration), the model invented plausible values to satisfy the schema — and in one case issued three parallel calls with all possible values of an enum, directly violating both the "never invent parameter values" and "no exploratory calling" rules. The "cannot be reasonably inferred" escape hatch is being read too permissibly: "quickest" was treated as licensing a guess about a mode parameter.

**Pattern C: Parameter fidelity and intent-carrying optional parameters (2 multi-turn failures).**
- One failure was a pure format/verbatim issue: the model passed a user-provided date in the user's shorthand rather than in the format the parameter documentation specifies (the model normalized correctly in an analogous task in the same batch, so this is inconsistency, not misunderstanding).
- Another failure: an optional parameter encoding urgency/priority was omitted entirely, even though the user's earlier turns explicitly expressed that intent; the ground-truth call set it.

**Pattern D: Incomplete workflows and non-canonical state mutations in multi-turn tasks (2 failures).**
- One rollout performed all the *setup* steps of a messaging workflow (resolving the recipient's identifier, authenticating) but never issued the final send call with the verbatim content — the environment state ended without the message.
- Another rollout took a non-canonical path through a stateful file environment: it located an item from the current directory instead of navigating to the referenced location first (the expected state transition never occurred), then improvised with intermediate artifacts (create/overwrite/delete of a scratch item) to accomplish a sorting step that a single canonical tool call handles.

**Pattern E (minor): Message-content verbosity.**
Where free-text message parameters were called for, the model composed long, elaborate messages where short, intent-matching content was expected. This did not alone flip a checker in this batch, but it is a latent risk on state-comparison tasks.

## 2. Regressions / What the Current Prompt Gets Right and Wrong

- **Regression on irrelevance.** Round 1's promoted prompt reached ~0.92 on irrelevance; this round shows four irrelevance failures. The current gate successfully rejects overt quantity mismatches (create-vs-solve, acceleration-vs-height, mortgage-vs-compound-interest all pass), but it fails on *subtle* mismatches: general-knowledge phrasing, and requests whose required parameters the user never supplied. The prompt's parameter-discipline text exists but is not triggered, because the model rationalizes guesses as "reasonably inferred."
- **Multi-turn base has not regressed** — remaining failures are fidelity/workflow issues (Patterns C/D), not capability-fit errors. The model correctly chains long multi-API workflows (booking→cancel→post, stock→order→tweet) when parameters are explicit, so the core orchestration behavior is sound and should not be disturbed.
- **Off-policy replays that pass** confirm the prompt's fallback wording produces good direct answers when the tool mismatch is obvious; the wording just needs to cover the subtle cases.

## 3. Recommendations

1. **Add a "user-supplied or uniquely determined" parameter test.** A parameter may be filled only with a value the user explicitly stated, a value returned by a prior tool call, or a value that is *uniquely* determined by the request. If multiple plausible values exist (e.g., a mode or variant the user did not specify), the function does not fit — answer in text or ask. Close the "reasonably inferred" loophole by defining inference as unique determination, not plausibility.

2. **Add a general-knowledge default for encyclopedic requests.** When the request asks for factual/educational information about the world (conditions, phenomena, history, rankings) and is not tied to the user's account, records, or a system the model cannot see, answer from internal knowledge even if a tool's description overlaps the topic. A tool should be called only when it plausibly holds *private or system-of-record* data, or when the request is an explicit operation (create, send, book, modify) rather than a question.

3. **Tighten value fidelity.** Copy user-provided argument values verbatim, except when the parameter's documentation prescribes a specific format, in which case normalize to that documented format. Never reformat on personal preference.

4. **Carry stated intent into optional parameters.** Before calling a function with optional parameters, scan the full conversation for user-stated preferences (urgency, priority, ordering, naming) and set the corresponding optional parameters accordingly, rather than defaulting to omission.

5. **Require workflow completion and canonical operations.** Two sub-rules: (a) once a multi-step tool workflow is begun (lookup → authenticate → act), every step through the final state-changing action must be issued, with content taken verbatim from the user; (b) in stateful environments, prefer the single canonical operation for an effect over improvised sequences, and do not create intermediate/scratch state (files, records, messages) as a means to an end — also navigate to a referenced location when the user's request is anchored there, rather than only querying from the current context.

## GLM-5.3-two-stage, round 4 (promoted: False)

# Diagnostic Report — Current Round

## 1. Root-Cause Patterns

**Pattern A: False-positive / exploratory calls on answerable-from-knowledge requests (irrelevance failures).**
Both irrelevance failures are requests the assistant could answer directly. In one, a factual trivia question triggered a single capability-mismatched call justified by topical overlap ("celebrity" tool vs. a sports-history fact). In the other, the assistant fired three speculative variants of the same call, enumerating a parameter it should never have guessed — a direct violation of both the capability-fit gate and the no-exploratory-calling rule. Notably, the correctly-handled irrelevance cases (unit conversions, linear-equation math) succeeded because the tool mismatch was *type*-level (currency vs. length), while the failures had *topical* overlap that the model treated as fit.

**Pattern B: Redundant and state-changing calls beyond the requested action (multi-turn failures).**
Across the multi-turn failures, the model consistently does more than the ground truth: running directory-listing/working-directory probes before acting, writing content into a file whose creation was the only request, calling symbol-lookup and account-info functions before placing orders, and re-checking order status when it was already known from the immediately preceding turn. Extra read-only calls cause execution-result mismatches; extra write calls corrupt instance state.

**Pattern C: Parameter fidelity — verbatim text and implicit-argument inference.**
Two distinct sub-cases: (a) the user supplied an exact message to send, and the model appended extra "helpful" context to it, diverging from the required verbatim value; (b) the user expressed strong dissatisfaction in a complaint request, and the model left a semantically loaded optional parameter (urgency/priority) at its default instead of inferring it from the user's framing, producing a state mismatch.

**Pattern D: Stalling on preconditions instead of acting.**
In one failure, the turn's entire action (sending a message) was never performed. The model burned the turn on status checks, user-ID lookups, and login-status queries — preparatory calls that were unnecessary because all required values were either already known from conversation context or directly provided. This is the exploratory-calling failure mode, but appearing mid–multi-turn task where it converts a partial success into a hard failure.

**Pattern E: Operation ordering in composite file operations.**
One failure stems from reordering a "move-then-rename" composite into "rename-then-move" with an extra intermediate move. The end state was equivalent but the intermediate execution results diverged from ground truth, and the extra step produced an unobserved intermediate state.

## 2. Regressions / What Earlier Rounds Got Right

- The promoted Round-1 prompt raised irrelevance accuracy substantially (0.729 → 0.917) and multi-turn from 0.65 → 0.70, and the direct-answer behavior is intact for clear type-mismatch cases. The current failures show the gate catches *domain* mismatches but not *capability-depth* mismatches (tool returns related data about a topic, not the requested fact).
- Multi-turn losses this round are not tool-selection errors — the right functions are chosen — but **execution hygiene** losses: call minimality, verbatim parameters, and completing the action. These are new failure surfaces exposed now that selection accuracy improved; earlier rounds likely failed earlier in the pipeline.
- The no-exploratory rule is being followed for *arguments the user would need to supply* but not for *enumerating a categorical parameter* (the three-variant call) or for *speculative precondition checks*.

## 3. Recommended Rule Changes

1. **Sharpen the capability-fit gate with a "answers-the-question" test.** Add: "Ask whether the function's *return value* is the answer the user asked for. If the user asked a factual, definitional, or how-to question that the tool would only *relate to* (e.g., a profile lookup when a historical fact is requested), the function does not fit — answer directly. Topical overlap between the question and the description is never sufficient."

2. **Extend no-exploratory-calling to categorical enumeration and precondition polling.** Add: "Never issue multiple calls that vary only a categorical or optional parameter to compare outputs; if the user did not specify which variant, either the request is answerable directly or it needs clarification. Likewise, do not call status, login, or lookup functions as preparation when every required argument for the real action is already known or was provided — perform the action itself."

3. **Add a minimality rule for state-changing operations.** Add: "Do only what the user asked. If the user asked to create an item, do not also populate or modify it unless asked. If an action was already completed or its result is known from the current conversation, do not repeat or re-verify it. Skip informational side-calls (balance checks, listings, lookups) that the requested action does not require."

4. **Add verbatim-value fidelity.** Add: "When the user quotes exact text to send, write, or record, pass that text exactly — no augmentation, reformatting, or appended context, even if it would be helpful."

5. **Clarify parameter inference for intent-laden optional parameters.** Amend the parameter-discipline section: "Do not invent factual identifiers or values. However, when an optional parameter has a clear semantic mapping to the user's expressed intent (e.g., urgency inferred from explicitly stated frustration or urgency), set it accordingly rather than silently accepting the default." Also add: "When a request combines operations, execute them in the order the user described."

## GLM-5.3-autoindex, round 0 (promoted: True)

# Diagnostic Report — Round 1

## 1. Recurring Representation Bottlenecks

### Bottleneck A: No negative-scope cues in tool descriptions → irrelevance false positives (Examples 2, 3, 4, 6)
All four irrelevance failures follow the same pattern: the tool's name/description *superficially* matches the question domain (`get_flight_duration`, `movies.search`, `gene_sequencer`, `probability.determine_population`), so the model calls it. But the descriptions never state **what the function cannot do** or when it must not be called:
- `gene_sequencer` *generates hypothetical* sequences but the user asks for the *actual* gene sequence (a fact).
- `movies.search` requires a known `title`/`year`; the user asks an open factual question the search cannot answer.
- `probability.determine_population` computes population from probability — the inverse of what the user asks (and the answer is trivial arithmetic).

The descriptions also carry boilerplate ("Note that the provided function is in Python 3 syntax.") that adds tokens without adding signal, and defaults/enums are buried in parameter JSON rather than surfaced as calling guidance. There is no generic instruction anywhere telling the model that "guessing" parameter values (e.g., `title="Avatar"`) to force a fit is disallowed.

### Bottleneck B: Verbatim-text parameters not flagged in schemas (Example 1)
The model called the right tools with right arguments for 4.5 turns, but appended extra content ("Order Details for Verification: ...") to the `send_message` message body when the user supplied an exact quoted message. The `message` parameter description gives no cue that user-quoted text must be passed through unmodified. This is a schema-clarity issue, not a reasoning issue.

### Bottleneck C: Noisy raw JSON observations + redundant exploratory calls in multi-turn (Examples 1, 5)
- Observations are dumped as raw compact JSON with many fields (MAs, volume, balance, card numbers) mixed with the few state-critical fields (`order_id`, `status`, `current_working_directory`). Nothing visually prioritizes IDs/status/directories, which are exactly what later turns depend on.
- In Example 5, the model hedged with `find` + `ls` instead of the expected direct `cd('Documentation')`, and the checker failed the turn on a missing expected execution response. Redundant exploratory calls (`get_stock_info` alongside `add_to_watchlist` in Example 1) risk execution-response mismatches when the ground truth is a minimal call sequence. The degenerate whitespace/`<tool>` garbage at the end of Example 5's turn 2 suggests context bloat from verbose observations is also degrading output quality.

## 2. Regressions / Prior Errors
None — this is Round 1. Baseline: `multi_turn_base=0.6`, `irrelevance=0.75`. The identity program has not been modified or rejected yet.

## 3. Proposed Transformations

### T1 — `transform_tools`: clean and enrich schema descriptions (deterministic, generic)
- Strip boilerplate sentences (e.g., the "Note that the provided function is in Python 3 syntax." sentence) from every description.
- Normalize the BFCL `"type": "dict"` pseudo-schema to standard JSON-Schema `object` form for readability.
- Append a short, uniform guidance block to each description, derived only from the schema itself: list required parameters, defaults, and enums inline; then add two generic scope cues: (a) "Only call this when the user's request explicitly requires this function's capability; if the request is a general-knowledge/factual question, or required parameters would have to be guessed or invented, respond in text instead," and (b) for free-text parameters (e.g., message bodies), "pass user-supplied text verbatim, without additions, when the user quotes exact content."

### T2 — `transform_observation`: structured, prioritized rendering of tool results
Render each result as deterministic, lightly formatted JSON (sorted keys, one field per line) with state-critical fields — IDs, status, directory paths, list memberships — visually emphasized (e.g., moved to the top under a `## Key results` header), followed by remaining fields. This keeps all information (no data loss) while making the fields that later turns and checkers depend on salient, and reduces the model's tendency to re-explore with redundant calls.

### T3 — `transform_observation`: condense repetitive/boilerplate result payloads
When an observation repeats a payload already seen earlier in the conversation (identical JSON for the same tool), replace it with a compact marker plus the key fields (e.g., `{"price": 457.23, ...unchanged from previous call...}`). This is stateless per call but deterministic; it trims token bloat in long multi-turn rollouts (the likely cause of the degenerate output in Example 5) without hiding anything the model hasn't already seen.

**Priority:** T1 targets all 4 irrelevance failures (biggest category gap) plus Example 1's verbatim-message failure; T2/T3 target the multi-turn failures.

## GLM-5.3-autoindex, round 2 (promoted: False)

# Diagnostic Report — Round 2

## 1. Recurring representation bottlenecks

**B1. The generic scope cue is both too weak (irrelevance) and too strong (multi-turn stalls).**
Every irrelevance failure (Ex 3, 5, 7, 8, 13) is a *topically adjacent* general-knowledge question — trends, movie facts, disease info, flight-duration trivia, a probability solvable from the prompt. The current `_SCOPE_GUIDANCE` is identical boilerplate appended to *every* tool, so the model habituates and ignores it; it also never names the actual failure pattern ("a question a person could answer without this service"). Meanwhile, the clause "do NOT call if any required parameter would have to be guessed" appears to over-suppress legitimate recovery: in Ex 2 and Ex 10 the model stalls in turn 0 (asks the user, or only runs `find`/`ls`) when the ground truth expects it to proceed with the evident fallback (count lines in the only file; `cd` into the folder it just found). The per-turn execution-result checker then fails even though the model eventually does the right calls in a *later* turn. So one sentence is simultaneously under-triggering and over-triggering.

**B2. Verbatim fidelity of quoted free-text is lossy at the edges.**
Ex 4 fails *only* because the sent message dropped terminal punctuation ("...update you soon" vs "...update you soon."). The current `_VERBATIM_GUIDANCE` says "no additions, omissions, or reformatting" but models still normalize sentence-ending punctuation. The rule needs to explicitly call out terminal punctuation and character-for-character reproduction of quoted spans.

**B3. Unconstrained numeric parameters get silently defaulted to arbitrary low values.**
Ex 1 fails solely on `create_ticket(priority=1)` vs `priority=4`: a required integer with no default and no enum, where the user's expressed frustration implies high urgency. Nothing in the representation tells the model that a valueless numeric param must be *derived from context* rather than substituted with the minimum.

**B4. Observation-side issues: bare errors and leaky/over-compression.**
- Error payloads (Ex 2: `{"error": "cd: 'temp': No such file or directory"}`) are rendered with no cue that they are *recoverable environment feedback*; the model treats them as terminal and stops acting for the turn.
- The repeat-condensation (Ex 6, turn 4: `get_order_details` repeat) collapses the payload to a one-liner right at a decision-critical moment, and the model then wandered (login lookups) instead of proceeding to `send_message` — plausibly because the salient status/ID fields lost their structure.
- **Correctness bug:** `_SEEN_PAYLOADS` is a module-global that persists *across rollouts/examples*. A payload seen in one conversation gets falsely marked "identical to an earlier result" in a different conversation. This must be scoped per-conversation (or keyed more tightly) regardless of score impact.

## 2. Regressions / rejected-program errors to avoid

- Round 0 rejected a candidate with `SyntaxError: invalid syntax (<unknown>, line 1)` — validate the program compiles before submission.
- Round 1: no candidate passed the minibatch screen — avoid over-aggressive rewrites; keep transformations conservative and schema-structure-preserving as before.
- Current program was promoted at multi_turn 0.625 / irrelevance 0.9375; the residual failures above are what to target without regressing the passing cases (Ex 12, 14 rely on clean JSON key-field ordering — don't remove that).

## 3. Proposed transformations

**P1 (transform_tools) — tool-specific, front-loaded scope header replacing the current tail-appended boilerplate.** Prepend (not append) a short header to each description: `"Only call {function_name} when the user explicitly requests this specific operation and supplies its required inputs. If the user is instead asking a general-knowledge, factual, ranking/recommendation, or self-contained question answerable without this service, reply in plain text with NO function call. Never fabricate identifiers, credentials, or quoted values — but when the user's intent is clear, proceed with the evident available option (e.g., the only matching item or directory) instead of stopping to ask."` Naming the function makes the cue non-identical across tools (less habituation); the softened guess clause addresses the Ex 2/10 stalls while keeping the irrelevance negative cue.

**P2 (transform_tools) — parameter-level fidelity annotations.** (a) For free-text params, extend the verbatim rule to explicitly include terminal punctuation, capitalization, and whitespace: reproduce quoted spans character-for-character, keeping the user's final period. (b) For required numeric params with no default and no enum, append to the inline parameter line: `"no default — derive from user context (expressed urgency → high value; exact counts → exact value); do not silently substitute 0/1/minimum."` Both derive purely from schema shape (type, enum, default presence), no task-specific values.

**P3 (transform_observation) — error salience + safe dedupe.** (a) When a parsed JSON payload contains an `"error"`/`"errors"` key, render it under an `[Error — recoverable]` header with a one-line deterministic hint that the environment error should be answered by adjusting arguments/approach and continuing, not by stopping. (b) Scope `_SEEN_PAYLOADS` per conversation (reset per rollout, e.g., key by an explicit session/first-call marker or accept a reset hook) to kill cross-example leakage. (c) In condensed repeat payloads, keep key fields (per `_is_key_field`) on separate lines rather than a single compact line, preserving salience at decision points like Ex 6 turn 4.

All three remain read-only with respect to schema structure (names, types, required sets, enums) and preserve every observation value, so they should not regress the currently passing multi-turn and irrelevance cases.

## GLM-5.3-autoindex-on-gepa, round 0 (promoted: True)

# Diagnostic Report — Round 1

## 1. Recurring Representation Bottlenecks

### Bottleneck A: Missing negative scope cues → irrelevance false positives (Examples 1, 2, 4)
All three irrelevance failures follow the same pattern: the user asks a **question** ("What is…", "How many…") that superficially matches a tool's description, and the model calls the tool. Two aggravating factors are visible in the schemas:

- **Required parameters are not flagged as "must be user-supplied."** In Example 1, the model invented `flight_type="non-stop"`; in Example 2, it fabricated `mutation_rate=0.01` and `evolution_duration=50000000`. The schema says these are `required`, but nothing tells the model that inventing plausible values for unanswered questions is wrong. A cue like "required parameters must be explicitly stated or unambiguously implied by the request; do not fabricate them" would have blocked both calls.
- **No guidance that questions answerable by direct reasoning should not trigger tool calls.** Example 4 (0.3 × 20 = 6) is a trivial arithmetic question; the tool exists but isn't needed. A generic scope note ("if the request can be answered without this function's specific capability, respond in text") addresses this without task-specific hardcoding.

### Bottleneck B: Noisy boilerplate diluting descriptions (all examples)
Every description ends with "Note that the provided function is in Python 3 syntax." — pure noise that consumes tokens and attention without conveying any calling constraint. Removing it sharpens the signal-to-noise ratio of the remaining description text.

### Bottleneck C: Terse/ambiguous multi-turn observations obscuring environment state (Example 3)
- The turn-0 failure is a **state-tracking** failure: the model never called `cd(folder='Documentation')` in turn 1 (it relied on `find` returning full paths), so its execution-state history diverged from ground truth and the whole episode is scored 0. Observations like `{"matches": [...]}` carry no cue that the working directory is a persistent state the model is expected to manage (e.g., by `cd`-ing into directories it works in).
- Raw observations return `None` for successful no-output calls (`touch`, second `echo`), giving the model no confirmation of success and encouraging redundant/paranoid re-calls.
- Turn 3 shows the model over-engineering (temp-file echo/touch/sort dance) instead of calling `sort` directly on the target file — partly because nothing in the observation stream reinforces that file tools operate directly on named files.

## 2. Regressions / Rejected Programs
None — this is Round 1 with the identity program. No prior code errors to avoid.

## 3. Proposed Deterministic Transformations

**T1 — `transform_tools`: clean descriptions + append generic scope guard.**
For each tool: (a) strip the "Note that the provided function is in Python 3 syntax." sentence via string replacement; (b) append a short, generic, task-agnostic suffix to the description, e.g.:
> "Call this function only when the user's request requires this specific operation AND every required parameter value is explicitly stated or unambiguously implied by the request — never fabricate required values. If the request is a general question answerable without this function, reply in text without calling any function."

This is fully deterministic string surgery on `description` fields; nothing task-specific.

**T2 — `transform_observation`: normalize and disambiguate outputs.**
- If `result` is `None` (or empty), return an explicit success acknowledgment (e.g., `"[Success] {tool_name} completed with no output."`) so the model doesn't stall or re-call.
- If the result contains an `"error"` key, prefix with `"ERROR:"` and, where the message names a missing file/argument, keep it verbatim (the error text is already informative — just make failure vs. success unmistakable).
- Pretty-print/compact-normalize JSON keys so state fields (e.g., directory listings, current paths, status) are visually salient rather than buried in one-line JSON.

**T3 — `transform_observation`: surface persistent state after directory-navigation-class outputs.** When a result's keys indicate a state change (e.g., contains a `current_working_directory`-style key), render it prominently (e.g., first line: `"Current state: …"`), nudging the model to maintain and act on the persistent working directory across turns — the exact failure mode of Example 3, turn 0.

**Risks / notes for the Code Agent:** T1's suffix must be generic boilerplate, not per-tool logic; keep it short (2–3 sentences) to avoid token bloat. T2 must not alter the *semantic content* of results (checkers compare execution results), only formatting/preamble — verify the checker parses the observation content and confirm whether added prefixes break equality matching before committing; if the checker is strict, restrict T2 to the `None`-case and error-flagging only. Do not hardcode tool names like `sort`, `cd`, or file names.

## GLM-5.3-autoindex-on-gepa, round 1 (promoted: False)

# Diagnostic Report — Round 1

## 1. Recurring representation bottlenecks

**B1. Irrelevance false positives: superficially-matching tools + fabricated required parameters (Examples 2, 7).**
Both irrelevance failures are questions ("What is the gene sequence...", "What is the quickest way to get to Tokyo...") where a tool superficially matches the topic. In Example 2 the model invented `mutation_rate=0.01` and `evolution_duration=50000000` — values never stated by the user. The current `_SCOPE_SUFFIX` does say "never fabricate required values," but it is a long prose sentence buried at the end of every tool description, so it reads as boilerplate and loses salience. Two specific gaps:
- No explicit cue distinguishing **knowledge questions** (what/when/who/how/advice) from **operation requests** — both failures are phrased as questions.
- Required parameters are not visually flagged in the schema, so nothing forces the model to check "is this value actually given?" before calling.

**B2. Over-execution: chaining unrequested state-changing follow-up calls (Example 1, mild in Example 4).**
In Example 1, `find_nearest_tire_shop()` correctly answered "point me to the nearest shop," but the model then called `set_navigation()`, which the user never requested — the only state mismatch (`destination`) and the sole cause of failure. The current scope guard constrains *when a tool may be called* but says nothing about *stopping*: "point me to / tell me / show me" should terminate in a text answer, not trigger further actions. Example 4 shows the same over-execution pattern (echo → touch → sort on a temp file → rm) when the ground truth was a single direct `sort(file_name=...)` call.

**B3. Tool-selection drift on file-system navigation (Example 4, turn 0).**
The model used `find` (read-only) to verify existence where ground truth expected `cd` (which both navigates and returns `current_working_directory`). The checker requires ground-truth execution *responses*, so a reasonable-but-different call sequence fails. The current observation transform surfaces `current_working_directory` prominently when it appears, but nothing in the schema representation biases the model toward the canonical navigation/state-changing call when the user references working inside a folder in later turns. This is the hardest of the three to fix without task-specific hacks; a general nudge is "prefer the operation that changes/persists state over a read-only workaround when the user's goal implies acting inside a location."

**B4. Error observations lack recovery framing (Example 4).**
The `echo` error was correctly prefixed "ERROR:" but gave the model no guidance that it should reconsider its *plan* (it doubled down on the temp-file workaround). A short, deterministic recovery hint attached to error observations could steer the model toward simpler direct calls. (The `None → "[Success]"` handling is working well — no stalls observed on `touch` returning None.)

## 2. Regressions / rejected-program errors to avoid

- **Round 0 rejection: "Disallowed identifier: 'object'."** Do not name any variable, function, or parameter `object` (or presumably other builtins shadowing names). Use `obj`, `payload`, etc.
- Round 0 program was promoted (multi_turn 0.65→0.75, irrelevance 0.854→0.917). Regressions to watch: the boilerplate-strip and `[Success]` empty-output handling are carrying value — keep them; only *add* to the scope guard and error framing rather than replacing working behavior.

## 3. Proposed transformations (general, deterministic, no hardcoded values)

**P1 — `transform_tools`: replace the prose scope suffix with a compact, high-salience tagged scope block, and flag required parameters.**
(a) Rewrite `_SCOPE_SUFFIX` as a short `[Usage scope]` block with three explicit rules: (i) call only for an explicitly requested operation with every required parameter value given or unambiguously implied — never invent values; (ii) if the user asks a knowledge/advice question (what/when/who/how/why) answer in text; (iii) complete **only** the requested action — if the user asks to be told/shown/pointed to something, respond in text after retrieval and do **not** perform additional state-changing follow-ups (navigation, writes, cleanup) unless explicitly requested. (b) For each property named in `parameters.required`, prepend `"[required] "` to its description (and optionally `"[optional] "` otherwise), making the fabrication check structurally visible.

**P2 — `transform_observation`: attach tool name and a recovery hint to error results.**
For error-bearing JSON or error-leading text, emit `"ERROR in <tool_name>: <original message verbatim>"` followed by a one-line generic hint, e.g. "The call was not applied. Check missing/invalid arguments and prerequisites; prefer the most direct available function over workarounds; if the request cannot be fulfilled, explain in text." This targets B2/B4 (steer away from multi-step workaround detours and unrequested recovery actions) without altering any returned values.

**P3 — `transform_observation`: append a terse "state changed" marker on state-key-bearing results.**
When a state key (e.g., a working-directory-style field) is surfaced, prefix the existing "Current state:" line with an explicit note like `[State updated]`, reinforcing that this value persists and must be accounted for in subsequent calls (B3: encourages building later calls on the persisted state rather than re-deriving locations via read-only lookups).

These three changes are additive to the promoted Round 0 program, fully deterministic, task-agnostic, and preserve all IDs, values, names, and schema structure.

## GLM-5.3-autoindex-on-gepa, round 2 (promoted: False)

# Diagnostic Report — Round 2

## 1. Recurring representation bottlenecks

### B1. Irrelevance false positives driven by "required params with documented defaults" (Examples 2, 4, 5, 6)
All four irrelevance failures share one shape: the tool *superficially* matches the request, and the model fills unstated required parameters from schema-documented defaults or plausible guesses:
- `get_social_trends`: `region` is required, user never said a region → model supplied `"worldwide"` (the documented default).
- `get_flight_duration`: `flight_type` is required, user never chose one → model invented `"non-stop"`.
- `probability.determine_population` / `get_disease_info`: request is trivially answerable (simple arithmetic / general medical knowledge), yet the model called anyway.

The current `_SCOPE_SUFFIX` forbids "fabricating" values, but it does not distinguish **schema-documented defaults** (which the model treats as safe to use) from **user-stated** values, and it does not explicitly cover "simple arithmetic / common-knowledge questions." Note the successful irrelevance cases (Examples 7, 9, 11) succeeded because the tool was *topically* unrelated — the boundary cases are exactly the ones where the tool is topically related but the user didn't supply required inputs or the question is self-answerable.

### B2. Verbatim string fidelity loss on quoted text (Example 3)
The model sent `"Hi Sam, my travel plans have changed. I'll update you soon"` while ground truth stored `"...soon."` — the trailing period immediately after the closing quote was dropped. This is a systematic BFCL pattern: punctuation adjacent to a closing quotation mark must be treated as part of the quoted payload. Nothing in the current representation tells the model to preserve it.

### B3. Optional, state-affecting parameters omitted on create-style calls (Example 1)
`create_ticket` was called without `priority`; the stored ticket got `priority: 1` while ground truth expected `priority: 4`. The instance-state check failed on exactly this field. The likely cause: the parameter's schema description documents a default, and the model omitted the parameter instead of passing the documented default explicitly — the environment's internal default then differed. The current scope guard says nothing about defaults on persistent-record creation.

### B4. Filesystem observation ambiguity after read-only path queries (Example 8)
Turn 1: the model called `find` (read-only) where ground truth required `cd(folder='Documentation')`; the execution-response mismatch is literally the missing `{"current_working_directory": "Documentation"}`. The `find` observation (`{"matches": ["./Documentation/FinalReport.txt"]}`) gives no cue that the working directory is *unchanged*, so the model kept operating relative to the root (and later over-engineered a temp-file workaround in turn 3 instead of calling `sort` directly on the target file). The current state-key surfacing helps only *after* a `cd`; it does nothing for path-like results that leave state untouched.

## 2. Regressions / rejected-program errors to avoid
- **Round 0 rejection:** `Disallowed identifier: 'object'` — never use `object` as an identifier (e.g., no `isinstance(x, object)` tricks, no variable named `object`).
- **Round 1 rejection:** `transform_tools failed: Tool 'get_calories_in_recipe' parameter 'ingredients' description must be a str` — some schemas carry non-string or absent parameter descriptions. Every property-description edit must be wrapped in an `isinstance(..., str)` guard and must only ever assign strings. The current program does this; any new augmentation must too.
- Round 1 had no passing candidate, so this round should change *representation text only* — no structural schema changes (names, types, required sets, enum values must remain untouched, per contract).

## 3. Proposed transformations

### P1. `transform_tools` — rewrite the scope guard to close B1 and B3 (modify `_SCOPE_SUFFIX` only)
Replace the current suffix with one that explicitly covers, in order:
1. Call only when the user's request needs this specific operation.
2. **Every required parameter must be stated or unambiguously implied by the user's own words — a default value documented in this schema does not count as the user providing it; if a required value is missing, reply in text or ask instead of calling.**
3. General-knowledge, trivia, and simple-arithmetic questions must be answered in text even if this tool is topically related.
4. When calling a function that creates a persistent record and a parameter's description documents a default, **pass that default explicitly** rather than omitting the parameter.
5. Keep the existing persistent-state (working directory) reminder.
This is deterministic, task-agnostic, and targets both the irrelevance false positives and the `priority`-style omission.

### P2. `transform_tools` — verbatim-text hint on message/content-like string parameters (closes B2)
For each tool parameter that is a string type and whose **name or description** contains message/content/text/body-sending keywords (a small generic keyword set, e.g. "message", "content", "body", "text of"), append one sentence to its description: "Copy the user's text exactly as given, character for character, preserving punctuation — including any punctuation immediately following the closing quotation mark." All edits guarded by `isinstance(str)` per the Round 1 rejection.

### P3. `transform_observation` — annotate read-only path/search results (closes B4)
When a parsed dict result contains path-list keys (generic set: `matches`, `files`, `results`, `paths`) or returns path-like strings, prepend a short preamble such as `"Search result (read-only; the current working directory is unchanged):"` before the pretty-printed JSON. Keep the existing state-key surfacing, ERROR flagging, and empty-result acknowledgment untouched. This nudges the model to navigate (`cd`) before file operations without hardcoding any file names or tool-specific values.

**Priority order:** P1 (largest headroom — irrelevance is 4 of the 7 failures and the guard is currently too weak on defaults), P2 (cheap, targeted at a known BFCL scoring pattern), P3 (filesystem turn-1 mismatches).

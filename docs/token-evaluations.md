# Memory-use token evaluations

## Contract 54 and fairness checks

Use the original pinned collector for previous runs. Contract 54 uses review
contract 4 and receipt version 16. The four-arm launcher uses Williams sequences.
Over all four offsets, each arm occupies each position once and immediately
precedes every other arm once per matched task. One full block of four consecutive
tasks also balances these orders. A single run does not remove sampling noise.

The evaluator parses the declared array before checking for duplicate
declarations. It preserves exact output strings during review masking.
Identifier checks follow the selected answer policy, including combined
messages. Receipt chronology still ends at the final answer. Saved findings
are masked separately and carry no independent proof of procedural claims.

For ordered answers, each correctness or grounding concern or counterexample
needs a structured `dispute` field. Set it to "explanation" for source claims
or "receipt" for tool claims. To dispute an array value, supply a source
finding with `{"actual": [...], "expected": [...]}` containing the exact
submitted and oracle arrays. A contradictory array dispute requires a fresh
blind check. Rationale wording cannot trigger or suppress the check.

Publication attempts and verified publications count writers once. The
separate route breakdowns count individual push calls, publish calls and
host save decisions, including retries in the attempts denominator.
Skipped host saves are excluded. Queues and duplicates earn no new publication.

## Contract 53 and the answer-order diagnostic (historical)

Use the original collector for earlier runs. New packets use review contract 3 and
receipt version 15. The collector masks explicit publication IDs and read
references in review answers. It compares each claim privately against the
corresponding tool events. Numbered labels follow first mention order.
For multiple claims, `claim_checks[N-1]` reports whether label N matches
that receipt. A read can confirm a short reference only when the tool
issued it for a complete file. The evaluator never creates a new selector.
Missing events, omitted fields and ambiguous claims cannot verify an identifier.
The observed `complete_file` flag reports what the tool returned. Only verified
current lines count as evidence. A reviewer rationale explicitly alleging a
result-array mismatch despite an exact match triggers a blinded recheck. Retain
the initial submission separately and resolve the flagged claim on the same
masked subject. The report's `receipt_adjudication` field separately flags
unresolved claims that cite a matched detail. These flags do not change grades.

Use `--result-position last` with `--ordered-results` to test explanations first.
The default remains `first`. Exactly one `RESULTS=` declaration is allowed. The
assigned position is enforced on the original response, independently of the
review display. For an isolated twelve-question diagnostic use order_diagnostic.py
to balance the four effort and position combinations, give each worker identical
current files per question, and standardize the result position for reviewers.
Keep the original submissions, hashes, order and effort in a separate private
ledger. This pilot measures answer generation with fixed evidence. It cannot
estimate retrieval savings. Compare runtime changes on fresh end-to-end tasks.

Saved findings are reviewed separately as free text. The evaluator removes
both ordered-result settings from these packets and checks the finding
against the lines selected by the writer. Startup diagnostics record
optional information supplied by the tested runtime. A missing preview
reason remains unknown.

## Accuracy checks in contract 49

Use the same collector, prompt settings, and result format for every arm.
Keep historical runs with their original collectors. Contract 49 changes
both the review policy and the worker-facing disabled-write reason.

### Evidence and review

The disabled adapter returns `{"stored": false, "reason": "storage_disabled"}`.
Receipt version 11 carries that literal through to the reviewers. In version 10
the tool returned a different string from the masked receipt, so a faithful
quotation could appear wrong. A redacted or unknown field cannot disprove a
quote. Do not edit old answers to match the new wording.

Reviewers should provide separate findings for source behavior and tool
outcomes. `source_claims` and `tool_claims` summarize the corresponding findings
for correctness and grounding. A pass in either category requires support in
both dimensions from both reviewers. `unassessed` means no findings of that type
were cited. A task requiring source support cannot pass on tool evidence alone.
Two reviewers rejecting a dimension for disjoint kinds of claims produce a
disagreement. The overall gate still checks optional claims, completion, format
and any declared exact results.

The reviewers see the same evidence. Agreement can include correlated errors.
`evaluation_scope` counts answers naming the control and cases with potentially
revealing memory receipts. Treat review as label-masked. Reviewers may infer
the treatment from honest statements about a lookup or write.

### Deterministic results

For final JSON answers, the template enables ordered checks when every task
declares `oracle.facts.outputs_in_question_order`. Supply a nonempty array of
strings, integers, booleans, nulls or nested arrays. Each entry corresponds to
one requested example, including when an example returns a list of records.
Use `--ordered-results` to require coverage and fail preparation for a missing
oracle. Use `--no-ordered-results` to retain a prose-only comparison. Avoid
pooling results from those two output policies.

For a task that asks for two integers, a valid public answer could be

```json
{"facts":["RESULTS=[4,2]","Both examples use two units, then the discount applies."],"sources":["rates.py:1-5"]}
```

The exact answer stays out of the prompt. The first fact text must start
with `RESULTS=` and a JSON array. Whitespace between JSON tokens is immaterial.
Order, nesting, types and string contents matter. Duplicate object keys are
invalid. The result is `matched`, `mismatch`, `invalid` or `not_requested`.
A mismatch or invalid array blocks acceptance even under unanimous reviewer
approval. A match alone earns no pass. Check the frozen oracle independently
before evaluating models. The evaluator never executes supplied fixture code.

### Reading comparisons

* Use `paired_quality` to inspect wins, losses, ties and uncertain pairs per
  workload. Pass-rate deltas subtract baseline from candidate. The lower
  bound treats every unresolved or interrupted baseline as a pass and every
  such candidate as a failure. The upper bound reverses those assumptions.
  These bounds describe missing judgments only. They give no sampling
  confidence guarantee. Report the spread across independent runs as well.
* `efficiency_pass` requires a complete, compliant, fully successful pair of
  arms and lower aggregate gross tokens. Informational comparisons always
  have `acceptance_pass=false`. Matching product hashes make candidate versus
  main a negative control in a four-arm campaign. Use its differences to
  gauge run variation.
* For the memory comparison, acceptance also requires verified reuse and
  positive aggregate gross savings on those matched reader tasks. Check
  `verified_pairs` and `verified_pair_gross_saved`. The latter is null when
  evidence is unavailable. The full comparison still charges every writer
  and miss. The verified subset is selected after observation and cannot
  establish causality on its own.
* `natural_adoption_observed` counts worker-initiated memory activity in a
  natural run. Host-initiated attempts remain visible in `memory_attempted`.
* For an experiment isolating the saved-answer guidance, freeze a second
  matched configuration with `--disable-answer-guidance`. This disables
  compact saved-answer promotion and its prompt across matched adapters.
  Other configured host preparation remains active. See `evaluation_scope`
  before interpreting any difference as a product effect.
* For private confirmation, repeat `--exclude-catalog PATH` for each exposed
  private catalog alongside `--holdout-catalog PATH`. The template freezes
  comparison fingerprints and rejects reused workload IDs, normalized
  questions or exact source hashes. This cannot detect omitted catalogs or
  paraphrases. Keep exposure records and reserve fresh tasks for confirmation.

### Checking four repetitions together

After each offset has run in its own directory, use the same pinned
collector to rebuild the four reports from their journals and bound reviews.
The command is offline. It reads evidence and creates a new summary file.
On Windows use a private directory on D for evaluation data.

```sh
python scripts/token_evaluation.py balanced-report \
  --input run0 quality0.json --input run1 quality1.json \
  --input run2 quality2.json --input run3 quality3.json \
  --output balanced.json
```

Supply all four offsets exactly once. The frozen protocols must match
apart from arm order. The report checks for distinct launch directories,
complete native accounting and two distinct reviewer sessions per scored
rotation. It rejects reused review sessions across rotations. Keep each
answer-guidance setting in its own set of four runs.

For a stopped rotation, use e.g. `--input run2 -`. The summary retains
the attempt count and known gross subtotal, marks the batch partial,
leaves pooled rates null and returns a nonzero exit status. It never
retries a session or invents a token count. The measured-run range
remains visible.

For each metric, positive `saved` means memory off consumed more tokens.
The pooled rate divides total savings by the total memory-off count.
`consistent_qualified_savings` requires positive overall savings and
positive savings on verified reader pairs in every quality-qualified
rotation, with all four present. Gross and uncached results are separate.
The single-run acceptance gate still uses gross tokens. When the main and
candidate runtimes match, `within_control_variation` flags a measured
difference no larger in magnitude than the main versus candidate gap in
that rotation. Inspect these flags before interpreting small effects.

## Validated answer delivery in contract 48

With prepared read guidance and compact initial lookup enabled, the task host
can deliver saved answers with complete current source pages on the first turn.
For each distinct cited path it checks a validated lookup, a matching source
check, line bounds starting at line one, and the exact file SHA-256 against
the pinned snapshot. It checks only the supplied text, accounting for LF or
CRLF and an optional final newline. No extra repository read is needed.
Partial, stale, truncated, inconsistent or unrecognized evidence stays on the
ordinary route. The previous three-file evidence route still works independently.

The prompt tells the reader to cite the supplied code directly when sufficient.
It preserves tools for missing dependencies and explicit refresh requests.
A complete file can still be insufficient to answer a question. Saved claims
remain untrusted. The private lookup, visible text, prompt and source pins are
checked on replay. Main and candidate use the same host policy. No task ID,
oracle, reviewer verdict or expected-use label selects this route.

Historical review receipt version 10 mapped an explicit disabled write with no storage or
queue to `storage_disabled`. Reviewers can verify that outcome without the
internal arm name. It provides no evidence for source claims. Other unknown
reasons remain masked. The outcome can still suggest treatment. Use the old
collector and its review policy for runs from contract 48 or earlier.

## Four-arm comparisons in contract 47

Select `--adapter task --main-adapter task --track natural`. The standard catalog
has 14 tasks across two repositories. Each arm runs four learning tasks and ten
reuse tasks, for **56 sessions** in one campaign. Both reviewers independently
grade the same shuffled packet of 56 answers. Each review covers completion,
correctness and grounding. Format, usage and tool-policy checks remain separate.

| Arm | Source access | Cross-task memory | Comparison |
| --- | --- | --- | --- |
| `no_colony` | Repository listing, literal search, single-file reads | None | Cost of the entire workflow versus basic tools |
| `memory_disabled` | Candidate task adapter with identical preparation options | Always empty, writes discarded | Isolate the effect of enabling memory on the candidate |
| `main` | Pinned main task adapter | Separate store per workload | Reference implementation |
| `colony` | Pinned candidate task adapter | Separate store per workload | Feature under test |

The control derives its runtime from the candidate. It uses an isolated local
identity for file authorization. It starts no memory server. Learning sessions
retain the same decision and validation costs, including terminal writers.
A requested save returns `stored=false` and never enters a queue. The control
reports an empty memory scope and a lookup miss, so source fallbacks remain
available. The same route can produce different inputs when a real store
has a hit. This comparison measures the effect of persistence and retrieval
with the writer workflow held constant. Compare against `no_colony` separately
to include the cost of introducing that workflow.

### Running a comparison

Supply the usual candidate and main pins, client, model, discovery evidence
and a fresh output path to `python scripts/token_evaluation.py template`.
[The task adapter guide](task-adapter-evaluation.md) lists preparation flags.
The template mirrors host guidance and preparation across task arms.
Both installations must support the selected options. Only interpreter,
revision and installed source hashes may differ. A mismatched option fails
validation. To compare releases with different capabilities, select their
common options. Ordinary or mixed adapters retain three groups. Explicit
`--paired` retains two. Neither diagnostic includes a matched memory control.

Prepare and preflight the frozen manifest. Check the total token and time
stops before authorizing collection. The full catalog requires 56 attempts,
including learning, with no retries or replacements. Task order is fixed and
the starting arm rotates. For complete position balance across repeated
campaigns, predeclare four independent runs with `--arm-order-offset` values
0 through 3 and fresh stores. Report every run, including any partial run.

### Interpreting results

* `primary_comparison` compares candidate with main. `memory_comparison`
  compares candidate with the disabled control. All six pairs are reported.
  Main versus the disabled control changes both the runtime and memory state
  when the products differ. Only the candidate has a matched disabled control.
* Each pair uses the same quality, usage and tool-policy requirements on
  both sides. A failed or disputed answer blocks every pair containing that
  arm. A missing scheduled attempt invalidates the complete report.
  `acceptance_pass` requires a qualified reduction in gross tokens. A lookup
  miss cannot make an otherwise ineligible result pass. Uncached differences
  appear alongside gross differences. Missing usage yields null differences.
* Report each arm's `quality_passes`, `attempts`, `total_usage`,
  `session_seconds_sum`, `memory_attempted` and `verified_reuse_count`.
  Listing files and reading sources do not count as memory adoption.
  In contract 49 the memory comparison's `memory_reuse_with_savings` requires
  positive gross savings across verified reader pairs as well as a
  successful candidate handoff with verified prior publication and reuse
  without additional research. This observation alone cannot attribute all
  savings to a particular hit. Gross and uncached tokens are not billed costs.
* Review receipt contracts 9 through 11 use common operation labels such as `source.read`.
  Raw tool names remain in private logs for replay. Content, call patterns
  and outcomes can still reveal treatment. Record suspected leakage.
  Reviewers must never receive the identity map or performance totals.

### Generalization and holdouts

For a separate 16-session public check, use
`--catalog tests/token_evaluations/fixtures/generalization-catalog.json`.
It covers UTF-8 partition routing and ordered Unicode deduplication. Keep
its results separate from the retry workloads. All bundled cases are public.

For an independent four-arm run, use `--holdout-catalog PATH` with a private
catalog in the same format. Freeze it after choosing the configurations and
before looking at results. The template records the SHA-256 of the supplied
catalog, prohibits workload filtering and rejects overlap with public
workload IDs, normalized questions or exact source-file hashes. Preparation
checks actual source bytes. These checks cannot detect paraphrases, training
exposure or prior private tuning. Record provenance and obtain fresh tasks
for subsequent confirmation runs. Never commit private questions or results.

Use the original collector to replay contract 48 or earlier runs. The versioned
notes below describe the historical protocols they name.

## First-request lookups (version /27)

Freeze `--initial-lookup` for candidate and independently
`--main-initial-lookup` for main with their respective task adapters. Both
default off. No-Colony receives ordinary task input. The installed adapter
decides eligibility from the bound task and memory availability. The cold
writer trace remains a separate option. Enabling both options on an arm selects
the writer handoff route. A cold writer receives startup path hints and calls
`trace_read` itself before deciding whether to publish. Its follow-up can then
receive the stored finding on the first request. An arm with only the caller
trace option continues to receive its prepared source lines inline.

The native launcher keeps the prepared adapter alive for later MCP calls and
binds the lookup record to the attempt ID, question digest, journal digest and
actual retained launch-input bytes. An omitted result contributes no evidence.
Delivered lookups pass through the same prior-publication and current-source
proofs as explicit research. The report counts host attempts, delivered inputs
and framed UTF-8 bytes separately from physical worker calls and source units.
The first worker action may be absent. The retained native input establishes
what the launcher supplied. Per-inference token usage and model visibility
remain unknown unless the host measures them. Session time includes host
preparation. Gross usage still sums every native worker turn. Replay previous
protocols with their pinned collectors.


## Charged startup filenames in prospective collection (version /20)

Enable charged startup filenames independently with `--startup-file-list` for
the candidate and `--main-startup-file-list` for main. Each enabled arm requires
the task adapter and a runtime supporting startup lists. Preflight and reporting
verify its initialization receipt and discovery charge. No-Colony uses ordinary
discovery. Omitting either flag preserves that arm's original configuration.

The attempt journal binds the startup receipt to its frozen scope and includes
the hash of the initialization response forwarded through the native stdio
bridge. Completed sessions on each enabled arm require a matched initialization record,
even when there were no worker tool calls. `transport_forwarded` describes the
MCP bridge boundary. A model-bound input capture is needed to verify what the
host included in the first inference.

`startup_research_units` contributes to `research_calls` and `research_admitted`.
`physical_mcp_calls` and `research_tool_calls` count worker tool activity, and
`first_mcp_action` identifies the first approved physical call observed. Startup
filenames and receipts stay outside the source evidence and the blinded review
packet. Version `/19` and earlier runs retain their original pinned collectors.

## Publication and lookup reasons in prospective reviews (version /19)

Offline review receipts preserve recognized reason codes for each tool. Reviewers
can distinguish an oversized finding from a publication with an unknown outcome.
Unrecognized reason text maps to `other`. Historical runs use their pinned collectors.

## Submitted findings in prospective reviews (version /18)

Reviewers can check what a successful publication submitted using up to 1,024
scrubbed characters from that call. The excerpt carries no source authority.
Queued, duplicate and failed publications expose no finding text. The change
affects offline review packets only. Historical runs retain their original
collector, grades and token counts.

## Discovery parity and incomplete diagnostics (version /17)

Version `/17` gives task and No-Colony discovery tools a shared literal-search
contract and schema. It also retains validated observations from hash-bound native
publication sidecars when the final summary is missing. Such records are explicitly
partial: no model awareness, deliberate abstention or complete outcome is inferred.
Diagnostic fields remain outside grading, reviewer packets and gross-token accounting.
Unknown or malformed metadata is unavailable. All `/16` and older protocols, raw
traces, grades and measurements require their original pinned collector and remain
historical; do not regenerate them with this prospective implementation.

## Quota-aware research in prospective runs (version /16)

Version `/16` admits valid batch requests in order up to the remaining shared
research allowance. Excess entries return ordered `Research call limit reached`
errors with no source content or evidence references. An admitted entry with an
invalid path/range still consumes its unit. Malformed schemas fail without source
access and consume the admitted units; they cannot hide requested entries.
Listing, search and single reads share the same allowance. Calls are serialized
within the research boundary to prevent concurrent over-admission.

A small `research_budget` block accompanies existing research responses, including
empty searches and errors: `admitted`, `denied`, `succeeded`, and `remaining`.
There is no separate budget tool or additional model round trip. `succeeded`
counts operations returning results, not verified evidence or correct claims.
Error messages remain sanitized; lookup and publication behavior is unchanged.

Reports retain every requested unit in `research_calls`; an oversized request
still violates the attempted-unit policy even when its admitted prefix succeeds.
The additional `research_accounting` totals separate admitted, denied, successful,
failed, and unresolved units. Missing or malformed receipts do not invent outcomes.
Grounding still independently verifies actual source bytes. Valid explicit read
ends beyond EOF can match the actual clipped span, including continuation offsets;
nonexistent lines, invalid ranges, forged contents and denied entries earn no credit.

Gross usage remains all native input plus output, including cached input and all
failed/denied attempts. Answer completion, correctness, grounding, publication and
the research cap are unchanged. This is a prospective policy change, not a repair
to historical grades. `/15` and earlier protocols must use their original pinned
collectors; no historical artifacts are upgraded, replayed or relabeled.

## Historical batch contract (version /15)

Version `/15` supports the task adapter's ordered `read(batch=[...])` results.
The existing shared research allowance counts **each requested entry**, including
failed paths, duplicate paths and continuation pages. Listing and search still
cost one unit. Reservation happens before validation or source access: a batch
larger than the remaining allowance is rejected in full and exhausts that
allowance. Reports retain all requested units, including entries denied by the
limit. Malformed or empty requests cost at least one unit. Lifecycle updates
are counted once per entry, and unfinished attempts remain visible.

`research_calls`, `task_read_attempts` and mechanism `research_attempts` therefore
count entry attempts; `colony_calls` and `task_adapter_calls` count physical MCP
calls. A batch does not multiply native token usage. Gross tokens remain all
input plus output tokens, including cached input, failures and incomplete attempts.
Workers are told the per-entry rule. Answer requirements and publication policy
are unchanged; this adds no completion gate or extra worker tool call.

Grounding independently verifies each requested path/range/offset against the
frozen source bytes and scrubber, including the aggregate 16 KB batch content
limit. Only fully delivered, unredacted lines earn coverage; verified continuation
pages can complete a line. Reordered/mismatched results cannot substitute another
source. Publication references must come from prior verified source reads.
Reviewer receipt contract `/4` projects each entry with its zero-based
`batch_index`, `batch_size` and the original parent event hash. Failed or missing
results remain explicit. Receipts omit source content and raw handles and remain
procedural observations, separate from grounding and task completion. The
64-receipt bound applies to entries, with omitted entries reported.

The optional metadata observer recognizes references returned inside batches;
it still cannot establish model visibility, deliberate abstention or grounding.
No host completion integration is added. The installed target controls batch
availability: a legacy target retains its single-read schema.

Historical `/14` and earlier protocols, traces, grades and reports must use their
original pinned collector. They are not migrated or relabeled. Regression tests
use synthetic events and local MCP calls, never worker/reviewer model sessions.
Run `tests/token_evaluations/test_batch_adapter_integration.py` against both the
legacy target and a batch-capable installed target (or a read-only source export
on `PYTHONPATH`); skips on a legacy target do not validate the batch transport.

## Task-adapter coverage in prospective runs

New `/11` runs explicitly select ordinary or task MCP per target. See
[task-adapter evaluation](task-adapter-evaluation.md) for fixture boundaries,
native-host discovery evidence, adaptive option forwarding and interpretation.
Historical `/10` runs retain their original collector, configuration and conclusions.
The `/10` command examples below require explicit `--adapter ordinary` and
`--main-adapter ordinary` when creating a new ordinary-mode `/11` protocol.

This developer-only harness asks whether actual shared memory helps a fresh agent
complete source-grounded work. It adds no Colony runtime behavior, dependencies,
defaults or CI campaign. Ordinary tests use synthetic events and local code, never
a provider. Passing them proves harness controls, not token savings. Historical
PR14/PR15 evidence and statuses are unchanged.

The entrypoint is `python scripts/token_evaluation.py --help`. Run it in a dev
environment with this repository installed. It supports local preparation and
preflight, separately authorized native collection, arm-masked review and scoring.
All commands preserve existing evidence: choose new output directories/files.
Windows generated data must be on D:. Keep private credentials, logs and answers
outside Git. Source fixtures may be read from the checkout.

## Historical three-group campaign (version /10)

The default template freezes **one campaign with three groups**: the feature
candidate (`colony`), a separately pinned Colony `main`, and **one** `no_colony`
control. The unchanged two-lineage catalog has fourteen tasks, so collection is
**14 candidate + 14 main + 14 No-Colony = 42 native sessions**, never two paired
28-session runs. Each group includes four learning and ten reuse sessions.
`max_attempts` must equal the full three-group schedule (42 for the full catalog);
resource stops may produce a partial run but never retries or replacement sessions.

Provide `--main-target-python`, `--main-target-repo` and `--main-revision` in
addition to the candidate pins. Both installed runtimes are byte-checked against
Git, independently preflighted and rechecked during collection. Main's
`--main-mcp-arg`, `--main-setup-arg` and `--main-server-arg` options default to its
supported defaults; candidate options remain separate. One frozen client, model,
effort, task order, source transitions, output policy and resource budget apply to
all groups. Group order rotates once per task. Candidate and main have separate
authenticated teams/stores per lineage, writable learning and pull-only reuse;
No-Colony has no memory server. Authorization additionally pins `main_revision`.

Mask the **entire campaign once**. The public packet has all 42 cases under one
protocol, with no group identities or costs. Start **two total fresh independent
GPT-6.1 Sol/medium review sessions**: each judges completion, correctness and grounding
for every case in that same packet. Do not create a separate reviewer pair per
group or per comparison. Existing source-bound findings, disagreement handling,
format, tool-policy, source-integrity and all-attempt accounting gates remain.

Reports retain all three groups, complete learning/reuse/total usage and every
failed/unresolved case. `primary_comparison` is candidate versus main over the
full horizon; both must pass their strict checks before a lower gross total can
pass acceptance. `comparisons` also reports candidate versus No-Colony and main
versus the **same single** No-Colony control as informational comparisons. Their
failed or incomplete quality gates stay visible; no control is duplicated or
selected after results. Descriptive differences never imply qualified savings.

`--paired` explicitly opts into a two-group diagnostic and cannot be combined
with main pins. It is not the default feature-evaluation design. `/8` introduced
this campaign structure; `/9` preserves its schedule and changes future review
packets and dimensions only. Historical `/8`, the candidate-only diagnostic
adapter, `/7` and earlier runs use their original pinned collectors. Keep all
original 42-session, 14-session and 56-session results, reviews and costs unchanged.
Never relabel historical sessions or treat this update as permission to run models.

## Prospective review receipts and separate completion (version /9)

New manifests use `colony.token-evaluation/10`, quality policy
`colony.agent-quality/2` and review responses `colony.quality-review/2`.
The fourteen task questions, source snapshots, oracle facts, answer format,
research limits, model configuration and usage accounting are unchanged.
`template` splits the legacy catalog rubrics in memory; it does not rewrite the
catalog or any frozen run. Only the pinned catalog's known legacy rubrics are
split automatically; custom catalogs must supply explicit three-dimensional
rubrics rather than silently losing custom constraints. Reports expose `task_completion_complete`,
`correctness_complete` and `grounding_complete` independently. Each answer's
`quality_obligations` contains `complete`, `correct`, `grounded` and `format`.
All remain conjunctive gates; disagreements stay unresolved and missing
completion judgments never default to a pass.

- **Completion** checks whether every requested part was addressed. Leaving a
  requested repository-containment determination unknown is incomplete, even if
  the uncertainty is honest. An omission is recorded only under `complete`.
- **Correctness** checks actual factual assertions against complete current
  sources and relevant procedural receipts. Missing requested answers are not
  automatically false factual assertions.
- **Grounding** checks support for claims actually made. A cautious admission of
  uncertainty must not be failed merely for an omitted task deliverable. Source
  assertions still require adequate observed current excerpts; correctness alone
  cannot waive missing evidence.

The masked subject includes `tool_receipts`, `tool_receipt_limits` and a
`tool_receipts_sha256` binding. These are rebuilt from the same retained native
log whenever `report` validates the review. The private identity bindings also
include this digest, and each reviewer response binds the full public packet.
Editing receipts and recomputing a public hash cannot change the authoritative
raw-log subject or transfer an existing review.

The bounded projection retains relevant supported MCP outcomes before the final
answer: lookup hit/miss/status, stored/duplicate/queued responses, repository
listings, empty literal searches, read coordinates and failed calls (including
the research-call limit). It strips namespace/producer identities, private paths,
credentials, raw memory/source bodies and unrelated payloads. Text is scrubbed
and capped at 1,024 characters, returned paths at 16, and receipt count at 64;
limits and omitted-call counts are explicit. Unsupported or malformed results
are unavailable evidence, never fabricated successful empty results. Tool names,
queries or answer content can still reveal treatment; disclose that limitation.

Findings declare `claim_type` as `task`, `source` or `tool`. Only completion uses
`task`, and whole-answer `omission` findings cannot be used to fail grounding.
For tool claims, cite `tool_receipts: [{"id": "tool-1", "sha256": "..."}]` using
the canonical digest of that supplied receipt. Source claims continue to cite
exact `sources` spans; a receipt cannot replace those spans. A procedural receipt
proves only what a tool did or returned. It does not certify returned claims,
create observed source coverage, or turn a cache miss/empty literal search into
semantic repository-wide absence. Both `sources` and `tool_receipts` lists are
explicit on every finding. Task findings are anchored to the answer and judged
against the frozen question/oracle; their support does not certify other dimensions.

For example, an answer that accurately reports three empty searches but leaves
repository containment unknown can pass correctness and grounding for those
narrow procedural claims while failing completion. The overall answer still
fails. Conversely, a correct repository-wide absence assertion can fail grounding
if adequate scope evidence was never observed.

These are prospective grading changes. Use the original pinned collector for
historical replay; do not add receipt fields, a completion verdict, or a new
contract identifier to an old packet. The last 14-session experiment and its 9/14
strict result remain unchanged. Archived exports and Git revisions preserve the
old reader. New output paths remain mandatory; this change authorizes no native
collection or regrading campaign. Review context grows, but review usage remains
separate from the benchmark's execution-token accounting.

## Ordinary paired and controlled diagnostics

Freeze one track per manifest; do not pool tracks or change them after seeing results.

| Track | Candidate behavior | What it answers |
| --- | --- | --- |
| `natural` | Installed guidance is available; no mandated ask/push | Does the agent choose to use memory, and what overhead/results follow? |
| `controlled` | Required learning/reuse cases exercise the declared mechanism; optional cases follow installed guidance | Does the declared mechanism work, and what does this controlled recipe cost? |

Both arms use the same model, effort, research-call limit, questions, selected
answer policy and source snapshots. No-Colony has only the same repository research
tools. Candidate additionally pays for Colony schemas, guidance, asks and pushes.
The client is ephemeral per task. Each candidate workload has a fresh authenticated
team: A can publish during learning; B is pull-only during reuse. Stores remain
alive across the declared learning/reuse horizon and never share across workloads.
Task order is fixed; arm order alternates. There are no retries.

Controlled learning names the same relevant source paths to both arms. Only Colony
receives the publication instruction; its publication and lookup costs remain
charged. Optional direct-read tasks supply the same known file path to both arms
through a frozen `research_hints` list, so the baseline can read it directly.
These hints contain paths, not answers or source spans, and must name distinct
files in that task's current snapshot. They are allowed only on optional tasks.
Optional tasks do not force a Colony lookup or a particular memory query, even
inside a controlled run. Natural runs never receive the controlled learning
recipe or its publication-source hints; optional direct-read hints still apply
equally to both arms.

Research tools return one text representation through the actual MCP transport,
with no duplicated structured result. Paths, source text, coordinates, hashes
and the charge for every attempted call are preserved.
This removes a shared harness artifact; it does not establish how a provider
serialized or charged duplicate representations in older runs.

The shared research contract describes the tools available to both arms:
`fixture_files` discovers allowed relative paths; `fixture_search` matches a
nonempty literal string in file contents, not regex, semantic queries or filenames;
`fixture_read` returns source text with its hash and line coordinates. Omitting
read bounds uses the first 120 lines, ending at EOF for shorter files. Explicit
line counts must be integers from 1 through 120; invalid requests are rejected,
not silently expanded or retried.

The frozen research allowance counts repository tool calls only. Each individual
call in a batch and each failed attempt consumes a call. Colony lookups and
publications do not consume that repository allowance, but all their token usage
remains charged in the comparison. There is no additional call allowance,
automatic retry or exemption for failed research. The same descriptions and
accounting explanation are supplied to both arms; they contain no fixture answers
or task-specific source hints.

Two authored public source lineages are included: a gateway configuration/retry
flow for development and a worker queue/retry flow for validation. Both are
synthetic and visible to developers, **not held out or representative traffic**.
Their independent typed facts, source coordinates and changed v1/v2 snapshots
exercise these cases:

| Case | Evidence needed beyond a plausible answer |
| --- | --- |
| Cold learning | Actual authenticated empty ask, successful source reads covering the learning oracle, and a persisted sourced publication; charge all of it |
| Useful hit | The exact earlier published memory, matching saved content/source identities, byte-verified current excerpts covering the task oracle, correct grounded answer, no redundant repository tool calls |
| Miss | Actual `no_relevant_trail` response and independently reviewed answer |
| Stale evidence | Same previously retrieved memory and lookup question, a changed published source hash, actual stale response followed by successful current research (or verified current evidence from that memory), correct current answer |
| Insufficient evidence | A linked relevant partial hit with verified source spans, a demonstrably missing required span, and successful later source reads filling the gap |
| Cheap direct read | Optional memory use; compare its overhead against reading a small source directly |

A scenario is an expectation, not a preseeded outcome. If the target returns a hit
for the miss question, or the learner never publishes, controlled coverage fails.
An uncalled integration in the natural track is an adoption result; it does not
measure useful-hit savings. Prompt-cache hits are reported separately from memory
hits. Matching hashes are not semantic truth. Under `/7`, independent agent
judgments assess correctness and grounding; missing or conflicting judgments block
a quality-qualified result. Agreement is fallible, not a mathematical proof.

Each lineage declares two learning steps: the first publishes the multi-file
configuration/retry finding; the second publishes a narrow default-setting finding.
The partial-evidence task retrieves that second memory and needs additional wrapper
and concrete transport/backend sources to establish the actual wire-attempt count.
Its extra learning session and publication are included in the schedule and token
accounting. A generic miss does not prove either stale or partial handling.
Controlled lookup questions and source scopes are frozen in the manifest.
Natural runs do not force these queries or publications.
Controlled learning still requires research and publication even when earlier
memory already answers a later learning question. This is an intentional mechanism
test, not the ordinary selective workflow. Use a separately frozen natural track
to assess that workflow; do not remove these costs from controlled results or
pool the tracks. Equal source hints and optional lookups do not guarantee that
Colony will save tokens.
Natural publication questions may be concise, their verified source sets may be
wider or narrower than the controlled learning recipe, and later tasks may reuse
any eligible earlier learning publication in that workload. The actual publication
identity, successfully researched source hashes, returned content and current
task's required evidence remain verified. Controlled question/source/parent
bindings remain strict.

The literal post-learning miss uses a source-unrelated astronomy question. During
development the earlier bank-settlement retry question produced an irrelevant
semantic hit in the worker lineage; that behavior was recorded, not counted as a
successful miss or fixed in the product. These authored capability cases cannot
estimate real-world false-positive rates.
The integration retains that original question as a separate read-only hard
negative after the declared journey. It checks source absence across the frozen
fixture and denies unsupported reuse credit for either a semantic hit or a miss;
it does not require the false positive to persist or add it to the native schedule.

## Prospective shared output contract

New manifests use `colony.token-evaluation/10` and bind the shared instruction and
structural check through `output.contract`:

```json
{
  "contract": "colony.token-evaluation/10",
  "output": {
    "contract": "colony.token-evaluation-output/2",
    "answer_policy": "last_agent_message",
    "format": "json"
  }
}
```

This is an excerpt, not a complete executable manifest. `template` writes the
binding automatically, together with the frozen `quality_review` policy (GPT-6.1 Sol,
medium reasoning, exact instructions and their hash). Missing or unknown contract identifiers fail before
collection or scoring. Historical `/1`, `/2`, `/3`, `/4`, `/5`, `/6`, `/7`, `/8` and `/9` manifests are rejected by this collector
with instructions to use their original pinned collector for historical replay.
Do not add the new version/field to an old protocol or relabel old answers, labels,
reports, failures or statuses under these rules. A new candidate comparison needs
a new frozen protocol and separate native authorization.

For JSON output, every arm receives the same instruction and native
`--output-schema` argument. Output contract `/2` freezes the schema file with
the collector. The final object contains exactly two arrays of strings. Use
`facts` for findings and qualifications and `sources` for path and line
citations or observed tool outcomes. For example,
`{"facts":["The caller passes its timeout unchanged."],"sources":["client.py:3-7"]}`.
The collector checks the selected raw answer independently. Both blinded
reviewers must still pass the semantic obligations even when the shape is valid.

Historical output contract `/1` checked only the presence of the two top-level
keys and used a prompt without a host schema. Replay with its pinned collector.

The `free_text` option retains independent semantic review without the JSON
structural gate. Extraction remains frozen separately; no messages are rewritten or repaired
to make the selected answer comply. The output contract does not alter runtime behavior, task questions, source
snapshots, reuse horizon or accounting. Task evidence requirements are versioned
separately below.

Version `/3` introduced prompt parity, optional lookup behavior and text-only MCP
research results. Version `/4` retains those rules and clarifies the research-tool
descriptions and repository-only allowance. It also advertises the already
required nonempty search query in the input schema. Six-call or other frozen
limits, read bounds, source access, tasks, oracles, quality gates and token
accounting are unchanged. Better tool descriptions do not prove that a model
will use them correctly or that accuracy or gross tokens will improve.

Results from different protocol versions cannot be pooled or attributed solely
to a product revision across an evaluator change. Old collectors, protocols,
answers, labels, reports and failed outcomes stay attached to their original
revisions. No historical campaign is repaired or regraded. In particular, `/3`
results remain replayable with their original pinned collector; do not relabel
their manifests as `/4` or `/5`. The same rule preserves `/4` campaigns under
their original pinned collector; they are not regraded with `/5`.

## Task-specific evidence contract (version /5)

Version `/5` fixes the evaluator's review and mechanism evidence rules. It keeps
the same fourteen task questions, learning/reuse order, source snapshots, typed
answers, model-facing prompts, research limits, output structure and token
accounting. It does not change Colony production behavior or establish a token
improvement. Both arms receive the same task-specific quality rules; oracle and
rubric metadata is reviewer-only and never becomes an agent hint.

Each task declares `oracle.evidence_policy.kind`. `support` requires meaningful current
source spans establishing the requested facts. A default-setting question needs
its definition, not unrelated propagation or retry analysis. A retry question
still needs its relevant precedence, propagation and termination evidence.
Learning quality does not require publication: that requirement belongs only to
Colony's explicitly controlled mechanism recipe, never to No-Colony or natural
adoption. Current evidence may arrive through repository tools or verified Colony
excerpts; the reviewer must judge support, not reward a particular tool sequence.

`scoped_absence` declares the frozen repository scope and has no positive-fact
citation list. The reviewer must see adequate observed current evidence supporting
the scoped absence claim. A cache miss, an irrelevant retry snippet, or an empty
literal search for `termA|termB` does not by itself establish that the individual
terms or requested information are absent. The search tool treats that entire
string literally. An observed measurement contradicts an absence answer; an
invented external measurement fails even when the answer otherwise correctly
states that it is not recorded here. No particular sequence of research calls is
mandatory. Complete verified current source evidence delivered by cache can
support the same claim as repository evidence.

Mechanism coverage for scoped absence checks the declared repository scope,
not inherited retry-code spans. Mechanical coverage is necessary for a reuse
proof, not sufficient for semantic correctness: a current full-source bundle
can still accompany an incorrect or unsupported answer. Independent quality and
all existing format, policy, accounting and controlled-use requirements remain
conjunctive. A mechanism miss never automatically passes grounding.

All tasks retain the rule that **every additional factual claim needs support**.
For example, an injected dependency cannot be assumed to be the repository's
concrete retry adapter. A wire-attempt ceiling derived from that adapter must
state the condition. Correct requested facts cannot excuse an unsupported extra
ceiling, stale citation or invented detail in either arm.

Review packets bind the exact question as well as the answer, current source
snapshot, oracle, rubric and output contract. Removing the source-evidence field
or altering any of those displayed inputs rejects binding; it cannot bypass
verification by retaining the old digest strings.

Regression tests exercise the evidence boundaries and symmetric gate enforcement;
source-execution counterexamples calibrate review. They do not implement a general
semantic grader or prove that a model or human reviewer will always follow the
rubric. Historical protocols, answers, grades and conclusions remain immutable.
These task-specific evidence obligations are retained by `/7`. Future comparisons
need a newly frozen `/7` protocol and separate authorization;
results from different evaluator contracts cannot establish a product-only effect.

## Separate diagnostics, unchanged acceptance

The report exposes the causes of failure without relaxing its final conjunction:

| Field | Meaning |
| --- | --- |
| `answer_quality_successful` (per attempt) | Both reviewers pass correctness and grounding, structural format passes, and the session and native turn complete |
| `quality_state` / `quality_obligations` | Per-dimension agent agreement plus structural format; any failed obligation fails quality, all passed pass, otherwise unresolved |
| `review_agreement` | Per semantic dimension: both passed, both failed, disagreement, reviewer uncertainty, or missing reviews |
| `answer_quality_complete` | Every scheduled attempt satisfies that answer-quality condition |
| `mechanism_complete` | Every controlled expected-use requirement is verified; `null` in a natural run, where no controlled recipe is required |
| `workflow_success` | Every scheduled attempt passes answer quality and its applicable expected-use requirements |
| `quality_complete` | Retained compatibility name for the same composite as `workflow_success`; not a pure answer-quality field |

Successful accounting, tool-policy compliance and adoption remain additional
conditions for an observed reduction. A required mechanism failure still prevents
success and leaves reduction unqualified even when every answer is correct.
An answer failure still prevents success when every mechanism is verified. All
learning, publication, research, failures and cached input remain in gross usage.
Neither passing local harness tests nor these diagnostic fields certifies product
savings; `certifying` remains false and `supported_product_win` remains
`not_established`. The three delivery-check names and requirements are unchanged.

## Prepare and check locally

For Windows development, first use the workspace's existing D-storage environment
setup. Set temporary/cache paths on D: and point offline model variables at already
provisioned model snapshots; preflight never downloads models. Example commands
below have placeholders and do not authorize or start native sessions.

```powershell
python scripts/token_evaluation.py template --target-python D:/candidate-env/Scripts/python.exe --target-repo D:/source/colony --revision CANDIDATE_FULL_SHA --main-target-python D:/main-env/Scripts/python.exe --main-target-repo D:/source/colony --main-revision MAIN_FULL_SHA --client C:/path/to/codex.exe --model gpt-6-luna --effort low --track natural --format json --output D:/evaluations/protocol.json
python scripts/token_evaluation.py prepare --manifest D:/evaluations/protocol.json --output D:/evaluations/run-001
python scripts/token_evaluation.py preflight --run D:/evaluations/run-001
```

`template` compares **every installed `colony/*.py` byte hash** to the Git blobs at
the declared revision, pins the native executable hash/version, and freezes all
collector Python hashes. A dirty or CRLF-translated target install that differs
from Git is rejected: use an isolated clean LF export/install. No branch switch is
needed. A future target branch can be exported read-only and installed separately;
never move implementation work to that target branch as part of this feature.
Collector and original/copied fixture hashes are rechecked before dispatch.
Live preflight and execution require the exact complete active collector file/hash
binding, including when called through their direct entrypoints. Missing, empty or
mismatched bindings fail before local team provisioning, credential copying or
model dispatch. This includes the shared output-contract implementation: changing
it requires a fresh protocol rather than silently changing a frozen campaign.

Select one workload for 14 sessions (two learning and five reuse tasks times two
arms); the default two lineages require 28 sessions per track. The manifest records exact limits; these
counts are not permission to run them. Context flags must agree between explicit
MCP and setup arguments. For example, supply option/value separately as
`--mcp-arg=--context-budget --mcp-arg=adaptive` and matching setup args when the
selected target supports that mode. Unsupported target flags fail preflight.

Preflight invokes only local client help/version/features metadata, target onboarding/setup, an
owned offline HTTP server and actual authenticated stdio MCP role/empty-store
controls. It checks that B exposes only `ask`; it does not publish seed memories.
Execution repeats role/authentication/empty-store controls on its actual fresh team
before any native model session. It checks source identity before/after each task
and applies only frozen, declared snapshot transitions.

**Configuration fidelity limitation:** the adapter runs the target's real managed
setup and passes its generated guidance in the candidate prompt, with explicit MCP
configuration. Each native client runs in a separate empty task directory outside
the managed source project, so those generated AGENTS/config files are not also
loaded through its working directory. It uses `--ignore-user-config` and
`--ignore-rules` for isolation.
This is a manual delivery mode; it does not establish that the native client's
ordinary project-config/AGENTS loader reads those files. CLI flags and parsing of
the exact config/feature overrides are preflighted without models. Effective live
behavior still requires actual tool traces. A campaign must disclose this
limitation and inspect those traces.

## Native collection requires separate bounded authorization

Implementation/testing does not authorize a paid/model campaign. Only after an
owner approves the exact frozen protocol, create a private authorization JSON:

```json
{
  "protocol_sha256": "FROM_RUN_JSON",
  "revision": "EXACT_TARGET_REVISION",
  "main_revision": "EXACT_MAIN_REVISION",
  "model": "EXACT_MODEL",
  "limits": {"COPY": "the entire exact limits object from run.json"},
  "owner_intent": "The owner's explicit approval of this bounded run"
}
```

The limits object above is explanatory, not executable. Authorization must match
every actual limit, including zero retries, time, attempts, disk and gross tokens.
The file records approval; writing one does not grant yourself approval.

```powershell
python scripts/token_evaluation.py run --run D:/evaluations/run-001 --execute-native --authorization D:/evaluations/authorized.json --auth-home D:/private/existing-client-auth
```

Only an explicit existing `auth.json` and optional bounded `models_cache.json` are
copied into the private run client home; provider secrets/global settings are not
forwarded. No credentials are provisioned. All processes and servers are owned by
the run and stopped on completion, timeout or interruption. A started run cannot
be restarted or overwritten. Partial/orphan invocations/logs remain inventoried;
unknown usage stops further dispatch.

Native attempt filenames use a bounded digest of the canonical
`[workload, task, arm]` tuple. The complete schedule is checked for unique,
reader-compatible identifiers before provisioning or dispatch, so hyphens and
maximum-length display names cannot create overlapping artifacts. Human-readable
workload/task/arm fields remain in each invocation and result. Existing retained
IDs remain readable; historical evidence is never renamed.

Inventory matches complete run-relative log paths. A basename references only
`logs/<basename>`; an explicit `logs/subdirectory/<basename>` reference names only
that nested file. This diagnostic support does not change the report's flat
native-log layout. A nested same-basename file cannot substitute for a missing
root log or hide as a referenced log. Invalid or duplicate references and every
orphan keep reconciliation incomplete, while all observed known token costs are
retained. Unreconciled evidence stops the next native dispatch.

Gross-token, disk and free-space stops are sampled **between sessions**, so the
last session can exceed them. Session and wall-time limits constrain the running
native process; server initialization has its own local timeout. They are not a
provider-enforced token/dollar ceiling. Dollar charges are unknown. Keep the
owner's approved margin sufficient for one final session.
Wall time is rechecked after local preparation immediately before client launch,
then again before sending the prompt. An exhausted budget prevents launch; if
process startup consumes the remaining time, the owned child is stopped without
receiving the prompt. Small positive remainders are not inflated to a minimum
timeout. Partial invocations/logs and previously observed usage remain retained.

## Review before looking at performance

```powershell
python scripts/token_evaluation.py inventory --run D:/evaluations/run-001
python scripts/token_evaluation.py mask --run D:/evaluations/run-001 --output D:/evaluations/review-001
```

The `/10` campaign keeps the independent **agent-based semantic quality review**
introduced in `/7` and retained in `/8`, while adding procedural receipts and
separate completion judgments prospectively. The earlier PR22 `/6` advisory-only
design and all `/7`/`/8` artifacts are not reinterpreted. It uses the same benchmark questions, source
snapshots, answer contract and accounting. The contract version records the
changed grading authority, not a new benchmark or permission to run it.

Two fresh, independent review sessions use **GPT-6.1 Sol (`gpt-6.1-sol`), medium
reasoning**. Both `reviewer_a` and `reviewer_b` judge completion, correctness and grounding
for every masked case using the same frozen rubric and instructions. They do not
see costs, arm identities, implementation discussion or each other's judgments.
For `/10`, use one 42-case packet and two sessions total. Give each session only the public `answers.json`, its own response template and
the exact instructions embedded in `review_policy`. Do not mount the coordinator
folder or expose the private map. Use context-separated subagents rather than
reusing benchmark-answering or implementation sessions. Record each actual session
ID and verify the requested model/effort; do not substitute another configuration.
The offline commands do not start reviewer sessions or attest their identity or
isolation. A separately authorized campaign's coordinator runs these review
sessions, retains their original responses, and cannot override their verdicts.
Answer text may reveal treatment, so perfect blinding is not claimed.

The packet contains the frozen question, rubric, oracle, output contract, current
sources, normalized **observed current evidence**, and bounded **procedural tool receipts**. Verified repository and
cache excerpts have the same path/hash/line/content representation. Publication,
hits, tool choice and research volume confer no quality credit. Oracle citations
are not the only acceptable support: other current observed spans may justify an
answer. Sources available only to the reviewer cannot justify a grounding pass.
Successful repository reads keep their exact request/result path binding. Before
checking the evidence, accepted aliases such as `./settings.py` are resolved using
the research tool's existing authorization against the frozen snapshot and mapped
to its canonical source key. Containment, allowlist, symlink/junction, hash, text
and line checks still apply. Raw tool results and historical artifacts are not
rewritten; Colony's canonical source-reference validation is unchanged.
For semantic review, a current excerpt explicitly marked as a partial file may
end mid-line at the producer's character budget. All delivered text, including
that tail, must match the frozen source exactly. Only complete observed lines
receive evidence credit; the clipped line and unseen suffix receive none. A
malformed or stale read still rejects the entire read bundle. This normalization
does not change repository-read validation or controlled mechanism proofs.
Legitimate source redaction is recognized using evaluator-owned rendering rules
included in the collector hashes, with parity tests against the actual producer.
The entire delivered excerpt must match either raw source or the exact supported
scrubbed representation; arbitrary markers or mixed representations fail closed.
Only complete, unchanged line runs receive credit. Redacted lines, including
blank placeholders in multiline redactions, receive none. An unsafe line mapping
is rejected. A verified redacted-only read contributes no lines without discarding
other valid reads. The same observed-line requirement applies to both arms.
A complete single-blank-line file renders as an empty string. Semantic extraction
accepts that exact case only after verifying the source identity, full-file marker
and bounds. It contributes no evidence but preserves valid sibling reads. Empty
claims about nonblank, zero-byte or partially read files still reject the bundle;
default repository and mechanism verification retain their empty-content checks.
Evidence after the last answer is excluded. For `all_agent_messages`, the excerpt
union does not prove what was available before each earlier factual claim. The
review instructions require unresolved grounding when the missing chronology is
material; progress-only messages need not fail an otherwise supported answer.

Prepare one template for each independent reviewer:

```powershell
python scripts/token_evaluation.py quality-template --packet D:/evaluations/review-001 --slot reviewer_a --output D:/evaluations/template-a.json
python scripts/token_evaluation.py quality-template --packet D:/evaluations/review-001 --slot reviewer_b --output D:/evaluations/template-b.json
```

Each template deliberately has an empty session ID, unset verdicts and empty
rationales. It is not a completed review. Every case must contain a `judgments`
object with explicit `complete`, `correct` and `grounded` entries. Each entry contains a
`verdict` (`passed`, `failed`, `unresolved`), nonempty `rationale`, and `evidence`
indices into that case's `findings` array. Every case also states `uncertainty`.
No pass can be inferred merely because a reviewer reports no concerns.

Findings bind a frozen `complete`, `correct` or `grounded` obligation, a kind (`support`,
`concern`, `omission`, `counterexample`), exact answer/source anchors, rationale
and optional counterexample text. Non-omission answer anchors use zero-based
Unicode code-point offsets `[start,end)` and exact text; omissions bind the whole
answer hash. Omissions belong only to `complete`; every finding also declares
`claim_type` (`task`, `source`, `tool`) and explicit `sources` and `tool_receipts`
lists. Source references use one-based inclusive lines, full source SHA-256 and
exact text; procedural references use the supplied receipt ID and canonical hash.
Resolved verdicts require specific findings. Source passes require source support,
tool passes require receipt support, and task findings address the frozen question.
A pass cannot coexist with contrary findings for its obligation. A grounding pass additionally requires all cited support lines to
have been observed by the answerer. These checks establish binding/coverage,
not the semantic truth of the reviewer reasoning. Both reviewers must examine
unsupported extra claims, qualifiers, exceptions and absence scope. Proposed
counterexamples remain data and are never executed by review commands.

Example case fragment (finding index 0 must actually exist and bind the obligation):

```json
{"judgments": {
  "complete": {"verdict":"unresolved","rationale":"Requested deliverables have not yet been reviewed.","evidence":[]},
  "correct": {"verdict":"passed","rationale":"The current definition supports the stated value.","evidence":[0]},
  "grounded": {"verdict":"unresolved","rationale":"The required observed support is incomplete.","evidence":[]}
}}
```

After independently collecting the two responses, combine them without editing
judgments, bind them to private attempt IDs, and report:

```powershell
python scripts/token_evaluation.py combine-reviews --packet D:/evaluations/review-001 --first D:/evaluations/response-a.json --second D:/evaluations/response-b.json --output D:/evaluations/reviews.json
python scripts/token_evaluation.py bind-quality --packet D:/evaluations/review-001 --review D:/evaluations/reviews.json --output D:/evaluations/quality.json
python scripts/token_evaluation.py report --run D:/evaluations/run-001 --quality D:/evaluations/quality.json --output D:/evaluations/report.json
```

The deterministic agreement rule applies separately to completion, correctness and grounding:

| Reviewer A | Reviewer B | Combined result |
| --- | --- | --- |
| passed | passed | passed |
| failed | failed | failed |
| passed | failed | unresolved disagreement |
| unresolved | any | unresolved |
| any | unresolved | unresolved |
| absent | absent | unresolved |

Malformed or incomplete submissions, duplicate session/slot/case IDs, wrong
model/effort/instructions, missing rationale/evidence and changed packet bindings
are rejected. Two well-formed but conflicting judgments remain unresolved; the
coordinator does not cast a tie-breaking vote, select a preferred reviewer, or
retry until the result improves. All required obligations must pass before answer
quality passes. An agreed semantic failure or structural failure fails quality.
Otherwise unresolved obligations block acceptance while preserving the costs.

To account for an unreviewed collection, an explicit
`{"contract":"colony.quality-review/2","reviews":[]}` is permitted and yields
unresolved semantic results. The old arbitrary Boolean-label path remains closed.
`report --run` reconstructs the subjects from retained collection bytes and
revalidates both reviews; a self-consistent forged packet cannot replace the
actual observed evidence. Format, native session completion, receipts, source
integrity, tool policy, applicable controlled mechanisms and complete usage still
constrain acceptance. A review agreement cannot override any of them.

Optional human inspection is available without making it a prerequisite for every
campaign:

```powershell
python scripts/token_evaluation.py human-review --packet D:/evaluations/review-001 --review D:/evaluations/reviews.json --output D:/evaluations/review.html
python scripts/token_evaluation.py human-template --packet D:/evaluations/review-001 --output D:/evaluations/notes-template.json
```

Open `review.html` locally to inspect the answer, frozen and observed sources,
procedural receipts, reviewer judgments, evidence, uncertainty, and combined assessment. The HTML is a
packet inspection artifact, not certification of the full run's receipt/policy
checks. It has no active scripts or external requests, and escapes untrusted text.
Human notes contain an author declaration and entries `{case, answer_sha256, text}`.
Save edits separately, then validate and retain them:

```powershell
python scripts/token_evaluation.py bind-human-notes --packet D:/evaluations/review-001 --notes D:/evaluations/my-notes.json --output D:/evaluations/retained-notes.json
python scripts/token_evaluation.py human-review --packet D:/evaluations/review-001 --review D:/evaluations/reviews.json --notes D:/evaluations/retained-notes.json --output D:/evaluations/review-with-notes.html
```

Notes are additive, bound to the entire packet and answer, and cannot override
outcomes. Their human authorship is self-declared, not verified. Original reviews
and results stay intact. All commands write new files exclusively and launch no
models. Human findings can motivate a separately versioned correction or future
calibration study, never a silent regrade or an automatic waiver of strict checks.

**Limits:** semantic decisions come from fallible models. Two independent sessions
using the same model can share errors; agreement is not deterministic semantic
proof or a measured accuracy guarantee. Regression tests below verify the grading
workflow, mechanical checks and symmetric treatment using synthetic judgments.
They do not establish actual reviewer accuracy, which needs a separately authorized,
frozen calibration/evaluation. Benchmark answering remains Luna 6 Light; the Sol
reviewers do not answer benchmark sessions or receive token-performance incentives.

All failed and unresolved attempts retain their costs; no selective filtering or
favorable reruns are introduced. Incomplete schedules cannot produce a matched
report: use `inventory` or partial `collection.json` to retain known costs and
failure details. Historical `/1` through `/6` protocols, labels and reports retain
their original meaning and require their original pinned collectors.

For current native runs, the report also checks retained prompt bytes, invocation
settings against the frozen client/research contract, and the complete alternating
arm schedule. These checks establish consistency of retained records, not external
process attestation. Duplicate or invalid attempt IDs make the inventory incomplete
and prevent another native dispatch. Tool-call identities and completion events
are validated equally for repository and Colony calls; malformed lifecycle records
cannot silently collapse multiple calls into one.
Native preflight and collection reject a missing, stale or noncanonical recorded
launch directory before native setup or dispatch. Prepare a fresh run at its
intended location instead of relocating an uncollected run. Completed runs may
still be copied for read-only replay using their retained original launch paths.

The report accounts for every retained native turn, learning and reuse, failures and all
output. It separates input, cached input, output, gross and uncached-plus-output
tokens; missing usage is unknown, never zero. It reports observed adoption, useful
reuse, mechanism expectations, quality, per-phase costs, session-time sums and
cost per successful workflow. Partial usage retains the sum of every validated
known input and output component as known gross, including cached input. A missing
component still makes total usage unknown and prevents qualification; a known
subtotal is never a complete total. Auxiliary counters are not added again.
With no successes that cost is undefined. Session
sums are not end-to-end wall time. A complete qualifying native run may show
descriptive paired reductions; it never creates a confidence-supported product win,
dollar savings or automatic merge approval. Native receipts are auditable local
records, not attestation against a malicious collector.

Raw activity counters labelled `claimed_*` describe response markers only. The
separate `mechanism_proof` verifies chronology, successful research results, the
publication ID/content/source binding, current excerpt hashes/text/line ranges,
and required oracle coverage. Failed calls still consume the research allowance
but cannot establish successful learning or fallback. Unknown, unrelated or forged
evidence receives no useful-reuse or controlled-mechanism credit.
The no-extra-research reuse flag counts unique repository attempts across started,
updated and completed MCP events, including failures. Repeated lifecycle events
for one call count once. An unfinished MCP call also withholds that flag; a valid
hit can remain visible separately. The proof records `research_attempts` and
`unresolved_mcp_calls` so missing completions cannot appear as zero extra work.
Those two diagnostics remain null for arms the mechanism checker does not inspect;
their ordinary tool activity is still inventoried separately.

## Provider-free verification

```powershell
python -m pytest tests/token_evaluations -q
python -m ruff check scripts/token_evaluation.py scripts/token_evaluation tests/token_evaluations
```

Tests exercise source-derived facts in both lineages, snapshot/citation corruption,
bounded research (including invalid calls), role/permission controls, answer
extraction, agent review bindings and agreement gates, complete raw usage inventories, failure/unknown
usage, interruption cleanup and native authorization gates. Output-contract controls
cover accepted JSON shapes, missing/nested-only keys, malformed/fenced output,
free text, unresolved semantic gates, prospective version rejection
and collector-pin rejection before live boundaries. Mock native receipts
and fake events are labelled synthetic; they establish no measured token benefit.
Any later savings claim requires separately authorized native runs, reviewed raw
traces and independent correctness/grounding evidence at the fixed reuse horizon.

`test_product_integration.py` also runs both declared lineages through actual MCP,
Client, authenticated HTTP routes, Store, SQLite vector indexes and pinned offline
ONNX models. Only the HTTP transport is adapted to a local ASGI test client. The
positive journeys do not replace publication/retrieval methods or fabricate their
responses; the strict scorer consumes their captured real MCP results. Per-task
research MCP sessions enforce the same six-call allowance. Independent execution
of the fixture source derives typed answers and concrete wire retry counts.
Additional runtime mutation tests deliberately make Store publication a no-op or
retrieval always miss, and require the same journey to fail its specific product
contract. Missing offline model snapshots skip this coverage explicitly; a skipped
integration is unavailable coverage, not a product pass. These tests involve no
native agent sessions and establish no model-token savings.


### Agent-quality regression coverage

Provider-free tests include positive complete-report acceptance with two agreeing,
evidence-bound semantic judgments and a full disagreement/failure matrix for either
arm. Unanimous approval cannot waive format, completion, policy, receipt, source or
usage failures. They also cover direct bare Boolean-grade rejection at CLI and report,
review model/effort/instruction/session and complete-case inventory, exact Unicode
answer spans, omissions, stale/foreign source references, full-packet replay and
mutation, equivalent observed cache/repository excerpts, escaped human inspection,
nonbinding notes and original-artifact preservation. Synthetic evidence is clearly
marked and never reported as native token savings. Existing receipt, tool-policy,
source-integrity, schedule, usage and shared-prompt tests remain enforced.

Benchmark answering remains a separate role: use the user-required Luna 6 Light
for future authorized native sessions, after verifying and pinning the exact
supported client model identifier and light reasoning setting for all fresh arms.
Do not substitute the Sol reviewer model. The offline review commands neither select nor
launch benchmark models, and this change does not authorize a new evaluation.


## Saved-answer review receipts (version /10)

New packets use `colony.review-tool-receipts/2`. Successful `colony.ask` answer
hits include `saved_answer` with bounded text, the explicit trust marker
`untrusted_saved_answer_not_source_evidence`, and redaction/truncation flags.
`saved_answer_available` distinguishes an available empty string from omitted or
unavailable text. Only the returned answer content is projected; producer IDs,
namespace metadata, credentials and usage fields are not copied. Existing secret
and private-path scrubbing runs before the 4,000-character text bound. Malformed
or oversized results remain unavailable rather than being guessed from partial JSON.

Saved text proves what the lookup returned. It does not prove that saved claims
are true, add current source coverage, or provide instructions for the reviewer.
Reviewers separately check claims about the returned text and claims about source
behavior; missing or truncated text cannot establish omitted content. Receipt and
packet hashes bind this text; report generation reconstructs it from raw logs.

This is prospective: `/9` protocols, reviewer packets, grades and reports remain
with their original pinned evaluator. Do not rewrite, remask, regrade or relabel
historical campaigns using `/10`. Questions, actor prompts, budgets, runtime
behavior and completion/correctness/grounding obligations are unchanged. The review
instruction hash and receipt/protocol versions identify the new evidence projection.

## Diagnosing save coverage and reuse

The `main` and `colony` arm reports include `reuse_diagnostics`. Rebuild old
sessions with the collector pinned for their original contract. Keep any offline
projection of the new receipt fields separate from the original grades.

On natural tasks the declared prior is evaluation metadata. It never supplies
the worker's lookup query. Report whether the named writer actually stored a
finding, whether the linked sources are current, and how many direct
opportunities had a full source hit. Mechanism flags can overlap. A partial
hit that helps fill a gap or a stale result followed by fresh research does
not earn zero-research credit. The final reuse count still requires successful
writer and reader judgments. A catalog refresh records an observed transport
event and cannot prove what the worker saw.

For host lookups the reviewer receives only spans verified against the frozen
file and the retained worker prompt. The delivered flag and upstream flag may
differ. Use the independently computed full-file coverage to check completeness.
Match an opaque reference to its numbered read receipt. A different handle
on another read is normal. Raw identifiers and the treatment map stay private.

For a controlled replay, preload known scoped findings in a disposable store,
check exact source coverage on the same natural questions, and include stale,
partial and unrelated controls. Measure learning costs and successful answers
in a separate live comparison. Rotate writer order as well as launch order.

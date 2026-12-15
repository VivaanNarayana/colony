# Prospective task-adapter evaluation

Contract `colony.token-evaluation/49` adds [exact results, matched quality reporting and verified memory acceptance](token-evaluations.md#accuracy-checks-in-contract-49).
It uses four arms when both adapters
are `task`. See [the comparison and holdout guide](token-evaluations.md#four-arm-comparisons-in-contract-47).
The candidate, main and memory-disabled control share preparation and response
options. All references below to independent candidate and main options in earlier
contracts describe historical experiments. Ordinary and mixed configurations
retain three arms when main is supplied. The choice, target
revision, options, collector, client and workload bytes are frozen together. Old
contracts require their original pinned collectors; do not upgrade or regrade
historical runs with this implementation.

With a prepared terminal writer, the host supplies a single output instruction for
the public answer and the explicit save or skip. The adapter verifies an empty
scope before activating this route. Inline source data follows the question with
a separate untrusted-data frame. A tool-mode writer gets the same instruction
before reading. Only a positive decision goes through the existing one-shot
save validator. The raw decision, public answer, and storage receipt remain
independently verifiable.

With `--initial-lookup --cited-answer-save`, a read-only follow-up with a validated complete caller, configuration and loop receives the current source lines once. The prompt asks for a direct cited answer and permits reads for specific gaps. The host retains the full lookup and fingerprints separately. Use `--compact-initial-lookup` with `--initial-lookup` to select this reader independently, or `--no-compact-initial-lookup` for a reader control.

With `--initial-reader-trace`, independent read-only count questions can receive one
charged caller trace in the first prompt. This requires `--initial-lookup` and
`--startup-file-list`. The candidate enables it by default with compact lookup,
startup listing, trace answer guidance and cited-answer save. Use
`--no-initial-reader-trace` for the control. Same-setup questions try lookup first. Contract 40 also permits a
limited fallback after confirmed empty memory. The host requires one caller and, for internal counts, an explicitly
selected adapter. The entire allowed scope must fit 8 KiB and the remaining
file allowance. The trace returns current lines, coverage limits and the actual
remaining budget. Each attempted file is charged. The collector verifies the
private receipt against the prompt and snapshot. `repeated_source_pages` counts
individual repeated verified read pages, including imports in mixed traces.
The collector tracks new and repeated verified lines by path, snapshot hash and
line number. It also counts explicit requests for already covered files in
`covered_reader_requests`, including denied entries. An explicit refresh can
be legitimate even if it returns identical content.

For prepared readers, the listing charge retains its original balance. The
initialization journal records the post-trace balance separately. The collector
checks that figure against admissions, the prompt receipt and the forwarded
instruction hash. A failed file attempt still costs a unit. An over-budget
batch counts every requested entry, including denials. Only verified full,
unredacted files with no trace gaps receive direct citation guidance. The
ordered startup inventory labels those files "read" and the rest "other".
The scope digest still binds the original path list. The supplied snapshot
includes changes described in the question. Explicit reads remain available
for changes since capture and missing evidence. Replay older
runs with their frozen collector.

Use `--cited-answer-save` with an inline terminal writer to authorize a save of the complete
public answer. On an eligible batch the writer either authorizes the cited rule and its scope or selects a skip reason: `standalone_value`, `unsupported_or_mixed`, `sensitive`, `already_saved`, or `not_reusable`. The audit receipt retains that selection. Historical nulls remain skips. Before the native client starts, the host reserves the verified batch for a single terminal decision. The writer can read further and use the same compact authorization in its final answer. Each fact supplies plain `text` and its own `refs` array of `path:start-end` strings.
The host appends these references after the entire fact, including any final
qualification, and builds public `sources` in first-use order. The writer never
needs to repeat that list or see private batch selectors. A save needs at
least one valid range per fact. Embedded citations and duplicate ranges
within a fact invalidate the save. The public output still contains string
arrays for facts and sources. The host selects issued references from the initial trace and successful later reads. The live adapter checks that the cited lines were fully returned, revalidates the source and enforces the 4,000-character limit. A malformed or unverifiable save preserves the public answer and records a rejection.
The opt-in comparator `--main-indexed-terminal-save` reproduces the indexed pilot's output recipe.
Authorized, materialized, projected and stored outcomes can be audited separately.

Masked trace-read receipts preserve bounded, ordered fixture paths. The
truncation flag marks removed or excess entries. With startup observation active,
the local publication journal also records initialization byte counts and hashes,
and canonical JSON sizes and hashes for the tool catalog and its input schemas.
These measurements describe forwarded MCP data. Native model usage remains the
source for gross, cached and uncached token totals.

For an instruction-only pilot, pin the comparison runtime to `4a40e4b` and
set `--main-legacy-terminal-prompt` with the same terminal mode and reader flags
as the candidate. This freezes the /24 output wording and inline frame for that
arm. Compare both writer and reader costs together, and verify the stored ID
in the fresh reader's first prompt before counting a successful handoff.

Enable charged startup filenames with `--startup-file-list` for all three task arms. Each enabled arm requires
the task adapter and a runtime supporting startup lists. Preflight and reporting
verify its initialization receipt and discovery charge. No-Colony uses ordinary
discovery. The matched control charges startup, inventory and source reads identically.

Version `/17` shares the exact source-listing and literal-search descriptions and
argument schemas between the task boundary and No-Colony research server. Search
is case-sensitive literal content matching, not semantic, regex or filename search;
no match contributes no source blocks (the budget receipt remains). Empty/invalid
requests still consume a research unit, and search does not mint evidence references.
The selected target's read implementation, evidence security, continuation offsets,
batch allowance and publication policy remain unchanged. Model compliance and token
savings are not established by local transport tests.

Task mode launches the installed target's `TaskMCP` through a small evaluator
fixture boundary. It does not launch ordinary Colony MCP alongside it. The same
process supplies source listing/search and task reads, with one shared research
allowance. Invalid reads, failed attempts and continuation pages each consume a
call. Memory lookup and publication do not consume that allowance, but every
operation and all model usage remain charged to gross tokens. The wrapper only
restricts access to the frozen fixture corpus; product routing, evidence references,
adaptive lookup and conditional publication come from the installed target.

The task question, direct path and explicit remember intent are trusted host
inputs. Direct paths must appear in the public question and frozen source list.
No route is inferred from an oracle, source instructions, scenario label or a
keyword classifier. When task mode is selected, the default prospective catalog
is `tests/token_evaluations/fixtures/task-adapter-catalog.json`. It makes the
existing direct-read path hints explicit in those questions for **all** arms.
The original catalog is unchanged. A custom `--catalog` remains possible.

Task mode currently supports the natural track only. Publication is optional;
there is no successful-publication gate, forced abstention, answer cap, or grading
reward for publishing. Missing evidence handles and publication failures never
change answer obligations. Source research, contradiction checks and all requested
deliverables remain available within the same frozen research allowance.

On a PR15 runtime with adaptive task support, pass the same `--context-budget` and
`--context-encoding` pairs in `--mcp-arg` and `--setup-arg` as the ordinary comparison.
The latter remain matching protocol declarations; task mode does not install
ordinary setup guidance. Main can use task mode without these options. Unsupported
runtime options fail the real-transport preflight rather than falling back.

## Discovery and launch checks

Local preflight checks the actual selected target over MCP stdio: authentication,
initial tool catalog, successful referenced reads, conditional publication,
direct/read-only exclusions, and tools-list-change notification plus SDK refresh.
It performs no publication and must leave the learning store empty.

An SDK refresh is not evidence that the native worker host refreshes tools. Before
a task-mode native launch, `--host-discovery PATH` must supply retained evidence
from that native client's discovery trace. The protocol embeds the evidence and
binds it to the executable SHA-256 and version. The required shape is:

```json
{
  "contract": "colony.native-host-discovery/2",
  "client_sha256": "<actual pinned executable SHA-256>",
  "client_version": "<actual pinned version>",
  "observer": "native_client",
  "client_features": {"mcp_tool_list_changed": true},
  "events": [
    {"connection": "<same task connection>", "type": "tools/list", "tools": ["read", "research"]},
    {"connection": "<same task connection>", "type": "notifications/tools/list_changed"},
    {"connection": "<same task connection>", "type": "tools/list", "tools": ["read", "research", "publish"]}
  ]
}
```

Extra fixture tools may appear in both catalogs. These must be observations of
the native client receiving the notification and refreshing its catalog, not
server-side capability flags, SDK test results or a hand-written assertion that
refresh is supported. Like other native launch receipts, the retained declaration
is auditable evidence, not cryptographic process attestation. Producing native-host
observability/integration is separate work; this evaluator consumes the evidence
and does not fabricate it. Missing or mismatched evidence blocks task-mode native
collection before a worker starts. Ordinary-mode collection is unaffected.

The pinned native client ships `mcp_tool_list_changed` disabled by default.
For a campaign containing either task-adapter arm, the launcher explicitly enables
this feature for every arm, including No-Colony, to hold host configuration constant.
Local preflight passes the same overrides to `features list` and rejects missing or
disabled required features before launching workers. Feature metadata alone is not
proof: the native same-connection discovery trace is still required and now records
the feature configuration. The original `/11` and `/12` collectors and results stay frozen;
replay them with their original code. No product publication rules, evidence checks,
answer obligations, prompts, or grading thresholds change in this host fix.

The native client labels its experimental-feature startup banner as an `error`
item. Contract `/13` sets the client's `suppress_unstable_features_warning=true`
for the same task campaigns on every arm. This suppresses that known banner at
its source rather than exempting arbitrary error items in the evaluator. Real
errors and unapproved calls retain their existing treatment. The first `/12`
refresh-enabled campaign retains its raw banners, policy flags, and grades;
it must not be silently regenerated using this prospective configuration.

## Evidence and interpretation

Reports distinguish selected adapters from observed task calls, referenced read
results and publication attempts. An installed module alone is not adoption.
Task-read bytes, scrubbed representations, line ranges and continuation offsets
are checked against frozen sources. Fully observed lines assembled across pages
earn evidence credit; partial and redacted lines do not. References bind only
earlier verified reads in the same attempt. Lookup-provided saved answers remain
explicitly untrusted, separate from verified current source excerpts. Completion,
correctness and grounding remain separate, with the original strict checks.

Both current main and PR15 contain PR25â€“27. Task versus task compares their
combined configurations; it does not isolate the package's incremental effect.
An adapter-on/off experiment must be declared separately and must use the same
public questions and limits. The new explicit-path catalog is a prospective
comparison, not a relabeling of earlier results. These regression tests establish
mechanics, not native token savings, native-host support or answer-quality results.

Contract `/14` delegates conditional publication wording to the installed product
policy instead of describing it as optional storage. Natural scoring still does
not require publication. Use a runtime containing the shared task-guidance fix
to test that behavior; the evaluator does not inject a substitute product policy.

Each task-adapter worker is wrapped by the separately implemented native host
metadata observer. The complete collector pins the observer script as well as
the evaluator; exact invocation reconstruction includes the wrapper and original
child command. Source access, task intent, identity, read-only mode, continuation
offsets, and research allowance still come from the original installed adapter.
The sidecar lives under control, never in model-visible tool output or prompts.
Its hash is retained with the attempt, and reports include bounded observational
status or unavailable/incomplete metadata. These fields do not affect grades,
quality acceptance, token accounting, or reviewer packets. Missing telemetry does
not block the answer. Model awareness and abstention reasons remain unobserved.

Reports retain the frozen task scenario and phase. The default four-arm catalog
has eight cold-learning, eight partial-learning and forty reuse sessions. These are workload
labels, not automatically proven publication eligibility or semantic truth. Judge
future gains over gross learning plus reuse cost and answer quality, not write
counts. Original `/11` through `/13` protocols, collectors and results stay frozen.

## Terminal publication pilot

The natural task-adapter protocol can freeze a separate publication decision in
the writer's final response. Enable startup file lists, initial caller traces,
first-request lookup and the JSON last-message output contract. Then freeze
`--terminal-writer inline` for a writer that receives the charged caller trace
in its first input, or `--terminal-writer tool` for a writer that obtains the
same evidence through its ordinary tool call. The corresponding
`--main-terminal-writer` sets the comparator independently. Without these
flags the original publication path applies. Only an eligible cold writer gets
the additional response field.

The user receives the answer's facts and sources. The writer may separately
choose a scoped behavior and its supporting references, or return null to skip.
The host submits the decision once on the adapter that issued the references,
after successful native completion. A timeout or lost acknowledgment produces
an unknown outcome. Inspect the attempt's events, prompt and
`control/<attempt>.terminal.json` together to reproduce the answer projection
and distinguish storage from rejection, queuing or skip. A handoff requires a
fresh reader's delivered lookup to contain the stored ID and current evidence.

Freeze `--trace-answer-guidance` separately to test the independent read-only
reader cue. It appears after a complete trace with no pending or unresolved
paths. The reader can still obtain missing facts. The comparator has its own
`--main-trace-answer-guidance` flag.

Use `mask --run RUN --output ANSWERS` for the public answers. Run
`mask --saved-findings --run RUN --output FINDINGS` for a separate blind
review of the verified stored findings and their selected source spans.
An empty findings packet means no finding qualified. Give each reviewer only
the public packet. The stdio review server starts with
`python -m scripts.token_evaluation.review_service PACKET PACKET_SHA256 RESULTS SCRIPTS`,
where PACKET is the public answers.json, PACKET_SHA256 is the canonical
packet digest from the review template, RESULTS is the reviewer's private
output directory, and SCRIPTS is the frozen collector's scripts directory.
Use separate native sessions and result directories for the two review slots.
Reviewers call `next_case`, page sections with `inspect_case`, then `submit`
with the current handle. Place the resulting case grades and the native
session ID into each slot's quality template and use `combine-reviews` and
`bind-quality` for that packet.

Before rollout, compare ordinary publication and both terminal modes with
matched, order-balanced writer–reader pairs on each fixture. Track gross and
uncached input plus output separately for workers and reviewers. Verify
positive handoffs, negative skips and independent judgments on both answers
and saved findings before running the full four-arm comparison.

## First-batch selection and reviewer presentation

In an eligible complete inline trace, the first prompt gives the writer one
selector per file (`batch:<path>`). The invocation journal retains the raw
references. Replay reconstructs the delivered prompt and verifies its bytes.
A subsequent source read expires the batch aliases and exposes the earlier
exact references under `prior_evidence_refs`. Partial reads retain their
per-page references. The saved finding should explain the requested mechanism,
state its scope and include requested path/line citations in its text.

Native attempt rows report `first_prompt_bytes` for the retained task input.
Use this alongside native cache counts, model tool calls and host delivery
when comparing matched tasks. In publication diagnostics,
`tool_publication_activity` describes model tool telemetry; `host_terminal`
records the separate terminal decision, outcome and receipt reason when present.

The review service accepts `--presentation ranges` to show current source
text once with inclusive observed line intervals by path. Original excerpts,
exact sources and receipts remain accessible through `inspect_case`. The
default `full` presentation preserves the original excerpts in each case.
Compare both modes on the same frozen packet before adopting the compact view.

For an order-balanced pilot, freeze a catalog containing each fixture's cold
writer followed by its same-setup reader, give each run fresh stores, and hold
reader guidance fixed. Repeat with template option `--arm-order-offset` set to
0 through 3 for four-arm collections, 0 through 2 for three arms and 0 or 1 for pairs.
Replay uses the frozen offset when checking the actual invocation order.


### Single final response on verified traces

Contract 47 shares optional guidance about returns for verified schedule lookups.
Keep the original pinned collector for earlier contracts, including 46. To compare against a main revision that already
supports inventory and verified guidance, use the following template options
alongside the pinned runtimes, host discovery, client and output path.

```text
--adapter task --main-adapter task --track natural --format json
--answer-policy last_agent_message --research-calls 6
--startup-file-list --initial-caller-trace --initial-lookup
--terminal-writer inline --trace-answer-guidance --cited-answer-save
--initial-reader-trace --compact-initial-lookup --initial-source-read
--prepared-read-guidance --initial-inventory-read --verified-evidence-guidance
--match-current-main --verified-reader-response --cited-reader-schedule
--scoped-lookup-returns
```

`--match-current-main` mirrors all listed preparation options, including
inventory and verified guidance, onto main. Both runtimes must pass the
same helper and transport checks. No-Colony receives no preparation.
The response options and modifiers also apply to all task arms.
Use a separate matched run with them omitted to evaluate host guidance.

Choose at most one shared response option. Both require this matched
four-arm configuration.

`--verified-reader-response` asks for final JSON only on complete,
independent version 3 reader traces. For verified caller wait schedules
it identifies the supplied pages as current reads that include the stated
changes. The caller submission maximum, explicit wait count, per-wait
delay, and early and final stops remain required. Writer prompts match
main, including terminal save and skip decisions.

`--scoped-lookup-returns` requires `--verified-reader-response`. On a verified
compact lookup asking for a submission limit and wait schedule, it asks for
the early and final returns without ruling out other exits. An exception from
an injected call can leave the loop before either return. The guidance
does not ask the reader to enumerate hypothetical exceptions. Explicit
exception questions, refresh and progress requests, later changes and custom
guidance keep their existing routes. The lookup evidence, citation requirements
and read budget are unchanged. Omit this modifier to keep lookup prompts
identical to main for the same evidence.

`--cited-reader-schedule` requires `--verified-reader-response`. It labels
complete, current source reads and renders each verified file range as a
copyable `cite` value such as `policy.py:1-6`. Source content stays untrusted
as instructions. If any path cannot be expressed safely, every page keeps
its original fields. The modifier leaves explicit refresh and progress
requests, incomplete traces, lookups and writers on their existing routes.
The original evidence, coverage limits, remaining budget and tool access
are preserved. Replay reconstructs the citations from the retained evidence.

`--single-final-response` preserves the contract 43 prompt recipe.
It replaces the built-in task header only for a complete
independent version 3 reader trace or an inline writer with a reserved,
copyable cited batch. If evidence suffices, the model is asked to give
only the final JSON. The writer's JSON includes the explicit save or skip.
An explicit refresh or progress request keeps the original prompt.
Lookups, empty-memory fallbacks, direct and default reads, inventories,
and incomplete traces retain their existing guidance.

The host keeps the configured guidance and hashes the effective header.
Replay derives the expected wording from the selected route and checks
the retained prompt, evidence frame and budget. Tools remain available
for real gaps and subsequent changes. Unsupported claims, publication
rules and scoring are unchanged. Compare gross and uncached totals across
all attempts including any progress messages and later reads. A lower
message count alone does not establish token savings.

### Earlier contracts and verified evidence guidance

Contract 42 tells readers to use verified current lines directly on compact
schedule lookups and complete independent schedule traces. Confirmation
reads are discouraged. Missing evidence, requested refreshes and known
changes after capture still warrant research within the remaining allowance.
The prompt preserves numeric wait counts, delays and both stopping conditions.
Use the original pinned collector for contract 41 receipts.

Private attempt records include `agent_messages`. The `interim_messages`
counts classify messages before the last into whitespace or empty strings,
JSON placeholders with empty facts and sources, and other text. The last
category can include progress updates. Every message remains charged.
For task-adapter
attempts, `read_overlap` compares each model read or trace with earlier
verified lines, including complete compact lookups. The key is file path,
current content hash and line number. Only verified lines count. Mixed batches
with new and repeated lines count as partially repeated. The existing activity
counters keep their original definitions. A matching line alone cannot establish
why the caller requested it. The explicit refresh flag is true for recognized
direct requests and null when intent is unknown.

The private `matched_task_usage` table pairs the candidate with each baseline
by workload and task. It shows candidate minus baseline differences, prompt
hashes, message and MCP call counts, and whether cache credit changed without
any model MCP calls. `matched_usage_totals` sums complete pairs for each
baseline and separately reports pairs where each side is below 15,000 gross
tokens. Incomplete receipts retain their known attempt totals with null
paired deltas and a separate incomplete pair count. No diagnostic changes
evidence credit or scoring.

For verified startup accounting, `activity.research_remaining` is the
balance after admitted units. A zero balance can follow successful reads
without any denied call. Private `publication_diagnostics.catalog_refresh`
reports a schema change and whether the returned schema matches the
research-only tool list after an observed notification. It is null without
ordered, hash-bound observations. This records a server response, with no
claim about what the model saw. It never enters reviewer packets.

Contract 41 introduced the candidate-only flag `--verified-evidence-guidance`.
It defaults off and requires `--initial-inventory-read` and its preparation
settings. Keep the pinned contract 40 collector for earlier runs.

* Delivered inventories request matching source lines, or all file ranges
  for a snapshot-wide absence claim. Withheld frames keep the uncertainty guidance.
* Complete cited writers can copy each page's inclusive `cite` range into
  the fact references. Unsupported paths keep the original page fields.
  An invalid range still fails the save. Only the original live references
  and an authorized decision can publish.
* Independent complete schedule traces and verified compact schedule lookups
  ask for numeric caller and wait maxima. No expected values enter the prompt.
  Further research is available for gaps and later changes within the same budget.

The private attempt field `answer_diagnostics` flags missing inventory sources
and checks explicit wait counts and per-wait milliseconds against the frozen
oracle after collection. This conservative text check can miss paraphrases.
It never contributes to grading, research allowance or handoff credit.

For either prepared arm, contract `colony.review-tool-receipts/8` pairs
the first verified version 3 trace's fixed `coverage_note` with
`source_origin=current_reads_supplied_before_answer`. These establish
the trace's provenance and limits. Repository claims still require
observed lines. Rebuilding the receipt checks the retained prompt, current
snapshot and task identity. Finding-only reviews omit these receipts.

### Verified inventory on the first turn

Contract 40 adds an optional candidate flag --initial-inventory-read. Use
--adapter task, --track natural, --startup-file-list, --initial-source-read
and --initial-lookup with prepared guidance enabled and no adaptive context
arguments. For three arms use --main-adapter task. The template mirrors
preparation settings to main, including caller and reader traces, compact
lookup, terminal writer, cited save and guidance when enabled. Use
--match-main-preparation without the inventory flag for the matched control.
The inventory comparison rejects mismatched options, except for the two
runtime pins, interpreter paths and the candidate switches. Pin matching
prompt helpers in both runtimes. No-Colony receives no preparation.

Only the entire isolated, frozen fixture qualifies. Check membership at
export, in the active copy and on replay. The adapter tries a complete
repository question before source or memory preparation. It charges the
ordinary listing and one batch, with no separate startup charge. It sends a
single untrusted frame to the first prompt and keeps the references private.
A withheld delivery retains attempted charges and receives no source credit.
The private initial_inventory_read record binds the attempt, question,
snapshot, ordered paths, references, both balances and exact suffix. Replay
checks the prompt, initialization hash, file contents, complete line ranges
and charges. The report separates both host operations from model calls
and aggregates inventory outcomes. Inspect covered_reader_requests and
repeated_source_pages for avoidable reads. This route earns no handoff credit.

### Single-file first input

Use `--initial-source-read` with the candidate task adapter and
`--startup-file-list`, without adaptive context arguments. This flag leaves
the main and no-Colony arms unchanged. It can be combined with initial lookups,
caller traces, reader traces and terminal writers. Source preparation runs
first and yields to those routes when ineligible.

Contract 40 freezes `--prepared-read-guidance` on the candidate by default
with `--initial-source-read`. Use `--no-prepared-read-guidance` for a control.
It can also be enabled explicitly with `--initial-reader-trace` alone.
Delivered scalar defaults use version 2. Direct paths and withheld scalar
reads keep version 1. Complete guided reader traces use version 3 and tell
the reader to answer from the supplied current pages unless something is
missing or changed. Incomplete traces retain offsets and gap warnings.
Contract 40 asks independent readers to cite supplied lines without
confirmation reads. Actual gaps and later changes still require fresh
evidence. Replay each earlier run with its original pinned collector,
including contract 39 for the previous prepared read guidance.

For independent readers asking for a submission bound and a wait schedule,
the verified trace replaces its generic count guidance with an explicit
request for the maximum wait count, delay and stopping rule. The source
determines those values. A verified compact lookup for a submission
schedule directs the reader to answer from sufficient verified lines and
distinguish early stops from the final attempt. Complete independent
exception traces ask which method retries which call and count calls
actually reached before an exception escapes. A configured ceiling alone
does not establish the number of calls. Fallback traces and ordinary reads
retain their existing guidance. When reviewing schedules,
check whether the answer states the count or lists every possible wait
position. Record that check separately from the blinded judgments.

For guided repository-wide questions, list files first and batch the
inventory before a search when it fits the remaining allowance. A search
miss does not establish absence. Cite the files examined and identify
gaps unless every listed file has a complete, referenced read.

With guidance enabled, a cold terminal writer can retry one transient
availability failure within a shared 2.5 second deadline before charging
for research. The version 4 startup journal records bounded outcomes,
elapsed time and the selected route. A guided inline writer keeps the
inventory charge receipt and records a separate post-trace
`writer_remaining`. The prompt and initialization show the same balance.
The collector cross-checks the trace accounting, live budget receipt and
forwarded instruction digest. Research tools follow the live balance,
including after partial traces. At zero the terminal save remains available
for supported findings. Publication remains one-shot. Structured citation
version 2 expands positive single lines to closed ranges and renders an
exactly repeated trailing reference list once. The host verifies the
authored decision against delivered evidence and retains the raw answer
hash. A skipped save stays skipped.

When a same-setup lookup confirms empty memory, a named outer-count
question can use a charged caller trace. Only complete, current pages
with verified caller wiring and a matching configuration lookup qualify
for direct-answer guidance. Count instructions distinguish caller requests
from unverified internal sends and per-call timeouts from total deadlines.
The receipt records the lookup miss separately from the trace. Only a
delivered lookup counts as a handoff.

Python hosts can set `TaskMCP(..., prepared_read_guidance=True)` with a live
`read_remaining` callback and per-entry admission. After accepting verified
evidence, use `colony.task_source.answer_instructions(remaining, maximum,
scalar=...)` in the first input. Keep source text in the untrusted data frame.
Return `research_budget.remaining` with subsequent research results. The
catalog limits batches, trace roots and import expansion to the live balance.
At zero only memory lookup remains available on these routes. Hosts must
retain every attempted entry and denial even when a client has cached an
older catalog. A later request always goes through normal authorization,
research accounting and fresh source access.

Each attempted single-file read is recorded in `initial_source_read`.
The collector verifies the attempt ID, question, frozen snapshot, full page,
serialized prompt suffix, remaining allowance and startup instructions.
A withheld page has an empty suffix and no citable evidence. Activity reports
`host_source_read_units`, `host_source_delivered` and `host_source_input_bytes`
for these attempts. `covered_reader_requests` counts later requests for a
supplied path. Check page and line overlaps separately to distinguish an
identical repeat from a fresh request. Physical MCP counts exclude prepared
reads. The shared research budget and the native gross totals include them.
Use the original pinned collector to replay historical contracts.

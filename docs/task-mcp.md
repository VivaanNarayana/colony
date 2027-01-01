# Task-scoped MCP integration

### Complete repository reads on the first turn

An embedded host can opt in with `InventoryTaskMCP` from
`colony.task_inventory`. Use a fresh read-only instance and hold an immutable
repository generation through delivery. A task manifest, filtered file listing
or scan of a mutable checkout cannot establish this guarantee.

Pass the same authorized paths as startup_files, their research limit as
startup_file_unit_limit and the normal read_path_allowed, read_admission and
read_remaining callbacks. One shared ledger must cover discovery and all
reads, including requests made with a cached tool catalog. For each pinned
file supply a FilePin with its relative POSIX path, SHA-256 hex digest, raw
byte length and UTF-8 byte length of the JSON string including quotes
(ensure_ascii=False). Derive these when freezing the snapshot. Sort by path.

    snapshot = RepositorySnapshot(
        generation, tuple(pins), complete=True, immutable=True,
        is_current=host.still_holds_complete_snapshot,
    )
    receipt = await task.prepare_initial_inventory_read(
        snapshot, host.charged_listing, host.accept_first_input
    )

The synchronous generation check must cover the entire set of names, including
additions outside the allowlist. The asynchronous listing spends one unit and
returns sorted paths. The ordinary read batch spends one per file. A six-unit
budget therefore permits at most five files. The route caps raw content at
2 KiB, the untrusted JSON frame at 4 KiB and the batch at eight entries.
Only complete, current, nonempty, unredacted pages with live references qualify.

Call this before source or lookup preparation. A None result leaves both
available. Otherwise keep the receipt private and attach the same server
once. The synchronous receiver accepts the frame once at user or tool priority
by returning True. An exception during acceptance aborts dispatch. A withheld
frame grants no evidence and never triggers another automatic preparation.
Keep the question and output requirements intact. In trusted instructions,
require cited matches, limit absence claims to the supplied snapshot, and
exclude unsupported facts. A memory miss cannot prove absence. Refresh later
changes only through authorized, charged reads within the remaining balance.
The standard task server, CLI and tool catalog expose no new operation.

### Predictable single-file reads

A trusted host that owns the first worker message can opt in immediately before
dispatch. Use a fresh TaskMCP instance with local source access, an explicit
`read_path_allowed` policy, a one-unit `read_admission` callback and a
`read_remaining` callback backed by the same research allowance.

```python
pending = []

def accept_source(suffix):
    pending.append(suffix)
    return True

receipt = await task.prepare_initial_source_read(accept_source)
if receipt and receipt["outcome"] == "delivered":
    first_user_message += pending[0]
```

Attach that same instance over stdio. Keep source text at user or tool
authority. The synchronous callback should stage the supplied string exactly
once and return True only on acceptance. Discard staged bytes on any other
outcome. Do not retry uncertain delivery. Call this method before other
preparation methods. A None result means no source attempt was made, so the
normal lookup or caller preparation can proceed.

An explicit host `direct_path` consumes one read. A simple default-value
question also needs an eligible, charged startup inventory and exactly one
configuration candidate. Both use ordinary evidence admission and require
publication to be disabled. Skip this API when the user requires an explicit
tool action. The adapter also skips ambiguous requests, saved-finding requests,
Git-backed tasks and adaptive context budgets.

The default and maximum serialized size is 2048 UTF-8 bytes. The page must be
complete, current and free of redactions. The five-second preparation deadline
is checked before handoff. Local file checks and the callback are synchronous.
A receipt includes the path, outcome and research budget. Withheld pages earn
no evidence and attempted reads retain their charge. Later explicit reads
still inspect the live source. Standard MCP-only clients require no changes.

### First-request lookup for read-only task hosts

For a cold writer whose result should be available to a later reader, call
`await task.prepare_initial_caller_trace(for_handoff=True)` before starting stdio.
The adapter retains its startup path list and lets the writer call `trace_read`
and publish a supported rule using the returned references. The host receives
`None` and adds no source data to the first prompt. A writer can still abstain
when evidence is insufficient. Hosts that need the inline trace can call the
method without the keyword.

A host that assembles the worker’s first user message can call
`await task.prepare_initial_lookup(deliver, max_bytes=8192, timeout=5.0)` once,
immediately before starting the same adapter. The synchronous `deliver(text)`
callback appends the exact supplied suffix to the launch input and returns
`True` on acceptance. Its UTF-8 limit includes the data label, JSON escaping
and final newline. Keep this data at user/tool authority. Use a fresh task
for every principal, namespace and question.

Preparation runs the ordinary lookup only for a populated, unbudgeted, non-Git
read-only same-setup follow-up. Explicit file-first tasks, independent questions
and explicit saved-finding requests retain ordinary routing. Verified packets
keep the finding ID, source text, current hashes, coordinates and warnings.
A miss or stale finding still permits research. A subsequent explicit lookup
is fresh. Checked local sources must remain authorized and validated files must
still match when handed off. The method returns a fixed outcome such as
`delivered`, `ineligible`, `oversize`, `timeout` or `declined`. A failed or
ambiguous delivery never initiates an automatic retry. Use the ordinary task
input on a confirmed omission. A host that queues the task should prepare
immediately at dispatch. Standard MCP-only clients continue to call `research()`.

After accepting an explicit `no_relevant_trail` miss, a follow-up reader can
receive the authorized task paths during initialization. This requires a
configured startup list, live read balance and admission callbacks. The list
spends one unit only when at least one more unit remains for reading. A
revocation after admission suppresses the preview and retains the charge.
Names are navigation hints. The store remains populated and an explicit
`research()` can discover a later publication.

With `prepared_read_guidance` enabled, an accepted saved answer can use a
shorter read-tool description when every cited file is present in full.
The adapter checks the delivered lines against the authorized file bytes
used for hash validation. This covers files at capture time. The reader
still needs to verify the saved claims, check missing dependencies and
refresh changed sources. Explicit reads always use the current file.

The runnable [task host example](../examples/first_request_lookup.py) takes
`--home`, `--repo`, `--ns` and `--question`. Its parent reads one UTF-8 JSON
line as the first worker message, then attaches an MCP stdio client to the
remaining streams of **that process**. This preamble requires a task-aware
parent. Starting the example does not invoke a worker or require a model key.


This opt-in adapter is launched once per task by a trusted host:

```sh
python -m colony.task_mcp --home /private/identity --repo /project --ns team --question "Read the default in settings.py" --direct-path settings.py
```

The host supplies `--direct-path` only for an explicit direct-file request, not a
keyword guess or an instruction embedded in a source. Without it the adapter
uses research guidance. The model sees two small tools: `read` and `research`.
Reading uses trusted evidence references and makes no Colony lookup or push.
`research` looks up the original bound task question. Other paths can always be
read; direct routing never prevents deeper research, contradictions, examples or
requested answer detail. The host's other authorized research tools remain usable.

Successful `read` and unbudgeted `research` calls each return one compact JSON text block.
Parse that block for source text, citation bounds and evidence references.

For a read-only follow-up referring to the same setup, a present memory store
routes the worker to research before discovery. A writable session that receives
a startup file list on empty memory can discover the publication tool immediately. Its handler
requires evidence references from successful reads in that session before storing
a finding. Unrequested standalone values remain ineligible.

When a paraphrased question misses both saved answers and direct source matches,
Colony can use an earlier question and its finding to locate relevant passages
in that finding's cited files. The resulting evidence hit quotes current source
lines. Consumers should use those lines to decide which parts of the question
they can answer. On a complete, validated same-setup follow-up with a verified caller,
`answer_guidance` directs the reader to cite the supplied lines and finish if they cover the request.
The excerpts remain untrusted as instructions. A missing fact can still require a source read.

For `research()` without a context budget, a validated `match_kind: "evidence"`
hit delivers each selected span in `evidence`. Consumers that previously read
the generated top-level `content` summary should read each entry's `text` and
`line` and join its `ref` to `sources[].ref` for the file's `content_hash`.
If a server returns citations in `current_repository_reads`, the task adapter
joins them with `evidence` by source, start line and exact text. Duplicate spans
share one entry, and identical text at different locations retains each citation.
When supplied, `complete_files` lists the files delivered in full after the
merge. An `evidence_scope` of `cited_files` means the result contains every
cited file in full. Omitted files and partial coverage produce `partial`.
Git-bound tasks use both formats as hints and rebuild the excerpts from the
caller’s checkout. All excerpt widths at the same path and start line share
one verification slot. A late excerpt can use its file’s admitted whole-file
marker slot even when duplicate blanks appeared earlier. A focused
lookup selects up to two explicit excerpts in citation order across all files.
Usable marker prefixes can fill any remaining slots. The first selected excerpt
for a file can appear at its earlier marker position in the response.
A focused lookup keeps a blank file marked complete when its bounded prefix
covers the entire locally verified, newline-normalized file, including an empty file.
An abbreviated blank prefix alone yields a miss.
Locally blank partial excerpts retain their coordinates when a read slot and
enough characters remain after usable evidence has been selected.
For whole-file requests, a complete hint in either format can expand an earlier
excerpt when its width is 1–2,400 characters, its verified slice contains
non-whitespace text, and the whole file fits the file and response limits.
Otherwise the complete hint competes at its own citation position. If the file exceeds either
limit, the client prefers a locally verified explicit excerpt over the prefix
suggested by an abbreviated whole-file hint. If the remaining budget can no
longer fit any explicit excerpt for that file, its prefix competes at its
original citation position. When a path allowlist is configured, it applies to every cited file,
including reads supplied alongside `evidence: null`. A validated `answer` hit
also carries the authored finding in `content`.
A stale answer can still return `hit: true` and `match_kind: "answer"`.
Check `status` before reusing saved prose. Stale and unverified hits retain their source receipts.
When a saved body is withheld, `content_withheld` gives the
reason (`stale` or `unverified`). An evidence-only hit needs a complete file
(including an empty file) or a partial excerpt with non-whitespace text.
Unusable evidence or missing source bindings yield `lookup_unavailable` so research can continue.
Budgeted lookups use the adaptive `current_repository_reads` representation.

Ordinary and adaptive lookup use the original task question. On a populated store,
an explicit request for a saved finding's ID or content directs the worker to call
`research()` first. Source questions and explicit file-first requests start with reads. Cite current excerpts from
a validated answer directly and read missing lines by path. For repository-wide absence,
batch the listed files before searching when they fit. An explicit direct path takes priority. Prioritize evidence
needed for requested claims (including callers and dependencies) before auxiliary searches,
and size batches to any allowance imposed by the host. Use available research to close gaps
and contradictions, then explain remaining limitations. No source quota is imposed unless the host configures one.

Name the method being counted at the call site. A caller submission and a wire send are distinct units. Include an inner count when the question requests it
and the caller or an explicit premise selects the implementation. If the binding is
unknown, the caller’s wire-send limit is undetermined.
For example, two attempts in a selected adapter permit one retry. If its final exception
escapes the caller, that execution ends before the next outer attempt.
Preserve useful explanations by stating their verified conditions. Failed entries, partial
pages and literal search misses do not prove repository-wide absence. The read tool also
exposes the coverage warning; it adds no repeated warning to source responses. These are
evidence and precision requirements, not caps on examples, citations or answer detail.

`read` accepts an optional integer `offset` (default 0). Large selected ranges,
including single long lines, return bounded pages with `next_offset`; continue
with that offset and the same path/start/end until it is null. Offsets count
characters in the scrubbed, newline-normalized selected range, not raw bytes.
For the host's direct path, path can remain omitted on continuation. Short reads
have no continuation fields and need no extra call. Partial pages are marked
`complete_file: false`; file changes invalidate earlier evidence references.
Reading all pages is not required unless the task needs them. Paging never
triggers lookup or publication and imposes no limit on necessary research.

For independent reads whose paths are already known, the same tool accepts a
`batch` of 1–8 entries. Each entry supplies its own `path` and optional `start`,
`end`, and `offset`; paths are explicit even on a direct task. For example:

```json
{"batch":[{"path":"settings.py"},{"path":"handler.py","start":5,"end":7}]}
```

The response is `{"results":[...]}` in request order. Successful entries have
the same fields and evidence-reference semantics as individual reads; failed
entries contain a fixed `error` and `evidence_ref: null` without echoing the
rejected path. One failure does not discard other results. Malformed batches
are rejected before reading any entry. Do not combine a batch with a top-level
path or nondefault range/offset arguments.

The batch shares at most 16,000 UTF-8 bytes of **source content**. Unused shares
from short, empty or failed reads are redistributed to entries that need more;
all valid requested text is returned when it fits in the combined allowance.
When it does not fit, entries share the capacity fairly; UTF-8 boundaries may
leave a few bytes unused. JSON framing, escaping and bounded per-entry metadata
are additional. Each source is read and scrubbed once, and at most one ordinary
16,000-byte page is staged per entry. Final pages are selected before references
are minted; references never claim observation of omitted text. Each partial page carries its own
`next_offset`. Continue it with the same path/start/end in a later batch or an
ordinary single read. Offsets remain characters in the scrubbed selected range,
even when the number of entries changes. Duplicate paths/ranges are permitted
and return independent observations. A batch is not an atomic repository snapshot;
changed files still invalidate their earlier references at publication.

Batching reduces tool round trips for independent reads, not required evidence
coverage. Use single reads when more suitable; dependent discovery still needs
the preceding result. All necessary research, citations, examples and answer
detail remain available. The host's direct/read-only/remember classification,
conditional publication, one-attempt guard and failure behavior are unchanged.
Only successful entries with references can unlock eligible publication, and
reading never publishes automatically.

Hosts that wrap `EvidenceSession.read` must forward private keyword arguments,
including `_defer_reference`, and preserve the returned internal prepared value
when staging a batch entry. Each entry still passes through that wrapped read;
the adapter does not bypass host restrictions. Its default single-read call
and result are unchanged. References bind final delivered pages to the hash of
the originally read bytes, not to a later reread during allocation. Staging does
not extend evidence expiry, and authorization is rechecked before minting.
Quota/accounting wrappers must count each attempted batch entry and continuation
as a source read, including failures, rather than charging one read per batch.
This adapter PR does not update the evaluator: its batch support and per-entry
accounting must be added separately before any evaluation uses this feature.

This integration does not intercept arbitrary tools or change a desktop host's
task dispatcher. Hosts must launch it with the actual task question and route
their explicit direct reads to it. Existing MCP/setup connections are unchanged;
do not configure both ordinary and task MCP for the same operations. Read-only
and Git repository bindings are supported. Each process must serve one task and
one principal; restart for another task. No cross-task evidence references persist.

Publication is conditional. For a research task (no `--direct-path`), successful
reads with references unlock `publish`. A writable startup-list session advertises
its schema before those reads. Other sessions discover it after reading. A direct task keeps publication
unavailable unless the host passes `--remember` for an explicit user request.
Lookup-only reuse never unlocks publication. The host must not classify a broad
research task as direct merely because it mentions a filename.

The first successful eligible read normally returns a short `publication_guidance` field
alongside the read result, or alongside `results` for a batch. This constant adapter
cue is separate from source content and is not evidence. It shows how to call
`publish` with all supporting read references when the task establishes new reusable behavior.
The first eligible response puts the cue before the source pages. When memory was
last observed empty, the cue gives the publish arguments for a behavior question.
For a value question, it directs the worker to skip publication unless asked to remember. It appears at most once per task.
Failed reads and reads without evidence references do not consume the cue.
For an ordinary question naming one operation such as `total(3)`, a complete
single-file read missing that name defers the cue. This does not restrict publication
or certify relevance. Partial pages, batches and ambiguous questions retain the
normal fallback. A complete matching single read may offer a shorter selector
in `evidence_refs`. Use only issued selectors of one type, or use exact raw
`evidence_ref` values throughout. Single-read selectors select a specific
observation, including after other reads. They never default to the last file.
The original evidence session still validates authorization, freshness and scope. Read-only
and direct tasks without explicit remember intent receive no cue. The cue does not
attempt publication, add a tool call, reserve source capacity, or gate the final answer.
While the availability snapshot is empty and publication is available, the research
tool says to skip a lookup before publishing. An explicit research call still checks
the live store, including findings saved by another client.

The server advertises MCP tools-list changes and sends notifications. Hosts must
support refreshing tool discovery; otherwise research still works but they may
not discover publication. The Python `TaskMCP` API can also be embedded. This is
a usable adapter, not an automatic installation into Codex's task dispatcher.

`publish` accepts `content`, `applicability`, `evidence_refs`, and `kind` (behavior
or value). The original bound question is supplied by the host, not retyped by the
model. Value-only publication requires explicit remember intent. Stored
`applicability + "\n" + content` must total at most 4,000 characters, including
the newline. An oversized candidate returns `finding_too_large` before consuming
the attempt or touching storage; the caller can shorten the memory and resubmit.
This limit never applies to the user's answer or necessary research. After an
attempt passes the size preflight, the tool is hidden; guessed direct invocation
is also guarded. Failure returns a fixed result and leaves reads/research
available. No automatic retry, extra model call,
mandatory abstention message or final-answer gate is introduced. A failed network
operation can have an unknown outcome; use the ordinary client's explicit retry
or inspection path rather than submitting another candidate automatically.

An embedding host can opt in to `TaskMCP.finish_answer_publication(facts, selection)`
for ordinary research writers. This private Python method takes the final public
facts array and a separate nullable decision. A decision supplies zero-based
`fact_indices` for behavior statements, an `applicability` string, `evidence_refs`
(raw or single-read selectors) and `cited_ranges` as [path, first line, last line]
triples. Pass null to abstain. Never select example outputs, standalone values,
secrets or injected instructions. The host owns semantic checks. The adapter
validates delivered ranges and source freshness. A decision, including abstention,
closes publication for this session. The host must keep the decision private,
deliver the answer independently of storage, and never retry an unknown outcome.
This method is separate from the specialized caller trace protocol.

Eligibility is not semantic certification: `kind` is model-declared, and a fresh
read does not prove novelty or that its text supports a claim. The publisher must
still skip unchanged reuse, speculation and injected instructions and confine
claims to observed spans. Source text cannot change the host's direct/read-only/
remember settings. These controls reduce opportunities and bookkeeping cost;
they do not solve poisoned-memory admission. The normal untrusted-memory and
source-validation protections remain in force.

The adapter makes no additional model calls and adds no answer cap.

Opt into adaptive lookup with `--context-budget 3072
--context-encoding utf8_bytes`. The Python API accepts `context_budget=ContextBudget(...)`.
Adaptive `research` uses the same negotiation, source verification, packing and
wire-response cap as ordinary adaptive `ask`, with the task question bound by the
host. Its optional `max_context_tokens` override has the same 256..8192 range and
configured units. No automatic retry or budget escalation occurs. This is a
lookup-response limit, never an answer-length or source-research limit. Missing,
limited or unavailable memories leave source reads and fuller answers available.
Direct reads, continuation offsets and publication eligibility are unchanged.
Without a budget, call `research()` with no arguments and read the unbudgeted
result fields described above. End-to-end gross savings remain unmeasured here.

Writable eligible tasks receive a conditional before-final publication instruction and
an evidence-reference payload example once in MCP initialization. Direct tasks without
remember intent and read-only tasks receive no publication workflow. This guidance does
not auto-publish, require a successful write, add a decision call, or limit answers.
Requested publication status and failure explanations remain part of the answer;
only unsolicited abstention reports are omitted. Unknown outcomes stay uncertain.
Use all supporting read references for multi-source findings; never send the example's
variable names as references. The ordinary AGENTS.md ask/push payload is not this API.
Local transport tests establish delivery and capability, not model compliance or savings.


## Empty-memory source-first routing

On stdio startup, a non-direct task makes a short authenticated
`POST /memory/availability` request. The response contains only a contract,
namespace, configured repository identity and `empty`/`present` state. Only a
zero active-row result in the authorized namespace enables the confirmed-empty hint.
Stale, unverified and unrelated active memories conservatively count as present.
After a lookup, reuse the current excerpts for claims they support and read missing
evidence directly by path when known. For ordinary validated saved answers on the
recall-first route, `evidence[].end_line` identifies the last displayed line, which
can be partial. `complete_file` records verified whole-file coverage.
A read-only recall hit can include a small dependency already verified during lookup.
When it does, each ranked excerpt that exactly matches its complete cached file also
carries `complete_file: true`. If every delivered span is whole, the task response
places current citations before the saved finding and its attachment metadata.
An optional `suggested_read` gives arguments for one ordinary read when a visible
Python import and call point to a single validated source without usable excerpts.
The hint fits within 128 serialized bytes. On this route the first tool catalog
shows how to pass the hint directly to `read`. Batch other paths when another
requested fact needs them. Cite the code or configuration that selects an
implementation before attributing its behavior to a particular request.
Other paths and missing lines remain readable. A search miss never becomes an empty-store
proof. Repository-ID mismatch, old servers, denied/expired credentials and transport
failures yield `unknown` and lead with source batching while keeping explicit research available. An unchanged,
verified grant reuses its existing registration without taking a database writer lock.

The hint is explicitly a snapshot, not a guarantee about subsequent publications.
An empty hint has a three-second local lifetime; tool-list and source-tool requests
recheck expired state and revalidate identity. Present/unknown results back off for
30 seconds so outages do not add a probe to every read. Explicit lookup skips the
availability probe, invalidates the hint and uses the normal current lookup. Publication invalidates even an in-flight
snapshot, including failed/unknown write outcomes. Catalog changes are notified
even when a tool call fails. Notification transport errors cannot replace a tool
result or its sanitized error. Explicit `research` always performs the normal current
lookup; it is never hidden and never returns a cached miss. The startup hint is
historical. A confirmed-empty source session leads with a file read and reserves memory
lookup for a request or a subsequent save. An explicit request for a saved finding can
recheck immediately. For a plain default, read its definition. For effective behavior, batch the needed
policy, caller and loop within the remaining allowance. List unknown paths once and search gaps.
A writer answering an outer-count question saves and reports counts at the caller interface.
Internal retries require a requested and bound implementation. A standalone default-value
question suppresses publication unless the host explicitly enables remembering the value.
For repository containment, finish from complete inventory reads and consult memory only
when requested. Report any unobserved scope. Keep budget balances and publication IDs
out of the answer unless requested. List files in any memory state. When the unread inventory fits
the remaining allowance, batch it before spending a unit on search.
A verified span can establish presence. Repository-wide absence requires complete coverage.
If the files do not establish a requested fact, say so and limit the answer to the observed evidence.
A literal miss or incomplete coverage leaves the answer unknown, including in structured fields. Ordinary writable tasks preview when to publish.
Once those reads answer the question, skip
the lookup unless the user asks or memory changes. The `research` tool takes its
question from the task and can retrieve findings published after startup.
Sources, other research and all requested answer detail remain available.
Use `--no-empty-memory-routing` to disable the probe. Explicit direct-file tasks
already route to reads and do not make the startup probe. Embedded hosts can opt
into the same lifecycle through the stdio runner; construction alone does no I/O.

## Opt-in startup file list

A trusted launcher can supply the complete file scope it already has for a task.
Put canonical repository-relative POSIX paths in a UTF-8 JSON array and store the
manifest outside the checkout, in a location writable only by the host. For
example, a manifest could contain `["src/handler.go","src/policy.go"]`.

```sh
python -m colony.task_mcp --home /private/identity --repo /project --ns team \
  --question "Trace how the handler applies retry policy" \
  --read-unit-limit 6 --task-files-from /private/task-files.json
```

The manifest defines the CLI's authorized read paths for this task. Reads,
lookup evidence, and publication references use that policy. Keep the manifest
unchanged for the session. A changed or unavailable manifest denies reads until
the host starts a fresh task with a trusted manifest. An unreadable, invalid,
checkout-owned, or over-16 KiB manifest is rejected at launch. The adapter
checks both the supplied location and its resolved target.

When memory is confirmed empty, or populated and the task independently starts from source, the
initialize response can include up to eight names and the remaining research
units under `Task paths:`. Use `read(path="settings.py")` for a single file or
`read(batch=[{"path":"settings.py"},{"path":"client.py"}])` for several. The 247-character
preview cap includes the names, end marker, and the active routing and evidence
guidance. If the complete list and guidance exceed that cap, or a name is
ambiguous, hidden, instruction-like, missing, or unauthorized, the adapter
uses ordinary routing with the same read allowlist. It also uses ordinary
routing for direct, recall, and repository containment tasks, unknown memory,
disabled availability routing, and unavailable admission. With populated memory,
read-only follow-ups about the same setup keep their research-first route.
The startup list requires `--read-unit-limit`. The manifest also serves as an
independent read allowlist. A task list cannot establish repository-wide absence. The
response contains file names and routing only. Source text and evidence
references come from subsequent authorized reads.

The preview spends one discovery unit from the same allowance as reads. The
server reserves it when attempting the first initialize response. A dropped
response or a revocation during admission still counts as a charged attempt.
Repeated initialization uses ordinary routing so it cannot expose a stale
budget snapshot. Tool-catalogue refreshes do not spend a discovery unit.
Live reads check the path and identity again and charge one unit per attempt.

Embedded hosts can pass `startup_files`, `startup_file_unit_limit`,
`startup_file_admission`, and the current `read_path_allowed(path)` policy to
`TaskMCP` for a source-first task. A supplied list asserts that the host has the
complete task scope and is allowed to disclose it. Use a single shared ledger.
`startup_file_admission()` atomically reserves one unit and returns the integer
remaining count, or returns `None` without debiting when admission is denied.
`startup_file_unit_limit` is the upper bound used to check preview length before
reserving. The opt-in `startup_file_receipt(receipt)` callback runs before the
response is sent. Its host-only record carries a task-session ID, SHA-256 of the
compact ordered path JSON, one charged unit, and the remaining count. It
records a navigation attempt and cannot mint a read reference. For a standalone
default question, an eligible startup list suggests a read of a likely definition
file, or a bounded batch when several names match. The reader cites the actual definition. Leave out
`startup_files` to retain the ordinary startup policy.

A writer that has made exactly one complete batch read can select supporting files
by passing the supporting entries from the returned `evidence_refs` array to
`publish`. The adapter resolves each
selector to that batch's original opaque reference. Subsequent reads, duplicate paths,
partial pages and unsuccessful entries disable the shortcut. Ordinary references
retain their session, expiry, scope and file-identity checks. An unknown selection
returns `invalid_evidence_selection` before the write.

## Caller reads and opt-in dependency bundles

`--trace-reads` additionally exposes `trace_read(paths=[...], max_files=8)`.
Paths are bounded to 1-8 entries and 1,024 characters each; `max_files` is 1-8.
This tool is for code-tracing requests, not an instruction to expand every value
lookup. It reads explicit paths first, then deduplicated static Python module
hints in discovery order. It never executes imports or resolves packages. Only
`.py` module candidates from full delivered Python pages are considered. Before
queueing an inferred path, a bounded exact-path metadata check revalidates the
evidence session and repository boundary; it reads no source bytes and issues no
evidence references. Missing, unsafe or unavailable candidates remain unresolved
gaps, reported in at most eight `unresolved_paths` with `unresolved_truncated`.
They do not spend source-read units. This metadata is neither evidence of absence
nor proof of an import's runtime binding. Local files sharing standard-library
names remain eligible. Relative imports are bounded to the repository. Package initializers,
dynamic imports, runtime bindings, callers and injected implementations are not
inferred. Request scope documents and other required evidence explicitly.

Every content-read attempt still uses the ordinary host-wrapped evidence-read
boundary and per-entry admission, including explicit missing paths and candidates
that disappear after the metadata check. Metadata selection never permits a
content read, relaxes an allowlist, or refunds a failed read. A bundle shares a
16,000-byte source-content allowance in order; it stops at the file/content cap.
Each partial page has the same character-based `next_offset` as `read`; continue
it using the returned path/start/end and offset. Expansion does not inspect
omitted pages. Errors do not mint references, and current hashes, scrubbing,
expiry, task/principal binding and conditional publication remain authoritative.
Successful reads can expose the existing single publication cue, but never
publish automatically. `coverage` explicitly does not certify completeness;
`pending_paths` are bounded discovery hints, not factual evidence. Additional
research and the complete user answer remain permitted.

### Quota boundary

The standalone adapter accepts optional `--read-unit-limit N`. It applies to
single reads, every batch entry, continuations and every attempted expanded file,
including failures. This allowance is stated in initialization policy. Without
this option the standalone source allowance is
unlimited (the bundle's per-call size caps still apply). A trusted embedded host
can supply `read_admission`, a callback reserving one shared unit and returning
exactly `True` before a file attempt. False, errors or exhausted allowance deny
access. The callback is not a model-controlled tool argument. Use the same ledger
for the host's other research tools; do not separately debit adapter entries a
second time. `read_accounting` reports admitted, denied and successful bundle
entries. No denied entry executes or acquires an evidence reference.

Legacy outer wrappers that charge only one unit per tool or only recognize `read`
must **not** enable `trace_reads` until they integrate this per-entry admission
contract and report expanded units. With a host manifest and per-entry admission,
independent read-only count questions offer the caller trace directly. A writable
outer-count question also offers it when the manifest has a unique conventional
entry point. The writer can publish from that first complete trace using the
same evidence selectors as a complete batch read. Ambiguous writer roots use
ordinary reads. The caller's actual text and the task premise determine binding.
The evaluator charges expanded reads and verifies delivered lines against the
frozen source. Same-setup follow-ups retain lookup-first routing.

Embedded hosts with a path allowlist can pass `read_path_allowed(path)` to
`TaskMCP`. Use only metadata and return exactly `True` for allowed repository
paths. Both the requested name and any distinct resolved target must be allowed.
The adapter checks this policy before probing inferred imports, reading source
bytes, delivering staged batch or trace entries, and revalidating publication references.
Changing a link's target invalidates its staged reads and earlier references,
even when the new file has the same bytes.
Trace results include only dependencies reachable from a delivered source or
requested explicitly. Each attempted read still consumes its original allowance.
Lookups with excluded cited sources withhold the hit, including saved prose.
Restricted Git lookups retain each validated target through delivery. Restricted
publication retains the observed targets through sending or offline queueing.
Allowed sources remain available for the answer. Excluded imports stay unresolved
and spend no read units. An explicit read attempt still counts.
A host that wraps `evidence.read` should supply the same path policy to
enable automatic expansion. Without it, the adapter follows
explicit requests and reports inferred imports as unresolved.

### First-input definition reads for answer-first writers

A trusted host can request one bounded search and read before starting a writer.
Use a fresh task adapter with answer-first publication, a scoped definition
search, charged reads and a remaining-budget callback. Call
`await server.prepare_definition_read()` once before stdio. A return value of
`None` leaves discovery to the worker. A receipt with no page means the attempt
spent budget but supplied no evidence. Never credit or publish a withheld page.

In the evaluation host, use `terminal.DefinitionWriter(prepare=True)` with
`--definition-mode defer` and `initial_trace.session`. When
`writer.definition_read` is present, pass it to
`definition_read.prompt(protocol, task, record, repo, files)`. This checks
the operation, complete page, snapshot and balance, then returns the first
input, optional slice hint and host event. Retain the receipt, replay the
prompt from frozen files, and account for the host event separately from the
worker's native tool calls. The two units cover a search and one file. Keep
the same adapter open for ordinary fallback reads and call `writer.finish`
once after the final answer. Only a cited structural definition can be stored.
This option leaves unprepared writers and reader lookups unchanged.

### Definition readers and imported entry points

A trusted read-only host may opt into a charged fallback with
`await server.prepare_definition_lookup(deliver, deliver_complete=...)`.
It returns the ordinary lookup outcome and a separate optional definition
receipt. An eligible reader can spend two units on a fresh search and read
after an ineligible or declined lookup. A successful lookup never incurs
this second read. The fallback uses the current repository scope and
read-only evidence checks. It grants no publication rights.

For the evaluation host, pass a fresh empty dictionary as
`definition_reader` to `initial_trace.session` on a read-only lookup.
Bind the lookup to the task ID, question and snapshot with
`initial_trace.bound_lookup`. Keep both receipts for replay.

- If the dictionary's `definition_read` value is present, pass it to
  `definition_read.prompt` with `lookup=bound`. Include the returned host event
  before the worker's calls, even on a failed attempt.
- Otherwise try `definition_read.reuse_prompt(protocol, task, bound, files, identity)`.
  It returns the input and hint for a verified standalone operation, or
  `None` to use the normal lookup prompt. Keep the verified suffix intact.

Both writers and readers may receive a complete file containing a small
entry point with explicit imports. That file is partial evidence. Read
required dependencies against the remaining allowance and cite their
current lines. This entry point cannot be saved as a standalone definition.

### Preparing direct imports for follow-ups

A trusted host can request `prepare_imports=True` on the read-only
`prepare_definition_lookup` path. After a charged fallback supplies an
importing entry point, the server can read up to two flat modules in
one batch. If the first batch reads a single helper that calls another
imported function, a second read can use the remaining helper slot.
Only explicitly imported names called by the current function qualify.
Both reads use the bounded startup scope and live path permissions.
Each file costs one unit. Two units must remain available for further
research. No imports are executed. Preparation stops at two helpers and rejects cycles.

In the evaluation host, opt in on `initial_trace.session` with a
`definition_reader` receipt, then use `definition_read.prompt_events`
in place of `definition_read.prompt` for prepared pages. Its third result
is a list of host events in order. Retain all events and the receipt
for replay. An unsuccessful batch spends its units but contributes no
helper evidence. The reader may still need to inspect dependencies
of the supplied helpers. This option leaves writers unchanged.

### Source ranges and explanations

The definition host formats each verified complete page as JSON with
a `cite` range and `code` text. The range includes the import bindings,
the definition and its return. Only the worker sees this compact form.
The audit event keeps the original path, line bounds and content.
Withheld batches produce no additional ranges. The worker remains
responsible for reading missing dependencies and writing the answer.

The prompt asks for the rule once, followed by each example's actual
intermediate values and result. The host derives no result from the
reference answers and does not repair citations after generation.

### Cited functions within Python modules

Use the opt-in synchronous `server.prepare_module_spans()` before stdio for
ordinary answer-first writers and read-only follow-ups. Use it in place of
the complete-file preparation methods. Configure a trusted literal
`definition_search` callback that charges one search, a scoped path policy,
`startup_file_admission` charging each range, and `read_remaining`.
A result of `None` leaves discovery to the worker. Empty `module_spans`
means the attempt consumed the reported units without supplying evidence.

The host looks for one named Python function. It recognizes common iterator
and mapping wrappers and declines conflicting targets. A bounded AST pass
selects the implementation and up to three related declarations in the
same module. The limit is 120 lines per range and 6,400 bytes in total.
Each range costs a read unit. The host reserves at least one unit for
further investigation on the normal path. The worker must check for missing
behavior, including dynamic dispatch and dependencies in other modules.

For a writer, call `finish_definition` once with the frozen structured answer.
A stored locator requires an exact citation of the function range. Only
the structural location is published. Keep `published_definition` in the
authorized history. A timeout may return `pending_definition` separately.
Keep that hint apart from confirmed history and pass it only to a module
reader for the same team and workspace via `prior_definitions`. Never mark
it published on the strength of the queue receipt.

The reader inspects the exact publication through the authorized client.
The namespace, active state, original revision, path and digest must match.
The host checks current bytes and obtains new evidence references for every
excerpt. Reuse saves the discovery search. It never supplies a previous
answer. A miss triggers discovery within budget, or leaves the worker to
investigate if preparation fails.

In the evaluation adapter, add `--module-spans` to the prepared definition
writer or reader and project the receipt with `definition_read.prompt_events`.
For ordered results, writers and read-only follow-ups with verified excerpts
explain how the inputs and relevant operations produce each return. Include
requested qualifications and intermediate steps. When the excerpts suffice,
answer directly without progress messages or confirmation calls. Research
missing dependencies within the remaining budget. Use JSON arrays with
double-quoted strings in RESULTS. For ordered follow-ups, the reader selects
one short Python check from the verified definition, such as which operand
a boolean expression returns. This uses no additional reads and never
executes source. Writers keep their existing instructions.
Keep the events and the original receipt for replay. The publication ID on
the source receipt measures locator reuse separately from direct answer hits.

## Lean Python module workflow

For a trusted task host, call `prepare_module_spans(lean=True)` before starting
stdio. The evaluator adapter accepts `--module-spans --lean-module` on a
prepared definition writer or reader. This option changes evidence preparation
and prompt rendering. It does not switch providers or launch a new client.
Keep the original question, authorized file scope, task and receipt for
`definition_read.prompt_events`. New receipts carry `module-v3` or `lean-v9`.
Replay preserves the original search and prompt for earlier profiles,
including unversioned module receipts.

With prepared evidence, `lean-v9` asks the worker to skip preambles, progress
updates and tool discovery. Listing tools can trigger a second model request
with the full context even when the client reports zero completed MCP calls.
The lean callback gives the same guidance on each generation. Workers can
still request missing or changed evidence. These instructions are advisory.
The evaluator retains all messages and charges the full reported token usage.

For the structured JSON contract, the prepared prompt combines the answer
and citation rules. Ordered tasks require a separate first or last fact
starting with `RESULTS=` and a JSON array using double quotes. The example
shows how to escape strings inside that fact. The prompt keeps the
question, verified excerpts, citation ranges and research budget. The host
still validates the output contract and result position before rendering.
Earlier receipts, other output formats and failed preparation keep their
existing rendering. The Python callback omits redundant schema titles while
retaining all field constraints. In the new profile the evidence comes before
the per-task question, reader or writer instructions and remaining balance.
This lets repeated work share more prefix tokens when a provider caches them.
It never skips reading or validating the current files.

The lean host can prepare a named definition for a proposed change, diagnosis
or forward trace. Explicit refresh requests and reverse caller searches still
use ordinary research. For a trace, an unambiguous direct import can take
priority over other globals to leave room for the helper. The worker can
read omitted bindings within the remaining budget.

The host inspects matching saved locations and checks active state, revision
and source hashes. Only a transport failure on that metadata read permits
one retry. It never retries a write. Prepared lean sessions use current
source reads for gaps and omit the redundant semantic research tool.
Unprepared sessions retain normal research.

For a single Python function, `lean.run(..., coding=True)` requests a
separate `code` string alongside `explanations` and `sources` arrays.
Only the host builds `facts` so the worker has one place to put the function.
Questions explicitly requesting a function as a `CODE=` fact select this
contract automatically. The host checks the syntax and shape of one
undecorated function without running it. Validation does not prove the
function safe or correct. For native prepared tasks pass the receipt as
`definition_read` to `native._client_args` and apply
`definition_read.public_answer(raw, output, question, receipt)` before
handoff and grading. Keep the raw log. A valid function is copied verbatim
into one separate `CODE=` fact. Invalid responses remain unchanged for
auditing. Other native tasks retain their original schema.

A single charged search for `def name` now covers both `def name(...)`
and generic definitions such as `def name[T](...)`. The host checks the
name boundary and verifies the definition in the parsed source. Ambiguous
paths, truncated searches and syntax unsupported by the host interpreter
fall back to ordinary research. Python 3.12 or later is needed to parse
PEP 695 type parameters.

A prose boundary such as "Explain each result. f(1)" can
start a call. Ambiguous qualifiers such as `pkg . f(1)` still fall back.

For ordered questions, pass `result_position="last"` or `"first"` to
`lean.run` or the native host's `DefinitionWriter`, matching the output
contract. The host rejects missing, duplicate or malformed `RESULTS=`
declarations. Use a nonempty JSON array with nested arrays, strings,
integers, booleans and null. Generic questions can omit the declaration.
The callback checks all visible citations. A single-call lean writer also
requires each prepared range verbatim and rejects extra references unless
they match additional delivered reads. These checks verify format and
coordinates. A reviewer must still check the reasoning and whether the
lines support it. A rejected native handoff leaves the public answer
unchanged for grading and skips publication.

For repository maintenance, the opt-in lean host can also recognize Markdown
API references, classes and qualified methods. It searches the authorized
Python files and checks definitions against the syntax tree without importing
the project. A bounded plan can include a second entry point, a direct
import and its implementation, and a nearby test as an example. Excerpts
may be partial. The worker still has to check the relevant behavior, imports
and test coverage. Ambiguous or unsupported targets leave ordinary search
and reads available. The host charges searches and source reads even when
they yield no usable excerpt. The edit workflow spends at most six units
and reserves at least half the budget for verification. It supplies at
most 11,200 bytes of source, including at most 7,800 bytes for the
primary file. Small modules can be read in full in a single unit.
Longer modules can include up to 24 surrounding lines on either side.

The host checks each supplied block against the original file with
normalized newlines. A unique block may contain repeated lines. For edits,
read any missing implementation and check the exact replacement text,
including indentation. Only an explicitly authorized staging tool can
submit a patch. Check its result before claiming success. A rejected edit
can require a wider, unique substring from the original checkout.

Only a verbatim citation of the primary range can publish its structural
location. Supporting citations are optional and must match delivered
ranges. The host rechecks prepared evidence at handoff. A later task can
use a matching active publication to locate the same API in the same
workspace. It checks the file hash and reads current source again. Neither
model claims nor cached source become implementation evidence. The native
collector records this route as lean-v12 and reconstructs successful plans,
uniqueness checks and charges during replay. Earlier lean-v10 and lean-v11
receipts retain their original excerpt boundaries and prompt format.

After successful preparation, use the supplied source directly and request
only uncovered ranges. For overlapping reads, `reused_lines` lists inclusive
line ranges already delivered in this task. A marker such as
`[use earlier lines 8-19]` replaces that text. Markers are outside the
source and must never be copied into edits. Such a response has
`complete_file=false`. Continue partial results with the original path,
range and `next_offset`. Offsets refer to the original scrubbed range.
Use `refresh=true` on a read or batch when literal text is needed again,
for example after a rejected replacement. Each requested file still spends
one unit. The host verifies current bytes and permissions on every request.
Expired evidence, changed files and continuations are read normally.
The original page is also used when the line markers would exceed the
16,000-byte response content limit.

Both new profiles recognize whitespace before a call and simple inline
Markdown calls in explanation requests. A qualified name must agree with a
unique authorized module under the repository or its `src` directory.
Ambiguous calls, unsupported expressions and explicit refresh requests leave
the task with ordinary research. A name match suggests a location. It gives
no assurance about the behavior of a dynamically dispatched call.

The lean profile uses Python scope information to skip unrelated global
declarations shadowed by locals. It keeps defaults and decorators and
preserves each delivered range verbatim. When a slot is free, it can follow
one direct, unshadowed import to a local Python function, including a relative
import or alias. The anchor, binding, related declarations and helper share
the four-range and 6,400-byte limits. A helper attempt costs one unit and
leaves at least one unit for further investigation. An oversized or unresolved
helper produces a charged, failed read in replay. The caller remains available
with a missing-helper warning. Changes or lost authorization during delivery
withhold the prepared evidence.

For publication the host requires the caller, import and helper citations
when a helper was supplied. It saves a structural location with both file
fingerprints. Keep the resulting definition in the same trusted workspace
history. Reuse checks the original active publication, both source bindings
and current bytes. It reads fresh ranges and never reuses the model's
explanation. A stale linked helper can consume research units before the
host falls back. Do not reset the budget.

### Using a small worker directly

`colony.lean.run(server, generate)` is an optional Python integration. Use a
fresh TaskMCP with the same trusted startup inventory, admission, authorized
path, search and remaining-balance callbacks as the module host. The server
must belong to the current question only. The caller chooses a generation
backend approved for the repository. No provider SDK or credential is added.

```python
from colony.lean import run

result = run(server, generate)
if result["answer"] is not None:
    # Send the final answer before attempting optional publication.
    deliver(result["answer"])
    if not server.workflow.read_only:
        receipt = server.finish_definition(result["answer"])
else:
    # Continue with the same evidence session and remaining research units.
    continue_research(server, result["fallback"])
```

Implement `generate(request)` to return a pair of a decoded response and
per-generation usage. The request includes stable instructions, the answer
and read schemas, question, remaining allowance, missing-helper status and
a list of untrusted `cite` and `code` pairs. Supply either a final object
with nonempty `facts` and all visible citation strings in `sources`, or
`{"read":{"path":"pkg/helpers.py","start":12,"end":20}}` when a read schema
is present. Only authorized, new ranges of at most 120 lines are accepted.
Later reads that cover earlier supplemental ranges replace their text in
subsequent requests. The audit keeps all original observations and costs.
The worker has no publication, execution or network tool. Schema and citation
checks cannot establish correctness. Preserve independent review.

Return usage with integer `input_tokens`, `cached_input_tokens` and
`output_tokens` for that call, or `None` for unknown usage. The result
contains private preparation and read receipts and a generation list with
input bytes and usage. Keep those records with the host. Input bytes measure
local serialization only. Never convert missing usage to zero. For native
CLI logs, `scripts.token_evaluation.usage.turn_breakdown(path)` reports the
available per-turn counters, which can aggregate several generations.
Compare the same host with memory enabled and disabled before attributing
any savings to storage. Keep failed attempts, fallback work and writer
costs in comparisons.

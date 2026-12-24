# Production Python module evaluation 111

The [feature](https://github.com/VivaanNarayana/colony/tree/8d0e4c837f3dc5158c31c125bfa685950e881b38) met all three prespecified targets against [main](https://github.com/VivaanNarayana/colony/tree/cc8cdcd179541610d5a53c25b85f49188ccfaaf0) and repository tools alone. The targets were at least 10% gross savings, no increase in uncached tokens and at most two percentage points of strict accuracy loss. The result applies to the [opt-in module host](task-mcp.md#cited-functions-within-python-modules) on Python behavior questions.

| Metric | Feature | Main | No-Colony |
|---|---:|---:|---:|
| Gross tokens | 2,212,380 | 12,773,969 | 11,602,491 |
| Uncached tokens | 527,189 | 1,334,989 | 821,577 |
| Strict passes | 176/216 (81.5%) | 101/216 (46.8%) | 129/216 (59.7%) |
| Exact ordered results | 194/216 | 180/216 | 183/216 |
| Both graders accepted grounding | 189/216 | 112/216 | 140/216 |
| Exact results failing strict review | 18 | 79 | 54 |
| Learning passes | 93/108 | 50/108 | 64/108 |
| Follow-up passes | 83/108 | 51/108 | 65/108 |
| Learning gross | 1,127,077 | 6,540,273 | 5,843,285 |
| Learning uncached | 269,534 | 687,890 | 409,964 |
| Follow-up gross | 1,085,303 | 6,233,696 | 5,759,206 |
| Follow-up uncached | 257,655 | 647,099 | 411,613 |

Gross is native input plus output. Uncached subtracts cached input. Both count wrong answers. The provider rejected two follow-ups on different questions, one feature and one main. Both counted as failures. Missing usage excluded the two whole trios from cost comparisons, leaving 214 matched trios. Dropping both questions in all rotations left 173, 100 and 124 strict passes respectively out of 210. Gross savings remained 82.7% and 80.9%, with uncached savings of 60.5% and 35.8%.

## Paired differences

| Comparator | Gross savings | Uncached savings | Strict gain in percentage points |
|---|---:|---:|---:|
| Main | 82.7% [82.0, 83.3] | 60.5% [57.9, 62.9] | +34.7 [25.9, 43.5] |
| No-Colony | 80.9% [80.4, 81.5] | 35.8% [33.3, 38.0] | +21.8 [12.5, 31.0] |

Brackets give 95% percentile intervals from 20,000 paired bootstrap samples of questions within each package, retaining all three rotations. Grouping both questions per function also kept the lower bounds positive for savings and strict gains. The exact-output difference against no-Colony was +5.1 points with a question-level interval of −0.9 to +11.6. The data support an improvement in reviewed answers more clearly than an improvement in exact results alone.

| Production snapshot | Feature strict | Main strict | No-Colony strict | Uncached savings vs main | vs no-Colony |
|---|---:|---:|---:|---:|---:|
| [boltons](https://github.com/mahmoud/boltons/tree/d31d821d56c8f7756af9c30a864077f2e5855321) | 31/36 | 11/36 | 18/36 | 59.9% | 40.6% |
| [Click](https://github.com/pallets/click/tree/656c391b60c93f2cb052967f7e9c66a8d678900d) | 32/36 | 22/36 | 19/36 | 50.0% | 33.1% |
| [more-itertools](https://github.com/more-itertools/more-itertools/tree/38a26e64cb4527d8130cc1c64bb182cd3841946e) | 34/36 | 16/36 | 31/36 | 69.5% | 35.6% |
| [packaging](https://github.com/pypa/packaging/tree/51b50e70b51e377dd3f3de6eb32abffb73918c67) | 28/36 | 19/36 | 25/36 | 69.3% | 39.0% |
| [Requests](https://github.com/psf/requests/tree/76dfda3dbbe33933fa68700320ad889a3b97aa6a) | 27/36 | 20/36 | 19/36 | 53.2% | 35.5% |
| [toolz](https://github.com/pytoolz/toolz/tree/451af60dec590a6010e2babdbf391ea8f815122f) | 24/36 | 13/36 | 17/36 | 52.4% | 31.4% |

## What changed

Study 109 recorded zero feature publications. Its standalone-file handoff routinely withheld evidence from larger modules. The new host supplies bounded, verified function ranges with relevant same-module imports, constants or helpers. It publishes only a cited definition location. The reader checks authorization, active publication identity, original revision and current bytes, then reads fresh evidence. A hit avoids one discovery search.

- 107 of 108 learning sessions saved a location. The remaining writer embedded code blocks in its citation and the host declined publication. That reader fell back to discovery.
- 107 of 108 follow-ups reused an authenticated location, including 88 from delayed writes confirmed on the server. This counts source preparation before generation, including a subsequently rejected session. No previous answer text was reused.
- 207 answers included the literal function range and 205 included every supplied range verbatim. Literal copying alone cannot establish support for an explanation.
- The host charged 109 searches and 426 excerpt reads across 216 launches, with a six-unit limit per task. The feature workers made no additional tool calls. Main and no-Colony workers made 636 and 680 calls. The savings include the effect of preparing targeted source before generation and avoiding repeated context. This comparison does not isolate the causal contribution of memory alone.

## Design, audit and limits

Fresh GPT-6 Luna low sessions reran study 109's 72 fixed questions about 36 functions on six pinned Python package snapshots. Each question had two expressions. Six learning tasks preceded six distinct follow-ups per package. Every arm occupied each position once per question over three rotations. The snapshots, budgets and tasks were shared. Teams and working directories were isolated. A stopped 38-record pilot exposed delayed writes. No pilot records entered the rerun.

Two independent GPT-6.1 Sol medium grading streams reviewed all answers in separately shuffled 12-case batches. Each batch contained distinct questions. Reviewers saw the answer, question, expected outputs, source excerpts and verified observed lines. Arm labels, timing, usage, other grades and worker identities were withheld. One main answer mentioned a queued write, a possible clue to its origin. Strict scoring required completion, valid format, exact ordered outputs and both reviewers passing completeness, correctness and grounding. Pass disagreements were 2, 13 and 9 respectively.

The audit checked 648 worker sessions, 1,296 grades and 756 unique threads, replayed prepared inputs and regenerated the cost and interval summaries from the extracted bundle. One main publication committed between sessions. The audit tied the queued ID to the server timestamp and next counter, preserving the original zero immediate-publication flag. Grader usage of 3,644,257 input and 109,835 output tokens, previous question preparation, local parsing, retrieval and server work are separate from worker token totals. Waiting for delayed writes can add latency.

The task set is a rerun on known questions. It covers named Python functions, with no claim about general coding, edits or unseen repositories. Requests' external URL parser remained a gap on all six prepend_scheme_if_needed attempts. Some toolz answers used Python tuples or single quotes instead of JSON arrays and strings. Exact output on packaging was 30/36 versus 34/36 for no-Colony. Broader transfer needs a new holdout.

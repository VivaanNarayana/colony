# Multi-file follow-ups with bounded import preparation

The opt-in host used **44.2% fewer uncached tokens than main and 31.7% fewer than no-Colony** on multi-file follow-ups. Gross savings were 78.3% and 81.4%. The feature passed 49 of 60 attempts under independent blinded grading. All 360 worker sessions in the final run returned complete usage. There were 720 individual judgments and no replacements.

## Final comparison

| Measure | Feature | Main | No-Colony |
|---|---:|---:|---:|
| Multi-file reviewed passes | 49/60 | 29/60 | 28/60 |
| Multi-file exact outputs | 59/60 | 38/60 | 46/60 |
| Multi-file gross tokens | 751,034 | 3,461,454 | 4,028,947 |
| Multi-file uncached tokens | 145,834 | 261,136 | 213,527 |
| Multi-file model tool calls | 7 | 185 | 273 |
| Three-file chain reviewed passes | 19/24 | 8/24 | 12/24 |
| Three-file chain uncached tokens | 59,262 | 107,014 | 88,240 |
| Learning reviewed passes | 32/36 | 26/36 | 32/36 |
| All follow-up reviewed passes | 73/84 | 48/84 | 44/84 |
| Overall reviewed passes | 105/120 | 74/120 | 76/120 |
| Overall gross tokens | 1,859,441 | 6,387,702 | 7,059,927 |
| Overall uncached tokens | 295,672 | 510,180 | 408,650 |

Three-file chains are a subset of multi-file questions, which are a subset of follow-ups. The final run had 20 distinct multi-file questions, five times the previous evaluation’s four. Each question ran three times per arm.

| Scope | Baseline | Gross savings | Uncached savings (95% interval) | Reviewed accuracy difference (95% interval) |
|---|---|---:|---:|---:|
| Multi-file | Main | 78.3% | 44.2% (39.6 to 47.8) | +33.3 pp (+16.7 to +50.0) |
| Multi-file | No-Colony | 81.4% | 31.7% (26.6 to 35.7) | +35.0 pp (+28.3 to +43.3) |
| Three-file chains | Main | 81.2% | 44.6% (40.6 to 48.6) | +45.8 pp (+29.2 to +62.5) |
| Three-file chains | No-Colony | 84.0% | 32.8% (28.4 to 37.2) | +29.2 pp (+25.0 to +33.3) |
| Overall | Main | 70.9% | 42.0% (38.5 to 45.3) | +25.8 pp (+15.0 to +37.5) |
| Overall | No-Colony | 73.7% | 27.6% (22.5 to 32.5) | +24.2 pp (+15.0 to +34.2) |

Positive savings mean fewer feature tokens. Accuracy differences are feature minus baseline in percentage points. The feature used fewer uncached tokens in 59 of 60 matched multi-file attempts against main and 55 of 60 against no-Colony.

## What still went wrong

The host supplied 90 helper files in 57 multi-file attempts and spent 204 research units including searches and entry reads. In 56 attempts the worker needed no tool call. All 24 chains received both helpers and produced exact outputs. One worker still read a file on a chain. In the three attempts without prepared helpers, the words “capped change” in a trail question triggered the existing fresh-evidence check. The worker used ordinary reads. Those attempts remain in the results.

Of the 11 multi-file failures, one returned a wrong value. Ten returned exact values but failed review. Reviewers flagged missing source lines in five cases and incorrect or incomplete explanations in five. For example, two responses correctly compared codes for equality but claimed the last four characters of BLANK were BLANK instead of LANK.

On questions with two direct helpers, the feature passed 8/12 against main’s 9/12 and no-Colony’s 4/12. Learning tied no-Colony on reviewed passes but trailed on exact outputs, 32/36 against 34/36. The learning accuracy interval against no-Colony extends from −8.3 to +5.6 points. This sample cannot establish that learning alone stayed within the two-point margin.

## Why multi-file follow-ups cost more

In the [previous evaluation](definition-reuse-results.md), the feature spent 43,856 uncached tokens on 12 multi-file follow-ups. No-Colony spent 40,091. Extra input accounted for 3,545 of the 3,765-token difference. The first prompt contained the entry point. In all 12 cases the worker then read dependencies, and four workers listed files first. The largest avoidable cost was sending tool results back through the model after the first turn.

The [read-only host](task-mcp.md#preparing-direct-imports-for-follow-ups) can now prepare up to two helper files when a lookup is ineligible or declined. It follows explicit Python function imports in the bounded file list, including aliases. When the first helper calls a second, that file can use the remaining slot. Each helper costs a research unit. After the search, entry read and two helpers, at least two units remain for unresolved questions. The host validates current source and records the reads for replay. It neither executes the code nor publishes imported entry points as standalone definitions. The option is off by default.

## Why a second run was necessary

[Direct imports only](https://github.com/VivaanNarayana/colony/commit/84d87653e13d1725fda90b151f0a0aca699b66e4) reduced multi-file gross tokens by 64.5% against main and 72.1% against no-Colony. Uncached savings were 36.5% and 21.6%. On all 34 direct cases with complete usage, the feature worker answered without calling tools. All 12 three-file chains still needed a read. Those chains cost 49,495 uncached tokens against no-Colony’s 44,169, a 12.1% overrun. That result prompted the second hop.

This exploratory run used 48 questions in four repositories covering ceramics, mail, canvas operations and orchards. It had 432 worker attempts and 864 blinded judgments. Two no-Colony attempts on the same mailbox question ended with provider errors and incomplete usage. Both counted as failures. Cost comparisons retained 142 matched trios overall and 46 on multi-file questions. Reviewed multi-file passes were 42/48 for the feature, 28/48 for main and 27/48 for no-Colony. Removing that question across all three rotations and arms gives 41/45, 25/45 and 27/45. The second run used new repositories and questions. The two studies cannot isolate the size of the second hop’s effect on identical tasks.

## Evaluation design

The final run compared [two-hop preparation](https://github.com/VivaanNarayana/colony/commit/16fc9c96438593b32697604b0ad54815f7584711), [main](https://github.com/VivaanNarayana/colony/commit/cc8cdcd179541610d5a53c25b85f49188ccfaaf0) and repository tools alone. The feature used its opt-in definition host for learning and reuse. Main used its own adapter. Workers used GPT-6 Luna at low effort with the same six-unit research allowance. Native gross tokens are input plus output. Uncached tokens subtract cached input. Grading tokens and local computation are separate.

Four small Python repositories covered aquarium care, library operations, a game show and trails. Each had three learning questions, a related follow-up, a changed definition and five multi-file follow-ups. The last five covered a changed entry point, two direct helpers, an alias and two three-file chains. We checked 120 reference calls before the run. Each arm used fresh history per repository and rotation, with each arm in each position once per question across three rotations.

GPT-6.1 Sol and GPT-6.2 Sol independently graded shuffled anonymous answers against the question, reference, source snapshot and observed evidence. They received no arm labels, token totals, worker identities or other reviews. Each batch contained distinct questions. Reviewers ignored incidental workflow comments. A pass required completion, valid format, exact ordered outputs including types, and both reviewers accepting completeness, correctness and source support. All attempts count for accuracy. If usage is incomplete, the matched trio is excluded from token comparisons only.

The targets were at least 10% gross savings, no increase in uncached use and at most two percentage points of reviewed accuracy loss against either baseline. Paired 95% intervals use 20,000 bootstrap samples of questions within each repository, keeping rotations together. This diagnostic measures the entire host configuration. The small repositories and repeated questions limit generalization to larger projects, other languages and arbitrary imports. It is separate from the four-arm release protocol.

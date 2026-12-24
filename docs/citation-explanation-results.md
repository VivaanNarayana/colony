# Citation and explanation accuracy

The opt-in definition host passed **160 of 180** attempts under blinded review. Main passed 98 and no-Colony passed 109. Across all tasks, the feature used 72.2% fewer gross tokens and 39.4% fewer uncached tokens than main. Against no-Colony it used 76.9% fewer gross tokens and 25.6% fewer uncached tokens.

## Did the citations and explanations improve?

All 89 returned multi-file answers from the feature cited the required lines. One additional attempt received no answer. Of 77 multi-file answers with exact output, **76 passed review**. The remaining answer described a helper as receiving normalized values when the caller actually passed the original strings. The earlier study had 10 review failures among 59 exact multi-file answers.

| Final run | Feature | Main | No-Colony |
|---|---:|---:|---:|
| All reviewed passes | 160/180 (88.9%) | 98/180 (54.4%) | 109/180 (60.6%) |
| All exact outputs | 166/180 | 114/180 | 135/180 |
| Full citation ranges | 178/180 | 113/180 | 111/180 |
| Exact outputs rejected in review | 6/166 | 16/114 | 26/135 |
| Reviewed learning passes | 51/54 | 38/54 | 46/54 |
| Reviewed follow-up passes | 109/126 | 60/126 | 63/126 |
| Reviewed multi-file passes | 76/90 (84.4%) | 31/90 (34.4%) | 34/90 (37.8%) |
| Multi-file exact outputs | 77/90 | 39/90 | 52/90 |
| Full multi-file citations | 89/90 | 31/90 | 28/90 |
| Exact multi-file outputs rejected in review | 1/77 | 8/39 | 18/52 |

Full citation coverage checks the ranges in the answer itself. It requires valid bare path ranges covering every nonblank reference line, including import bindings. The two misses on the feature were the absent answer and a citation with commentary appended to the right range. This diagnostic is stricter than the review rubric. A shorter span can justify a claim. Full coverage also cannot establish whether an explanation follows from the code.

## Savings and uncertainty

| Scope | Baseline | Gross savings | Uncached savings (95% interval) | Reviewed accuracy difference (95% interval) |
|---|---|---:|---:|---:|
| Overall | Main | 72.2% | 39.4% (34.7 to 43.5) | +34.4 pp (+23.9 to +45.0) |
| Overall | No-Colony | 76.9% | 25.6% (18.6 to 32.0) | +28.3 pp (+18.9 to +37.2) |
| Multi-file | Main | 80.1% | 41.9% (36.0 to 46.6) | +50.0 pp (+36.7 to +63.3) |
| Multi-file | No-Colony | 84.7% | 32.0% (23.3 to 39.5) | +46.7 pp (+35.6 to +57.8) |

Positive savings mean fewer feature tokens. Accuracy differences are feature minus baseline in percentage points. Savings held in all three rotations. On 89 multi-file comparisons, gross usage was lower in every pair and uncached usage was lower in 87 pairs against each baseline. The feature made no model-initiated tool calls on follow-ups. Multi-file preparation still cost 324 host research units across the 90 attempts.

| Matched totals | Feature | Main | No-Colony |
|---|---:|---:|---:|
| Overall gross | 2,438,284 | 8,758,032 | 10,569,538 |
| Overall uncached | 465,993 | 768,874 | 626,490 |
| Multi-file gross | 907,656 | 4,568,753 | 5,918,230 |
| Multi-file uncached | 228,360 | 393,169 | 336,003 |

## Remaining limitations

- Multi-file exact-output accuracy was **85.6%**, below the prior catalog’s 98.3%. The questions differ across runs. On this catalog the feature still exceeded both baselines. Twelve multi-file responses had incorrect outputs, one had an incorrect explanation despite exact outputs and one attempt was blocked. String slicing was the main source of wrong values. In all three rotations the worker selected HRA from THREAD at indices 1, 3 and 5. The correct letters are HED. Some responses also included intermediate values in the final result array.
- Across all tasks, six exact answers failed review. Explanations misstated operation order, thresholds, rounding or slice defaults. For instance, a stride of two was explicitly specified in the source but described as the default.
- On learning alone, uncached savings versus no-Colony were 12.3% with a 95% interval of −2.1% to +25.8%. The reviewed pass rate difference was +9.3 points with an interval of −3.7 to +22.2. Learning alone remains too uncertain to establish both targets.
- The provider rejected the second feature attempt on the museum routing question before emitting an answer or usage. It counted as a failure, with no retry. Cost totals use 179 matched trios overall and 89 on multi-file tasks. Removing the entire question from all arms and rotations gives multi-file passes of 74/87, 29/87 and 33/87 respectively. Uncached savings then become 43.9% versus main and 34.4% versus no-Colony.

## What changed

In the [previous evaluation](multi-file-followups.md), 10 of 59 multi-file answers with exact outputs failed review. Five missed supporting import or return lines and five had incomplete or incorrect explanations. The worker could see the source but had to reconstruct each citation from separate fields. Seeing the right lines did not ensure the answer cited them.

The [opt-in definition host](task-mcp.md#source-ranges-and-explanations) now places a copyable range beside each verified complete source page. It asks for the rule once, each call’s actual intermediate values in execution order and a check of arithmetic, slicing and types before copying final values. The prompt tells the worker to answer directly if all dependencies are present. Missing helpers still require research. Original evidence records, the six-unit allowance and the grading criteria are unchanged. The host never edits a generated answer.

Offline replay of 102 previous prepared prompts matched all 192 pages and all recorded research events. On the 57 multi-file prompts with prepared helpers, every range matched the source span. This check verifies formatting and replay only.

## Pilot and final evaluation

The [first prompt version](https://github.com/VivaanNarayana/colony/commit/a2dbd0912f848e267f56ebc0f1dbd0c2cb38ba12) told workers to check values against RESULTS. Some interpreted this as a request to look for external results. After seeing unnecessary reads in the first block, we stopped scheduling additional blocks and kept the two started blocks as a separate pilot. Eight of ten multi-file feature attempts made additional calls. Two workers cited denied reads in place of a helper’s source. The feature passed 7/10 versus 5/10 for main and 3/10 for no-Colony, but spent 7.9% and 32.9% more uncached tokens respectively. These 60 worker attempts and 120 blinded reviews are excluded from the final evaluation.

The [final version](https://github.com/VivaanNarayana/colony/commit/5ebf62669e9be1ed818ea071ad2aef41728f7a48) clarifies when to answer without further calls. Both exposed repositories were replaced before freezing the final catalog. The other four had no pilot sessions. All 60 questions were fresh, with 180 reference calls checked against their source snapshots. Tasks covered podcast editing, a plant nursery, orchestral timing, museum routing, weaving and baking. Each repository had three learning questions, a related follow-up, a changed definition and five multi-file follow-ups. These included one changed entry point, two directly imported helpers, an alias and two three-file chains.

Workers used GPT-6 Luna at low effort. We compared the opt-in host, [main’s adapter](https://github.com/VivaanNarayana/colony/commit/cc8cdcd179541610d5a53c25b85f49188ccfaaf0) and repository tools alone. Each question appeared once in each position for each arm across three rotations. History started empty per repository, arm and rotation.

GPT-6.1 Sol and GPT-6.2 Sol independently reviewed anonymous answers in separately shuffled batches of ten distinct questions. They saw the question, answer, current source, observed ranges and reference outputs. They did not receive arm labels, usage, identities or the other review. Incidental comments about the worker’s workflow were outside the rubric. A pass required completion, valid format, exact ordered outputs with correct types and both reviewers accepting completeness, correctness and grounding. A disagreement failed the answer.

Gross tokens are native input plus output. Uncached tokens subtract cached input. Review costs and local processing are separate. Token savings use ratios of matched totals, including incorrect answers. Paired 95% bootstrap intervals use 20,000 samples of questions within each repository, keeping rotations together. Targets were at least 10% gross savings, no increase in uncached tokens and at most a two-point loss in reviewed accuracy against each baseline. This is a three-arm diagnostic with small Python repositories. The results describe the complete host configuration. Comparisons with prior catalogs are descriptive because the tasks differ.

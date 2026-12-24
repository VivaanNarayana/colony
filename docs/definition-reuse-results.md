# Definition reuse and learning accuracy

The opt-in [definition host](task-mcp.md#definition-readers-and-imported-entry-points) used fewer gross and uncached tokens than both baselines in this three-way diagnostic. The feature passed 91 of 108 reviewed attempts. Main passed 66 and no-Colony passed 72.

## What changed

In the preceding study, the feature used 11.2% more uncached tokens than no-Colony on follow-ups. The 30 ineligible lookups accounted for 16,699 of the 21,762 extra tokens. Learning also lost six net reviewed passes against no-Colony. Some workers misapplied boundaries or returned Python lists with single quotes inside the required JSON declaration.

The host now keeps the lookup first. For eligible requests with no usable match it can charge a search and a read before starting the worker. It revalidates read-only evidence without giving the worker publication rights. The new prompt asks the worker to trace each example, check intermediate values and types, and serialize nested strings as JSON. The host supplies small imported entry points as partial evidence and requires dependency reads. No source execution or answer rewriting was added.

## Fresh comparison

The tested commits were [e3e903cf](https://github.com/VivaanNarayana/colony/commit/e3e903cf3be4a8151a86f88bbf7d97de88ca0a1e) and [main cc8cdcd1](https://github.com/VivaanNarayana/colony/commit/cc8cdcd179541610d5a53c25b85f49188ccfaaf0). No-Colony had repository tools only. Each condition used GPT-6 Luna at low effort with a six-unit research budget. The feature used an opt-in host for both learning and reuse. Main used its own adapter. These comparisons cover the whole configuration. They do not separate the effects of memory, source preparation and guidance.

| Measure | Feature | Main | No-Colony |
|---|---:|---:|---:|
| Reviewed learning | 36/48 | 24/48 | 31/48 |
| Reviewed reuse | 55/60 | 42/60 | 41/60 |
| Exact ordered outputs | 100/108 | 72/108 | 80/108 |
| Gross tokens | 1,752,645 | 4,857,880 | 5,328,332 |
| Uncached tokens | 268,528 | 462,680 | 334,669 |
| Reuse uncached tokens | 153,811 | 248,317 | 186,748 |

Gross savings were 63.9% against main and 67.1% against no-Colony. Uncached savings were 42.0% and 19.8%. Gross counts input plus output. Uncached subtracts native cached input. Host research consumed two units for each of 48 learning and 40 fallback attempts. The other 20 follow-ups used verified lookup evidence without a confirmation read.

One feature learning session reconnected after a stream error. It returned an answer but lacked complete usage accounting. It failed the completion gate. All 324 attempts count for accuracy. Token totals use 107 complete matched trios, including all 60 reuse trios. No worker was replaced.

## What the data supports

We used 36 fresh questions across four small Python repositories covering parcel shipping, playback, text formatting and league standings. Each ran in three rotations, with a clean history per condition, repository and rotation. Two independent model graders, GPT-6.1 Sol and GPT-6.2 Sol, received shuffled anonymous inputs. A pass required completion, valid output, exact values and both graders accepting completeness, correctness and grounding. The graders ignored incidental workflow comments. This was a custom three-arm study, separate from the four-arm release protocol.

Paired bootstrap intervals used 20,000 samples of questions within repositories with all rotations kept together. Against no-Colony, the 95% interval for reuse uncached savings was 9.2% to 24.9%. The learning accuracy difference was +10.4 percentage points, with a 95% interval from −8.3 to +27.1. Overall accuracy improved on this sample. Learning alone remains too uncertain to rule out a two-point loss against no-Colony.

On the 12 multi-file follow-ups, the feature used 9.4% more uncached tokens than no-Colony while passing 11 versus five. That subset still warrants attention. Seven of the feature's nine exact answers rejected by reviewers had incorrect or incomplete citations. The new catalog differs from the previous study and the measured gains should not be generalized to larger repositories without further evidence.

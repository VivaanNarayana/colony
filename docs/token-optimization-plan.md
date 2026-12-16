# Reduce reader token use while preserving answer accuracy

Start from [the evaluator merge](https://github.com/VivaanNarayana/colony/commit/3c1e495c6da35a50e3fb8d3cc3153912ee66c85f) on `feat/accuracy-preserving-token-optimization`. Keep the [contract 49 evaluator](token-evaluations.md), prompts, grading rules and budgets fixed. Make the first change in the task server. Leave ranking, publication and the evaluator untouched for this experiment.

## Why start with a lookup miss?

The December 15 development run used GPT-6 Luna low on 28 repeated questions across four rotations. Three rotations stopped early. Supplemental sessions covered the remaining slots without replacing failed attempts. These observations guide development. A fresh run will determine whether to ship.

- Across 111 measurable memory-on/off pairs, memory used 1.23% more gross tokens and 8.14% fewer uncached input plus output tokens. The 24 learning pairs saved 134,979 gross tokens. The 87 measurable reader pairs consumed 190,305 extra gross tokens.
- Of 87 completed candidate readers, 32 received an initial `no_relevant_trail` miss. In 28 of those 32, the full worker tool sequence was `fixture_files` followed by `read`. Check whether the worker can get the same authorized names during initialization. Do not assume the listing is redundant until the scopes match.
- The candidate passed 31 of 112 cases, memory disabled passed 29, main passed 35 and vanilla passed 36. Only two candidate readers qualified for verified reuse. A shorter incorrect answer or a skipped source check is a regression.

## First experiment — make discovery cheaper after a miss

1. **Reproduce the extra call.** Add paired tests in [initial lookup](../tests/test_task_initial_lookup.py) and [startup files](../tests/test_task_startup_files.py). Use a populated store with an unrelated finding, a read-only follow-up and a small authorized file set. Compare a genuine miss, empty store, validated hit, unavailable lookup and revoked access. Record the delivered names, startup charge, remaining units and evidence observed by the worker.
2. **Change one route.** Trace `prepare_initial_lookup`, `_initialization_instructions` and `_prepare_startup_instructions` in [task_mcp.py](../src/colony/task_mcp.py). After an accepted, explicit no-match result, allow the existing [StartupFiles](../src/colony/task_startup.py) path to offer a bounded list once. Keep the store marked populated. Recheck current authorization, scope and budget at delivery. Apply identical eligibility rules to every caller. Never branch on benchmark IDs, oracle labels or arm names.
3. **Preserve the evidence contract.** Charge the existing listing unit exactly once and leave enough budget for a source read. Reuse existing byte limits and receipts. If the scope is incomplete, access changed, delivery is uncertain or the list does not fit, preserve the current fallback and accounting. A filename or lookup miss proves no source fact. Keep explicit lookup, search, refresh and reads available.
4. **Test the causal hypothesis.** Compare candidate with pinned main across the full schedule. Separately inspect matched misses. Count list-then-read sequences, physical tool calls, charged units, prompt bytes and gross tokens per reader. Check whether added startup text moves cost to other cases. Revert the change if it saves calls without reducing total gross usage or harms quality.

## Second experiment — remove repeated reads only with complete evidence

Decide on this independently after measuring the first change. Trace the 16 recorded candidate reader hits through current-source validation, prior publication quality, delivered coverage and subsequent reads. Identify why only two qualified. Separate stale or insufficient evidence, incorrect answers and avoidable rereads.

If complete, current evidence was actually delivered twice, reuse the existing validated source spans and citations in [task_mcp.py](../src/colony/task_mcp.py). Preserve independent validation of saved claims. Request missing dependencies through the existing [read path](../src/colony/task_reads.py). Keep explicit refresh and changed-file reads intact. Defer ranking changes until misses have been classified. Drop this experiment if the observed failures require additional evidence or better reasoning.

## Validation and release decision

Run the following from an installed development checkout with the local models and tokenizer configured. Exercise transport, revocation, aliases, partial and stale evidence, repeated initialization and budget exhaustion. Run the full suite before the release evaluation.

```sh
python -m pytest -q tests/test_task_initial_lookup.py tests/test_task_startup_files.py tests/test_task_routing_transport.py tests/test_task_batch_reads.py tests/test_task_lookup_rendering.py
python -m pytest -q tests/token_evaluations/test_four_arm.py tests/token_evaluations/test_accuracy.py tests/token_evaluations/test_repetitions.py
python -m pytest -q
python -m ruff check .
git diff --check
```

Use the short and expanded catalogs for development. Freeze the candidate before authoring new private sequences, exclude exposed catalogs and verify each ordered label independently. Use the [balanced report](token-evaluations.md) with four fresh offsets, isolated stores, identical host settings, GPT-6 Luna low and two independent label-masked GPT-6.1 Sol medium reviewers per rotation. Include learning, misses, failures, publications and all cached input. Keep unknown counts unknown. Preserve partial runs and exclude them from qualification.

| Decision | Evidence required |
| --- | --- |
| Protect accuracy first | Review every paired loss against main and memory disabled for exact results, completion, correctness and grounding. Block on a new regression or unresolved concern. Require the evaluator's full quality gates in every rotation. Keep the original verdicts, including disagreements. |
| Ship a runtime improvement | Require four uninterrupted rotations with candidate acceptance against main, positive total gross savings and no increase in uncached input plus output in each rotation. Check reader and learning costs separately. Reject a gain driven by one workload or a single outlier. |
| Credit persistent memory | Separately require qualified savings against memory disabled in every rotation, including positive savings on verified reader pairs. Report each metric separately. |
| Describe end-to-end value | Compare candidate with vanilla on the same questions. Report exact matches, full passes, unresolved cases, gross, cached input, uncached input plus output and time. Keep this comparison separate from the incremental effect of memory. |

If accuracy remains too low to qualify, publish the diagnostic results and stop the rollout. Keep the evaluator fixed and investigate the failing examples before further compression.

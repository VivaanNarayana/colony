# Answer-first task memory

This is an opt-in Python host policy. Existing MCP clients keep their existing publication flow. Use a distinct history for each authorized team and repository, clear it on access changes and replay only successful receipts from the same host. Keep up to 256 recent entries. Never pass a history supplied by a worker or derived from expected answers.

For functions inside larger modules, see the [module range host](task-mcp.md#cited-functions-within-python-modules).
The following steps describe the original standalone-file policy.

1. Construct an ordinary writable TaskMCP with answer_first=True. Keep the evidence session alive through task completion. The public tools omit publication. Freeze the final response before calling finish_definition with the decoded facts and sources. Only call this on a successfully completed structured response.
2. Send the frozen answer regardless of the save outcome. Keep published_definition only when present. Never append a receipt to the answer. A save contains a source locator for a named Python function. It does not attest to the worked examples or persist their values. A single complete observed file and corresponding full citation are required. Imports, missing bindings, multiple pages and ambiguous operations cause abstention.
3. Supply prior_definitions to a read-only TaskMCP and call prepare_initial_lookup before startup. A single operation from the question must match an unambiguous earlier definition for implicit lookup. A receipt only authorizes a lookup attempt. The usual team and repository checks, matching publication ID, current hash and complete evidence still govern delivery. When a lookup is declined, use normal source discovery.

The controlled diagnostic uses the task adapter's private definition channel. The suppress condition runs the same writer without saving. Neither condition changes the public answer schema. Measure activation separately from hits, count all writer costs and review original answers blind. Run explicit, implicit, unrelated, ambiguous and changed-source probes before native collection. Keep post-activation effectiveness unmeasured if no positive case activates. These diagnostic conditions do not change the natural benchmark defaults.

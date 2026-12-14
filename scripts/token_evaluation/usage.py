"""Prospective evaluator accounting; historical shared-reader behavior is unchanged."""

from colony.product_value import native_usage as _shared_native_usage


def native_usage(path):
    """Retain validated input/output subtotals even when a receipt is incomplete.

    These are known components, not a complete total. The shared reader's
    usage_complete/native_finished flags remain authoritative; missing fields,
    failed turns and malformed streams never become complete through this adapter.
    Cached input is already part of input, and auxiliary counters are not added.
    """
    parsed = _shared_native_usage(path)
    known = parsed["known_usage"]
    return {**parsed, "known_usage": {
        **known, "gross_tokens": known["input_tokens"] + known["output_tokens"],
    }}


def matched_task_usage(rows, fields):
    """Pair every attempt without imputing missing usage or crediting cache hits as reads."""
    indexed = {(r['arm'], r['workload'], r['task']): r for r in rows}

    def details(row):
        return {'usage': row['known_usage'] if row['usage_complete'] else None,
                'prompt_sha256': row.get('prompt_sha256'),
                'model_calls': row['activity']['physical_mcp_calls'],
                'messages': row['agent_messages'],
                'read_overlap': row.get('read_overlap')}

    pairs = []
    for (arm, workload, task), row in indexed.items():
        if arm == 'colony':
            continue
        candidate = details(indexed['colony', workload, task])
        baseline = details(row)
        delta = None
        if candidate['usage'] is not None and baseline['usage'] is not None:
            delta = {k: candidate['usage'][k] - baseline['usage'][k] for k in fields}
        pairs.append(dict(workload=workload, task=task, baseline_arm=arm, candidate=candidate, baseline=baseline,
                          delta=delta, no_model_calls=not (candidate['model_calls'] or baseline['model_calls']),
                          cache_changed=delta['cached_input_tokens'] != 0 if delta else None))
    return pairs

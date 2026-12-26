"""Prospective evaluator accounting; historical shared-reader behavior is unchanged."""

import json

from colony.product_value import FIELDS, MAX_BYTES, _native_usage_bytes
from colony.product_value import native_usage as _shared_native_usage
from colony.report_io import bounded_bytes, decode


def turn_breakdown(path):
    """Validated native turns, never inferred generations. No content or identifiers."""
    raw = bounded_bytes(path, MAX_BYTES)
    totals = _native_usage_bytes(raw)
    turns = []
    for line in raw.decode("utf-8").splitlines():
        event = decode(line)
        if event["type"] not in ("turn.completed", "turn.failed"):
            continue
        usage = event.get("usage") or {}
        row = {field: usage.get(field) for field in FIELDS}
        i, c, o = (row[field] for field in FIELDS)
        gross = i + o if i is not None and o is not None else None
        turns.append(dict(row, status=event["type"], gross_tokens=gross,
                          uncached_input_plus_output=gross - c if gross is not None and c is not None else None))
    return {"usage_complete": totals["usage_complete"], "turns": turns}


def message_counts(events):
    """Classify messages before the last without changing answer selection or token accounting."""
    texts = [e['item']['text'] for e in events if e.get('type') == 'item.completed'
             and e.get('item', {}).get('type') == 'agent_message']
    interim = dict(empty=0, placeholder=0, other=0)
    for text in texts[:-1]:
        if not text.strip():
            interim['empty'] += 1
            continue
        try:
            value = json.loads(text)
        except (ValueError, RecursionError):
            value = None
        if value == {'facts': [], 'sources': []}:
            interim['placeholder'] += 1
        else:
            interim['other'] += 1
    return len(texts), interim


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
                'interim_messages': row['interim_messages'],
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
                          cache_changed=delta['cached_input_tokens'] != 0 if delta else None,
                          both_below_15000=(max(candidate['usage']['gross_tokens'],
                                                baseline['usage']['gross_tokens']) < 15_000 if delta else None)))
    return pairs


def matched_totals(pairs, fields):
    """Separate cache effects on small pairs. Never treat an unknown cost as zero."""
    def totals(group):
        return {'pairs': len(group), **{
            side: {key: sum(p[side]['usage'][key] for p in group) for key in fields}
            for side in ('candidate', 'baseline')}}

    result = {}
    for arm in sorted({p['baseline_arm'] for p in pairs}):
        selected = [p for p in pairs if p['baseline_arm'] == arm]
        complete = [p for p in selected if p['delta'] is not None]
        result[arm] = dict(incomplete_pairs=len(selected) - len(complete), complete=totals(complete),
                           both_below_15000=totals([p for p in complete if p['both_below_15000']]))
    return result

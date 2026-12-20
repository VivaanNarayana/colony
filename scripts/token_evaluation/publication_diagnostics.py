"""Optional host metadata. Never input to semantic grading or performance acceptance."""
import hashlib
import json
import re
from pathlib import Path

# The observer hashes the ordered list of names and schemas, without descriptions.
# Recognize only this exact catalog. Never infer visibility from the remaining units.
_RESEARCH_ONLY_SCHEMA = json.dumps([{'name': 'research', 'inputSchema': {
    'type': 'object', 'title': 'researchArguments', 'properties': {}}}],
    sort_keys=True, separators=(',', ':')).encode()
_RESEARCH_ONLY = hashlib.sha256(_RESEARCH_ONLY_SCHEMA).hexdigest()


def _catalog_refresh(events):
    """Require ordered, complete catalog observations on both sides of a notification."""
    previous = None
    notified = False
    changed = None
    pending = []
    for entry in events:
        kind = entry['event']
        if kind in ('catalog_size', 'schema_size'):
            pending.append(entry)
        elif kind == 'tool_catalog':
            if ([e['event'] for e in pending] != ['catalog_size', 'schema_size']
                    or entry['after_notification'] != notified):
                return None
            schema = pending[1]['sha256']
            if schema == _RESEARCH_ONLY and (entry['publish_present']
                                              or pending[1]['bytes'] != len(_RESEARCH_ONLY_SCHEMA)):
                return None
            if notified:
                changed = {'schema_changed': previous != schema, 'research_only': schema == _RESEARCH_ONLY}
            elif previous is not None:
                return None
            previous, notified, pending = schema, False, []
        elif pending or (kind == 'initialization_size' and previous is not None):
            return None
        elif kind == 'tools_list_changed':
            if notified or previous is None:
                return None
            notified = True
    return None if pending or notified else changed


def observer_path():
    return Path(__file__).resolve().parents[1] / 'native_host_trace.py'


def trace_path(root, identity):
    return Path(root) / 'control' / (identity + '.publication.jsonl')


def _read(path):
    try:
        if path.is_symlink() or path.stat().st_size > 1 << 20:
            return None
        with path.open('rb') as stream:
            raw = stream.read((1 << 20) + 1)
        return raw if len(raw) <= 1 << 20 else None
    except OSError:
        return None


def trace_hash(path):
    raw = _read(path)
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def _partial_observation(lines):
    """Recover only observed metadata, never a completed-task or abstention claim."""
    schemas = {
        'tool_catalog': {'publish_present', 'after_notification'},
        'tools_list_changed': set(),
        'source_read': {'reference_returned'},
        'publication_attempt': set(),
        'publication_outcome': {'tool_error', 'stored', 'queued'},
    }
    if len(lines) > 256:
        raise ValueError('Too many metadata events')
    referenced = notified = refreshed = False
    attempts = outcomes = 0
    first_catalog = None
    wire = {}
    events = []
    for line in lines:
        value = json.loads(line)
        if not isinstance(value, dict) or not isinstance(value.get('event'), str):
            raise ValueError('Invalid metadata event')
        events.append(value)
        event = value['event']
        if event in {'initialization_size', 'catalog_size', 'schema_size'}:
            if (set(value) != {'event', 'bytes', 'sha256'} or type(value['bytes']) is not int
                    or not 0 <= value['bytes'] <= 2**22 or not isinstance(value['sha256'], str)
                    or not re.fullmatch('[a-f0-9]{64}', value['sha256'])):
                raise ValueError('Invalid size observation')
            wire.setdefault(event.removesuffix('_size'), []).append(value['sha256'])
            continue
        keys = schemas.get(event)
        if (keys is None or set(value) != keys | {'event'}
                or any(type(value[k]) is not bool for k in keys)):
            raise ValueError('Invalid metadata fields')
        if event == 'source_read':
            referenced |= value['reference_returned']
        elif event == 'tools_list_changed':
            notified, refreshed = True, False
        elif event == 'tool_catalog':
            if first_catalog is None and not value['after_notification'] and not notified:
                first_catalog = value['publish_present']
            if value['after_notification'] and not notified:
                raise ValueError('Missing notification')
            refreshed |= value['after_notification'] and value['publish_present']
        elif event == 'publication_attempt':
            attempts += 1
        elif event == 'publication_outcome':
            outcomes += 1
            if outcomes > attempts:
                raise ValueError('Missing attempt')
    return {
        'status': 'partial_metadata', 'summary_present': False,
        'catalog_refresh': _catalog_refresh(events),
        'initial_publish_listed': first_catalog,
        **({'wire_sha256': wire} if wire else {}),
        'tool_publication_activity': 'attempt_observed' if attempts else 'no_attempt_observed',
        'observed': {'referenced_read': referenced, 'refreshed_with_publish': refreshed,
                     'publication_attempts': attempts, 'publication_outcomes': outcomes},
    }


def observation(root, identity, expected):
    unavailable = {'status': 'unavailable', 'tool_publication_activity': 'unobserved', 'catalog_refresh': None,
                   'model_visible_catalog': 'unobserved',
                   'abstention_reason': 'unobserved'}
    path = trace_path(root, identity)
    raw = _read(path)
    if not expected or raw is None or hashlib.sha256(raw).hexdigest() != expected:
        return unavailable
    try:
        lines = raw.decode('utf-8').splitlines()
        if not 1 <= len(lines) <= 257:
            return unavailable
        value = json.loads(lines[-1])
        if isinstance(value, dict) and value.get('event') != 'summary':
            # An abrupt host shutdown can leave valid, hash-bound events without
            # a final summary. Unknown/malformed events fail closed. No source,
            # eligibility, pending-count or model-decision inference is made.
            return {**unavailable, **_partial_observation(lines), 'sha256': expected}
        statuses = {'not_eligible', 'no_referenced_read', 'ready_refresh_unobserved',
                    'refreshed_with_publish_no_attempt', 'attempted_with_receipt',
                    'attempted_outcome_unobserved'}
        if (not isinstance(value, dict) or value.get('event') != 'summary'
                or value.get('contract') != 'colony.host-publication-trace/1'
                or value.get('status') not in statuses or type(value.get('eligible')) is not bool
                or any(type(value.get(k)) is not int or value[k] < 0
                       for k in ('attempts', 'metadata_dropped', 'pending_requests'))
                or value.get('model_visible_catalog') != 'unobserved'
                or value.get('abstention_reason') != 'unobserved'):
            return unavailable
        details = _partial_observation(lines[:-1])
        wire = details.get('wire_sha256')
        # Never forward arbitrary diagnostic text into reports or reviewer packets.
        return {**unavailable, 'status': ('incomplete_metadata' if value['metadata_dropped']
                                         else value['status']),
                'tool_publication_activity': 'attempt_observed' if value['attempts'] else 'no_attempt_observed',
                'catalog_refresh': (None if value['metadata_dropped'] or value['pending_requests']
                                    else details['catalog_refresh']),
                **({'wire_sha256': wire} if wire else {}),
                **({'initial_publish_listed': details['initial_publish_listed'], 'observed': details['observed']}
                   if not value['metadata_dropped'] else {}),
                'attempts': value['attempts'], 'eligible': value['eligible'],
                'pending_requests': value['pending_requests'], 'sha256': expected}
    except (OSError, ValueError, TypeError, RecursionError):
        return unavailable


def host_publication(record):
    """Report the bound terminal decision independently of model tool telemetry."""
    if record['outcome'] == 'rejected' and record['receipt'].get('reason') in (
            'invalid_envelope', 'invalid_decision', 'invalid_citation_format'):
        decision = 'invalid'
    else:
        decision = 'skip' if record['decision'] is None else 'save'
    return {'decision': decision, 'outcome': record['outcome'], 'reason': record['receipt'].get('reason')}

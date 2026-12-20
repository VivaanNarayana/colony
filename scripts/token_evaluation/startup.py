"""Validate host startup accounting independently of native tool events."""
import hashlib
import json
import re
from pathlib import Path

RECORD_SUFFIXES = {'adapter': '.startup.adapter.jsonl', 'wire': '.startup.wire.json'}
STARTUP_RECEIPT = 'colony.startup-file-evaluation/4'
# The older label remains in use on previously released targets.
SOURCE_PREFIX = 'Cite supplied lines. Task paths: '
HINT_PREFIXES = ('Task paths: ', 'read(batch): ', SOURCE_PREFIX)


def enabled(protocol, arm='colony'):
    target = {'colony': 'target', 'memory_disabled': 'target', 'main': 'main_target'}.get(arm)
    return target is not None and protocol.get(target, {}).get('startup_file_list') is True


def paths(root, identity):
    return {kind: Path(root) / 'control' / (identity + suffix)
            for kind, suffix in RECORD_SUFFIXES.items()}


def scope_json(files):
    return json.dumps(list(files), separators=(',', ':'), ensure_ascii=True)


def sha256(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _reader_instructions(scope, remaining, completed):
    # Rebuild the ordered labels from the authorized inventory, never from page text.
    guidance = 'Trace has gaps. Check missing evidence.'
    if completed:
        paths = json.loads(scope)
        if not set(completed).issubset(paths):
            raise ValueError('Startup file accounting: unknown reader path')
        scope = json.dumps({p: 'read' if p in completed else 'other' for p in paths}, separators=(',', ':'))
        guidance = 'Cite reads. Refresh only for changes since capture.'
    return f'Task paths: {scope} End files. {remaining} left. {guidance}'


def _writer_instructions(scope, remaining):
    return f'Task paths: {scope} End files. {remaining} left. Caller trace supplied. Read gaps only.'


def _validate_probe(probe):
    allowed = {'empty', 'present', 'transient', 'unauthorized', 'invalid_response',
               'deadline', 'invalidated', 'unavailable'}
    _require(isinstance(probe, dict) and set(probe) == {'version', 'route', 'elapsed_ms', 'attempts'}
             and type(probe['version']) is int and probe['version'] == 1
             and probe['route'] in ('terminal', 'ordinary') and type(probe['elapsed_ms']) is int
             and probe['elapsed_ms'] >= 0, 'invalid writer probe')
    attempts = probe['attempts']
    _require(isinstance(attempts, list) and 1 <= len(attempts) <= 2
             and all(isinstance(s, str) and s in allowed for s in attempts)
             and (len(attempts) == 1 or attempts[0] == 'transient')
             and (probe['route'] != 'terminal' or attempts[-1] == 'empty'), 'invalid writer probe outcome')


class StartupJournal:
    def __init__(self, path, files):
        self.path = path
        self.identity = path.name.removesuffix(RECORD_SUFFIXES['adapter'])
        self.scope = scope_json(files)
        self.charged = self.initialized = False

    def _record(self, value):
        row = {**value, 'contract': STARTUP_RECEIPT, 'attempt_id': self.identity}
        with self.path.open('a' if self.charged else 'x', encoding='utf-8') as stream:
            stream.write(json.dumps(row, separators=(',', ':')) + '\n')

    def charge(self, receipt):
        if self.charged or self.initialized:
            raise ValueError('Duplicate or late startup receipt')
        self._record({'event': 'charge', 'receipt': receipt})
        self.charged = True
        self.remaining = receipt['remaining_units']

    def initialize(self, instructions, *, reader_remaining=None, completed_paths=(), source_remaining=None,
                   writer_probe=None, writer_remaining=None, preview_decline=None):
        if not self.initialized:
            hint_present = instructions.startswith(HINT_PREFIXES)
            extra = {}
            if preview_decline is not None:
                _require(not self.charged and not hint_present and preview_decline in ('path_limit', 'character_limit'),
                         'invalid preview decline')
                extra['preview_decline'] = preview_decline
            if writer_probe is not None:
                _validate_probe(writer_probe)
                extra['writer_probe'] = writer_probe
            if writer_remaining is not None:
                _require(self.charged and reader_remaining is None and source_remaining is None
                         and type(writer_remaining) is int and 0 <= writer_remaining < self.remaining
                         and instructions == _writer_instructions(self.scope, writer_remaining),
                         'invalid writer startup balance')
                extra['writer_remaining'] = writer_remaining
            elif reader_remaining is not None:
                if (not self.charged or type(reader_remaining) is not int or not 0 <= reader_remaining < self.remaining
                        or instructions != _reader_instructions(self.scope, reader_remaining, completed_paths)):
                    raise ValueError('Reader startup does not match the charged scope and remaining budget')
                extra['reader_remaining'] = reader_remaining
            elif hint_present:
                if not self.charged:
                    raise ValueError('Startup instructions have no charge')
                remaining = self.remaining
                if source_remaining is not None:
                    if type(source_remaining) is not int or source_remaining != remaining - 1:
                        raise ValueError('Invalid source read balance')
                    remaining = source_remaining
                listing = f'{self.scope} End files. {remaining} left.'
                if not instructions.startswith(tuple(prefix + listing for prefix in HINT_PREFIXES)):
                    raise ValueError('Startup instructions do not match the charged scope and budget')
            self._record({'event': 'initialize', 'instructions_sha256': sha256(instructions),
                          'hint_present': hint_present, **extra})
            self.initialized = True


def _read(path):
    if path.parent.is_symlink() or (hasattr(path.parent, 'is_junction') and path.parent.is_junction()):
        raise ValueError('Linked startup trace directory')
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError('Invalid startup trace path')
    with path.open('rb') as stream:
        raw = stream.read(4097)
    if not raw or len(raw) > 4096:
        raise ValueError('Invalid startup trace size')
    return raw


def _hash(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def hashes(files):
    return {kind: _hash(_read(path)) for kind, path in files.items()}


def _require(condition, message):
    if not condition:
        raise ValueError('Startup file accounting: ' + message)


def _pairs(values):
    result = {}
    for key, value in values:
        _require(key not in result, 'duplicate JSON field')
        result[key] = value
    return result


def _record(value, event, identity, fields):
    return (isinstance(value, dict) and set(value) == fields | {'contract', 'attempt_id', 'event'}
            and value['contract'] == STARTUP_RECEIPT
            and value['attempt_id'] == identity and value['event'] == event)


def _is_hex(value, size):
    return isinstance(value, str) and re.fullmatch(r'[a-f0-9]{%d}' % size, value) is not None


def inspect(root, identity, expected_hashes, files, maximum, *, configured, completed, reader_budget=None,
            source_record=None, direct=False, writer_budget=None, inventory_record=None):
    raw = {kind: _read(path) for kind, path in paths(root, identity).items()}
    if not configured:
        _require(expected_hashes is None and not any(raw.values()), 'trace on a disabled arm')
        return {'status': 'disabled', 'charged_units': 0, 'transport_forwarded': False}
    _require(expected_hashes == {kind: _hash(data) for kind, data in raw.items()}, 'trace hash mismatch')
    _require(raw['adapter'] is not None, 'missing adapter trace')
    values = [json.loads(line, object_pairs_hook=_pairs) for line in raw['adapter'].splitlines()]
    receipt, initialization = None, None
    if values and _record(values[0], 'charge', identity, {'receipt'}):
        receipt = values.pop(0)['receipt']
        _require(isinstance(receipt, dict)
                 and set(receipt) == {'session_id', 'scope_digest', 'charged_units', 'remaining_units'}
                 and _is_hex(receipt['session_id'], 32) and receipt['scope_digest'] == sha256(scope_json(files))
                 and type(receipt['charged_units']) is int and receipt['charged_units'] == 1
                 and type(receipt['remaining_units']) is int and receipt['remaining_units'] == maximum - 1,
                 'invalid or unmatched charge receipt')
    if values:
        fields = {'instructions_sha256', 'hint_present'}
        if isinstance(values[0], dict) and 'preview_decline' in values[0]:
            _require(not receipt and values[0].get('hint_present') is False
                     and values[0]['preview_decline'] in ('path_limit', 'character_limit'), 'invalid preview decline')
            fields.add('preview_decline')
        if isinstance(values[0], dict) and 'writer_probe' in values[0]:
            _validate_probe(values[0]['writer_probe'])
            fields.add('writer_probe')
        if reader_budget is not None:
            fields.add('reader_remaining')
        if writer_budget is not None:
            fields.add('writer_remaining')
        _require(len(values) == 1 and _record(values[0], 'initialize', identity, fields),
                 'duplicate or invalid initialization record')
        initialization = values[0]
        if writer_budget is not None:
            left = initialization['writer_remaining']
            _require(receipt and initialization['hint_present'] and type(left) is int
                     and reader_budget is None and source_record is None
                     and 0 <= left < receipt['remaining_units']
                     and left == writer_budget['remaining'] == receipt['remaining_units'] - writer_budget['admitted']
                     and initialization['instructions_sha256'] == sha256(_writer_instructions(scope_json(files), left)),
                     'prepared writer balance or instructions changed')
        if source_record is not None:
            budget = source_record['research_budget']
            left = budget['remaining']
            lead = ('Current file supplied. Cite its lines if sufficient. Read only gaps or changes.'
                    if source_record['outcome'] == 'delivered' else 'No file supplied. Read needed evidence.')
            expected = (f'{lead} {left} source-read units left.' if direct else
                        f'Task paths: {scope_json(files)} End files. {left} left. {lead}')
            if source_record.get('version') == 2:
                _require(not direct and source_record['outcome'] == 'delivered', 'Invalid guided source')
                expected = f'{SOURCE_PREFIX}{scope_json(files)} End files. {left} left.'
            _require(bool(receipt) == (not direct) and initialization['hint_present'] == (not direct)
                     and initialization['instructions_sha256'] == sha256(expected),
                     'Initial source instructions or scope changed')
        if reader_budget is not None:
            left = initialization['reader_remaining']
            paths_read = reader_budget.get('completed_paths', ())
            _require(receipt and initialization['hint_present'] and type(left) is int
                     and 0 <= left < receipt['remaining_units']
                     and left == reader_budget['remaining'] == receipt['remaining_units'] - reader_budget['admitted']
                     and (not paths_read or (not reader_budget['denied'] and len(set(paths_read)) == len(paths_read)
                          == reader_budget['admitted'] == reader_budget['succeeded']))
                     and initialization['instructions_sha256'] == sha256(_reader_instructions(scope_json(files), left, paths_read)),
                     'prepared reader balance or instructions changed')
        _require(type(initialization['hint_present']) is bool
                 and (not initialization['hint_present'] or receipt is not None)
                 and _is_hex(initialization['instructions_sha256'], 64),
                 'initialization and charge receipt disagree')
    if inventory_record is not None:
        from .inventory_read import events
        events(inventory_record)
        left = (inventory_record['batch'] or inventory_record['listing'])['remaining']
        lead = ('Complete snapshot supplied.' if inventory_record['outcome'] == 'delivered'
                else 'No complete snapshot supplied.')
        expected = f'{lead} {left} repository units left. Cite observed lines only.'
        _require(receipt is None and initialization and not initialization['hint_present']
                 and not any((reader_budget, writer_budget, source_record, direct, initialization.get('writer_probe')))
                 and initialization['instructions_sha256'] == sha256(expected),
                 'Inventory initialization or charge changed')
    forwarded = raw['wire'] is not None
    if forwarded:
        wire = json.loads(raw['wire'], object_pairs_hook=_pairs)
        _require(isinstance(wire, dict) and set(wire) == {'attempt_id', 'instructions_sha256'}
                 and wire['attempt_id'] == identity
                 and initialization is not None and wire['instructions_sha256'] == initialization['instructions_sha256'],
                 'unmatched forwarded initialization')
    _require(not completed or forwarded, 'completed worker lacks a forwarded initialization')
    delivered = bool(forwarded and initialization['hint_present'])
    if source_record is not None:
        _require(initialization is not None and bool(receipt) == (not direct),
                 'Missing source initialization or incorrect inventory charge')
    if receipt:
        status = 'forwarded' if delivered else 'charged_withheld' if forwarded else 'charged_delivery_unknown'
    else:
        status = 'ineligible' if forwarded else 'initialization_unobserved'
    return {
        **(receipt or {}),
        **({'writer_probe': initialization['writer_probe']} if initialization and 'writer_probe' in initialization else {}),
        **({'reader_remaining': initialization['reader_remaining']} if delivered and reader_budget is not None else {}),
        **({'writer_remaining': initialization['writer_remaining']} if delivered and writer_budget is not None else {}),
        **({'preview_decline': initialization['preview_decline']}
           if initialization and 'preview_decline' in initialization else {}),
        'status': status,
        'charged_units': int(receipt is not None),
        'transport_forwarded': delivered,
    }

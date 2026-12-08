"""Validate host startup accounting independently of native tool events."""
import hashlib
import json
import re
from pathlib import Path

RECORD_SUFFIXES = {'adapter': '.startup.adapter.jsonl', 'wire': '.startup.wire.json'}
STARTUP_RECEIPT = 'colony.startup-file-evaluation/1'
# The older label remains in use on previously released targets.
HINT_PREFIXES = ('Task paths: ', 'read(batch): ')


def enabled(protocol, arm='colony'):
    target = {'colony': 'target', 'main': 'main_target'}.get(arm)
    return target is not None and protocol.get(target, {}).get('startup_file_list') is True


def paths(root, identity):
    return {kind: Path(root) / 'control' / (identity + suffix)
            for kind, suffix in RECORD_SUFFIXES.items()}


def scope_json(files):
    return json.dumps(list(files), separators=(',', ':'), ensure_ascii=True)


def sha256(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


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

    def initialize(self, instructions):
        if not self.initialized:
            hint_present = instructions.startswith(HINT_PREFIXES)
            if hint_present:
                if not self.charged:
                    raise ValueError('Startup instructions have no charge')
                listing = f'{self.scope} End files. {self.remaining} left.'
                if not instructions.startswith(tuple(prefix + listing for prefix in HINT_PREFIXES)):
                    raise ValueError('Startup instructions do not match the charged scope and budget')
            self._record({'event': 'initialize', 'instructions_sha256': sha256(instructions),
                          'hint_present': hint_present})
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


def inspect(root, identity, expected_hashes, files, maximum, *, configured, completed):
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
        _require(len(values) == 1 and _record(values[0], 'initialize', identity,
                 {'instructions_sha256', 'hint_present'}), 'duplicate or invalid initialization record')
        initialization = values[0]
        _require(type(initialization['hint_present']) is bool
                 and (not initialization['hint_present'] or receipt is not None)
                 and _is_hex(initialization['instructions_sha256'], 64),
                 'initialization and charge receipt disagree')
    forwarded = raw['wire'] is not None
    if forwarded:
        wire = json.loads(raw['wire'], object_pairs_hook=_pairs)
        _require(isinstance(wire, dict) and set(wire) == {'attempt_id', 'instructions_sha256'}
                 and wire['attempt_id'] == identity
                 and initialization is not None and wire['instructions_sha256'] == initialization['instructions_sha256'],
                 'unmatched forwarded initialization')
    _require(not completed or forwarded, 'completed worker lacks a forwarded initialization')
    delivered = bool(forwarded and initialization['hint_present'])
    if receipt:
        status = 'forwarded' if delivered else 'charged_withheld' if forwarded else 'charged_delivery_unknown'
    else:
        status = 'ineligible' if forwarded else 'initialization_unobserved'
    return {
        **(receipt or {}),
        'status': status,
        'charged_units': int(receipt is not None),
        'transport_forwarded': delivered,
    }

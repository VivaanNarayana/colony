"""Private one-shot finalization on the adapter that issued the writer's refs."""
import hashlib
import hmac
import json
import secrets
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

LIMIT = 128 * 1024
INSTRUCTION = (
    "Return facts and sources with paths and lines. The scoped store was empty at startup. "
    "When the evidence establishes a reusable rule, save it for later tasks in this answer: "
    "put its cited mechanism in publication.content, its scope in applicability and its supporting "
    "selectors in evidence_refs. After another read use exact page refs, including prior_evidence_refs. "
    "Use publication=null for insufficient evidence, an unrequested standalone value or a rule already "
    "published. Exclude secrets and raw transcripts. Do not claim storage."
)

INDEXED_INSTRUCTION = (
    "The scoped store was empty at startup. Complete the public answer and its handoff in one JSON object. "
    "Put a path:line citation in each fact. When you have established a reusable rule, save it for later "
    "tasks: in publication select its zero-based fact_indices, applicability and supporting evidence_refs. "
    "Use top-level batch selectors or, after further reads, exact current and prior_evidence_refs. "
    "Use null for insufficient evidence, unrequested standalone values or a rule already published. "
    "Exclude secrets and raw transcripts. Do not claim storage."
)

# Frozen wording for matched comparisons with the /24 writer.
LEGACY_INSTRUCTION = (
    "Cite paths and lines in the user answer. For a new reusable behavior, include the requested "
    "mechanism and citations in publication.content, its scope in applicability, and its selectors "
    "in evidence_refs. After a later read use exact page refs, including returned prior_evidence_refs. "
    "Use null for unchanged rules, unrequested values, insufficient evidence, or after an explicit publish. "
    "Exclude secrets and raw transcripts. The host commits once after "
    "completion. Do not claim a storage outcome. Read further for a specific gap only.\n"
)


def _send(stream, value):
    raw = json.dumps(value, separators=(',', ':'), allow_nan=False).encode() + b'\n'
    if len(raw) > LIMIT:
        raise ValueError("Oversized terminal frame")
    stream.write(raw)
    stream.flush()


def _receive(stream):
    raw = stream.readline(LIMIT + 1)
    if not raw.endswith(b'\n') or len(raw) > LIMIT:
        raise ValueError("Missing or oversized terminal frame")
    return json.loads(raw)


def _serve(listener, key, adapter, definition_mode=None):
    connection, _ = listener.accept()
    with connection, connection.makefile('rwb') as stream:
        token = _receive(stream)
        if not isinstance(token, str) or not hmac.compare_digest(token, key):
            raise ValueError("Invalid terminal session")
        _send(stream, "ready")
        message = _receive(stream)
        if definition_mode is not None:
            from dataclasses import asdict
            receipt = adapter.finish_definition(message if definition_mode == "defer" else None)
            hint = adapter.published_definition
            reply = {"receipt": receipt, "definition": asdict(hint) if hint else None}
            if getattr(adapter, "pending_definition", None) is not None:
                reply["pending"] = asdict(adapter.pending_definition)
            _send(stream, reply)
            return
        if message == "reserve_cited_save":
            reserved = adapter.reserve_terminal_publication()
            _send(stream, reserved)
            if not reserved:
                return
            message = _receive(stream)
        if isinstance(message, dict) and set(message) == {'after_read'}:
            receipt = adapter.finish_terminal_writer(message['after_read'], after_read=True)
        else:
            receipt = adapter.finish_terminal_writer(message)
        _send(stream, receipt)


@contextmanager
def adapter_channel(adapter, *, definition_mode=None):
    """The native MCP client sees neither the address nor the session secret."""
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as executor:
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(30)
        key = secrets.token_hex(32)
        job = executor.submit(_serve, listener, key, adapter, definition_mode)
        yield [listener.getsockname()[1], key]
        # Keep the evidence session alive across native EOF, until the host decides.
        job.result()


class HostWriter:
    def __init__(self, mode, *, indexed=False, bound_facts=False, normalize_citations=False):
        self.normalize_citations = normalize_citations
        self.bound_facts = bound_facts
        self.indexed = indexed
        self.cited_pages = None
        self.mode = mode
        self.connection = self.stream = None
        self.sent = False

    def connect(self, endpoint):
        port, key = endpoint
        self.connection = socket.create_connection(('127.0.0.1', port), timeout=10)
        self.stream = self.connection.makefile('rwb')
        _send(self.stream, key)
        if _receive(self.stream) != "ready":
            raise ValueError("Terminal adapter did not bind")

    def reserve_cited_save(self):
        _send(self.stream, "reserve_cited_save")
        if _receive(self.stream) is not True:
            raise ValueError("Terminal writer could not reserve its cited save")

    def finish(self, raw, timeout):
        envelope = split(raw, indexed=self.indexed, cited_pages=self.cited_pages, bound_facts=self.bound_facts,
                         normalize_citations=self.normalize_citations)
        if self.sent:
            raise ValueError("Terminal decision already consumed")
        self.sent = True
        if envelope is None:
            return {"stored": False, "reason": "invalid_envelope"}
        self.connection.settimeout(timeout)
        try:
            _send(self.stream, envelope[1])
            return _receive(self.stream)
        except (OSError, ValueError):
            return {"stored": False, "reason": "publication_outcome_unknown"}

    def close(self):
        if self.stream:
            self.stream.close()
        if self.connection:
            self.connection.close()


class DefinitionWriter(HostWriter):
    """Diagnostic host. The native answer is never rewritten or reparsed as a save envelope."""

    def __init__(self, *, prepare=False, result_position=None):
        if result_position not in (None, "first", "last"):
            raise ValueError("Invalid result position")
        self.result_position = result_position
        super().__init__("tool")
        self.prepare_definition = prepare
        self.definition_read = None

    def finish(self, raw, timeout):
        if self.sent:
            raise ValueError("Definition decision already consumed")
        self.sent = True
        try:
            answer = json.loads(raw, object_pairs_hook=_unique_fields)
            if not isinstance(answer, dict) or set(answer) != {"facts", "sources"}:
                answer = None
            elif self.result_position:
                from colony.lean import valid_results
                if not valid_results(answer["facts"], position=self.result_position):
                    answer = None
        except (TypeError, ValueError, RecursionError):
            answer = None
        try:
            self.connection.settimeout(timeout)
            _send(self.stream, answer)
            return _receive(self.stream)
        except (OSError, ValueError, RecursionError):
            return {"receipt": {"stored": False, "reason": "publication_outcome_unknown"}, "definition": None}


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate answer field")
    return result


def split(raw, *, indexed=False, cited_pages=None, bound_facts=False, normalize_citations=False):
    """Separate user-visible JSON from an explicit authored save or skip."""
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("Duplicate field")
        return value
    try:
        value = json.loads(raw, object_pairs_hook=unique)
        fields = {'facts', 'publication'} if bound_facts else {'facts', 'sources', 'publication'}
        if not isinstance(value, dict) or set(value) != fields:
            return None
        decision = value.pop('publication')
        bindings_valid = None
        if bound_facts:
            from .cited_answer import project_facts
            if cited_pages is None or indexed or decision is None:
                return None
            value, bindings_valid = project_facts(value['facts'], normalize=normalize_citations)
        if not all(isinstance(items, list) and all(isinstance(s, str) for s in items) for items in value.values()):
            return None
        authored = decision
        projection = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        if cited_pages is not None and decision is not None:
            from .cited_answer import SKIP_REASONS, materialize
            if isinstance(decision, str) and decision in SKIP_REASONS:
                return projection, None, authored
            resolved = materialize(value, decision, cited_pages, bindings_valid=bindings_valid)
            return projection, resolved, authored
        if indexed and decision is not None:
            if not isinstance(decision, dict) or set(decision) != {'fact_indices', 'applicability', 'evidence_refs'}:
                return None
            indices = decision['fact_indices']
            facts = value['facts']
            if (not isinstance(indices, list) or not indices
                    or not all(type(i) is int and 0 <= i < len(facts) and facts[i].strip() for i in indices)
                    or len(set(indices)) != len(indices)):
                return None
            decision = {'content': '\n'.join(facts[i] for i in indices), 'applicability': decision['applicability'],
                        'evidence_refs': decision['evidence_refs']}
        if decision is not None and (
                not isinstance(decision, dict) or set(decision) != {'content', 'applicability', 'evidence_refs'}
                or not all(isinstance(decision[k], str) for k in ('content', 'applicability'))
                or not isinstance(decision['evidence_refs'], list)
                or not all(isinstance(ref, str) for ref in decision['evidence_refs'])):
            return None
        return projection, decision, authored
    except (TypeError, ValueError, RecursionError):
        return None


def bind(answer, receipt, *, indexed=False, cited_pages=None, bound_facts=False, normalize_citations=False):
    """Reconstruct the projected answer and bind a post-completion adapter receipt."""
    envelope = split(answer['text'], indexed=indexed, cited_pages=cited_pages, bound_facts=bound_facts,
                     normalize_citations=normalize_citations)
    if not isinstance(receipt, dict) or type(receipt.get('stored')) is not bool:
        raise ValueError("Invalid terminal receipt")
    if envelope is None and receipt != {"stored": False, "reason": "invalid_envelope"}:
        raise ValueError("Invalid terminal envelope receipt")
    if (receipt['stored'] or receipt.get('queued')) and (
            not envelope or not envelope[1] or not envelope[1].get('evidence_refs') or not isinstance(receipt.get('id'), str)
            or not receipt['id'] or (receipt['stored'] and receipt.get('queued'))):
        raise ValueError("Unbound terminal publication")
    if receipt.get("reason") == "writer_skipped" and (not envelope or envelope[1] is not None):
        raise ValueError("Skip receipt for a save decision")
    if type(receipt.get("queued", False)) is not bool:
        raise ValueError("Invalid queue receipt")
    if receipt["stored"]:
        outcome = "stored"
    elif receipt.get("queued"):
        outcome = "queued"
    elif receipt.get("reason") == "writer_skipped":
        outcome = "skipped"
    elif receipt.get("reason") in {"publication_outcome_unknown", "publication_failed_or_outcome_unknown"}:
        outcome = "unknown"
    else:
        outcome = "rejected"
    text = envelope[0] if envelope else ''
    return {**answer, 'text': text, 'answer_sha256': hashlib.sha256(text.encode()).hexdigest(),
            'terminal_publication': {'raw_answer_sha256': answer['answer_sha256'],
                                     **({'citation_version': 2} if normalize_citations and bound_facts else {}),
                                     **({'authored_selection': envelope[2]} if (indexed or cited_pages is not None) and envelope else {}),
                                     'decision': envelope[1] if envelope else None, 'outcome': outcome, 'receipt': receipt}}


def publication_events(row):
    record = row.get('terminal_publication')
    if not record or not record['receipt']['stored']:
        return []
    return [{'type': 'item.completed', 'origin': 'terminal_writer', 'item': {
        'id': 'host-terminal-publication', 'type': 'mcp_tool_call', 'server': 'colony', 'tool': 'publish',
        'status': 'completed', 'arguments': record['decision'], 'result': {
            'content': [{'type': 'text', 'text': json.dumps(record['receipt'])}]}}}]

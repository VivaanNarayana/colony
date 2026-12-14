"""Explicit authorization and line coverage for the complete initial batch."""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts.token_evaluation import cited_answer, terminal, tool_receipts


def trace(pages):
    data = {'results': pages, 'evidence_refs': ['batch:' + p['path'] for p in pages],
            'pending_paths': [], 'pending_truncated': False, 'read_accounting': {'denied': 0}}
    return {'result': {'content': [{'text': json.dumps(data)}]}}


def page(name):
    return {'path': name, 'start_line': 1, 'end_line': 2, 'content': 'one\ntwo',
            'complete_file': True, 'evidence_ref': 'issued-' + name}


@pytest.mark.parametrize('mutation', ['disabled', 'unissued', 'ambiguous', 'partial', 'range', 'lookup'])
def test_cited_writer_requires_a_complete_unambiguous_batch(mutation):
    p = page('a.py')
    pages = [p]
    if mutation == 'unissued':
        del p['evidence_ref']
    elif mutation == 'ambiguous':
        pages.append(dict(p))
    elif mutation == 'partial':
        p['complete_file'] = False
    elif mutation == 'range':
        p['end_line'] += 1
    record = trace(pages)
    if mutation == 'lookup':
        record['kind'] = 'lookup'
    assert cited_answer.batch({'cited_answer_save': mutation != 'disabled'}, record) is None


@pytest.mark.parametrize('sources,facts', [
    (['a.py:1-3'], ['Out of bounds [a.py:1-3]']),
    (['a.py:2-1'], ['Reversed [a.py:2-1]']),
    (['b.py:1-1'], ['Other [b.py:1-1]']),
    (['a.py:1-1'], ['Cited differently [a.py:2-2]']),
    (['a.py:1-1'], ['One [a.py:1-1]', 'Uncited']),
    (['a.py:1-1'], ['One [b.py:1-2] and two [a.py:1-1]']),
    (['a.py:1-1', 'a.py:1-1'], ['Two [a.py:1-1]']),
    (['a.py:1-1'], ['password=superSecret123 [a.py:1-1]']),
])
def test_invalid_cited_save_preserves_public_answer_and_cannot_bind_storage(sources, facts):
    decision = {'mode': 'cited_answer', 'applicability': 'scope'}
    public = {'facts': facts, 'sources': sources}
    raw = json.dumps({**public, 'publication': decision})
    answer = {'text': raw, 'answer_sha256': hashlib.sha256(raw.encode()).hexdigest()}
    pages = {'a.py': [(1, 2, 'issued-a.py')]}
    result = terminal.bind(answer, {'stored': False, 'reason': 'invalid_decision'}, cited_pages=pages)
    assert json.loads(result['text']) == public
    assert result['terminal_publication']['authored_selection'] == decision
    assert result['terminal_publication']['outcome'] == 'rejected'
    assert not terminal.publication_events(result)
    with pytest.raises(ValueError, match='Unbound'):
        terminal.bind(answer, {'stored': True, 'id': 'x'}, cited_pages=pages)


def test_worker_sentence_citations_save_verbatim():
    raw = json.loads((Path(__file__).parent / 'fixtures/cited-writers-a33d9ce.json').read_bytes())['worker']
    packet = json.loads(raw)
    pages = {'dispatcher.py': [(1, 7, 'd')], 'executor.py': [(1, 6, 'e')], 'policy.py': [(1, 6, 'p')]}
    projected, selected, authored = terminal.split(raw, cited_pages=pages)
    assert '[dispatcher.py:1-7]. With always-retryable' in packet['facts'][1]
    assert json.loads(projected) == {'facts': packet['facts'], 'sources': packet['sources']}
    assert authored == packet['publication']
    assert selected == {
        'content': '\n'.join(packet['facts']), 'applicability': authored['applicability'],
        'evidence_refs': ['p', 'd', 'e'],
        'cited_ranges': [['policy.py', 1, 6], ['dispatcher.py', 1, 7], ['executor.py', 1, 6]],
    }


@pytest.mark.parametrize('fact', [
    'At 1.25 ms (per call) [a.v2.py:1-1]. It stops (after 3 tries) (`a.v2.py:1-1`).',
    'One [a.v2.py:1-1]; [a.v2.py:1-1]. Two (a.v2.py:1-1; a.v2.py:1-1).',
])
def test_sentence_citations_preserve_prose_and_group_syntax(fact):
    decision = {'mode': 'cited_answer', 'applicability': 'scope'}
    result = cited_answer.materialize({'facts': [fact], 'sources': ['a.v2.py:1-1']}, decision,
                                      {'a.v2.py': [(1, 1, 'ref')]})
    assert result['content'] == fact and result['evidence_refs'] == ['ref']


@pytest.mark.parametrize('fact', [
    'First [a.py:1-1]. Uncited tail.',
    'First [a.py:1-1]. [a.py:1-1].',
    '[a.py:1-1]. Second [a.py:1-1].',
    'First [a.py:1-1] and then second [a.py:1-1].',
    'First [other.py:1-1]. Second [a.py:1-1].',
])
def test_invalid_sentence_citations_record_private_rejection(fact):
    packet = {'facts': [fact], 'sources': ['a.py:1-1'],
              'publication': {'mode': 'cited_answer', 'applicability': 'scope'}}
    raw = json.dumps(packet)
    answer = {'text': raw, 'answer_sha256': hashlib.sha256(raw.encode()).hexdigest()}
    rejected = terminal.bind(answer, {'stored': False, 'reason': 'invalid_citation_format'},
                             cited_pages={'a.py': [(1, 1, 'ref')]})
    assert rejected['terminal_publication']['decision'] == {'rejection': 'invalid_citation_format'}
    assert json.loads(rejected['text']) == {'facts': [fact], 'sources': packet['sources']}
    assert not terminal.publication_events(rejected)
    with pytest.raises(ValueError, match='Unbound'):
        terminal.bind(answer, {'stored': True, 'id': 'x'}, cited_pages={'a.py': [(1, 1, 'ref')]})


def test_cited_authorization_materializes_only_cited_sources_in_public_order():
    pages = cited_answer.batch({'cited_answer_save': True}, trace([page('a.py'), page('b.py')]))
    facts = ['Second line [a.py:2-2]', 'First line [a.py:1-1]']
    decision = {'mode': 'cited_answer', 'applicability': 'scope'}
    raw = json.dumps({'facts': facts, 'sources': ['a.py:2-2', 'a.py:1-1'], 'publication': decision})
    public, materialized, authored = terminal.split(raw, cited_pages=pages)
    assert terminal.split(raw) is None
    assert json.loads(public)['facts'] == facts and authored == decision
    assert materialized == {'content': '\n'.join(facts), 'applicability': 'scope', 'evidence_refs': ['issued-a.py'],
                            'cited_ranges': [['a.py', 2, 2], ['a.py', 1, 1]]}


def test_trace_receipt_keeps_exact_allowed_paths_and_marks_redactions():
    files = {'handler.py', 'client.py'}
    item = {'type': 'mcp_tool_call', 'tool': 'trace_read', 'server': 'colony', 'status': 'completed',
            'arguments': {'paths': ['handler.py']}, 'result': {}}
    event = {'type': 'item.completed', 'item': item}
    def project():
        packet = tool_receipts.collect([event, {'type': 'item.completed', 'item': {'type': 'agent_message'}}], files)
        tool_receipts.validate(packet['tool_receipts'], packet['tool_receipt_limits'], files)
        row, = packet['tool_receipts']
        assert row['event_sha256'] == tool_receipts.digest(event)
        return row
    original = project()
    assert original['arguments'] == {'paths': ['handler.py']}
    assert not original['outcome']['arguments_truncated']
    item['arguments']['paths'] = ['client.py', '../private/../handler.py', '/tmp/secret', 'handler.py']
    filtered = project()
    assert filtered['arguments'] == {'paths': ['client.py', 'handler.py']}
    assert filtered['outcome']['arguments_truncated']
    item['arguments']['paths'] = ['client.py'] * (1 + tool_receipts.MAX_PATHS)
    assert len(project()['arguments']['paths']) == tool_receipts.MAX_PATHS
    forged = copy.deepcopy(filtered)
    forged['arguments']['paths'] = ['../handler.py']
    with pytest.raises(ValueError):
        tool_receipts.validate([forged], {**tool_receipts.LIMITS, 'omitted_calls': 0}, files)


@pytest.mark.parametrize('suffix', [
    '[handler.py:4-7]; [client.py:1-5]', '[handler.py:4-7; client.py:1-5]',
    '[handler.py:4-7] [client.py:1-5].',
])
def test_separately_bracketed_citations_in_gateway_pilot(suffix):
    facts = ['The caller configures the client, which stops on the final attempt. ' + suffix]
    sources = ['handler.py:4-7', 'client.py:1-5']
    decision = {'mode': 'cited_answer', 'applicability': 'Production without overrides'}
    result = cited_answer.materialize({'facts': facts, 'sources': sources}, decision, {
        'handler.py': [(1, 7, 'h')], 'client.py': [(1, 5, 'c')]})
    assert result == {'content': facts[0], 'applicability': decision['applicability'],
                      'evidence_refs': ['h', 'c'], 'cited_ranges': [['handler.py', 4, 7], ['client.py', 1, 5]]}


@pytest.mark.parametrize('reason', cited_answer.SKIP_REASONS)
def test_declared_skip_is_private_and_cannot_bind_a_save(reason):
    schema = Path(terminal.__file__).with_name('cited-terminal.schema.json')
    choices = json.loads(schema.read_bytes())['properties']['publication']['anyOf']
    assert set(next(c['enum'] for c in choices if c['type'] == 'string')) == set(cited_answer.SKIP_REASONS)
    raw = json.dumps({'facts': ['A value [a.py:1-1]'], 'sources': ['a.py:1-1'], 'publication': reason})
    answer = {'text': raw, 'answer_sha256': hashlib.sha256(raw.encode()).hexdigest()}
    receipt = {'stored': False, 'reason': 'writer_skipped'}
    bound = terminal.bind(answer, receipt, cited_pages={'a.py': 1})
    assert reason not in bound['text'] and not terminal.publication_events(bound)
    assert bound['terminal_publication']['authored_selection'] == reason
    assert bound['terminal_publication']['outcome'] == 'skipped'
    assert terminal.split(raw) is None
    with pytest.raises(ValueError, match='Unbound'):
        terminal.bind(answer, {'stored': True, 'id': 'x'}, cited_pages={'a.py': 1})
    assert terminal.split(raw.replace(reason, 'bogus'), cited_pages={'a.py': 1})[1] == {}


@pytest.mark.parametrize('workload', ['gateway', 'worker'])
def test_bound_facts_preserve_final_qualification_and_public_ranges(workload):
    from jsonschema import Draft202012Validator

    examples = json.loads((Path(__file__).parent / 'fixtures/bound-writers.json').read_bytes())
    packet = examples[workload]
    schema = json.loads(Path(terminal.__file__).with_name('bound-terminal.schema.json').read_bytes())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(packet)
    refs = [ref for fact in packet['facts'] for ref in fact['refs']]
    pages = {ref.split(':')[0]: [(1, 7, f'issued-{i}')] for i, ref in enumerate(refs)}
    raw = json.dumps(packet)
    public, result, selection = terminal.split(raw, cited_pages=pages, bound_facts=True)
    answer = json.loads(public)
    assert answer['sources'] == refs and selection == packet['publication']
    assert result['content'] == '\n'.join(answer['facts'])
    assert result['evidence_refs'] == ['issued-0', 'issued-1', 'issued-2']
    assert 'issued-' not in public and 'publication' not in public
    assert terminal.split(raw, cited_pages=pages) is None
    assert not validator.is_valid({**packet, 'sources': refs})
    if workload == 'gateway':
        assert answer['facts'][-1].endswith('a total deadline. [handler.py:4-7] [client.py:1-5]')
        legacy = copy.deepcopy(answer)
        legacy['facts'][-1] = legacy['facts'][-1].split(' [handler.py')[0].replace(
            'third response.', 'third response [handler.py:4-7] [client.py:1-5].')
        assert cited_answer.materialize(legacy, selection, pages) == {'rejection': 'invalid_citation_format'}
        assert terminal.split(json.dumps({**legacy, 'publication': selection}),
                              cited_pages=pages, bound_facts=True) is None


def test_bound_sources_deduplicate_across_facts_and_respect_skips():
    packet = {'facts': [{'text': 'A.', 'refs': ['a.py:1-1', 'b.py:1-1']},
                        {'text': 'B.', 'refs': ['a.py:1-1']}],
              'publication': {'mode': 'cited_answer', 'applicability': 'scope'}}
    pages = {'a.py': [(1, 1, 'a')], 'b.py': [(1, 1, 'b')]}
    public, decision, _ = terminal.split(json.dumps(packet), cited_pages=pages, bound_facts=True)
    assert json.loads(public) == {'facts': ['A. [a.py:1-1] [b.py:1-1]', 'B. [a.py:1-1]'],
                                  'sources': ['a.py:1-1', 'b.py:1-1']}
    assert decision['evidence_refs'] == ['a', 'b']
    for reason in cited_answer.SKIP_REASONS:
        packet['publication'] = reason
        assert terminal.split(json.dumps(packet), cited_pages=pages, bound_facts=True) == (public, None, reason)


@pytest.mark.parametrize('text,refs', [
    ('No supporting range.', []), ('Duplicate.', ['a.py:1-1'] * 2),
    ('Inline [a.py:1-1]. Tail.', ['a.py:1-1']), ('Forged.', ['fake.py:1-1']),
    ('Wrong range.', ['a.py:1-9']), ('Invalid.', ['a.py:1-1] [b.py:2-2']),
    ('Traversal.', ['../a.py:1-1']), ('', ['a.py:1-1']), ('Inline [a.py:1]', ['a.py:1-1']),
])
def test_invalid_binding_preserves_answer_and_cannot_bind_a_save(text, refs):
    packet = {'facts': [{'text': 'Valid.', 'refs': ['a.py:1-1']}, {'text': text, 'refs': refs}],
              'publication': {'mode': 'cited_answer', 'applicability': 'scope'}}
    raw = json.dumps(packet)
    options = {'cited_pages': {'a.py': [(1, 1, 'a')]}, 'bound_facts': True}
    answer = {'text': raw, 'answer_sha256': hashlib.sha256(raw.encode()).hexdigest()}
    public, selection, _ = terminal.split(raw, **options)
    assert not selection.get('evidence_refs')
    assert json.loads(public)['facts'][1].startswith(text)
    with pytest.raises(ValueError, match='Unbound'):
        terminal.bind(answer, {'stored': True, 'id': 'forged'}, **options)


@pytest.mark.parametrize('case', [
    'worker-pr51-28ba4a2-42-colony', 'worker-pr51-28ba4a2-r3-colony',
    'gateway-single-911a3bd-42-main', 'gateway-single-1fd1469-42-colony', 'gateway-single-1fd1469-42-main',
])
def test_archived_bindings_normalize_only_with_delivered_evidence(case):
    base = Path(__file__).parent / 'fixtures'
    packet = json.loads((base / 'rejected-bindings.json').read_bytes())[case]
    repo = base / case.split('-')[0] / 'v1'
    pages = {p.name: [(1, len(p.read_text().splitlines()), p.stem)] for p in repo.glob('*.py')}
    raw = json.dumps(packet)
    options = dict(bound_facts=True, cited_pages=pages)
    assert terminal.split(raw, **options)[1] == {'rejection': 'invalid_citation_format'}
    projected, decision, authored = terminal.split(raw, **options, normalize_citations=True)
    assert authored == packet['publication']
    answer = {'text': raw, 'answer_sha256': hashlib.sha256(raw.encode()).hexdigest()}
    stored = {'stored': True, 'id': 'local'}
    with pytest.raises(ValueError, match='Unbound'):
        terminal.bind(answer, stored, **options)
    if case == 'worker-pr51-28ba4a2-42-colony':
        assert not decision['evidence_refs'] and ['policy.py', 1, 7] in decision['cited_ranges']
        with pytest.raises(ValueError, match='Unbound'):
            terminal.bind(answer, stored, **options, normalize_citations=True)
        return
    assert len(decision['evidence_refs']) == 3
    bound = terminal.bind(answer, stored, **options, normalize_citations=True)
    assert bound['terminal_publication']['citation_version'] == 2
    assert bound['terminal_publication']['raw_answer_sha256'] == answer['answer_sha256']
    assert bound['text'] == projected
    for fact in json.loads(projected)['facts']:
        for match in cited_answer.CITATION.finditer(fact):
            assert fact.count(match[0]) == 1
    if case == 'gateway-single-1fd1469-42-colony':
        assert ['handler.py', 7, 7] in decision['cited_ranges']


@pytest.mark.parametrize('text,refs', [
    ('Claim.', ['a.py:0']), ('Claim.', ['a.py:01']), ('Claim.', ['../a.py:1']),
    ('Claim.', ['a.py:2-1']), ('Claim.', ['a.py:1', 'a.py:1-1']),
    ('Claim.', ['a.py:1-']), ('Claim.', ['a.py:1-2', 'a.py:1-2']),
    ('Claim [a.py:1-1] and more.', ['a.py:1-1']), ('Claim. [a.py:1-1]', ['a.py:2-2']),
    ('Claim. [a.py:1-1] [a.py:1-1]', ['a.py:1-1']), ('Claim. [a.py:1-1; b.py:2-2]', ['b.py:2-2', 'a.py:1-1']),
    ('Claim. (a.py:1-1)', []), ('Claim. [a.py:1-1] more [b.py:1-1]', ['b.py:1-1']),
])
def test_normalization_never_repairs_ambiguous_or_unsupported_bindings(text, refs):
    data = {'facts': [{'text': text, 'refs': refs}],
            'publication': {'mode': 'cited_answer', 'applicability': 'scope'}}
    opts = dict(bound_facts=True, normalize_citations=True,
                cited_pages={'a.py': [(1, 2, 'a')], 'b.py': [(1, 2, 'b')]})
    raw = json.dumps(data)
    assert terminal.split(raw, **opts)[1] == {'rejection': 'invalid_citation_format'}
    data['publication'] = 'unsupported_or_mixed'
    assert terminal.split(json.dumps(data), **opts)[1] is None


@pytest.mark.parametrize('errors', [2, 1, 0])
def test_copyable_bounds_never_repair_a_wrong_endpoint(errors):
    from scripts.token_evaluation import initial_trace
    pages = [dict(page(name), end_line=n, content='\n'.join(['line'] * n))
             for name, n in [('src/dispatcher.py', 7), ('executor.py', 6), ('policy.py', 6)]]
    record = trace(pages)
    retained = copy.deepcopy(record)
    target = dict(cited_answer_save=True, verified_evidence_guidance=True)
    bounds = cited_answer.batch(target, record)
    frame = initial_trace.prompt_suffix(record, target, 'Question', True, bounds)
    projected = json.loads(frame.removeprefix(initial_trace.TRACE_FRAME))
    rows = json.loads(projected['result']['content'][0]['text'])['results']
    assert [p['cite'] for p in rows] == ['src/dispatcher.py:1-7', 'executor.py:1-6', 'policy.py:1-6']
    assert all(set(p) == {'cite', 'complete_file', 'content'} for p in rows)
    assert record == retained and 'issued-' not in frame
    facts = [{'text': f'Fact {i}', 'refs': [row['cite'], 'policy.py:1-7' if i < errors else 'policy.py:1-6']}
             for i, row in enumerate(rows[:2])]
    raw = json.dumps({'facts': facts, 'publication': {'mode': 'cited_answer', 'applicability': 'scope'}})
    _, decision, _ = terminal.split(raw, bound_facts=True, cited_pages=bounds, normalize_citations=True)
    if errors:
        assert decision['evidence_refs'] == []
        assert ['policy.py', 1, 7] in decision['cited_ranges']
    else:
        assert set(decision['evidence_refs']) == {p['evidence_ref'] for p in pages}
    with pytest.raises(ValueError, match='batch changed'):
        initial_trace.prompt_suffix(record, target, 'Question', True, {**bounds, 'policy.py': [(1, 7, 'wrong')]})


@pytest.mark.parametrize('name', ['a b.py', '../a.py', 'sub/./a.py', '/absolute.py'])
def test_uncopyable_path_preserves_old_projection(name):
    from scripts.token_evaluation import initial_trace
    record = trace([page(name)])
    target = dict(cited_answer_save=True, verified_evidence_guidance=True)
    bounds = cited_answer.batch(target, record)
    assert bounds and not cited_answer.copyable(bounds)
    assert initial_trace.prompt_suffix(record, target, 'Q', True, bounds) == initial_trace.suffix(
        record, terminal=True, bound_facts=True)


@pytest.mark.parametrize('change', [dict(content='one\n[REDACTED]'), dict(start_line=True),
                                    dict(start_offset=1), dict(evidence_ref='issued-a.py')])
def test_verified_batch_rejects_ambiguous_or_withheld_lines(change):
    pages = [page('a.py'), dict(page('b.py'), **change)]
    assert cited_answer.batch(dict(cited_answer_save=True, verified_evidence_guidance=True), trace(pages)) is None


def test_single_response_needs_active_inline_writer_and_matching_reserved_pages():
    from scripts.token_evaluation import native, runtime

    target = dict(single_final_response=True, terminal_writer='inline', cited_answer_save=True,
                  verified_evidence_guidance=True, prepared_read_guidance=True)
    spec = dict(target=target, research=dict(max_calls=2))
    task = dict(phase='learn', question='What is the scheduler limit?')
    record = trace([page('scheduler.py')])
    record['arguments'] = dict(paths=['scheduler.py'])
    data = json.loads(record['result']['content'][0]['text'])
    data['read_accounting'] = dict(admitted=1, succeeded=1, denied=0)
    budget = dict(research_budget=dict(data['read_accounting'], remaining=0))
    record['result']['content'] = [dict(type='text', text=json.dumps(item)) for item in (data, budget)]
    pages = cited_answer.batch(target, record)
    base = runtime.TASK_GUIDANCE

    def header(active, bounds):
        return native.effective_guidance(spec, task, base, record, terminal_writer=active, cited_pages=bounds)

    assert header(True, pages) == native.FINAL_WRITER
    assert header(False, pages) == header(True, None) == header(True, {'other.py': [(1, 2, 'fake')]}) == base
    target['terminal_writer'] = 'tool'
    assert header(True, pages) == base
    target['terminal_writer'] = 'inline'
    budget['research_budget']['remaining'] = 1
    record['result']['content'][1]['text'] = json.dumps(budget)
    with pytest.raises(ValueError, match='balance'):
        header(True, pages)

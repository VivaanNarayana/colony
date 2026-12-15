"""Frozen adapter selection shared by launch, receipt rebuilding and preflight."""
import json
from pathlib import Path

from .read_contract import read_units
from .research_budget import receipt


def task_mode(protocol):
    return protocol.get('target', {}).get('adapter', 'ordinary') == 'task'


def task_args(protocol, repo, team, task, files, *, startup_journal=None):
    role = 'a' if task['phase'] == 'learn' else 'b'
    args = ['-I', str(Path(__file__).with_name('task_adapter.py')),
            '--home', team['homes'][role], '--repo', str(repo),
            '--question', task['question'], '--files', json.dumps(list(files)),
            '--max-calls', str(protocol['research']['max_calls']),
            *protocol['target'].get('mcp_args', [])]
    if protocol.get("memory_disabled"):
        args.append("--memory-disabled")
    intent = task.get('host_intent', {})
    if intent.get('direct_path'):
        args += ['--direct-path', intent['direct_path']]
    if intent.get('remember'):
        args += ['--remember']
    if role == 'b':
        args += ['--read-only']
    elif protocol['target'].get('initial_lookup') and protocol['target'].get('initial_caller_trace'):
        args += ['--writer-handoff']
    if role == 'b' and protocol['target'].get('trace_answer_guidance'):
        args.append('--trace-answer-guidance')
    if startup_journal is not None:
        args += ['--startup-journal', str(startup_journal)]
    return args


def research_call(server, tool):
    return server == 'repository' or (server == 'colony' and tool in {'read', 'trace_read', 'fixture_files', 'fixture_search'})


def research_units(server, tool, arguments, result=None):
    if server == 'colony' and tool == 'trace_read':
        budgets = [v for b in (result or {}).get('content', []) if (v := receipt(b)) is not None]
        if len(budgets) == 1:
            return max(1, budgets[0]['admitted'] + budgets[0]['denied'])
        return 1
    if server == 'colony' and tool == 'read':
        return read_units(arguments)
    return int(research_call(server, tool))


def allowed_tool(server, tool, adapter='ordinary'):
    if adapter == 'task':
        return server == 'colony' and tool in {'read', 'trace_read', 'research', 'publish', 'fixture_files', 'fixture_search'}
    return ((server == 'repository' and tool in {'fixture_files', 'fixture_read', 'fixture_search'})
            or (server == 'colony' and tool in {'ask', 'push'}))

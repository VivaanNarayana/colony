"""Provider-free, real-transport task adapter checks; never seed learning stores."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import startup
from .adapters import task_args
from .publication_diagnostics import observer_path


async def check(team, protocol, repo, env):
    if protocol['target'].get('terminal_writer'):
        import subprocess
        subprocess.run([protocol['target']['python'], '-I', '-c',
                        'import inspect; from colony.task_mcp import TaskMCP; '
                        'inspect.signature(TaskMCP.prepare_initial_caller_trace).bind(None, terminal=True); '
                        'assert callable(TaskMCP.finish_terminal_writer)' + (
                            '; inspect.signature(TaskMCP.finish_terminal_writer).bind(None, {}, after_read=True); '
                            'assert callable(TaskMCP.reserve_terminal_publication); '
                            'from colony.evidence_refs import EvidenceSession; assert callable(EvidenceSession.verify_cited_refs)'
                            if protocol['target'].get('cited_answer_save') else '')],
                       env=env, check=True, timeout=15, capture_output=True)
    if protocol['target'].get('prepared_read_guidance'):
        import subprocess
        subprocess.run([protocol['target']['python'], '-I', '-c',
                        'import inspect; from colony.task_mcp import TaskMCP; '
                        'from colony.task_source import answer_instructions; '
                        'from colony.task_startup import StartupFiles; assert callable(StartupFiles.writer_instructions); '
                        'from colony.recall import followup_trace_matches; '
                        'from colony.client import Client; assert callable(Client._memory_probe); '
                        'inspect.signature(TaskMCP).bind(None, "", prepared_read_guidance=True, read_remaining=None)'],
                       env=env, check=True, timeout=15, capture_output=True)
    if protocol['target'].get('initial_inventory_read'):
        import subprocess
        subprocess.run([protocol['target']['python'], '-I', '-c',
                        'from colony.task_inventory import InventoryTaskMCP; '
                        'assert callable(InventoryTaskMCP.prepare_initial_inventory_read)'],
                       env=env, check=True, timeout=15, capture_output=True)
    if protocol['target'].get('initial_source_read'):
        import subprocess
        subprocess.run([protocol['target']['python'], '-I', '-c',
                        'from colony.task_mcp import TaskMCP; assert callable(TaskMCP.prepare_initial_source_read)'],
                       env=env, check=True, timeout=15, capture_output=True)
    if protocol['target'].get('initial_lookup'):
        import subprocess
        probe = 'from colony.task_mcp import TaskMCP; assert callable(TaskMCP.prepare_initial_lookup)'
        if protocol['target'].get('initial_reader_trace'):
            probe += ('; assert callable(TaskMCP.prepare_initial_reader_trace)'
                      '; import inspect; from colony.task_startup import StartupFiles'
                      '; inspect.signature(StartupFiles.reader_instructions).bind(None, 1, ())')
        if protocol['target'].get('compact_initial_lookup'):
            probe += '; import inspect; inspect.signature(TaskMCP.prepare_initial_lookup).bind(None, None, deliver_complete=None)'
        if protocol['target'].get('initial_caller_trace'):
            probe += '; import inspect; inspect.signature(TaskMCP.prepare_initial_caller_trace).bind(None, for_handoff=True)'
        subprocess.run([protocol['target']['python'], '-I', '-c',
                        probe],
                       env=env, check=True, timeout=15, capture_output=True)
    if startup.enabled(protocol):
        with TemporaryDirectory(prefix='startup-preflight-', dir=Path(repo).parent) as directory:
            return await _check(team, protocol, repo, env, startup_root=Path(directory))
    return await _check(team, protocol, repo, env)


async def _check(team, protocol, repo, env, *, startup_root=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import ServerNotification, ToolListChangedNotification

    from .runtime import _roles

    _roles(team)
    files = next(w['snapshots'][0]['files'] for w in protocol['workloads']
                 if w['id'] == Path(repo).name)
    path = next(iter(files))
    limit = protocol['research']['max_calls']
    roles = {}
    for phase, direct in [('learn', False), ('learn', True), ('reuse', False)]:
        identity = phase + ('_direct' if direct else '_research')
        task = {'phase': phase, 'question': 'Read ' + path}
        if startup_root is not None and not direct:
            task['question'] = 'Explain the source behavior'
        if direct:
            task['host_intent'] = {'direct_path': path}
        paths = startup.paths(startup_root, identity) if startup_root is not None else {}
        args = task_args(protocol, repo, team, task, files, startup_journal=paths.get('adapter'))
        if paths:
            paths['adapter'].parent.mkdir(exist_ok=True)
            args = ['-I', str(observer_path()), '--output', str(startup_root / (identity + '.publication.jsonl')),
                    '--startup-output', str(paths['wire']), '--', protocol['target']['python'], *args]
        notifications = asyncio.Event()

        async def handler(message, *, event=notifications):
            if isinstance(message, ServerNotification) and isinstance(message.root, ToolListChangedNotification):
                event.set()

        params = StdioServerParameters(command=protocol['target']['python'], args=args, env=env)
        async with stdio_client(params) as (read, write), ClientSession(read, write, message_handler=handler) as session:
            initialized = await session.initialize()
            if not initialized.capabilities.tools or not initialized.capabilities.tools.listChanged:
                raise ValueError('Task adapter must advertise tool-list changes')
            names = {t.name for t in (await session.list_tools()).tools}
            # Listing is optional. A writer can advertise publish even if its
            # path preview was withheld, but must still refuse a premature write.
            startup_writer = bool(paths and phase == 'learn' and not direct)
            advertised = startup_writer and 'publish' in names
            expected = {'read', 'research', 'fixture_files', 'fixture_search'}
            if advertised:
                expected.add('publish')
                early = await session.call_tool('publish', {
                    'content': 'unverified', 'applicability': 'preflight', 'evidence_refs': []})
                if json.loads(early.content[0].text).get('reason') != 'publication_not_eligible':
                    raise ValueError('Startup publication requires an observed evidence reference')
            if names != expected:
                raise ValueError('Task adapter startup catalog mismatch')
            result = await session.call_tool('research', {})
            value = json.loads(result.content[0].text) if not result.isError else {}
            if result.isError or value.get('hit') is not False or value.get('reason') != 'no_relevant_trail':
                raise ValueError('Task adapter authenticated empty lookup failed')
            result = await session.call_tool('read', {} if direct else {'path': path})
            exhausted = bool(paths and limit == 1 and initialized.instructions.startswith(startup.HINT_PREFIXES))
            reference = not result.isError and bool(json.loads(result.content[0].text).get('evidence_ref'))
            if reference == exhausted:
                raise ValueError('Task adapter failed to mint evidence reference')
            if paths:
                budget_remaining = json.loads(result.content[-1].text)['research_budget']['remaining']
            eligible = phase == 'learn' and not direct and reference
            if eligible:
                await asyncio.wait_for(notifications.wait(), 5)
            names = {t.name for t in (await session.list_tools()).tools}
            if ('publish' in names) != (eligible or advertised) or 'ask' in names or 'push' in names:
                raise ValueError('Task adapter conditional publication catalog mismatch')
            roles[identity] = {
                'args': args, 'tools_after_read': sorted(names), 'evidence_reference': reference,
                'authenticated_empty_miss': not protocol.get('memory_disabled', False),
                'memory_disabled': protocol.get('memory_disabled', False), 'tools_changed_received': notifications.is_set(),
            }
        if paths:
            charged = startup.inspect(startup_root, identity, startup.hashes(paths), files, limit,
                                      configured=True, completed=True)['charged_units']
            if (direct and charged) or budget_remaining != max(0, limit - charged - 1):
                raise ValueError('Startup charge does not match the first real read quota')
            roles[identity]['startup_charged_units'] = charged
    return {'ok': True, 'adapter': 'task', 'roles': roles, 'errors': [],
            'sdk_discovery_refresh_verified': True, 'native_host_refresh_verified': False,
            'native_sessions': 0}

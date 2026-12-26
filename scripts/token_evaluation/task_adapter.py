"""Evaluator-only fixture boundary around the installed task-scoped adapter.

One process per task. No model invocation; no alternative product implementation.
"""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import TextContent

from colony.client import Client
from colony.evidence_refs import EvidenceError
from colony.task_mcp import TaskMCP
from colony.workflow import Workflow

try:
    from . import terminal
    from .read_contract import arguments as read_arguments
    from .read_contract import read_units
    from .research import Research, register_discovery_tools
    from .startup import StartupJournal
except ImportError:  # Launched as a pinned absolute script with target Python -I.
    import importlib.util
    spec = importlib.util.spec_from_file_location('evaluation_research', Path(__file__).with_name('research.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    Research = module.Research
    register_discovery_tools = module.register_discovery_tools
    spec = importlib.util.spec_from_file_location('evaluation_read_contract', Path(__file__).with_name('read_contract.py'))
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    read_units = module.read_units
    read_arguments = module.arguments
    spec = importlib.util.spec_from_file_location('evaluation_startup', Path(__file__).with_name('startup.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    StartupJournal = module.StartupJournal
    spec = importlib.util.spec_from_file_location('evaluation_terminal', Path(__file__).with_name('terminal.py'))
    terminal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(terminal)


class MemoryDisabledClient(Client):
    """Keep authorization and source validation local, with no memory transport or queue."""

    def _memory_probe(self, namespace, repository_id):
        return "empty"

    def ask(self, *args, **kwargs):
        return {"hit": False, "reason": "no_relevant_trail", "continue_research": True}

    def push(self, *args, **kwargs):
        return {"stored": False, "reason": "storage_disabled"}

    def request(self, *args, **kwargs):
        raise RuntimeError("The memory-disabled control cannot contact a memory server")


def create_server(home, repo, question, files, max_calls, *, read_only=False,
                  direct_path=None, remember=False, context_budget=None, startup_journal=None, initial_lookup=False,
                  trace_answer_guidance=False, initial_source_read=False, prepared_read_guidance=False,
                  initial_inventory_read=False, memory_disabled=False, answer_first=False, prior_definitions=()):
    research = Research(repo, max_calls, files)
    lock = asyncio.Lock()
    startup = StartupJournal(startup_journal, files) if startup_journal is not None else None

    # Trace expansion is data-dependent. Reserve each actual read at the same
    # admission boundary used by the product, including failed/denied reads.
    trace_paths = None
    trace_denied = 0

    def admit_read():
        nonlocal trace_denied
        if trace_paths is None:
            # Only model-dispatched reads are already reserved as a batch.
            return not initial_source_read or research.external_charge.get() or research.reserve(1) == 1
        if research.reserve(1):
            return True
        trace_denied += 1
        return False

    base = TaskMCP
    if initial_inventory_read:
        from colony.task_inventory import InventoryTaskMCP
        base = InventoryTaskMCP

    class BoundedTaskMCP(base):
        async def _trace(self, arguments):
            nonlocal trace_paths, trace_denied
            before = research.calls
            trace_paths, trace_denied = [], 0
            try:
                result = await super().call_tool('trace_read', arguments)
                value = json.loads(result[0].text)
                value['observed_trace_paths'] = trace_paths
                result[0].text = json.dumps(value, separators=(',', ':'))
                return research.annotate(result, research.calls - before, trace_denied)
            except Exception as exc:
                if research.calls == before and not trace_denied:
                    admit_read()  # Malformed calls also cost one attempt.
                research.failure(research.calls - before, trace_denied, tool_error=isinstance(exc, ToolError),
                                 prior_refs=getattr(exc, "prior_evidence_refs", None))
            finally:
                trace_paths = None

        _reader_remaining = None
        _source_remaining = None

        async def prepare_initial_reader_trace(self):
            trace = await super().prepare_initial_reader_trace()
            if trace is not None:
                self._reader_remaining = research.max_calls - research.calls
            return trace

        async def _initialization_instructions(self, fallback):
            instructions = await super()._initialization_instructions(fallback)
            if startup is not None:
                probe = getattr(self, 'writer_probe', None)
                if probe is not None:
                    probe = {**probe, 'route': 'terminal' if self.terminal_writer_ready else 'ordinary'}
                startup.initialize(instructions, reader_remaining=self._reader_remaining, writer_probe=probe,
                                   source_remaining=self._source_remaining,
                                   writer_remaining=getattr(self, 'writer_remaining', None),
                                   preview_decline=getattr(self._startup_files, 'preview_decline', None),
                                   completed_paths=getattr(self, '_reader_completed', ()))
            return instructions

        async def call_tool(self, name, arguments):
            # Adaptive research constructs its own client. Never dispatch that delegate.
            if memory_disabled and context_budget is not None and name == "research":
                return [TextContent(type="text", text=json.dumps(client.ask()))]
            if name == 'trace_read':
                async with lock:
                    return await self._trace(arguments)
            if name not in {'read', 'fixture_files', 'fixture_search'}:
                return await super().call_tool(name, arguments)
            async with lock:
                units = read_units(arguments) if name == 'read' else 1
                admitted = research.reserve(units)
                denied = units - admitted
                parsed = read_arguments({'arguments': arguments}) if name == 'read' else None
                batch = parsed.batch if parsed is not None else None
                if denied and batch is None:
                    research.failure(admitted, denied, limited=True)
                selected = ({'batch': [entry.model_dump() for entry in batch[:admitted]]}
                            if batch is not None and denied else arguments)
                research.validate_listing(name, arguments, "read")
                token = research.external_charge.set(True)
                try:
                    if batch is not None and not admitted:
                        result = [TextContent(type='text', text='{"results": []}')]
                    else:
                        result = await super().call_tool(name, selected)
                    if batch is not None and denied:
                        value = json.loads(result[0].text)
                        value['results'].extend({'error': 'Research call limit reached',
                                                 'evidence_ref': None} for _ in range(denied))
                        result[0].text = json.dumps(value)
                except Exception as exc:
                    # Preserve the installed target's static usage hint, never rejected argument text.
                    hint = getattr(self, 'read_error_hint', None) if name == 'read' else None
                    research.failure(admitted, denied, tool_error=isinstance(exc, ToolError), hint=hint,
                                     prior_refs=getattr(exc, "prior_evidence_refs", None))
                finally:
                    research.external_charge.reset(token)
                return research.annotate(result, admitted, denied)

    def read_path_allowed(path):
        try:
            research._path(path)
        except (OSError, ValueError, TypeError, RuntimeError):
            return False
        return True

    def admit_startup():
        return research.max_calls - research.calls if research.reserve(1) == 1 else None

    options = {} if context_budget is None else {'context_budget': context_budget}
    if answer_first:
        options["answer_first"] = True
    if prior_definitions:
        from colony.task_definitions import Definition
        options["prior_definitions"] = tuple(Definition(**item) for item in prior_definitions)
    if trace_answer_guidance:
        options['trace_answer_guidance'] = True
    if initial_lookup:
        options['read_path_allowed'] = read_path_allowed
    if startup is not None:
        options.update(startup_files=files, startup_file_unit_limit=max_calls,
                       startup_file_admission=admit_startup, startup_file_receipt=startup.charge,
                       read_path_allowed=read_path_allowed, read_admission=admit_read)
        if prepared_read_guidance:
            options['prepared_read_guidance'] = True
        options['read_remaining'] = lambda: research.max_calls - research.calls
    client = MemoryDisabledClient(home) if memory_disabled else Client(home)
    server = BoundedTaskMCP(Workflow(client, 'bench', repo, read_only=read_only), question,
                            direct_path=direct_path, remember=remember, **options)
    if startup and hasattr(server, 'definition_search'):
        def search(name):
            blocks = [json.loads(b.text) for b in research.search(name)]
            return [(b['path'], b['matches']) for b in blocks]
        server.definition_search = search
    original_read = server.evidence.read

    def read(path, start=1, end=None, *, offset=0, **private_options):
        if not read_path_allowed(path):
            raise EvidenceError('Path is outside fixture files')
        if trace_paths is not None:
            trace_paths.append(path)
        return original_read(path, start, end, offset=offset, **private_options)

    server.evidence.read = read

    register_discovery_tools(server, research)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('home', 'repo'):
        parser.add_argument('--' + flag, type=Path, required=True)
    parser.add_argument('--question', required=True)
    parser.add_argument('--files', type=json.loads, required=True)
    parser.add_argument('--max-calls', type=int, choices=range(1, 13), required=True)
    parser.add_argument('--direct-path')
    parser.add_argument('--remember', action='store_true')
    parser.add_argument('--memory-disabled', action='store_true')
    parser.add_argument('--read-only', action='store_true')
    parser.add_argument('--context-budget', type=int)
    parser.add_argument('--context-encoding', choices=('utf8_bytes', 'o200k_base'))
    parser.add_argument('--startup-journal', type=Path)
    parser.add_argument('--prepare-inventory-read', type=json.loads)
    parser.add_argument('--prepare-source-read', metavar='TASK_ID')
    parser.add_argument('--prepared-read-guidance', action='store_true')
    parser.add_argument('--prepare-initial-trace', action='store_true')
    parser.add_argument('--terminal-writer', choices=('inline', 'tool'))
    parser.add_argument('--trace-answer-guidance', action='store_true')
    parser.add_argument('--writer-handoff', action='store_true')
    parser.add_argument('--initial-reader-trace', action='store_true')
    parser.add_argument('--compact-initial-lookup', action='store_true')
    parser.add_argument('--prepare-initial-lookup', metavar='TASK_ID')
    # Controlled host only. Never sourced from a task label or model argument.
    guidance = parser.add_mutually_exclusive_group()
    guidance.add_argument('--legacy-lookup-guidance', action='store_true')
    guidance.add_argument('--standalone-source-guidance', action='store_true')
    parser.add_argument('--definition-mode', choices=('defer', 'suppress'))
    parser.add_argument('--module-spans', action='store_true')
    parser.add_argument('--lean-module', action='store_true', help='Compact verified module prompts and one local helper')
    parser.add_argument('--prepare-definition', action='store_true')
    parser.add_argument('--definition-reader', action='store_true')
    parser.add_argument('--prepare-imports', action='store_true')
    parser.add_argument('--prior-definitions', type=json.loads, default=[])
    args = parser.parse_args()
    if args.lean_module and not args.module_spans:
        parser.error("Lean preparation requires --module-spans")
    if args.module_spans and not (args.definition_reader or (args.definition_mode and args.prepare_definition)):
        parser.error("Module spans require a prepared definition host")
    if args.prepare_imports and not args.definition_reader:
        parser.error("Import preparation requires a definition reader")
    if args.definition_reader and (not args.read_only or not args.prepare_initial_lookup
                                   or args.initial_reader_trace or args.prepare_source_read
                                   or args.prepare_inventory_read or args.prepare_initial_trace):
        parser.error("Definition reader requires a dedicated read-only lookup")
    if args.definition_mode and (args.read_only or args.remember or args.direct_path or not args.prepare_initial_trace):
        parser.error("Definition handoff requires an ordinary prepared writer")
    budget = None
    if args.context_budget is not None or args.context_encoding is not None:
        # Runtime capability check, not an implementation of adaptive behavior.
        from colony.cli import _context_budget
        budget = _context_budget(args)
    server = create_server(args.home, args.repo, args.question, args.files, args.max_calls,
                           direct_path=args.direct_path, remember=args.remember,
                           read_only=args.read_only, context_budget=budget, memory_disabled=args.memory_disabled,
                           startup_journal=args.startup_journal, initial_lookup=bool(args.prepare_initial_lookup),
                           trace_answer_guidance=args.trace_answer_guidance,
                           prepared_read_guidance=args.prepared_read_guidance,
                           initial_inventory_read=args.prepare_inventory_read is not None,
                           initial_source_read=bool(args.prepare_source_read),
                           answer_first=bool(args.definition_mode), prior_definitions=args.prior_definitions)

    server.legacy_lookup_guidance = not args.standalone_source_guidance

    async def serve_inventory():
        from colony.task_inventory import FilePin, RepositorySnapshot
        if (not args.prepared_read_guidance or args.prepare_source_read != args.prepare_initial_lookup
                or args.context_budget is not None or args.startup_journal is None):
            raise ValueError('Invalid inventory preparation')
        pins = tuple(FilePin(*pin) for pin in args.prepare_inventory_read)
        files = {f.path: f.sha256 for f in pins}
        generation = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':'),
                                               ensure_ascii=False).encode()).hexdigest()
        snapshot = RepositorySnapshot(generation, pins, True, True,
                                      lambda g: g == generation and Research.complete_scope(args.repo, files))

        async def list_files():
            result = await server.call_tool('fixture_files', {})
            return getattr(result, 'content', result)[0].text.splitlines()

        delivered = []
        receipt = await server.prepare_initial_inventory_read(snapshot, list_files,
                                                              lambda text: delivered.append(text) or True)
        if receipt is None:
            return False
        packet = {'kind': 'inventory_read', 'version': 1, 'task_id': args.prepare_initial_lookup,
                  'question_sha256': hashlib.sha256(args.question.encode()).hexdigest(),
                  'snapshot_sha256': generation, 'paths': sorted(files),
                  'suffix': delivered[0] if delivered else '', **receipt}
        print(json.dumps(packet, separators=(',', ':')), flush=True)
        await server.run_stdio_async()
        return True

    async def serve_source():
        if not args.prepare_source_read:
            return False
        delivered = []

        def deliver(text):
            delivered.append(text)
            return True

        receipt = await server.prepare_initial_source_read(deliver)
        if receipt is None:
            return False
        if not args.direct_path:
            server._source_remaining = receipt['research_budget']['remaining']
        guided = args.prepared_read_guidance and not args.direct_path and receipt['outcome'] == 'delivered'
        packet = {'kind': 'source_read', 'version': 2 if guided else 1, 'task_id': args.prepare_source_read,
                  'question_sha256': hashlib.sha256(args.question.encode()).hexdigest(),
                  'suffix': delivered[0] if delivered else '', **receipt}
        if args.terminal_writer:
            packet = {'trace': packet, 'channel': None}
        print(json.dumps(packet, separators=(',', ':')), flush=True)
        await server.run_stdio_async()
        return True

    try:
        if args.definition_mode:
            async def serve_definition():
                with terminal.adapter_channel(server, definition_mode=args.definition_mode) as endpoint:
                    packet = {"trace": None, "channel": endpoint}
                    if args.prepare_definition:
                        packet["definition_read"] = (server.prepare_module_spans(lean=args.lean_module) if args.module_spans
                                                     else await server.prepare_definition_read())
                    print(json.dumps(packet), flush=True)
                    await server.run_stdio_async()
            asyncio.run(serve_definition())
        elif args.prepare_initial_lookup:
            async def serve_lookup():
                if args.prepare_inventory_read is not None and await serve_inventory():
                    return
                if await serve_source():
                    return
                packet = {'kind': 'lookup', 'task_id': args.prepare_initial_lookup,
                          'question_sha256': hashlib.sha256(args.question.encode()).hexdigest(), 'suffix': ''}

                def deliver(text):
                    packet['suffix'] = text
                    return True

                def deliver_complete(visible, full):
                    packet['verified_suffix'] = full
                    return deliver(visible)

                options = {'deliver_complete': deliver_complete} if args.compact_initial_lookup else {}
                if args.definition_reader:
                    if args.module_spans:
                        # A location is never an answer hit. Account for it on the source receipt.
                        packet['outcome'], page = 'ineligible', server.prepare_module_spans(lean=args.lean_module)
                    else:
                        packet['outcome'], page = await server.prepare_definition_lookup(
                            deliver, prepare_imports=args.prepare_imports, **options)
                    print(json.dumps({"lookup": packet, "definition_read": page}), flush=True)
                    await server.run_stdio_async()
                    return
                packet['outcome'] = await server.prepare_initial_lookup(deliver, **options)
                if args.initial_reader_trace and packet['outcome'] == 'ineligible':
                    trace = await server.prepare_initial_reader_trace()
                    if trace is not None:
                        packet = {'kind': 'reader_trace', 'task_id': args.prepare_initial_lookup,
                                  'question_sha256': packet['question_sha256'], **trace}
                        if args.prepared_read_guidance and server._reader_completed:
                            packet['version'] = 3
                print(json.dumps(packet, separators=(',', ':')), flush=True)
                await server.run_stdio_async()

            asyncio.run(serve_lookup())
        elif args.prepare_initial_trace:
            async def serve():
                if await serve_source():
                    return
                prepare = getattr(server, 'prepare_initial_caller_trace', None)
                if args.terminal_writer:
                    record = await server.prepare_initial_caller_trace(
                        terminal=True, for_handoff=args.terminal_writer == 'tool')
                    if server.terminal_writer_ready:
                        with terminal.adapter_channel(server) as endpoint:
                            print(json.dumps({'trace': record, 'channel': endpoint}), flush=True)
                            await server.run_stdio_async()
                        return
                    print(json.dumps({'trace': record, 'channel': None}), flush=True)
                    await server.run_stdio_async()
                    return
                if args.writer_handoff:
                    record = await server.prepare_initial_caller_trace(for_handoff=True)
                else:
                    record = await prepare() if prepare else None
                print(json.dumps(record, separators=(',', ':')), flush=True)
                await server.run_stdio_async()
            asyncio.run(serve())
        elif args.prepare_source_read:
            async def serve_direct():
                if not await serve_source():
                    print('null', flush=True)
                    await server.run_stdio_async()
            asyncio.run(serve_direct())
        else:
            server.run(transport='stdio')
    finally:
        server.evidence.close()


if __name__ == '__main__':
    main()

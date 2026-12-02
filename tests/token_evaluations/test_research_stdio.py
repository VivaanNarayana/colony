"""Actual local stdio MCP shapes/budget; no models or external network."""
import asyncio
import hashlib
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from scripts.token_evaluation.runtime import environment


def test_actual_research_mcp_blocks_validation_eof_and_hard_budget(evaluation_tmp_path):
    root = evaluation_tmp_path / 'source'
    root.mkdir()
    (root / 'a.py').write_bytes(b'one\ncommon\n')
    (root / 'b.py').write_bytes(b'common\n')
    (root / 'AGENTS.md').write_bytes(b'private instructions')
    script = Path(__file__).resolve().parents[2] / 'scripts/token_evaluation/research.py'
    parameters = StdioServerParameters(command=sys.executable,
        args=['-I', str(script), '--root', str(root), '--max-calls', '8', '--files', '["a.py","b.py"]'],
        env=environment(evaluation_tmp_path))

    async def control():
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listing = await session.list_tools()
            assert {t.name for t in listing.tools} == {'fixture_files', 'fixture_read', 'fixture_search'}
            assert all(t.outputSchema is None for t in listing.tools)
            files = await session.call_tool('fixture_files', {})
            assert files.content[0].text == 'a.py\nb.py'
            source = await session.call_tool('fixture_read', {'path': 'a.py', 'start': 2, 'lines': 1})
            assert json.loads(source.content[0].text) == {
                'path': 'a.py', 'sha256': hashlib.sha256(b'one\ncommon\n').hexdigest(),
                'start': 2, 'end': 2, 'content': 'common'}
            missing = await session.call_tool('fixture_search', {'query': 'absent'})
            assert len(missing.content) == 1
            assert json.loads(missing.content[0].text)['research_budget']['remaining'] == 5
            multi = await session.call_tool('fixture_search', {'query': 'common'})
            assert {json.loads(block.text)['path'] for block in multi.content[:-1]} == {'a.py', 'b.py'}
            one = await session.call_tool('fixture_search', {'query': 'one'})
            assert len(one.content) == 2
            eof = await session.call_tool('fixture_read', {'path': 'a.py', 'start': 99})
            assert json.loads(eof.content[0].text)['content'] == ''
            invalid = await session.call_tool('fixture_read', {'path': 'a.py', 'lines': True})
            assert invalid.isError
            private = await session.call_tool('fixture_read', {'path': 'AGENTS.md'})
            assert private.isError
            limited = await session.call_tool('fixture_files', {})
            assert limited.isError and 'limit' in limited.content[0].text.lower()
            for result in [files, source, missing, multi, one, eof, invalid, private, limited]:
                assert result.structuredContent is None
                assert 'structuredContent' not in result.model_dump(exclude_none=True)
    asyncio.run(asyncio.wait_for(control(), timeout=30))


def test_actual_unknown_and_malformed_calls_are_both_charged(evaluation_tmp_path):
    script = Path(__file__).resolve().parents[2] / 'scripts/token_evaluation/research.py'
    parameters = StdioServerParameters(command=sys.executable,
        args=['-I', str(script), '--root', str(evaluation_tmp_path), '--max-calls', '2', '--files', '[]'],
        env=environment(evaluation_tmp_path))

    async def control():
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            unknown = await session.call_tool('not_a_tool', {})
            invalid = await session.call_tool('fixture_read', {'path': 'a', 'start': False})
            limited = await session.call_tool('fixture_files', {})
            for result in [unknown, invalid, limited]:
                assert result.isError and result.structuredContent is None
            assert 'limit' in limited.content[0].text.lower()
    asyncio.run(asyncio.wait_for(control(), timeout=30))

"""Task host preamble: one first-input JSON line, followed by ordinary MCP stdio."""

import argparse
import asyncio
import json
from pathlib import Path

from colony.client import Client
from colony.task_mcp import TaskMCP
from colony.workflow import Workflow


async def serve(args):
    task = TaskMCP(Workflow(Client(args.home), args.ns, args.repo, read_only=True), args.question)

    attempted = False

    def send_input(suffix):
        nonlocal attempted
        attempted = True
        first_input = {"role": "user", "content": args.question + suffix}
        print(json.dumps(first_input, ensure_ascii=True), flush=True)
        return True

    try:
        outcome = await task.prepare_initial_lookup(send_input)
        if outcome != "delivered":
            # A broken output pipe has an unknown delivery outcome. Never resend data.
            if attempted:
                return
            send_input("")
        await task.run_stdio_async()
    finally:
        task.evidence.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--ns", required=True)
    parser.add_argument("--question", required=True)
    asyncio.run(serve(parser.parse_args()))

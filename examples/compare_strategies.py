"""Run the full strategy comparison benchmark and print Markdown output."""

import asyncio

from agent_retry_lab.benchmarks.reporters import format_markdown
from agent_retry_lab.benchmarks.runner import run_benchmark


async def main() -> None:
    report = await run_benchmark(seed=42)
    print(format_markdown(report))


if __name__ == "__main__":
    asyncio.run(main())

"""Minimal reproducible lost-response duplicate attachment demo.

Modeled after https://github.com/coder/coder/issues/27646.
"""

import asyncio
import tempfile
from pathlib import Path

from agent_retry_lab.benchmarks.runner import run_single_scenario
from agent_retry_lab.domain.enums import StrategyName
from agent_retry_lab.simulation.scenarios import get_scenario


async def main() -> None:
    scenario = get_scenario("attach_file_lost_response", seed=42)
    with tempfile.TemporaryDirectory(prefix="arl_demo_") as tmp:
        work = Path(tmp)
        naive = await run_single_scenario(
            scenario=scenario,
            strategy=StrategyName.NAIVE_RETRY,
            work_dir=work,
        )
        safe = await run_single_scenario(
            scenario=scenario,
            strategy=StrategyName.IDEMPOTENCY_RECOVERY,
            work_dir=work,
        )

    print(f"Scenario: {scenario.title}")
    print(
        f"  naive_retry:          expected={naive.expected_side_effects} "
        f"actual={naive.actual_side_effects} duplicates={naive.duplicate_side_effects} "
        f"false_success={naive.incorrect_success_claim}"
    )
    print(
        f"  idempotency_recovery: expected={safe.expected_side_effects} "
        f"actual={safe.actual_side_effects} duplicates={safe.duplicate_side_effects} "
        f"false_success={safe.incorrect_success_claim} decision={safe.decision}"
    )


if __name__ == "__main__":
    asyncio.run(main())

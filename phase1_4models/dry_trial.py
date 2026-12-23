"""Exercise upstream creation and policy, stop at Trial.run. No evaluation and no CLI."""

import asyncio, tempfile
from unittest.mock import patch
from ic_atlas_harbor.digital.runner import (
    Trial,
    TrialConfig,
    run_trial,
    GuardedDockerEnvironment,
)
from manage import SLOTS, config, load, NativeAgent


async def inspect(trial):
    assert isinstance(trial.agent, NativeAgent)
    assert isinstance(trial.agent_environment, GuardedDockerEnvironment)
    assert trial.agent_environment._reference_check is None
    policy = load(trial.paths.trial_dir / "execution_policy.json")
    assert policy == dict(
        mode="solving-rollout",
        reference_check=None,
        solution_injection_authorized=False,
        no_model_calls=False,
    )
    assert trial._agent_timeout_sec == 57600
    print(
        trial.agent.slot["run_id"],
        trial.agent.name(),
        policy["mode"],
        trial.agent_environment.public_config["budget_n"],
    )


async def main():
    with patch.object(Trial, "run", inspect):
        for x in SLOTS[:8]:
            with tempfile.TemporaryDirectory() as tmp:
                c = config(x, x["run_id"])
                c["trials_dir"] = tmp
                await run_trial(TrialConfig.model_validate(c))


if __name__ == "__main__":
    asyncio.run(main())

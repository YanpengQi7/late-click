"""NOT the defaults: starts the unmodified example of the OpenAI Agents SDK with options that it does not set itself.

  --timeout S   ModelSettings(timeout=S), the SDK's documented limit for each model call
  --retries N   ModelSettings(retry=ModelRetrySettings(max_retries=N, policy=provider_suggested or network_error))
  --stream      Runner.run_streamed instead of Runner.run

The example's file stays as it is. Two names in its module are replaced in memory. It runs inside the SDK's own venv.
"""
import argparse
import asyncio
import os
import sys

p = argparse.ArgumentParser()
p.add_argument("--timeout", type=float)
p.add_argument("--retries", type=int)
p.add_argument("--stream", action="store_true")
a = p.parse_args()

sys.path[0] = os.getcwd()  # the clone, as with python -m, not the folder of this file
import agents  # noqa: E402
from examples.tools import computer_use as example  # noqa: E402

settings = {}
if a.timeout is not None:
    settings["timeout"] = a.timeout
if a.retries is not None:
    policies = agents.retry_policies
    settings["retry"] = agents.ModelRetrySettings(
        max_retries=a.retries, policy=policies.any(policies.provider_suggested(), policies.network_error()))
example.ModelSettings = lambda **own: agents.ModelSettings(**own, **settings)


class StreamedRunner:
    @staticmethod
    async def run(agent, prompt):
        result = agents.Runner.run_streamed(agent, prompt)
        async for _ in result.stream_events():
            pass
        return result


if a.stream:
    example.Runner = StreamedRunner
asyncio.run(example.computer_per_request())

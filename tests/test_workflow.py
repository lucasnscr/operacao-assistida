import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from operacao.workflow import ACTIVITY, WORKFLOW, AssistedOpsWorkflow

pytestmark = pytest.mark.integration


@activity.defn(name=ACTIVITY)
async def unavailable_model(payload: dict) -> dict:
    raise ApplicationError("Ollama indisponível", non_retryable=True)


async def wait_for(handle, condition):
    async with asyncio.timeout(5):
        while True:
            state = await handle.query("status")
            if condition(state):
                return state
            await asyncio.sleep(0.04)


async def test_pilot_rejects_unbound_evidence_and_allows_fallback_review():
    queue = f"test-assisted-{uuid4()}"
    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(
            env.client,
            task_queue=queue,
            workflows=[AssistedOpsWorkflow],
            activities=[unavailable_model],
        ):
            handle = await env.client.start_workflow(
                WORKFLOW,
                {"execution": {"mode": "real", "provider": "ollama", "model": "qwen"}},
                id=str(uuid4()),
                task_queue=queue,
            )
            await wait_for(
                handle, lambda state: state["status"] == "awaiting_deployment"
            )
            base = {
                "service": "catalogo-piloto",
                "environment": "homologacao",
                "deployment_id": "pilot",
                "artifact_digest": "sha256:" + "a" * 64,
            }

            async def publish(event_id, offset, **data):
                return await handle.execute_update(
                    "receive",
                    {
                        **base,
                        "event_id": event_id,
                        **data,
                        "at": (now + timedelta(milliseconds=offset)).isoformat(),
                    },
                )

            now = await env.get_current_time() - timedelta(seconds=2)
            assert (
                await publish(
                    "release", 0, type="deployment.completed", commit_sha="b" * 40
                )
            )["accepted"]
            sample = {
                "type": "latency.observed",
                "p95_ms": 410,
                "requests_per_minute": 60,
            }
            assert not (
                await publish("wrong", 1, **{**sample, "deployment_id": "other"})
            )["accepted"]
            assert not (await publish("stale", -31_000, **sample))["accepted"]
            assert (await publish("first", 10, **sample))["accepted"]
            assert (await publish("first", 10, **sample))["duplicate"]
            assert not (await publish("first", 10, **{**sample, "p95_ms": 450}))[
                "accepted"
            ]
            assert not (await publish("frozen", 10, **sample))["accepted"]
            assert (
                await publish("low-traffic", 20, **{**sample, "requests_per_minute": 5})
            )["accepted"]
            await wait_for(
                handle,
                lambda state: state["health"] == "insufficient"
                and len(state["history"]) == 2,
            )
            assert (await publish("third", 30, **sample))["accepted"]
            assert (await publish("fourth", 40, **{**sample, "p95_ms": 420}))[
                "accepted"
            ]

            state = await wait_for(handle, lambda state: state["pending"] is not None)
            pending = state["pending"]
            assert pending["draft_source"] == "fallback"
            assert "420 ms" in pending["message"]
            assert [row["status"] for row in state["history"]] == [
                "above_warning",
                "insufficient",
                "above_warning",
                "pre_alert",
            ]
            decision = {
                "cycle": pending["cycle"],
                "digest": pending["digest"],
                "decision": "approve",
            }
            assert not (
                await handle.execute_update("decide", {**decision, "digest": "f" * 64})
            )["accepted"]
            assert (await handle.execute_update("decide", decision))["accepted"]
            assert not (await handle.execute_update("decide", decision))["accepted"]
            state = await wait_for(handle, lambda state: state["pending"] is None)
            assert state["history"][-1]["delivery_status"] == "simulated_delivery"
            await handle.cancel()

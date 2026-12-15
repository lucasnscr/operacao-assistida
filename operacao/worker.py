import asyncio
import os

from temporalio.client import Client
from temporalio.worker import Worker

from .agent import draft_notice
from .workflow import QUEUE, AssistedOpsWorkflow


async def main():
    client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233"))
    await Worker(
        client,
        task_queue=QUEUE,
        workflows=[AssistedOpsWorkflow],
        activities=[draft_notice],
    ).run()


if __name__ == "__main__":
    asyncio.run(main())

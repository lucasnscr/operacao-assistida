import hmac
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from .contracts import Approval, Start
from .events import SentinelaEvent
from .workflow import QUEUE, WORKFLOW

RPC_TIMEOUT = timedelta(seconds=6)


@asynccontextmanager
async def lifespan(app):
    tokens = (os.getenv("OPERATOR_TOKEN", ""), os.getenv("SENTINELA_TOKEN", ""))
    if min(map(len, tokens)) < 32 or tokens[0] == tokens[1]:
        raise RuntimeError(
            "Configure dois tokens locais distintos com pelo menos 32 caracteres."
        )
    app.state.client = await Client.connect(
        os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    )
    yield


app = FastAPI(title="Operação Assistida", lifespan=lifespan)


@app.exception_handler(RPCError)
async def temporal_error(request, exc):
    from fastapi.responses import JSONResponse

    if exc.status == RPCStatusCode.NOT_FOUND:
        return JSONResponse({"detail": "Monitor não encontrado."}, status_code=404)
    if exc.status == RPCStatusCode.FAILED_PRECONDITION:
        return JSONResponse({"detail": "O monitor já foi encerrado."}, status_code=409)
    return JSONResponse(
        {"detail": "Monitor temporariamente indisponível."}, status_code=503
    )


def verify(header, name):
    expected = "Bearer " + os.environ[name]
    if not hmac.compare_digest(header.encode(), expected.encode()):
        raise HTTPException(401, "Token inválido.")


def operator(authorization: str = Header(default="")):
    verify(authorization, "OPERATOR_TOKEN")


def bridge(authorization: str = Header(default="")):
    verify(authorization, "SENTINELA_TOKEN")


def handle(request, run_id):
    return request.app.state.client.get_workflow_handle(f"assisted-ops-{run_id}")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/config", dependencies=[Depends(operator)])
def config():
    return {"qwen": os.getenv("QWEN_MODEL")}


@app.put("/api/runs/{run_id}", status_code=202, dependencies=[Depends(operator)])
async def start(run_id: UUID, body: Start, request: Request):
    execution = {"mode": "demo"}
    if body.mode == "qwen":
        model = os.getenv("QWEN_MODEL")
        if not model:
            raise HTTPException(422, "Configure QWEN_MODEL ou use a demonstração.")
        execution = {"mode": "real", "model": model}
    flow = handle(request, run_id)
    try:
        await request.app.state.client.start_workflow(
            WORKFLOW,
            {"execution": execution},
            id=flow.id,
            task_queue=QUEUE,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            memo={"execution": execution},
            execution_timeout=timedelta(days=7),
            rpc_timeout=RPC_TIMEOUT,
        )
    except WorkflowAlreadyStartedError:
        existing = await flow.describe(rpc_timeout=RPC_TIMEOUT)
        if (await existing.memo()).get("execution") != execution:
            raise HTTPException(
                409, "O identificador já pertence a outra configuração."
            ) from None
    return {"id": str(run_id)}


@app.get("/api/runs/{run_id}", dependencies=[Depends(operator)])
async def status(run_id: UUID, request: Request):
    flow = handle(request, run_id)
    info = await flow.describe(rpc_timeout=RPC_TIMEOUT)
    if info.status == WorkflowExecutionStatus.RUNNING:
        return await flow.query("status", rpc_timeout=RPC_TIMEOUT)
    return {"status": info.status.name.lower() if info.status else "unknown"}


async def update(request, run_id, operation, body):
    result = await handle(request, run_id).execute_update(
        operation, body.model_dump(mode="json"), rpc_timeout=RPC_TIMEOUT
    )
    if not result["accepted"]:
        raise HTTPException(409, result["reason"])
    return result


@app.post("/api/runs/{run_id}/events", dependencies=[Depends(bridge)])
async def receive(run_id: UUID, body: SentinelaEvent, request: Request):
    return await update(request, run_id, "receive", body)


@app.post("/api/runs/{run_id}/decisions", dependencies=[Depends(operator)])
async def approve(run_id: UUID, body: Approval, request: Request):
    return await update(request, run_id, "decide", body)


@app.delete("/api/runs/{run_id}", status_code=202, dependencies=[Depends(operator)])
async def cancel(run_id: UUID, request: Request):
    await handle(request, run_id).cancel(rpc_timeout=RPC_TIMEOUT)
    return {"status": "cancelling"}


app.mount(
    "/", StaticFiles(directory=Path(__file__).parent / "web", html=True), name="panel"
)

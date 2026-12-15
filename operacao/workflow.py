"""Long-lived, event-driven monitor for one simulated release."""

import asyncio
import hashlib
import json
from datetime import datetime, timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

WORKFLOW = "AssistedOpsV1"
QUEUE = "assisted-ops"
ACTIVITY = "assisted_ops_draft_v1"
PRE_ALERT_MS = 400
INCIDENT_MS = 500
MIN_RPM = 15
WINDOW_AGE = timedelta(seconds=30)
APPROVAL_TIMEOUT = timedelta(minutes=10)
EVENT_LIMIT = 100


def message_digest(cycle, message):
    wire = {"cycle": cycle, "destination": "internal-demo", "message": message}
    return hashlib.sha256(json.dumps(wire, sort_keys=True).encode()).hexdigest()


def timestamp(event):
    return datetime.fromisoformat(event["at"])


def reject(reason):
    return {"accepted": False, "reason": reason}


@workflow.defn(name=WORKFLOW)
class AssistedOpsWorkflow:
    def __init__(self):
        self.state = {
            "flow": "assisted-ops",
            "status": "awaiting_deployment",
            "health": None,
            "deployment": None,
            "history": [],
            "pending": None,
        }
        self.inbox = []
        self.events = {}
        self.deployment = None
        self.latest_window = None
        self.streak = 0
        self.recovery_streak = 0
        self.episode_open = False
        self.decision = None

    @workflow.query
    def status(self) -> dict:
        return self.state

    @workflow.update
    def receive(self, event: dict) -> dict:
        key = event["event_id"]
        if key in self.events:
            if self.events[key] == event:
                return {"accepted": True, "duplicate": True}
            return reject("O identificador já foi usado com outro conteúdo.")
        if len(self.events) >= EVENT_LIMIT:
            return reject("O piloto atingiu o limite de 100 eventos.")
        observed = timestamp(event)
        age = workflow.now() - observed
        if not -timedelta(seconds=2) <= age <= WINDOW_AGE:
            return reject("O evento está fora da janela de atualização do piloto.")
        if event["type"] == "deployment.completed":
            if self.deployment:
                return reject("O piloto acompanha um deploy por execução.")
            self.deployment = event
        else:
            if not self.deployment or any(
                event[field] != self.deployment[field]
                for field in (
                    "deployment_id",
                    "artifact_digest",
                    "service",
                    "environment",
                )
            ):
                return reject("A observação não pertence ao deploy desta execução.")
            if observed <= timestamp(self.latest_window or self.deployment):
                return reject(
                    "A janela não é posterior à última observação ou ao deploy."
                )
            self.latest_window = event
        self.events[key] = event
        self.inbox.append(event)
        return {"accepted": True, "duplicate": False}

    @workflow.update
    def decide(self, payload: dict) -> dict:
        pending = self.state["pending"]
        if not pending or any(
            pending[field] != payload[field] for field in ("cycle", "digest")
        ):
            return reject("A versão do alerta não está pendente.")
        if workflow.now().isoformat() >= pending["expires_at"]:
            return reject("A aprovação expirou.")
        if self.decision is not None or payload["decision"] not in {
            "approve",
            "reject",
        }:
            return reject("A decisão já foi registrada ou é inválida.")
        self.decision = payload["decision"]
        return {"accepted": True}

    @workflow.run
    async def run(self, payload: dict) -> dict:
        self.state["execution"] = payload.get("execution", {"mode": "demo"})
        while True:
            await workflow.wait_condition(lambda: bool(self.inbox))
            event = self.inbox.pop(0)
            if event["type"] == "deployment.completed":
                self.state.update(
                    deployment=event, status="monitoring", health="insufficient"
                )
                continue
            await self.evaluate(event)

    async def evaluate(self, event):
        value = event["p95_ms"]
        row = {"cycle": len(self.state["history"]) + 1, "value": value, **event}
        self.state["history"].append(row)
        self.state["status"] = "monitoring"
        if len(self.state["history"]) > 1:
            previous = self.state["history"][-2]
            if timestamp(event) - timestamp(previous) > WINDOW_AGE:
                self.streak = self.recovery_streak = 0
        if event["requests_per_minute"] < MIN_RPM:
            self.streak = self.recovery_streak = 0
            row["status"] = self.state["health"] = "insufficient"
            return
        if value >= PRE_ALERT_MS:
            self.recovery_streak = 0
            self.streak += 1
            severity = "incident" if value >= INCIDENT_MS else "pre_alert"
            if severity == "incident" or self.streak >= 2:
                row["status"] = self.state["health"] = severity
                if not self.episode_open:
                    self.episode_open = True
                    await self.review(row, severity)
            else:
                row["status"] = "above_warning"
            return
        self.streak = 0
        self.recovery_streak += 1
        health = "normal"
        if self.episode_open and self.recovery_streak < 2:
            health = "recovering"
        elif self.episode_open:
            self.episode_open = False
            health = "recovered"
        row["status"] = self.state["health"] = health

    async def review(self, row, severity):
        value = row["value"]
        label = "Pré-alerta" if severity == "pre_alert" else "Incidente"
        message = (
            f"{label} em {row['service']} ({row['environment']}). "
            f"Latência p95 de {value:g} ms. Limiar de pré-alerta: {PRE_ALERT_MS} ms. "
            f"Limite operacional: {INCIDENT_MS} ms. Deploy {row['deployment_id']}."
        )
        if severity == "pre_alert":
            message += (
                " Duas janelas consecutivas atingiram o limiar com tráfego suficiente."
            )
        execution = self.state["execution"]
        row["draft_source"] = "demo" if execution["mode"] == "demo" else "fallback"
        if execution["mode"] == "real":
            self.state["status"] = "drafting_alert"
            try:
                row["draft"] = await workflow.execute_activity(
                    ACTIVITY,
                    {"model": execution["model"], "facts": message},
                    start_to_close_timeout=timedelta(seconds=150),
                    schedule_to_close_timeout=timedelta(seconds=160),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
            except ActivityError:
                message += " Consulte as métricas de latência e erros do serviço."
            else:
                row["draft_source"] = "qwen"
                message += " Sugestão do Qwen: " + row["draft"]["artifact"]["message"]
        else:
            message += " Consulte as métricas de latência e erros do serviço."
        cycle = row["cycle"]
        digest = message_digest(cycle, message)
        self.decision = None
        self.state.update(
            status="awaiting_approval",
            pending={
                "cycle": cycle,
                "message": message,
                "digest": digest,
                "destination": "internal-demo",
                "draft_source": row["draft_source"],
                "expires_at": (workflow.now() + APPROVAL_TIMEOUT).isoformat(),
            },
        )
        try:
            await workflow.wait_condition(
                lambda: self.decision is not None, timeout=APPROVAL_TIMEOUT
            )
        except asyncio.TimeoutError:
            row["delivery_status"] = "expired"
        if self.decision == "approve":
            row.update(
                delivery_status="simulated_delivery",
                receipt_id=f"{workflow.info().workflow_id}/{cycle}",
            )
        elif self.decision == "reject":
            row["delivery_status"] = "rejected"
        row.update(digest=digest, message=message)
        self.state.update(pending=None, status="monitoring")

"""Wire contracts for the local Sentinela bridge."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints

from .contracts import Contract

EventID = Annotated[str, StringConstraints(pattern=r"^[\w:.-]{1,180}$")]
Commit = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{40}$")]
Artifact = Annotated[str, StringConstraints(pattern=r"^sha256:[a-f0-9]{64}$")]


class SourceEvent(Contract):
    event_id: EventID
    at: AwareDatetime
    service: Literal["catalogo-piloto"]
    environment: Literal["homologacao"]
    deployment_id: EventID
    artifact_digest: Artifact


class Deployment(SourceEvent):
    type: Literal["deployment.completed"]
    commit_sha: Commit


class Window(SourceEvent):
    type: Literal["latency.observed"]
    p95_ms: float = Field(ge=0, le=100_000)
    requests_per_minute: float = Field(ge=0)


SentinelaEvent = Annotated[Deployment | Window, Field(discriminator="type")]

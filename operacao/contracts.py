from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Start(Contract):
    mode: Literal["demo", "qwen"] = "demo"


class Approval(Contract):
    cycle: int = Field(ge=1, le=100)
    digest: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    decision: Literal["approve", "reject"]

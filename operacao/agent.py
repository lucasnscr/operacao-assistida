"""Redação opcional com Qwen. O workflow mantém os fatos e a política."""

import os
from urllib.parse import urlsplit

import httpx
from openai import AsyncOpenAI
from pydantic import BaseModel, Field
from pydantic_ai import Agent, UsageLimits
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.output import NativeOutput
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.ollama import OllamaProvider
from temporalio import activity
from temporalio.exceptions import ApplicationError

ACTIVITY = "assisted_ops_draft_v1"


class Draft(BaseModel):
    message: str = Field(min_length=1, max_length=350)


@activity.defn(name=ACTIVITY)
async def draft_notice(payload: dict) -> dict:
    model_name = payload["model"]
    endpoint = os.environ["OLLAMA_URL"]
    url = urlsplit(endpoint)
    if (
        url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1", "host.docker.internal"}
        or url.username is not None
        or url.path != "/v1"
        or url.query
        or url.fragment
        or model_name != os.getenv("QWEN_MODEL")
        or not model_name.lower().startswith("qwen")
        or "cloud" in model_name.lower()
    ):
        raise ApplicationError("Endpoint ou modelo local inválido.", non_retryable=True)
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=140) as http:
            client = AsyncOpenAI(
                api_key="ollama-local",
                base_url=endpoint,
                max_retries=0,
                http_client=http,
            )
            model = OpenAIChatModel(
                model_name,
                provider=OllamaProvider(openai_client=client),
                profile=OpenAIModelProfile(supports_json_schema_output=True),
                settings={
                    "temperature": 0.1,
                    "extra_body": {"reasoning_effort": "none"},
                },
            )
            agent = Agent(
                model,
                output_type=NativeOutput(Draft),
                instructions=(
                    "Escreva em português uma orientação curta para consultar os painéis "
                    "de latência e erros. Não invente causas, ações de infraestrutura, "
                    "métricas ou números. O pedido contém apenas fatos de simulação."
                ),
                model_settings={"max_tokens": 600},
                retries=1,
                instrument=False,
            )
            result = await agent.run(
                payload["facts"], usage_limits=UsageLimits(request_limit=2)
            )
    except Exception:
        raise ApplicationError(
            "Inferência local indisponível.", non_retryable=True
        ) from None
    return {
        "artifact": result.output.model_dump(),
        "model": model_name,
        "usage": {"requests": result.usage().requests},
    }

import json
from typing import TypeVar

import httpx
from pydantic import BaseModel

from app.config import get_settings

Output = TypeVar("Output", bound=BaseModel)


class GenerationUnavailable(Exception):
    """The optional hosted model could not return usable output."""


def hosted_enabled() -> bool:
    key = get_settings().themis_openai_api_key
    return bool(key and key.get_secret_value())


def structured_response(
    instructions: str, payload: dict, output: type[Output], *, client: httpx.Client | None = None,
    model: str | None = None,
) -> Output:
    settings = get_settings()
    key = settings.themis_openai_api_key
    if not key or not key.get_secret_value():
        raise GenerationUnavailable("Hosted generation is disabled")

    request = {
        "model": model or settings.themis_openai_model,
        "store": False,
        "instructions": instructions,
        "input": json.dumps(payload, ensure_ascii=False),
        "max_output_tokens": 2200,
        "text": {"format": {
            "type": "json_schema", "name": output.__name__,
            "strict": True, "schema": output.model_json_schema(),
        }},
    }
    try:
        owned_client = client is None
        client = client or httpx.Client(timeout=18)
        try:
            response = client.post(
                "https://api.openai.com/v1/responses",
                headers={"Authorization": f"Bearer {key.get_secret_value()}"},
                json=request,
            )
            response.raise_for_status()
            data = response.json()
        finally:
            if owned_client:
                client.close()
        if data.get("status") == "completed":
            for item in data["output"]:
                if item.get("type") == "message":
                    for part in item["content"]:
                        if part.get("type") == "output_text":
                            return output.model_validate_json(part["text"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
        raise GenerationUnavailable("The hosted model could not generate a usable response") from None
    raise GenerationUnavailable("The hosted model returned no usable response")

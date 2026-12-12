"""Vision-language model adapter interface and an Ollama (local, open-weight) implementation.

A VLM output is a *prediction*: it is never trusted for decisions and never replaces the
deterministic extraction. It returns candidate values per requested field, and the caller must
route them through schema validation and human review like any other extraction. Document pixels
and returned values are not logged.
"""

import base64
import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from intakeflow.providers.text import ProviderError, ProviderUnavailable


@dataclass
class VlmResult:
    model: str
    values: dict[str, str | None]
    raw_model_digest: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)


class VlmProvider(Protocol):
    name: str

    def extract(self, page_png: bytes, field_names: list[str]) -> VlmResult: ...


class OllamaVlm:
    name = "ollama_vlm"

    def __init__(
        self,
        model: str,
        base_url: str = "http://localhost:11434",
        timeout_s: float = 120,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)

    def extract(self, page_png: bytes, field_names: list[str]) -> VlmResult:
        prompt = (
            "Read this document page. Return a JSON object with exactly these keys: "
            f"{', '.join(field_names)}. Use null for any value that is not clearly visible. "
            "Do not guess."
        )
        body = {
            "model": self.model,
            "stream": False,
            "format": {
                "type": "object",
                "properties": {n: {"type": ["string", "null"]} for n in field_names},
                "required": field_names,
            },
            "options": {"temperature": 0},
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [base64.b64encode(page_png).decode()],
                }
            ],
        }
        try:
            resp = self._client.post("/api/chat", json=body)
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise ProviderUnavailable("vlm did not answer") from exc
        if resp.status_code >= 500:
            raise ProviderUnavailable("vlm server error")
        if resp.status_code != 200:
            raise ProviderError("vlm request was rejected")
        try:
            payload = resp.json()
            parsed = json.loads(payload["message"]["content"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError("vlm returned an unparseable answer") from exc
        if not isinstance(parsed, dict):
            raise ProviderError("vlm returned an unparseable answer")
        values = {
            n: (str(v).strip() or None) if v is not None else None
            for n, v in ((n, parsed.get(n)) for n in field_names)
        }
        return VlmResult(
            model=self.model,
            values=values,
            usage={
                "prompt_tokens": payload.get("prompt_eval_count"),
                "output_tokens": payload.get("eval_count"),
            },
        )

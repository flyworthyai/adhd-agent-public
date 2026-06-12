from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class LocalLLMError(Exception):
    """Raised when the local model endpoint cannot produce a valid response."""


_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class LocalLLMClient:
    base_url: str
    model: str
    timeout_seconds: float = 20.0

    def chat_json(
        self,
        *,
        messages: list[dict[str, str]],
        max_tokens: int = 512,
        temperature: float = 0.2,
        top_p: float = 0.8,
    ) -> dict[str, Any]:
        content = self._chat_content(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            response_format={"type": "json_object"},
        )
        return parse_json_content(content)

    def chat_text(
        self,
        *,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.2,
        top_p: float = 0.85,
    ) -> str:
        return clean_text_content(
            self._chat_content(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                response_format=None,
            )
        )

    def _chat_content(
        self,
        *,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
        top_p: float,
        response_format: dict[str, str] | None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": top_p,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        data = json.dumps(payload).encode("utf-8")
        request = Request(
            self._chat_url,
            data=data,
            headers={"Content-Type": "application/json", "Authorization": "Bearer EMPTY"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise LocalLLMError(f"Endpoint LLM local indisponible: {exc}") from exc

        try:
            return str(body["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise LocalLLMError("Réponse LLM locale sans message utilisable.") from exc

    @property
    def _chat_url(self) -> str:
        return self.base_url.rstrip("/") + "/chat/completions"


def parse_json_content(content: str) -> dict[str, Any]:
    cleaned = _THINK_BLOCK_RE.sub("", content).strip()
    fenced = _JSON_BLOCK_RE.search(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    if not cleaned.startswith("{"):
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start >= 0 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LocalLLMError("Réponse LLM locale non JSON.") from exc
    if not isinstance(parsed, dict):
        raise LocalLLMError("Réponse LLM locale JSON non objet.")
    return parsed


def clean_text_content(content: str) -> str:
    return _THINK_BLOCK_RE.sub("", content).strip()

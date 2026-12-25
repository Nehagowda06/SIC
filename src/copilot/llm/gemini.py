"""Google's hosted Gemini models. Off unless chosen: evidence leaves the building.

On the free tier, content may be read by people and used to improve products
(DESIGN.md section 7), so photos need a second, separate permission.
"""

from __future__ import annotations

import base64

from .base import LLMRequest, RawResult
from .http import ProviderError, post_json

BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiProvider:
    name = "gemini"
    trained = False
    hosted = True
    sees_images = True

    def __init__(self, api_key: str, model: str, *, base_url: str = BASE, timeout_s: float = 60):
        if not api_key:
            raise ValueError("set GEMINI_API_KEY in .env to use Gemini")
        self.model, self.timeout_s = model, timeout_s
        self.url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
        self._headers = {"x-goog-api-key": api_key}      # a header, so it never lands in a URL or a log

    def generate(self, request: LLMRequest) -> RawResult:
        parts: list[dict] = [{"text": request.prompt}]
        parts += [{"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(i).decode("ascii")}}
                  for i in request.images]
        reply = post_json(self.url, {
            "system_instruction": {"parts": [{"text": request.system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0,
                "responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": request.schema}},
            },
        }, self._headers, self.timeout_s)
        try:
            found = reply["candidates"][0]["content"]["parts"]
            return RawResult(text="".join(p.get("text", "") for p in found if not p.get("thought")),
                             model=reply.get("modelVersion", self.model))
        except (KeyError, IndexError, TypeError):
            raise ProviderError("the model returned no answer") from None

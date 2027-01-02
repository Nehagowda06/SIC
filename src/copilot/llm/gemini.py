"""Google's hosted Gemini models. Off unless chosen: evidence leaves the building.

On the free tier, content may be read by people and used to improve products
(DESIGN.md section 7), so photos need a second, separate permission.
"""

from __future__ import annotations

import base64
import threading
import time
from collections import deque

from .base import LLMRequest, RawResult
from .http import ProviderError, post_json

MOST_A_MINUTE = 10         # the online version is open to everyone, and its free quota is small
REST_S = 60                # after the service said that it had enough
BASE = "https://generativelanguage.googleapis.com/v1beta"


def without_lengths(schema):
    """Gemini refuses nested lists with a length limit: "too many states for serving". The gate checks every claim anyway."""
    if isinstance(schema, dict):
        return {k: without_lengths(v) for k, v in schema.items() if k != "maxItems"}
    return [without_lengths(v) for v in schema] if isinstance(schema, list) else schema


class GeminiProvider:
    name = "gemini"
    trained = False
    hosted = True
    sees_images = True

    def __init__(self, api_key: str, model: str, *, base_url: str = BASE, timeout_s: float = 30, clock=time.monotonic):
        if not api_key:
            raise ValueError("set GEMINI_API_KEY in .env to use Gemini")
        self.model, self.timeout_s = model, timeout_s
        self.url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
        self._headers = {"x-goog-api-key": api_key}      # a header, so it never lands in a URL or a log
        self._clock, self._asked, self._rest_until, self._lock = clock, deque(), float("-inf"), threading.Lock()

    def _take_turn(self) -> None:
        """Without a turn the built-in answer stays at once, so nobody waits for a service that is busy."""
        with self._lock:
            now = self._clock()
            while self._asked and now - self._asked[0] >= 60:
                self._asked.popleft()
            if now < self._rest_until or len(self._asked) >= MOST_A_MINUTE:
                raise ProviderError("the online model has had enough questions for now")
            self._asked.append(now)

    def generate(self, request: LLMRequest) -> RawResult:
        parts: list[dict] = [{"text": request.prompt}]
        parts += [{"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(i).decode("ascii")}}
                  for i in request.images]
        self._take_turn()
        reply = self._post({
            "system_instruction": {"parts": [{"text": request.system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0,
                "responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": without_lengths(request.schema)}},
            },
        })
        try:
            found = reply["candidates"][0]["content"]["parts"]
            return RawResult(text="".join(p.get("text", "") for p in found if not p.get("thought")),
                             model=reply.get("modelVersion", self.model))
        except (KeyError, IndexError, TypeError):
            raise ProviderError("the model returned no answer") from None

    def _post(self, body: dict, waits: tuple[int, ...] = (1, 3)) -> dict:
        try:
            return post_json(self.url, body, self._headers, self.timeout_s)
        except ProviderError as e:
            if "HTTP 503" in str(e) and waits:       # overloaded, which often passes. The built-in answer is on the screen meanwhile
                time.sleep(waits[0])
                return self._post(body, waits[1:])
            if "HTTP 429" in str(e):
                with self._lock:
                    self._rest_until = self._clock() + REST_S
            raise

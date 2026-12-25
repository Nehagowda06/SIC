"""A model behind an OpenAI-style endpoint, such as llama-server on the Pi or a laptop."""

from __future__ import annotations

import base64
import ipaddress
from urllib.parse import urlsplit

from .base import LLMRequest, RawResult
from .http import ProviderError, post_json


def leaves_this_network(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host == "localhost" or host.endswith(".local"):
        return False
    try:
        return not ipaddress.ip_address(host).is_private
    except ValueError:
        return True


class OpenAICompatProvider:
    def __init__(self, base_url: str, model: str, *, name: str = "local", trained: bool = False, api_key: str = "",
                 sees_images: bool = False, timeout_s: float = 120):
        self.name, self.trained = name, trained
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.model, self.sees_images, self.timeout_s = model, sees_images, timeout_s
        self.hosted = leaves_this_network(base_url)
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def generate(self, request: LLMRequest) -> RawResult:
        content: list[dict] = [{"type": "text", "text": request.prompt}]
        for image in request.images:
            data = base64.b64encode(image).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
        reply = post_json(self.url, {
            "model": self.model,
            "messages": [{"role": "system", "content": request.system},
                         {"role": "user", "content": content if request.images else request.prompt}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "answer", "strict": True, "schema": request.schema}},
            "temperature": 0, "max_tokens": 1200,
        }, self._headers, self.timeout_s)
        try:
            return RawResult(text=reply["choices"][0]["message"]["content"] or "", model=reply.get("model", self.model))
        except (KeyError, IndexError, TypeError):
            raise ProviderError("the model service answered in an unexpected form") from None

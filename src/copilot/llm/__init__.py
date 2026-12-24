import os

from copilot import settings
from copilot.policy import Policy

from .base import LLMProvider, LLMRequest, RawResult
from .gemini import GeminiProvider
from .openai_compat import OpenAICompatProvider
from .scripted import ScriptedProvider
from .template import TemplateProvider

PROVIDERS = "template, gemini, local, or scripted:<file.json>"


def create_provider(spec: str, policy: Policy) -> LLMProvider:
    """Model names, addresses and keys come from the environment or `.env`."""
    kind, _, arg = spec.partition(":")
    env = os.environ.get
    if kind == "template":
        return TemplateProvider(policy)
    if kind == "scripted" and arg:
        return ScriptedProvider.from_file(arg)
    if kind == "gemini":
        return GeminiProvider(env("GEMINI_API_KEY", ""), env("GEMINI_MODEL") or "gemini-3.5-flash-lite")
    if kind == "local":
        return OpenAICompatProvider(env("LOCAL_LLM_URL") or "http://127.0.0.1:8080/v1", env("LOCAL_LLM_MODEL") or "local",
                                    api_key=env("LOCAL_LLM_KEY", ""), sees_images=settings.flag("LOCAL_LLM_IMAGES"))
    raise ValueError(f"unknown provider {spec!r}; use {PROVIDERS}")


__all__ = ["GeminiProvider", "LLMProvider", "LLMRequest", "OpenAICompatProvider", "RawResult",
           "ScriptedProvider", "TemplateProvider", "create_provider"]

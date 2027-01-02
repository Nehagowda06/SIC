import logging
import os

from copilot import settings
from copilot.policy import Policy

from .base import LLMProvider, LLMRequest, RawResult
from .gemini import GeminiProvider
from .openai_compat import OpenAICompatProvider
from .scripted import ScriptedProvider
from .template import TemplateProvider

PROVIDERS = "template, own, local, gemini, or scripted:<file.json>"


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
    if kind == "own":       # the model we fine-tuned ourselves: see training/README.md
        return OpenAICompatProvider(env("OWN_LLM_URL") or "http://127.0.0.1:8081/v1", env("OWN_LLM_MODEL") or "own",
                                    name="own", trained=True, sees_images=settings.flag("OWN_LLM_IMAGES"))
    raise ValueError(f"unknown provider {spec!r}; use {PROVIDERS}")


def create_chain(spec: str, policy: Policy) -> list[LLMProvider]:
    """"own,gemini": the first is asked first, and the next only when it fails. Empty means built-in answers only."""
    wanted = [part.strip() for part in spec.split(",") if part.strip()]
    if "gemini" in wanted and not os.environ.get("GEMINI_API_KEY"):
        # A home without an answer from a model is fine. A home whose screens do not start is not.
        logging.getLogger("copilot.llm").warning("GEMINI_API_KEY is not set, so Gemini is left out")
        wanted.remove("gemini")
    chain = [create_provider(part, policy) for part in wanted]
    names = [p.name for p in chain]
    if len(set(names)) != len(names):
        raise ValueError(f"a model is listed twice in {spec!r}")
    return [p for p in chain if p.name != "template"]


__all__ = ["GeminiProvider", "LLMProvider", "LLMRequest", "OpenAICompatProvider", "RawResult",
           "ScriptedProvider", "TemplateProvider", "create_chain", "create_provider"]

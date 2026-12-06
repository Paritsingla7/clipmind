"""AI providers clipmind can use for judging clips and writing titles. One registry, read by llm.py and the
Settings page; adding a provider is one entry here.

Two request styles cover them all: "openai" (POST {base}/chat/completions, Bearer key) and "anthropic"
(POST {base}/messages, x-api-key).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Settings


@dataclass(frozen=True)
class Provider:
    label: str
    base_url: str
    model: str              # recommended model; any model the provider offers can be set instead
    style: str = "openai"   # openai | anthropic
    key_url: str = ""       # where to get a key ("" = no key needed)
    rpm: int = 30           # polite default requests per minute (free tiers)
    json_mode: bool = True  # accepts response_format={"type":"json_object"}


PROVIDERS: dict[str, Provider] = {
    "mistral": Provider("Mistral", "https://api.mistral.ai/v1", "ministral-14b-latest",
                        key_url="https://console.mistral.ai/api-keys", rpm=2),
    "openai": Provider("OpenAI", "https://api.openai.com/v1", "gpt-5-mini",
                       key_url="https://platform.openai.com/api-keys"),
    "anthropic": Provider("Anthropic (Claude)", "https://api.anthropic.com/v1", "claude-haiku-5-5", style="anthropic",
                          key_url="https://console.anthropic.com/settings/keys", json_mode=False),
    "gemini": Provider("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash",
                       key_url="https://aistudio.google.com/apikey", rpm=10),
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile",
                     key_url="https://console.groq.com/keys", rpm=20),
    "openrouter": Provider("OpenRouter", "https://openrouter.ai/api/v1", "openrouter/auto",
                           key_url="https://openrouter.ai/keys", rpm=10),
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat",
                         key_url="https://platform.deepseek.com/api_keys"),
    "xai": Provider("xAI (Grok)", "https://api.x.ai/v1", "grok-3-mini", key_url="https://console.x.ai"),
    "ollama": Provider("Ollama (local, free)", "http://127.0.0.1:11434/v1", "qwen3:8b", rpm=60),
}
NAMES = tuple(PROVIDERS)
MISTRAL_MODEL_PREFIXES = ("ministral", "mistral-", "magistral", "codestral", "open-mistral", "pixtral")


@dataclass(frozen=True)
class Resolved:
    name: str
    provider: Provider
    base_url: str
    key: str
    model: str
    rpm: int

    @property
    def ready(self) -> bool:
        """Has what it needs to make a request (a key, unless the provider needs none)."""
        return bool(self.key) or not self.provider.key_url


def resolve(s: Settings) -> Resolved:
    """The provider, address, key, model and rate the current settings mean."""
    name = s.llm_provider
    p = PROVIDERS[name]
    if name == "mistral":
        base, key = s.llm_base_url or s.mistral_base_url, s.mistral_api_key
    else:
        base, key = s.llm_base_url or p.base_url, s.llm_api_key
    return Resolved(name, p, base.rstrip("/"), key, s.score.llm_model.strip() or p.model,
                    s.score.llm_requests_per_minute or p.rpm)

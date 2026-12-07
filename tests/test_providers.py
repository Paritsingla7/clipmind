"""Any AI provider: the right request for each, sensible defaults, and Mistral users see no change."""
import json
import typing

import httpx
import pytest

from clipmind import llm
from clipmind.config import Settings
from clipmind.providers import NAMES, PROVIDERS, resolve


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(llm.RateLimiter, "wait", lambda self: None)


class Fake:
    """Records requests made through httpx.post and answers them in turn."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def __call__(self, url, json=None, headers=None, timeout=None):
        self.sent.append({"url": url, "json": json, "headers": headers or {}})
        code, body = self.answers.pop(0)
        return httpx.Response(code, json=body, request=httpx.Request("POST", url))


def s(tmp_path, **kw):
    return Settings(data_dir=tmp_path, **kw)


def openai_reply(obj):
    return 200, {"choices": [{"message": {"content": json.dumps(obj)}}]}


def test_mistral_users_see_no_change(tmp_path):
    r = resolve(s(tmp_path, mistral_api_key="m-key"))
    assert (r.name, r.base_url, r.model, r.rpm, r.key) == ("mistral", "https://api.mistral.ai/v1",
                                                           "ministral-14b-latest", 2, "m-key")
    assert llm.MistralJudge is llm.LLMJudge


def test_every_provider_is_a_choice_on_the_settings_page():
    assert set(typing.get_args(Settings.model_fields["llm_provider"].annotation)) == set(NAMES)


def test_openai_style_request(tmp_path, monkeypatch):
    fake = Fake(openai_reply({"ok": 1}))
    monkeypatch.setattr(llm.httpx, "post", fake)
    j = llm.LLMJudge(s(tmp_path, llm_provider="groq", llm_api_key="g-key", mistral_api_key="m-key"))
    assert j.chat_json("sys", "user") == {"ok": 1}
    req = fake.sent[0]
    assert req["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert req["headers"]["Authorization"] == "Bearer g-key"                  # not the Mistral key
    assert req["json"]["model"] == PROVIDERS["groq"].model and req["json"]["response_format"]


def test_model_without_json_mode_is_asked_again_without_it(tmp_path, monkeypatch):
    fake = Fake((400, {"error": "response_format is not supported"}), (200, {"choices": [{"message": {
        "content": 'Sure! ```json\n{"clips": []}\n```'}}]}))
    monkeypatch.setattr(llm.httpx, "post", fake)
    j = llm.LLMJudge(s(tmp_path, llm_provider="openrouter", llm_api_key="k"))
    assert j.chat_json("sys", "user") == {"clips": []}
    assert "response_format" in fake.sent[0]["json"] and "response_format" not in fake.sent[1]["json"]


def test_anthropic_request(tmp_path, monkeypatch):
    fake = Fake((200, {"content": [{"type": "text", "text": '{"map": {"भाई": "bhai"}}'}]}))
    monkeypatch.setattr(llm.httpx, "post", fake)
    j = llm.LLMJudge(s(tmp_path, llm_provider="anthropic", llm_api_key="a-key"))
    assert j.romanize_words(["भाई"]) == {"भाई": "bhai"}
    req = fake.sent[0]
    assert req["url"] == "https://api.anthropic.com/v1/messages"
    assert req["headers"]["x-api-key"] == "a-key" and "Authorization" not in req["headers"]
    assert req["json"]["system"] and req["json"]["messages"][0]["role"] == "user"


def test_ollama_needs_no_key(tmp_path, monkeypatch):
    fake = Fake(openai_reply({"ok": 1}))
    monkeypatch.setattr(llm.httpx, "post", fake)
    j = llm.LLMJudge(s(tmp_path, llm_provider="ollama"))
    assert j.enabled and j.chat_json("sys", "u") == {"ok": 1}
    assert "Authorization" not in fake.sent[0]["headers"]
    assert fake.sent[0]["url"].startswith("http://127.0.0.1:11434/v1/")


def test_no_key_means_no_ai(tmp_path):
    j = llm.LLMJudge(s(tmp_path, llm_provider="openai", mistral_api_key="m-key"))
    assert not j.enabled
    with pytest.raises(RuntimeError):
        j.chat_json("sys", "u")


def test_own_model_address_and_rate(tmp_path):
    r = resolve(s(tmp_path, llm_provider="ollama", llm_base_url="http://192.168.1.5:11434/v1/",
                  score={"llm_model": "llama3.2", "llm_requests_per_minute": 5}))
    assert (r.base_url, r.model, r.rpm) == ("http://192.168.1.5:11434/v1", "llama3.2", 5)


def test_mistral_model_with_another_provider_is_flagged(tmp_path):
    assert "score.llm_model" in s(tmp_path, llm_provider="openai",
                                  score={"llm_model": "ministral-14b-latest"}).problems()
    assert not s(tmp_path, llm_provider="openai").problems()

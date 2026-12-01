"""Model providers for the web app: Gemini, Groq, xAI Grok and Ollama.

Every provider is called over plain HTTPS/HTTP with the standard library, so
the app needs no vendor SDK. Each call returns an LLMResult carrying the text
plus what the provider comparison on the dashboard needs: latency and token
counts.

Model names change often. The defaults below are only starting points; the
Settings page has a "List models" button that asks the provider which models
the key can use.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

PROVIDERS = {
    "gemini": {
        "label": "Google Gemini",
        "default_model": "gemini-2.5-flash",
        "key_env": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "needs_key": True,
        "note": "Free tier with daily request limits. Check Google's terms: free-tier prompts may be used to improve their products.",
    },
    "groq": {
        "label": "Groq (open models)",
        "default_model": "llama-3.3-70b-versatile",
        "key_env": "GROQ_API_KEY",
        "base_url": "https://api.groq.com/openai/v1",
        "needs_key": True,
        "note": "Free tier with per-minute token limits; long prompts can hit them.",
    },
    "xai": {
        "label": "xAI Grok",
        "default_model": "grok-3-mini",
        "key_env": "XAI_API_KEY",
        "base_url": "https://api.x.ai/v1",
        "needs_key": True,
        "note": "Billed per use; free only while trial or promotional credits last.",
    },
    "ollama": {
        "label": "Ollama (local, private)",
        "default_model": "llama3.1:8b",
        "key_env": "",
        "base_url": "http://127.0.0.1:11434",
        "needs_key": False,
        "note": "Runs on your own machine; nothing leaves it. Quality depends on the model size your hardware can run.",
    },
}

TIMEOUT = 180  # seconds; local models on modest hardware can be slow


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    latency_s: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    raw: dict = field(default_factory=dict, repr=False)


def _post(url: str, payload: dict, headers: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    return _send(req)


def _get(url: str, headers: dict) -> dict:
    return _send(urllib.request.Request(url, method="GET", headers=headers))


def _send(req: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:600]
        hint = ""
        if exc.code == 429:
            hint = " (rate limit or free-tier quota reached: wait and retry, or switch provider)"
        elif exc.code in (401, 403):
            hint = " (check the API key in Settings)"
        elif exc.code == 404:
            hint = " (unknown model name: use List models in Settings)"
        raise LLMError(f"HTTP {exc.code}{hint}: {body}") from None
    except urllib.error.URLError as exc:
        raise LLMError(f"could not reach the provider: {exc.reason}") from None
    except TimeoutError:
        raise LLMError(f"no answer within {TIMEOUT}s") from None


def complete(provider: str, model: str, system: str, user: str, *,
             api_key: str = "", base_url: str = "", want_json: bool = False,
             temperature: float = 0.3) -> LLMResult:
    """One system+user exchange with the chosen provider."""
    if provider not in PROVIDERS:
        raise LLMError(f"unknown provider {provider!r}")
    spec = PROVIDERS[provider]
    base = (base_url or spec["base_url"]).rstrip("/")
    if spec["needs_key"] and not api_key:
        raise LLMError(f"no API key set for {spec['label']} (Settings page or {spec['key_env']})")
    start = time.monotonic()

    if provider == "gemini":
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": temperature},
        }
        if want_json:
            payload["generationConfig"]["responseMimeType"] = "application/json"
        data = _post(f"{base}/models/{model}:generateContent", payload, {"x-goog-api-key": api_key})
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates returned")
            raise LLMError(f"Gemini returned no answer: {reason}")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = data.get("usageMetadata") or {}
        return LLMResult(text, provider, model, time.monotonic() - start,
                         usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), data)

    if provider == "ollama":
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": 16384},
        }
        if want_json:
            payload["format"] = "json"
        data = _post(f"{base}/api/chat", payload, {})
        text = (data.get("message") or {}).get("content", "")
        return LLMResult(text, provider, model, time.monotonic() - start,
                         data.get("prompt_eval_count"), data.get("eval_count"), data)

    # Groq and xAI both speak the OpenAI chat-completions format.
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
    }
    if want_json:
        payload["response_format"] = {"type": "json_object"}
    data = _post(f"{base}/chat/completions", payload, {"Authorization": f"Bearer {api_key}"})
    choices = data.get("choices") or []
    if not choices:
        raise LLMError("provider returned no choices")
    text = (choices[0].get("message") or {}).get("content") or ""
    usage = data.get("usage") or {}
    return LLMResult(text, provider, model, time.monotonic() - start,
                     usage.get("prompt_tokens"), usage.get("completion_tokens"), data)


def list_models(provider: str, *, api_key: str = "", base_url: str = "") -> list[str]:
    spec = PROVIDERS[provider]
    base = (base_url or spec["base_url"]).rstrip("/")
    if provider == "gemini":
        data = _get(f"{base}/models?pageSize=200", {"x-goog-api-key": api_key})
        return sorted(m["name"].removeprefix("models/") for m in data.get("models", [])
                      if "generateContent" in (m.get("supportedGenerationMethods") or []))
    if provider == "ollama":
        data = _get(f"{base}/api/tags", {})
        return sorted(m["name"] for m in data.get("models", []))
    data = _get(f"{base}/models", {"Authorization": f"Bearer {api_key}"})
    return sorted(m["id"] for m in data.get("data", []))


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_json(text: str) -> dict:
    """Parse a model's JSON answer, tolerating code fences and leading prose."""
    s = _FENCE.sub("", text.strip())
    try:
        value = json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start == -1 or end <= start:
            raise LLMError("the model did not return JSON") from None
        try:
            value = json.loads(s[start:end + 1])
        except json.JSONDecodeError as exc:
            raise LLMError(f"the model returned malformed JSON: {exc}") from None
    if not isinstance(value, dict):
        raise LLMError("the model returned JSON that is not an object")
    return value

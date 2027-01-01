"""One interface for OpenAI, Gemini and Claude. No silent fallback."""
import os

KEYS = {"openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY"}
TIMEOUT, RETRIES = 90, 2


class ProviderError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def settings():
    name = os.getenv("LLM_PROVIDER", "").lower().strip()
    model = os.getenv("LLM_MODEL", "").strip()
    key = os.getenv(KEYS.get(name, ""), "").strip()
    return name, model, key


def ask(system, prompt):
    name, model, key = settings()
    if name not in KEYS:
        raise ProviderError(400, "Set LLM_PROVIDER to openai, gemini or claude in .env.")
    if not key or not model:
        raise ProviderError(503, f"Set {KEYS[name]} and LLM_MODEL in .env, then restart.")
    try:
        if name == "openai":
            from openai import OpenAI
            r = OpenAI(api_key=key, timeout=TIMEOUT, max_retries=RETRIES,
                       base_url=os.getenv("LLM_BASE_URL") or None).chat.completions.create(
                model=model, messages=[{"role": "system", "content": system},
                                       {"role": "user", "content": prompt}])
            text = r.choices[0].message.content
        elif name == "claude":
            from anthropic import Anthropic
            r = Anthropic(api_key=key, timeout=TIMEOUT, max_retries=RETRIES).messages.create(
                model=model, max_tokens=8192, system=system,
                messages=[{"role": "user", "content": prompt}])
            text = "".join(b.text for b in r.content if b.type == "text")
        else:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=key, http_options=types.HttpOptions(
                timeout=TIMEOUT * 1000,
                retry_options=types.HttpRetryOptions(attempts=RETRIES + 1)))
            text = client.models.generate_content(
                model=model, contents=prompt,
                config=types.GenerateContentConfig(system_instruction=system)).text
    except Exception as exc:
        code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
        if code == 429:
            raise ProviderError(429, f"{name} rate limit reached. Wait, or check your quota.")
        if code in (401, 403):
            raise ProviderError(502, f"{name} rejected the API key or model access.")
        if code == 404:
            raise ProviderError(502, f"{name} does not recognise the model '{model}'.")
        raise ProviderError(502, f"{name} request failed ({type(exc).__name__}).")
    if not text:
        raise ProviderError(502, f"{name} returned an empty response.")
    return text

"""Chat with tool calls through the OpenAI style endpoints of Groq and Google Gemini, both with free plans."""
import json
import os
import re
import time

import requests

SERVICES = {
    "groq": dict(title="Groq", key="GROQ_API_KEY", url="https://api.groq.com/openai/v1",
                 models=("llama-3.3-70b-versatile", "openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"),
                 link="https://console.groq.com/keys"),
    "gemini": dict(title="Google Gemini", key="GEMINI_API_KEY", url="https://generativelanguage.googleapis.com/v1beta/openai",
                   models=("gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-lite", "gemini-2.0-flash"),
                   link="https://aistudio.google.com/apikey"),
}


class ServiceError(RuntimeError):
    pass


def ready():
    return {name: bool(os.environ.get(info["key"])) for name, info in SERVICES.items()}


def default_service():
    return next((name for name, ok in ready().items() if ok), None)


class Chat:
    def __init__(self, service, session=None):
        if service not in SERVICES:
            raise ServiceError(f"'{service}' is not one of {', '.join(SERVICES)}.")
        self.info = SERVICES[service]
        self.key = os.environ.get(self.info["key"], "")
        if not self.key:
            raise ServiceError(f"No {self.info['title']} key is saved. Add a free key under Settings.")
        self.session = session or requests.Session()
        self.model = os.environ.get(f"{service.upper()}_TEXT_MODEL") or None
        self.service = service

    def _headers(self):
        return {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}

    def choose_model(self):
        if self.model:
            return self.model
        try:
            reply = self.session.get(f"{self.info['url']}/models", headers=self._headers(), timeout=60)
        except requests.RequestException as error:
            raise ServiceError(f"{self.info['title']} could not be reached ({error}). Check the connection.") from error
        if reply.status_code in (400, 401, 403):
            raise ServiceError(f"{self.info['title']} rejected the key. Check it under Settings.")
        names = [str(m.get("id", "")).removeprefix("models/") for m in reply.json().get("data", [])]
        self.model = next((m for m in self.info["models"] if m in names), None)
        if not self.model:
            flash = [n for n in names if "flash" in n and not re.search(r"image|tts|live|audio", n)]
            self.model = flash[0] if flash else None
        if not self.model:
            raise ServiceError(f"No suitable {self.info['title']} model was found for this key.")
        return self.model

    def complete(self, messages, tools, attempts=5):
        body = dict(model=self.choose_model(), messages=messages, tools=tools, tool_choice="auto", temperature=0.2)
        for attempt in range(attempts):
            try:
                reply = self.session.post(f"{self.info['url']}/chat/completions", headers=self._headers(),
                                          json=body, timeout=120)
            except requests.RequestException as error:
                if attempt == attempts - 1:
                    raise ServiceError(f"{self.info['title']} could not be reached ({error}).") from error
                time.sleep(3 * (attempt + 1))
                continue
            if reply.status_code in (429, 500, 502, 503) and attempt < attempts - 1:
                wait = reply.headers.get("Retry-After", "")
                time.sleep(min(float(wait), 60) if wait.replace(".", "", 1).isdigit() else 5 * (attempt + 1))
                continue
            if reply.status_code in (401, 403):
                raise ServiceError(f"{self.info['title']} rejected the key. Check it under Settings.")
            if not reply.ok:
                raise ServiceError(f"{self.info['title']} answered {reply.status_code}: {reply.text[:300]}")
            return reply.json()["choices"][0]["message"]
        raise ServiceError(f"{self.info['title']} is busy. Try again in a minute.")

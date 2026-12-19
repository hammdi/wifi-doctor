"""Optional connector to a *local* Ollama server (http://127.0.0.1:11434).

- Never downloads a model (no ``/api/pull``); it only lists installed models and chats.
- Only loopback hosts are accepted, so prompts and diagnostic data never leave this Mac.
- The model gets no tools: it cannot run commands, change settings or reach the router.
- Requests bypass any HTTP proxy and refuse redirects, so nothing is routed off this machine.
"""

from __future__ import annotations

import ipaddress
import json
import os
import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlparse

DEFAULT_URL = "http://127.0.0.1:11434"
PREFERRED = ("qwen3.5:4b", "qwen3.5:9b", "llama3.2:3b", "mistral", "gemma3:4b")


class NotLocal(ValueError):
    """The configured Ollama URL is not on this machine."""


def base_url() -> str:
    url = os.environ.get("WIFI_DOCTOR_OLLAMA_URL", DEFAULT_URL).rstrip("/")
    host = urlparse(url).hostname or ""
    ok = host == "localhost"
    if not ok:
        try:
            ok = ipaddress.ip_address(host).is_loopback
        except ValueError:
            ok = False
    if not ok:
        raise NotLocal(f"Ollama URL must be on this machine (got host {host!r})")
    return url


@dataclass
class Status:
    installed: bool            # the ollama binary is on PATH
    running: bool              # the local API answered
    models: list[str] = field(default_factory=list)
    url: str = DEFAULT_URL
    error: str = ""

    @property
    def available(self) -> bool:
        return self.running and bool(self.models)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # a redirect could leave this machine
        raise urllib.error.HTTPError(req.full_url, code, "redirects are refused", headers, fp)


# No proxy (an HTTP_PROXY variable must not route local prompts elsewhere) and no redirects.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _get(path: str, timeout: float) -> dict:
    with _OPENER.open(base_url() + path, timeout=timeout) as r:
        return json.loads(r.read().decode())


def status(timeout: float = 1.5) -> Status:
    installed = shutil.which("ollama") is not None or os.path.exists("/usr/local/bin/ollama") \
        or os.path.exists("/opt/homebrew/bin/ollama")
    try:
        url = base_url()
    except NotLocal as e:
        return Status(installed, False, error=str(e))
    try:
        tags = _get("/api/tags", timeout)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return Status(installed, False, url=url, error=type(e).__name__)
    models = sorted(m.get("name", "") for m in tags.get("models", []) if m.get("name"))
    return Status(installed, True, models, url)


def pick_model(models: list[str], preferred: str = "") -> str | None:
    """The configured model if installed, else a small general model from PREFERRED, else the first one
    that is not a code-completion base model."""
    if preferred and preferred in models:
        return preferred
    for p in PREFERRED:
        if p in models:
            return p
    general = [m for m in models if "coder" not in m and "embed" not in m]
    return (general or models or [None])[0]


def chat(model: str, messages: list[dict], *, timeout: float = 180.0, temperature: float = 0.2) -> str:
    body = json.dumps({"model": model, "messages": messages, "stream": False, "think": False,
                       "options": {"temperature": temperature, "num_ctx": 8192}}).encode()
    req = urllib.request.Request(base_url() + "/api/chat", data=body, headers={"Content-Type": "application/json"})
    with _OPENER.open(req, timeout=timeout) as r:
        data = json.loads(r.read().decode())
    return (data.get("message") or {}).get("content", "").strip()

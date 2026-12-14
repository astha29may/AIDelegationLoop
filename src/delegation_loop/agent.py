"""Stage 2, delegate. Any callable matching the Agent protocol works.

    agent(repo, old, new, playbook) -> new repo (dict of path -> text)

Includes:
- StandInAgent: deterministic stand-in for zero-dependency tests and demos.
- LLMAgent: L400 model-backed adapter (stdlib-only, OpenAI-compatible HTTP API)
  that loads SKILL.md as instructions and records token/latency telemetry.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from fnmatch import fnmatch
from typing import Any, Callable, Protocol

from .playbook import Playbook


class Agent(Protocol):
    def __call__(self, repo: dict[str, str], old: str, new: str, pb: Playbook) -> dict[str, str]: ...


class StandInAgent:
    """Follows pb.locations literally using word-boundary replacement.

    Intentionally does NOT enforce pb.allowed itself: in a real harness, scope
    and immutable-file boundaries must be enforced outside the agent.
    """
    model_id: str = "stand-in"

    def __call__(self, repo: dict[str, str], old: str, new: str, pb: Playbook) -> dict[str, str]:
        pat = re.compile(rf"\b{re.escape(old)}\b")
        out = dict(repo)
        for path, text in repo.items():
            if any(fnmatch(path, g) for g in pb.locations):
                out[path] = pat.sub(new, text)
        return out


@dataclass
class Usage:
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMAgent:
    """OpenAI-compatible chat-completions agent using only Python's stdlib.

    Works with OpenAI, Azure OpenAI (v1 endpoint), GitHub Models, Ollama, or vLLM.
    Pass a custom `transport(url, headers, payload) -> dict` for deterministic testing.
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        timeout: float = 60.0,
        transport: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.model_id = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        raw_url = (base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        if (raw_url.endswith(".openai.azure.com") or raw_url.endswith(".services.ai.azure.com")):
            raw_url = f"{raw_url}/openai/v1"
        self.base_url = raw_url
        self.temperature = temperature
        self.timeout = timeout
        self._transport = transport or self._http_post
        self.last_usage: Usage | None = None

    def _http_post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {e.code} from {url}: {body}") from e

    def _build_messages(self, repo: dict[str, str], old: str, new: str, pb: Playbook) -> list[dict[str, str]]:
        skill_text = ""
        if pb.root is not None and (pb.root / "SKILL.md").exists():
            skill_text = (pb.root / "SKILL.md").read_text(encoding="utf-8")
        system = (
            f"{skill_text}\n\n"
            "You are executing a delegated playbook task. Return ONLY a JSON object mapping "
            "each modified file path to its complete updated file text. Do not include "
            "unmodified files. Do not wrap the JSON in markdown fences."
        ).strip()
        user = json.dumps({
            "task": {"old_name": old, "new_name": new},
            "playbook": {
                "name": pb.name,
                "version": pb.version,
                "locations": list(pb.locations),
                "allowed_historical_files": list(pb.allowed),
            },
            "repository": repo,
        }, indent=2)
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def __call__(self, repo: dict[str, str], old: str, new: str, pb: Playbook) -> dict[str, str]:
        if not self.api_key and self._transport == self._http_post:
            raise RuntimeError("LLMAgent requires OPENAI_API_KEY (or pass api_key=...).")
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        if ".azure.com" in self.base_url:
            headers["api-key"] = self.api_key
        payload: dict[str, Any] = {
            "model": self.model_id,
            "response_format": {"type": "json_object"},
            "messages": self._build_messages(repo, old, new, pb),
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        t0 = time.perf_counter()
        raw = self._transport(url, headers, payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        usage = raw.get("usage", {})
        self.last_usage = Usage(
            model=self.model_id,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=round(elapsed_ms, 2),
        )
        content = raw["choices"][0]["message"]["content"]
        edits = json.loads(content)
        if not isinstance(edits, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in edits.items()):
            raise ValueError("LLMAgent response must be a JSON object of {path: file_text}")

        out = dict(repo)
        out.update(edits)
        return out

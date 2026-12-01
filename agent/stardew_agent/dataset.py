"""Sends the run to the dataset server: the main agent's model calls, the version, and each day's numbers.
Uploads run in the background and never hold up the game; failures are counted and reported at the end."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

AGENT = "stardew"
RETRIES = 4  # tries of an upload the server refuses for a moment: about 35s of backing off in all


def git_version(root: Path) -> str:
    """The commit, with -dirty for uncommitted changes."""
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()
    head = git("rev-parse", "--short", "HEAD") or "unknown"
    return f"{head}-dirty" if git("status", "--porcelain", "--untracked-files=no") else head


def _strip_images(value: Any) -> Any:
    """Screenshots are base64 and resent on every turn; the dataset gets a note of each instead."""
    if isinstance(value, list):
        return [_strip_images(v) for v in value]
    if isinstance(value, dict):
        if value.get("type") == "base64" and "data" in value:
            return {**value, "data": f"(omitted, {len(value['data'])} base64 characters)"}
        return {k: _strip_images(v) for k, v in value.items()}
    return value


class Dataset:
    def __init__(self, url: str, auth: str, version: str, prices: dict[str, list[float]] | None = None, parent: str | None = None, note: str = ""):
        self.version = version
        self.prices = prices or {}  # model: USD per million tokens (input, cache read, cache write, output); the gateway doesn't report cost
        self.spent = 0.0  # USD on every model call through the metered client since the last take_spent()
        self.total = 0.0  # and since the run started
        self.by_model: dict[str, float] = {}  # self.spent, by model
        self.http = httpx.AsyncClient(base_url=url.rstrip("/") + "/api/v1/", headers={"Authorization": auth, "Content-Type": "application/json"}, timeout=30)
        self.failed, self.last_error = 0, ""
        self._pending: set[asyncio.Task] = set()
        self._post("versions", {"id": version, "derived_from": [parent] if parent else [], "note": note})

    def _post(self, path: str, body: dict) -> None:
        async def send() -> None:
            content = json.dumps({"agent": AGENT, **body}, default=str)
            for attempt in range(RETRIES):  # the server going away for a moment (a 5xx, a dropped connection) is tried again
                try:
                    r = await self.http.post(path, content=content)
                    error = f"{r.status_code} {r.text[:200]}" if r.is_error else ""
                    again = r.status_code >= 500
                except httpx.HTTPError as ex:
                    error, again = str(ex) or type(ex).__name__, True
                if not error or not again:
                    break
                await asyncio.sleep(2 ** attempt * 5)
            if error:
                self.failed, self.last_error = self.failed + 1, f"{path}: {error}"
        task = asyncio.create_task(send())
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    def metric(self, name: str, value: float) -> None:
        self._post("metrics", {"name": name, "value": value, "at": time.time(), "version": self.version})

    def cost(self, model: str, usage: Any) -> float:
        """A call's USD, from prices (0 for a model not in them)."""
        tokens = (usage.input_tokens or 0, getattr(usage, "cache_read_input_tokens", 0) or 0, getattr(usage, "cache_creation_input_tokens", 0) or 0, usage.output_tokens or 0)
        return sum(n * p for n, p in zip(tokens, self.prices.get(model, (0, 0, 0, 0)))) / 1e6

    def meter(self, client: Any) -> None:
        """Count the cost of every call through this Anthropic client (the agent's, the planner's and the web helper's share it)."""
        create = client.messages.create

        async def metered(**request: Any) -> Any:
            response = await create(**request)
            cost = self.cost(request["model"], response.usage)
            self.spent, self.total = self.spent + cost, self.total + cost
            self.by_model[request["model"]] = self.by_model.get(request["model"], 0.0) + cost
            return response
        client.messages.create = metered

    def take_spent(self) -> tuple[float, dict[str, float]]:
        """What was spent since the last call, in all and by model."""
        spent, by, self.spent, self.by_model = self.spent, self.by_model, 0.0, {}
        return spent, by

    def call(self, session: str, request: dict, response: Any, started: float, ended: float) -> None:
        u = response.usage
        prompt = (u.input_tokens or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0) + (getattr(u, "cache_creation_input_tokens", 0) or 0)
        out = u.output_tokens or 0
        self._post("calls", {
            "session_id": session, "version": self.version, "call_id": response.id, "request": _strip_images(request),
            "response": {"content": [b.model_dump(exclude_none=True) for b in response.content], "stop_reason": response.stop_reason, "model": response.model},
            "started_at": started, "ended_at": ended, "usage": {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out},
            "cost": self.cost(request["model"], u),
        })

    async def close(self) -> None:
        if self._pending:
            await asyncio.wait(list(self._pending), timeout=30)
        await self.http.aclose()


def from_env(root: Path, version: str | None = None, prices: dict[str, list[float]] | None = None, parent: str | None = None, note: str = "") -> Dataset | None:
    """The dataset named by DATASET_URL and DATASET_AUTH in .env, as this version (else the git commit), derived from parent, pricing
    calls with prices (a model not in them costs 0); None if they aren't set."""
    url, auth = os.environ.get("DATASET_URL"), os.environ.get("DATASET_AUTH")
    return Dataset(url, auth, version or git_version(root), prices, parent, note) if url and auth else None

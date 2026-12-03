"""The agent: a model loop which writes scripts while a runner plays them, and keeps the context small."""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import anthropic

from .decide import GATEWAY
from .dataset import Dataset
from .web import Research
from .driver import BridgeError
from . import docs, look
from .api.screen import Screen
from .look import news, status
from .memory import MAX_KEY, MAX_VALUE, Memory
from .script import Context, Outcome, Rejected, Runner, Step, Idle

REMEMBER = {"name": "remember", "description": "Keep a fact for future days, by a short dotted key (like shop.pierre.hours, plan.tomorrow, farm.chest); this sets or replaces it. Your memory is all you keep besides the planner's diary and plan; it's shown every morning.",
            "input_schema": {"type": "object", "additionalProperties": False, "required": ["key", "value"], "properties": {
                "key": {"type": "string", "maxLength": MAX_KEY, "description": "A short dotted name"},
                "value": {"type": "string", "maxLength": MAX_VALUE, "description": "The fact, as short text"}}}}
FORGET = {"name": "forget", "description": "Remove a fact from your memory, once it's stale or wrong.",
          "input_schema": {"type": "object", "additionalProperties": False, "required": ["key"], "properties": {"key": {"type": "string", "maxLength": MAX_KEY}}}}
RUN = {"name": "run", "description": "Put a script (Python with the SDK) in one of 3 slots. Slot 1 runs now, in the background while you think; slots 2 and 3 wait their turn and start one after another, so queue the next plan before this one ends. slot \"next\" (the default) appends, or starts at once if nothing runs; 1 replaces the running script now (its action stops); 2 or 3 sets that slot.",
       "input_schema": {"type": "object", "required": ["script", "goal"], "properties": {
           "script": {"type": "string", "description": "Python using the SDK"}, "goal": {"type": "string", "maxLength": 300},
           "slot": {"anyOf": [{"type": "integer", "enum": [1, 2, 3]}, {"type": "string", "enum": ["next"]}]}}}}
DROP = {"name": "drop", "description": "Delete a script slot: 1 stops the running script (the next one starts), 2 or 3 deletes what waits there.",
        "input_schema": {"type": "object", "additionalProperties": False, "required": ["slot"], "properties": {"slot": {"type": "integer", "enum": [1, 2, 3]}}}}
QUERY = {"name": "query", "description": "Find something out without disturbing the running script: a short read-only script (farmer, day, here.find, people, check...) whose printed output comes back as the answer. It can't act; use run for that.",
         "input_schema": {"type": "object", "additionalProperties": False, "required": ["script"], "properties": {"script": {"type": "string", "description": "Python using the SDK's facts; print what you want to know"}}}}
SCREENSHOT = {"name": "screenshot", "description": "See the game screen now, with people, exits, and objects labelled name (x,y). It doesn't disturb the running script.",
              "input_schema": {"type": "object", "additionalProperties": False, "properties": {
                  "radius": {"type": "integer", "minimum": 2, "maximum": 20, "description": "Crop to this many tiles around the farmer"},
                  "grid": {"type": "boolean", "description": "Overlay tile coordinates"}}}}
WEB = {"name": "web", "description": "Ask a research helper a question about the game; it searches the web and reads the wiki, then answers in a few sentences. It takes a few seconds and costs a little, so remember what you learn.",
       "input_schema": {"type": "object", "additionalProperties": False, "required": ["question"], "properties": {"question": {"type": "string", "maxLength": 400}}}}
DOCS = {"name": "docs", "description": "Read a documentation topic by its path (like farming, or farming/crops from a link in another doc), or one section of it as path#section.",
        "input_schema": {"type": "object", "additionalProperties": False, "required": ["topic"], "properties": {"topic": {"type": "string", "maxLength": 100}}}}
SEARCH_DOCS = {"name": "search_docs", "description": "Search all the documentation for a word or regular expression; returns matching lines as topic#section: line.",
               "input_schema": {"type": "object", "additionalProperties": False, "required": ["pattern"], "properties": {"pattern": {"type": "string", "maxLength": 200}}}}
WAIT = {"name": "wait", "description": "Let the script run and end your turn. You're woken when it ends or needs you.", "input_schema": {"type": "object", "properties": {}}}
TOOLS = [REMEMBER, FORGET, RUN, DROP, QUERY, SCREENSHOT, WEB, DOCS, SEARCH_DOCS, WAIT]
MAP_RADIUS = 10  # tiles each way in the map at a wake-up in a new place (or the day's first)
NEAR_RADIUS = 5  # and at a wake-up in the same place as the last full map: a quarter of the tokens
REFUSED_WAITS = (30, 60, 120)  # seconds waited before asking again when the gateway refuses the account
BEDTIME_WAIT = 2300  # from this clock time, wait() with nothing running refuses (an hour later, even at home)
IDLE_WAIT_REFUSALS = 3  # wait() with nothing running before 9pm is refused this many times in a row before it's taken
IDLE_WAIT_FROM = 2100  # ...and from this clock time it's taken at once (unless it's too late: BEDTIME_WAIT)
IDLE_WAKE = 45  # real seconds a wait() with nothing running lasts: about an hour of game time at normal speed
NO_IMAGES = "(no image: this model can't take images, so screenshots are off; here.map() and here.find() say what's around)"


def marked(messages: list[dict]) -> list[dict]:
    """The conversation with cache markers on its newest block and on the newest block of the request before it (the user message
    just before the latest reply). Since 2 Dec 2026 the gateway's cache for qwen matches only at a marker where an earlier request
    had one: with the newest block alone marked, a growing conversation never matched (live: 0 cached of 13k, turn after turn;
    with both, 12.8k of 13.7k). The stored messages stay unmarked."""
    if not messages or not isinstance(messages[-1]["content"], list) or not messages[-1]["content"]:
        return messages
    at = [len(messages) - 1]
    last_reply = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "assistant"), None)
    if last_reply and messages[last_reply - 1]["role"] == "user" and isinstance(messages[last_reply - 1]["content"], list) and messages[last_reply - 1]["content"]:
        at.insert(0, last_reply - 1)
    out = list(messages)
    for i in at:
        content = out[i]["content"]
        out[i] = {**out[i], "content": [*content[:-1], {**content[-1], "cache_control": {"type": "ephemeral"}}]}
    return out


class ModelFailed(Exception):
    """The model can't go on: the gateway rejected the request, or the model kept returning nothing."""


class AccountRefused(ModelFailed):
    """The gateway refused the account itself (no credits, a bad key, no access to the model): no later day would go better."""


NO_EFFORT: set[str] = set()  # models the gateway refused a reasoning effort for


async def ask(client: Any, **request: Any) -> Any:
    """One model request, asked again while the gateway refuses the account (it has been momentary: credits topped up, a balance at
    zero for a moment), then AccountRefused. The agent's and the planner's requests go through here."""
    if request.get("model") in NO_EFFORT:
        request.pop("extra_body", None)
    for wait in (*REFUSED_WAITS, None):
        try:
            return await client.messages.create(**request)
        except anthropic.BadRequestError as ex:
            # the gateway stopped taking a reasoning effort for qwen3.7-flash (2 Dec 2026: every run's agent stopped on it):
            # without it the model reasons by its own default, so drop it for this model from now on
            if "extra_body" in request and "parameter's value is not valid" in str(ex):
                NO_EFFORT.add(request["model"])
                request.pop("extra_body")
                return await ask(client, **request)
            raise
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as ex:
            if wait is None:
                raise AccountRefused(f"the gateway refused the account: {ex.message[:300]}") from None
            await asyncio.sleep(wait)



@dataclass
class Usage:
    turns: int = 0
    input: int = 0
    cached: int = 0
    output: int = 0
    web: int = 0
    seconds: float = 0
    trims: int = 0  # cuts of stale context, each a cache miss
    refreshes: int = 0  # requests that only kept the cache warm while a script ran
    misses: list = field(default_factory=list)  # requests with much read fresh: "#turn Nk after Ss"

    def __str__(self) -> str:
        hit = self.cached / max(1, self.input + self.cached)
        return f"{self.turns} turns, {self.input + self.cached:,} tokens in ({hit:.0%} cached), {self.output:,} out, {self.web} web lookups, {self.seconds:.0f}s thinking, {self.trims} trims, {self.refreshes} cache refreshes" + (f"; misses: {', '.join(self.misses)}" if self.misses else "")


TRIM_AT = 20_000  # characters of stale context (about 5k tokens), at the least, worth one cache miss to cut
TRIM_SHARE = 0.3  # ...and at least this share of the whole context (qwen's cached price is a fifth of fresh: a cut pays back in ~4x(whole/stale) turns)
MISS_TOKENS = 4000  # fresh tokens in one request that count as a cache miss in the day's usage line
KEEP_WARM = 240  # seconds between cache refreshes while waiting on a script (the gateway's cache lasts about 5 minutes)
KEEP_WARM_MAX = 4  # refreshes in one wait: each costs about a tenth of a miss
DOCS_KEPT = 4  # turns a doc result stays whole
NEWS_KEPT = 4  # turns a wake-up's news (every action's result) stays whole
REPLIES_KEPT = 4  # the agent's own replies kept whole: older ones keep the start of their thinking, and their scripts as a line
THOUGHT_KEPT = 300  # characters


class Agent:
    def __init__(self, ctx: Context, *, api_key: str, model: str, system: str):
        self.ctx, self.model, self.system = ctx, model, system
        self.usage = Usage()
        self.messages: list[dict] = []  # what the model sees: old parts are cut down as they go stale
        # each refusal of wait() is a paid turn (v39's Spring 3: 21 of its 75): settings, so their worth can be measured
        self.idle_wait_refusals, self.queue_first = IDLE_WAIT_REFUSALS, True
        self.log: list[dict] = []  # the same, whole: the day as it happened, for the planner
        self.inbox: list[str] = []
        self._sent: list[tuple[float, str]] = []  # the player's messages not yet read, and when they came
        self.stop_reason: str | None = None
        self.effort = "low"  # how hard the agent reasons: low, medium, high, or off (the model's own default is high)
        self.client = anthropic.AsyncAnthropic(api_key=api_key, base_url=GATEWAY, max_retries=4, timeout=180)
        self.is_claude = "claude" in model
        self.images = True  # whether the model takes images; the first request it refuses for one turns them off
        self._alarm: asyncio.TimerHandle | None = None  # wakes a wait() with nothing running
        self._mapped: str | None = None  # the place the last full map was of
        self._steps: asyncio.Queue[Step] = asyncio.Queue()
        self._wake = asyncio.Event()  # the runner needs the agent
        self._stop = asyncio.Event()  # the director ended the turn
        self.runner = Runner(ctx, self._steps.put_nowait, self._wake.set)
        self.research: Research | None = None  # set by whoever has the TinyFish key
        self.dataset: Dataset | None = None  # where the agent's calls are logged, if anywhere
        self.custom_id: str | None = None  # Respan's custom ID for the agent's requests: <save folder>-<day>, set each morning

    def reset(self) -> None:
        self.messages.clear()
        self.log.clear()
        self.usage = Usage()
        self.runner.count = 0
        self.runner.idle_time, self.runner.idle_cause = Idle(), "morning"
        self._mapped = None  # a new day starts with the full map

    def tell(self, text: str) -> None:
        """Queue a message for the agent's next wake-up, without waking it (the director's notes)."""
        self.inbox.append(text)

    def steer(self, text: str) -> None:
        """The player's message: it joins the queue and wakes the agent, or is read right after the agent's current thought.
        The script keeps running; the agent decides what to do about it."""
        self.inbox.append(text)
        self._sent.append((time.monotonic(), text.removeprefix("PLAYER: ")))
        self.runner.wake("the player sent a message")

    def queued(self) -> list[tuple[float, str, str]]:
        """What waits for the agent to read, in the order it arrived: (when, "you" or "printed", text)."""
        return sorted([(t, "you", text) for t, text in self._sent] + [(t, "printed", text) for t, text in self.runner.printed])

    def interrupt(self, reason: str) -> None:
        """End the turn now, stopping the script (the director: the day ended)."""
        self.stop_reason = reason
        self._stop.set()

    async def think(self, prompt: str, opening: str = "") -> AsyncIterator[Step]:
        """Plan while the runner plays the scripts, until sleep() ends the day or the director stops the turn. An opening script
        (the planner's for the morning) starts at once, before the agent's first thought."""
        self.stop_reason = None
        self._stop.clear()
        # last night's news (the evening's actions, "woken because: the day ended") isn't today's: the day's first turn opened with
        # it after the morning report, as though the day had already ended
        self.runner.take()
        self.runner.start()
        if opening:
            try:
                await self.runner.run(opening, "the planner's first script", 1)
            except Rejected as ex:
                prompt += f"\n\n(The planner's first script couldn't start: {ex}. Start the day yourself.)"
        play = self._play(prompt)
        try:
            async for s in play:
                yield s
        finally:
            await play.aclose()
            await self.runner.halt(self.stop_reason or "the turn ended")
        while not self._steps.empty():
            yield self._steps.get_nowait()

    async def _play(self, prompt: str) -> AsyncIterator[Step]:
        r = self.runner
        self._wake.clear()
        self._append("user", [{"type": "text", "text": prompt}, *self._news(full=False)])
        while True:
            if getattr(self.ctx.game.d, "human", False):
                yield Step("agent", "paused")
                await self._wait_for_player()
                yield Step("agent", "resumed")
            yield Step("agent", "thinking")
            request = asyncio.ensure_future(self._send())
            async for s in self._during(request):
                yield s
            if self._stop.is_set():
                request.cancel()
                return
            response = request.result()
            yield Step("agent", "done")
            for b in response.content:
                if b.type == "thinking" and b.thinking.strip():
                    yield Step("think", b.thinking.strip())
                elif b.type == "text" and b.text.strip():
                    yield Step("say", b.text.strip())
            self._append("assistant", self._keep(response))
            if response.stop_reason == "refusal":
                raise ModelFailed("the model declined to continue")
            calls = [b for b in response.content if b.type == "tool_use"]
            results, waiting = [], False
            for call in calls:
                args = call.input if isinstance(call.input, dict) else {}
                if call.name == "web":
                    yield Step("agent", "researching", data={"question": str(args.get("question", ""))})
                if call.name == "wait" and self.runner.idle and any(r["is_error"] for r in results):  # see the failure now, not in an hour
                    content, ok, step = [{"type": "text", "text": "nothing is running and a call above failed: fix it or run something, then wait"}], False, None
                else:
                    content, ok, step = await self._tool(call.name, args)
                if step:
                    yield step
                waiting |= call.name == "wait" and ok  # only wait ends the turn: run and drop return at once
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": content, "is_error": not ok})
            if not calls:
                nudge = "You ran out of room. Think less, and act with one tool call." if response.stop_reason == "max_tokens" else \
                    "Your turn goes on until you call wait(): act with a tool, or wait() once a script is running."
                results = [{"type": "text", "text": nudge}]
            self._append("user", results)
            if waiting and not (self.ctx.finished or r.error):
                yield Step("agent", "waiting")
                wake = asyncio.ensure_future(self._wake.wait())
                warm = asyncio.ensure_future(self._keep_warm(wake))
                async for s in self._during(wake):
                    yield s
                wake.cancel()
                warm.cancel()
                if self._stop.is_set():
                    return
            if self.ctx.finished or r.error:
                break
            self._append("user", await self._observe())
            self._shrink()
        if r.error:
            raise r.error

    async def _tool(self, name: str, args: dict) -> tuple[list[dict], bool, Step | None]:
        """Run one tool call: what goes back to the model, whether it worked, and the step to show."""
        if self.ctx.finished:
            outcome, step = Outcome("not run: the day is over", ok=False), None
        elif name in ("remember", "forget"):  # memory changes at once, even while a script runs
            outcome = self.ctx.memory.use(name, args)
            text, data = Memory.note(name, args, outcome)
            step = Step("notes", text, outcome.ok, data)
        elif name == "query":
            source = args.get("script")
            try:
                outcome = Outcome(await self.runner.query(source)) if isinstance(source, str) and source.strip() else Outcome("query takes a script", ok=False)
            except Rejected as ex:
                outcome = Outcome(f"query rejected: {ex}", ok=False)
            step = Step("query", outcome.text, outcome.ok, {"script": source})
        elif name in ("docs", "search_docs"):  # answered at once, from files
            outcome = docs.tool(name, args)
            step = Step("docs", f"{name} {args.get('topic') or args.get('pattern')}", outcome.ok)
        elif name == "web":
            outcome = await self._web(args)
            step = Step("web", outcome.text, outcome.ok, {"question": str(args.get("question", ""))})
        elif name == "screenshot":
            content = await self._screenshot(args)
            return content, True, Step("info", "the agent took a screenshot" if content[0]["type"] == "image" else content[0]["text"])
        elif name in ("run", "drop", "wait"):
            outcome = await self._control(name, args)
            starts_now = name == "run" and outcome.ok and outcome.text.startswith(("started", "stopped the previous", "slot 1 now"))
            step = Step("plan", outcome.text, outcome.ok, {"script": args.get("script"), "goal": args.get("goal"), "queued": not starts_now} if name == "run" else {})
        else:
            outcome, step = Outcome(f"{name} isn't a tool: act and look by running a script which calls the SDK", ok=False), None
        return [{"type": "text", "text": outcome.text}], outcome.ok, step

    async def _during(self, work: asyncio.Future) -> AsyncIterator[Step]:
        """Pass on the runner's steps until work is done or the turn is stopped."""
        stop = asyncio.ensure_future(self._stop.wait())
        try:
            while not work.done() and not self._stop.is_set():
                step = asyncio.ensure_future(self._steps.get())
                await asyncio.wait({work, stop, step}, return_when=asyncio.FIRST_COMPLETED)
                if step.done():
                    yield step.result()
                else:
                    step.cancel()
        finally:
            stop.cancel()
        while not self._steps.empty():
            yield self._steps.get_nowait()

    async def _wait_for_player(self) -> None:
        """The player took control (F8): stop the script, make no model calls, and wait until it's given back."""
        await self.runner.interrupt("the player took control")
        g = self.ctx.game
        while g.d.human:
            await asyncio.sleep(0.5)
            try:
                await g.read("state")  # every reply says who has control
            except BridgeError:
                pass
        self._wake.clear()
        self._append("user", [{"type": "text", "text": "PLAYER: I took control for a while and gave it back. Check what changed (time, place, energy, items) before going on."}])

    async def _control(self, name: str, args: dict) -> Outcome:
        """Handle run, drop, and wait."""
        if name == "wait":
            if self.runner.idle:  # nothing would wake you, so a timer does (the guard keeps the farmer safe meanwhile)
                self.runner.idle_time.waits += 1
                try:
                    clock, place, home = await self.ctx.game.read(["time.clock", "location.name", "player.home"])
                except BridgeError:
                    clock, place, home = 0, "", ""
                if clock >= BEDTIME_WAIT and place != (home or "FarmHouse") or clock >= BEDTIME_WAIT + 100:
                    # an idle hour this late ends in passing out (2am) far from bed: v14 waited from 11:20pm, meaning to sleep
                    return Outcome(f"not waiting: it's {clock // 100 % 12 or 12}:{clock % 100:02d}{'am' if clock >= 2400 else 'pm'}, nothing is running, and at 2am "
                                   "the farmer passes out wherever he is. Run a script now: more work, or sleep() (it walks home first)", ok=False)
                refused = getattr(self, "_refused_idle_waits", 0)
                if clock < IDLE_WAIT_FROM and refused < self.idle_wait_refusals:
                    # an idle wait is an hour of the farmer standing still: v22's first day had 7; refusing only every other one let
                    # v28-keep idle through 4 of them (560 game minutes in a day)
                    self._refused_idle_waits = refused + 1
                    return Outcome("not waiting: nothing is running, so the farmer would stand still for an hour. Run a script: what the plan "
                                   "says next, or as it is `with until(minutes=60): gather([\"weeds\", \"twigs\", \"stone\"])`; to wait for a "
                                   "time (a shop opening), put wait(\"9:00 am\") in the script. If you really mean to idle, wait() again.", ok=False)
                self._refused_idle_waits = 0
                self._alarm = asyncio.get_running_loop().call_later(IDLE_WAKE, self.runner.wake, "an hour went by with nothing running")
                return Outcome("nothing is running: you'll be woken in about an hour of game time (run a script to act sooner)")
            running = self.runner.script
            if self.queue_first and running is not None and not self.runner.waiting and getattr(self, "_asked_to_queue", None) is not running:
                # the queue's about to run dry: when this script ends, the farmer waits while you think (half of all idle time)
                self._asked_to_queue = running
                return Outcome("not waiting yet: nothing is queued after the running script, so when it ends the farmer stands idle while "
                               "you think. Queue what comes after it now (run(..., slot=\"next\")), then wait(). If there's truly nothing "
                               "to queue, wait() again.", ok=False)
            return Outcome("waiting")
        if name == "drop":
            slot = args.get("slot")
            return Outcome(await self.runner.drop(slot)) if slot in (1, 2, 3) else Outcome("drop takes a slot: 1, 2, or 3", ok=False)
        source, goal = args.get("script"), args.get("goal")
        if not isinstance(source, str) or not isinstance(goal, str):
            return Outcome("run takes script (text), goal (text), and slot (1, 2, 3, or next)", ok=False)
        try:
            done = await self.runner.run(source, goal, args.get("slot", "next"))
            self._refused_idle_waits = 0  # it ran something: idle waits are refused afresh
        except Rejected as ex:
            return Outcome(f"run rejected, nothing changed: {ex}", ok=False)
        return Outcome(f"{done}\n{self.runner.describe()}")

    def _news(self, full: bool = True) -> list[dict]:
        """Messages (the player's first), what the script did and logged, and why the agent was woken."""
        trace, images, why = self.runner.take()
        parts = []
        if self.inbox:
            self.inbox.sort(key=lambda text: not text.startswith("PLAYER"))
            parts.append("\n".join(self.inbox))
            self.inbox, self._sent = [], []
        if trace:
            parts.append("What happened:\n" + "\n".join(trace))
        if full and self.runner.current is None and (happened := news(self.ctx.game.drain_journal())):
            parts.append(f"Meanwhile:\n{happened}")
        if why:
            parts.append("Woken because: " + "; ".join(why))
        if images and not self.images:
            parts.append(NO_IMAGES)
            images = []
        return ([{"type": "text", "text": "\n\n".join(parts)}] if parts else []) + [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": i.data}} for i in images]

    async def _observe(self) -> list[dict]:
        """A wake-up: the news, the farmer and a map of what's around, and what is running."""
        self._wake.clear()
        if self._alarm:  # woken anyway: the idle wait is over
            self._alarm.cancel()
            self._alarm = None
        news = self._news()
        return [*news, {"type": "text", "text": f"Farmer: {await status(self.ctx.game)}\n{await self._backpack()}{await self._map()}{self.runner.describe()}"}]

    async def _backpack(self) -> str:
        try:
            items = await self.ctx.game.inventory()
            free = await self.ctx.game.read("player.free_slots")
        except Exception:
            return ""
        def one(i: dict) -> str:
            extra = f" (water {i['water']}/{i['water_max']})" if i.get("water") is not None else f" x{i['stack']}" if (i.get("stack") or 1) > 1 else ""
            return f"{i['name']}{extra}"
        return f"Backpack ({free} free): {', '.join(one(i) for i in items)}\n"

    async def _map(self) -> str:
        """A text map of the farmer's surroundings, and the named things on it, for every wake-up: the full one in a new place, a near
        one in the place the last full map showed (every wake-up's map is sent again on every later turn, so it's kept small)."""
        try:
            place = await self.ctx.game.read("location.name")
            m = await look.tile_map(self.ctx.game, MAP_RADIUS if place != self._mapped else NEAR_RADIUS)
            self._mapped = place
        except Exception:  # between locations, or in a menu: the status says enough
            return ""
        nearby = "; ".join(m.get("notable", [])[:15])
        return f"Map of {m['location']} around you:\n{m['map']}\n" + (f"Nearby: {nearby}\n" if nearby else "")

    async def _screenshot(self, args: dict) -> list[dict]:
        if not self.images:
            return [{"type": "text", "text": NO_IMAGES}]
        radius, grid = args.get("radius"), bool(args.get("grid"))
        try:
            image = await Screen().shot(self.ctx, radius, grid)
        except Exception as ex:
            return [{"type": "text", "text": f"no screenshot: {ex}"}]
        return [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image.data}}, {"type": "text", "text": "the screen now"}]

    async def _web(self, args: dict) -> Outcome:
        """The web tool: a small research subagent answers, so searched pages never enter this context."""
        question = args.get("question")
        if not isinstance(question, str) or not question.strip():
            return Outcome("web takes a question", ok=False)
        if not self.research:
            return Outcome("web lookups are off (no TINYFISH_API_KEY, or --no-web)", ok=False)
        self.usage.web += 1
        try:
            answer = await self.research.answer(question)
        except anthropic.APIError as ex:
            return Outcome(f"the lookup failed: {ex.message[:200]}", ok=False)
        return Outcome(answer)

    # --- internals -----------------------------------------------------------------------------------------

    def _append(self, role: str, content: list) -> None:
        """Add a message, joined to the last if it's from the same side, since the sides must alternate; and a copy to the log, which
        trimming doesn't touch."""
        for messages, blocks in ((self.messages, content), (self.log, copy.deepcopy(content))):
            if messages and messages[-1]["role"] == role:
                messages[-1] = {"role": role, "content": [*messages[-1]["content"], *blocks]}
            else:
                messages.append({"role": role, "content": blocks})

    def _keep(self, response: Any) -> list[dict]:
        """Choose which blocks to send back on later turns."""
        if self.is_claude:
            return [b.model_dump(exclude_none=True) for b in response.content]
        kept: list[dict] = []
        for b in response.content:
            if b.type == "text" and b.text.strip():
                kept.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                kept.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input if isinstance(b.input, dict) else {}})
        return kept or [{"type": "text", "text": "(thinking)"}]

    def _count(self, response: Any, seconds: float) -> None:
        self.usage.turns += 1
        fresh, now = response.usage.input_tokens or 0, time.monotonic()
        sent = [json.dumps(m, sort_keys=True) for m in self.messages]
        if fresh > MISS_TOKENS:  # where the cache missed, how long after the last request (its entries last about 5 minutes), and
            gap = now - seconds - getattr(self, "_answered_at", now - seconds)  # the first message that isn't as it was then
            before = getattr(self, "_sent", [])
            changed = next((i for i, (a, b) in enumerate(zip(before, sent)) if a != b), None)
            where = f", message {changed} of {len(sent)} changed ({self.messages[changed]['role']}: {', '.join(b.get('type', '?') for b in self.messages[changed]['content']) if isinstance(self.messages[changed]['content'], list) else 'text'})" if changed is not None else ""
            self.usage.misses.append(f"#{self.usage.turns} {fresh // 1000}k after {gap:.0f}s{where}")
        self._sent = sent
        self._answered_at = now
        self.usage.input += response.usage.input_tokens or 0
        self.usage.cached += getattr(response.usage, "cache_read_input_tokens", 0) or 0
        self.usage.output += response.usage.output_tokens or 0
        self.usage.seconds += seconds

    async def _send(self) -> Any:
        """One model call, tried again as each failure allows: rate limits back off, a refused account waits a few minutes (it has
        been momentary), images go when the model refuses them, and an empty reply is asked again."""
        started = time.monotonic()
        limited = empty = blocked = 0
        while True:
            request = dict(
                model=self.model, max_tokens=6000, tools=TOOLS, messages=marked(self.messages),
                system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
                **({"metadata": {"respan_params": {"custom_identifier": self.custom_id}}} if self.custom_id else {}),
                **({"thinking": {"type": "disabled"}} if self.effort == "off" else {"extra_body": {"output_config": {"effort": self.effort}}}),
            )
            sent = time.time()
            self._last_request = request
            try:
                response = await ask(self.client, **request)
            except anthropic.RateLimitError:
                limited += 1
                if limited > 4:
                    raise ModelFailed("the gateway kept limiting the rate of requests") from None
                await asyncio.sleep(5 * 2**limited)
                continue
            except anthropic.BadRequestError as ex:
                if self.images and "unsupported_input_type" in f"{ex} {ex.body}":
                    self.images = False
                    self._drop_images()
                    continue
                if "content_policy" in f"{ex} {ex.body}" and blocked < 3:
                    # a false alarm on a farm's map stopped v44's agent for a whole day at 7:30am: ask again, then without the
                    # latest look around, then with every stale part cut, before giving up
                    blocked += 1
                    if blocked == 2:
                        self._blank_latest_view()
                    elif blocked == 3:
                        self._trim(force=True)
                    continue
                raise ModelFailed(f"the gateway rejected the request: {ex.message[:300]}") from None
            self._count(response, time.monotonic() - started)
            if self.dataset:
                self.dataset.call(self.custom_id or "unknown", request, response, sent, time.time())
            if response.content:
                return response
            empty += 1
            if empty >= 4:
                raise ModelFailed("the model kept returning nothing")

    async def _keep_warm(self, wake: asyncio.Future) -> None:
        """While the agent waits on a script, ask the last request again now and then for one token: the gateway's cache lasts about
        5 minutes, and a turn after a longer wait read the whole conversation uncached (v35's Spring 3: 38% from the cache). A
        refresh reads it at the cached price, about a tenth of a miss; past KEEP_WARM_MAX of them, the miss is cheaper."""
        for _ in range(KEEP_WARM_MAX):
            done, _pending = await asyncio.wait({wake}, timeout=KEEP_WARM)
            if done or not getattr(self, "_last_request", None):
                return
            request = {k: v for k, v in self._last_request.items() if k != "extra_body"}
            try:
                r = await ask(self.client, **{**request, "max_tokens": 1, "thinking": {"type": "disabled"}})
            except Exception:  # a refresh is only a saving: never a reason to stop
                return
            self.usage.input += r.usage.input_tokens or 0
            self.usage.cached += getattr(r.usage, "cache_read_input_tokens", 0) or 0
            self.usage.refreshes += 1
            self._answered_at = time.monotonic()  # the cache's five minutes start again

    def _blank_latest_view(self) -> None:
        """The newest look around (the map and status the agent was shown) as a one-line note."""
        for m in reversed(self.messages):
            if m["role"] != "user":
                continue
            for b in m["content"]:
                if b.get("type") == "text" and b["text"].startswith("Farmer:"):
                    b["text"] = b["text"].split("\n", 1)[0] + "\n(the map is left out this turn)"
            return

    def _trim(self, force: bool = False) -> None:
        """Cut what has gone stale, all at once when there's enough of it: every observation but the latest down to its status
        line, doc results from more than DOCS_KEPT turns ago down to a note, and the news of wake-ups more than NEWS_KEPT ago down
        to the player's words and why it woke (the log keeps it all, for the planner). Any edit to an old block makes the rest of the
        context miss the cache for one request, so it waits until the stale part is big enough (TRIM_AT) to pay for that."""
        names = {b["id"]: (b["name"], b.get("input") or {}) for m in self.messages if m["role"] == "assistant" for b in m["content"] if b.get("type") == "tool_use"}
        users = [m for m in self.messages if m["role"] == "user"]
        cuts: list[tuple[dict, str]] = []
        for age, m in enumerate(reversed(users)):
            for b in m["content"]:
                if age and b.get("type") == "text" and b["text"].startswith("Farmer:") and "\n" in b["text"]:
                    cuts.append((b, b["text"].split("\n", 1)[0]))
                elif age > NEWS_KEPT and b.get("type") == "text" and "What happened:" in b["text"]:
                    kept = [line for line in b["text"].split("\n") if line.startswith(("PLAYER", "Woken because"))]
                    cuts.append((b, "\n".join([f"(an earlier wake-up's news, {b['text'].count(chr(10)) + 1} lines, cut)", *kept])))
                elif age > DOCS_KEPT and b.get("type") == "tool_result" and names.get(b["tool_use_id"], ("",))[0] in ("docs", "search_docs"):
                    name, args = names[b["tool_use_id"]]
                    text = "".join(c.get("text", "") for c in b["content"]) if isinstance(b["content"], list) else str(b["content"])
                    if not text.startswith("(read"):
                        what = f'docs("{args.get("topic", "")}")' if name == "docs" else f'search_docs("{args.get("pattern", "")}")'
                        cuts.append((b, f"(read {what} here, {len(text)} characters; read it again if you need it)"))
        # the agent's own old replies: its thinking down to its start, and the scripts it ran down to a line (v29's Spring 9: 62k
        # characters of thinking and 55k of run calls stayed all day, so each turn re-read them)
        for age, m in enumerate(reversed([m for m in self.messages if m["role"] == "assistant"])):
            if age <= REPLIES_KEPT:
                continue
            for b in m["content"]:
                if b.get("type") == "text" and len(b["text"]) > THOUGHT_KEPT + 40 and not b["text"].endswith("(cut)"):
                    cuts.append((b, b["text"][:THOUGHT_KEPT].rstrip() + " … (cut)"))
                elif b.get("type") == "tool_use" and b.get("name") == "run" and len(str((b.get("input") or {}).get("script", ""))) > 120:
                    source = str(b["input"]["script"])
                    cuts.append((b, f"# ({source.count(chr(10)) + 1} lines, ran earlier; cut)"))
        stale = sum(len(json.dumps(b)) - len(short) for b, short in cuts)
        whole = len(json.dumps(self.messages))
        # a cut makes the next request miss the cache for everything after it (the cache matches a whole earlier prefix), so it costs
        # about a full uncached read: with cached tokens at a tenth of the price, it pays only once the stale part is a good share of
        # the whole. v33 cut every few turns at the old 20k characters and read 56% of its tokens from the cache, not 99%.
        if not force and stale < max(TRIM_AT, whole * TRIM_SHARE):
            return
        self.usage.trims += 1
        for b, short in cuts:
            if b.get("type") == "tool_result":
                b["content"] = [{"type": "text", "text": short}]
            elif b.get("type") == "tool_use":
                b["input"] = {**b["input"], "script": short}
            else:
                b["text"] = short

    def _drop_images(self) -> None:
        """The model refused an image: every image in the context becomes a note."""
        for m in self.messages:
            for b in m["content"] if m["role"] == "user" else []:
                for c in [b, *(b["content"] if b.get("type") == "tool_result" and isinstance(b["content"], list) else [])]:
                    if c.get("type") == "image":
                        c.clear()
                        c.update(type="text", text=NO_IMAGES)

    def _shrink(self) -> None:
        """Keep the context small: old screenshots and stale observations go. Done rarely, since it invalidates the prompt cache."""
        blocks = [c for m in self.messages if m["role"] == "user" for b in m["content"] for c in ([b] if b.get("type") != "tool_result" else b["content"] if isinstance(b["content"], list) else [])]
        images = [b for b in blocks if b.get("type") == "image"]
        for block in images[:-2] if len(images) > 6 else []:
            block.clear()
            block.update(type="text", text="(old screenshot removed)")
        self._trim()

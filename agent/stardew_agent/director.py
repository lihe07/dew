"""Runs the days. Each day: the morning report, the agent playing until it calls sleep(), then the night: held at its first
screen (in multiplayer, everyone waits), the planner writes the diary, tidies the memory and plans tomorrow; then the screens
run (the planner chooses any profession) and the day is saved."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import Awaitable, Callable

from . import look
from .agent import AccountRefused, Agent, ModelFailed
from .dataset import Dataset
from .driver import BridgeError, HumanControl
from .game import ActionError, Game
from .look import STATUS, news, render, status
from .memory import Memory
from .planner import Planner, record
from .script import CAUSES, Context
from .storage import SEASONS, SaveData, day_key
from .trade import coverable, rooms_done, wants


class Director:
    def __init__(self, game: Game, agent: Agent, ctx: Context, *, save: SaveData, planner: Planner | None = None, show: Callable[..., None] = lambda kind, text, data=None, ok=True: None, dataset: Dataset | None = None):
        self.game, self.agent, self.ctx, self.planner, self.dataset = game, agent, ctx, planner, dataset
        if planner:
            planner.show = self.show
        self.save = save
        self._show = show
        self.after_result: Callable[[], Awaitable[None]] | None = None  # e.g. to draw the map
        self.ended = False  # the day ended without sleep
        ctx.memory = Memory(save.memory_file)
        ctx.before_action = self.wait_for_control  # the player may have taken control

    def show(self, kind: str, text: str, data: dict | None = None, ok: bool = True) -> None:
        """Show a step and add it to the day's transcript."""
        try:
            self.save.record(kind, text, data, ok)
        except OSError:
            pass  # a full disk mustn't stop play
        self._show(kind, text, data, ok)

    # --- the diary ----------------------------------------------------------------------------------------

    def write_diary(self, date: str, text: str, summary: str = "") -> None:
        """Keep the planner's diary of the day, ended by the day's numbers (diary.jsonl: for the view and for people; the planner
        keeps its own diaries in its conversation)."""
        text = f"{text}\nEnd of day: {summary}" if text and summary else text
        if not text:
            return
        self.save.diary_file.parent.mkdir(parents=True, exist_ok=True)
        with self.save.diary_file.open("a") as f:
            f.write(json.dumps({"date": date, "summary": text}) + "\n")
        self.show("notes", f"diary, {date}: {text}")

    # --- the player ----------------------------------------------------------------------------------------

    async def wait_for_control(self) -> None:
        if not await self.game.read("state") or not self.game.d.human:
            return
        self.show("info", "you have control; press F8 in the game to give it back")
        while self.game.d.human:
            await asyncio.sleep(1)
            await self.game.read("state")
        self.agent.tell("PLAYER: I took control for a while and gave it back. Check what changed.")

    # --- days ----------------------------------------------------------------------------------------------

    async def play(self, days: int = 0, budget: float = 0.0) -> None:
        """Play this many days, or (0) until the program is stopped; with a budget (USD), stop after the day that goes over it."""
        await self.night_screens()  # a run stopped partway through a night finishes it first
        played = 0
        while not days or played < days:
            try:
                await self.day()
            except AccountRefused as ex:  # every later call would be refused too: stop here, saying why
                self.show("error", f"stopping: {ex}")
                return
            played += 1
            if budget and self.dataset and self.dataset.total > budget:
                self.show("info", f"stopping: ${self.dataset.total:.4f} spent, over the budget of ${budget}")
                return

    async def day(self) -> None:
        g = self.game
        await self.wait_for_control()
        self.agent.reset()
        self.ctx.finished, g.sales = False, []
        await self._settle_morning()
        date = await g.date()
        self.agent.custom_id = f"{self.save.folder}-{day_key(date)}"
        self.show("day", date)
        self.show("status", "", {"status": await g.read(STATUS)})  # the view's clock and farmer, before any action
        start = await g.read({"money": "player.money", "skills": "player.skills", "year": "time.year", "season": "time.season", "day": "time.day"})
        report = await self.report()  # a run stopped partway through a day starts it again from here, as the game does
        self.show("report", report)
        self.ended = False
        today = self.ctx.today = await g.read("time.total")
        watch = asyncio.create_task(self.watch(today))
        try:
            opening = self.planner.take_first_script() if self.planner else ""
            if opening:  # (not `start`: that's the day's starting numbers, which the night reads)
                first = (f"{report}\n\nThe planner's first script is already running in slot 1, so the farmer is busy while you read:\n```\n{opening}\n```\n"
                         "Read the plan, then queue what comes after it (slot 2). Replace it (slot 1) only if it's clearly wrong for today.")
            else:
                first = f"{report}\n\nStart the farmer on a short first script now (the chores you know); read and plan the rest while it runs."
            await self.think(first, opening)
        except AccountRefused:
            raise
        except ModelFailed as ex:
            self.show("error", f"the agent stopped: {ex}")
        except HumanControl:
            await self.wait_for_control()
            self.show("info", "continuing the day")
            return await self.day()
        finally:
            watch.cancel()
        if self.ended:
            self.show("info", "the farmer passed out")
        elif not self.ctx.finished:  # the agent's day ends with sleep(); it failed before that
            await self.force_sleep()
        await self.night(date, start, today)

    async def night(self, date: str, start: dict, today: int) -> None:
        """The farmer is in bed. The night is held at its first screen while the planner reads the day (and what that screen
        shows, like the shipping total) and plans tomorrow: the next day can't start meanwhile, in multiplayer for anyone.
        A night without screens is already morning: single-player pauses it in the game menu; in multiplayer the clock runs.
        Then the screens run (the planner chooses any profession), and the day ends with its numbers and is saved."""
        g = self.game
        self.ctx.last_night = await g.finish_night(today, hold=True)  # today: in multiplayer, waiting in bed for the others isn't morning
        if "holding" not in self.ctx.last_night:
            await g.pause()  # the next day's ready() closes the menu
        diary = await self.plan_tomorrow(date, self.day_summary(start, await self._numbers()))
        await self.night_screens()
        now = await self._numbers()
        summary = self.day_summary(start, now)
        if self.dataset:
            await self.send_metrics(start, now)
        self.write_diary(date, diary, summary)
        self.ctx.memory.save()  # everything reaches disk only now that the day is over, as the game's own save does
        try:
            self.save.save_context(date, self.agent.messages, self.agent.usage.turns)
        except (OSError, TypeError, ValueError) as ex:
            self.show("error", f"couldn't save the agent's context: {ex}")
        if self.planner:
            self.planner.save()
        self.show("info", f"usage: {self.agent.usage}", {"usage": dataclasses.asdict(self.agent.usage)})
        self.save.end_day()

    async def plan_tomorrow(self, date: str, summary: str) -> str:
        """The planner's night: it reads the day (what the agent did, the day's numbers, the memory, the farmer's state and
        friendships), edits the memory, and keeps the goals and tomorrow's plan, which the next morning's report carries.
        Returns its diary of the day."""
        if not self.planner:
            return ""
        parts = [f"# The day, as the agent played it\n{record(self.agent.log) or '(nothing recorded)'}",
                 f"# The day's numbers\n{summary or '(not read)'}"]
        try:
            g = self.game
            stats = await g.read({"money": "player.money", "earned": "player.totalMoneyEarned", "deepest": "player.deepestMineLevel"})
            parts.append(f"# The farmer\n{render(await look.state(g))}\nmoney {stats['money']}g, {stats['earned']}g earned in all, the mines' deepest floor {stats['deepest']}"
                         f"\ninventory:\n{render(await look.items(g), 1)}\nfriendships:\n{render(await look.people(g), 1)}")
        except BridgeError as ex:
            parts.append(f"(the farmer's state couldn't be read: {ex})")
        try:
            parts.append(await self.community_center())
        except BridgeError as ex:
            parts.append(f"(the Community Center couldn't be read: {ex})")
        self.show("info", "the planner is planning tomorrow")
        diary = await self.planner.night(date, "\n\n".join(parts), self.ctx.memory)
        u = self.planner.used
        tokens = u["fresh"] + u["cached"]
        self.show("info", f"the planner used {tokens:,} tokens in ({u['cached'] / max(1, tokens):.0%} cached), {u['out']:,} out")
        return diary

    async def community_center(self) -> str:
        """The race, for the planner: whether bundles can be handed in, and if not what opens them; each unfinished bundle's
        remaining needs, and which of them the backpack already holds (cc.give() hands those in)."""
        g = self.game
        rows, items, closed = await g.bundles(), await g.inventory(), await g.cc_closed()
        lines = [f"# The Community Center (the race: every bundle done, in as few days as possible)",
                 f"{sum(b['done'] for b in rows)} of {len(rows)} bundles done, {rooms_done(rows)} of 6 rooms.",
                 f"Closed: {closed}." if closed else "Open: cc.give() hands in what the backpack holds."]
        for b in rows:
            if b["done"]:
                continue
            given = sum(i["given"] for i in b["items"])
            needs = [wants(i) for i in b["items"] if not i["given"]]
            held = [wants(i) for i in coverable(b, items)]
            if not b["open"]:  # its room's scroll isn't up: cc.give() takes nothing for it yet
                lines.append(f"- {b['room']} / {b['name']} (room not open yet; rooms open as bundles are done): {', '.join(needs)}")
                continue
            lines.append(f"- {b['room']} / {b['name']}: {max(0, b['slots'] - given)} more of: {', '.join(needs)}"
                         + (f"; in the backpack now: {', '.join(held)}" if held else ""))
        return "\n".join(lines)

    async def send_metrics(self, start: dict, now: dict | None) -> None:
        """The day's numbers for the dataset: what it cost (every model call: the agent's, the planner's, the web helper's), gold,
        turns, and the race: the Community Center's bundles and rooms done, against the game day (Spring 1 of year 1 is 1)."""
        d = self.dataset
        spent, by = d.take_spent()
        d.metric("cost_usd", spent)
        self.show("info", f"the day cost ${spent:.4f}" + (f" ({', '.join(f'{m} ${c:.4f}' for m, c in sorted(by.items(), key=lambda x: -x[1]))})" if by else ""))
        d.metric("turns", self.agent.usage.turns)
        idle = self.agent.runner.idle_time  # time the farmer waited on the agent with nothing running
        d.metric("idle_game_minutes", idle.minutes)
        d.metric("idle_seconds", round(idle.seconds, 1))
        d.metric("idle_waits", idle.waits)
        for cause in CAUSES:  # what left nothing running: the day's start, a script ending with nothing queued, failing, or stopped
            d.metric(f"idle_{cause}", idle.by_cause.get(cause, 0))
        causes = ", ".join(f"{c.replace('_', ' ')} {idle.by_cause[c]}" for c in CAUSES if idle.by_cause.get(c))
        self.show("info", f"idle: {idle.minutes} game minutes ({idle.seconds:.0f}s) with nothing running ({causes or 'none'}); "
                          f"{idle.waits} wait() calls with nothing running")
        d.metric("game_day", (start["year"] - 1) * 112 + SEASONS.index(str(start["season"]).lower()) * 28 + start["day"])
        if now:
            d.metric("gold_earned", now["money"] - start["money"])  # after the night, so the shipping income counts
            d.metric("money", now["money"])
        try:
            bundles = await self.game.bundles()  # the six rooms, as cc reads them
        except BridgeError:
            return
        d.metric("bundles_done", sum(b["done"] for b in bundles))
        d.metric("cc_rooms_done", rooms_done(bundles))

    async def _numbers(self) -> dict | None:
        try:
            return await self.game.read({"money": "player.money", "skills": "player.skills"})
        except BridgeError:
            return None

    def day_summary(self, start: dict, now: dict | None) -> str:
        """The day in numbers: money, what was sold, level-ups, and what the night's screens showed so far (shipping, level-ups,
        the professions chosen)."""
        if not now:
            return ""
        parts = [f"money {start['money']}g -> {now['money']}g ({now['money'] - start['money']:+}g)"]
        if self.game.sales:
            parts.append("sales: " + ", ".join(self.game.sales))
        parts += [f"{skill} level {start['skills'].get(skill, 0)} -> {level}" for skill, level in (now.get("skills") or {}).items()
                  if isinstance(level, int) and level > (start.get("skills") or {}).get(skill, 0)]
        night = self.ctx.last_night or {}
        if night.get("notes"):
            parts.append("the night: " + ", ".join(night["notes"]))
        if night.get("chose"):
            parts.append("professions chosen: " + night["chose"])
        return "; ".join(parts)

    async def night_screens(self) -> None:
        """The night's screens (shipping, level-ups) until morning, if the night is on. The planner chooses any profession offered.
        What the night brought is kept in ctx.last_night, for the day's numbers and the next morning's report."""
        g = self.game
        try:
            if not await g.read("state.night or menu.type == 'LevelUpMenu' or menu.type == 'ShippingMenu'"):
                return
        except BridgeError:
            return
        result, chose = await g.finish_night(), []
        while result.get("needs_choice"):
            self.show("wake", f"a profession to choose ({result['needs_choice']})")
            option = await self.planner.choose(result["needs_choice"], result["professions"]) if self.planner else None
            if option is None:
                self.show("info", "no profession was chosen; the choice is left open in the game")
                break
            chose.append(result["professions"][option])
            self.show("notes", f"the planner chose {chose[-1]}")
            previous, result = result, await g.choose_profession(option)
            if result == previous:  # the click didn't take
                break
        self.ctx.last_night = {**result, "chose": "; ".join(chose)} if chose else result

    async def think(self, prompt: str, opening: str = "") -> None:
        """Let the agent play, showing what it does, until it calls sleep() or the day ends without it."""
        async for s in self.agent.think(prompt, opening):
            self.show(s.kind, s.text, s.data, s.ok)
            if s.kind == "result" and self.after_result:
                await self.after_result()

    async def watch(self, today: int) -> None:
        """While the day is played, notice it ending without sleep (passing out): the same sign on two reads in a row."""
        seen = None
        while not self.ctx.finished:
            await asyncio.sleep(2)
            job = self.agent.runner.current
            if job and job.name == "sleep":
                continue  # going to bed ends the day on purpose
            try:
                t = await self.game.read({"total": "time.total", "night": "state.night", "out": "state.passed_out"})
            except BridgeError:
                continue
            signs = [k for k, on in (("the day changed", t["total"] != today), ("night", t["night"]), ("passed out", t["out"])) if on]
            if self.ctx.finished or not signs:
                seen = None
                continue
            if seen != signs:  # a sign seen once could be a misreading mid-transition
                seen = signs
                continue
            self.ended = True
            self.show("info", f"the day ended without sleep ({', '.join(signs)})")
            self.agent.interrupt("the day ended")
            return

    async def _settle_morning(self) -> None:
        for _ in range(5):
            try:
                await self.game.ready()
                return
            except ActionError:
                # the game may be paused in its own menu, where we left it
                if await self.game.read("menu.type == 'LetterViewerMenu' or menu.root == 'GameMenu'"):
                    await self.game.close_menu()
                else:
                    return  # the model will see it in the report

    async def report(self) -> str:
        """What the model wakes up to."""
        g = self.game
        overnight = news(g.drain_journal())
        state = await look.state(g)
        parts = [p for p in (self.planner.morning() if self.planner else "", self.ctx.memory.section()) if p]
        if self.ctx.last_night:
            night = {k: v for k, v in self.ctx.last_night.items() if k in ("notes", "chose")}
            if night.get("notes") or night.get("chose"):
                parts.append("# Last night\n" + render(night))
            self.ctx.last_night = None
        if overnight:
            parts.append("# Since last time\n" + overnight)
        parts.append("# Now\n" + render(state) + "\ninventory:\n" + render(await look.items(g), 1) + f"\n{await status(g)}")
        return "\n\n".join(parts)

    async def force_sleep(self) -> None:
        self.show("info", "putting the farmer to bed")
        g = self.game
        try:
            if await g.read("state.menu"):
                try:
                    await g.ready()
                except ActionError:
                    if await g.read("menu.type") not in ("LevelUpMenu", "ShippingMenu", "DialogueBox"):
                        await g.close_menu()
            await g.sleep()
        except ActionError as ex:
            self.show("info", f"couldn't get to bed ({ex}); waiting for the farmer to pass out")
            for _ in range(60):  # the night's screens are night_screens' to go through
                await g.step(6000, {"night": "state.night", "menu": "state.menu"})
                if await g.read("state.night"):
                    break
                if await g.read("state.menu"):
                    await g.auto_close() or await g.press("Escape", after=20)
        self.ctx.finished = True

"""The full-screen view: the day's Timeline (the agent's reasoning, its scripts, and each action's result, in order), the Script
(the running script, its current line marked), the Day (the planner's plan for it, its diary, and the plan for tomorrow), the
Farmer (time, place, energy, health, gold), what the agent is doing now, and an input box to steer it. One tab per day.

Keys: Tab focuses the Timeline, the Script or the Day; ↑/↓, PgUp/PgDn, Home/End or the mouse wheel scroll it (End follows the newest again);
←/→ switch days, Shift+←/→ a week, Ctrl+←/→ the first day and today; type and Enter to queue a message for the agent; q quits
when the agent is done.
"""

from __future__ import annotations

import asyncio
import os
import re
import select
import sys
import termios
import time
import threading
import tty
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from rich.console import Console, Group
from rich import box
from rich.layout import Layout
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.live import Live
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text

from .display import action_lines, clock, notes_text

KEEP = 2000  # lines of actions kept per day
INDENT = " " * 6  # under the time column: "07:10 "


@dataclass
class Day:
    """What one game day showed."""

    title: str
    lines: list[Text] = field(default_factory=list)  # the transcript
    scripts: list[dict] = field(default_factory=list)  # goal, source, the line running
    status: dict = field(default_factory=dict)
    report: str = ""
    running: str | None = None  # the action under way
    plan: str = ""  # the planner's plan for this day, from the morning report
    diary: str = ""
    tomorrow: str = ""  # the planner's plan for the next day, written this night
    usage: dict | None = None  # the agent's usage once the day is over


class TUI:
    def __init__(self, console: Console, header: str = ""):
        self.console, self.header = console, header
        self.days: list[Day] = [Day("starting")]
        self.viewing: int | None = None  # None follows the live day
        self.scroll = 0  # Timeline rows scrolled back from the newest; 0 follows it
        self.plan_top: int | None = None  # the Plan's first line shown; None follows the running line
        self.day_top = 0  # the Day's rows scrolled down from its start
        self._body_rows = 0  # the height of the panes, as last drawn (to tell which pane the wheel is over)
        self.focus = "timeline"
        self.typed = ""
        self.notice = ""
        self.on_steer: Callable[[str], None] = lambda text: None
        self.queued: Callable[[], list[tuple[float, str, str]]] = lambda: []  # messages waiting for the agent: (when, who, text)
        self._arrived: dict[float, str] = {}  # the game time each queued message was first seen
        self.waiting: Callable[[], list[str]] = lambda: []  # goals of the scripts in slots 2 and 3
        self.line: Callable[[], int | None] = lambda: None  # the running script's line, live
        self._live: Live | None = None
        self._keys: threading.Thread | None = None
        self._saved: Any = None
        self._stop = threading.Event()
        self._quit: asyncio.Event | None = None
        self.thinking_since: float | None = None  # the agent is waiting on the model
        self.script_live = False  # a script is running
        self.action_since = 0.0
        self.paused = False  # the player has control (F8)
        self._woke: list[str] = []  # why the agent was woken, for its next turn's heading
        self._turn = False  # a agent turn is going on (it may think several times, between tools)
        self.researching: tuple[str, float] | None = None  # the web question under way, and since when
        self.usage: Callable[[], Any] = lambda: None  # the agent's usage, for the header
        self.model = ""
        self.help = False

    # --- the same interface as Display -----------------------------------------------------------------------

    def show(self, kind: str, text: str, data: dict | None = None, ok: bool = True) -> None:
        data, day = data or {}, self.days[-1]
        at = clock(day.status.get("clock")).strip() or "     "

        def entry(body: Text) -> None:  # a line with the game time in front
            day.lines.append(Text(f"{at} ", "grey50") + body)

        def under(body: Text) -> None:  # a line under the one above, in line with its text
            day.lines.append(Text(INDENT) + body)

        def started(goal: str | None, source: str) -> None:  # a script starts in slot 1: said once, by whichever step comes first
            if not day.scripts or day.scripts[-1]["source"] != source or day.scripts[-1].get("line") is not None:
                day.scripts.append({"goal": goal or "a script", "source": source, "line": None})
                entry(Text(f"plan: {goal or ''}", "yellow"))

        if data.get("usage"):
            day.usage = data["usage"]
        if kind == "day":
            if day.title in ("starting", text):  # the same day again: a restart resumed it
                day.title = text
            else:
                self.days.append(Day(text))
            self._turn, self._woke = False, []  # a new day: nothing from the last one woke this one
            self.scroll = 0
        elif kind == "report":
            day.report = text
            if found := re.search(r"^# Today's plan.*\n", text, re.M):  # the planner's, or the starter before its first night
                day.plan = re.split(r"\n# ", text[found.end():].strip(), maxsplit=1)[0].strip()
        elif kind == "status":
            day.status.update(data.get("status") or {})
        elif kind == "agent":
            if text == "thinking" and not self._turn:  # a agent turn starts (not its next step after a tool): a blank line, then what woke it
                self._turn = True
                woke = ", ".join(dict.fromkeys(self._woke)) or ("the day began" if not day.scripts else "the agent went on")
                if day.lines:
                    day.lines.append(Text(""))
                entry(Text(f"woke: {woke}", "grey62"))
                self._woke = []
            if text in ("waiting", "paused"):  # the turn is over: the next thinking is a new one
                self._turn = False
            self.thinking_since = time.monotonic() if text == "thinking" else None
            self.researching = (data.get("question", ""), time.monotonic()) if text == "researching" else None
            self.paused = text == "paused"
            if text in ("paused", "resumed"):
                entry(Text("you took control; the agent is paused" if text == "paused" else "control given back; the agent goes on", "cyan"))
        elif kind == "script":  # the runner says when a script's process starts and ends
            self.script_live = text == "started"
            if text == "started" and data.get("source"):
                started(data.get("goal"), data["source"])
            if text == "ended":
                day.running = None
        elif kind == "wake":
            self._woke.append(text.replace(" (it's still running)", "").replace("the script sent messages", "the script printed"))
        elif kind == "call":
            day.running = text.split(" ", 1)[-1]
            self.action_since = time.monotonic()
            if day.scripts and data.get("line"):
                day.scripts[-1]["line"] = data["line"]
        elif kind == "result":
            day.running = None
            if data.get("status"):
                day.status.update(data["status"])
            if not data:
                return entry(Text(text[:300], "default" if ok else "red"))
            first, *rest = action_lines(data, ok)
            day.lines.append(first)  # it starts with its own time
            for line in rest:  # what was said or shown meanwhile, e.g. "Abigail: Oh, hi."
                under(Text(re.sub(r"^\s*(dialogue|chat): ", "", line.plain.strip()), "grey70" if "dialogue" in line.plain[:12] else "grey50"))
        elif kind == "plan" and not data.get("script") and ok and text in ("waiting", "nothing is running; the farmer keeps busy nearby"):
            pass  # waiting is what the activity line shows
        elif kind == "plan" and data.get("script"):  # the agent's run: shown when it starts (the runner's step), or here if queued or refused
            if not ok:
                entry(Text(f"plan refused: {data.get('goal') or ''}", "red"))
                under(Text(text[:300], "red"))
            elif data.get("queued"):
                entry(Text(f"queued: {data.get('goal') or ''}", "grey62"))
            else:  # it started now (a day recorded before the runner said so has only this)
                started(data.get("goal"), data["script"])
        elif kind == "log":
            printed = text.removeprefix("printed: ").replace("\n", " ")
            under(Text("\"" + (printed[:140] + "…" if len(printed) > 140 else printed) + "\"", "cyan"))
        elif kind == "judge":
            under(Text(text, "grey50"))
        elif kind == "safety":
            entry(Text(text.removeprefix("SAFETY: "), "yellow"))
        elif kind == "busy":
            entry(Text(text, "grey50"))
        elif kind == "think":
            pass  # the model's reasoning stays in the record; the timeline shows what it says
        elif kind == "say":
            day.lines.append(Text(re.sub(r"\n\s*\n+", "\n", text.strip()), "bright_white"))  # flush left, in full, no blank lines
        elif kind == "docs":
            entry(Text(text, "grey50"))
        elif kind == "web":
            entry(Text(f"web: {data.get('question', '')}", "blue"))
            under(Text(shorten(text, 4), "grey70" if ok else "red"))
        elif kind == "query":
            entry(Text("query: " + (data.get("script") or "").strip().split("\n")[0][:80], "blue"))
            for line in text.splitlines()[:6]:
                under(Text(line[:200], "grey70" if ok else "red"))
        elif kind == "notes":
            if text.startswith("diary"):
                day.diary = text.split(":", 1)[-1].strip()
            elif text.startswith("planner, tomorrow:"):
                day.tomorrow = text.split(":", 1)[-1].strip()
            else:
                entry(Text(notes_text(text, data)[:300], "magenta" if ok else "red"))
        else:
            entry(Text(text[:300], "red" if not ok or kind == "error" else "green"))
        day.lines = day.lines[-KEEP:]
        self.refresh()

    def load(self, days: list[list[dict]]) -> None:
        """Replay saved days (from days/*.jsonl), so past days can be looked through after a restart."""
        for steps in days:
            for s in steps:
                if not isinstance(s, dict) or not isinstance(s.get("kind"), str):
                    continue
                try:
                    self.show(s["kind"], str(s.get("text", "")), s.get("data") if isinstance(s.get("data"), dict) else {}, bool(s.get("ok", True)))
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue  # a step this version can't draw
        for day in self.days:
            day.running = None
        self.thinking_since, self.script_live = None, False

    # --- running ---------------------------------------------------------------------------------------------

    def start(self) -> None:
        self._live = Live(console=self.console, screen=True, auto_refresh=True, refresh_per_second=4, transient=False, get_renderable=self.render)
        self._live.start()
        if sys.stdin.isatty():
            fd = sys.stdin.fileno()
            self._saved = termios.tcgetattr(fd)
            tty.setcbreak(fd)
            sys.stdout.write(MOUSE_ON)
            sys.stdout.flush()
            self._keys = threading.Thread(target=self._read_keys, args=(asyncio.get_running_loop(),), daemon=True, name="keys")
            self._keys.start()

    async def finished(self, notice: str) -> None:
        """The agent is done: keep the view up until q is pressed."""
        self.notice, self._quit = notice, asyncio.Event()
        self.refresh()
        if self._keys:
            await self._quit.wait()

    def stop(self) -> None:
        self._stop.set()
        if self._saved is not None:
            sys.stdout.write(MOUSE_OFF)
            sys.stdout.flush()
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._saved)
            self._saved = None
        if self._live:
            self._live.stop()
            self._live = None

    async def watch(self, read: Callable[[], Awaitable[dict]]) -> None:
        """Keep the status current while the agent plays."""
        while not self._stop.is_set():
            try:
                self.days[-1].status.update(await read())
            except Exception:  # the game may be between states; try again shortly
                pass
            self.refresh()
            await asyncio.sleep(1)

    def refresh(self) -> None:
        if self._live:
            self._live.refresh()

    # --- drawing ---------------------------------------------------------------------------------------------

    def render(self) -> Layout:
        index = len(self.days) - 1 if self.viewing is None else self.viewing
        day, live = self.days[index], index == len(self.days) - 1
        root = Layout()
        queue = self._queue() if live else None
        shown = min(len(self.queued()), 5) + (1 if len(self.queued()) > 5 else 0)
        self._body_rows = self.console.size.height - 6 - (shown + 2 if queue is not None else 0)
        root.split_column(Layout(self._header(index), size=1), Layout(name="body"), Layout(queue or Text(""), size=shown + 2, visible=queue is not None),
                          Layout(self._activity(day, live), size=1), Layout(self._input(live), size=3), Layout(self._hint(), size=1))
        if self.help:
            root["body"].update(self._help())
            return root
        root["body"].split_row(Layout(self._timeline(day), name="timeline", ratio=3), Layout(name="side", ratio=2, minimum_size=40))
        root["side"].split_column(Layout(self._plan(day), name="plan"), Layout(self._day(day)), Layout(self._farmer(day, live), size=11))
        return root

    def _panel(self, body: Any, title: str, name: str | None = None, subtitle: str | None = None) -> Panel:
        focused = name is not None and self.focus == name
        return Panel(body, title=f"[bold]{title}[/]" if focused else title, title_align="left", subtitle=subtitle, subtitle_align="right",
                     box=box.ROUNDED, border_style="bright_blue" if focused else "grey35", padding=(0, 1))

    def _header(self, index: int) -> Table:
        cost = self._cost(None if index == len(self.days) - 1 else self.days[index].usage or {})
        labels = [f" {d.title.split(',')[0]}{' ●' if i == len(self.days) - 1 else ''} " for i, d in enumerate(self.days)]
        first, last = tab_window([len(l) + 1 for l in labels], index, self.console.size.width - len(cost.plain) - 16)
        tabs = Text(f"‹ {first} " if first else "", "grey50")
        for i in range(first, last):
            tabs.append(labels[i], "bold black on bright_blue" if i == index else "grey62").append(" ")
        if last < len(labels):
            tabs.append(f"{len(labels) - last} ›", "grey50")
        grid = Table.grid(expand=True)
        grid.add_column(no_wrap=True)
        grid.add_column(justify="right", no_wrap=True)
        grid.add_row(Text(" dew ", "bold bright_white") + tabs, cost)
        return grid

    def _cost(self, past: dict | None = None) -> Text:
        """What the agent used on the day shown: turns, tokens (and how much was cached), web lookups. Today's is live."""
        u = (past or None) if past is not None else vars(self.usage()) if self.usage() is not None else None
        if u is None:
            return Text("? help ", "grey42")
        tokens = u["input"] + u["cached"]
        hit = u["cached"] / max(1, tokens)
        return Text(f"{self.model} · {u['turns']} turns · {tokens / 1000:.0f}k tok ({hit:.0%} cached)" + (f" · {u['web']} web" if u["web"] else "") + " · ? help ", "grey50")

    def _timeline(self, day: Day) -> Panel:
        view = Rows(day.lines, self.scroll, lambda top: setattr(self, "_timeline_max", top))
        return self._panel(view, "Timeline", "timeline", "scrolled back · End follows" if self.scroll else None)

    def _plan(self, day: Day) -> Panel:
        if not day.scripts:
            return self._panel(Text("no script yet", "grey50"), "Script", "plan")
        script = day.scripts[-1]
        running = self.script_live and day is self.days[-1]
        at = (self.line() if running else None) or script.get("line")  # the runner's line: it moves with every SDK call, facts too
        script["line"] = at  # kept, so an ended script still shows where it stopped
        total = len(script["source"].strip("\n").split("\n"))
        where = f"script {len(day.scripts)} · " + (f"line {at} of {total}" if running and at else f"ended at line {at}" if at else "ended" if not running else "starting")
        waiting = self.waiting()
        after = [f"{'next' if i == 0 else 'then'}: {g}" for i, g in enumerate(waiting)] or (["next: nothing queued"] if day is self.days[-1] else [])
        body = Code(script["goal"], script["source"], at, self.plan_top, self._plan_seen, after)
        return self._panel(body, "Script", "plan", where)

    def _day(self, day: Day) -> Panel:
        """The planner's side of the day: its plan for it and its diary of it; a past day's diary first. The latest day also
        shows the plan for tomorrow, once the night has written it (an earlier day's is the next day's plan)."""
        latest = day is self.days[-1]
        sections = [("plan", day.plan), ("diary", day.diary), ("tomorrow", day.tomorrow)] if latest else [("diary", day.diary), ("plan", day.plan)]
        body = Text()
        for heading, text in sections:
            if text:
                body.append(f"{heading}\n" if not body else f"\n\n{heading}\n", "bold grey62").append(text, "grey85" if heading == "plan" else "grey70")
        if not body:
            return self._panel(Text("no plan from the planner for this day", "grey50"), "Day", "day")
        more = "↓ more" if getattr(self, "_day_max", 0) > self.day_top else None
        return self._panel(Page(body, self.day_top, lambda top: setattr(self, "_day_max", top)), "Day", "day", more)

    def _help(self) -> Panel:
        keys = Table.grid(padding=(0, 3))
        keys.add_column(style="bold bright_white", no_wrap=True)
        keys.add_column(style="grey70")
        for key, does in (("type, Enter", "queue a message for the agent (it wakes, or reads it after its current thought)"),
                          ("Tab", "switch the pane the keys scroll: Timeline, Script or Day"), ("↑ ↓, PgUp PgDn, wheel", "scroll it"),
                          ("Home / End", "the start / follow the newest again"), ("← →", "earlier and later days"),
                          ("Shift+← →", "a week back or on"), ("Ctrl+← →", "the first day / today"),
                          ("F8, in the game", "take control (the agent pauses); F8 again gives it back"), ("q", "quit, once the agent is done"),
                          ("?", "this help")):
            keys.add_row(key, does)
        return self._panel(keys, "Keys")

    def _plan_seen(self, first: int, last_top: int) -> None:
        self._plan_shown, self._plan_max = first, last_top

    def _farmer(self, day: Day, live: bool) -> Panel:
        s = day.status
        if not s:
            return self._panel(Text("waiting for the game", "grey50"), "Farmer")
        grid = Table.grid(padding=(0, 1), expand=True)
        grid.add_column(style="grey50", no_wrap=True)
        grid.add_column(ratio=1)
        grid.add_column(justify="right", no_wrap=True)
        when = " · ".join(str(v) for v in (s.get("text") or clock(s.get("clock")), s.get("weather")) if v)  # the date is in the day's tab
        grid.add_row("when", Text(when), "")
        if isinstance(s.get("clock"), int):
            gone = max(0, min(1200, minutes_since_6am(s["clock"])))
            late = s["clock"] >= 1800
            left = 1200 - gone
            grid.add_row("day", ProgressBar(total=1200, completed=gone, complete_style="bright_red" if left < 120 else "magenta" if late else "blue", finished_style="red", style="grey23"),
                         Text(f"{left // 60}h{left % 60:02d} left" if late else "", "bright_red" if left < 120 else "grey62"))
        grid.add_row("where", Text(str(s.get("place", "")), "bold"), "")
        for label, value, top, style in (("energy", s.get("energy"), s.get("maxe"), "yellow"), ("health", s.get("hp"), s.get("maxh"), "red")):
            value, top = int(value or 0), int(top or 1)
            low = value < 0.25 * top
            grid.add_row(label, ProgressBar(total=top, completed=value, complete_style="bright_red" if low else style, finished_style=style, style="grey23"),
                         Text(f"{value}/{top}", "bright_red" if low else "default"))
        grid.add_row("gold", Text(f"{s.get('money', '?')}g"), "")
        grid.add_row("pack", Text(f"{s.get('free', '?')} free"), "")
        if s.get("luck"):
            grid.add_row("luck", Text(str(s["luck"])), "")
        return self._panel(grid, "Farmer" if live else "Farmer, as the day ended")

    def _queue(self) -> Panel | None:
        """Messages waiting for the agent, oldest first: what you sent and what the script printed. It reads them all when it next wakes."""
        items = self.queued()
        if not items:
            return None
        rows = []
        for when, who, text in items[-5:]:
            at = self._arrived.setdefault(when, clock(self.days[-1].status.get("clock")).strip() or "     ")
            rows.append(Text(f"{at} ", "grey50") + Text(f"{who}: ", "bold cyan" if who == "you" else "cyan") + Text(text.replace("\n", " ")[:200], "grey70"))
        if len(items) > 5:
            rows.insert(0, Text(f"… and {len(items) - 5} earlier", "grey50"))
        return Panel(Group(*rows), title="Queue", title_align="left", box=box.ROUNDED, border_style="grey35", padding=(0, 1))

    def _activity(self, day: Day, live: bool) -> Text:
        """What the agent is doing this moment."""
        if not live:
            index = self.days.index(day)
            return Text(f" {day.title} · day {index + 1} of {len(self.days)} · → or Ctrl+→ comes back to today", "grey50")
        spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(time.monotonic() * 8) % 10]
        line = Text(" ")
        if self._quit is not None:  # the agent stopped: say so, plainly
            return line.append("✓ " + self.notice, "bold green")
        if self.paused:
            return line.append("⏸ Paused", "bold cyan").append(" · you have control in the game · F8 gives it back", "grey50")
        if self.researching:
            question, since = self.researching
            return line.append(f"{spin} Researching", "bold blue").append(f" · “{question[:80]}” · {elapsed(since)}", "grey50")
        if self.thinking_since is not None:
            line.append(f"{spin} Agent thinking", "bold magenta").append(f" · {elapsed(self.thinking_since)}", "grey50")
            if self.script_live:
                line.append(f" · meanwhile {self._where(day)}", "grey50")
        elif day.running:
            line.append(f"{spin} ", "yellow").append(day.running, "bold yellow").append(f" · {elapsed(self.action_since)} · {self._where(day)}", "grey50")
        elif self.script_live:
            line.append(f"{spin} Script running", "yellow").append(f" · {self._where(day)}", "grey50")
        else:
            line.append("⟳ Idle", "blue").append(" · guarding the farmer until the agent sends a script", "grey50")
        return line

    def _where(self, day: Day) -> str:
        if not day.scripts:
            return ""
        script = day.scripts[-1]
        return f"script {len(day.scripts)}, line {script.get('line') or 1} of {len(script['source'].strip(chr(10)).split(chr(10)))}"

    def _input(self, live: bool) -> Panel:
        prompt = Text("› ", "bold bright_blue") + Text(self.typed, "bright_white") + Text("▏", "grey62")
        if not self.typed:
            prompt.append("steer the agent" if live else "a past day: → comes back to today", "grey50")
        return Panel(prompt, box=box.ROUNDED, border_style="grey50")

    def _hint(self) -> Text:
        if self.notice:
            return Text("  " + self.notice, "green")
        return Text("  Enter sends to the agent · Tab pane · ↑↓ scroll · ←→ days (⇧ a week, Ctrl first/today) · ? help"
                    + (f" · {self.header}" if self.header else ""), "grey42")

    # --- keys ------------------------------------------------------------------------------------------------

    def _read_keys(self, loop: asyncio.AbstractEventLoop) -> None:
        fd = sys.stdin.fileno()
        while not self._stop.is_set():
            if not select.select([fd], [], [], 0.2)[0]:
                continue
            chunk = os.read(fd, 256).decode(errors="ignore")
            for key in KEY.findall(chunk):
                loop.call_soon_threadsafe(self._key, key)

    def _key(self, key: str) -> None:
        last = len(self.days) - 1
        index = last if self.viewing is None else self.viewing
        if wheel := MOUSE.fullmatch(key):
            button, x, y = int(wheel[1]), int(wheel[2]), int(wheel[3])
            if button in (64, 65):  # rows count from 1, the header's; the side is the Script over the Day over the Farmer (11 rows)
                self.focus = "timeline" if x < self.console.size.width * 0.6 else "plan" if y - 2 < (self._body_rows - 11) // 2 else "day"
                self._scroll(3 if button == 64 else -3)
        elif key in DAY_KEYS:
            to = max(0, min(last, index + DAY_KEYS[key]))
            self.viewing, self.scroll, self.plan_top, self.day_top = None if to == last else to, 0, None, 0
        elif key == "\x1b[A":
            self._scroll(1)
        elif key == "\x1b[B":
            self._scroll(-1)
        elif key == "\x1b[5~":
            self._scroll(10)
        elif key == "\x1b[6~":
            self._scroll(-10)
        elif key in ("\x1b[H", "\x1b[1~"):  # Home: the oldest
            self._scroll(10**6)
        elif key in ("\x1b[F", "\x1b[4~"):  # End: follow the newest again
            self._scroll(-10**6)
        elif key == "?" and not self.typed:
            self.help = not self.help
        elif self.help and key == "\x1b":
            self.help = False
        elif key == "\t":
            self.focus = {"timeline": "plan", "plan": "day"}.get(self.focus, "timeline")
        elif key.startswith("\x1b"):
            pass
        elif self._quit is not None and key in ("q", "\r", "\n") and not self.typed:
            self._quit.set()
        elif key in ("\r", "\n"):
            text, self.typed = self.typed.strip(), ""
            if text:
                self.on_steer(f"PLAYER: {text}")
                self.notice = "queued for the agent; it reads it now, or right after its current thought"
        elif key in ("\x7f", "\b"):
            self.typed = self.typed[:-1]
        elif key.isprintable():
            self.typed += key
            self.notice = ""
        self.refresh()

    def _scroll(self, rows: int) -> None:
        """Positive scrolls back (up), negative forward."""
        if self.focus == "timeline":
            self.scroll = max(0, min(self.scroll + rows, getattr(self, "_timeline_max", 0)))
        elif self.focus == "day":
            self.day_top = max(0, min(self.day_top - rows, getattr(self, "_day_max", 0)))
        else:
            top = self.plan_top if self.plan_top is not None else getattr(self, "_plan_shown", 1)
            self.plan_top = None if rows <= -10**6 else max(1, min(top - rows, max(1, getattr(self, "_plan_max", 1))))
            if rows >= 10**6:
                self.plan_top = 1


KEY = re.compile(r"\x1b\[<\d+;\d+;\d+[mM]|\x1b\[[\d;]*[~A-Za-z]|\x1bO[A-Za-z]|\x1b|[\s\S]")
# ←/→ a day, Shift a week, Ctrl to the first day or today
DAY_KEYS = {"\x1b[D": -1, "\x1b[C": 1, "\x1b[1;2D": -7, "\x1b[1;2C": 7, "\x1b[1;5D": -10**6, "\x1b[1;5C": 10**6}
MOUSE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)[mM]")
MOUSE_ON, MOUSE_OFF = "\x1b[?1000h\x1b[?1006h", "\x1b[?1000l\x1b[?1006l"  # wheel events, in the SGR encoding


class Rows:
    """Lines wrapped to the pane's width and cut to its height, so scrolling moves by screen rows."""

    def __init__(self, lines: list[Text], back: int, report: Callable[[int], None]):
        self.lines, self.back, self.report = lines, back, report

    def __rich_console__(self, console: Console, options: Any):
        width, height = options.max_width, options.height or 20
        rows: list[Text] = []
        for line in self.lines[-600:]:
            rows.extend(hang(console, line, width))
        self.report(max(0, len(rows) - height))
        end = len(rows) - min(self.back, max(0, len(rows) - height))
        shown = rows[max(0, end - height):end]
        yield from (Text("\n").join(shown) if shown else Text("nothing yet", "grey50"),)


class Page:
    """Text wrapped to the pane's width and shown from row top, so scrolling moves by screen rows."""

    def __init__(self, text: Text, top: int, report: Callable[[int], None]):
        self.text, self.top, self.report = text, top, report

    def __rich_console__(self, console: Console, options: Any):
        height = options.height or 20
        rows = list(self.text.wrap(console, options.max_width))
        self.report(max(0, len(rows) - height))
        top = min(self.top, max(0, len(rows) - height))
        yield Text("\n").join(rows[top:top + height])


class Code:
    """The running script, scrolled to its current line unless the reader scrolled it."""

    def __init__(self, goal: str, source: str, line: int | None, top: int | None, report: Callable[[int, int], None], after: list[str] = ()):
        self.goal, self.source, self.line, self.top, self.report, self.after = goal, source.strip("\n"), line, top, report, list(after)

    def __rich_console__(self, console: Console, options: Any):
        # drawn here rather than in a Group, which wouldn't pass the pane's height on
        goal = Text(self.goal, "yellow").wrap(console, options.max_width)
        yield from goal
        lines = self.source.split("\n")
        after = [line for text in self.after for line in Text(text, "grey62").wrap(console, options.max_width)]
        room = max(3, (options.height or 12) - len(goal) - len(after))
        first = self.top or max(1, min((self.line or 1) - room // 3, len(lines) - room + 1))
        self.report(first, max(1, len(lines) - room + 1))
        yield Syntax(self.source, "python", line_numbers=True, theme="ansi_dark", background_color="default", word_wrap=False,
                     line_range=(first, first + room - 1), highlight_lines={self.line} if self.line else set())
        yield from after


def hang(console: Console, line: Text, width: int) -> list[Text]:
    """Wrap a line so its continuation rows start under its text, past the time column."""
    plain = line.plain
    indent = 6 if re.match(r"\d\d:\d\d |      ", plain) else 0  # continue in line with the text, after the time column
    rows = list(line.wrap(console, max(10, width - indent), overflow="fold"))
    return rows[:1] + [Text(" " * indent) + r for r in rows[1:]]


def tab_window(widths: list[int], selected: int, room: int) -> tuple[int, int]:
    """The tabs [first, last) to show: the selected one, and as many around it as fit in room, the later ones first."""
    first, last, used = selected, selected + 1, widths[selected]
    while True:
        grew = False
        for side in ("after", "before"):
            if side == "after" and last < len(widths) and used + widths[last] <= room:
                used, last, grew = used + widths[last], last + 1, True
            elif side == "before" and first > 0 and used + widths[first - 1] <= room:
                first, used, grew = first - 1, used + widths[first - 1], True
        if not grew:
            return first, last


def minutes_since_6am(clock: int) -> int:
    h, m = divmod(clock, 100)
    return (h - 6) * 60 + m


def elapsed(since: float) -> str:
    s = int(time.monotonic() - since)
    return f"{s // 60}:{s % 60:02d}" if s >= 60 else f"{s}s"


def shorten(text: str, lines: int) -> str:
    kept = [l.strip() for l in text.split("\n") if l.strip()]
    short = " ".join(kept[:lines])
    return short[:400] + (" …" if len(kept) > lines or len(short) > 400 else "")

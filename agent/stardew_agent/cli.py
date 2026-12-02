"""Command line. `stardew play` lets the agent play, with the settings in stardew.toml; `stardew saves` lists saves."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import threading
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.text import Text

from . import api, combat, dataset as ds, look, vision
from .agent import Agent
from .decide import Decider
from .director import Director
from .display import Display
from .planner import Planner
from .tui import TUI
from .web import Research
from .driver import BridgeError, Disconnected, Driver, find_session
from .game import ActionError, Game
from .look import status
from .script import Context
from .settings import Settings, load
from .storage import SaveData, data_root

ROOT = Path(__file__).resolve().parents[2]
PROMPT = (Path(__file__).parent / "prompts" / "agent.md").read_text().replace("{sdk}", api.reference())

console = Console(highlight=False)
MAP_STYLES = {"@": "bold black on yellow", "~": "blue", "T": "green", "t": "green", '"': "green", "B": "green", "w": "green4", "c": "yellow", "v": "bright_green", "R": "bold bright_green",
              "x": "red", "h": "dark_goldenrod", "M": "bold red", "N": "bold cyan", "A": "cyan", "D": "bold yellow", ">": "bold yellow", "L": "bold yellow", "$": "magenta", "O": "magenta",
              "f": "bright_magenta", "!": "bright_white", "%": "grey50", "#": "grey35", "o": "grey62", "/": "dark_goldenrod", "S": "grey62", "F": "grey50", "*": "bright_white", "i": "bold orange1"}


display = Display(console)
show = display.show


async def draw_map(game: Game) -> None:
    """The map the agent would get from here.map(), in colour."""
    if not await game.read("state.world"):
        return
    result = await look.tile_map(game, max(5, min((console.width - 8) // 2, 9)))
    text = Text()
    for line in result["map"].split("\n")[2:]:  # without the rulers
        text.append(line[:5], "grey50")
        for char in line[5:]:
            text.append(char, MAP_STYLES.get(char, ""))
        text.append("\n")
    text.rstrip()
    console.print(text)


LIVE = {**look.STATUS, "text": "time.text", "weekday": "time.weekday", "season": "time.season", "day": "time.day", "weather": "time.weather", "luck": "player.DailyLuck"}


async def live_status(game: Game) -> dict:
    """What the status panel shows."""
    s = await game.read(LIVE)
    return {**s, "date": f"{s['weekday']} {s['season']} {s['day']}", "luck": look.luck_text(s["luck"])}


def listen(agent: Agent) -> None:
    """Pass typed lines to the agent's queue. A daemon thread, so a pending read never keeps the program open."""
    loop = asyncio.get_running_loop()

    def read() -> None:
        for line in sys.stdin:
            if text := line.strip():
                loop.call_soon_threadsafe(agent.steer, f"PLAYER: {text}")
                loop.call_soon_threadsafe(show, "info", "(queued for the agent)")

    threading.Thread(target=read, daemon=True, name="stdin").start()


async def connect(speed: int = 1) -> Game:
    port, token = find_session()
    driver = Driver(port, token)
    await driver.connect(speed=speed)
    game = Game(driver)
    await game.setup()
    return game


async def leave(game: Game) -> None:
    """Disconnect, leaving the game paused in its menu so time doesn't run on."""
    try:
        await game.pause()
    except BridgeError:
        pass
    await game.d.close()


async def play(s: Settings) -> None:
    key = os.environ.get("RESPAN_API_KEY")
    if not key:
        sys.exit("RESPAN_API_KEY isn't set; put it in .env")
    game = await connect(s.speed)
    dataset = ds.from_env(ROOT, s.version, s.prices, s.parent, s.note)
    try:
        if not await game.read("state.world"):
            if s.join:
                await game.join(s.join, s.farmhand)
            elif s.new:
                await game.new_game(s.new, s.new, "tokens")
            elif s.save:
                await game.load_save(s.save)
            else:
                sys.exit("no save is loaded: load one in the game, or set save = \"FOLDER\", new = \"NAME\" or join = \"IP or invite code\" in stardew.toml")
        folder = f"{await game.read('game.player.farmName')}_{await game.read('game.uniqueIDForThisGame')}"
        if not await game.read("game.IsMasterGame"):  # a farmhand: the farm is the host's, so its data is kept apart by name
            folder += f"_{await game.read('player.name')}"
        ctx = Context(game, while_idle=lambda stop: combat.keep_busy(game, stop), decide=Decider(key))
        agent = Agent(ctx, api_key=key, model=s.model, system=PROMPT)
        agent.effort, agent.dataset = s.effort, dataset
        agent.runner.keep_queue = s.keep_queue
        agent.idle_wait_refusals, agent.queue_first = s.idle_wait_refusals, s.queue_first
        if dataset:
            dataset.meter(agent.client)  # the day's spend: the agent's calls, and the planner's and web helper's, which share its client
        if (tinyfish := os.environ.get("TINYFISH_API_KEY")) and s.web:
            agent.research = Research(agent.client, s.web_model, tinyfish)
        save = SaveData(data_root(s.data), folder)
        said = save.prepare()
        vision.save_to = save.screenshots
        tui = TUI(console, header="F8 takes control") if sys.stdout.isatty() and sys.stdin.isatty() and not s.plain else None
        planner = Planner(agent.client, s.planner_model or s.model, save.planner_file, research=agent.research, effort=s.planner_effort)
        director = Director(game, agent, ctx, save=save, planner=planner, show=tui.show if tui else show, dataset=dataset)
        said += [f"logging to the dataset as version {dataset.version}"] if dataset else []
        if tui:
            await play_in_panels(s, game, agent, director, tui, said)
            return
        display.verbose = s.verbose
        if s.map:
            async def arrived() -> None:  # a map of each new place, not after every action
                if display.moved:
                    display.moved = False
                    await draw_map(game)
            director.after_result = arrived
        if sys.stdin.isatty():
            listen(agent)
        for line in [*said, f"{s.model} via Respan · save {folder} · {f"{s.days} day(s)" if s.days else "until you quit"} · data in {save.dir}",
                     "type a message and Enter to queue it for the agent · F8 in the game takes control"]:
            director.show("info", line)
        await director.play(s.days, s.budget)
        show("info", await status(game))
    finally:
        await leave(game)
        if dataset:
            await dataset.close()
            if dataset.failed:
                console.print(f"[red]dataset: {dataset.failed} upload(s) failed; the last: {dataset.last_error[:300]}[/]")


async def play_in_panels(s: Settings, game: Game, agent: Agent, director: Director, tui: TUI, said: list[str]) -> None:
    """The full-screen view, with a tab per day; the save's last 7 days are loaded, so they can be looked through."""
    console.print(f"[grey50]{s.model} · {director.save.folder} · F8 in the game takes control[/]")
    tui.on_steer, tui.queued, tui.usage, tui.model = agent.steer, agent.queued, lambda: agent.usage, s.model
    tui.waiting = lambda: [goal for _, goal in agent.runner.waiting]
    tui.line = lambda: agent.runner.script.line if agent.runner.script else None
    tui.load(director.save.load_days(7))
    for line in said:
        director.show("info", line)
    tui.start()
    watch = asyncio.create_task(tui.watch(lambda: live_status(game)))
    try:
        await director.play(s.days, s.budget)
        played = len([d for d in tui.days if d.title != "starting"])
        await tui.finished(f"Done: played {played} day{'s' if played != 1 else ''}. Look back with ←/→, then press q to quit.")
    finally:
        watch.cancel()
        tui.stop()
    console.print(f"usage: {agent.usage}")


async def saves() -> None:
    game = await connect()
    for s in await game.read("saves"):
        console.print(f"[bold]{s['folder']}[/]  {s['name']} of {s['farm']} farm, day {s['day']} of season {s['season']}, year {s['year']}, {s['money']}g")
    await game.d.close()


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(prog="stardew", description="play: let the agent play, with the settings in stardew.toml at the repo root; saves: list the saves")
    parser.add_argument("command", choices=["play", "saves"])
    command = parser.parse_args().command
    try:
        asyncio.run(play(load(Path(os.environ.get("STARDEW_SETTINGS") or ROOT / "stardew.toml"))) if command == "play" else saves())
    except (Disconnected, ActionError) as ex:
        sys.exit(f"stardew: {ex}")
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()

"""`stardew play`'s settings, from stardew.toml at the repo root. Every key is optional; dashes and underscores are the same."""

from __future__ import annotations

import dataclasses
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

EFFORTS = ("low", "medium", "high", "off")


@dataclass
class Settings:
    days: int = 0  # stop after this many days; 0 plays until you quit
    save: str | None = None  # load this save (its folder, from `stardew saves`) if none is loaded
    new: str | None = None  # start a new game with this name if none is loaded
    join: str | None = None  # join a multiplayer farm if none is loaded: an IP or host:port ("192.168.1.5", "farm.example.com:24642"), or an invite code (needs the game started from Steam or GOG)
    farmhand: str = "Agent"  # with join: the farmhand to play (taken back if the farm has one by that name, else made in a free cabin)
    model: str = "deepseek-v4.1-flash"  # the agent's model, any gateway model
    effort: str = "low"  # how hard the agent reasons: low, medium, high, off (the model's own default is high, and slow)
    speed: int = 1  # how fast the world runs, single-player only, 1 to 16 (faster makes combat reflexes less reliable)
    planner_model: str | None = None  # the planner's model (default: the agent's)
    planner_effort: str = "high"  # how hard the planner reasons (it runs once a day)
    web: bool = True  # web lookups (they need TINYFISH_API_KEY in .env)
    web_model: str = "hy4-flash"  # the model of the research helper behind the web tool
    data: str | None = None  # where the agent keeps its data (default $STARDEW_DATA, else ./stardew-data)
    plain: bool = False  # a line per action instead of the full-screen view (used anyway when the output isn't a terminal)
    verbose: bool = False  # with plain: full thoughts, reports, results and scripts
    map: bool = True  # with plain: print the map on arriving somewhere
    version: str | None = None  # the agent version the dataset logs (default: the git commit, with -dirty for uncommitted changes)
    parent: str | None = None  # the version this one improves on, for the dataset's version tree (it must have been logged before)
    note: str = ""  # what this version changes, for the dataset
    idle_wait_refusals: int = 3  # times wait() with nothing running (before 9pm) is refused in a row before it's taken; each is a turn
    queue_first: bool = True  # wait() with nothing queued after the running script is refused once per script, asking for the next one
    keep_queue: bool = False  # after a script fails, the next queued script starts anyway while the agent reads why (to compare: by default the queue is cleared)
    budget: float = 0.0  # stop after the day whose model spend brings the run's total over this many USD (0: no limit; needs [prices] and the dataset)
    # [prices], last in the file: the dataset's cost of each model, "model" = [input, cache read, cache write, output] in USD
    # per million tokens (a model not listed costs 0)
    prices: dict[str, list[float]] = field(default_factory=dict)


def load(path: Path) -> Settings:
    """The settings in path (the defaults if there's no such file); a wrong one ends the program, saying what's wrong."""
    def wrong(why: str) -> SystemExit:
        return SystemExit(f"stardew: {path.name}: {why}")
    try:
        values = tomllib.loads(path.read_text()) if path.exists() else {}
    except tomllib.TOMLDecodeError as ex:
        raise wrong(str(ex)) from None
    fields = {f.name: f for f in dataclasses.fields(Settings)}
    given = {}
    for key, value in values.items():
        name = key.replace("-", "_")
        if name not in fields:
            raise wrong(f"unknown setting {key}; the settings are: {', '.join(n.replace('_', '-') for n in fields)}")
        if name == "prices":
            if not isinstance(value, dict) or any(not isinstance(v, list) or len(v) != 4 or not all(isinstance(n, int | float) for n in v) for v in value.values()):
                raise wrong('[prices] gives each model four numbers, USD per million tokens: "model" = [input, cache read, cache write, output]')
        else:
            kind = type(fields[name].default) if fields[name].default is not None else str
            if kind is float and type(value) is int:
                value = float(value)
            if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
                raise wrong(f"{key} is {'true or false' if kind is bool else 'a whole number' if kind is int else 'a number' if kind is float else 'text'}, not {value!r}")
        given[name] = value
    settings = Settings(**given)
    if bad := [k for k in ("effort", "planner_effort") if getattr(settings, k) not in EFFORTS]:
        raise wrong(f"{bad[0].replace('_', '-')} is one of {', '.join(EFFORTS)}")
    if not 1 <= settings.speed <= 16:
        raise wrong("speed is from 1 to 16")
    return settings


"""The farmer acting in the world (a script's plain functions), the farmer's state, the day, tiles and areas, and the mines."""

from __future__ import annotations

from typing import Any

from .. import combat, look, work
from ..game import ActionError
from ..look import luck_text, until_2am
from ..navigation import TILES_PER_MINUTE
from . import base as b
from .base import Api, action, field, judge, setting
from .items import Item
from .people import Person, talk
from .places import Place, place
from .screen import with_menu
from .where import Area, Thing, Tile, tile


FORCE_FROM = 2000  # sleep(force=True) skips the early-night checks only from this clock time (agents force by habit: v25 at 7:10pm)
EVENING_FROM = 1800  # an early sleep() whose clearing stops early still goes to bed from here (v26 asked again at 7:50pm)
EARLY_NIGHT = 2100  # sleep() before this clock time...
SPARE_ENERGY = 0.25  # ...with this share of max energy left refuses, unless forced


class World(Api):
    """What the farmer does in the world: a script calls these as plain functions."""

    live, var = True, ""

    @action
    async def go(self, ctx: Any, target: Any, y: Any = None) -> Any:
        """Walk to a place (its game name, like "SeedShop", case doesn't matter, or a Place), a Person (following them), a tile or area, or the
        nearest of a list of those; it stops beside a tile it can't stand on. go(x, y) is the tile (x, y)."""
        g = ctx.game
        if y is not None:  # go(16, 23): agents wrote the tile as two numbers
            if not (b.whole(target) and b.whole(y)):
                raise TypeError("go takes one target: a place, a person, a tile like (16, 23), an area, or a list; or go(x, y) for a tile")
            target = (target, y)
        if isinstance(target, list) and any(isinstance(t, (str, Place, Person)) for t in target):
            costs = [(await minutes(ctx, t), i) for i, t in enumerate(target)]
            target = target[min(costs)[1]]
        if isinstance(target, str):
            target = await place(ctx, target)
        if isinstance(target, Place):
            return (await g.go(await target._name(ctx))).note
        if isinstance(target, Person):
            return f"beside {(await g.go(b.who(target), beside=True)).person['name']}"
        if isinstance(target, Tile) and target.f.get("place") not in (None, await g.read("location.name")):
            return (await g.go((b.text(target.f["place"], "place"), b.xy(target)[1]))).note
        found = await b.tiles(ctx, target)
        return (await g.go(found[0] if len(found) == 1 else found)).note

    @action
    async def wait(self, ctx: Any, until: Any = None, minutes: Any = None) -> Any:
        """Wait until a clock time like "9:00 am", or for some game minutes."""
        g = ctx.game
        if (until is None) == (minutes is None):
            raise TypeError("wait takes until (a time like '9:00 am') or minutes=30")
        if minutes is not None:
            target = await g.read("time.minutes") + b.number(minutes, "minutes", 10, 600)
        else:
            clock = b.until(until)
            target = clock // 100 * 60 + clock % 100
        await g.ready()
        for _ in range(400 if g.until_hook else 40):
            await g.checkpoint()  # a `with until(...)` block may end the wait early
            result = await g.step(600 if g.until_hook else 6000, {"time": f"time.minutes >= {target}", "menu": "state.menu", "scene": "state.cutscene", "night": "state.night"})
            if result["fired"] == "time":
                return None
            if result["fired"]:
                await g.ready()
        return None

    @action
    async def sleep(self, ctx: Any, force: Any = False) -> Any:
        """Go home to bed: the day ends. Before 9pm with energy to spare (or food to eat), it first clears the farm until 9pm or until
        tired, then goes; force=True (from 8pm) goes at once."""
        if ctx.today and await ctx.game.read("time.total") != ctx.today:  # an earlier sleep() went to bed and the night passed
            ctx.finished = True
            return {"went_to_bed": "earlier: the night has passed"}
        clock = await ctx.game.read("time.clock")
        if force and clock < FORCE_FROM:  # v18 forced bed at 4:40pm and 7:10pm, v21 at 6:30pm: force is for the evening only
            force = False
        evening = None
        if not force:
            s = await ctx.game.read({"clock": "time.clock", "energy": "player.energy", "max": "player.max_energy"})
            keep = SPARE_ENERGY * s["max"]
            if s["clock"] < EARLY_NIGHT and (s["energy"] >= keep or await work.spare_food(ctx.game)):
                # too early with energy (or food) left: the evening's clearing first, then bed; refusing cost a turn each time
                evening = await work.evening(ctx.game, EARLY_NIGHT, keep)
                now = await ctx.game.read({"clock": "time.clock", "energy": "player.energy", "text": "time.text"})
                if now["clock"] < EVENING_FROM and (now["energy"] >= keep or await work.spare_food(ctx.game)):  # after 6pm, bed anyway
                    # the clearing stopped early (the farm's pace, nothing left, a full backpack) with the day still to use: not bed yet
                    got = ", ".join(f"{k} {n}" for k, n in (evening.get("got") or {}).items()) or "nothing"
                    raise ActionError(f"not sleeping yet: cleared {evening.get('cleared', 0)} on the farm before bed (got {got}), but it's "
                                      f"{now['text']} with {int(now['energy'])} energy: the day isn't over. Plan the rest: fish, forage, "
                                      "the mines, greet, cc.give(); sleep(force=True) from 6pm if you mean it")
            elif s["clock"] < EVENING_FROM and s["energy"] > 0:
                # tired with no food, but low energy only stops tool work: v28 went to bed at 2:10pm with 40 energy and 400g
                money = await ctx.game.read("player.money")
                raise ActionError(f"not sleeping yet: it's {await ctx.game.read('time.text')} and energy is low ({int(s['energy'])}), but that only "
                                  f"stops tool work. With {money}g, buy food and eat it (Pierre's, the Saloon), or do what costs no energy: "
                                  "forage, cc.give(), sell, greet people. Bed from 6pm")
        result = await ctx.game.sleep()
        ctx.finished = True
        return {"evening": evening, **result} if evening else result

    @action
    async def soak(self, ctx: Any, until: Any = None) -> Any:
        """Soak in the spa's pool until energy is full, or until a clock time."""
        return await ctx.game.soak(None if until is None else b.until(until))

    @action
    async def gather(self, ctx: Any, what: Any, where: Any = None, tool: Any = None) -> Any:
        """Harvest, forage, chop, break, cut or dig every target: a kind ("rocks"), a list of kinds, or tiles; only within the area
        where spans, if given. Drops are picked up as it goes; to stop at an amount or a time, put it in `with until(...)`."""
        names = [what] if isinstance(what, str) else what
        if isinstance(names, (list, tuple)) and names and all(isinstance(n, str) for n in names):
            kinds = [work.kind_of(n, work.KINDS) for n in names]
            if unknown := [n for n, k in zip(names, kinds) if k is None]:
                # an item's name, like "Leek": the forage of that name here
                found = [(r["x"], r["y"]) for n in unknown if n[:1].isupper() for r in await look.find_rows(ctx.game, "forage", n)]
                if not found:
                    raise TypeError(f"gather takes kinds from {', '.join(work.KINDS)}, or a forage's name; not {', '.join(map(repr, unknown))} "
                                    "(none of that forage is here)")
                if len(unknown) < len(names):
                    raise TypeError("gather takes kinds or forage names, not both at once")
                targets: Any = found
            else:
                targets = work.kinds(kinds)
        else:
            targets = await b.tiles(ctx, what)
        box = None
        if where is not None:
            spots = await b.tiles(ctx, where)
            box = [min(x for x, _ in spots), min(y for _, y in spots), max(x for x, _ in spots), max(y for _, y in spots)]
        return await work.gather(ctx.game, targets, box, None if tool is None else b.text(tool, "tool"))

    @action
    async def water(self, ctx: Any, where: Any = None) -> Any:
        """Water the thirsty crops here, or only those in where; refills the can on the way."""
        return await work.water(ctx.game, None if where is None else set(await b.tiles(ctx, where)))

    @action
    async def till(self, ctx: Any, where: Any) -> Any:
        """Hoe the bare ground in where."""
        return await work.till(ctx.game, set(await b.tiles(ctx, where)))

    @action
    async def plant(self, ctx: Any, item: Any, where: Any) -> Any:
        """Plant seeds (or spread fertilizer) on the tilled, empty soil in where."""
        return await work.plant(ctx.game, b.item(item), set(await b.tiles(ctx, where)))

    @action
    async def place(self, ctx: Any, item: Any, where: Any) -> Any:
        """Put down a placeable item (a chest, a machine, a path...) on each of these tiles."""
        return await ctx.game.place(b.item(item), await b.tiles(ctx, where))

    @action
    async def fish(self, ctx: Any, casts: Any = 3, at: Any = None) -> Any:
        """Cast this many times from the nearest good spot, or at one water tile."""
        tile = None
        if at is not None:
            spots = await b.tiles(ctx, at)
            if len(spots) != 1:
                raise TypeError("fish's at is one water tile")
            tile = spots[0]
        return await work.fish(ctx.game, b.number(casts, "casts", 1, 20), tile)

    @action
    async def fight(self, ctx: Any) -> Any:
        """Clear the monsters nearby, then pick up their loot."""
        return await work.fight(ctx.game)

    @action
    async def pet(self, ctx: Any) -> Any:
        """Pet every animal here that hasn't been petted today."""
        return await work.pet(ctx.game)

    @action
    async def talk(self, ctx: Any, who: Any, gift: Any = None) -> Any:
        """Talk to someone (following them), or to each of a list or set of people, nearest first; gift is an item for all, or {who: item}."""
        return await talk(ctx, who, gift)

    @action
    async def answer(self, ctx: Any, choice: Any) -> Any:
        """Answer the open question (or choose a profession) by number, or by a description of the choice."""
        g = ctx.game
        if not b.whole(choice):
            raise TypeError(f"answer takes the choice's number or a description of it, not {choice!r}")
        if await g.read("menu.type") == "LevelUpMenu":
            result = await g.choose_profession(choice)
            ctx.finished = "woke_up" in result
            ctx.last_night = {**result, "chose": f"option {choice}"}
            return result
        await g.dialogue(choice)
        if await g.read("state.cutscene"):
            await g.pass_event()
        return await with_menu(g, None)

    @action
    async def read_mail(self, ctx: Any) -> Any:
        """Walk to the Farm's mailbox and read every letter in it, taking attached items and accepting quests. Returns {"letters": [...],
        "count": n}: each letter's "text", and "title", "got", "money", "learned", "quest" when it has them."""
        return await with_menu(ctx.game, await ctx.game.read_mail())

    @setting
    async def guard(self, ctx: Any, fight: Any = "near", flee_below: Any = 0.3, avoid: Any = ()) -> Any:
        """How the combat reflex treats monsters during every action from now on in this script."""
        if fight not in combat.MODES:
            raise TypeError(f"guard's fight is one of {', '.join(combat.MODES)}, not {fight!r}")
        if not (isinstance(flee_below, (int, float)) and not isinstance(flee_below, bool)):
            raise TypeError(f"flee_below is a fraction of max health from 0 to 0.9, not {flee_below!r}")
        if not 0 <= flee_below <= 0.9:
            raise ActionError(f"flee_below must be from 0 to 0.9, not {flee_below}")
        names = [avoid] if isinstance(avoid, str) else list(avoid)
        old = ctx.game.guard
        ctx.game.guard = combat.Guard(fight, float(flee_below), frozenset(b.text(n, "avoid") for n in names), tactics=old.tactics)
        return f"guard: {fight}, flee below {round(100 * flee_below)}% health" + (f", never fighting {', '.join(names)}" if names else "")

    @judge
    async def check(self, ctx: Any, situation: Any) -> Any:
        """Whether a situation holds now, as the judge sees it; raises Unsure."""

    @judge
    async def pick(self, ctx: Any, description: Any, options: Any) -> Any:
        """The option which best fits a description, as the judge sees it; raises Unsure."""


async def minutes(ctx: Any, target: Any) -> float:
    """About how far a target of go is, in game minutes, for choosing the nearest."""
    g = ctx.game
    if isinstance(target, (str, Place)):
        name = await (await place(ctx, target) if isinstance(target, str) else target)._name(ctx)
        if name == await g.read("location.name"):
            return 0
        found = await g.minutes(name)
        return float("inf") if found is None else found
    if isinstance(target, Person):
        there, at = b.xy(await target.tile(ctx))
    elif isinstance(target, Area):
        f = target.f
        there, at = f.get("place"), ((f["x1"] + f["x2"]) // 2, (f["y1"] + f["y2"]) // 2)
    else:
        there, at = b.xy(target)
    here, me = await g.read(["location.name", "player.tile"])
    if there in (None, here):
        return (abs(at[0] - me[0]) + abs(at[1] - me[1])) / TILES_PER_MINUTE
    found = await g.minutes(there)
    return float("inf") if found is None else found


class Farmer(Api):
    """You, read live."""

    live = True
    brief = ("energy", "max_energy", "health", "max_health", "money", "place", "tile", "held", "skills")

    @field
    async def energy(self, ctx: Any) -> int:
        return int(await ctx.game.read("player.energy"))

    @field
    async def max_energy(self, ctx: Any) -> int:
        return await ctx.game.read("player.max_energy")

    @field
    async def health(self, ctx: Any) -> int:
        return await ctx.game.read("player.health")

    @field
    async def max_health(self, ctx: Any) -> int:
        return await ctx.game.read("player.max_health")

    @field
    async def money(self, ctx: Any) -> int:
        return await ctx.game.read("player.money")

    @field
    async def place(self, ctx: Any) -> str:
        """the location's name"""
        return await ctx.game.read("location.name")

    @field
    async def tile(self, ctx: Any) -> Tile:
        """a Tile"""
        at, place = await ctx.game.read(["player.tile", "location.name"])
        return tile(*at, place)

    @field
    async def held(self, ctx: Any) -> Item | None:
        """an Item, or None"""
        row = await ctx.game.read("player.held")
        return Item.of(row) if row else None

    @field
    async def skills(self, ctx: Any) -> dict:
        """levels by skill"""
        return await ctx.game.read("player.skills")


class Day(Api):
    """Today, read live."""

    live = True
    brief = ("date", "time", "minutes_left", "weather", "tomorrow", "luck", "festival", "birthday")

    @field
    async def time(self, ctx: Any) -> int:
        """the clock, like 1350 (1am is 2500)"""
        return await ctx.game.read("time.clock")

    @field
    async def minutes_left(self, ctx: Any) -> int:
        """game minutes until 2am"""
        return until_2am(await ctx.game.read("time.clock"))

    @field
    async def date(self, ctx: Any) -> str:
        t = await ctx.game.read("time")
        return f"{t['weekday']} {t['season']} {t['day']}, year {t['year']}"

    @field
    async def weekday(self, ctx: Any) -> str:
        """like "Mon\""""
        return await ctx.game.read("time.weekday")

    @field
    async def season(self, ctx: Any) -> str:
        return await ctx.game.read("time.season")

    @field
    async def day(self, ctx: Any) -> int:
        """of the season, 1 to 28"""
        return await ctx.game.read("time.day")

    @field
    async def year(self, ctx: Any) -> int:
        return await ctx.game.read("time.year")

    @field
    async def weather(self, ctx: Any) -> str:
        return await ctx.game.read("time.weather")

    @field
    async def tomorrow(self, ctx: Any) -> str:
        """tomorrow's weather"""
        return await ctx.game.read("time.tomorrow")

    @field
    async def luck(self, ctx: Any) -> str:
        """"very bad" to "very good\""""
        return luck_text(await ctx.game.read("player.DailyLuck"))

    @field
    async def festival(self, ctx: Any) -> Any:
        """whether there's a festival today"""
        return bool(await ctx.game.read("time.festival"))

    @field
    async def birthday(self, ctx: Any) -> str | None:
        """whose birthday it is, or None"""
        return await ctx.game.read("time.birthday")


SKULL = work.SKULL


class Mine(Api):
    """The Mines and the Skull Cavern, read live; the lists are what's on this floor, nearest first, as Things."""

    live = True
    brief = ("cave", "level", "deepest", "deepest_skull")

    async def _floor(self, ctx: Any, key: str) -> Any:
        found, place = await look.floor(ctx.game), await ctx.game.read("location.name")
        kinds = {"ladders": "ladder", "shafts": "shaft", "monsters": "monster", "dig_spots": "dig_spot", "chests": "chest", "items": "item"}  # look.floor's keys
        if key == "exit":
            return found["exit"] and Thing.at(place, "exit", "ladder up", found["exit"]["x"], found["exit"]["y"])
        return [Thing.at(place, r.pop("kind", kinds.get(key)), r.pop("what", None) or r.pop("name", None), r.pop("x"), r.pop("y"), **r) for r in found[key]]

    @field
    async def cave(self, ctx: Any) -> str | None:
        """"mines", "skull", or None outside them"""
        return work.floor(await ctx.game.read("location.mine_level"))["cave"]

    @field
    async def level(self, ctx: Any) -> int | None:
        """the floor here (Skull Cavern floors count from 1 too), or None"""
        return work.floor(await ctx.game.read("location.mine_level"))["level"]

    @field
    async def deepest(self, ctx: Any) -> int:
        """the deepest floor of the Mines reached"""
        return min(SKULL, await ctx.game.read("player.deepestMineLevel") or 0)

    @field
    async def deepest_skull(self, ctx: Any) -> int:
        """the deepest Skull Cavern floor reached"""
        return max(0, (await ctx.game.read("player.deepestMineLevel") or 0) - SKULL)

    @field
    async def ladders(self, ctx: Any) -> list[Thing]:
        return await self._floor(ctx, "ladders")

    @field
    async def shafts(self, ctx: Any) -> list[Thing]:
        """holes down several floors"""
        return await self._floor(ctx, "shafts")

    @field
    async def rocks(self, ctx: Any) -> list[Thing]:
        """kind stone, ore or gems"""
        return await self._floor(ctx, "rocks")

    @field
    async def monsters(self, ctx: Any) -> list[Thing]:
        return await self._floor(ctx, "monsters")

    @field
    async def dig_spots(self, ctx: Any) -> list[Thing]:
        return await self._floor(ctx, "dig_spots")

    @field
    async def chest_spots(self, ctx: Any) -> list[Thing]:
        """where chests stand; here.chests gives them as Chests, to take from"""
        return await self._floor(ctx, "chests")

    @field
    async def drops(self, ctx: Any) -> list[Thing]:
        """items lying on the ground"""
        return await self._floor(ctx, "items")

    @field
    async def exit(self, ctx: Any) -> Thing | None:
        """the ladder up"""
        return await self._floor(ctx, "exit")

    @action
    async def descend(self, ctx: Any, to: Any = None) -> Any:
        """Down a floor by the nearest ladder (or a shaft), digging for one if none shows (the nearest rocks, a few at a time); from outside,
        into the Mines by the elevator, to its deepest stop or to (a multiple of 5).
        Returns {"cave", "level"}, as mine.cave and mine.level say them."""
        if to is not None and (await ctx.game.read("location.mine_level") or 0) > SKULL:
            raise ActionError("the elevator is only in the Mines")
        return await work.descend(ctx.game, None if to is None else b.number(to, "to", 5, SKULL))


"""Places: any location by name (places), and the one you're in (here)."""

from __future__ import annotations

import re
from typing import Any

from .. import look, work
from ..common import unknown
from ..game import ActionError
from ..look import render
from ..navigation import HOURS, KEEPERS
from ..trade import counter
from . import base as b
from .base import Api, fact, field
from .people import Person

MAX_INFO = 2500  # tiles here.info reads in one call
from .trade import Blacksmith, Chest, Shop
from . import where
from .where import Area, Thing, tile

ONE = "a Tile or (x, y), or a thing with a .tile"


def clock_text(clock: int) -> str:
    h, m = divmod(clock, 100)
    return f"{(h - 1) % 12 + 1}:{m:02d} {'am' if h % 24 < 12 else 'pm'}"


class Place(Api):
    """A location (places["SeedShop"], here, Tile.location, Person.home); a target for go."""

    fields = {"name": 'the game\'s name, like "SeedShop"', "title": 'like "Pierre\'s General Store"'}

    async def _name(self, ctx: Any) -> str:
        name = b.text(self.ref.get("name"), "place")
        if not re.fullmatch(r"[\w -]+", name):  # a cabin is FarmHouse<id>, with hyphens
            raise ActionError(f"no place called {name!r}")
        return name

    @field
    async def tile(self, ctx: Any) -> Any:
        """where you come in, walking from here (None when you're there)"""
        name = await self._name(ctx)
        at = await ctx.game.arrival(name)
        return at and tile(*at, name)

    @field
    async def minutes(self, ctx: Any) -> int | None:
        """about how many game minutes the walk there takes (None when you're there)"""
        return await ctx.game.minutes(await self._name(ctx))

    @field
    async def hours(self, ctx: Any) -> str | None:
        """opening hours, for the well-known shops (None otherwise)"""
        if (known := HOURS.get(await self._name(ctx))) is None:
            return None
        opens, closes, off = known
        return f"{clock_text(opens)} to {clock_text(closes)}" + (f", closed {' and '.join(off)}" if off else "")

    @field
    async def open(self, ctx: Any) -> bool | None:
        """whether it's open now, by those hours (None when they aren't known)"""
        if (known := HOURS.get(await self._name(ctx))) is None:
            return None
        opens, closes, off = known
        t = await ctx.game.read("time")
        return t["weekday"] not in off and opens <= t["clock"] < closes and not t.get("festival")

    @field
    async def keeper(self, ctx: Any) -> Person | None:
        """who keeps its shop counter, or None"""
        name = KEEPERS.get(await self._name(ctx))
        if not name:
            return None
        row = next((p for p in await ctx.game.read("player.friends") if p["name"] == name), None)
        return Person.of(row) if row else Person({"name": name}, name=name, met=False)

    @field
    async def shop(self, ctx: Any) -> Shop | None:
        """its shop counter, or None"""
        name = await self._name(ctx)
        found = next((a for a in await ctx.game.read(f"locations['{name}'].actions") or [] if counter(a["action"])), None)
        if not found:
            return None
        verb, _, rest = found["action"].partition(" ")
        shop = rest.split(" ")[0] if verb == "OpenShop" and rest else name  # "OpenShop IceCreamStand ..." names its shop
        return (Blacksmith if name == "Blacksmith" else Shop)({"place": name, "name": shop, "x": found["x"], "y": found["y"]},
                                                             name=shop, place=name, tile=tile(found["x"], found["y"], name))

    @field
    async def exits(self, ctx: Any) -> list[Thing]:
        """the ways out, kind "exit", name where they lead"""
        name = await self._name(ctx)
        seen: dict[str, Thing] = {}
        for e in await ctx.game.read(f"locations['{name}'].exits") or []:
            seen.setdefault(e["to"], Thing.at(name, "exit", e["to"], e["x"], e["y"], door=e["door"]))
        return list(seen.values())


class Places(Api):
    """Every location in the game, by its game name (case doesn't matter): places["SeedShop"], or iterate them."""

    live = True

    @fact
    async def each(self, ctx: Any) -> list[Place]:
        return await every(ctx)

    @fact
    async def get(self, ctx: Any, name: Any) -> Place:
        return await place(ctx, name)


async def every(ctx: Any) -> list[Place]:
    """Every location: the game's list, and the farm's building interiors (cabins, sheds, barns), which it keeps apart."""
    rows = await ctx.game.read({"from": "game.locations", "select": ["NameOrUniqueName", "DisplayName"]})
    rows += [{"NameOrUniqueName": r["indoors.Value.NameOrUniqueName"], "DisplayName": r.get("indoors.Value.DisplayName")}
             for r in await ctx.game.read({"from": "locations['Farm'].buildings", "where": "indoors.Value != null", "select": ["indoors.Value.NameOrUniqueName", "indoors.Value.DisplayName"]}) or []]
    return [Place({"name": r["NameOrUniqueName"]}, name=r["NameOrUniqueName"], title=r.get("DisplayName")) for r in rows]


async def place(ctx: Any, name: Any) -> Place:
    """The place with this game name (case doesn't matter), or else with this title when only one place has it ("Cindersap Forest" is
    Forest); ActionError naming the nearest ones otherwise."""
    wanted = b.text(name, "place")
    if wanted.lower() in ("home", "house", "farmhouse", "cabin", "my cabin") and (home := await ctx.game.read("player.home")):
        # the player's own home, as the game names it: a farmhand's is its cabin (FarmHouse<id>), which isn't always in the lists
        return Place({"name": home}, name=home, title="Cabin" if home != "FarmHouse" else "Farmhouse")
    known = await every(ctx)
    squash = lambda text: re.sub(r"[^a-z0-9]", "", str(text or "").lower())  # "CindersapForest" is "Cindersap Forest" (v21 failed on it twice)
    titled = [p for p in known if squash(p.f["title"]) == squash(wanted)]
    found = (next((p for p in known if p.f["name"] == wanted), None)
             or next((p for p in known if p.f["name"].lower() == wanted.lower()), None)
             or (titled[0] if len(titled) == 1 else None))
    if not found:
        raise ActionError(unknown("no place is called", name, {**{p.f["name"]: str(p) for p in known}, **{p.f["title"]: str(p) for p in known if p.f["title"]}}))
    return found


class Here(Place):
    """The place you're in, read live: a Place, with what's in it."""

    live = True
    brief = ("name", "title", "hours", "open")

    async def _name(self, ctx: Any) -> str:
        return await ctx.game.read("location.name")

    @field
    async def name(self, ctx: Any) -> str:
        return await self._name(ctx)

    @field
    async def title(self, ctx: Any) -> str:
        return await ctx.game.read("location.DisplayName")

    @field
    async def people(self, ctx: Any) -> list[Person]:
        """the people here"""
        known = {p["name"]: p for p in await ctx.game.read("player.friends")}
        return [Person.of(known[n["name"]]) if n["name"] in known else Person({"name": n["name"]}, name=n["name"], met=False)
                for n in await ctx.game.read({"from": "location.npcs", "select": ["name"]})]

    @field
    async def chests(self, ctx: Any) -> list[Chest]:
        place = await self._name(ctx)
        rows = await ctx.game.read({"from": "location.object_rows", "where": "kind == 'chest'", "select": ["x", "y", "name", "Items"]})
        return [Chest.of(place, r) for r in rows]

    @fact
    async def find(self, ctx: Any, kind: Any = None, name: Any = None) -> list[Thing]:
        """Things of a kind here (and with name in their name), nearest first; with no kind, things of any kind (objects, forage,
        items, buildings, furniture, animals)."""
        if kind is None:  # here.find(name="Barrel") and here.find() failed v24's scripts: any kind, nearest first
            place, out, me = await self._name(ctx), [], await ctx.game.read("player.tile") or [0, 0]
            for k in ("objects", "forage", "items", "buildings", "furniture", "animals"):
                if k in look.FINDABLE:
                    rows = await look.find_rows(ctx.game, k, None if name is None else b.text(name, "name"))
                    out += [(abs(r["x"] - me[0]) + abs(r["y"] - me[1]), Thing.at(place, k, r["text"], r["x"], r["y"])) for r in rows]
            return [t for _, t in sorted(out, key=lambda p: p[0])][:100]
        if (kind := work.kind_of(kind, ("chests", "people")) or kind) in ("chests", "people"):  # "chest" and "npc" too
            raise TypeError(f"use here.{kind}: it gives {'Chest' if kind == 'chests' else 'Person'} records, with their methods")
        if (canonical := work.kind_of(kind, look.FINDABLE)) is None:
            if name is None and isinstance(kind, str) and kind[:1].isupper() and (rows := await look.find_rows(ctx.game, "forage", kind)):  # a forage's name, like "Leek"
                place = await self._name(ctx)
                return [Thing.at(place, "forage", r["text"], r["x"], r["y"]) for r in rows[:100]]
            raise TypeError(f"find's kind is one of {', '.join(look.FINDABLE)}; not {kind!r}")
        kind = canonical
        place = await self._name(ctx)
        rows = await look.find_rows(ctx.game, kind, None if name is None else b.text(name, "name"))
        return [Thing.at(place, kind, r["text"], r["x"], r["y"]) for r in rows[:100]]

    async def _one(self, ctx: Any, value: Any, what: str) -> tuple[int, int]:
        """One tile in this place, as (x, y)."""
        if isinstance(value, Area):
            raise TypeError(f"{what} must be one tile, {ONE}; not an Area (its .center is a Tile)")
        if isinstance(value, Person):
            value = await value.tile(ctx)
        if not isinstance(value, b.Api):
            b.ints(value, 2, what, ONE)
        place, at = b.xy(value)
        here = await self._name(ctx)
        if place not in (None, here):
            raise ActionError(f"those tiles are in {place}, and you're in {here}: go there first")
        return at

    @fact
    async def map(self, ctx: Any, radius: Any = 14, center: Any = None) -> str:
        """The text map around you (or center, a tile here), with a legend and what's notable."""
        at = None if center is None else list(await self._one(ctx, center, "center"))
        return render(await look.tile_map(ctx.game, b.number(radius, "radius", 3, 45), at))

    @fact
    async def info(self, ctx: Any, tile: Any) -> Any:
        """What's on one tile here; given an Area or a list of tiles, a list of TileInfo, read all at once."""
        names = {"object": "name", "terrain": "kind", "npc": "name", "exit": "to", "action": "action"}
        place = await self._name(ctx)

        def info(at: tuple[int, int], found: dict) -> TileInfo:
            return TileInfo(x=at[0], y=at[1], tile=where.tile(*at, place), walkable=found["walkable"], water=bool(found["water"]), diggable=bool(found["diggable"]),
                            **{k: found[k][v] if k in found else None for k, v in names.items()})

        many = isinstance(tile, b.Api) and type(tile).__name__ == "Area" or isinstance(tile, (list, set)) and not (len(tile) == 2 and all(isinstance(v, int) for v in tile))
        if many:
            ats = await b.tiles(ctx, tile)
            if len(ats) > MAX_INFO:
                raise TypeError(f"info reads up to {MAX_INFO} tiles at once, not {len(ats)}: here.find(kind) and here.map() cover a whole place")
            found = await look.tiles_at(ctx.game, ats)
            return [info(at, found[at]) for at in ats if at in found]
        at = await self._one(ctx, tile, "tile")
        return info(at, await look.tile(ctx.game, list(at)))


class TileInfo(Api):
    """What's on a tile (from here.info)."""

    var = "info"
    fields = {"x": "", "y": "", "tile": "", "walkable": "", "water": "", "diggable": "can be hoed", "object": "its name", "terrain": "its kind",
              "npc": "who stands there", "exit": "where it leads", "action": "a tile action, like a counter"}

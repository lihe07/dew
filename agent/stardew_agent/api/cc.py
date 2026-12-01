"""The Community Center: its bundles, and handing items in at the Junimos' scrolls."""

from __future__ import annotations

from typing import Any

from ..trade import coverable, rooms_done, wants
from . import base as b
from .base import Api, action, field


class Bundle(Api):
    """A Community Center bundle (cc.bundles)."""

    fields = {"name": 'like "Spring Crops"', "room": 'like "Pantry"', "done": "", "needs": 'what it still takes, like "Wood x99"; "Parsnip (gold) x5" takes gold or better',
              "given": "what's been handed in", "slots": "how many of its needs finish it, any of them",
              "open": "whether its room's scroll is up, so it can take items", "reward": "what finishing it gives"}

    @classmethod
    def of(cls, row: dict) -> Bundle:
        needs = [wants(i) for i in row["items"] if not i["given"]] if not row["done"] else []
        return cls({"name": row["name"]}, name=row["name"], room=row["room"], done=row["done"], needs=needs,
                   given=[wants(i) for i in row["items"] if i["given"]], slots=row["slots"], open=row["open"], reward=row.get("reward"))


class CommunityCenter(Api):
    """The Community Center's bundles, read live; cc.give() hands in what they need at the Junimos' scrolls."""

    live, var = True, "cc"
    brief = ("open", "closed", "rooms_done", "bundles_done", "bundles_total")

    @field
    async def open(self, ctx: Any) -> bool:
        """whether bundles can be handed in now: the door is unlocked and you can read the Junimos' scrolls"""
        return await ctx.game.cc_closed() is None

    @field
    async def closed(self, ctx: Any) -> str | None:
        """why bundles can't be handed in yet, and the next step to open it; None once they can"""
        return await ctx.game.cc_closed()

    @field
    async def bundles(self, ctx: Any) -> list[Bundle]:
        """every bundle of the six rooms, as Bundles"""
        return [Bundle.of(r) for r in await ctx.game.bundles()]

    @field
    async def missing(self, ctx: Any) -> dict:
        """{bundle: what it still takes}, for the unfinished bundles in rooms whose scroll is up"""
        return {r["name"]: Bundle.of(r).f["needs"] for r in await ctx.game.bundles() if r["open"] and not r["done"]}

    @field
    async def can_give(self, ctx: Any) -> dict:
        """{bundle: what it takes that you carry now}, for the bundles in rooms whose scroll is up"""
        items = await ctx.game.inventory()
        return {r["name"]: [wants(i) for i in found] for r in await ctx.game.bundles() if r["open"] and (found := coverable(r, items))}

    @field
    async def rooms_done(self, ctx: Any) -> int:
        """rooms finished, of 6"""
        return rooms_done(await ctx.game.bundles())

    @field
    async def bundles_done(self, ctx: Any) -> int:
        return sum(r["done"] for r in await ctx.game.bundles())

    @field
    async def bundles_total(self, ctx: Any) -> int:
        return len(await ctx.game.bundles())

    @action
    async def give(self, ctx: Any, bundle: Any = None) -> Any:
        """Walk to the Community Center and hand in everything you carry that the open bundles need (or only bundle's, a name or a
        Bundle; only a Vault bundle named here is paid for), through the Junimos' scrolls; takes the rewards."""
        if isinstance(bundle, Bundle):
            bundle = bundle.ref.get("name")
        return await ctx.game.give_bundles(None if bundle is None else b.text(bundle, "bundle"))

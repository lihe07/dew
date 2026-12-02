"""The Community Center: what the bundles still need and what you carry for them, why give() can't start, and how it hands stacks
in on a bundle's page (a fake scroll that takes shift-clicks as the game does)."""

import asyncio

import pytest
from conftest import FakeGame
from stardew_agent import api, script
from stardew_agent.game import ActionError
from stardew_agent.script import Context
from stardew_agent.trade import Trade


def need(name, count=1, quality=0, given=False):
    return {"name": name, "count": count, "quality": quality, "given": given}


def row(id, name, area, items, slots=None, done=False, open=True):
    return {"id": id, "name": name, "room": ["Pantry", "Crafts Room"][area] if area < 2 else "Missing", "area": area, "items": items,
            "slots": slots or len(items), "done": done, "open": open, "reward": "Speed-Gro"}


def stack(name, count, quality=0, slot=0):
    return {"id": name, "name": name, "stack": count, "quality": quality, "slot": slot, "tool": False}


BUNDLES = [
    row(0, "Spring Crops", 0, [need("Parsnip"), need("Potato", given=True)]),
    row(3, "Quality Crops", 0, [need("Parsnip", 5, 2), need("Melon", 5, 2)], slots=1),
    row(13, "Spring Foraging", 1, [need("Leek", given=True)], done=True),
    row(17, "Construction", 1, [need("Wood", 99), need("Wood", 99), need("Stone", 99)], open=False),
    row(36, "The Missing Bundle", 6, [need("Wine", 1, 2)]),  # Joja's: not one of the six rooms
]


class Game(Trade, FakeGame):
    async def ready(self):
        pass


def field(game, name):
    _, cls, fn = api.lookup(f"CommunityCenter.{name}")
    return asyncio.run(fn(cls(), Context(game)))


def test_what_the_bundles_need_and_what_you_carry_for_them():
    g = Game({"player.bundles": BUNDLES, "inventory": [stack("Parsnip", 2, 2), stack("Parsnip", 3, 4), stack("Wood", 300)],
              "player.mailReceived": ["ccDoorUnlock"], "player.reads_junimo": True})
    assert [str(b) for b in field(g, "bundles")] == ["Spring Crops", "Quality Crops", "Spring Foraging", "Construction"]
    assert field(g, "bundles")[1].f == {"name": "Quality Crops", "room": "Pantry", "done": False, "needs": ["Parsnip (gold) x5", "Melon (gold) x5"], "given": [],
                                        "slots": 1, "open": True, "reward": "Speed-Gro"}
    assert field(g, "missing") == {"Spring Crops": ["Parsnip"], "Quality Crops": ["Parsnip (gold) x5", "Melon (gold) x5"]}  # open rooms, unfinished
    # better quality counts, and stacks add up; Construction's room isn't open yet
    assert field(g, "can_give") == {"Spring Crops": ["Parsnip"], "Quality Crops": ["Parsnip (gold) x5"]}
    g.values["inventory"] = [stack("Parsnip", 4, 2), stack("Parsnip", 9, 1)]  # silver isn't gold
    assert field(g, "can_give") == {"Spring Crops": ["Parsnip"]}
    assert (field(g, "rooms_done"), field(g, "bundles_done"), field(g, "bundles_total"), field(g, "open")) == (0, 1, 4, True)


def test_give_says_why_it_cant_start():
    g = Game({"player.bundles": BUNDLES, "player.mailReceived": [], "player.reads_junimo": False})
    for mail, reads, why in [([], False, "still locked: from Spring 5"),
                             (["ccDoorUnlock", "seenJunimoNote", "wizardJunimoNote"], False, "read the Wizard's letter"),
                             (["ccDoorUnlock", "JojaMember"], True, "closed for good")]:
        g.values.update({"player.mailReceived": mail, "player.reads_junimo": reads})
        with pytest.raises(ActionError, match=why) as e:
            asyncio.run(g.give_bundles())
        assert type(script.failure(str(e.value))).__name__ == "Closed"
    g.values.update({"player.mailReceived": ["ccDoorUnlock", "seenJunimoNote"], "player.reads_junimo": False})
    assert "nothing more to do for them today" in asyncio.run(g.give_bundles())["note"]  # the letter comes tomorrow: a note, not a failure
    g.values.update({"player.mailReceived": ["ccDoorUnlock"], "player.reads_junimo": True, "inventory": [stack("Leek", 1)]})
    with pytest.raises(ActionError, match="did you mean: Spring Crops"):
        asyncio.run(g.give_bundles("Spring Crop"))
    with pytest.raises(ActionError, match="Crafts Room is still locked"):
        asyncio.run(g.give_bundles("construction"))
    assert asyncio.run(g.give_bundles("Spring Foraging"))["note"] == "Spring Foraging is already done"
    with pytest.raises(ActionError, match="Crafts Room is still locked"):  # an item's name finds its bundle: Wood is Construction's
        asyncio.run(g.give_bundles("wood"))
    assert asyncio.run(g.give_bundles()) == {"given": [], "count": 0, "completed": [], "rooms_done": 0,
                                             "note": "you carry nothing the open bundles need (cc.missing says what they take)"}
    g.values["inventory"] = [stack("Wood", 99)]  # Construction's room isn't open yet
    assert "what you carry for Wood x99, Wood x99 (Construction) waits for its room" in asyncio.run(g.give_bundles())["note"]


class Scroll(Game):
    """A bundle's page on an open scroll: a shift-click puts what the clicked stack can give into the first need it fits (the rest stays
    on the cursor), or nothing if it fits none whole."""

    def __init__(self, bundle, items):
        super().__init__({"menu.raw.specificBundlePage": True, "menu.raw.canClick": True})
        self.bundle, self.items, self.held, self.clicks = bundle, items, None, []

    async def bundles(self):
        return [self.bundle]

    async def inventory(self):
        return [i for i in self.items if i["stack"]]

    async def backpack(self):
        open_needs = [n for n in self.bundle["items"] if not n["given"]]
        return [{"slot": i, "at": (i, 0), "item": s, "usable": any(n["name"] == s["name"] and s["quality"] >= n["quality"] for n in open_needs)}
                for i, s in enumerate(self.items) if s["stack"]]

    async def click_component(self, *, name=None, field=None, after=10):
        self.clicks.append(name or field)
        return True

    async def click_ui(self, at, *, right=False, keys=(), after=4):
        assert keys == ["LeftShift"]
        s = self.items[at[0]]
        fits = next((n for n in self.bundle["items"] if not n["given"] and n["name"] == s["name"] and s["quality"] >= n["quality"] and s["stack"] >= n["count"]), None)
        if fits:
            fits["given"], s["stack"] = True, s["stack"] - fits["count"]
            self.bundle["done"] = sum(n["given"] for n in self.bundle["items"]) >= self.bundle["slots"]
            self.values["menu.raw.canClick"] = not self.bundle["done"]

    async def stow_held(self):
        pass

    async def step(self, n, until=None):
        self.values["menu.raw.specificBundlePage"] = False


def test_a_bundle_takes_stacks_until_done_or_nothing_more_fits():
    wood, stone = stack("Wood", 250), stack("Stone", 60)
    g = Scroll(row(17, "Construction", 1, [need("Wood", 99), need("Wood", 99), need("Stone", 99), need("Hardwood", 10)]), [wood, stone])
    out = {"given": [], "completed": []}
    asyncio.run(g._fill(dict(g.bundle, items=[dict(n) for n in g.bundle["items"]]), out))
    assert out == {"given": ["Wood x198 -> Construction"], "completed": []} and wood["stack"] == 52  # too little stone: left, and back to the room
    assert g.clicks == ["Construction", "backButton"]
    g = Scroll(row(13, "Spring Foraging", 1, [need("Leek"), need("Daffodil"), need("Dandelion")], slots=2), [stack("Leek", 3), stack("Daffodil", 1), stack("Dandelion", 1)])
    asyncio.run(g._fill(dict(g.bundle, items=[dict(n) for n in g.bundle["items"]]), out := {"given": [], "completed": []}))
    assert out == {"given": ["Leek -> Spring Foraging", "Daffodil -> Spring Foraging"], "completed": ["Spring Foraging"]}  # two of three finish it
    assert g.clicks == ["Spring Foraging"]  # the finished page closes itself


def test_the_planner_reads_what_each_unfinished_bundle_still_takes_and_what_the_backpack_holds():
    import asyncio

    from stardew_agent.director import Director

    def it(n, g=False):
        return {"name": n, "count": 1, "quality": 0, "given": g}

    class G:
        async def bundles(self):
            return [{"area": 1, "room": "Crafts Room", "name": "Spring Foraging", "done": False, "slots": 4, "open": True,
                     "items": [it("Wild Horseradish", True), it("Daffodil"), it("Leek"), it("Dandelion", True)]},
                    {"area": 0, "room": "Pantry", "name": "Spring Crops", "done": False, "slots": 4, "open": False, "items": [it("Parsnip")]}]

        async def inventory(self):
            return [{"name": "Leek", "stack": 2, "quality": 0}]

        async def cc_closed(self):
            return "the Community Center is still locked"

    d = Director.__new__(Director)
    d.game = G()
    text = asyncio.run(d.community_center())
    assert "Closed: the Community Center is still locked." in text
    assert "- Crafts Room / Spring Foraging: 2 more of: Daffodil, Leek; in the backpack now: Leek" in text
    assert "- Pantry / Spring Crops (room not open yet; rooms open as bundles are done): Parsnip" in text  # v14 tried to give a Parsnip


def test_give_reads_the_crafts_rooms_scroll_when_that_is_the_next_step():
    class Door(Game):
        walked = []

        async def go(self, where, **kw):
            self.walked.append(where)

        async def interact(self, tiles, item=None):
            self.walked.append(tuple(tiles[0]))
            self.values["player.mailReceived"] = self.values["player.mailReceived"] + ["seenJunimoNote"]
            return {}

    g = Door({"player.bundles": BUNDLES, "player.mailReceived": ["ccDoorUnlock"], "player.reads_junimo": False, "state.menu": None})
    out = asyncio.run(g.give_bundles())
    assert g.walked == ["CommunityCenter", (14, 23)] and out["count"] == 0 and "the Wizard writes tomorrow morning" in out["note"]
    assert "nothing more to do for them today" in asyncio.run(g.give_bundles())["note"]  # looked at now: his letter comes tomorrow


def test_give_first_takes_from_the_farms_chests_what_the_bundles_still_need():
    """The planner keeps bundle items in a chest; cc.give() fetches what's missing from the backpack before handing in."""
    class Farm(Game):
        did = []

        async def read(self, what):
            if isinstance(what, dict) and "object_rows" in what.get("from", ""):
                return [{"x": 64, "y": 15, "Items": [stack("Leek", 3), stack("Wood", 50)]}]
            return await super().read(what)

        async def open_chest(self, place, tile):
            self.did.append(("open", place, tuple(tile)))

        async def container(self, action, query="all", count=None):
            self.did.append((action, query, count))
            self.values["inventory"] = self.values["inventory"] + [stack(query, count)]
            return {"moved": [f"{query} x{count}"], "count": count}

        async def close_menu(self):
            self.did.append(("close",))

    rows = [row(13, "Spring Foraging", 1, [need("Leek"), need("Daffodil")]), row(0, "Spring Crops", 0, [need("Parsnip")], open=False)]
    g = Farm({"player.bundles": rows, "inventory": [], "player.mailReceived": ["ccDoorUnlock"], "player.reads_junimo": True})
    assert asyncio.run(g.fetch_for_bundles(rows)) == ["Leek x1"]  # one Leek, as the bundle takes; no Wood, which no open bundle needs
    assert g.did == [("open", "Farm", (64, 15)), ("take", "Leek", 1), ("close",)]
    assert asyncio.run(g.fetch_for_bundles(rows)) == []  # carried now: nothing more to fetch
    g.did.clear()
    wood = [row(17, "Construction", 1, [need("Wood", 99)])]
    assert asyncio.run(g.fetch_for_bundles(wood)) == [] and g.did == []  # 50 Wood in the chest can't make 99: left there

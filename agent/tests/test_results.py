"""What actions return, the same way across them: counts, "left" tiles with "why_left", "stopped" for ending early, "note" for
nothing to do, {"menu": ...} or None from the screen; chests by names with quality; and one-tile facts here."""

import asyncio
from types import SimpleNamespace as NS

import pytest
from conftest import FakeGame, returns
from stardew_agent import api, look, script, work
from stardew_agent.api import screen
from stardew_agent.api.where import Area, Tile
from stardew_agent.game import ActionError
from stardew_agent.items import Items
from stardew_agent.menus import Menus
from stardew_agent.navigation import Arrival
from stardew_agent.people import People
from stardew_agent.sandbox_child import NotEnough
from stardew_agent.script import Context
from stardew_agent.trade import Trade


class Game(FakeGame):
    async def ready(self):
        pass


def call(game, name, *args):
    _, cls, fn = api.lookup(name)
    return asyncio.run(fn(cls(), Context(game), *args))


def test_till_counts_tilled_whether_or_not_there_was_work(monkeypatch):
    monkeypatch.setattr(work, "layer", returns([(0, 0), (1, 0)]))
    monkeypatch.setattr(work, "gather", lambda g, todo, tool=None: returns({"done": len(todo), "got": {}})())
    monkeypatch.setattr(work, "tiles", returns([]))
    assert asyncio.run(work.till(Game(), {(0, 0), (1, 0), (5, 5)})) == {"tilled": 2, "got": {}, "skipped": 1}
    monkeypatch.setattr(work, "tiles", returns([(1, 0)]))
    r = asyncio.run(work.till(Game(), {(1, 0)}))
    assert r["tilled"] == 0 and "nothing to till" in r["note"]


class Placer(Items, Game):
    """Places one of the item per click, until the stack runs out; refuses tiles in refuse."""

    def __init__(self, stack, refuse=()):
        super().__init__({"inventory": [{"id": "(O)472", "name": "Parsnip Seeds", "stack": stack, "slot": 0}]})
        self.refuse = set(refuse)
        self.empty_hands = returns(None)

    async def inventory(self):
        return self.values["inventory"]

    async def go(self, tiles, beside=False):
        return Arrival(sorted(tiles)[0])

    async def hold(self, query):
        item = next((i for i in await self.inventory() if i["id"] == query and i["stack"] > 0), None)
        if not item:
            raise ActionError("you don't have it")
        return item

    async def click_tile(self, tile, after=0):
        if tile not in self.refuse:
            self.values["inventory"][0]["stack"] -= 1


def test_place_leaves_tiles_with_why_and_says_when_it_stopped():
    r = asyncio.run(Placer(5, refuse=[(1, 0)]).place("Parsnip Seeds", [(0, 0), (1, 0), (2, 0)]))
    assert r["placed"] == 2 and r["left"] == [[1, 0]] and r["why_left"] and "stopped" not in r
    r = asyncio.run(Placer(1).place("Parsnip Seeds", [(0, 0), (1, 0), (2, 0)]))
    assert r == {"placed": 1, "left": [[1, 0], [2, 0]], "why_left": "ran out of Parsnip Seeds", "stopped": "ran out of Parsnip Seeds"}
    assert asyncio.run(Placer(5).place("Parsnip Seeds", [(0, 0)])) == {"placed": 1}


def test_fish_says_why_it_stopped_and_descend_counts_floors_as_mine_level_does(monkeypatch):
    monkeypatch.setattr(work, "fishing_spot", returns(([(0, 0)], lambda x, y: (1, 0, -1, 2))))
    g = Game({"player.skills": {"fishing": 0}, "player.energy": 5})
    g.hold_tool, g.go, g.here = returns(Arrival((0, 0))), returns(Arrival((0, 0))), returns((0, 0))
    r = asyncio.run(work.fish(g, 3))
    assert r["stopped"] == "low energy" and r["casts"] == 0 and "note" not in r
    for level, floor in [(None, {"cave": None, "level": None}), (40, {"cave": "mines", "level": 40}), (125, {"cave": "skull", "level": 5})]:
        assert work.floor(level) == floor
        assert call(Game({"location.mine_level": level}), "Mine.level") == floor["level"]


class Chests(Trade, FakeGame):
    def __init__(self, *stacks):
        super().__init__({"menu.type": "ItemGrabMenu", "player.free_slots": 5})
        self.slots = [{"slot": i, "item": {"name": name, "stack": n, "quality": quality, "id": name}} for i, (name, n, quality) in enumerate(stacks)]

    async def grid(self, player):
        return self.slots

    async def move_stack(self, player, slot, count=None):
        found = next(s for s in self.slots if s["slot"] == slot)
        self.slots = [s for s in self.slots if s is not found]
        return count or found["item"]["stack"]


def test_chests_move_stacks_by_name_with_quality():
    for query in ["Parsnip (silver)", "parsnip (SILVER)"]:
        g = Chests(("Parsnip", 3, 0), ("Parsnip", 5, 1))
        assert asyncio.run(g.container("put", query)) == {"moved": ["Parsnip (silver) x5"], "count": 5}
    g = Chests(("Parsnip", 5, 2), ("Parsnip", 3, 0))  # a bare name takes the first stack of any quality
    assert asyncio.run(g.container("take", "Parsnip")) == {"moved": ["Parsnip (gold) x5"], "count": 5}
    g = Chests(("Wood", 99, 0), ("Sap", 12, 0))  # all: counts every item moved
    assert asyncio.run(g.container("take")) == {"moved": ["Wood x99", "Sap x12"], "count": 111}
    with pytest.raises(ActionError) as e:
        asyncio.run(Chests(("Parsnip", 5, 1)).container("take", "Parsnp"))
    assert "did you mean: Parsnip (silver)" in str(e.value) and " x5" not in str(e.value)  # suggests names that work
    assert isinstance(script.failure(str(e.value)), NotEnough)


def test_a_talk_that_failed_still_has_hearts_and_points():
    class G(People):
        async def talk(self, name, gift=None):
            raise ActionError(f"couldn't get to {name}: they kept moving away")

        async def visit(self, targets, act):
            for name in await targets():
                await act(name)
            return NS(skipped={"Linus": "away"})

    done = asyncio.run(G().talk_all(["Haley"], {}))
    assert [(r["person"], r["hearts"], r["points"], bool(r["failed"])) for r in done] == [("Haley", None, None, True), ("Linus", None, None, True)]


def test_info_takes_one_tile_here(monkeypatch):
    monkeypatch.setattr(look, "tile", returns({"walkable": True, "water": None, "diggable": True}))
    here = FakeGame()
    assert call(here, "Here.info", Tile(x=3, y=4, place="Farm")).f["walkable"]
    # an Area (or a list of tiles) is read all at once: v39 read 450 tiles one by one for an hour of game time
    monkeypatch.setattr(look, "tiles_at", lambda g, ats: returns({at: {"walkable": True, "water": None, "diggable": at == (1, 1)} for at in ats})(g, ats))
    many = call(here, "Here.info", Area(x1=0, y1=0, x2=1, y2=1))
    assert [(i.f["x"], i.f["y"], i.f["diggable"]) for i in many] == [(0, 0, False), (1, 0, False), (0, 1, False), (1, 1, True)]
    for args, error, match in [([[1, 2, 3]], TypeError, "must be"),
                               ([Tile(x=3, y=4, place="Town")], ActionError, "those tiles are in Town, and you're in Farm")]:
        with pytest.raises(error, match=match):
            call(here, "Here.info", *args)
    with pytest.raises(ActionError, match="those tiles are in Town"):
        call(here, "Here.map", 14, Tile(x=3, y=4, place="Town"))


def test_menu_results_have_one_shape(monkeypatch):
    monkeypatch.setattr(screen, "describe_menu", returns({"type": "DialogueBox"}))

    class G(FakeGame):
        async def click_ui(self, at, right=False, after=0):
            self.values["state.menu"] = self.values.pop("opens", None)

        async def close_menu(self):
            self.values["state.menu"] = None

    g = G({"menu.components": [{"i": 0, "name": "OK", "at": [1, 1]}], "menu.tabs": [], "state.menu": True})
    g.settle = returns(None)
    assert call(g, "Screen.click", "OK") is None
    g.values["opens"] = True
    assert call(g, "Screen.click", "OK") == {"menu": {"type": "DialogueBox"}}
    assert call(g, "Screen.close") is None


class Mailbox(Menus, Game):
    """A mailbox of letters (id, pages, item or None, money), each opened by interacting with it."""

    LETTERS = {"Robin": (["Hey there!^Some wood.", "-Robin"], ("Wood", 50), 0), "mom2": (["Dear @, money."], None, 500)}

    def __init__(self, *ids):
        super().__init__({"game.mailbox": list(ids), "location.name": "FarmHouse", "player.mailbox_tile": [68, 16], "player.quests": [], "inventory": [],
                          "menu.type": None})
        self.walked = []

    async def read(self, what):
        box = self.values["game.mailbox"]
        self.values.update({"game.mailbox.count": len(box), "game.mailbox[0]": box[0] if box else None})
        if isinstance(what, dict) and "$data" in what:
            return {"Robin": "Hey there!...[#]A Gift From Robin"}.get(what["key"])
        return await super().read(what)

    async def go(self, target, **kw):
        self.walked.append(target)
        self.values["location.name"] = target

    async def interact(self, tiles, item=None):
        self.walked.append(tiles)
        key = self.values["game.mailbox"].pop(0)
        pages, self.held, money = self.LETTERS[key]
        self.values.update({"menu.type": "LetterViewerMenu", "menu.raw.mailTitle": key, "menu.raw.mailMessage": pages, "menu.raw.moneyIncluded": money,
                            "menu.raw.learnedRecipe": ""})

    async def _close_letter(self):
        if self.held:
            self.values["inventory"].append({"name": self.held[0], "stack": self.held[1]})
        self.values["menu.type"] = None


def test_read_mail_reads_each_letter_and_says_what_it_gave():
    g = Mailbox()
    assert call(g, "read_mail") == {"letters": [], "count": 0, "note": "no mail"} and not g.walked  # nothing to read: no walk
    g = Mailbox("Robin", "mom2")
    r = call(g, "read_mail")
    assert r == {"count": 2, "letters": [
        {"id": "Robin", "title": "A Gift From Robin", "text": "Hey there! Some wood. -Robin", "got": {"Wood": 50}},
        {"id": "mom2", "text": "Dear @, money.", "money": 500}]}
    assert g.walked == ["Farm", [(68, 16)], [(68, 16)]] and not g.values["game.mailbox"]

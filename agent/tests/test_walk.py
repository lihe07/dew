"""Walking around people, animals, and monsters, against a scripted fake game; and the guard, which runs while no script does:
its safety reflexes, decided without the agent."""

import asyncio
from types import SimpleNamespace as NS

import pytest
from stardew_agent import combat
from stardew_agent.combat import Guard
from stardew_agent.common import crowded
from stardew_agent.game import ActionError, Game
from stardew_agent.navigation import SEGMENT


class FakeDriver:
    """Answers path with `paths`, follow with the scripted `follows`, and reads from `state`."""

    def __init__(self, follows, paths=None, state=None):
        self.on_journal, self.human, self.arrived, self.sent = [], False, False, []
        self.follows = list(follows)
        self.paths = paths or (lambda op: {"path": [[2, 0]] if self.arrived else [[0, 0], [1, 0], [2, 0]], "target": op["goals"][0], "cost": 2})
        self.state = {"player.health": 100, "player.slot": 0, "player.inventory": [], "me": [0, 0], "monsters": []}
        self.state.update(state or {})

    async def read(self, what):
        if isinstance(what, dict) and "$grid" in what:  # open ground everywhere
            x, y, w, h = what["$grid"]["rect"]
            return {"x": x, "y": y, "pass": ["." * w] * h}
        if isinstance(what, dict) and "from" in what:  # a query: the guard's look for monsters finds none
            return self.state.get(what["from"], [])
        if isinstance(what, dict):
            return {k: self.state.get(k) for k in what}
        return self.state.get(what)

    async def look(self, *ops):
        self.sent.extend(ops)
        return self.paths(ops[-1])

    async def one(self, op):
        self.sent.append(op)
        if op["op"] == "follow":
            result = {"at": [1, 0], "ticks": 1, "fired": None, **self.follows.pop(0)}
            self.arrived = result["status"] == "arrived"
            return result
        if op["op"] == "path":
            return self.paths(op)
        return {"ticks": op.get("n", 1), "fired": None}

    async def run(self, *ops):
        return [await self.one(op) for op in ops]

    def ops(self, name):
        return [op for op in self.sent if op["op"] == name]


def walk(driver, **kw):
    return asyncio.run(Game(driver).go([(2, 0)], **kw)).target


def test_waits_for_a_person_then_goes_on_unless_they_stay_or_block_the_only_way():
    driver = FakeDriver([{"status": "blocked", "by": "Robin", "monster": False}, {"status": "arrived"}])
    assert walk(driver) == (2, 0)
    assert len(driver.ops("follow")) == 2
    assert any(op["op"] == "step" and op["n"] == 30 for op in driver.sent)
    driver = FakeDriver([{"status": "blocked", "by": "Robin", "monster": False}] * 9)
    with pytest.raises(ActionError, match="Robin kept standing in the way"):
        walk(driver)
    driver = FakeDriver([], paths=lambda op: None if op.get("avoid", True) else {"path": [[0, 0], [1, 0]], "target": [1, 0]})
    with pytest.raises(ActionError, match="people or animals are standing in the way"):
        walk(driver)
    assert sum(op["op"] == "step" and op["n"] == 60 for op in driver.sent) == 6


def test_monsters_in_the_way_are_fought_pushed_past_or_walked_around(monkeypatch):
    fought = []

    async def fight_off(self, g, radius, ticks):
        fought.append(ticks)

    monkeypatch.setattr(Guard, "fight_off", fight_off)
    driver = FakeDriver([{"status": "blocked", "by": "Green Slime", "monster": True}, {"status": "arrived"}],
                        state={"player.inventory": [{"kind": "Weapon"}], "monsters": [{"x": 1, "y": 0}]})
    assert walk(driver) == (2, 0) and fought == [240]  # armed: it fights
    assert all(op["n"] == SEGMENT for op in driver.ops("follow"))  # monsters about: plan again often
    driver = FakeDriver([{"status": "blocked", "by": "Bat", "monster": True}] * 3 + [{"status": "arrived"}], state={"monsters": [{"x": 1, "y": 0}]})
    assert walk(driver) == (2, 0) and fought == [240]  # unarmed: it pushes past one it can't shake
    assert [op["stop_for"] for op in driver.ops("follow")] == ["all", "all", "all", "people"]
    assert crowded([{"x": 5, "y": 5}], [], (0, 0)) == []  # groups are walked around
    tiles = crowded([{"x": 5, "y": 5}, {"x": 6, "y": 6}], [[6, 7]], (4, 4))
    assert [5, 5] in tiles and [7, 7] in tiles and [6, 7] not in tiles and [4, 4] not in tiles


def test_follows_a_moving_target_and_avoids_stuck_tiles():
    spots = [[[5, 0]], [[6, 0]], [[7, 0]]]
    driver = FakeDriver([{"status": "timeout"}, {"status": "arrived"}],
                        paths=lambda op: {"path": [[0, 0]] if op["goals"] == [[7, 0]] else [[0, 0], [1, 0]], "target": op["goals"][0]})
    assert asyncio.run(Game(driver).go(lambda: asyncio.sleep(0, spots.pop(0)), beside=True)).target == (7, 0)
    assert all(op["n"] == SEGMENT for op in driver.ops("follow"))
    driver = FakeDriver([{"status": "stuck", "at": [1, 0]}, {"status": "arrived"}])
    walk(driver)
    assert driver.ops("path")[-1]["blocked"] == [[1, 0]]


# --- the guard ------------------------------------------------------------------------------------------------


class Hurt:
    """A farmer in a fight, hurt, with or without food."""

    def __init__(self, hp, mine, food):
        self.d = NS(human=False)
        self.hp, self.mine, self.food, self.did = hp, mine, food, []
        self.guard = combat.Guard()
        self.hold_tool = lambda name: asyncio.sleep(0)

    async def read(self, what):
        if isinstance(what, dict) and "hp" in what:
            return {"free": True, "mine": self.mine, "me": [100, 100], "tile": [1, 1], "energy": 200, "hp": self.hp, "max": 100,
                    "weapon": [{"name": "Rusty Sword"}], "monsters": [{"px": 120, "py": 100}]}
        raise AssertionError(f"unexpected read {what}")

    async def inventory(self):
        return [{"name": "Carp", "healing": 10, "price": 30}] if self.food else []

    async def eat(self, name):
        self.did.append(f"eat {name}")
        self.hp = 60

    async def go(self, target):
        self.did.append(f"go to {target}")
        self.mine = None
        self.hp = 100  # out of danger: nothing close is hurting it now


async def guard(g, seconds=0.3):
    stop = asyncio.Event()
    task = asyncio.create_task(combat.keep_busy(g, stop))
    await asyncio.sleep(seconds)
    stop.set()
    return await asyncio.wait_for(task, 2)


def test_hurt_it_eats_or_without_food_leaves_the_mines(monkeypatch):
    monkeypatch.setattr(combat.Fight, "run", lambda self, radius=6, max_ticks=3600, targets=None: asyncio.sleep(0.01, {"killed": 0, "ate": []}))
    monkeypatch.setattr(combat.Fight, "walls", lambda self: asyncio.sleep(0))
    monkeypatch.setattr(combat.Fight, "look", lambda self, keys, cursor=None, ticks=1: asyncio.sleep(0, {}))
    g = Hurt(hp=20, mine=40, food=True)
    asyncio.run(guard(g))
    assert g.did[0] == "eat Carp" and "go to Mine" not in g.did
    g = Hurt(hp=20, mine=40, food=False)
    done = asyncio.run(guard(g))
    assert g.did == ["go to Mine"] and done.get("left the mine") == 1


def test_a_menu_an_action_just_opened_stays_open():
    """interact() advances plain dialogue with auto_close; it must not close the shop or chest it just opened."""
    class Menus:
        def __init__(self, kind):
            self.kind, self.closed = kind, False

        async def read(self, what):
            if isinstance(what, dict) and "root" in what:
                return {"type": self.kind, "choices": None, "root": self.kind, "held": None}
            if isinstance(what, dict) and "source" in what:
                return {"source": 1, "bin": False}
            return self.closed

    for kind in ("ShopMenu", "ItemGrabMenu", "JunimoNoteMenu", "LetterViewerMenu"):  # a scroll: v15 replaced a cc.give() mid-way; a letter: v16
        g = Game.__new__(Game)
        g.d = Menus(kind)
        async def close(discard=False, g=g):
            g.d.closed = True
        g.close_menu = close
        assert asyncio.run(g.auto_close()) is False and not g.d.closed, kind
        assert asyncio.run(g.auto_close(leftovers=True)) is True and g.d.closed, kind


def test_a_bedroom_door_that_wont_open_yet_is_a_wall_for_every_walk():
    driver = FakeDriver([{"status": "arrived"}], state={"location.actions": [{"action": "Door Maru", "x": 5, "y": 9}, {"action": "Door Robin Demetrius", "x": 8, "y": 9}],
                                                         "player.friends": [{"name": "Maru", "hearts": 0}]})
    walk(driver)
    assert all([5, 9] in op["blocked"] for op in driver.ops("path"))
    driver = FakeDriver([{"status": "arrived"}], state={"location.actions": [{"action": "Door Maru", "x": 5, "y": 9}], "player.friends": [{"name": "Maru", "hearts": 2}]})
    walk(driver)
    assert all([5, 9] not in op["blocked"] for op in driver.ops("path"))  # at 2 hearts it opens


def test_sleep_answers_its_own_question_left_open_by_an_earlier_sleep():
    from stardew_agent.rest import Rest

    class Bed(Rest):
        values = {"menu.type == 'DialogueBox' and menu.choices != null": True, "menu.text": "Go to sleep for the night?", "time.text": "7:50 pm"}
        answered = []

        async def read(self, what):
            return self.values.get(what)

        async def dialogue(self, choice=None):
            self.answered.append(choice)

    bed = Bed()
    assert asyncio.run(bed.sleep()) == {"went_to_bed": "7:50 pm"} and bed.answered == [0]

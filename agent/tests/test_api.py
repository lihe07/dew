"""The API: its methods call the right skills with the right arguments, its argument vocabulary, and the wire protocol between the
sandbox and the runner (driven with the real sandbox code under plain CPython, or a hostile fake process, so no WebAssembly is needed)."""

import asyncio
import sys
from pathlib import Path

import pytest
from conftest import FakeGame, returns, run_script
from stardew_agent import api, script, work
from stardew_agent.api import base
from stardew_agent.api.items import Item
from stardew_agent.api.people import Person
from stardew_agent.api.trade import Chest
from stardew_agent.api.where import Area, Tile
from stardew_agent.game import ActionError
from stardew_agent.navigation import Arrival
from stardew_agent.script import Context


class Recorder(FakeGame):
    """Any skill it doesn't have is recorded as (name, args), and returns returns.get(name)."""

    def __init__(self, values=None, returns=None):
        super().__init__({"time.minutes": 540, **(values or {})})
        self.did, self.returns = [], {"step": {"fired": "time"}, "go": Arrival((0, 0), person={"name": "Abigail"}), **(returns or {})}

    def __getattr__(self, name):
        async def skill(*args, **kwargs):
            self.did.append((name, *args, *kwargs.values()))
            return self.returns.get(name)
        return skill


@pytest.fixture
def ctx(monkeypatch):
    for name in ("water", "till", "plant", "pet", "gather", "fish", "fight", "descend"):
        async def skill(g, *args, _name=name, **kwargs):
            g.did.append((f"work.{_name}", *args, *kwargs.values()))
        monkeypatch.setattr(work, name, skill)
    places = [{"NameOrUniqueName": "Beach", "DisplayName": "Beach"}, {"NameOrUniqueName": "SeedShop", "DisplayName": "Pierre's General Store"}]
    return Context(Recorder({"game.locations": places}, returns={"hold": {"name": "Hoe"}, "sleep": {"woke_up": "Tue spring 4"}}))


def call(ctx, name, *args, me=None, **kwargs):
    _, cls, fn = api.lookup(name)
    return asyncio.run(fn(me or cls(), ctx, *args, **kwargs))


AREA = Area(x1=0, y1=0, x2=1, y2=0)
CHEST = Chest({"place": "Farm", "x": 64, "y": 15})


def test_each_method_calls_its_skill(ctx):
    WAIT = ("step", 6000, {"time": "time.minutes >= 570", "menu": "state.menu", "scene": "state.cutscene", "night": "state.night"})
    for name, args, kwargs, me, did in [
        ("go", ["Beach"], {}, None, ("go", "Beach")), ("go", [(3, 4)], {}, None, ("go", (3, 4))), ("go", [3, 4], {}, None, ("go", (3, 4))),
        ("go", [Tile(x=3, y=4, place="Town")], {}, None, ("go", ("Town", (3, 4)))),  # a tile elsewhere: there first
        ("go", [Person({"name": "Abigail"})], {}, None, ("go", "Abigail", True)),  # a person is followed
        ("gather", ["rocks"], {}, None, ("work.gather", {"stone", "ore", "gems"}, None, None)),  # a group stands for its kinds
        ("gather", [["weeds", "twigs"]], {"where": Area(x1=0, y1=0, x2=4, y2=4)}, None, ("work.gather", {"weeds", "twigs"}, [0, 0, 4, 4], None)),
        ("gather", [[(1, 2), Tile(x=3, y=4)]], {"tool": "pickaxe"}, None, ("work.gather", [(1, 2), (3, 4)], None, "pickaxe")),
        ("water", [], {}, None, ("work.water", None)), ("water", [AREA], {}, None, ("work.water", {(0, 0), (1, 0)})),
        ("till", [[(1, 1), (1, 1)]], {}, None, ("work.till", {(1, 1)})),
        ("plant", ["Parsnip Seeds", AREA], {}, None, ("work.plant", "Parsnip Seeds", {(0, 0), (1, 0)})),
        ("fish", [5], {}, None, ("work.fish", 5, None)), ("fish", [4], {"at": (3, 5)}, None, ("work.fish", 4, (3, 5))),
        ("wait", ["9:30 am"], {}, None, WAIT), ("wait", [], {"minutes": 30}, None, WAIT),
        ("soak", ["4:00 pm"], {}, None, ("soak", 1600)),
        ("talk", ["Robin"], {"gift": Item({"name": "Wood"})}, None, ("talk", "Robin", "Wood")),
        ("answer", [1], {}, None, ("dialogue", 1)), ("Mine.descend", [], {}, None, ("work.descend", None)), ("Quests.collect", [], {}, None, ("collect_rewards",)),
        ("Item.ship", [3], {}, Item({"name": "Carp (silver)"}), ("ship", "Carp (silver)", 3)),
        ("Item.give", ["Robin"], {}, Item({"name": "Wood"}), ("talk", "Robin", "Wood")),
        ("Chest.put", ["Wood", 5], {}, CHEST, ("container", "put", "Wood", 5)),
        ("Chest.take", [], {}, CHEST, ("open_chest", "Farm", (64, 15))),  # that chest, not the nearest
        ("Screen.interact", [[(5, 6)]], {}, None, ("interact", [(5, 6)], None)),
    ]:
        ctx.game.did.clear()
        call(ctx, name, *args, me=me, **kwargs)
        assert did in ctx.game.did, (name, ctx.game.did)


def test_place_names_ignore_case_and_a_wrong_one_says_the_nearest(ctx):
    with pytest.raises(ActionError, match=r"no place is called \"Pierre's\"; did you mean: SeedShop \(Pierre's General Store\)"):
        call(ctx, "go", "Pierre's")
    assert str(call(ctx, "Places.get", "SeedShop")) == "SeedShop (Pierre's General Store)"
    assert call(ctx, "Places.get", "seedshop").f["name"] == "SeedShop" and call(ctx, "Places.get", "BEACH").f["name"] == "Beach"
    assert call(ctx, "Places.get", "pierre's general store").f["name"] == "SeedShop"  # a title only one place has
    assert call(ctx, "Places.get", "PierresGeneralStore").f["name"] == "SeedShop"  # the title without spaces: v21's "CindersapForest"
    with pytest.raises(ActionError, match="no place is called 'home'"):
        call(ctx, "Places.get", "home")
    # safety lets cures run, home by any case
    assert api.recovers("Item.eat", {"of": "Salad"}) and api.recovers("sleep", {}) and api.recovers("go", {"target": "farm"})
    assert not api.recovers("go", {"target": "Mine"}) and not api.recovers("go", {"target": [1, 2]}) and not api.recovers("fish", {})
    with pytest.raises(ActionError, match="SeedShop is in SeedShop, and you're in Farm"):  # a shop works only where it is
        call(ctx, "Shop.buy", "Parsnip Seeds", me=api.trade.Shop({"place": "SeedShop", "name": "SeedShop", "x": 4, "y": 19}))


def test_sleep_and_a_profession_choice_end_the_day_and_raw_input_is_limited(ctx, monkeypatch):
    from stardew_agent import work

    evenings = []

    async def evening(g, until, keep):  # an early night clears the farm first (refusing cost a turn each time: v24, eight times)
        evenings.append((until, keep))
        g.values["time.clock"] = until  # the clearing ran to 9pm
        return {"cleared": 12, "got": {"Wood": 9}}

    monkeypatch.setattr(work, "evening", evening)
    out = call(ctx, "sleep")  # 9am with 200 energy: the evening's clearing, then bed
    assert ctx.finished and evenings == [(2100, 67.5)] and out["evening"] == {"cleared": 12, "got": {"Wood": 9}}
    ctx.finished = False
    ctx.game.values["time.clock"] = 900
    call(ctx, "sleep", force=True)  # force doesn't skip it before 6pm
    assert len(evenings) == 2
    ctx.finished = False

    async def stops_early(g, until, keep):  # the farm's pace stopped the clearing at 11:40am: not bed yet
        g.values["time.clock"] = 1140
        return {"cleared": 58, "got": {"Wood": 95}}

    monkeypatch.setattr(work, "evening", stops_early)
    ctx.game.values["time.clock"] = 900
    with pytest.raises(ActionError, match="not sleeping yet: cleared 58 on the farm before bed"):
        call(ctx, "sleep")
    assert not ctx.finished
    ctx.game.values.update({"player.energy": 40, "time.clock": 1410, "time.text": "2:10 pm", "player.money": 400})  # tired, no food
    with pytest.raises(ActionError, match="energy is low .40., but that only stops tool work. With 400g, buy food"):
        call(ctx, "sleep")  # v28 went to bed at 2:10pm: low energy stops tool work, not the day
    assert not ctx.finished
    ctx.game.values["time.clock"] = 1800
    call(ctx, "sleep")  # from 6pm, tired is bedtime
    assert ctx.finished
    ctx.finished = False
    monkeypatch.setattr(work, "evening", evening)
    ctx.finished = False
    ctx.game.values["time.clock"] = 2030
    call(ctx, "sleep", force=True)  # from 8pm it does
    assert ctx.finished and len(evenings) == 2
    ctx.finished = False
    ctx.game.values.update({"time.clock": 1900, "player.energy": 40, "inventory": [{"name": "Salmonberry", "energy": 25, "price": 5, "stack": 2, "quality": 0}]})
    call(ctx, "sleep")  # tired, but there's food: the evening (which eats it) first
    assert len(evenings) == 3
    ctx.finished = False
    ctx.game.values.update({"time.clock": 1900, "inventory": []})
    call(ctx, "sleep")  # tired, and nothing to eat: straight to bed
    assert ctx.finished and len(evenings) == 3
    ctx.finished = False
    ctx.game.values.update({"time.clock": 2200})  # late enough
    call(ctx, "sleep")
    assert ctx.finished
    ctx.finished, ctx.today = False, 5
    ctx.game.values.update({"time.total": 6, "time.clock": 600})  # the night already passed: don't sleep the next day away
    assert call(ctx, "sleep", force=True) == {"went_to_bed": "earlier: the night has passed"} and ctx.finished
    ctx.finished = False
    ctx.game.values["menu.type"] = "LevelUpMenu"
    ctx.game.returns["choose_profession"] = {"woke_up": "Tue spring 4", "notes": []}
    call(ctx, "answer", 1)
    assert ctx.finished and ctx.last_night["chose"] == "option 1"
    ran = []
    ctx.game.d.run = lambda *ops: returns(None)(ran.append(ops))
    call(ctx, "Screen.raw", [{"op": "step", "n": 5000}, {"op": "input", "tile": [1, 2]}])
    assert ran[0] == ({"op": "step", "n": 1200}, {"op": "input", "cursor": {"tile": [1, 2]}}) and ran[1][0]["buttons"] == []
    with pytest.raises(ActionError, match="only allows"):
        call(ctx, "Screen.raw", [{"op": "cheat"}])


def test_bad_arguments_are_explained_and_clock_times_are_read(ctx):
    for name, args, kwargs, error, match in [
        ("till", [[0, 0, 1]], {}, TypeError, r"each tile must be"), ("till", [Tile(x=1, y=1, place="Town")], {}, ActionError, "those tiles are in Town, and you're in Farm"),
        ("water", [Area(x1=0, y1=0, x2=100, y2=100)], {}, ActionError, "too large"), ("gather", ["dragons"], {}, TypeError, "gather takes kinds from"),
        ("fish", [50], {}, ActionError, "casts must be from 1 to 20"), ("go", [5], {}, TypeError, "where must be"),
        ("wait", [], {}, TypeError, "wait takes until"), ("wait", ["noon"], {}, ActionError, "not a time"),
        ("answer", [1.5], {}, TypeError, "answer takes"), ("talk", [3], {}, TypeError, "who must be text"),
        ("guard", [], {"flee_below": 1.5}, ActionError, "flee_below must be from 0 to 0.9, not 1.5"), ("guard", [], {"flee_below": "half"}, TypeError, "flee_below is a fraction"),
    ]:
        with pytest.raises(error, match=match):
            call(ctx, name, *args, **kwargs)
    assert not [d for d in ctx.game.did if d[0] != "ready"]
    for text, clock in [("9:00 am", 900), ("9am", 900), ("11pm", 2300), ("21:30", 2130), ("2300", 2300), ("1am", 2500), (1350, 1350)]:
        assert base.until(text) == clock, text


def test_records_come_back_from_the_wire_as_their_class():
    made = base.record({"$": "Chest", "ref": {"place": "Farm", "x": 1, "y": 2}, "f": {"ref": "not a keyword", "x": 1}})
    assert isinstance(made, Chest) and made.ref["place"] == "Farm" and made.f["ref"] == "not a keyword"
    assert base.record({"$": "Farmer", "ref": {}, "f": {}}) == {"$": "Farmer", "ref": {}, "f": {}}  # a live object isn't a record
    assert base.record({"$": "Nope", "ref": {}, "f": {}}) == {"$": "Nope", "ref": {}, "f": {}}


# --- the wire protocol, end to end ---------------------------------------------------------------------------


@pytest.fixture
def cpython(monkeypatch):
    """Scripts run in the real sandbox code under this Python, not WebAssembly."""
    child = Path(script.__file__).parent / "sandbox_child.py"
    monkeypatch.setattr(script, "_COMMAND", [sys.executable, "-I", str(child)])


def test_records_cross_both_ways_and_print_what_you_can_read(cpython, make_runner, acts):
    values = {"location.object_rows": [{"x": 64, "y": 15, "name": "Chest", "Items": [{"name": "Wood", "stack": 9}, None]}],
              "player.friends": [{"name": "Abigail", "hearts": 2, "location": "Town", "x": 5, "y": 6}], "player.money": 1840, "player.free_slots": 0,
              "inventory": [{"name": "Carp", "stack": 3, "price": 30, "energy": 13, "category": -4}, {"name": "Wood", "stack": 50, "price": 2}]}
    r, _ = make_runner(values=values)
    source = ("c = here.chests[0]\nprint(c, c.items, c.tile, c.tile == Tile(64, 15, 'Farm'))\nc.take(c.items[0], 2)\n"
              "a = people['Abigail']\nprint(a.hearts, a.tile)\ngo(a)\ngo([a.tile, (1, 2)])\n"
              "a = Area(0, 0, 2, 1, 'Farm')\nprint(len(a), a.center, (1, 1) in a, Tile(3, 0) in a, list(a)[:2])\n"
              "x, y = Tile(3, 4)\nprint(x + y, {Tile(1, 2), Tile(1, 2)}, Tile(1, 2).tile)\n"
              "print(Tile(3, 4) == (3, 4), Tile(3, 4, 'Farm') == Tile(3, 4), (3, 4) in {Tile(3, 4)}, Tile(3, 4, 'Farm') == Tile(3, 4, 'Town'))\n"
              "print(backpack.items[0])\nprint(backpack)\nprint(farmer)\nprint(screen)\n"
              "print('price' in dir(backpack.items[0]), 'eat' in dir(backpack.items[0]), 'energy' in dir(farmer))\n"
              "help(go)\nhelp(backpack)\nhelp(screen.click)")
    why = asyncio.run(run_script(r, source, timeout=8))
    assert why == ["the script ended"]
    printed = [t.removeprefix("printed: ") for t in r.trace if t.startswith("printed: ")]
    assert printed[:5] == ["Chest(name='Chest', x=64, y=15, items=[Wood x9]) [Item(name='Wood', count=9)] Tile(64, 15, 'Farm') True", "2 Tile(5, 6, 'Town')",
                           "6 Tile(1, 0, 'Farm') True False [Tile(0, 0, 'Farm'), Tile(1, 0, 'Farm')]", "7 {Tile(1, 2)} Tile(1, 2)", "True True True False"]
    assert acts.log == [("Chest.take", {"item": "Wood: x9", "count": 2}), ("go", {"target": "Abigail"}), ("go", {"target": ["(5,6)", [1, 2]]})]
    assert printed[5].startswith("Item(name='Carp', count=3, price=30, ") and "energy=13" in printed[5]
    assert printed[6] == "backpack(free=0, full=True, 2: Carp x3, Wood x50)"
    assert printed[7].startswith("farmer(energy=") and "money=1840" in printed[7] and "place='Farm'" in printed[7]
    assert printed[8].startswith("screen(calls: look(), ") and printed[9] == "True True True"
    said = "\n".join(r.trace)
    assert "printed: go(target, y=None): Walk to a place" in said and "Backpack: What you carry" in said and "fields: items, food" in said
    assert "screen.click(target, right=False): Click a menu component" in said


# --- a compromised script process: whatever it sends, the agent's side stays safe ------------------------


def hostile(monkeypatch, tmp_path, body: str):
    """Run this Python as the 'script process' instead of the sandbox child."""
    child = tmp_path / "hostile.py"
    child.write_text("import json, sys, time\nsys.stdin.readline()\n" + body)
    monkeypatch.setattr(script, "_COMMAND", [sys.executable, "-I", str(child)])


def test_a_flooding_process_is_cut_off(make_runner, acts, monkeypatch, tmp_path):
    hostile(monkeypatch, tmp_path, "for _ in range(20000):\n    print(json.dumps({'call': 'Farmer.money', 'args': []}), flush=True)\ntime.sleep(30)\n")
    r, _ = make_runner()
    r.max_seconds = 2  # one which stops reading
    why = asyncio.run(run_script(r, "farmer.money", timeout=10))
    assert why and why[0].startswith("the script was ended")
    for size, limit in [(10, f"{script.MAX_LOGS} lines"), (9000, f"{script.MAX_LOG_CHARS} characters")]:
        hostile(monkeypatch, tmp_path, f"for _ in range(100000):\n    print(json.dumps({{'log': 'x' * {size}}}), flush=True)\n")
        r, _ = make_runner()
        why = asyncio.run(run_script(r, "farmer.money", timeout=10))
        assert why == [f"the script was ended: it logged over {limit}"]
        assert len(r.trace) <= script.MAX_LOGS + 2 and all(len(t) < script.MAX_LOG_TEXT + 50 for t in r.trace)


def test_malformed_messages_end_the_script_with_a_reason(make_runner, acts, monkeypatch, tmp_path):
    for message in ["[1]", "5", "null", "[" * 100000 + "]" * 100000, '{"call": "Backpack.bogus"}', '{"call": "Chest.put", "self": 5, "args": ["Wood"]}']:
        hostile(monkeypatch, tmp_path, f"print({message!r}, flush=True)\ntime.sleep(5)\n")
        r, _ = make_runner()
        why = asyncio.run(run_script(r, "farmer.money", timeout=8))
        assert why and why[0].startswith("the script was ended") and "without saying how" not in why[0], message[:20]
    hostile(monkeypatch, tmp_path, "print(json.dumps({'error': 'A' * 900000, 'message': 'B' * 900000, 'line': 'x'}), flush=True)\n")
    r, _ = make_runner()
    why = asyncio.run(run_script(r, "farmer.money", timeout=8))
    assert len(why[0]) < script.MAX_TEXT + 60  # long text from the process is cut


def test_the_map_shows_items_on_the_ground():
    from stardew_agent import look

    empty = ["terrain", "objects", "clumps", "bushes", "buildings", "furniture", "exits", "actions", "ladders", "npcs", "monsters", "animals"]

    class Game:
        async def read(self, what):
            if isinstance(what, list):
                return [[5, 5], [20, 20]]  # the farmer's tile, the location's size
            if "grid" in what:
                return {"grid": {"pass": ["." * 7] * 7, "water": ["0" * 7] * 7}, "place": "Farm", **{k: [] for k in empty},
                        "drops": [{"itemId": "(O)378", "Chunks[0].position": [6 * 64 + 10, 4 * 64]}, {"itemId": "(O)390", "Chunks[0].position": [100 * 64, 0]}]}
            return {i: {"name": "Copper Ore"} for i in what}  # the drops' names

    m = asyncio.run(look.tile_map(Game(), 3))
    assert m["map"].splitlines()[2 + 4 - 2][5 + 6 - 2] == "i"  # past the two ruler lines and the row number
    assert m["notable"] == ["Copper Ore on the ground (6,4)"] and "i item on the ground" in m["legend"]


def test_clearing_the_farm_keeps_energy_for_the_rest_of_the_day():
    from stardew_agent.work import reserve

    # v16 cleared with all 270 by 10:30am and slept: half of max energy, times the share of the day (6am to midnight) left
    assert [reserve(c, 270) for c in (600, 1000, 1800, 2100, 2400, 2530)] == [135, 105, 45, 22, 0, 0]


def test_descend_digs_for_the_ladder_a_few_rocks_at_a_time_not_the_whole_floor(monkeypatch):
    import asyncio

    from stardew_agent import work

    rocks = {(x, 5): {"kind": "stone"} for x in range(1, 21)}
    broken = []

    class Floor:
        async def read(self, what):
            if what == "location.ladders":  # the ladder shows once 5 rocks are broken
                return [{"kind": "down", "x": 9, "y": 9}] if len(broken) >= 5 else []
            if what == "player.tile":
                return [0, 5]
            return []

    async def scan(g, wanted, area=None):
        return {t: v for t, v in rocks.items() if t not in broken}

    async def gather(g, targets, area=None, tool=None):
        broken.extend(targets)
        return {"done": len(targets)}

    monkeypatch.setattr(work, "scan", scan)
    monkeypatch.setattr(work, "gather", gather)
    ways = asyncio.run(work.dig_for_ladder(Floor()))
    assert ways == [{"kind": "down", "x": 9, "y": 9}]
    assert broken == [(x, 5) for x in range(1, 7)]  # the nearest, three at a time, and no more once the ladder showed


def test_loose_kind_names_mean_the_kind():
    from stardew_agent import work

    # agents failed 28 scripts in five runs on these
    assert [work.kind_of(n, work.KINDS) for n in ("tree", "stones", "stump", "weed", "Saplings", "dig spot", "rock", "dragons")] == [
        "trees", "stone", "stumps", "weeds", "saplings", "dig_spots", "rocks", None]


def test_find_without_a_kind_looks_at_every_kind_and_click_n_answers_a_question(ctx, monkeypatch):
    """here.find(name="Barrel") and here.find() failed v24's scripts (missing kind), and so did screen.click(0) on a question."""
    from stardew_agent import look

    async def rows(g, kind, name=None):
        found = {"objects": [{"text": "Barrel", "x": 5, "y": 5}], "forage": [{"text": "Leek", "x": 2, "y": 2}]}.get(kind, [])
        return [r for r in found if name is None or name.lower() in r["text"].lower()]

    monkeypatch.setattr(look, "find_rows", rows)
    ctx.game.values.update({"location.name": "Farm", "player.tile": [1, 2]})
    assert [t.f["name"] for t in call(ctx, "Here.find")] == ["Leek", "Barrel"]  # every kind, nearest first
    _, cls, fn = api.lookup("Here.find")
    assert [t.f["name"] for t in asyncio.run(fn(cls(), ctx, name="barrel"))] == ["Barrel"]
    answered = []

    async def dialogue(choice=None):
        answered.append(choice)

    ctx.game.values.update({"menu.components": [], "menu.tabs": [], "menu.type": "DialogueBox", "menu.choices": ["Yes", "No"]})
    ctx.game.dialogue = dialogue
    call(ctx, "Screen.click", 0)
    assert answered == [0]

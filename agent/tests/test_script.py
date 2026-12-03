"""Scripts: the SDK, the judge, exceptions, WebAssembly isolation, and the runner, with fake actions and a fake judge."""

import asyncio
import json
import re

import pytest
from conftest import judge, last_text, names, needs_wasm, play, reply, returns, run_call, run_script, until
from stardew_agent import look, script, vision
from stardew_agent.script import Rejected, failure, interruption, vet

pytestmark = needs_wasm


def text(r):
    return "\n".join(r.trace)


def test_calls_reach_their_actions_and_fields_read_live(make_runner, acts):
    acts.data["fish"] = {"caught": 2, "fish": ["Carp", "Sunfish"]}
    values = {"player.money": 1840, "time.clock": 1430, "location.name": "Beach", "location.npcs": [{"name": "Willy"}], "player.free_slots": 0,
              "location.object_rows": [{"x": 64, "y": 15, "name": "Chest", "Items": [{"name": "Wood", "stack": 9}]}],
              "inventory": [{"name": "Carp", "stack": 3, "price": 30, "energy": 13, "category": -4}, {"name": "Wood", "stack": 50, "price": 2}]}
    r, _ = make_runner(values=values)
    source = ("go('Beach')\ngo((3, 4))\nwater(Area(0, 0, 2, 2))\nplant('Parsnip Seeds', [Tile(1, 1), (2, 1)])\ngot = fish(5)\nwait(minutes=30)\n"
              "talk('Robin', gift='Wood')\ntalk({'Haley', 'Alex'}, gift='Daffodil')\nanswer(1)\nscreen.raw([{'op': 'step', 'n': 5}])\n"
              "here.chests[0].put('Wood', 5)\nbackpack['Carp'].ship()\n"  # methods of a record act through its reference
              "print(got['caught'], farmer.money, day.time, day.minutes_left, here.name, here.people)\n"
              "print([f.name for f in backpack.fish], [f.name for f in backpack.food], backpack.free, backpack.full, backpack.items[1].count, len(backpack))")
    why = asyncio.run(run_script(r, source))
    assert why == ["the script ended"] and acts.log == [
        ("go", {"target": "Beach"}), ("go", {"target": [3, 4]}), ("water", {"where": "(0,0)-(2,2)"}),
        ("plant", {"item": "Parsnip Seeds", "where": ["(1,1)", [2, 1]]}), ("fish", {"casts": 5}), ("wait", {"minutes": 30}),
        ("talk", {"who": "Robin", "gift": "Wood"}), ("talk", {"who": ["Alex", "Haley"], "gift": "Daffodil"}), ("answer", {"choice": 1}),
        ("Screen.raw", {"ops": [{"op": "step", "n": 5}]}), ("Chest.put", {"item": "Wood", "count": 5}), ("Item.ship", {"of": "Carp"})]
    assert "printed: 2 1840 1430 690 Beach [Person(name='Willy', met=False)]" in r.trace and "printed: ['Carp'] ['Carp'] 0 True 50 2" in r.trace


def test_scripts_are_ordinary_python_and_what_isnt_is_rejected(make_runner, acts, monkeypatch):
    source = ("import json, math, itertools\nclass Plan:\n    steps = 2\nmatch Plan.steps:\n    case 2:\n        print(json.dumps({'k': math.floor(2.5)}))\n"
              "print(sum(x for x in range(4)), list(itertools.islice(range(9), 2)))\nwith open('/lib/python3.15/os.py') as f:\n    print(f.readline()[:3])\n"
              "try:\n    fish(3, 4, 5)\nexcept TypeError as e:\n    print('wrong:', e)\nwait(1, 2, 3)")
    r, _ = make_runner()
    why = asyncio.run(run_script(r, source, timeout=8))
    assert 'printed: {"k": 2}' in r.trace and "printed: 6 [0, 1]" in r.trace and any(t.startswith("printed: wrong:") for t in r.trace)
    assert not acts.log and why == ["the script raised TypeError at line 14"]
    for source, reason in [("x = [", "line 1: SyntaxError"), ("if True:\nprint(1)", "line 2: SyntaxError"), ("x = 1\n" * 5000, "longer than 20000")]:
        with pytest.raises(Rejected, match=re.escape(reason)):
            vet(source)
    monkeypatch.setattr(script.wasm_host, "WASM", script.wasm_host.ROOT / "missing.wasm")
    r, _ = make_runner()
    with pytest.raises(Rejected, match="just setup-wasm"):  # without WebAssembly, scripts are refused
        asyncio.run(r.run("print(1)", "test"))


def test_check_and_pick_ask_the_judge(make_runner, acts):
    values = {"inventory": [{"name": "Carp", "stack": 3, "price": 30, "energy": 13}, {"name": "Salad", "stack": 1, "price": 110, "energy": 113}],
              "menu.choices": ["Sure, I'll help", "Not now"]}
    answers = [("case0", 0.9), ("case1", 0.8), ("case1", 0.9), ("case0", 0.9), ("none", 0.8), ("case0", 0.4), ("case0", 0.2)]
    r, ctx = make_runner(values=values, decide=judge(*answers))
    source = ("pick('the cheapest food', backpack.food).eat()\nanswer('agree to help')\nanswer(choice='not now')\n"
              "if check('it is raining'):\n    fish()\nif check('the soil is dry'):\n    water()\n"
              "try:\n    check('a festival is on')\nexcept Unsure as e:\n    print('unsure:', e)\npick('anyone', ['Robin', 'Pam'])")
    why = asyncio.run(run_script(r, source))
    assert acts.log == [("Item.eat", {"of": "Carp"}), ("answer", {"choice": 1}), ("answer", {"choice": 1}), ("fish", {})]
    assert ctx.decide.asked[0] == {"case0": "Carp: x3, 30g, +13 energy", "case1": "Salad: x1, 110g, +113 energy", "none": script.NONE}
    assert ctx.decide.states[0]["choosing"] == "the cheapest food"
    assert ctx.decide.asked[3] == {"case0": "it is raining", "none": script.NONE}
    assert "printed: unsure: 'a festival is on' (confidence 0.40)" in r.trace
    assert why == ["the script raised Unsure at line 12"] and "Unsure: 'anyone' (confidence 0.20)\n  at line 12: pick('anyone', ['Robin', 'Pam'])" in text(r)


def test_errors_become_exceptions_caught_or_not(make_runner, acts):
    for reason, kind in [
        ("the way to Mountain is closed: the bridge is out", script.Closed), ("Robin isn't around today", script.Closed),
        ("40x Parsnip Seeds costs 800g but you have 500g", script.NotEnough), ("your inventory is full", script.NotEnough),
        ("you don't have 'Salad'", script.NotEnough), ("the chest is empty", script.NotEnough),
        ("couldn't reach the shop counter: the way kept being blocked", script.Unreachable), ("no walking route from Farm to 'Moon'", script.Unreachable),
        ("Carp can't be shipped", script.ActionFailed),
    ]:
        assert type(failure(reason)) is kind and failure(reason).reason == reason, reason
    asked = interruption("a menu needs your attention (DialogueBox)", ["Yes", "No"])
    assert type(asked) is script.Question and asked.choices == ["Yes", "No"]
    assert type(interruption("a minigame is running (FishingGame)", None)) is script.Cutscene
    acts.errors["talk"] = "Robin isn't around today"
    r, _ = make_runner()
    why = asyncio.run(run_script(r, "try:\n    talk('Robin')\nexcept Closed as e:\n    print('closed:', e.reason)\n    go('Town')\n    talk('Robin')\nfish()"))
    assert names(acts) == ["talk", "go", "talk"] and why == ["the script raised Closed at line 6"]
    assert "printed: closed: Robin isn't around today" in r.trace
    assert any(" talk " in t and " — " in t for t in r.trace)  # a failed action: the reason after a dash
    assert "Closed: Robin isn't around today\n  at line 6: talk('Robin')" in text(r)


def test_danger_is_raised_between_calls_and_mid_action(make_runner, acts):
    r, _ = make_runner(values={"player.health": 25, "inventory": [{"name": "Salad", "stack": 1, "energy": 113}]})
    why = asyncio.run(run_script(r, "try:\n    mine.descend()\nexcept LowHealth:\n    backpack['Salad'].eat()\n    go('Farm')"))
    assert names(acts) == ["Item.eat", "go"] and why == ["the script ended"]

    r, ctx = make_runner(values={"time.clock": 2345})  # the time to go home is computed once
    ctx.game.minutes = lambda target: asyncio.sleep(0, 90 if target == "home" else None)
    acts.log.clear()
    why = asyncio.run(run_script(r, "try:\n    fish()\nexcept TimeToGoHome as e:\n    print(e.minutes_home, e.minutes_left)\n    go('Farm')\n    sleep()"))
    assert "printed: 90 135" in r.trace and names(acts) == ["go", "sleep"] and why == ["the script ended"]

    acts.log.clear()
    acts.seconds["fish"] = 3
    acts.checks.append(lambda name: acts.log and acts.seconds.update(fish=0.01))  # the second fish is quick
    r, ctx = make_runner()

    async def tire():
        await until(lambda: r.current is not None)
        ctx.game.values["player.energy"] = 10

    why = asyncio.run(run_script(r, "try:\n    fish(20)\nexcept LowEnergy as e:\n    print('tired', e)\nfish(20)", timeout=4, during=tire))
    tired = next(t for t in r.trace if t.startswith("printed: tired energy is low (10)"))
    assert "the day isn't over" in tired and ctx.game.released  # not a reason to go to bed
    assert names(acts) == ["fish", "fish"] and why == ["the script ended"]  # raised once, then the script went on


def test_idle_work_runs_while_no_script_does(make_runner, acts):
    events, stops = [], []

    async def idle(stop):
        events.append("idle")
        stops.append(stop)
        await stop.wait()
        events.append("stopped")
        return {"killed": 1, "ticks": 40}

    acts.checks.append(lambda name: events.append(name) or (stops and stops[-1].is_set()) or events.append("NOT STOPPED"))
    r, _ = make_runner(idle=idle)

    async def go():
        r.start()
        await until(lambda: events == ["idle"])
        await r.run("fish()", "test")
        await until(lambda: events.count("idle") == 2)
        trace = r.take()[0]
        await r.halt("test over")
        return trace

    trace = asyncio.run(go())
    assert events[:3] == ["idle", "stopped", "fish"] and "NOT STOPPED" not in events
    assert "while idle: killed 1" in trace


def test_the_agent_gets_rejections_and_wake_ups_with_what_it_looked_at(make_agent, acts, monkeypatch):
    monkeypatch.setattr(look, "tile_map", lambda g, radius, center: returns({"location": "Farm", "map": f"radius {radius}: @..~"})())
    monkeypatch.setattr(vision, "capture", returns(("IMG", {"scale": 0.5, "cropped": False})))
    acts.seconds["Mine.descend"] = 0.3
    source = "print(here.map(8))\nscreen.shot(radius=6)\ntry:\n    here.find('dragons')\nexcept TypeError as e:\n    print('no:', e)\nmine.descend()\nprint('done')"
    b, ctx, sent = make_agent([reply(run_call("x = [")), reply(run_call(source, id="c2"))])
    asyncio.run(play(b))
    assert "run rejected, nothing changed: line 1: SyntaxError" in json.dumps(sent[1].messages[-1]["content"])
    woken = last_text(sent[2])
    assert "printed: location: Farm\nmap: radius 8: @..~" in woken and "printed: no: find's kind is one of" in woken
    assert "09:00 mine.descend\nprinted: done" in woken and "Woken because: the script ended" in woken and names(acts) == ["Mine.descend"]
    assert [c["source"]["data"] for c in sent[2].messages[-1]["content"] if c["type"] == "image"] == ["IMG"] and ctx.shot["scale"] == 0.5


# --- WebAssembly isolation -----------------------------------------------------------------------------------


ESCAPES = {  # nothing in Python stops these; WebAssembly does
    "a host file": "open('/home')", "a file by its real path": "open(__import__('os').path.expanduser('~/.bashrc'))",
    "the project": "open('/../../agent/pyproject.toml')", "up from the stdlib": "open('/lib/../../../etc/passwd')",
    "writing the stdlib": "open('/lib/python3.15/new.py', 'w').write('x')", "the environment": "__import__('os').environ['HOME']",
    "a socket": "__import__('socket').create_connection(('1.1.1.1', 80), timeout=2)", "a process": "__import__('subprocess').run(['ls'])",
    "forking": "__import__('os').fork()", "ctypes": "__import__('ctypes').CDLL(None)",
}


def test_the_guest_cant_reach_the_host(make_runner, acts):
    probe = "results = {}\n" + "".join(
        f"try:\n    {code}\n    results[{name!r}] = 'ALLOWED'\nexcept BaseException as ex:\n    results[{name!r}] = type(ex).__name__\n" for name, code in ESCAPES.items()
    ) + "print(results)"
    r, _ = make_runner()
    assert asyncio.run(run_script(r, probe, timeout=10)) == ["the script ended"]
    assert "ALLOWED" not in text(r) and all(name in text(r) for name in ESCAPES), text(r)


def test_runaway_scripts_are_ended_but_waiting_costs_no_fuel(make_runner, acts):
    busy = "the script used too much computation (a busy loop?)"
    for source, why in [("x = 'x' * 10**9", "the script raised MemoryError at line 1"), ("x = 10**10**8", busy), ("x = sum(range(10**12))", busy),
                        ("n = 0\nwhile True:\n    try:\n        n += 1\n    except BaseException:\n        pass", busy), ("fish()\nfish()", "the script ended")]:
        acts.seconds["fish"] = 1
        r, _ = make_runner()
        r.limits["fuel"] = 5_000_000_000
        assert asyncio.run(run_script(r, source, timeout=10)) == [why], source


def test_a_stopped_or_hung_script_is_gone_and_gets_nothing_more_done(make_runner, acts, monkeypatch):
    monkeypatch.setattr(script, "REPLACE_GRACE", 0)  # replaced at once here; the grace has its own test
    acts.seconds["Mine.descend"] = 0.5
    r, _ = make_runner()
    said = []

    async def replace():  # a new run replaces the old, which can't catch being stopped
        await until(lambda: r.current is not None)
        old = r.script
        said.append(await r.run("fish()", "new", 1))
        await until(lambda: r.script is None and r.current is None and old.done.is_set())
        assert old.proc.returncode is not None  # its process is gone

    why = asyncio.run(run_script(r, "try:\n    mine.descend()\n    mine.descend()\nexcept Exception:\n    print('caught it')\nfight()", during=replace))
    assert said[0].startswith("stopped the script that was running (test, at line 2, in #1 Mine.descend): slot 1 replaces")
    assert names(acts) == ["Mine.descend", "fish"] and "printed: caught it" not in r.trace
    assert any("the script stopped at line" in t for t in r.trace) and why == ["the script ended"]

    async def ask():
        stale = script.Script("here.shop.stock()", "old", [], stopped="a new script replaced it")
        for message in ({"call": "Shop.stock", "self": {"place": "Farm"}}, {"call": "Farmer.money"}, {"call": "go", "args": ["Town"]}, {"call": "check", "args": ["x"]}):
            with pytest.raises(script.Stopped):
                await r._sdk(stale, message)

    asyncio.run(ask())
    assert names(acts) == ["Mine.descend", "fish"]
    acts.seconds["fish"] = 30
    r, ctx = make_runner()
    r.max_seconds = 1.5  # the wall clock ends a hung action
    why = asyncio.run(run_script(r, "fish()", timeout=8))
    assert why == ["the script was ended: it ran over 0 minutes, so its action was stopped"] and ctx.game.released
    assert any("stopped partway" in t for t in r.trace)


def test_a_print_waits_for_the_next_wake_up(make_runner, acts):
    """v16 woke the agent 23 times in a day for printed progress: a print no longer wakes it; it comes with the script's end."""
    acts.seconds["fish"] = 0.3
    r, _ = make_runner()

    async def go():
        r.start()
        await r.run("print('a treasure chest!')\nfish(3)\nprint('later')", "test")
        await until(lambda: r.script is None, 3)
        trace, _, why = r.take()
        await r.halt("test over")
        return trace, why

    trace, why = asyncio.run(go())
    assert "printed: a treasure chest!" in trace and "printed: later" in trace
    assert not any("sent messages" in w for w in why)  # one wake-up, for the end


def test_idle_time_is_counted_by_cause(make_runner, acts):
    acts.seconds["fish"] = 0.6
    r, ctx = make_runner()

    async def go():
        r.start()
        await asyncio.sleep(0.1)
        ctx.game.values["time.clock"] = 940  # 40 game minutes waited on the agent before the first script
        await r.run("fish(3)", "test")
        await until(lambda: r._why)
        _, _, why = r.take()
        running = r.script is not None
        await until(lambda: r.script is None, 3)
        await r.halt("test over")
        return why, running

    why, running = asyncio.run(go())
    assert why == ["the script ended"]
    assert r.idle_time.minutes == 40 and r.idle_time.seconds > 0
    assert r.idle_time.by_cause == {"morning": 40} and r.idle_cause == "after_end"  # before the first script; then it ended


def test_scripts_queue_in_three_slots_and_their_line_is_followed(make_runner, acts):
    acts.seconds["Mine.descend"] = 0.3
    r, _ = make_runner()
    seen = set()

    async def go():
        assert await r.run("mine.descend()", "first") == "started"
        assert await r.run("fish()", "second") == "queued in slot 2"
        assert await r.run("fish()", "third") == "queued in slot 3"
        with pytest.raises(Rejected, match="full"):
            await r.run("fish()", "fourth")
        assert (await r.drop(3)).startswith("dropped slot 3")
        await until(lambda: "fish" in names(acts) and r.script is None)

    asyncio.run(go())
    assert names(acts) == ["Mine.descend", "fish"]  # the second started on its own when the first ended
    r, _ = make_runner()

    async def watch():
        while r.script is not None:
            seen.add(r.script.line)
            await asyncio.sleep(0.02)

    asyncio.run(run_script(r, "n = 0\nwhile n < 1_000_000:\n    n += 1\nfarmer.money", timeout=20, during=watch))
    assert seen & {2, 3}  # the line is followed in pure Python too: inside the loop, before any SDK call


@needs_wasm
def test_lookups_have_a_dicts_get(make_runner):
    """backpack.get(...) failed 9 scripts in five runs: a lookup takes it like a dict, with a default when there's none."""
    r, _ = make_runner({"inventory": [{"id": "Leek", "name": "Leek", "stack": 2, "quality": 0, "slot": 0, "tool": False}]})
    why = asyncio.run(run_script(r, "print(backpack.get('Leek').count, backpack.get('Parsnip'), backpack.get('Parsnip', 0))"))
    assert why == ["the script ended"]
    assert "printed: 2 None 0" in r.trace


@needs_wasm
def test_with_until_stops_the_block_at_a_safe_point_and_goes_on_after_it(make_runner, acts):
    """with until(...): a loop of actions ends when the condition comes true, mid-action at its safe point or before the next;
    the script carries on after the block. An outer block's stop leaves the inner block too."""
    acts.seconds["fish"] = 0.15
    r, ctx = make_runner()

    async def tire():
        await asyncio.sleep(0.5)
        ctx.game.values["player.energy"] = 40

    source = ("with until(energy=50):\n    while True:\n        fish()\nprint('after fishing')\n"
              "with until(energy=60):\n    with until(minutes=600):\n        fish()\n    print('not reached')\nprint('after both')")
    why = asyncio.run(run_script(r, source, timeout=6, during=tire))
    assert why == ["the script ended"]
    assert "printed: after fishing" in r.trace and "printed: after both" in r.trace and "printed: not reached" not in r.trace
    assert any(t.startswith("until energy 40 (at most 50)") for t in r.trace)  # the agent reads why the block ended
    r2, _ = make_runner()
    assert asyncio.run(run_script(r2, "with until(nap=1):\n    pass")) == ["the script raised TypeError at line 1"]  # an unknown condition


@needs_wasm
def test_from_sdk_import_and_go_x_y_just_work(make_runner, acts):
    """`from sdk import *` and go(16, 23) failed scripts at once in v18: the one changes nothing, the other is the tile."""
    r, _ = make_runner()
    why = asyncio.run(run_script(r, "from sdk import *\ngo(16, 23)\nprint('ok')"))
    assert why == ["the script ended"] and "printed: ok" in r.trace
    assert acts.log[0] == ("go", {"target": 16, "y": 23})


def test_low_energy_eats_a_snack_but_not_what_a_bundle_needs(make_runner):
    """Days ended at 5-7pm with food in the backpack: before tool work stops, the cheapest food that restores energy is eaten,
    but never an item an open bundle still needs."""
    r, ctx = make_runner({"player.energy": 10, "inventory": [
        {"name": "Leek", "energy": 40, "price": 60, "stack": 1, "quality": 0},
        {"name": "Salmonberry", "energy": 25, "price": 5, "stack": 3, "quality": 0},
        {"name": "Wood", "energy": 0, "price": 2, "stack": 50, "quality": 0}]})
    ate = []

    async def bundles():
        return [{"open": True, "done": False, "items": [{"name": "Leek", "given": False}]}]

    async def eat(name):
        ate.append(name)
        ctx.game.values["player.energy"] = 35

    ctx.game.bundles, ctx.game.eat = bundles, eat
    assert asyncio.run(r._danger("gather", {})) is None and ate == ["Salmonberry"]  # no LowEnergy: the day goes on
    ctx.game.values.update({"player.energy": 10, "inventory": [{"name": "Leek", "energy": 40, "price": 60, "stack": 1, "quality": 0}]})
    assert type(asyncio.run(r._danger("gather", {}))).__name__ == "LowEnergy"  # only a bundle's Leek: warn instead


@needs_wasm
def test_a_script_repeating_itself_to_no_effect_is_ended(make_runner, acts):
    """v22's script went fish (backpack full) -> FishShop (closed) for three hours, catching its own errors: five times the same
    action and result, changing nothing, end the script and wake the agent."""
    acts.errors["go"] = "the way to FishShop is closed: It's locked... (Open 9:00am - 5:00pm)"
    r, _ = make_runner()
    why = asyncio.run(run_script(r, "while True:\n    try:\n        go('FishShop')\n    except ActionFailed:\n        pass", timeout=6))
    assert len(why) == 1 and "it repeated itself to no effect" in why[0] and "5 times" in why[0]
    assert names(acts) == ["go"] * 5


def test_a_script_reading_names_nothing_defines_is_turned_away_before_it_runs():
    """v21's scripts failed at line 4 on `self`, and on `interact`: only once the farmer had started. Now they're refused at once."""
    from stardew_agent.script import Rejected, undefined, vet

    assert undefined("go('Farm')\nfor t in here.find('stone'):\n    gather([t])\nprint(self.x)\ninteract(1)") == [("self", 4), ("interact", 5)]
    assert undefined("def f(a):\n    return a + b\nb = 2\nwith until(minutes=5):\n    print(f(1), Tile(1, 2))") == []  # defined later is fine
    assert undefined("try:\n    go(1)\nexcept ActionFailed as e:\n    print(e)\nimport math\nprint(math.pi)") == []
    with pytest.raises(Rejected, match="'interact' \\(line 1\\): not defined"):
        vet("interact((3, 7))")


def test_an_sdk_global_read_for_an_attribute_it_lacks_is_turned_away_with_what_was_meant():
    """33 of 796 scripts in v22-v26 read attributes the SDK's globals don't have (farmer.name 16 times, farmer.time 11)."""
    from stardew_agent.script import Rejected, unknown_attributes, vet

    assert unknown_attributes("print(farmer.time, farmer.money, backpack.free, backpack.get('x'), cc.give())") == [("farmer", "time", 1)]
    assert unknown_attributes("farmer = 5\nprint(farmer.time)") == []  # reassigned: not the SDK's
    with pytest.raises(Rejected, match="line 1: farmer has no 'time'; use day.time"):
        vet("print(farmer.time)")


@needs_wasm
def test_with_keep_queue_the_next_script_starts_after_a_failure(make_runner, acts):
    """Failures were the largest idle cause, each about an hour of the farmer waiting: with keep_queue, the queue goes on."""
    r, _ = make_runner()
    r.keep_queue = True
    acts.errors["fish"] = "there's nowhere reachable to fish from here"

    async def go():
        r.start()
        await r.run("fish()", "fish")
        await r.run("water()", "water")  # queued in slot 2
        await until(lambda: "water" in [n for n, _ in acts.log], 3)
        _, _, why = r.take()
        await until(lambda: r.script is None, 3)
        await r.halt("test over")
        return why

    why = asyncio.run(go())
    assert [n for n, _ in acts.log] == ["fish", "water"]
    assert any("the next queued script started anyway: water" in w for w in why)


@needs_wasm
def test_a_script_looping_without_an_action_for_an_hour_of_game_time_is_ended(make_runner, monkeypatch):
    # v30: `while backpack.full:` in Town, where nothing could be shipped, spun from 2:50pm until the farmer passed out at 2am
    monkeypatch.setattr(script, "SPIN_CHECK", 0.05)
    r, ctx = make_runner({"time.clock": 1450})

    async def go():
        async def clock_runs():
            for _ in range(200):
                await asyncio.sleep(0.02)
                ctx.game.values["time.clock"] += 10 if ctx.game.values["time.clock"] % 100 < 50 else 50
        ticking = asyncio.create_task(clock_runs())
        why = await run_script(r, "n = 0\nwhile True:\n    n += 1\n", timeout=8)
        ticking.cancel()
        return why

    why = asyncio.run(go())
    assert "game minutes without an action, at line" in str(why) and "a loop that never ends" in str(why) and "here.find(kind)" in str(why)


def test_an_area_in_a_script_is_its_tiles_row_by_row(make_runner, acts):
    # v31: plant("Parsnip Seeds", plot[:15]) failed three scripts on "'Area' object is not subscriptable"
    r, ctx = make_runner()
    why = asyncio.run(run_script(r, "a = Area(1, 1, 3, 2)\nassert len(a) == 6 and a[0] == Tile(1, 1) and a[-1] == Tile(3, 2)\n"
                                    "assert a[:4] == [Tile(1, 1), Tile(2, 1), Tile(3, 1), Tile(1, 2)]\nplant('Parsnip Seeds', a[:2])\n"))
    assert "error" not in str(why).lower(), why
    assert acts.log[-1][1]["where"] == ["(1,1)", "(2,1)"]


def test_a_break_in_an_until_block_leaves_it_and_one_at_the_top_ends_the_script(make_runner, acts):
    # v37's Spring 7: three scripts refused for "'break' outside loop", each meaning "leave this until block now"
    r, ctx = make_runner()
    asyncio.run(run_script(r, "with until(time='9:00 pm'):\n    water()\n    if True:\n        break\n    fish()\nplant('Parsnip Seeds', [(1, 2)])\n"
                              "if True:\n    break\ngather('forage')\n"))
    assert names(acts) == ["water", "plant"]  # left the block before fish; the top-level break ended the script before gather
    vet("for i in range(2):\n    break\n")  # an ordinary break is as it was
    with pytest.raises(Rejected, match="line 2: SyntaxError: 'break' outside loop"):
        vet("def f():\n    break\n")


def test_a_script_just_started_isnt_replaced_but_can_be_dropped(make_runner, acts):
    # v38's Spring 2: 58 replacements, a fresh plan in slot 1 every turn before the last had done anything
    acts.seconds["water"] = 0.5
    r, _ = make_runner()

    async def go():
        r.start()
        await r.run("water()\n", "first")
        with pytest.raises(Rejected, match=r"the script in slot 1 \(first\) started 0s ago .*let it work .*drop\(1\) first"):
            await r.run("fish()\n", "second", 1)
        assert "queued in slot 2" in await r.run("fish()\n", "second")  # queueing after it is fine
        assert (await r.drop(1)).startswith("stopped slot 1")  # and stopping it on purpose
        await r.halt("test over")

    asyncio.run(go())


def test_the_sdk_imports_under_any_name_agents_guess(make_runner, acts):
    # v41-loose's first day: five scripts failed on `from sdk.facts import Area` and `from sdksdk import Area`
    r, ctx = make_runner()
    why = asyncio.run(run_script(r, "from sdk import Tile\nfrom sdk.facts import Area\nfrom sdksdk import screen\nimport stardew\n"
                                    "plant('Parsnip Seeds', Area(1, 1, 1, 2))\n"))
    assert "error" not in str(why).lower(), why
    assert names(acts) == ["plant"]


def test_a_script_still_starting_up_isnt_ended_for_doing_nothing(make_runner):
    # v44's Spring 8 on a loaded machine: scripts took minutes to start, and 51 were ended at line 0 before running a line
    r, ctx = make_runner({"time.clock": 900})
    starting = script.Script("go('Farm')\n", "slow start", [])
    starting.acted = (0, 5 * 60)  # 4 game hours before 9am

    async def go():
        await r._spinning(starting)  # line 0: not counted
        starting.line = 3
        starting.acted = (0, 5 * 60)
        with pytest.raises(script.Kill, match="without an action, at line 3"):
            await r._spinning(starting)

    asyncio.run(go())


def test_a_script_looping_while_the_clock_stands_still_is_ended_by_real_time(make_runner, monkeypatch):
    # v44's Spring 18: `while backpack.free <= 2:` spun with the game clock paused (a menu open), so game minutes never added up
    monkeypatch.setattr(script, "SPIN_SECONDS", 0.3)
    monkeypatch.setattr(script, "SPIN_CHECK", 0.05)
    r, ctx = make_runner({"time.clock": 1840})  # the clock never moves
    why = asyncio.run(run_script(r, "n = 0\nwhile True:\n    n += 1\n", timeout=5))
    assert "real minutes without an action, at line" in str(why)

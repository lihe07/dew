"""Lasting memory (remember, forget, memory.json, the planner's night), the diary, and the save's storage (paths, day transcripts, context, migration)."""

import asyncio
import json
import os
from types import SimpleNamespace as NS

import pytest
from conftest import FakeGame, call, play, reply, returns
from rich.console import Console
from stardew_agent import director as director_module
from stardew_agent import look
from stardew_agent.agent import Agent, Usage
from stardew_agent.director import Director
from stardew_agent.look import Image
from stardew_agent.memory import Memory
from stardew_agent.planner import Planner, record
from stardew_agent.script import Context
from stardew_agent.storage import SaveData, data_root, day_key
from stardew_agent.tui import TUI

DATE = "Tue spring 4, year 1"


def make_director(tmp_path, monkeypatch=None):
    shown = []
    save = SaveData(tmp_path / "data", "Farm_1")
    save.prepare(old_root=tmp_path / "old")
    agent = NS(messages=[], log=[], usage=NS(turns=0), on_context=None)
    d = Director(FakeGame(), agent, Context(FakeGame()), save=save, show=lambda kind, text, data=None, ok=True: shown.append((kind, text, data, ok)))
    d.shown = shown
    if monkeypatch:
        monkeypatch.setattr(look, "state", returns({"date": DATE}))
        monkeypatch.setattr(look, "items", returns([{"name": "Parsnip"}]))
        monkeypatch.setattr(director_module, "status", returns("status: 9:00 am on the Farm"))
    return d


def diary(d):
    return [json.loads(l) for l in d.save.diary_file.read_text().splitlines()] if d.save.diary_file.exists() else []


# --- memory ------------------------------------------------------------------------------------------------


def test_remember_and_forget_and_their_limits(tmp_path, monkeypatch):
    m = Memory(tmp_path / "memory.json")
    use = Agent(Context(None, memory=m), api_key="x", model="m", system="s").ctx.memory.use
    out = use("remember", {"key": "shop.pierre.hours", "value": "9am-5pm, closed Wednesday"})
    assert out.ok and out.text == "remembered shop.pierre.hours (1 keys)"
    out = use("remember", {"key": "shop.pierre.hours", "value": "9am-5pm"})
    assert out.ok and out.text.startswith("replaced shop.pierre.hours")
    assert m.facts == {"shop.pierre.hours": "9am-5pm"}
    assert not (tmp_path / "memory.json").exists()  # written only when the day ends, as the game saves
    m.save()
    assert json.loads((tmp_path / "memory.json").read_text()) == {"shop.pierre.hours": "9am-5pm"}
    assert use("forget", {"key": "shop.pierre.hours"}).text == "forgot shop.pierre.hours (0 keys)"
    assert not use("forget", {"key": "nothing.here"}).ok and not use("forget", {}).ok
    for bad in [{"key": "k" * 61, "value": "v"}, {"key": "has spaces", "value": "v"}, {"key": "a.b", "value": "x" * 501}, {"key": "a.b", "value": ""}, {"key": "a.b"}]:
        assert not use("remember", bad).ok, bad
    assert use("remember", {"key": "k" * 60, "value": "v"}).ok
    for i in range(149):
        assert use("remember", {"key": f"fact.{i}", "value": "v"}).ok
    full = use("remember", {"key": "one.more", "value": "v"})
    assert not full.ok and "forget stale" in full.text
    assert use("remember", {"key": "fact.3", "value": "replacing is fine"}).ok  # a full memory can still change a fact

    def crash(src, dst):
        raise OSError("disk died")

    m.save()
    saved = (tmp_path / "memory.json").read_text()
    monkeypatch.setattr(os, "replace", crash)
    m.remember("b", "2")
    with pytest.raises(OSError):
        m.save()
    assert (tmp_path / "memory.json").read_text() == saved  # written atomically: the old file is whole
    assert [p.name for p in tmp_path.iterdir()] == ["memory.json"]  # and no temporary file is left


def test_the_agent_tools_change_memory_while_it_plays(make_agent):
    b, ctx, sent = make_agent([reply(call("remember", {"key": "farm.chest", "value": "by the house (64,15)"}), call("forget", {"key": "x"}, id="c2"))])
    notes = [s for s in asyncio.run(play(b)) if s.kind == "notes"]
    assert ctx.memory.facts == {"farm.chest": "by the house (64,15)"}
    assert notes[0].ok and notes[0].text.startswith("remembered farm.chest") and not notes[1].ok


# --- storage ---------------------------------------------------------------------------------------------


def test_data_lives_under_the_working_directory_and_old_data_is_moved_over_once(tmp_path):
    assert data_root(None, env={}, cwd=tmp_path) == tmp_path / "stardew-data"
    assert data_root(None, env={"STARDEW_DATA": str(tmp_path / "env")}, cwd=tmp_path) == tmp_path / "env"
    assert data_root(str(tmp_path / "flag"), env={"STARDEW_DATA": str(tmp_path / "env")}, cwd=tmp_path) == tmp_path / "flag"
    old = tmp_path / "old" / "Farm_1"
    old.mkdir(parents=True)
    (old / "diary.jsonl").write_text('{"date": "x", "summary": "y"}\n')
    (old / "notes.md").write_text("Plant parsnips.\nChest by the house.\n")
    save = SaveData(data_root(None, env={}, cwd=tmp_path), "Farm_1")
    said = save.prepare(old_root=tmp_path / "old")
    assert save.memory_file == tmp_path / "stardew-data/Farm_1/memory.json"
    assert (tmp_path / "stardew-data/Farm_1/days").is_dir() and (tmp_path / "stardew-data/Farm_1/screenshots").is_dir()
    assert said[0].startswith("moved") and any("notes" in s for s in said) and not old.exists()
    assert (save.dir / "diary.jsonl").exists() and Memory(save.memory_file).facts == {"notes": "Plant parsnips.\nChest by the house."}
    assert not (save.dir / "notes.md").exists() and (save.dir / "notes.md.imported").exists()
    assert Memory(save.memory_file).render() == "notes: Plant parsnips. / Chest by the house."
    assert save.prepare(old_root=tmp_path / "old") == []  # once
    old.mkdir(parents=True)  # old data is left when the new folder exists
    (old / "diary.jsonl").write_text("")
    assert save.prepare(old_root=tmp_path / "old") == [] and old.exists()


def test_each_day_is_written_to_its_own_transcript_and_loaded_back_into_the_view(tmp_path):
    save = SaveData(tmp_path, "Farm_1")
    save.record("info", "before the day")  # kept until the day is known
    for date in ["Mon spring 3, year 1", "Tue spring 4, year 1"]:
        save.record("day", date)
        save.record("plan", "started", {"script": "harvest()", "goal": "chores"})
        save.record("result", "done", {"name": "harvest", "args": {}, "value": Image("A" * 50_000), "status": {"clock": 900}, "big": "x" * 30_000})
        save.record("notes", f"diary, {date}: shipped parsnips")
        assert not save.days_dir.exists() or len(list(save.days_dir.iterdir())) < 2  # nothing of the day is written during it
        save.end_day()
    assert sorted(p.name for p in save.days_dir.iterdir()) == ["0001-spring-03.jsonl", "0001-spring-04.jsonl"]
    days = save.load_days()
    assert [d[0]["text"] for d in days] == ["before the day", "Tue spring 4, year 1"]
    step = days[1][2]
    assert step["kind"] == "result" and step["ok"] and step["data"]["value"] == "(screenshot)" and len(step["data"]["big"]) < 3000
    assert len((save.days_dir / "0001-spring-04.jsonl").read_text()) < 10_000
    tui = TUI(Console(file=open(os.devnull, "w")))
    tui.load(days)
    assert [d.title for d in tui.days] == ["Mon spring 3, year 1", "Tue spring 4, year 1"]
    assert tui.days[0].diary == "shipped parsnips" and len(tui.days[0].scripts) == 1
    tui.show("day", "Tue spring 4, year 1")  # a restart continues the same day in its tab
    tui.show("day", "Wed spring 5, year 1")
    assert [d.title for d in tui.days][-2:] == ["Tue spring 4, year 1", "Wed spring 5, year 1"]

    dates = [f"Mon {season} {day}, year {year}" for year in (1, 2) for season in ("spring", "summer", "fall", "winter") for day in (1, 28)]
    for date in dates:
        save.record("day", date)
        save.end_day()
    assert [d[0]["text"] for d in save.load_days(7)] == dates[-7:]  # in calendar order, only the last seven
    assert day_key("Sun winter 28, year 12") == "0012-winter-28"


def test_the_director_records_the_day_the_context_and_the_diary_and_reports_memory(tmp_path, monkeypatch):
    d = make_director(tmp_path, monkeypatch)
    d.show("day", DATE)
    d.show("info", "hello")
    assert not (d.save.days_dir / "0001-spring-04.jsonl").exists()  # written when the day ends
    d.save.end_day()
    lines = [json.loads(l) for l in (d.save.days_dir / "0001-spring-04.jsonl").read_text().splitlines()]
    assert [(l["kind"], l["text"]) for l in lines] == [("day", DATE), ("info", "hello")] and d.shown[-1][:2] == ("info", "hello")
    messages = [{"role": "user", "content": [{"type": "text", "text": "morning report"}]},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "run", "input": {"script": "harvest()"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": [{"type": "text", "text": "started"}]},
                                             {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "A" * 100_000}}]}]
    d.save.save_context(DATE, messages, turns=5)
    saved = json.loads(d.save.context_file.read_text())
    assert saved["date"] == DATE and saved["turns"] == 5 and saved["messages"][1] == messages[1]
    assert saved["messages"][2]["content"][1] == {"type": "text", "text": "(screenshot not kept)"}

    assert "# Memory\n(empty" in asyncio.run(d.report())
    d.ctx.memory.remember("shop.pierre.hours", "9am-5pm")
    d.ctx.memory.remember("farm.chest", "by the house")
    report = asyncio.run(d.report())
    assert "# Memory\nfarm.chest: by the house\nshop.pierre.hours: 9am-5pm\n" in report
    # the game saves only at night, so a run stopped partway through a day begins it again: no saved context is resumed
    assert d.agent.messages == [] and report.startswith("# Memory")
    d.write_diary("day 0", "", "money 0g -> 0g (+0g)")  # the diary: a night without one writes nothing, and every day is kept
    assert diary(d) == []
    for i in range(9):
        d.write_diary(f"day {i}", "Shipped potatoes for 2100g.", "money 0g -> 2100g (+2100g)")
    assert [e["date"] for e in diary(d)] == [f"day {i}" for i in range(9)]
    assert diary(d)[-1]["summary"] == "Shipped potatoes for 2100g.\nEnd of day: money 0g -> 2100g (+2100g)"


# --- the planner's night ----------------------------------------------------------------------------------


class PlannerClient:
    """Replies with the given turns of tool calls, one per request, the last one forever."""

    def __init__(self, *turns):
        self.seen, self.turns = [], list(turns)
        self.messages = NS(create=self.create)

    async def create(self, **kw):
        self.seen.append(kw["messages"][:])
        calls = self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]
        block = lambda **b: NS(**b, model_dump=lambda **_: b)
        return NS(content=[block(type="tool_use", name=name, id=f"c{len(self.seen)}-{i}", input=args) for i, (name, args) in enumerate(calls)],
                  usage=NS(input_tokens=10, cache_read_input_tokens=0))


PLAN = ("plan", {"diary": "Planted parsnips.", "goals": "Spring Crops bundle", "tomorrow": "plant potatoes", "first_script": "water()\ngather('crops')"})


def test_the_planner_keeps_its_goals_and_conversation_across_nights_unless_one_fails(tmp_path):
    client = PlannerClient([PLAN])
    planner = Planner(client, "m", tmp_path / "planner.json")
    assert asyncio.run(planner.night("Mon spring 1", "the long record of the day", Memory())) == "Planted parsnips."
    planner.save()
    again = Planner(client, "m", tmp_path / "planner.json")
    asyncio.run(again.night("Tue spring 2", "another day", Memory()))
    assert "Spring Crops bundle" in again.morning() and "plant potatoes" in again.morning()
    assert again.take_first_script() == "water()\ngather('crops')" and again.take_first_script() == ""  # tomorrow's opening, once
    assert len(client.seen[1]) == 5  # the second night sees the first: its opening, the plan call and result, and the close
    opening = client.seen[1][0]["content"][0]["text"]
    assert "Planted parsnips." in opening and "the long record of the day" not in opening  # a past night keeps only its diary

    async def broken(**kw):
        raise RuntimeError("gateway down")

    client.messages = NS(create=broken)
    before = list(again.messages)
    assert asyncio.run(again.night("Wed spring 3", "a third day", Memory())) == ""  # a failed night: no diary, last night's plan kept
    assert again.messages == before and again.tomorrow == "plant potatoes"


def test_the_planner_tidies_the_memory_and_reads_the_docs(tmp_path):
    memory = Memory()
    memory.facts = {"quest.robin.deadline": "spring 3", "farm.chest": "by the house"}
    client = PlannerClient([("forget", {"key": "quest.robin.deadline"}), ("remember", {"key": "farm.chest", "value": "north of the house"})],
                           [("docs", {"topic": "guides#Greeting everyone"}), ("search_docs", {"pattern": "traveling cart"})], [PLAN])
    asyncio.run(Planner(client, "m", tmp_path / "planner.json").night(DATE, "a day", memory))
    assert memory.facts == {"farm.chest": "north of the house"}
    results = [b["content"][0]["text"] for b in client.seen[2][-1]["content"]]
    assert results[0].startswith("## Greeting everyone") and "guides#The calendar" in results[1]


def test_the_day_record_shows_what_the_agent_did():
    text = record([
        {"role": "user", "content": [{"type": "text", "text": "# Memory\n(empty)"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Water first."},
                                          {"type": "tool_use", "id": "a", "name": "run", "input": {"goal": "water the crops", "script": "water_all()"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": [{"type": "text", "text": "started"}]}]},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "b", "name": "wait", "input": {}}]},
    ])
    assert "AGENT: Water first." in text and "RUN (water the crops):\nwater_all()" in text and "-> started" in text and "WAIT" not in text


def test_the_night_screens_ask_the_planner_for_each_profession(tmp_path, monkeypatch):
    d = make_director(tmp_path, monkeypatch)
    nights = [{"needs_choice": "Level 10 Farming", "professions": ["0: Artisan", "1: Agriculturist"]}, {"woke_up": DATE, "notes": ["shipping earned 300g"]}]
    clicked = []

    async def choose_profession(option):
        clicked.append(option)
        return nights.pop(0)

    d.game.values["state.night or menu.type == 'LevelUpMenu' or menu.type == 'ShippingMenu'"] = True
    d.game.finish_night = returns({"needs_choice": "Level 5 Farming", "professions": ["0: Rancher", "1: Tiller"]})
    d.game.choose_profession = choose_profession
    client = PlannerClient([PLAN], [("choose", {"option": 1})])
    d.planner = Planner(client, "m", tmp_path / "planner.json")
    asyncio.run(d.planner.night(DATE, "a day", Memory()))
    asyncio.run(d.night_screens())
    assert clicked == [1, 1] and "Level 5 Farming" in json.dumps(client.seen[-2]) and "Level 10 Farming" in json.dumps(client.seen[-1])
    assert d.ctx.last_night == {"woke_up": DATE, "notes": ["shipping earned 300g"], "chose": "1: Tiller; 1: Agriculturist"}
    roles = [m["role"] for m in d.planner.messages]  # the planner's conversation stays well formed
    assert all(a != b for a, b in zip(roles, roles[1:])) and roles[-1] == "assistant"
    assert d.planner.messages[-1]["content"][0]["text"] == "(chose 1: Agriculturist)"


def test_the_night_is_held_at_its_first_screen_while_the_planner_plans(tmp_path, monkeypatch):
    d = make_director(tmp_path, monkeypatch)
    d.game.sales, d.agent.usage, order = [], Usage(turns=3), []
    d.game.values["player.skills"] = {"farming": 5}

    async def finish_night(day=None, hold=False):
        order.append("hold" if hold else "screens")
        return {"holding": "ShippingMenu", "notes": ["shipping earned 300g"]}

    async def pause():
        order.append("pause")

    async def plan_tomorrow(date, summary):
        order.append(f"plan: {summary}")
        return "Planted parsnips."

    async def night_screens():
        order.append("screens")
        d.ctx.last_night = {"woke_up": DATE, "notes": ["shipping earned 300g"], "chose": "1: Tiller"}

    d.game.finish_night, d.game.pause, d.plan_tomorrow, d.night_screens = finish_night, pause, plan_tomorrow, night_screens
    d.save.end_day = lambda: None
    async def bundles():  # the six rooms' (Joja's Missing Bundle is left out by Game.bundles)
        return [{"area": 0, "done": True}, {"area": 0, "done": True}, {"area": 1, "done": True}, {"area": 1, "done": False}]
    d.game.bundles = bundles
    sent = {}
    d.dataset = NS(metric=lambda name, value: sent.update({name: value}), take_spent=lambda: (0.004, {"qwen": 0.003, "deepseek": 0.001}))
    from stardew_agent.script import Idle
    d.agent.runner = NS(idle_time=Idle(minutes=50, seconds=35.2, notified=2, by_cause={"morning": 20, "after_end": 30}, waits=1))
    asyncio.run(d.night(DATE, {"money": 500, "skills": {"farming": 4}, "year": 1, "season": "Summer", "day": 3}, 1000))
    assert order == ["hold", "plan: money 500g -> 500g (+0g); farming level 4 -> 5; the night: shipping earned 300g", "screens"]  # no pause: the screen holds the night
    assert "professions chosen: 1: Tiller" in diary(d)[-1]["summary"]  # the diary ends with what the whole night brought
    assert sent == {"cost_usd": 0.004, "turns": 3, "idle_game_minutes": 50, "idle_seconds": 35.2, "notify_wakes": 2, "idle_waits": 1,
                    "idle_morning": 20, "idle_after_end": 30, "idle_after_failure": 0, "idle_after_stop": 0, "game_day": 31, "gold_earned": 0,
                    "money": 500, "bundles_done": 3, "cc_rooms_done": 1}


def test_the_planners_web_without_a_question_is_told_so(tmp_path):
    from stardew_agent.planner import Planner

    planner = Planner(None, "m", tmp_path / "planner.json", research=NS(answer=lambda q: None))
    for args in ({}, {"question": None}, {"question": "  "}):
        assert asyncio.run(planner._tool("web", args, Memory())) == "web takes a question"


def test_the_days_record_keeps_a_wake_ups_status_not_its_map():
    from stardew_agent.planner import record

    day = [{"role": "user", "content": [{"type": "text", "text": "Farmer: 9:00am Farm (64,15) energy 200\nBackpack: Hoe\nMap of Farm around you:\n" + "#" * 500}]}]
    assert record(day) == "[Farmer: 9:00am Farm (64,15) energy 200]"


def test_a_first_script_that_wont_run_goes_back_to_the_planner(tmp_path):
    from stardew_agent.planner import Planner

    planner = Planner(None, "m", tmp_path / "planner.json")
    said = asyncio.run(planner._tool("plan", {**PLAN[1], "first_script": "water(\n"}, Memory()))
    assert "won't run" in said and planner.first_script == ""
    assert asyncio.run(planner._tool("plan", PLAN[1], Memory())) == "planned" and planner.first_script


def test_a_whole_day_starts_the_planners_script_and_hands_the_night_its_numbers(tmp_path, monkeypatch):
    """Director.day end to end, with the agent and the night faked: v20 crashed at its first night because the morning's
    message took the name of the day's starting numbers."""
    d = make_director(tmp_path, monkeypatch)
    d.game.values.update({"player.money": 500, "player.skills": {"farming": 1}, "time.year": 1, "time.season": "spring", "time.day": 2, "time.total": 2})
    seen = {}

    async def nothing(*args, **kwargs):
        return None

    async def date():
        return DATE

    async def report():
        return "the morning report"

    async def think(prompt, opening=""):
        seen["prompt"], seen["opening"] = prompt, opening
        d.ctx.finished = True  # the agent slept
        return
        yield

    async def night(date, start, today):
        seen["start"] = start

    d.wait_for_control = d._settle_morning = d.watch = nothing
    d.game.date, d.report, d.night = date, report, night
    d.agent.reset, d.agent.think = (lambda: None), think
    d.planner = NS(take_first_script=lambda: "water()\ngather('crops')")
    asyncio.run(d.day())
    assert seen["opening"] == "water()\ngather('crops')" and "already running in slot 1" in seen["prompt"]
    assert seen["start"]["money"] == 500  # the night gets the day's starting numbers

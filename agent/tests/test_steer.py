"""Your messages join the agent's queue: they wake it if it's waiting, or are read right after its current thought; the script keeps running."""

import asyncio

from conftest import last_text, names, needs_wasm, play, reply, run_call, text


@needs_wasm
def test_a_message_wakes_the_agent_and_the_script_goes_on(make_agent, acts):
    acts.seconds["Mine.descend"] = 0.5
    b, ctx, sent = make_agent([reply(run_call("mine.descend()\ngo('Farm')"))])
    acts.checks.append(lambda name: name == "Mine.descend" and asyncio.get_running_loop().call_later(0.1, b.steer, "PLAYER: go fishing instead"))

    async def go():
        result = asyncio.ensure_future(play(b, timeout=10))
        await asyncio.sleep(0.3)
        queued = b.queued()  # shown in the view until the agent reads it
        return await result, queued

    _, queued = asyncio.run(go())
    assert [(who, text) for _, who, text in queued] in ([("you", "go fishing instead")], [])  # shown until read (it may already have been)
    assert names(acts) == ["Mine.descend", "go"]  # not stopped: the agent decides
    assert not ctx.game.released
    woken = last_text(sent[1])
    assert woken.startswith("PLAYER: go fishing instead") and "the player sent a message" in woken
    assert b.queued() == []  # read


def test_a_message_while_thinking_is_read_right_after(make_agent, acts):
    b, ctx, sent = make_agent([reply(text(), stop="end_turn")])
    steps = asyncio.run(play(b, steer=(0.01, "PLAYER: sleep now")))
    assert not any("restarting" in s.text for s in steps)  # the thought isn't thrown away
    assert "PLAYER: sleep now" in last_text(sent[1])


@needs_wasm
def test_later_waits_for_the_next_wake_up(make_agent, acts):
    acts.seconds["Mine.descend"] = 0.3
    b, ctx, sent = make_agent([reply(run_call("mine.descend()"))])

    async def go():
        asyncio.get_running_loop().call_later(0.1, b.tell, "PLAYER: buy seeds later")
        return await play(b)

    asyncio.run(go())
    assert names(acts) == ["Mine.descend"]  # not stopped
    assert not ctx.game.released
    assert "PLAYER: buy seeds later" in last_text(sent[1]) and "09:00 mine.descend" in last_text(sent[1])


def test_a_wait_with_nothing_running_is_woken_by_the_clock(make_agent, monkeypatch):
    from conftest import call
    from stardew_agent import agent

    monkeypatch.setattr(agent, "IDLE_WAKE", 0.2)
    b, ctx, sent = make_agent([reply(call("wait", id=f"w{i}")) for i in range(4)])
    asyncio.run(play(b))
    said = str(sent[-1].messages)  # the whole conversation so far
    assert said.count("not waiting: nothing is running") == 3 and "woken in about an hour of game time" in said  # refused 3 times, then taken
    assert "an hour went by with nothing running" in last_text(sent[-1])  # the timer woke it


def test_a_wait_with_nothing_running_late_at_night_is_refused(make_agent, monkeypatch):
    from conftest import call
    from stardew_agent import agent

    monkeypatch.setattr(agent, "IDLE_WAKE", 0.2)
    b, ctx, sent = make_agent([reply(call("wait", id="w"))])
    ctx.game.values.update({"time.clock": 2320, "location.name": "Forest"})  # v14 waited from here, meaning to sleep, and passed out
    asyncio.run(play(b))
    assert "not waiting: it's 11:20pm, nothing is running" in str(sent[1].messages)



@needs_wasm
def test_the_planners_first_script_runs_before_the_agent_thinks(make_agent, acts):
    """The farmer starts the morning on the planner's script at once; the agent's first thought comes while it runs."""
    from conftest import call

    acts.seconds["water"] = 0.3
    b, ctx, sent = make_agent([reply(call("wait", id="w"))])
    asyncio.run(play(b, opening="water()"))
    assert names(acts)[0] == "water"


@needs_wasm
def test_waiting_with_nothing_queued_after_the_running_script_asks_to_queue_first(make_agent, acts):
    """Half of the idle time was a script ending with nothing queued: the first wait() then is refused, the second taken."""
    from conftest import run_call

    acts.seconds["water"] = 0.6
    b, ctx, sent = make_agent([reply(run_call("water()"))])
    asyncio.run(play(b))
    said = str([s.messages for s in sent])
    assert "not waiting yet: nothing is queued after" in said and "'text': 'waiting'" in said


def test_old_replies_keep_the_start_of_their_thinking_and_their_scripts_as_a_line():
    # v29's Spring 9 re-read 62k characters of its old thinking and 55k of old scripts on every turn
    from stardew_agent import agent as agent_module
    from conftest import FakeGame
    from stardew_agent.script import Context
    b = agent_module.Agent(Context(FakeGame()), api_key="x", model="m", system="s")
    source = "\n".join(f"go('Town')  # step {i}" for i in range(40))
    for i in range(12):
        b.messages.append({"role": "assistant", "content": [{"type": "text", "text": f"turn {i}: " + "thinking " * 400},
                                                           {"type": "tool_use", "id": f"r{i}", "name": "run", "input": {"goal": f"goal {i}", "script": source}}]})
        b.messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"r{i}", "content": [{"type": "text", "text": "started"}]}]})
    b._trim()
    replies = [m for m in b.messages if m["role"] == "assistant"]
    old, recent = replies[0]["content"], replies[-1]["content"]
    assert old[0]["text"].startswith("turn 0: thinking") and old[0]["text"].endswith("… (cut)") and len(old[0]["text"]) < 400
    assert old[1]["input"] == {"goal": "goal 0", "script": "# (40 lines, ran earlier; cut)"}
    assert recent[0]["text"].startswith("turn 11") and not recent[0]["text"].endswith("(cut)") and recent[1]["input"]["script"] == source
    b._trim()  # cut once: nothing more to do
    assert old[1]["input"]["script"] == "# (40 lines, ran earlier; cut)"


def test_a_model_refusing_a_reasoning_effort_is_asked_again_without_it_from_then_on():
    # 2 Dec 2026: the gateway began refusing output_config.effort for qwen3.7-flash, and every run's agent stopped
    import anthropic, httpx
    from stardew_agent import agent as agent_module
    sent = []

    class Messages:
        async def create(self, **request):
            sent.append(dict(request))
            if "extra_body" in request:
                raise anthropic.BadRequestError("A parameter's value is not valid for this model.", response=httpx.Response(400, request=httpx.Request("POST", "http://x")), body=None)
            return "reply"

    from types import SimpleNamespace
    client = SimpleNamespace(messages=Messages())
    agent_module.NO_EFFORT.clear()
    assert asyncio.run(agent_module.ask(client, model="q", extra_body={"output_config": {"effort": "low"}})) == "reply"
    assert asyncio.run(agent_module.ask(client, model="q", extra_body={"output_config": {"effort": "low"}})) == "reply"
    assert ["extra_body" in r for r in sent] == [True, False, False]  # refused once, then never sent again
    agent_module.NO_EFFORT.clear()


def test_a_long_wait_keeps_the_cache_warm_with_one_token_requests_up_to_a_limit(monkeypatch):
    # the gateway's cache lasts about 5 minutes: v35's Spring 3 read 38% from it, waiting on long scripts
    from types import SimpleNamespace
    from stardew_agent import agent as agent_module
    from conftest import FakeGame
    from stardew_agent.script import Context
    monkeypatch.setattr(agent_module, "KEEP_WARM", 0.02)
    monkeypatch.setattr(agent_module, "KEEP_WARM_MAX", 3)
    sent = []

    class Messages:
        async def create(self, **request):
            sent.append(request)
            return SimpleNamespace(usage=SimpleNamespace(input_tokens=10, cache_read_input_tokens=900))

    b = agent_module.Agent(Context(FakeGame()), api_key="x", model="m", system="s")
    b.client = SimpleNamespace(messages=Messages())
    b._last_request = {"model": "m", "max_tokens": 6000, "messages": [{"role": "user", "content": "hi"}], "extra_body": {"output_config": {"effort": "low"}}}

    async def go():
        never = asyncio.get_running_loop().create_future()
        await b._keep_warm(never)  # a long wait: refreshed up to the limit
        woken = asyncio.get_running_loop().create_future()
        woken.set_result(True)
        await b._keep_warm(woken)  # woken at once: nothing sent

    asyncio.run(go())
    assert len(sent) == 3 and all(r["max_tokens"] == 1 and r["thinking"] == {"type": "disabled"} and "extra_body" not in r for r in sent)
    assert sent[0]["messages"] == b._last_request["messages"] and b.usage.refreshes == 3 and b.usage.cached == 2700


def test_last_nights_news_isnt_in_the_next_mornings_first_message(make_agent):
    # v42's Spring 10 opened with Spring 9's evening (18:20 go Saloon ... went_to_bed 8:10 pm, "Woken because: the day ended")
    b, ctx, sent = make_agent([])
    b.runner._trace.append("20:10 sleep  went_to_bed 8:10 pm")
    b.runner.wake("the day ended")
    asyncio.run(play(b, prompt="Morning report"))
    first = last_text(sent[0])
    assert first.startswith("Morning report") and "went_to_bed" not in first and "the day ended" not in first


def test_a_content_filter_false_alarm_is_asked_again_before_the_day_is_given_up(monkeypatch):
    # v44's Spring 15: a forest map tripped the gateway's content filter, and the agent stopped for the day at 7:30am
    import anthropic, httpx
    from types import SimpleNamespace
    from stardew_agent import agent as agent_module
    from conftest import FakeGame
    from stardew_agent.script import Context
    tries = []

    class Messages:
        async def create(self, **request):
            tries.append(request["messages"][-1]["content"][-1]["text"])
            if len(tries) < 3:
                raise anthropic.BadRequestError("blocked", response=httpx.Response(400, request=httpx.Request("POST", "http://x")),
                                                body={"type": "error", "error": {"type": "content_policy_violation"}})
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], usage=SimpleNamespace(input_tokens=1, output_tokens=1), id="r", stop_reason="end_turn")

    b = agent_module.Agent(Context(FakeGame()), api_key="x", model="m", system="s")
    b.client = SimpleNamespace(messages=Messages())
    b.messages = [{"role": "user", "content": [{"type": "text", "text": "Farmer: Forest (9,25)\n##..##\n..@.."}]}]
    reply = asyncio.run(b._send())
    assert reply.content[0].text == "ok" and len(tries) == 3
    assert "##" in tries[0] and "##" in tries[1] and tries[2] == "Farmer: Forest (9,25)\n(the map is left out this turn)"

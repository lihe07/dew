"""The full-screen view: the planner's side of each day, getting around many days, and the script's state."""

from rich.console import Console

from stardew_agent.tui import TUI, tab_window

REPORT = "# Long-term goals (the planner's)\nbundles\n\n# Today's plan (from the planner, last night)\n1. Water\n2. Sell\n\n# Memory\nx: y"


def days(count):
    tui = TUI(Console(width=120, height=40))
    for i in range(1, count + 1):
        tui.show("day", f"Mon spring {i}, year 1")
        tui.show("report", REPORT)
        tui.show("notes", f"planner, tomorrow:\nplant day {i + 1}")
        tui.show("notes", f"diary, Mon spring {i}, year 1: day {i} done")
    return tui


def test_each_day_keeps_its_plan_the_arrows_move_by_days_and_the_view_shows_the_script():
    tui = days(30)
    assert (tui.days[0].plan, tui.days[0].diary, tui.days[0].tomorrow) == ("1. Water\n2. Sell", "day 1 done", "plant day 2")
    for key, viewing in [("\x1b[D", 28), ("\x1b[1;2D", 21), ("\x1b[1;5D", 0), ("\x1b[1;2C", 7), ("\x1b[1;5C", None)]:  # None: following today again
        tui._key(key)
        assert tui.viewing == viewing, key
    tui.show("plan", "started", {"script": "wait('8:50 am')", "goal": "wait for Pierre"})
    tui.show("script", "started")
    assert "Script running" in tui._activity(tui.days[-1], True).plain
    tui.show("script", "ended")  # replaced, stopped by the player, or finished: the view says it ended, however it ended
    assert "Idle" in tui._activity(tui.days[-1], True).plain
    # the tabs shown keep the selected day in view
    assert tab_window([10] * 40, 0, 55) == (0, 5)
    assert tab_window([10] * 40, 39, 55) == (35, 40)
    first, last = tab_window([10] * 40, 20, 55)
    assert first <= 20 < last and last - first == 5
    assert tab_window([10] * 3, 1, 100) == (0, 3)


def test_the_day_pane_scrolls():
    tui = days(1)
    tui.days[-1].plan = "\n".join(f"step {i}" for i in range(1, 61))
    tui.console.record = True

    def draw():
        tui.console.print(tui.render())
        return tui.console.export_text()

    first = draw()
    assert "step 1 " in first and "step 60" not in first and tui._day_max > 0
    assert "↓ more" in draw()
    tui._key("\t"), tui._key("\t")
    assert tui.focus == "day"
    tui._key("\x1b[B")  # ↓: one row down
    assert tui.day_top == 1
    tui._key("\x1b[F")  # End: the bottom
    assert tui.day_top == tui._day_max and "step 60" in draw() and "step 1 " not in draw()
    tui._key("\x1b[H")  # Home: the start
    assert tui.day_top == 0
    tui._key("\x1b[D")  # another day starts at the top
    tui.focus = "timeline"
    tui._key("\x1b[<65;100;30M")  # the wheel over the Day pane
    assert tui.focus == "day"
    tui._key("\x1b[<65;100;5M")  # and over the Script
    assert tui.focus == "plan"


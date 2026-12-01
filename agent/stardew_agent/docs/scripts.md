# Scripts
How a script runs: blocking SDK calls, print, the limits, the sandbox, replacing a script, and what a wake-up contains.

## How a script runs
A script is ordinary Python, started with the `run(script, goal, slot="next")` tool. It runs in the background while you think. Each SDK call blocks until its action is finished in the game and returns its result; actions walk to their target themselves. Only one action runs at a time.

Before each action, and every couple of seconds during it, the farmer's own safety checks run: see `docs("exceptions#Safety")`. Anything unexpected raises an exception; uncaught, it ends the script and wakes you with the exception, its message and the line (see `docs("exceptions")`).

```python
gather("crops")      # blocks until every ripe crop here is picked
r = water()          # returns a dict, e.g. {"watered": 12, "still_dry": 0}
print("watered", r["watered"])
```

## What a script can use
- The SDK's plain functions, the world actions: `go`, `wait`, `sleep`, `soak`, `gather`, `water`, `till`, `plant`, `place`, `fish`, `fight`, `pet`, `talk`, `answer`, `guard`.
- Its live objects, read each time they're used, with their own calls: `farmer`, `day`, `here` (`here.find`, `here.map`, `here.info`, `here.shop`, `here.chests`), `places`, `backpack`, `catalog`, `recipes`, `people`, `quests`, `mine`, `cc` (the Community Center, `docs("cc")`), `screen` (`docs("facts#Reading facts")`).
- The records they give, with their own calls: an Item (`.eat()`, `.ship()`, ...), a Shop (`.buy()`, `.sell()`, `.stock()`), a Chest (`.put()`, `.take()`), a Person (`.talk()`), a Recipe (`.craft()`), a Place, a Thing; and `Tile(x, y)` and `Area(x1, y1, x2, y2)` to make tiles (`docs("moving#Tiles and areas")`).
- `help(go)`, `help(backpack)`, `help(chest.put)`: the same line as in the SDK list. `dir(x)` lists an object's fields and calls.
- Printing an object shows what you can read from it. A record prints every field it has, by name, leaving out the empty ones: `Item(name='Parsnip', count=5, price=35, category='Vegetable', energy=25, healing=11)`. A live object prints what it holds now: `farmer(energy=200, max_energy=270, ..., money=500, place='Farm', tile=Tile(64, 15, 'Farm'))`, `backpack(free=3, full=False, 9: Parsnip x5, Hoe, ...)`, `people(34: Abigail, Alex, ...)`. Good for a `query` when you aren't sure what something holds.
- Index: `docs("moving")`, `docs("gather")`, `docs("farming")`, `docs("fishing")`, `docs("mining")`, `docs("items")`, `docs("people")`, `docs("time")`, `docs("facts")`, `docs("screen")`.
- The judge: `check(situation)` and `pick(description, options)` (`docs("judge")`).
- `print(...)`, below.
- The exception classes, by name: `ActionFailed`, `Closed`, `NotEnough`, `Unreachable`, `Danger`, `LowHealth`, `LowEnergy`, `TimeToGoHome`, `Happened`, `Question`, `Cutscene`, `Unsure`, `Surprise`.
- Python's builtins and standard library.

## The sandbox
Scripts run in CPython compiled to WebAssembly, in a process of their own. There are no files, no network, no environment variables and no subprocesses. Imports from the standard library work (`math`, `random`, `itertools`, ...).

A script is refused before it starts (`run rejected, nothing changed: ...`) if it is longer than 20,000 characters or isn't valid Python (a `SyntaxError` with its line).

## Limits
- **30 minutes of real time** per script. Past that, the running action is stopped and the script ends.
- **200 printed lines** and **40,000 printed characters** per script; one line keeps at most 6,000 characters (enough for a map). Past either, the script is killed.
- Computation and memory (256 MB) are limited: a busy loop gets the script killed ("used too much computation").

When a limit kills a script, you're woken with the reason ("the script was ended: ...").

```python
items = backpack.items        # one call
seeds = [i for i in items if "Seeds" in i.name]
```

## print
`print(*parts, sep=" ")` leaves you a note, and the script carries on. A note doesn't wake you: it comes with the next wake-up (the script ending or raising, the next queued script starting). So when a script finds something you must decide on, end it there (or raise) rather than print and go on; and don't print every step: every action's result is already reported to you.

`notify(*parts, sep=" ")` is print that wakes you at once, while the script carries on: for a finding you'd act on before the script ends (queue the next script, or replace this one in slot 1). Every notify costs you a turn, so never notify progress.

## The script queue
There are 3 slots: slot 1 runs, slots 2 and 3 wait their turn.
- `run(..., slot="next")` (the default) appends to the queue, or starts the script at once if nothing runs. A full queue refuses it.
- When a script ends normally, the next one starts at once. You're woken when the last queued one starts, so you can queue what comes after.
- When a script fails (an exception, or it's killed), the queue is cleared (the wake-up says what was in it) and you're woken to decide again: what was queued often depended on the script before it.
- `run(..., slot=1)` replaces the running script at once: its process is killed and its current action stopped. There's nothing to clean up, and a script stopped on purpose doesn't wake you.
- `run(..., slot=2)` or `slot=3` replaces what waits there; `drop(slot)` deletes it (`drop(1)` stops the running script, and the next starts).

Every wake-up lists the slots.

When no script runs, the farmer isn't frozen: it keeps watch, fights monsters which come close (if it has a weapon), eats when badly hurt, flees or leaves the mine when hurt without food, and in the mines breaks rocks right beside it while energy is above 40. Don't rely on it for progress: the game clock is running.

## with until
`with until(...)` bounds a stretch of work: once any of its conditions is true, the running action stops at its next safe point (after the target, cast, tile or person it's on, never halfway), and the script goes on after the block. A trace line says which condition ended it.

```python
with until(time="5:00 pm", free=0):     # 5pm, or the backpack full
    while True:
        fish()
with until(have={"Wood": 50, "Stone": 50}):
    gather(["trees", "stone"])         # stops once the backpack holds both
with until(minutes=120):
    talk(nearby)
```

| condition | true when |
|---|---|
| `time="5:00 pm"` | the clock reaches it |
| `minutes=90` | 90 game minutes have passed since the block began |
| `have={"Wood": 50}` | the backpack holds at least that many of each |
| `got={"Fish": 5}` | the block has gained that many of each |
| `energy=60`, `health=40` | energy or health is down to that |
| `free=0` | that many free slots left, or fewer |
| `money=1000` | gold reaches it |

Several conditions: whichever comes first. Blocks nest; an outer block ending leaves the inner ones too. Actions with steps (gather, water, talking to several, fish, wait) stop between steps; any other action finishes, and the block ends before the next. The day's own guards (LowEnergy, TimeToGoHome) still apply inside.

## What wakes you
- the script ends, raises (uncaught), or is killed;
- the script calls `notify(...)` (it goes on running);
- the next queued script starts (so you can queue what comes after it);
- the player writes to you (marked PLAYER), or takes control and gives it back;
- the day ends (sleep or passing out).

## What a wake-up contains
1. Messages: the player's first (PLAYER), then notes.
2. "What happened": every action since the last wake-up, as `#id name args` with its result, what the journal recorded (items gained and lost, dialogue, letters, level-ups) and the status line; also what was printed, the judge's answers, and safety warnings.
3. "Meanwhile": what happened while no action ran.
4. "Woken because": why you were woken.
5. Screenshots the script took with `screen.shot()`.
6. "Farmer": the status line (date, time, place and tile, energy, health, money, free slots, any open menu, and after 6pm the time until you pass out), a text map of about 10 tiles around (x rulers on top, y down the left; the symbols are listed in `docs("facts#Here.map")`) with a "Nearby:" line naming exits, people and things with their tiles and a "Backpack:" line, and what's running.

So you don't need a script just to look around. The morning report adds the planner's goals and plan, your memory, last night's notes, and the day's facts with the inventory.

## Planning
Plan one stretch at a time (an errand, a few hours) and run it; plan the next with fresh facts. Don't leave the farmer idle while you think. Good patterns are in `docs("examples")`, and advice on what's worth doing in `docs("strategy")`.

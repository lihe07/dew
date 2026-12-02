# The screen
screen is the escape hatch for anything the other actions can't do: look at, click, type in and close menus, interact with tiles, send raw input, and take screenshots.

## screen
`screen` has `look()`, `click(target, right=False)`, `type(text)`, `close()`, `take(item="all", count=None)`, `interact(where, item=None)`, `raw(ops)` and `shot(radius=None, grid=False)`. `look()` returns the open menu's description itself (see `docs("screen#Screen.look")`); `click`, `type` and `close` return `{"menu": description}` for the menu open afterwards, or None when none is; `interact` returns `{"interacted": n}`, with `"menu"` added when a menu is open.

## Screen.look
`screen.look()` describes the open menu and how to work it from a script:
- a dialogue: `{"type": "DialogueBox", "speaker", "text", "choices": ["0: Yes", "1: No"], "how": "answer(N)"}`;
- a letter: `{"type": "LetterViewerMenu", "text", "how": "screen.close() also takes attached items"}`;
- a shop: its money and every item for sale with its number, price and stock;
- a chest: what's in it, numbered by slot;
- something given that didn't fit in the backpack (Willy's rod, a reward): `{"type": "ItemGrabMenu", "gift": [...], "how": ...}`: the next action takes it by itself (with the backpack full, the cheapest stack that's no tool and no bundle's need is dropped on the ground to make room, and a message says what), or `screen.take()` takes it now;
- with no menu open: `{"type": None, "text": "no menu is open"}`;
- anything else: its `text`, `tabs`, what the cursor holds, and `components`, numbered: `"12: OK"`, `"3: Floor 40"`.

## Screen.take
`screen.take(item="all", count=None)` takes from the open item menu (a gift that didn't fit, a chest, a fishing treasure) into the backpack: everything, or one named item (and up to count). Returns `{"moved": [...], "count": n}`. Raises `NotEnough` when the backpack is full, `ActionFailed` when no item menu is open.

## Screen.click
`screen.click(target)` clicks a component of the open menu, by its number from `look`, or by its name, label or field (no case), or a tab by name. `right=True` right-clicks. Raises `ActionFailed` for `nothing called 'X' here; use screen.look()`.

`screen.click((x, y))` clicks at a pixel of the script's last `screen.shot()`, which must be uncropped (`that needs an uncropped screenshot`).

Returns `{"menu": description}` for the menu open afterwards, or None when the click closed it.

```python
screen.click("OK")
```

## Screen.type
`screen.type("Mochi")` types into the menu's text box (replacing what's there), like a name for an animal. Returns `{"menu": description}`.

## Screen.close
`screen.close()` closes the open menu: plays dialogue through, pages through letters (taking attached items and accepting quests), stows what the cursor holds. Returns None, or `{"menu": description}` when another menu is open after it (like the next letter). Raises `ActionFailed` when closing would destroy items left in it (take them first), or when the menu can't be closed now.

## Screen.interact
`screen.interact(where, item=None)` walks beside each tile of `where` (a tile, an Area, or a list of tiles or things, `docs("moving#Tiles and areas")`) and presses the action button on it, holding `item` if given (else empty hands): opening things, loading machines, reading signs, shaking bushes, using the mailbox. It stops at the first menu that needs you. Returns `{"interacted": n}`, plus `"menu"` with the open menu's description. Raises `TypeError` without tiles, and an error if a single tile can't be reached.

```python
r = screen.interact((30, 12), item="Copper Ore")   # load a furnace
print(r)
```

## Screen.raw
`screen.raw([...])` sends 1 to 20 low-level instructions, each a dict with `"op"`: `"input"` (keys or buttons held, a cursor position or `"tile"`), `"step"` (`{"op": "step", "n": 30}` advances 30 game ticks, at most 1,200), or `"read"`. Every key is released afterwards. Use it only when nothing else works; anything else is refused (`raw only allows input, step, and read`).

## Screen.shot
`screen.shot(radius=None, grid=False)`

Takes a screenshot that you'll see at your next wake-up (the script gets a note, not the picture); people and things are labelled `name (x,y)`. `radius` (2 to 20) crops it around the farmer; `grid=True` overlays tile coordinates. For clicking at pixels with `screen.click((x, y))`, take it uncropped. You can also take one yourself with the `screenshot` tool without disturbing the script.

## Reading mail
`read_mail()` reads every letter in the mailbox and takes what they hold (`docs("time#read_mail")`). By hand, as a fallback: on the Farm, `screen.interact(here.find("interactables", "mail")[0])` opens the next letter, `screen.close()` pages through it (taking an attached item, accepting a quest); once per letter.

## Elevators, the bus, and other menus
Menus that `go` can't walk through are worked with `interact` then `click`: the mine elevator (a component per floor, like `"40"`), the bus ticket machine, a minecart. Look first, then click:

```python
lift = here.find("interactables", "MineElevator")     # in the Mine entrance
r = screen.interact(lift[0])
print(r.get("menu"))                                   # then e.g. screen.click("40")
```

Menus left open by an earlier step (a chest, a shop, the pause menu) are closed by the next action automatically; others raise `Question` until handled (`docs("exceptions#Questions and cutscenes")`).

# Community Center
The bundles (`cc`): what each still needs, what you carry for them, and handing items in with `cc.give()`; how the Community Center opens.

## cc
`cc` is read live, each time it's used. `print(cc)` shows `cc(open=True, rooms_done=1, bundles_done=10, bundles_total=30)`.
- `cc.open`: whether bundles can be handed in now (`docs("cc#Opening the Community Center")`).
- `cc.rooms_done`: rooms finished, 0 to 6. `cc.bundles_done`, `cc.bundles_total` (30): bundles.
- `cc.bundles`: every bundle of the six rooms, as Bundles (`docs("cc#cc.bundles")`). Joja's Missing Bundle isn't one of them.
- `cc.missing`: `{bundle: what it still takes}`, for the unfinished bundles in rooms whose scroll is up: `{"Spring Crops": ["Parsnip", "Cauliflower"], "Construction": ["Wood x99", "Stone x99"], ...}`.
- `cc.can_give`: the same, but only what you carry now, by the bundle's rules: `{"Spring Crops": ["Parsnip"]}`. An item two bundles want is listed under both, but goes in once.

```python
print(cc.can_give)
for name, needs in cc.missing.items():
    print(name, needs)
```

## cc.bundles
A list of Bundle records, a snapshot:
| field | what |
|---|---|
| `.name` | like `"Spring Crops"`; the Vault's are named by their price, like `"2,500g"` |
| `.room` | `"Pantry"`, `"Crafts Room"`, `"Fish Tank"`, `"Boiler Room"`, `"Vault"` or `"Bulletin Board"` |
| `.done` | finished |
| `.needs` | what it still takes (empty when done): `"Parsnip"`, `"Wood x99"` (99 in one go, from any stacks), `"Parsnip (gold) x5"` (gold or iridium) |
| `.given` | what's been handed in |
| `.slots` | how many of its needs finish it: some bundles take any 5 of 9, so `.needs` can list more than is left to give |
| `.open` | whether its room's scroll is up, so it takes items; the rooms open as bundles are done |
| `.reward` | what finishing it gives, like `"Speed-Gro"` |

A bundle takes an item of the quality it asks or better, so a gold Parsnip also fills a plain Parsnip need: keep the gold ones for Quality Crops.

## CommunityCenter.give
`cc.give(bundle=None)` (a bundle, or an item it takes, like `"Sunfish"`) first takes from the farm's chests what the open bundles still need and you don't carry (returned as `"from_chests"`), then walks to the Community Center and, room by room, opens the room's scroll and hands in everything you carry that its open bundles need, as you would by clicking: the game takes what fits. Bundles that what you carry finishes go first, then those asking for quality, and lower qualities are given first. A need of 99 can be made up of several stacks. Rewards are taken from the scroll as you go.

It gives only from the backpack: bundle items kept in a chest have to be taken out first (`chest.take(...)`, `docs("items/chests")`), so fetch them on the way: `cc.missing` says what to bring.

`cc.give("Quality Crops")` (a name, any case, or a Bundle) gives only to that bundle. The Vault's bundles take gold, not items, and only `cc.give("2,500g")` pays for one; nothing else spends money.

Returns `{"given": ["Parsnip -> Spring Crops", "Wood x198 -> Construction"], "count": 2, "completed": ["Spring Crops"], "rooms_done": 1, "rewards": ["Speed-Gro x20"]}`: what left your backpack, by bundle, the bundles finished, and the rooms now done. `"note"` says why nothing was given (`"you carry nothing the open bundles need"`, `"Spring Crops is already done"`), or that the backpack was too full for a reward, which waits at the scroll. `"stopped"` says why it ended early, after giving some.

When the door is open but no scroll has been looked at yet, it looks at the Crafts Room's (the step that sends for the Wizard) and returns `{"given": [], "count": 0, ..., "note": ...}` saying what's next. Raises `Closed` while the Community Center is locked, or you can't read the Junimos' scrolls yet, or the named bundle's room isn't open (the message says what to do); `NotEnough` when a Vault bundle costs more than you have; `ActionFailed` for a bundle name that doesn't exist (with the nearest names).

```python
if cc.open and cc.can_give:
    print(cc.give())
```

A finished room plays a short scene of the Junimos restoring it; `give` waits for it.

## Opening the Community Center
`cc.closed` says which step you're at and what to do next (None once bundles can be handed in), and `print(cc)` shows it: check it instead of looking the steps up.
- From Spring 5, on a day without rain, walk from the `BusStop` into `Town` between 8am and 1pm: Lewis opens the door. Until then `give` raises `Closed`.
- Look at the golden scroll in the Crafts Room: `cc.give()` does it (it walks there, looks, and returns with a note); by hand it's `go("CommunityCenter")`, `screen.interact((14, 23))`, `screen.close()`. You can't read it yet, but looking sends for the Wizard.
- The next day the Wizard writes: visit the `WizardHouse` (his tower in the Cindersap Forest), and his scene teaches you the Junimos' writing. Then `cc.open` is True.
- The Crafts Room's scroll is up first; the Pantry and the Fish Tank open after 1 bundle is done, the Boiler Room after 2, the Bulletin Board after 3, the Vault after 4.

# Outdoors
The mines, fishing and foraging in depth: which floors give what, when a trip pays, luck, food, the best fish by place, season and weather, forage worth a walk, and the Skull Cavern later on.

## Mine floors
| floors | ore and finds | notes |
|---|---|---|
| 1-39 | copper (from floor 2), amethyst, topaz | 12 has a ladder at the end of its path |
| 40 | Slingshot in the chest | icy section starts |
| 41-79 | iron, jade, aquamarine, frozen geodes | dust sprites drop coal; 52 has a ladder at the end |
| 80 | | lava section starts |
| 81-119 | gold, ruby, emerald, magma geodes; mystic stones from 101 | 92 has a ladder at the end |
| 120 | the Skull Key | the bottom: opens the Skull Cavern |
- Floors that are multiples of 10 have no monsters and a one-time chest (30 has none).
- A tool upgrade at Clint's costs 5 copper bars and 2,000g, then 5 iron bars and 5,000g, then 5 gold bars and 10,000g; a bar is 5 ore and 1 coal smelted. So 25 ore and 5 coal per upgrade, and the tool is gone for two days.
- Progress is kept only at elevator stops: when leaving, if the next multiple of 5 is a floor or two away, push on to it (`docs("mining#Floors and the elevator")`).

## When to go down
- Rainy days, and days with no crops to tend. Check `day.luck` first: luck changes the chance of a ladder from each rock (base 2%, up to +2.5% on the best days, down to almost nothing on the worst), and of gem nodes, geodes, coal and crates.
- Good or very good luck: go deep. Bad or very bad: fish or forage instead, or mine only for ore near an elevator stop.
- The fewer rocks left on a floor, the likelier the next one drops a ladder; killing a monster also has a 15% chance.
- Leave by about 10:30pm, or when `day.minutes_left` is under about 330 (`docs("mining#Getting out")`).

```python
plan = "mines" if day.luck in ("good", "very good") or "Rain" in day.weather else "fish"
print(plan, day.luck, day.weather, mine.deepest)
```

## Food for the mines
- Free food in season: salmonberries (Spring 15-18) and blackberries (Fall 8-11) heal 11 and give 25 energy each. Shake the bushes (`docs("gather#Good practice")`) and carry a stack.
- Each forage item heals little, so carry several; the guard eats the cheapest healer first (`docs("mining/combat#Food")`).
- `print([(i.name, i.count, i.healing) for i in backpack.food])` before going in.

## Fishing spots
`fish` fishes where you stand: `go` there first (`docs("fishing#fish")`). Prices are base prices.
| place | season | worth it | when |
|---|---|---|---|
| `Beach` | Summer | Super Cucumber 250, Pufferfish 200, Octopus 150 | cucumber 6pm-2am, puffer 12-4pm sun, octopus 6am-1pm |
| `Beach` | Fall | Super Cucumber 250, Eel 85 (rain) | evening |
| `Beach` | Winter | Squid 80, Tuna 100 | squid 6pm-2am |
| `Mountain` lake | all year | Largemouth Bass 100, Bullhead 75 | bass 6am-7pm |
| `Mountain` lake | Summer, Winter | Sturgeon 200 | 6am-7pm |
| `Town`, `Forest` river | Fall, Winter | Tiger Trout 150 | 6am-7pm |
| `Town`, `Forest` river | Summer, Winter | Pike 100 | any time |
| `Forest` river | Summer | Dorado 100 | 6am-7pm |
| `Forest` pond, `Mountain` lake | Fall, Winter | Midnight Carp 150 | 10pm-2am |
- The Forest has a river and a pond: look with `here.map()` and pass one water tile, `fish(4, at=(x, y))`.
- Mine floors 20, 60 and 100 have water with Stonefish 300, Ice Pip 500 and Lava Eel 700: `mine.descend(to=60)`, then `fish(3)`.

## Rain and fishing
- Rain only: Catfish 200 (river, Spring and Fall), Walleye 105 (river, pond or lake, Fall, noon on), Shad 60 (river, Spring to Fall), Eel 85 (Beach, Spring and Fall, 4pm on), Red Snapper 50 (Beach, Summer and Fall).
- Sun only: Pufferfish, Rainbow Trout, Sunfish.
- A rainy Spring or Fall day: the river in `Town` or `Forest` for catfish is the best use of it.
- Good luck also raises the chance of treasure chests.

## Forage worth picking
| season | item (price) | where |
|---|---|---|
| Spring | Leek 60, Wild Horseradish 50, Dandelion 40, Daffodil 30 | `Mountain`, `Backwoods`, `Forest`, `Town` |
| Spring | Spring Onion 8 | `Forest`, the island in the southeast; new ones daily |
| Summer | Grape 80, Spice Berry 80, Sweet Pea 50 | `Mountain`, `Backwoods`, `Forest`, `Town` |
| Fall | Hazelnut 90, Wild Plum 80, Common Mushroom 40 | `Mountain`, `BusStop`, `Railroad`, `Forest` |
| Winter | Crystal Fruit 150, Holly 80, Crocus 60 | `Railroad`, `Forest`, `Mountain`, `Backwoods` |
| any | Rainbow Shell 300 (Summer), Nautilus Shell 120 (Winter), Coral 80, Clam 50 | `Beach` |
- Each map spawns at most six ordinary forage items a week; anything not picked is cleared on Saturday night. One round per place a week, on Saturday or sooner, gets it all: `gather("forage")` in each (`docs("examples#An evening of foraging and shipping")`).

## Skull Cavern
- Later: the Skull Key from floor 120 opens it, in the Desert (by bus, `docs("screen#Elevators, the bus, and other menus")`). `mine.cave` is `"skull"` there.
- No elevator: every visit starts at floor 1, and `mine.deepest_skull` is only a record.
- A fifth of rock ladders are shafts, which drop several floors and cost 3 health per floor skipped; `mine.descend()` takes them.
- Iridium gets common deeper down. Reaching floor 25 once completes Qi's Challenge (10,000g).

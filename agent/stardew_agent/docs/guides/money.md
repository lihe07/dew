# Money and the year-1 plan
Which crops pay best each season, when to buy the backpack and tool upgrades, the bundles worth doing early, selling vs shipping, artisan basics, and a year-1 timeline.

## Gold per day
Profit per tile per day, normal quality, seeds from Pierre's, planted on day 1 (the wiki's numbers; confirm with `catalog[...].crop` and `shop.stock()`). Basics of crop timing: `docs("strategy#Seasons and crops")`.

| season | crop | seed | grows | regrows | sells | g/day |
|---|---|---|---|---|---|---|
| spring | Strawberry | 100g (Egg Festival) | 8 days | every 4 | 120 | ~11.7 from day 13 |
| spring | Potato | 50g | 6 | no | 80 (sometimes 2) | ~8.3 |
| spring | Cauliflower | 80g | 12 | no | 175 | ~7.9 |
| spring | Green Bean (Bean Starter) | 60g | 10 | every 3 | 40 | ~7.2 |
| summer | Blueberry | 80g | 13 | every 4, 3 berries | 50 each | ~20.8 |
| summer | Melon | 80g | 12 | no | 250 | ~14.2 |
| summer | Hot Pepper | 40g | 5 | every 3 | 40 | ~10.8 |
| fall | Cranberries | 240g | 7 | every 5, 2 berries | 75 each | ~18.9 |
| fall | Pumpkin | 100g | 13 | no | 320 | ~16.9 |
| fall | Grape (Grape Starter, trellis) | 60g | 10 | every 3 | 80 | ~16.8 |

- Regrowing crops earn their g/day only if planted early: buy them on day 1 of the season (shop the day before if day 1 is a Wednesday or a festival).
- Single-harvest crops: replant the same tiles at once after `gather("crops")`, while `days <= 28 - day.day`.
- Every planted tile costs watering energy each day, so spend tiles on the best crop you can afford, not on many cheap ones.
- Trellis crops (grapes, hops) block walking: plant them in rows with paths between.
- Starfruit and Rhubarb are sold only at the desert Oasis, which needs the bus repaired (the Vault, 42,500g): not a year-1 plan.

## When to buy what
- Bigger backpack, 2,000g, as soon as the spring seeds are paid for: `docs("items/shops#The bigger backpack")`.
- Copper tools at Clint's: 2,000g and 5 Copper Bars each (a bar is 5 Copper Ore and 1 Coal in a furnace). Steel: 5,000g and 5 Iron Bars.
- An upgrade takes 2 days: you drop the tool off, spend the next day without it, and pick it up at Clint's the day after.
- Watering can first: water, then drop it off on a day when `day.tomorrow` is rain, so the rain covers the day without it. It comes back full, holding 55 instead of 40. Winter, with nothing to water, also suits the can and the hoe.
- There's no upgrade call: at Clint's counter use `screen.interact` and pick the upgrade from `screen.look()` (`docs("screen#Screen.interact")`). Check the result with the tool's `.upgrade` (`docs("items#Item fields")`).
- Ore comes from the mines on rainy days: `docs("strategy#Mining")`.

## Community Center bundles
- To open it: from Spring 5, on a day without rain, walk from the `BusStop` into `Town` between 8am and 1pm. Then read the golden scroll inside, and visit the `WizardHouse` when his letter comes (`docs("cc#Opening the Community Center")`).
- Worth doing in year 1 (each needs one of each item, any quality unless stated):

| bundle | items | reward |
|---|---|---|
| Spring Crops | Parsnip, Green Bean, Cauliflower, Potato | 20 Speed-Gro (10% faster growth) |
| Spring Foraging | Wild Horseradish, Daffodil, Leek, Dandelion | 30 Spring Seeds |
| Summer Crops | Tomato, Hot Pepper, Blueberry, Melon | Quality Sprinkler |
| Fall Crops | Corn, Eggplant, Pumpkin, Yam | Bee House |
| Quality Crops | 5 gold Parsnip, Melon, Pumpkin, Corn | Preserves Jar |

- Finishing the Pantry (the crop bundles plus Animal and Artisan) restores the greenhouse; finishing the Crafts Room repairs the bridge to the Quarry.
- Why early: crops grow only in their season, so a missed item waits a year. Keep one of each from every harvest in a chest (`docs("items/chests")`) before shipping the rest.
- Hand bundles in with `cc.give()`; `cc.missing` says what's left and `cc.can_give` what you carry for them (`docs("cc")`).

## Selling vs shipping
- Same price either way (`docs("items/shops#Shop.sell")`). Sell at the shop when you need the money now, like seeds this morning; ship everything else overnight (`docs("items/shipping")`).
- Quality stacks sell for more and are separate stacks (`.quality`; name one as `"Melon (gold)"`): keep gold ones the bundles ask for.

```python
crops = ["Parsnip", "Green Bean", "Cauliflower", "Potato"]
for i in backpack.items:
    if i.name in crops:
        if i.count > 1:
            i.ship(i.count - 1)          # one of each stays for the bundle
        crops.remove(i.name)
```

## Artisan goods
- Preserves Jar: recipe at farming level 4 (50 Wood, 40 Stone, 8 Coal). Fruit makes Jelly, vegetables make Pickles, in 2-3 days, worth 2 x base price + 50: best for cheap produce (a 40g Hot Pepper becomes 130g).
- Keg: recipe at farming level 8. Wine is 3 x the fruit's price in about 6 days; juice 2.25 x most vegetables in 4.
- Craft with `recipes["Preserves Jar"].craft()`, `place` it, load it with `screen.interact(tile, item="Hot Pepper")`, collect with `gather("machines")` (`docs("farming/animals#Machines and forage")`).

## Year-1 timeline
- Spring 1-12: parsnips, potatoes, cauliflower; keep one of each for the bundle; forage the Spring Foraging items. Open the Community Center from Spring 5.
- Spring 13: Egg Festival, strawberry seeds (100g). Then the backpack (2,000g).
- End of spring: plant only what finishes; save cash for Summer 1.
- Summer 1: as many blueberries as you can water, melons with the rest. Copper ore on rainy days; copper watering can before a rainy day.
- Fall 1: cranberries and pumpkins; aim for gold pumpkins and corn for Quality Crops.
- Winter: no outdoor crops. Mines, fishing, friends, and tool upgrades while there's nothing to water.

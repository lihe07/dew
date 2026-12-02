# The Community Center route
How to finish every bundle in as few days as possible (the standard bundles, not the remixed ones). `cc.missing` says what's left; this says in what order and where things come from.

## The rule
Season first: an item that only exists this season (a crop, a forage, a fish) waits a whole year if missed, so it beats anything that can be done any time (bars, minerals, money). Crops take days to grow, so plant on the first day you can, before anything else. Keep one of each bundle item: never ship or eat the last one.

Keep the backpack from filling: 12 slots fill in a morning, and a full backpack stops gathering, foraging, fishing and gifts. Day 1-2: `recipes["Chest"].craft()` (50 Wood) and place it by the farmhouse; each morning `here.chests[0].put("all")` (tools stay) and take back what the day needs; ship what's only worth money. Buy the bigger backpack (2,000g, Pierre's) as soon as it won't stall seeds.

## Spring (opens Spring 5; the bundles from Spring 6)
- **Spring Foraging** (Crafts Room): Wild Horseradish, Daffodil, Leek, Dandelion. Forage in the Forest, Mountain and town edges.
- **Spring Crops** (Pantry): Parsnip (4 days), Potato (6), Green Bean (10, a trellis), Cauliflower (12). Buy and plant them on Spring 1-2 (Pierre's): Cauliflower and Green Bean planted after Spring 16 don't ripen in time.
- **Construction** (Crafts Room): Wood x99 (twice), Stone x99, Hardwood x10. Hardwood comes from large stumps and logs, which need a copper axe (Clint), or from the Secret Woods.
- Spring fish (Fish Tank, open after the first bundle): Catfish and Shad (rain, river), Sunfish (river, sun), Bullhead, Largemouth Bass and Carp (mountain lake), Sardine (beach), Eel (rain, beach, evening).
- **Crab Pot** (Fish Tank): any 5 of Lobster, Crayfish, Crab, Cockle, Mussel, Shrimp, Snail, Periwinkle, Oyster, Clam. Cockle, Mussel, Oyster and Clam are beach forage; crab pots (Willy's, Fishing level 3) catch the rest.

## Any season
- **Boiler Room**: Blacksmith's (Copper, Iron and Gold Bars: smelt ore in a furnace), Geologist's (Quartz, Earth Crystal from mine floors 1-39, Frozen Tear from 40-79, Fire Quartz from 80-119), Adventurer's (two of: Slime x99, Bat Wing x10, Solar Essence, Void Essence: monster drops). The mines pay for all three: go deep early.
- **Vault**: 2,500g, 5,000g, 10,000g, 25,000g. Last: money grows over the year; pay a stage when it won't stall seeds or upgrades.
- **Bulletin Board** and **Pantry**'s Quality, Animal and Artisan bundles need cooking, dyes, animals and machines: summer and later.

## Summer
- **Summer Crops**: Tomato, Hot Pepper, Blueberry, Melon. Plant on Summer 1 (Melon 12 days, Blueberry 13).
- **Summer Foraging**: Grape, Spice Berry, Sweet Pea.
- Summer fish: Tuna (ocean), Pufferfish (ocean, sun, afternoon), Red Snapper (rain), Tilapia (ocean), Sturgeon (lake). Specialty: Pufferfish, Ghostfish (mines 20/60), Sandfish (desert), Woodskip (Secret Woods).

## Fall and Winter
- **Fall Crops**: Corn, Eggplant, Pumpkin, Yam. **Fall Foraging**: Common Mushroom, Wild Plum, Hazelnut, Blackberry.
- **Winter Foraging**: Winter Root, Crystal Fruit, Snow Yam, Crocus. Night fish (Walleye: fall rain) and Tiger Trout (fall, winter river).

## Rooms open as bundles are done
The Crafts Room first; the Pantry and the Fish Tank after 1 bundle, the Boiler Room after 2, the Bulletin Board after 3, the Vault after 4. Until a room is open, keep its items (a chest is fine: `cc.give()` takes them from the farm's chests).

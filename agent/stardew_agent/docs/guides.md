# Guides
Common game knowledge and the patterns that use it: greeting everyone, checking before a long walk, the calendar, rainy days, and what to ask with query.

## More guides
- `docs("guides/friendship")`: gifts that are safe without a lookup, cheap loves, who's at the Saloon when, birthdays, what costs friendship.
- `docs("guides/money")`: gold per day by crop and season, when to buy the backpack and tool upgrades, the bundles worth doing early, a year-1 timeline.
- `docs("guides/community_center")`: the bundles in the order that finishes them fastest: what's seasonal, what to plant on day one, where each item comes from.
- `docs("guides/outdoors")`: which mine floors give what, when a mine trip pays, the best fish by place, season and weather, forage worth a walk.

## Greeting everyone
Talking to everyone you've met once a day is free friendship. Who you can reach depends on the hour:
- 9am to 5pm most people are out: in town, at work, or on their walks. This is the easy time.
- Homes are open in the day and locked at night: most family homes about 9am to 8pm (1 Willow Lane, the Trailer), Leah's cottage 10am to 6pm. Bedrooms open only at 2 hearts with whoever sleeps there. A locked door makes `go` and `talk` raise `Closed`.
- Evenings, many people gather at the `Saloon` (open noon to midnight), especially on Fridays.
- On rainy days many stay home, so greet them in the day while their doors are open.

First ask where everyone is, with `query` (nothing moves, the answer comes back at once):
```python
print(day.time, day.weather)
print([(p.name, p.place) for p in people if p.met and not p.talked_today])
```
`place` is None for someone away today: skip them. Keep the round to people close by: one through the whole valley takes all day, and the Wizard, the Dwarf and Krobus aren't reachable early on, so filter on how far their place is (`places[p.place].minutes`). Then visit the rest in one `talk` with the whole list, not a loop of `talk`s: it goes nearest first and looks again after each talk, since people walk about, and someone who can't be reached doesn't stop the round:
```python
todo = [p.name for p in people if p.met and not p.talked_today and p.place and (places[p.place].minutes or 0) < 40]
if todo:
    for r in talk(todo):
        print(r)
```
Remember the hours you learn (like `house.leah.hours: 10am-6pm`), and who is usually where at what time.

## Before a long walk
Check that the place is open and that there's time, in one `query`:
```python
for name in ["SeedShop", "Blacksmith", "FishShop"]:
    p = places[name]
    print(name, "open" if p.open else "closed", p.hours, p.minutes, "minutes away")
print(day.time, day.minutes_left, "minutes until 2am")
```
A shop that's closed now: do farm work first and go when it opens, or catch `Closed` and `wait("9:00 am")` (`docs("moving#Doors and locked buildings")`). Keep the walk home in the sum: from the mines or the beach it takes an hour or more (`docs("time#Getting home")`).

## The calendar
`day.festival` says whether there's a festival today: the shops close for it, so shop the day before. The festivals (the game's dates):
- Spring: Egg Festival 13, Desert Festival 15-17 (needs the bus repaired), Flower Dance 24.
- Summer: Luau 11, Trout Derby 20-21, Dance of the Moonlight Jellies 28.
- Fall: Stardew Valley Fair 16, Spirit's Eve 27.
- Winter: Festival of Ice 8, SquidFest 12-13 (shops stay open), Night Market 15-17, Feast of the Winter Star 25.

The traveling cart is in Cindersap Forest on Fridays and Sundays, 6am to 8pm, with rare seeds and items. Pierre's is closed on Wednesdays and Marnie's on Mondays and Tuesdays (`docs("items/shops#Opening hours")`). `day.birthday` names today's birthday (`docs("people#Birthdays")`).

## Rainy days
Rain waters the crops, so skip `water()`. It's a good day for the mines (`docs("mining")`) or fishing, since rain brings better fish to rivers and lakes (`docs("fishing")`). `day.tomorrow` tells you tomorrow's weather, so you can plan around it.

## What to ask with query
`query` answers at once and doesn't stop the running script, so ask before you plan:
- Who's where and who's left to greet: `[(p.name, p.place) for p in people if p.met and not p.talked_today]`.
- What's open and how far: `places["SeedShop"].open`, `.hours`, `.minutes`.
- Whether there's time: `day.time`, `day.minutes_left`.
- What needs doing here: `len(here.find("crops"))`, `len(here.find("crops_thirsty"))` (`here` is only where you are now).
- What you can afford: `farmer.money`, `catalog["Melon Seeds"].crop`.
- Room and food: `backpack.free`, `[(i.name, i.energy) for i in backpack.items if i.energy > 0]`.

More patterns as whole scripts: `docs("examples")`. What's worth doing: `docs("strategy")`.

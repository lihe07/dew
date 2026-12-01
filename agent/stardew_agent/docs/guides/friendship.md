# Friendship and villagers
Making friends fast: the points, gifts that are safe without a lookup, cheap gifts by season, who loves what cheap thing, who's at the Saloon when, birthdays, and what costs friendship.

## The numbers
- 250 points a heart. Talking once a day: +20. Gift: loved +80, liked +45, neutral +20, disliked -20, hated -40.
- A liked or loved gift of silver, gold or iridium quality gives x1.1, x1.25, x1.5. A normal loved gift still beats an iridium liked one.
- The week starts on Sunday: `.gifts_this_week` resets then. Giving both gifts in a week adds +10 that Sunday.
- An item delivery quest (`quests`) gives +150 with whoever asked. Stardrop Tea gives +250 to anyone, outside the weekly limit.
- A week of daily talks is +140; two loved gifts are +160. Do both. The daily round: `docs("guides#Greeting everyone")`.

## Safe gifts
Universal loves (only two exceptions): Pearl, Rabbit's Foot (Penny hates it), Prismatic Shard (Haley hates it), Golden Pumpkin, Magic Rock Candy, Stardrop Tea.

Liked by nearly everyone, each with its exceptions:
- Earth Crystal: everyone but Linus and Pierre. The safest cheap gift; it comes from the mines.
- Flowers (not Poppy): Tulip, Blue Jazz, Sweet Pea, Summer Spangle, Sunflower, Fairy Rose, Crocus. Sebastian, George and Clint dislike them.
- Gems like Amethyst and Topaz: Leah, Linus and Pierre dislike them.
- Cooked dishes: liked by most; Salad (Saloon) by all but Willy, Leo and Krobus.
- Vegetables (Parsnip, Cauliflower, Pumpkin, Yam...): Abigail, Haley, Jas, Sam and Vincent dislike them.
- Artisan goods: Jas and Vincent hate nearly all; Sebastian hates all but Coffee and Green Tea.

Never give: trash, Poppy (except to Penny, who loves it), Sap, Seaweed, Green Algae, Red Mushroom, Carp, Copper Ore, Iron Ore, Sugar, Hay, bait, monster loot (all hated); fish, Wood, Stone, Clay, Fiber, seeds, Spring Onion, Cave Carrot, Driftwood, Holly, Quartz (disliked or worse by many).

## Cheap gifts by season, year 1
- Spring: Tulip and Blue Jazz (grow them); Leek for George (loves), Leah, Linus, Harvey, Penny. Not Daffodil: Jodi hates it.
- Summer: Sweet Pea (forage), Summer Spangle, Sunflower.
- Fall: Blackberry for Leah, Linus, Harvey, Pam, Shane, Elliott, Robin, Demetrius, Jodi; Fairy Rose; Pumpkin.
- Winter: Crocus (forage); Crystal Fruit, Snow Yam, Winter Root for Leah, Linus, Harvey. Not Holly: most hate it.
- Any time: Earth Crystal, gems, Salad (220g) and Spaghetti (240g) at the `Saloon`.

## Cheap loves
| who | loves |
|---|---|
| Pam | Parsnip |
| Maru | Cauliflower |
| George | Leek |
| Evelyn | Tulip, Fairy Rose |
| Caroline | Summer Spangle |
| Haley | Sunflower |
| Abigail | Amethyst, Pumpkin |
| Emily, Clint | Amethyst, Topaz (any gem but Diamond) |
| Linus | Yam |
| Willy | Pumpkin |
| Leah | Salad |
| Robin | Spaghetti |
| Harvey | Coffee |
| Penny | Poppy |
| Jas | Fairy Rose |
| Sandy | Sweet Pea, Crocus, Daffodil |

Easy early friends: Pam, Maru, George, Evelyn (spring crops and forage), Leah, Linus and Harvey (like most forage), Emily, Clint and Abigail (mine gems). Remember the rest you learn (`docs("people#Friendship")`).

## Who's at the Saloon
- Most evenings: Gus (the bar, all day), Emily (works there from about 4pm), Pam and Shane (from about 5pm), Clint (from about 8pm).
- Fridays add Abigail, Sam, Sebastian, Robin and Demetrius, Pierre, Willy, and Lewis late. Leah comes on Fridays, Saturdays and rainy days.
- So a Friday evening there reaches a dozen people with one `talk` round:
```python
if day.weekday == "Fri":
    go("Saloon")
    wait("6:00 pm")          # returns at once if it's later
    todo = [p.name for p in here.people if p.met and not p.talked_today]
    print(talk(todo))
```
Daytime, people at work: Pierre at `SeedShop`, Clint at `Blacksmith`, Robin at `ScienceHouse`, Marnie at `AnimalShop`, Willy at `FishShop`, Harvey at `Hospital` in the morning (`docs("items/shops#Opening hours")`).

## Birthdays
- A birthday gift counts x8 (loved +640, liked +360) and is allowed even after two gifts that week. A disliked or hated one hurts x8 too.
- Keep a loved gift ready for the week's birthdays; `docs("people#Birthdays")`, `docs("examples#A gift round on a birthday")`.
```python
soon = [(p.name, p.birthday) for p in people if p.birthday
        and p.birthday.lower().split()[0] == day.season.lower()
        and 0 <= int(p.birthday.split()[1]) - day.day <= 7]
print(soon)
```

## Hearts and what they open
- Heart events are cutscenes that play when you enter a certain place at enough hearts (`docs("people#Cutscenes")`).
- 2 hearts with anyone who sleeps in a bedroom opens it for good, even if hearts fall later.
- Marriage candidates stop at 8 hearts until given a Bouquet.

## What costs friendship
- Not talking: -2 a day (stops at 10 hearts, or at 8 for an unbouquetted marriage candidate). Small; a missed day doesn't matter.
- Disliked and hated gifts, x8 on birthdays.
- Searching a garbage can with someone within 7 tiles: -25 (Linus: +5).
- Hitting someone with the slingshot: -30.

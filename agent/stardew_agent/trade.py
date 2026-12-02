"""Shipping, shops, and containers."""

from __future__ import annotations


from . import driver as d
from .common import ActionError, Interrupted, Tile, quality, unknown


COUNTERS = ("Buy", "OpenShop", "Blacksmith", "Carpenter", "AnimalShop", "Saloon", "IceCreamStand", "Theater_BoxOffice")


def counter(action: str) -> bool:
    """Whether a tile action is a shop counter."""
    return action.split(" ")[0] in COUNTERS


class Trade:
    """Mixin for Game: things that change hands."""

    async def ship(self, query: str, count: int | None = None) -> dict:
        item = await self.find_item(query)
        if not item["shippable"]:  # a tool, say: noted, not failed (16 ship-everything loops ended on the Axe)
            return {"shipped": None, "count": 0, "note": f"{item['name']} can't be shipped, so it stays in the backpack"}
        bins = await self.read({"from": "locations['Farm'].building_rows", "where": "name == 'Shipping Bin' and days_left == 0"})
        if not bins:
            raise ActionError("there's no shipping bin")
        bin = bins[0]
        await self.go("Farm")
        target = (await self.go((bin["x"], bin["y"]), beside=True, what="the shipping bin")).target
        await self.empty_hands()
        await self.act(target)
        await self.step(60, "state.menu")
        if await self.read("menu.type") != "ItemGrabMenu":
            raise ActionError("the shipping bin didn't open")
        moved = await self.move_stack(True, item["slot"], count)
        await self.close_menu()
        worth = (item.get("price") or 0) * moved
        if moved:
            self.sales.append(f"{item['name']}{quality(item)} x{moved} shipped (~{worth}g)")
        if moved < min(count or item["stack"], item["stack"]):
            raise ActionError(f"only {moved} of {count or item['stack']} {item['name']} were shipped")
        return {"shipped": f"{item['name']}{quality(item)} x{moved}", "count": moved, "worth_about": worth}

    async def grid(self, player: bool) -> list[dict]:
        """The open menu's slots: the backpack's, or the container's."""
        if player:
            return await self.backpack()
        grid = next((g for g in await self.read("menu.inventories") or [] if not g["player"]), None)
        if not grid:
            raise ActionError("this menu has no container")
        return grid["slots"]

    async def take_gift(self) -> dict:
        """Empty a gift menu that holds what didn't fit in the backpack (Willy's rod, a reward: the game won't let it close with
        anything in it, and nothing else can be done meanwhile; v37 and v40 lost the rest of a day to it). With the backpack full,
        the cheapest stack that's no tool and no open bundle's need is dropped on the ground first, by carrying it out of the menu."""
        try:
            needed = {i["name"] for b in await self.bundles() or [] if b["open"] and not b["done"] for i in b["items"] if not i["given"]}
        except (ActionError, AttributeError, KeyError, TypeError):
            needed = set()
        took: list[str] = []
        dropped: list[str] = []
        for _ in range(12):
            left = [s for s in await self.grid(False) if s.get("item")]
            if not left:
                break
            if not await self.read("player.free_slots"):
                spare = [s for s in await self.backpack() if s.get("item") and not s["item"]["tool"] and s["item"].get("trashable")
                         and s["item"]["name"] not in needed]
                if not spare:
                    raise ActionError("a gift is waiting but the backpack holds only tools and bundle items: trash or put one away")
                cheap = min(spare, key=lambda s: (s["item"].get("price") or 0) * s["item"]["stack"])
                await self.click_ui(cheap["at"], after=10)
                box = await self.read({"x": "menu.raw.xPositionOnScreen", "y": "menu.raw.yPositionOnScreen", "w": "menu.raw.width", "h": "menu.raw.height", "ui": "screen.ui"})
                right = box["x"] + box["w"] + 40
                await self.click_ui([right if right < box["ui"][0] else max(5, box["x"] - 40), box["y"] + box["h"] // 2], after=20)
                if await self.read("menu.held"):  # it wouldn't fall: put it back and stop
                    await self.stow_held()
                    raise ActionError("a gift is waiting but no room could be made: trash or put an item away")
                dropped.append(f"{cheap['item']['name']} x{cheap['item']['stack']}")
            item = left[0]["item"]
            if not await self.move_stack(False, left[0]["slot"]):
                break
            took.append(f"{item['name']} x{item['stack']}")
        if not [s for s in await self.grid(False) if s.get("item")]:
            await self.close_menu()
        out = {"took": took, **({"dropped": dropped} if dropped else {})}
        self.journal.append({"kind": "message", "text": f"took the gift that didn't fit: {', '.join(took)}" + (f" (dropped {', '.join(dropped)} on the ground to make room)" if dropped else "")})
        return out

    async def move_stack(self, player: bool, slot: int, count: int | None = None) -> int:
        """Click count (default all) of the stack in one slot of the open menu (the backpack's, or the container's) out of it:
        shipping bin, chest, or shop alike. The whole stack is one left-click; part of it is one right-click per item, each
        checked (and retried with a longer pause if the game didn't take it). Returns how many moved."""
        async def stack() -> int:
            found = next((s for s in await self.grid(player) if s["slot"] == slot), None)
            return ((found or {}).get("item") or {}).get("stack", 0)

        start = await stack()
        count = min(count or start, start)
        at = next(s for s in await self.grid(player) if s["slot"] == slot)["at"]
        if count == start:
            await self.click_ui(at)
        else:
            for _ in range(count):
                before = await stack()
                for after in (4, 12, 30):
                    await self.click_ui(at, right=True, after=after)
                    if await stack() < before:
                        break
                else:
                    break
        if await self.read("menu.held"):
            await self.stow_held()
        return start - await stack()

    async def shop_stock(self) -> list[dict]:
        goods = await self.read({"from": "menu.raw.itemPriceAndStock", "select": ["Key.DisplayName", "Key.IsRecipe", "Value.Price", "Value.Stock", "Value.TradeItem", "Value.TradeItemCount"]})
        prices = {(g["Key.DisplayName"], bool(g["Key.IsRecipe"])): g for g in goods}
        order = await self.read({"from": "menu.raw.forSale", "select": ["DisplayName", "IsRecipe"]})
        return [{"i": i, "name": o["DisplayName"], "recipe": bool(o["IsRecipe"]), **{k[6:]: v for k, v in prices.get((o["DisplayName"], bool(o["IsRecipe"])), {}).items() if k.startswith("Value.")}} for i, o in enumerate(order)]

    async def open_shop(self, at: Tile | None = None) -> None:
        """If we're in a store and no shop is open, use its counter."""
        if await self.read("menu.type") == "ShopMenu":
            return
        await self.use_counter(("shop", "supplies", "buy"), at)
        if await self.read("menu.type") != "ShopMenu":
            text = await self.read("menu.text")
            if text:
                await self.auto_close()
            raise ActionError("the shop didn't open" + (f": {text}" if text else "; the shopkeeper may be away (people[name].place says where they are)"))

    async def use_counter(self, wanted: tuple[str, ...], at: Tile | None = None) -> None:
        """Use the shop counter at `at` (default: the nearest here); if it asks what you want (Clint: shop, upgrade, geodes),
        answer with the first choice containing one of the wanted words."""
        me = at or await self.here()
        counters = sorted((a for a in await self.read("location.actions") if counter(a["action"])),
                          key=lambda a: abs(a["x"] - me[0]) + abs(a["y"] - me[1]))
        if not counters:
            raise ActionError("no shop is open, and there's no shop counter here")
        await self.ready()
        await self.interact([(counters[0]["x"], counters[0]["y"])])
        choices = await self.read("menu.choices")
        if choices:
            pick = next((i for i, c in enumerate(choices) if any(k in c.lower() for k in wanted)), None)
            if pick is None:
                raise Interrupted(f"the counter asks: {' / '.join(f'{i}: {c}' for i, c in enumerate(choices))}; answer with answer(n)")
            await self.dialogue(pick)
            await self.step(30, "state.menu")

    async def crack_geodes(self, query: str = "all", count: int | None = None, at: Tile | None = None) -> dict:
        """At Clint's: open geodes (all of them, or one kind, or count of it) on his anvil, 25g each. Returns what came out."""
        if await self.read("location.name") != "Blacksmith":
            await self.go("Blacksmith")
        if await self.read("menu.type") != "GeodeMenu":
            await self.use_counter(("geode",), at)
            await self.step(30, "menu.type == 'GeodeMenu'")
        if await self.read("menu.type") != "GeodeMenu":
            raise ActionError("Clint's geode anvil didn't open; Clint may be away from his counter (people[\"Clint\"].place says where he is)")
        before = {i["name"]: i["stack"] for i in await self.inventory()}
        text, cracked, why = str(query).lower(), 0, None
        anvil = next(c["at"] for c in await self.read("menu.components") if c["field"] == "geodeSpot")
        for slot in [s for s in await self.backpack() if s.get("item") and s.get("usable")]:  # the menu lights up only geodes
            if text not in ("all", slot["item"]["name"].lower()):
                continue
            await self.click_ui(slot["at"])  # onto the cursor
            while (held := await self.read("menu.held")) and (count is None or cracked < count):
                if await self.read("player.money") < 25:
                    why = "out of money (25g a geode)"
                    break
                money = await self.read("player.money")
                await self.click_ui(anvil)
                await self.step(240, "menu.raw.geodeAnimationTimer <= 0")
                if await self.read("player.money") == money:
                    why = "the backpack is too full for what comes out"
                    break
                cracked += 1
            await self.stow_held()
            if why or (count is not None and cracked >= count):
                break
        await self.close_menu()
        after = {i["name"]: i["stack"] for i in await self.inventory()}
        got = {n: c - before.get(n, 0) for n, c in after.items() if c > before.get(n, 0)}
        if not cracked:
            raise ActionError(why or (f"you have no {query}" if text != "all" else "you have no geodes"))
        return {"cracked": cracked, "got": got, **({"stopped": why} if why else {})}

    async def buy(self, query: str, count: int = 1, at: Tile | None = None) -> dict:
        if str(query).lower() == "backpack":
            # a bigger backpack is sold at its own spot on Pierre's counter, not in the shop menu
            spots = await self.read({"from": "location.actions", "where": "action == 'BuyBackpack'"})
            if spots:
                return await self.buy_backpack((spots[0]["x"], spots[0]["y"]))
        await self.open_shop(at)
        stock = await self.shop_stock()
        text = str(query).lower()
        good = next((g for g in stock if g["name"].lower() == text), None)
        if not good:
            raise ActionError(unknown("this shop doesn't sell", query, {g["name"]: g["name"] for g in stock}))
        money = await self.read("player.money")
        count = min(count, good.get("Stock") or 999)
        if good["Price"] * count > money:
            raise ActionError(f"{count}x {good['name']} costs {good['Price'] * count}g but you have {money}g")
        for _ in range(len(stock)):
            top = await self.read("menu.raw.currentItemIndex")
            if top <= good["i"] < top + 4:
                break
            await self.d.run(d.input(scroll=1 if good["i"] < top else -1), d.step(3))
        top = await self.read("menu.raw.currentItemIndex")
        spots = await self.read({"from": "menu.raw.forSaleButtons", "select": ["bounds.Center"]})
        at = spots[good["i"] - top]["bounds.Center"]
        await self.step(40, "menu.raw.safetyTimer <= 0")
        left = count
        while left > 0:
            size, keys = (25, ["LeftShift", "LeftControl"]) if left >= 25 else (5, ["LeftShift"]) if left >= 5 else (1, [])
            if good["recipe"] or (good.get("TradeItem") is not None):
                size, keys = 1, []
            before = await self.read("player.money")
            await self.click_ui(at, keys=keys)
            if await self.read("player.money") == before and good["Price"]:
                break
            left -= size
        if await self.read("menu.type") == "ShopMenu":
            await self.stow_held()
        bought = count - max(left, 0)
        if bought < count:
            why = "the backpack is full" if not await self.read("player.free_slots") else "the shop wouldn't sell more"
            raise ActionError(f"bought only {bought} of {count} {good['name']}: {why}")
        return {"bought": f"{good['name']} x{bought}", "count": bought, "money": await self.read("player.money")}

    async def buy_backpack(self, spot: Tile) -> dict:
        before = await self.read({"size": "player.maxItems", "money": "player.money"})
        await self.interact([spot])
        if await self.read("menu.choices"):
            await self.dialogue(0)
        await self.settle()
        after = await self.read({"size": "player.maxItems", "money": "player.money"})
        if after["size"] <= before["size"]:
            raise ActionError(f"the backpack wasn't bought (backpack {before['size']} slots, {before['money']}g)")
        return {"bought": f"backpack: {before['size']} -> {after['size']} slots", "count": 1, "money": after["money"]}

    async def sell(self, query: str, count: int | None = None, at: Tile | None = None) -> dict:
        await self.open_shop(at)
        item = await self.find_item(query)
        slot = (await self.backpack())[item["slot"]]
        if not slot["usable"]:
            raise ActionError(f"this shop doesn't buy {item['name']}")
        await self.step(40, "menu.raw.safetyTimer <= 0")
        money = await self.read("player.money")
        moved = await self.move_stack(True, item["slot"], count)
        await self.step(60, "menu == null or menu.closable")
        now = await self.read("player.money")
        if moved:
            self.sales.append(f"{item['name']} x{moved} sold ({now - money}g)")
        if moved < min(count or item["stack"], item["stack"]):
            raise ActionError(f"only {moved} of {count or item['stack']} {item['name']} were sold")
        return {"sold": f"{item['name']}{quality(item)} x{moved}", "count": moved, "earned": now - money, "money": now}

    async def open_chest(self, place: str, tile: Tile) -> None:
        """Walk to the chest on this tile of a place, and open it."""
        await self.ready()
        await self.go((place, tile))
        await self.empty_hands()
        await self.click_tile(tile, right=True, after=30)
        await self.step(60, "menu.type == 'ItemGrabMenu'")
        if await self.read("menu.type") != "ItemGrabMenu":
            raise ActionError(f"the chest at {list(tile)} didn't open")

    async def container(self, action: str, query: str = "all", count: int | None = None) -> dict:
        """In the open chest, put or take one named stack (or count of it), or everything ("all"; tools stay in the backpack)."""
        if await self.read("menu.type") != "ItemGrabMenu":
            raise ActionError("no chest is open")
        put, text = action == "put", str(query).lower()
        moved: list[str] = []
        total = 0
        for _ in range(72):
            if await self.read("menu.type") != "ItemGrabMenu":
                break
            full = [s for s in await self.grid(put) if s.get("item") and not (put and text == "all" and s["item"].get("tool"))]
            # matched like find_item: the bare name (any quality) or the name with its quality, like "Parsnip (silver)"
            slot = next((s for s in full if text in ("all", s["item"]["name"].lower(), (s["item"]["name"] + quality(s["item"])).lower())), None)
            if not slot:
                if not moved:
                    where = "your backpack" if put else "the chest"
                    raise ActionError(unknown(f"this isn't in {where}:", query, {s["item"]["name"] + quality(s["item"]): s["item"]["name"] + quality(s["item"]) for s in full}) if text != "all" else f"{where} is empty")
                break
            item = slot["item"]
            if not put and not await self.read("player.free_slots"):
                if not any(i["id"] == item["id"] and i["quality"] == item["quality"] and i["stack"] < i["max_stack"] for i in await self.inventory()):
                    raise ActionError("your inventory is full" + (f" (took {', '.join(moved)})" if moved else ""))
            n = await self.move_stack(put, slot["slot"], count)
            if not n:
                raise ActionError("that didn't move; is there room? (item.trash() can make some)")
            moved.append(f"{item['name']}{quality(item)} x{n}")
            total += n
            if text != "all":
                break
        return {"moved": moved, "count": total}

    # --- the Community Center -----------------------------------------------------------------------------

    async def bundles(self) -> list[dict]:
        """The six rooms' bundles, as player.bundles reads them (area 6, Joja's Missing Bundle, is left out)."""
        return [b for b in await self.read("player.bundles") or [] if 0 <= b["area"] < 6]

    async def cc_closed(self) -> str | None:
        """Why bundles can't be handed in yet, or None when they can."""
        mail = set(await self.read("player.mailReceived") or [])
        if "JojaMember" in mail:
            return "the Community Center is closed for good: you joined Joja"
        if "ccDoorUnlock" not in mail:
            return ("the Community Center is still locked: from Spring 5, on a day without rain, walk from the BusStop into Town between 8am and 1pm, "
                    "and Lewis opens it")
        if not await self.read("player.reads_junimo"):
            if "seenJunimoNote" in mail:  # the scroll is read: the Wizard is sent for
                if "wizardJunimoNote" not in mail and "wizardJunimoNote" not in (await self.read("game.player.mailbox") or []):
                    # his letter hasn't come yet: agents kept calling cc.give() all afternoon
                    return ("the bundles are locked until tomorrow at the earliest: the Wizard's letter comes the morning after you looked at the Crafts "
                            "Room's scroll, so there's nothing more to do for them today. Tomorrow: read_mail(), then the WizardHouse "
                            "(Cindersap Forest) for his scene")
                return ("the bundles are locked until you can read the Junimos' scrolls: read the Wizard's letter (read_mail(); his tower "
                        "stays locked until you do), then go to the WizardHouse (Cindersap Forest) and watch his scene")
            return ("the bundles are locked until you can read the Junimos' scrolls: look at the one in the Crafts Room (cc.give() walks "
                    "there and does it), then read the Wizard's letter the next morning and visit the WizardHouse")
        return None

    async def _read_first_scroll(self) -> bool:
        """The step that sends for the Wizard: with the door open and the scrolls unread, go and look at the Crafts Room's. Whether it was
        taken (agents lost whole mornings looking for the scroll)."""
        mail = set(await self.read("player.mailReceived") or [])
        if "ccDoorUnlock" not in mail or {"seenJunimoNote", "JojaMember"} & mail or await self.read("player.reads_junimo"):
            return False
        await self.go("CommunityCenter")
        await self.interact([NOTES[1]])
        if await self.read("state.menu"):
            await self.auto_close(leftovers=True)
        if "seenJunimoNote" not in set(await self.read("player.mailReceived") or []):
            raise ActionError(f"looked at the Crafts Room's scroll at {list(NOTES[1])}, but the game didn't take it as read")
        return True

    async def fetch_for_bundles(self, rows: list[dict]) -> list[str]:
        """Take from the farm's chests what the open, unfinished bundles still need and the backpack doesn't hold enough of (the
        planner stores bundle items in a chest; agents fumbled fetching them). Returns what was taken, like ["Leek x1"]."""
        needs: dict[tuple[str, int], int] = {}
        for b in rows:
            if b["open"] and not b["done"]:
                for i in b["items"]:
                    if not i["given"] and i["name"] != "gold":
                        key = (i["name"], i["quality"])
                        needs[key] = max(needs.get(key, 0), i["count"])
        carried = await self.inventory()
        short = {k: n - sum(s["stack"] for s in carried if s["name"] == k[0] and s["quality"] >= k[1]) for k, n in needs.items()}
        short = {k: n for k, n in short.items() if n > 0}
        if not short:
            return []
        chests = await self.read({"from": "locations['Farm'].object_rows", "where": "kind == 'chest'", "select": ["x", "y", "Items"]}) or []
        # only what can complete its need: v23 fetched 15 Wood and 29 Stone toward 99s it couldn't reach, and handed in nothing
        stored = {k: sum(i["stack"] for c in chests for i in c.get("Items") or [] if i and i["name"] == k[0] and i.get("quality", 0) >= k[1]) for k in short}
        short = {k: n for k, n in short.items() if stored[k] >= n}
        if not short:
            return []
        taken: list[str] = []
        for chest in chests:
            here = [(k, i) for i in chest.get("Items") or [] if i for k in list(short) if i["name"] == k[0] and i.get("quality", 0) >= k[1] and short.get(k, 0) > 0]
            if not here:
                continue
            await self.open_chest("Farm", (chest["x"], chest["y"]))
            try:
                for k, i in here:
                    if short.get(k, 0) <= 0:
                        continue
                    name = i["name"] + quality(i)
                    got = (await self.container("take", name, min(short[k], i["stack"])))["count"]
                    if got:
                        short[k] -= got
                        taken.append(f"{name} x{got}")
            except ActionError as ex:
                if "full" not in str(ex):
                    raise
                break  # the backpack is full: hand in what there is
            finally:
                await self.close_menu()
            if not any(n > 0 for n in short.values()):
                break
        return taken

    async def give_bundles(self, wanted: str | None = None) -> dict:
        """At the Community Center, hand in what the bundles need (or only the bundle named) through the Junimos' scrolls: for each
        room, open its scroll, click each bundle, shift-click in the stacks the game lights up, take the rewards, close it."""
        if why := await self.cc_closed():
            if "until tomorrow" in why:  # nothing's wrong, it just isn't open yet: say so without failing the script (v22 retried all evening)
                return {"given": [], "count": 0, "completed": [], "rooms_done": 0, "note": why}
            if not await self._read_first_scroll():
                raise ActionError(why)
            return {"given": [], "count": 0, "completed": [], "rooms_done": 0,
                    "note": "read the Crafts Room's scroll, which you can't read yet: the Wizard writes tomorrow morning. Then read_mail() "
                            "and go to the WizardHouse (Cindersap Forest) for his scene, and the bundles open"}
        rows = await self.bundles()
        fetched = await self.fetch_for_bundles(rows) if wanted is None else []
        items = await self.inventory()
        if wanted is not None:
            found = next((b for b in rows if b["name"].lower() == wanted.lower()), None)
            # an item's name, like "Sunfish" (v15 asked for it so): the open, unfinished bundle that takes it
            takes = [b for b in rows if not b["done"] and any(not i["given"] and i["name"].lower() == wanted.lower() for i in b["items"])]
            found = found or next((b for b in sorted(takes, key=lambda b: not b["open"])), None)  # an open room's first
            if not found:
                raise ActionError(unknown("no bundle is called", wanted, {b["name"]: b["name"] for b in rows}))
            if not found["done"] and not found["open"]:
                raise ActionError(f"the {found['room']} is still locked: its scroll comes up once more bundles are done")
            todo = [] if found["done"] else [found]
        else:
            todo = [b for b in rows if b["open"] and not b["done"] and coverable(b, items)]
        out: dict = {"given": [], "count": 0, "completed": []}
        if fetched:
            out["from_chests"] = fetched
        rewards: list[str] = []
        stopped = left = None

        def first(b: dict) -> tuple:
            """Those what you carry finishes, then those asking for quality: so one taking any few of many needs doesn't use up what
            another needs whole, nor a plain one the good stack."""
            short = b["slots"] - sum(i["given"] for i in b["items"]) > len(coverable(b, items))
            return short, -max([i["quality"] for i in b["items"] if i["name"] != "gold"], default=0)

        todo.sort(key=first)
        for area in dict.fromkeys(b["area"] for b in todo):
            try:
                await self.go("CommunityCenter")
                await self._open_note(area)
                for bundle in [b for b in todo if b["area"] == area]:
                    await self._fill(bundle, out)
                if await self.click_component(field="presentButton", after=20) and await self.read("menu.type") == "ItemGrabMenu":
                    try:
                        rewards += (await self.container("take"))["moved"]
                    except ActionError as ex:
                        left = f"{ex}: the rest of the rewards wait at the scroll"
            except Interrupted:
                raise
            except ActionError as ex:
                if not out["given"]:
                    raise
                stopped = str(ex)
            finally:
                for _ in range(3):
                    if await self.read("menu.type") not in ("JunimoNoteMenu", "ItemGrabMenu"):
                        break
                    await self.close_menu()
                await self.ready()  # a finished room plays the Junimos' restoring it
            if stopped:
                break
        out["count"] = len(out["given"])
        out["rooms_done"] = rooms_done(await self.bundles())
        if rewards:
            out["rewards"] = rewards
        if not out["given"]:
            if wanted is not None and found["done"]:
                out["note"] = f"{found['name']} is already done"
            else:
                out["note"] = "nothing you carry goes in" if todo else "you carry nothing the open bundles need (cc.missing says what they take)"
                if later := [f"{', '.join(wants(i) for i in found_)} ({b['name']})" for b in rows if not b["open"] and (found_ := coverable(b, items))]:
                    out["note"] += ("; what you carry for " + "; ".join(later) + " waits for its room, which opens as more bundles are done: "
                                    "keep it (a chest is fine) and finish an open bundle first")
        if left:
            out["note"] = left
        if stopped:
            out["stopped"] = stopped
        return out

    async def _open_note(self, area: int) -> None:
        """Open a room's scroll, standing in the room (the game reads the room from where you stand). Junimos wander in the way, so twice."""
        for attempt in range(2):
            try:
                await self.interact([NOTES[area]])
                break
            except Interrupted:
                raise
            except ActionError:
                if attempt:
                    raise
        if await self.read("menu.type") != "JunimoNoteMenu" or await self.read("menu.raw.whichArea") != area:
            raise ActionError(f"the scroll at {list(NOTES[area])} didn't open")

    async def _fill(self, bundle: dict, out: dict) -> None:
        """On the open scroll: open the bundle's page, and shift-click in the stacks it takes, a stack at a time, lowest quality first, until
        it's done or nothing more goes in. A stack too small goes in part by part, as the game allows when you carry enough in all."""
        name = bundle["name"]
        if not await self.click_component(name=name, after=10) or not await self.read("menu.raw.specificBundlePage"):
            raise ActionError(f"the {name} bundle wouldn't open on its scroll")
        gold = next((i for i in bundle["items"] if i["name"] == "gold"), None)
        if gold:
            money = await self.read("player.money")
            if money < gold["count"]:
                await self.click_component(field="backButton", after=10)
                raise ActionError(f"{name} costs {gold['count']}g but you have {money}g")
            await self.click_component(field="purchaseButton", after=10)
        tried: set = set()
        moved: dict[str, int] = {}  # what left the backpack (a finished bundle has every need marked given, even those it didn't take)
        for _ in range(0 if gold else 40):
            if not await self.read("menu.raw.canClick"):  # it's finished: the page plays its animation
                break
            slots = sorted((s for s in await self.backpack() if s.get("item") and s["usable"] and (s["item"]["id"], s["item"]["quality"]) not in tried),
                           key=lambda s: s["item"]["quality"])
            if not slots:
                break
            item = slots[0]["item"]
            key = (item["id"], item["quality"])

            async def carried() -> int:
                return sum(i["stack"] for i in await self.inventory() if (i["id"], i["quality"]) == key)

            before = await carried()
            await self.click_ui(slots[0]["at"], keys=["LeftShift"], after=6)
            await self.stow_held()  # what's left of a bigger stack stays on the cursor
            if (gone := before - await carried()) > 0:
                moved[item["name"] + quality(item)] = moved.get(item["name"] + quality(item), 0) + gone
            else:
                tried.add(key)
        now = next(b for b in await self.bundles() if b["id"] == bundle["id"])
        if now["done"]:
            await self.step(600, "menu == null or menu.raw.specificBundlePage == false")  # the page closes itself after the animation
        elif await self.read("menu.raw.specificBundlePage"):
            await self.click_component(field="backButton", after=10)
        if gold and now["done"]:
            moved[wants(gold)] = 1
        out["given"] += [f"{what}{f' x{n}' if n > 1 else ''} -> {name}" for what, n in moved.items()]
        if now["done"] and not bundle["done"]:
            out["completed"].append(name)


# each room's scroll in the CommunityCenter, by area; the Bulletin Board's is drawn at (46, 11) but taken from the board below it
NOTES = {0: (14, 5), 1: (14, 23), 2: (40, 10), 3: (63, 14), 4: (55, 6), 5: (46, 12)}


def wants(item: dict) -> str:
    """A bundle's ingredient as text: "Parsnip", "Wood x99", "Parsnip (gold) x5", or "2,500g"."""
    if item["name"] == "gold":
        return f"{item['count']:,}g"
    return item["name"] + quality(item) + (f" x{item['count']}" if item["count"] > 1 else "")


def coverable(bundle: dict, items: list[dict]) -> list[dict]:
    """The ingredients of a bundle not handed in yet that the backpack holds enough of: the same name, at least the quality asked,
    and the count in all its stacks."""
    if bundle["done"]:
        return []
    return [i for i in bundle["items"] if not i["given"] and i["name"] != "gold"
            and sum(s["stack"] for s in items if s["name"] == i["name"] and s["quality"] >= i["quality"]) >= i["count"]]


def rooms_done(rows: list[dict]) -> int:
    """Rooms whose bundles are all done."""
    return sum(all(b["done"] for b in rows if b["area"] == area) for area in {b["area"] for b in rows})

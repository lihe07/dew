"""Clicking through menus: the backpack, crafting, letters, quests."""

from __future__ import annotations

from .common import ActionError, label


class Menus:
    """Mixin for Game: menu pages."""

    async def component(self, *, name: str | None = None, field: str | None = None) -> dict | None:
        for c in await self.read("menu.components") or []:
            if (name is not None and c.get("name") == name) or (field is not None and c["field"].lower() == field.lower()):
                return c
        return None

    async def click_component(self, *, name: str | None = None, field: str | None = None, after: int = 10) -> bool:
        c = await self.component(name=name, field=field)
        if c:
            await self.click_ui(c["at"], after=after)
        return c is not None

    async def backpack(self) -> list[dict]:
        grids = [g for g in await self.read("menu.inventories") or [] if g["player"]]
        if not grids:
            raise ActionError("this menu doesn't show your inventory")
        return min(grids, key=lambda g: g["field"] != "inventory")["slots"]  # some menus show the backpack twice; only this one takes clicks

    async def stow_held(self) -> None:
        """Put the item on the cursor into the backpack."""
        for _ in range(4):
            held = await self.read("menu.held")
            if not held:
                return
            slots = await self.backpack()
            spot = next((s for s in slots if s.get("item") and s["item"]["id"] == held["id"] and s["item"]["quality"] == held["quality"] and s["item"]["stack"] < s["item"]["max_stack"]), None)
            capacity = await self.read("player.maxItems")
            spot = spot or next((s for s in slots[:capacity] if not s.get("item")), None)
            if not spot:
                # drop it beside us, like clicking outside the menu
                width, height = await self.read("screen.ui")
                await self.click_ui((4, height / 2))
                raise ActionError(f"your inventory is full, so {label(held)} was dropped at your feet")
            await self.click_ui(spot["at"])

    async def close_menu(self) -> None:
        menu = await self.read({"type": "menu.type", "root": "menu.root", "source": "menu.raw.source", "choices": "menu.choices"})
        kind = menu["type"]
        if kind is None:
            return  # already closed: what was asked for is true
        if menu["root"] == "TitleMenu":
            raise ActionError("you're at the title screen")
        if kind == "DialogueBox":
            await self.dialogue()
            return
        if kind == "LetterViewerMenu":
            await self._close_letter()
            return
        if kind == "ItemGrabMenu" and menu["source"] == 4:
            left = [s for grid in await self.read("menu.inventories") if not grid["player"] for s in grid["slots"] if s.get("item")]
            if left:
                raise ActionError("closing this would destroy the items in it; take them first (item.trash() can make room)")
        if await self.read("menu.held") and kind != "InventoryPage":
            await self.stow_held()
        await self.step(180, "menu == null or menu.closable")
        for _ in range(3):
            await self.press("Escape", after=12)
            if not await self.read("menu != null and menu.type == '%s'" % kind):
                break
        else:
            raise ActionError(f"{kind} can't be closed right now; look at its components")
        await self.settle(120)

    async def _close_letter(self) -> None:
        await self.step(120, "menu == null or menu.type != 'LetterViewerMenu' or menu.raw.scale >= 1")  # it ignores clicks while it opens
        for _ in range(15):
            letter = await self.read({"type": "menu.type", "page": "menu.raw.page", "pages": "menu.raw.mailMessage.count",
                                      "items": {"from": "menu.raw.itemsToGrab", "where": "item != null", "select": ["bounds.Center"]}, "quest": "menu.raw.questID", "parts": "menu.components"})
            if letter["type"] != "LetterViewerMenu":
                break
            if letter["page"] < letter["pages"] - 1:
                forward = next(c for c in letter["parts"] if c["field"] == "forwardButton")
                await self.click_ui(forward["at"], after=15)
                continue
            if letter["items"]:
                before = len(letter["items"])
                await self.click_ui(letter["items"][0]["bounds.Center"], after=15)
                if await self.read("menu.type == 'LetterViewerMenu'") and len(await self.read({"from": "menu.raw.itemsToGrab", "where": "item != null", "select": ["name"]})) >= before:
                    raise ActionError("your inventory is too full for the attached item")
                continue
            accept = next((c for c in letter["parts"] if c["field"] == "acceptQuestButton"), None)
            if accept and letter["quest"]:
                await self.click_ui(accept["at"], after=15)
                if await self.read("menu.raw.questID") == letter["quest"]:
                    await self.press("Escape", after=15)
                continue
            await self.press("Escape", after=15)
        await self.settle(120)

    async def read_mail(self) -> dict:
        """Walk to the Farm's mailbox and read each letter in it, one per opening, as the game shows it: taking what's attached and
        accepting quests. Returns {"letters": [{"id", "title", "text", "got", "money", "learned", "quest"}], "count"}, plus "stopped"
        when a letter's attachment didn't fit (that menu is left open)."""
        menu = await self.read({"type": "menu.type", "source": "menu.raw.source"})
        got: dict[str, int] = {}
        if menu["type"] == "ItemGrabMenu" and menu["source"] == 4:  # what an earlier letter held, left when the backpack was full
            before = await self._mail_snapshot()
            await self.container("take")
            await self.close_menu()
            got = self._gained(before, await self._mail_snapshot())
        opened = menu["type"] == "LetterViewerMenu"  # one left open, say by an earlier call: read it first
        if not opened and not await self.read("game.mailbox.count"):
            return {"letters": [], "count": 0, **({"got": got} if got else {"note": "no mail"})}
        letters: list[dict] = []
        stopped = None
        for _ in range(40):
            before = await self._mail_snapshot()
            if not opened:
                left, first = await self.read(["game.mailbox.count", "game.mailbox[0]"])
                if not left:
                    break
                await self.ready()
                if await self.read("location.name") != "Farm":
                    await self.go("Farm")
                await self.interact([tuple(await self.read("player.mailbox_tile"))])
                if await self.read("menu.type") != "LetterViewerMenu":
                    if await self.read("game.mailbox.count") < left:  # an entry with no letter to show
                        letters.append({"id": first, "text": "", "note": "it had no letter to show"})
                        continue
                    raise ActionError("the mailbox didn't open")
            opened = False
            letter = await self._letter()
            try:
                await self._close_letter()
            except ActionError:  # its item didn't come: leaving the letter hands it over as a full backpack does, in a menu
                await self.press("Escape", after=15)
                await self.settle(120)
                if await self.read("menu.type") == "LetterViewerMenu":
                    stopped = "the letter wouldn't close; look at it with screen.look()"
            after = await self._mail_snapshot()
            gained = self._gained(before, after)
            quests = [q for q in after["quests"] if q not in before["quests"]]
            letters.append({**letter, **({"got": gained} if gained else {}), **({"quest": ", ".join(quests)} if quests else {})})
            if stopped:
                break
            if await self.read("menu.type == 'ItemGrabMenu' and menu.raw.source == 4"):  # it didn't fit: the game holds it in a menu
                left = [label(s["item"]) for grid in await self.read("menu.inventories") if not grid["player"] for s in grid["slots"] if s.get("item")]
                letters[-1]["left"] = left
                stopped = f"your inventory is full, so {', '.join(left)} waits in the open menu: item.trash() a stack, then read_mail() again takes it"
                break
        return {"letters": letters, "count": len(letters), **({"got": got} if got else {}), **({"stopped": stopped} if stopped else {})}

    @staticmethod
    def _gained(before: dict, after: dict) -> dict[str, int]:
        return {n: c - before["items"].get(n, 0) for n, c in after["items"].items() if c > before["items"].get(n, 0)}

    async def _mail_snapshot(self) -> dict:
        items: dict[str, int] = {}
        for i in await self.inventory():
            items[i["name"]] = items.get(i["name"], 0) + i["stack"]
        return {"items": items, "quests": [q["title"] for q in await self.read({"from": "player.quests", "select": ["title"]})]}

    async def _letter(self) -> dict:
        """The open LetterViewerMenu: its id (the mail key), title, whole text (every page), and what it gave on opening."""
        raw = await self.read({"id": "menu.raw.mailTitle", "pages": "menu.raw.mailMessage", "money": "menu.raw.moneyIncluded",
                               "recipe": "menu.raw.learnedRecipe", "kind": "menu.raw.cookingOrCrafting"})
        text = " ".join(" ".join(p.replace("^", " ").split()) for p in raw["pages"] or [])
        out: dict = {"id": raw["id"]}
        data = await self.read({"$data": "Mail", "key": raw["id"]})  # the letter as written (None if it isn't a key); a title follows [#]
        if isinstance(data, str) and "[#]" in data:
            out["title"] = data.split("[#]", 1)[1].strip()
        out["text"] = text
        if raw["money"]:
            out["money"] = raw["money"]
        if raw["recipe"]:
            out["learned"] = f"{raw['recipe']} ({'cooking' if 'cook' in str(raw['kind']).lower() else 'crafting'} recipe)"
        return out

    async def open_tab(self, tab: str) -> None:
        await self.ready()
        await self.press(self.keys["menu"], after=12)
        tabs = await self.read("menu.tabs") or []
        spot = next((t for t in tabs if t["name"] == tab), None)
        if not spot:
            raise ActionError(f"couldn't open the {tab} tab")
        await self.click_ui(spot["at"], after=8)

    async def trash(self, query: str) -> dict:
        """Destroy a stack. Works in any menu with a backpack and trash can; opens the inventory otherwise."""
        item = await self.find_item(query)
        if not item["trashable"]:
            raise ActionError(f"{item['name']} can't be trashed")
        opened = False
        if await self.read("menu == null"):
            await self.open_tab("inventory")
            opened = True
        slots = await self.backpack()
        await self.click_ui(slots[item["slot"]]["at"])
        can = await self.component(field="trashCan")
        if not can:
            await self.stow_held()
            raise ActionError("there's no trash can in this menu")
        await self.click_ui(can["at"])
        if opened:
            await self.close_menu()
        return {"trashed": label(item)}

    async def craft(self, recipe: str, times: int = 1) -> dict:
        known = await self.read("player.recipes")
        match = next((r for r in known if recipe.lower() in (r["id"].lower(), r["name"].lower())), None)
        if not match:
            raise ActionError(f"you don't know a recipe called '{recipe}'")
        if not match["craftable"]:
            raise ActionError(f"missing ingredients for {match['name']}: needs {match['needs']}")
        if not await self.read("player.free_slots"):
            raise ActionError("crafting needs a free inventory slot")
        await self.open_tab("crafting")
        made = 0
        try:
            for page in range(await self.read("menu.raw.pagesOfCraftingRecipes.count")):
                entries = await self.read({"from": f"menu.raw.pagesOfCraftingRecipes[{page}]", "select": ["Value.name", "Key.bounds.Center"]})
                spot = next((e for e in entries if e["Value.name"] == match["id"]), None)
                if not spot:
                    if not await self.click_component(field="downButton"):
                        break
                    continue
                for _ in range(times):
                    before = await self.read({"from": "player.recipes", "where": f"id == '{match['id'].replace(chr(39), '')}'", "select": ["craftable"]})
                    if before and not before[0]["craftable"]:
                        break
                    await self.click_ui(spot["Key.bounds.Center"])
                    if not await self.read("menu.held"):
                        break
                    made += 1
                    await self.stow_held()
                break
        finally:
            if await self.read("menu != null"):
                await self.close_menu()
        return {"crafted": f"{match['name']} x{made}", "count": made}

    async def collect_rewards(self) -> dict:
        """Take money rewards from completed quests, through the journal."""
        done = [q for q in await self.read("player.quests") if q.get("complete")]
        if not done:
            return {"collected": 0}
        await self.ready()
        before = await self.read("player.money")
        await self.press(self.keys["journal"], after=15)
        if await self.read("menu.type") != "QuestLog":
            raise ActionError("the journal didn't open")
        for quest in done:
            spot = None
            for page in range(await self.read("menu.raw.pages.count")):
                names = await self.read({"from": f"menu.raw.pages[{page}]", "select": ["questTitle"]})
                spot = next(((page, n) for n, q in enumerate(names) if q["questTitle"] == quest["title"]), None)
                if spot:
                    break
            if not spot:
                continue
            for _ in range(6):
                current = await self.read("menu.raw.currentPage")
                if current == spot[0]:
                    break
                await self.click_component(field="forwardButton" if current < spot[0] else "backButton", after=8)
            buttons = await self.read({"from": "menu.raw.questLogButtons", "select": ["bounds.Center"]})
            await self.click_ui(buttons[spot[1]]["bounds.Center"], after=15)
            if await self.read("menu.raw.questPage") == -1:
                continue
            box = await self.component(field="rewardBox")
            if box:
                await self.click_ui(box["at"], after=30)
            if await self.read("menu.type == 'QuestLog' and menu.raw.questPage != -1"):
                await self.click_component(field="backButton", after=15)
        for _ in range(2):
            if await self.read("menu != null"):
                await self.press("Escape", after=15)
        return {"collected": await self.read("player.money") - before}

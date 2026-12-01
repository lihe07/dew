"""The title screen: loading a save or starting a new game."""

from __future__ import annotations

from . import driver as d
from .common import ActionError


class Title:
    """Mixin for Game: before a save is loaded."""

    async def _title_button(self, name: str, opens: str) -> None:
        for _ in range(40):
            if await self.read("menu.type") == opens:
                return
            if await self.read("menu.type") == "TitleMenu":
                spot = await self.component(name=name)
                if spot and await self.read("menu.raw.titleInPosition"):
                    await self.click_ui(spot["at"], after=40)
                    continue
                await self.click_ui((200, 200), after=30)  # skips the logos
            else:
                await self.step(30)
        raise ActionError(f"couldn't open '{name}' from the title screen")

    async def load_save(self, name: str) -> None:
        if await self.read("state.world"):
            raise ActionError("a save is already loaded")
        saves = [s["folder"] for s in await self.read("saves")]
        folder = next((f for f in saves if f.lower() == name.lower()), None)
        if not folder:
            raise ActionError(f"no save called '{name}'; there's {', '.join(saves) or 'none'}")
        await self._title_button("Load", "LoadGameMenu")
        for _ in range(60):
            slots = await self.read({"from": "menu.raw.MenuSlots", "select": ["Farmer.slotName"]})
            if slots:
                break
            await self.step(20)
        index = next((i for i, s in enumerate(slots) if s["Farmer.slotName"] == folder), None)
        if index is None:
            raise ActionError(f"the game doesn't list {folder}")
        for _ in range(len(slots)):
            top = await self.read("menu.raw.currentItemIndex")
            if top <= index < top + 4:
                break
            await self.d.run(d.input(scroll=-1 if index >= top + 4 else 1), d.step(3))
        spots = await self.read({"from": "menu.raw.slotButtons", "select": ["bounds.Center"]})
        await self.click_ui(spots[index - await self.read("menu.raw.currentItemIndex")]["bounds.Center"])
        await self._wait_for_world()

    async def new_game(self, name: str, farm: str, favorite: str) -> None:
        if await self.read("state.world"):
            raise ActionError("a save is already loaded")
        await self._title_button("New", "CharacterCustomization")
        await self.step(30)
        for box, text in (("nameBoxCC", name), ("farmnameBoxCC", farm), ("favThingBoxCC", favorite)):
            spot = await self.component(field=box)
            assert spot
            await self.click_ui(spot["at"])
            await self.d.run(d.input(text=text, clear=True), d.step(5))
        if not await self.read("menu.raw.skipIntro"):
            await self.click_component(field="skipIntroButton")
        await self.click_component(field="okButton")
        await self._wait_for_world()

    async def join(self, where: str, name: str, favorite: str = "farming") -> None:
        """Join a multiplayer farm as a farmhand, through the title screen as a player would: Co-op, then "Join LAN Game" with an
        address (an IP, or host:port), or "Enter Invite Code" with a code (Steam or GOG only). Takes back the farmhand called name, or
        else the first free cabin, and makes that farmhand (name, favorite thing) if it's new."""
        if await self.read("state.world"):
            raise ActionError("a save is already loaded")
        code = not any(c in where for c in ".:") and where.lower() != "localhost"  # an address has dots or a port; a code has neither
        await self._title_button("Co-op", "CoopMenu")
        slots: list = []
        for _ in range(120):  # the menu sets itself up once the network layer answers
            if await self.read("menu.raw.isSetUp"):
                slots = await self.read({"from": "menu.raw.menuSlots"}) or []  # each as its type, like "<LanSlot>"
                if slots:
                    break
            await self.step(20)
        kinds = [str(s) for s in slots]
        want = "<InviteCodeSlot>" if code else "<LanSlot>"
        if want not in kinds:
            raise ActionError("this game can't take invite codes (it needs Steam or GOG): join by IP instead" if code else "the Co-op menu has no 'Join LAN Game'")
        index = kinds.index(want)
        spots = await self.read({"from": "menu.raw.slotButtons", "select": ["bounds.Center"]})
        await self.click_ui(spots[index - (await self.read("menu.raw.currentItemIndex") or 0)]["bounds.Center"], after=30)
        if await self.read("menu.type") != "TitleTextInputMenu":
            raise ActionError("the box for the address or code didn't open")
        await self.d.run(d.input(text=where, clear=True), d.step(5))
        await self.click_component(field="doneNamingButton", after=30)
        farmhands: list = []
        for _ in range(900):  # connecting, then the host's list of cabins
            if await self.read("menu.type") != "FarmhandMenu":
                break
            message = await self.read("menu.raw.client.connectionMessage")
            if await self.read("menu.raw.client.timedOut"):
                raise ActionError(f"couldn't reach the farm at {where}: the connection timed out")
            farmhands = await self.read({"from": "menu.raw.menuSlots", "select": ["Farmer.Name", "Farmer.isCustomized.Value"]}) or []
            if farmhands and not await self.read("menu.raw.gettingFarmhands"):
                break
            if message and "wait" not in message.lower() and not farmhands and not await self.read("menu.raw.gettingFarmhands"):
                raise ActionError(f"the farm at {where} turned us away: {message}")  # "Waiting for the host's event..." only means wait
            await self.step(20)
        if not farmhands:
            if message:  # still waiting, like on the host's event, when time ran out
                raise ActionError(f"couldn't join the farm at {where} yet: {message}")
            raise ActionError(f"the farm at {where} has no cabin to join (the host builds cabins at Robin's)")
        mine = next((i for i, f in enumerate(farmhands) if f.get("Farmer.isCustomized.Value") and str(f.get("Farmer.Name", "")).lower() == name.lower()), None)
        free = next((i for i, f in enumerate(farmhands) if not f.get("Farmer.isCustomized.Value")), None)
        index = mine if mine is not None else free
        if index is None:
            taken = ", ".join(str(f.get("Farmer.Name")) for f in farmhands)
            raise ActionError(f"no free cabin, and no farmhand called {name} (there's {taken})")
        for _ in range(len(farmhands)):
            top = await self.read("menu.raw.currentItemIndex") or 0
            if top <= index < top + 4:
                break
            await self.d.run(d.input(scroll=-1 if index >= top + 4 else 1), d.step(3))
        spots = await self.read({"from": "menu.raw.slotButtons", "select": ["bounds.Center"]})
        await self.click_ui(spots[index - (await self.read("menu.raw.currentItemIndex") or 0)]["bounds.Center"], after=30)
        if mine is None:  # a new farmhand: the host approves, then the character screen
            made = await self.step(1800, {"menu": "menu.type == 'CharacterCustomization'", "free": "state.free"})
            if await self.read("menu.type") == "CharacterCustomization":
                await self.step(30)
                for box, text in (("nameBoxCC", name), ("favThingBoxCC", favorite)):
                    spot = await self.component(field=box)
                    if spot:
                        await self.click_ui(spot["at"])
                        await self.d.run(d.input(text=text, clear=True), d.step(5))
                await self.click_component(field="okButton")
            elif not made.get("fired"):
                raise ActionError("the host didn't let the new farmhand in")
        await self._wait_for_world()

    async def _wait_for_world(self) -> None:
        result = await self.step(7200, {"free": "state.free", "scene": "state.world and state.cutscene"})
        if not result["fired"]:
            raise ActionError("the save didn't finish loading")
        await self.step(60)

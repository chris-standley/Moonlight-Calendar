"""A to-do list entity per Moonlight list (groceries, ...), and one per person for their tasks today."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import MoonlightError
from .coordinator import MoonlightConfigEntry, MoonlightCoordinator
from .entity import MoonlightEntity, MoonlightPersonEntity, add_entities_as_they_appear
from .model import Person, Summary, TodoList, chore_edit, due_param, item_patch

PARALLEL_UPDATES = 1


async def async_setup_entry(hass: HomeAssistant, entry: MoonlightConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data

    def build(data: Summary):
        for lst in data.lists:
            yield f"list_{lst.id}", lambda lst=lst: MoonlightTodoList(coordinator, lst)
        for person in data.people:
            yield f"tasks_{person.id}", lambda person=person: MoonlightTaskList(coordinator, person)

    add_entities_as_they_appear(coordinator, async_add_entities, build)


class MoonlightTodoList(MoonlightEntity, TodoListEntity):
    _attr_translation_key = "list"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
    )

    def __init__(self, coordinator: MoonlightCoordinator, lst: TodoList) -> None:
        super().__init__(coordinator, f"list_{lst.id}")
        self.list_id = lst.id
        self._attr_name = lst.name

    @property
    def _list(self) -> TodoList | None:
        return self.coordinator.data.todo_list(self.list_id) if self.coordinator.data else None

    @property
    def available(self) -> bool:
        return super().available and self._list is not None

    @property
    def todo_items(self) -> list[TodoItem] | None:
        lst = self._list
        if lst is None:
            return None
        return [
            TodoItem(
                summary=i.title,
                uid=i.id,
                status=TodoItemStatus.COMPLETED if i.done else TodoItemStatus.NEEDS_ACTION,
                due=i.due,
            )
            for i in lst.items
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        client = self.coordinator.client
        try:
            created = await client.add_item(self.list_id, item.summary or "", due_param(item.due))
            if item.status == TodoItemStatus.COMPLETED:
                await client.update_item(created["id"], {"done": True})
        except MoonlightError as err:
            raise HomeAssistantError(f"Couldn't add to Moonlight: {err}") from err
        await self.coordinator.async_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        lst = self._list
        current = next((i for i in lst.items if i.id == item.uid), None) if lst else None
        if current is None:
            raise ServiceValidationError(f"Item {item.uid} is not on this list")
        patch = item_patch(current, item.summary, item.status == TodoItemStatus.COMPLETED, item.due)
        if not patch:
            return
        try:
            await self.coordinator.client.update_item(current.id, patch)
        except MoonlightError as err:
            raise HomeAssistantError(f"Couldn't update Moonlight: {err}") from err
        await self.coordinator.async_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        try:
            for uid in uids:
                await self.coordinator.client.delete_item(uid)
        except MoonlightError as err:
            raise HomeAssistantError(f"Couldn't delete from Moonlight: {err}") from err
        await self.coordinator.async_refresh()


class MoonlightTaskList(MoonlightPersonEntity, TodoListEntity):
    """A person's tasks for today, as a to-do list.

    Adding an item adds a one-off task for that person (on its due date, else today), so a voice
    assistant that knows who is talking can put "take out the bins" on the right person's tasks.
    Ticking an item off completes the task (and awards its stars); a repeating task can be ticked
    off and renamed here, but only deleted in Moonlight."""

    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
    )

    def __init__(self, coordinator: MoonlightCoordinator, person: Person) -> None:
        super().__init__(coordinator, person, "tasks")

    @property
    def _day(self):
        data = self.coordinator.data
        return data.date if data else dt_util.now().date()

    @property
    def todo_items(self) -> list[TodoItem] | None:
        person = self.person
        if person is None:
            return None
        return [
            TodoItem(
                summary=c.title,
                uid=c.id,
                status=TodoItemStatus.COMPLETED if c.completed else TodoItemStatus.NEEDS_ACTION,
            )
            for c in person.chores
        ]

    async def _todays_tasks(self) -> dict[str, dict]:
        """GET /api/chores for the day shown, by id (it carries each task's schedule)."""
        tasks = await self.coordinator.client.chores(self._day.isoformat())
        return {c["id"]: c for c in tasks if c.get("person_id") == self.person_id}

    async def async_create_todo_item(self, item: TodoItem) -> None:
        title = (item.summary or "").strip()
        if not title:
            raise ServiceValidationError("A task needs a name")
        due = item.due.date() if isinstance(item.due, datetime) else item.due
        day = (due or self._day).isoformat()
        client = self.coordinator.client
        try:
            created = await client.add_chore({
                "title": title, "emoji": "", "person_id": self.person_id, "points": 0,
                "time_of_day": "anytime", "schedule": {"type": "once", "date": day}})
            if item.status == TodoItemStatus.COMPLETED:
                await client.complete_chore(created["id"], day)
        except MoonlightError as err:
            raise HomeAssistantError(f"Couldn't add the task to Moonlight: {err}") from err
        await self.coordinator.async_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        client = self.coordinator.client
        day = self._day
        try:
            current = (await self._todays_tasks()).get(item.uid or "")
            if current is None:
                raise ServiceValidationError(f"Task {item.uid} is not on today's list")
            patch = chore_edit(current, item.summary, item.due)
            if patch:
                await client.update_chore(current["id"], patch)
            done = item.status == TodoItemStatus.COMPLETED
            if done != bool(current.get("completed")):
                if done:
                    await client.complete_chore(current["id"], day.isoformat())
                else:
                    await client.undo_chore(current["id"], day.isoformat())
        except MoonlightError as err:
            raise HomeAssistantError(f"Couldn't update Moonlight: {err}") from err
        await self.coordinator.async_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        client = self.coordinator.client
        try:
            tasks = await self._todays_tasks()
            for uid in uids:
                task = tasks.get(uid)
                if task is None:
                    continue
                if (task.get("schedule") or {}).get("type") != "once":
                    raise ServiceValidationError(
                        f"\"{task.get('title')}\" repeats, so delete it in Moonlight")
            for uid in uids:
                if uid in tasks:
                    await client.delete_chore(uid)
        except MoonlightError as err:
            raise HomeAssistantError(f"Couldn't delete from Moonlight: {err}") from err
        await self.coordinator.async_refresh()

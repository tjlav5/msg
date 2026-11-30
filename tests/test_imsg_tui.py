"""Unit and Textual headless pilot tests for imsg-tui."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from textual.widgets import Input, ListView, Static

from imsg_tui.app import CURATED_THEMES, ImsgApp
from imsg_tui.client import (
    DemoImsgClient,
    ImsgPermissionError,
    fold_messages_and_reactions,
    parse_json_lines,
)
from imsg_tui.modals import SearchModal, normalize_dropped_path
from imsg_tui.models import Chat, Message, format_handle
from imsg_tui.widgets import AttachmentChip, MessageBubble, PermissionNotice


class _PermissionDeniedClient:
    is_demo = False

    async def list_chats(self, limit: int = 60, unread_only: bool = False) -> list[Chat]:
        raise ImsgPermissionError("authorization denied (code: 23)")

    async def get_history(self, chat_id: int, limit: int = 50) -> list[Message]:
        raise ImsgPermissionError("authorization denied (code: 23)")

    async def send_message(self, **kwargs: Any) -> dict[str, Any]:
        raise ImsgPermissionError("authorization denied (code: 23)")

    async def search(self, query: str, limit: int = 40) -> list[Message]:
        return []

    async def resolve_contact(self, address: str) -> str | None:
        return None

    async def resolve_contacts(self, addresses: Any) -> dict[str, str]:
        return {}

    async def watch(self, since_rowid: int | None = None) -> AsyncIterator[Message]:
        if False:
            yield Message(id=0, chat_id=0)


def test_parse_json_lines_ndjson_and_array() -> None:
    ndjson = '{"id": 1, "text": "hi"}\nnot json noise\n{"id": 2, "text": "yo"}\n'
    rows = parse_json_lines(ndjson)
    assert [r["id"] for r in rows] == [1, 2]

    arr = '[{"id": 10}, {"id": 11}]'
    assert [r["id"] for r in parse_json_lines(arr)] == [10, 11]


def test_chat_display_name_resolution() -> None:
    c1 = Chat.from_dict(
        {
            "id": 1,
            "identifier": "+14155551212",
            "name": "+14155551212",
            "contact_name": "Alex Rivera",
        }
    )
    assert c1.display_name == "Alex Rivera"

    c2 = Chat.from_dict(
        {
            "id": 2,
            "identifier": "chat88212",
            "name": "chat88212",
            "participants": ["+14155551212", "+16175550108"],
        }
    )
    assert c2.is_group is True
    assert c2.display_name == "(415) 555-1212, (617) 555-0108"

    c3 = Chat.from_dict(
        {
            "id": 3,
            "identifier": "chat88212",
            "name": "Design Team",
            "participants": ["+14155551212", "+16175550108"],
        }
    )
    assert c3.display_name == "Design Team"
    assert format_handle("+14155551212") == "(415) 555-1212"


def test_fold_messages_and_reactions() -> None:
    m1 = Message.from_dict(
        {
            "id": 10,
            "chat_id": 1,
            "guid": "g-10",
            "text": "hello",
            "created_at": "2026-11-30T10:00:00Z",
        }
    )
    r_add = Message.from_dict(
        {
            "id": 11,
            "chat_id": 1,
            "guid": "g-11",
            "sender": "+14155551212",
            "is_reaction": True,
            "reaction_type": "love",
            "is_reaction_add": True,
            "reacted_to_guid": "g-10",
        }
    )
    r_add2 = Message.from_dict(
        {
            "id": 12,
            "chat_id": 1,
            "guid": "g-12",
            "sender": "+16175550108",
            "is_reaction": True,
            "reaction_type": "like",
            "is_reaction_add": True,
            "reacted_to_guid": "g-10",
        }
    )
    r_remove = Message.from_dict(
        {
            "id": 13,
            "chat_id": 1,
            "guid": "g-13",
            "sender": "+14155551212",
            "is_reaction": True,
            "reaction_type": "love",
            "is_reaction_add": False,
            "reacted_to_guid": "g-10",
        }
    )
    folded = fold_messages_and_reactions([m1, r_add, r_add2, r_remove])
    assert len(folded) == 1
    assert [r.emoji for r in folded[0].reactions] == ["👍"]


def test_normalize_dropped_path() -> None:
    assert normalize_dropped_path("/Users/me/My\\ Photo.png ") == "/Users/me/My Photo.png"
    assert normalize_dropped_path("'/tmp/hello world.txt'") == "/tmp/hello world.txt"


@pytest.mark.asyncio
async def test_demo_app_boots_switches_chats_and_sends() -> None:
    app = ImsgApp(client=DemoImsgClient())
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause(0.2)

        assert len(app.chats) == 4
        assert app.active_chat_id == 1
        bubbles = list(app.query(MessageBubble))
        assert len(bubbles) == 4

        # Switch to group chat (#2) and check attachment chip renders
        await app.select_chat(2)
        await pilot.pause(0.2)
        assert app.active_chat_id == 2
        assert len(list(app.query(AttachmentChip))) == 1

        # Switch back to chat #1 and send a message
        await app.select_chat(1)
        await pilot.pause(0.2)
        composer = app.query_one("#composer-input", Input)
        composer.focus()
        composer.value = "See you at 12:30!"
        await pilot.press("enter")
        await pilot.pause(0.2)

        assert composer.value == ""
        texts = [m.text for m in app.messages_by_chat[1]]
        assert "See you at 12:30!" in texts

        # Wait for the simulated live reply via watch()
        await asyncio.sleep(1.35)
        await pilot.pause(0.15)
        texts_after = [m.text for m in app.messages_by_chat[1]]
        assert "Awesome, see you there!" in texts_after
        # Make sure optimistic message was deduplicated (only once)
        assert texts_after.count("See you at 12:30!") == 1


@pytest.mark.asyncio
async def test_search_theme_and_sidebar_controls() -> None:
    app = ImsgApp(client=DemoImsgClient())
    async with app.run_test(size=(90, 26)) as pilot:
        await pilot.pause(0.2)

        # Cycle theme
        assert app.theme == CURATED_THEMES[0]
        await pilot.press("ctrl+t")
        await pilot.pause(0.1)
        assert app.theme == CURATED_THEMES[1]

        # Toggle sidebar
        sidebar = app.query_one("#sidebar")
        assert not sidebar.has_class("hidden")
        await pilot.press("ctrl+b")
        await pilot.pause(0.05)
        assert sidebar.has_class("hidden")
        await pilot.press("ctrl+b")
        await pilot.pause(0.05)
        assert not sidebar.has_class("hidden")

        # Open Ctrl+K SearchModal, search for "guitar" (chat #4), jump to it
        await pilot.press("ctrl+k")
        await pilot.pause(0.1)
        assert isinstance(app.screen, SearchModal)
        search_input = app.screen.query_one("#search-input", Input)
        search_input.value = "guitar"
        await pilot.press("enter")
        await pilot.pause(0.2)
        results = app.screen.query_one("#search-results", ListView)
        assert len(results.children) >= 1
        await pilot.press("enter")
        await pilot.pause(0.2)
        assert app.active_chat_id == 4


@pytest.mark.asyncio
async def test_permission_error_shows_friendly_notice_and_demo_fallback() -> None:
    app = ImsgApp(client=_PermissionDeniedClient())
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause(0.2)

        notices = list(app.query(PermissionNotice))
        assert len(notices) == 1
        status = app.query_one("#topbar-status", Static)
        assert "Full Disk Access" in str(status.render())

        # Click "Try Demo Mode" button
        await pilot.click("#perm-demo")
        await pilot.pause(0.25)
        assert app.client.is_demo is True
        assert len(app.chats) == 4
        assert len(list(app.query(MessageBubble))) == 4


def test_group_display_name_and_sidebar_preview_avoid_duplicates() -> None:
    unresolved_group = Chat.from_dict(
        {
            "id": 10,
            "identifier": "chat999",
            "name": "chat999",
            "service": "iMessage",
            "participants": ["+14155550111", "+14155550122"],
        }
    )
    assert unresolved_group.display_name == "(415) 555-0111, (415) 555-0122"
    assert unresolved_group.sidebar_preview == "Group · 2 people · iMessage"
    assert unresolved_group.subtitle == "Group · 2 people · iMessage"

    # Once participant names resolve, display_name uses crisp first names and subtitle shows full names
    unresolved_group.participant_names = {
        "+14155550111": "Taylor Reed",
        "+14155550122": "Jordan Casey",
    }
    assert unresolved_group.display_name == "Taylor, Jordan"
    assert unresolved_group.subtitle == "Taylor Reed, Jordan Casey · iMessage"

    unresolved_dm = Chat.from_dict(
        {
            "id": 11,
            "identifier": "+14155550133",
            "name": "+14155550133",
            "service": "RCS",
        }
    )
    assert unresolved_dm.display_name == "(415) 555-0133"
    assert unresolved_dm.sidebar_preview == "RCS"


@pytest.mark.asyncio
async def test_background_group_contact_resolution_updates_sidebar_and_thread() -> None:
    class _GroupResolveClient:
        is_demo = False

        def __init__(self) -> None:
            self.lookups: list[str] = []

        async def list_chats(self, limit: int = 60, unread_only: bool = False) -> list[Chat]:
            return [
                Chat(
                    id=5,
                    identifier="chat555",
                    service="iMessage",
                    is_group=True,
                    participants=["+14155550111", "+14155550122"],
                )
            ]

        async def get_history(self, chat_id: int, limit: int = 50) -> list[Message]:
            return [
                Message(
                    id=1,
                    chat_id=5,
                    sender="+14155550122",
                    is_from_me=False,
                    text="See you soon!",
                )
            ]

        async def send_message(self, **kwargs: Any) -> dict[str, Any]:
            return {"ok": True}

        async def search(self, query: str, limit: int = 40) -> list[Message]:
            return []

        async def resolve_contact(self, address: str) -> str | None:
            return {"+14155550111": "Taylor Reed", "+14155550122": "Jordan Casey"}.get(address)

        async def resolve_contacts(self, addresses: Any) -> dict[str, str]:
            mapping = {"+14155550111": "Taylor Reed", "+14155550122": "Jordan Casey"}
            out = {}
            for a in addresses:
                self.lookups.append(a)
                if a in mapping:
                    out[a] = mapping[a]
            return out

        async def watch(self, since_rowid: int | None = None) -> AsyncIterator[Message]:
            await asyncio.sleep(30)
            if False:
                yield Message(id=0, chat_id=0)

    client = _GroupResolveClient()
    app = ImsgApp(client=client)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause(0.25)
        assert app.chats[0].display_name == "Taylor, Jordan"
        assert app.messages_by_chat[5][0].sender_name == "Jordan Casey"
        title = app.query_one("#thread-title", Static)
        assert str(title.render()) == "Taylor, Jordan"


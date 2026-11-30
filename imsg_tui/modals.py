"""Modal dialogs for quick search, new chat, attaching files, and help."""

from __future__ import annotations

from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, ListItem, ListView, Static

from imsg_tui.client import ImsgBackend, ImsgError
from imsg_tui.models import Chat, Message, format_relative_time


def normalize_dropped_path(raw: str) -> str:
    """Clean up a file path pasted or dragged into Terminal.app."""
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1]
    # Terminal.app escapes spaces and shell chars with backslashes on drag-and-drop
    cleaned = cleaned.replace("\\ ", " ")
    return str(Path(cleaned).expanduser())


class _SearchResultItem(ListItem):
    def __init__(self, chat_id: int, primary: str, secondary: str = "") -> None:
        super().__init__()
        self.chat_id = chat_id
        self.primary = primary
        self.secondary = secondary

    def compose(self) -> ComposeResult:
        label = Text()
        label.append(self.primary, style="bold")
        if self.secondary:
            label.append(f"  {self.secondary}", style="dim")
        yield Static(label)


class SearchModal(ModalScreen[int | None]):
    """Ctrl+K quick switcher for chats + full message history search."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]

    def __init__(self, client: ImsgBackend, chats: list[Chat]) -> None:
        super().__init__()
        self.client = client
        self.chats = chats
        self._message_hits: list[Message] = []

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Label("Jump to Chat or Search Messages", classes="modal-title")
            yield Static(
                "Type to filter conversations, or press Enter to search full history.",
                classes="modal-hint",
            )
            yield Input(placeholder="Name, phone, email, or message text...", id="search-input", classes="modal-input")
            yield ListView(id="search-results", classes="modal-list")
            with Horizontal(classes="modal-buttons"):
                yield Button("Cancel", id="search-cancel")
                yield Button("Search History", id="search-run", variant="primary")

    async def on_mount(self) -> None:
        await self._render_results("")
        self.query_one("#search-input", Input).focus()

    async def _render_results(self, query: str) -> None:
        results = self.query_one("#search-results", ListView)
        await results.clear()
        q = query.strip().lower()

        matched_chats = [
            c
            for c in self.chats
            if not q
            or q in c.display_name.lower()
            or q in c.identifier.lower()
            or q in c.last_message_preview.lower()
        ][:12]

        items: list[_SearchResultItem] = []
        for chat in matched_chats:
            time_str = format_relative_time(chat.last_message_at)
            secondary = chat.last_message_preview or chat.subtitle
            if time_str:
                secondary = f"{time_str} · {secondary}" if secondary else time_str
            items.append(_SearchResultItem(chat.id, chat.display_name, secondary))

        if self._message_hits:
            chat_names = {c.id: c.display_name for c in self.chats}
            for hit in self._message_hits[:15]:
                who = hit.chat_name or chat_names.get(hit.chat_id) or hit.display_sender
                snippet = " ".join((hit.text or "").split())[:72]
                when = format_relative_time(hit.created_at)
                prefix = f"[{when}] " if when else ""
                items.append(_SearchResultItem(hit.chat_id, f"Msg · {who}", f"{prefix}{snippet}"))

        if items:
            await results.extend(items)
            results.index = 0

    @on(Input.Changed, "#search-input")
    async def _on_query_changed(self, event: Input.Changed) -> None:
        self._message_hits = []
        await self._render_results(event.value)

    @on(Input.Submitted, "#search-input")
    def _on_query_submitted(self, event: Input.Submitted) -> None:
        query = event.value.strip()
        if not query:
            results = self.query_one("#search-results", ListView)
            if isinstance(results.highlighted_child, _SearchResultItem):
                self.dismiss(results.highlighted_child.chat_id)
            return
        self._run_history_search(query)

    @on(Button.Pressed, "#search-run")
    def _on_search_button(self) -> None:
        query = self.query_one("#search-input", Input).value.strip()
        if query:
            self._run_history_search(query)

    @on(Button.Pressed, "#search-cancel")
    def _on_cancel(self) -> None:
        self.dismiss(None)

    @on(ListView.Selected, "#search-results")
    def _on_result_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, _SearchResultItem):
            self.dismiss(event.item.chat_id)

    @work(exclusive=True)
    async def _run_history_search(self, query: str) -> None:
        try:
            self._message_hits = await self.client.search(query, limit=25)
        except ImsgError as exc:
            self.notify(f"Search failed: {exc}", severity="error")
            return
        await self._render_results(query)
        results = self.query_one("#search-results", ListView)
        if results.children:
            results.focus()


class NewChatModal(ModalScreen[tuple[str, str] | None]):
    """Ctrl+N modal to start a new 1:1 conversation by phone number or email."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Label("New Message", classes="modal-title")
            yield Static(
                "Enter a phone number (e.g. +14155551212) or Apple ID email.",
                classes="modal-hint",
            )
            yield Input(placeholder="To: +14155551212 or friend@icloud.com", id="new-to", classes="modal-input")
            yield Input(placeholder="Message...", id="new-body", classes="modal-input")
            with Horizontal(classes="modal-buttons"):
                yield Button("Cancel", id="new-cancel")
                yield Button("Send", id="new-send", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#new-to", Input).focus()

    def _submit(self) -> None:
        to = self.query_one("#new-to", Input).value.strip()
        body = self.query_one("#new-body", Input).value.strip()
        if not to:
            self.notify("Enter a recipient phone number or email.", severity="warning")
            self.query_one("#new-to", Input).focus()
            return
        if not body:
            self.notify("Enter a message to send.", severity="warning")
            self.query_one("#new-body", Input).focus()
            return
        self.dismiss((to, body))

    @on(Input.Submitted, "#new-to")
    def _focus_body(self) -> None:
        self.query_one("#new-body", Input).focus()

    @on(Input.Submitted, "#new-body")
    def _on_body_submit(self) -> None:
        self._submit()

    @on(Button.Pressed, "#new-send")
    def _on_send_btn(self) -> None:
        self._submit()

    @on(Button.Pressed, "#new-cancel")
    def _on_cancel_btn(self) -> None:
        self.dismiss(None)


class AttachFileModal(ModalScreen[str | None]):
    """Ctrl+A modal to attach a local file (supports Finder drag-and-drop into Terminal.app)."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Label("Attach File", classes="modal-title")
            yield Static(
                "Type a path or drag a file from Finder into this field.",
                classes="modal-hint",
            )
            yield Input(placeholder="~/Desktop/photo.jpg", id="attach-path", classes="modal-input")
            with Horizontal(classes="modal-buttons"):
                yield Button("Cancel", id="attach-cancel")
                yield Button("Attach", id="attach-ok", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#attach-path", Input).focus()

    def _submit(self) -> None:
        raw = self.query_one("#attach-path", Input).value
        if not raw.strip():
            self.dismiss(None)
            return
        resolved = normalize_dropped_path(raw)
        path = Path(resolved)
        if not path.exists() or not path.is_file():
            self.notify(f"File not found: {resolved}", severity="error")
            return
        self.dismiss(str(path))

    @on(Input.Submitted, "#attach-path")
    def _on_enter(self) -> None:
        self._submit()

    @on(Button.Pressed, "#attach-ok")
    def _on_ok(self) -> None:
        self._submit()

    @on(Button.Pressed, "#attach-cancel")
    def _on_cancel(self) -> None:
        self.dismiss(None)


class HelpModal(ModalScreen[None]):
    """Compact shortcut reference."""

    BINDINGS = [
        Binding("escape", "dismiss(None)", "Close"),
        Binding("question_mark", "dismiss(None)", "Close"),
    ]

    def compose(self) -> ComposeResult:
        help_text = (
            "Navigation\n"
            "  Up / Down or j / k   Move through conversations\n"
            "  Enter / Tab          Focus message composer\n"
            "  Esc                  Clear filter / attachment / focus sidebar\n"
            "  /                    Filter sidebar chats\n\n"
            "Messaging\n"
            "  Enter (in composer)  Send message\n"
            "  Ctrl+N               Start a new message\n"
            "  Ctrl+A               Attach a file (drag-and-drop supported)\n"
            "  o                    Open latest attachment in Preview\n\n"
            "Workspace\n"
            "  Ctrl+K               Quick switcher & full history search\n"
            "  Ctrl+U               Toggle unread-only sidebar filter\n"
            "  Ctrl+B               Toggle sidebar (for narrow windows)\n"
            "  Ctrl+T               Cycle color theme (includes light & ANSI)\n"
            "  Ctrl+R               Refresh chats and thread\n"
            "  Ctrl+Q               Quit"
        )
        with Vertical(classes="modal-card"):
            yield Label("Keyboard Shortcuts", classes="modal-title")
            yield Static(Text(help_text), classes="help-body")
            with Horizontal(classes="modal-buttons"):
                yield Button("Close", id="help-close", variant="primary")

    @on(Button.Pressed, "#help-close")
    def _close(self) -> None:
        self.dismiss(None)

"""Main Textual application for imsg-tui."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, ListView, Static

from imsg_tui.client import (
    CliImsgClient,
    DemoImsgClient,
    ImsgBackend,
    ImsgError,
    ImsgPermissionError,
)
from imsg_tui.modals import AttachFileModal, HelpModal, NewChatModal, SearchModal
from imsg_tui.models import Attachment, Chat, Message, Reaction, format_day_divider
from imsg_tui.widgets import (
    AttachmentChip,
    ChatListItem,
    DayDivider,
    MessageBubble,
    PermissionNotice,
)

# Curated themes that render cleanly in macOS Terminal.app (256-color & ANSI safe)
CURATED_THEMES: tuple[str, ...] = (
    "textual-dark",
    "catppuccin-mocha",
    "tokyo-night",
    "nord",
    "textual-light",
    "textual-ansi",
)


class ImsgApp(App[None]):
    """A minimal, Terminal.app-friendly TUI for macOS Messages via `imsg`."""

    TITLE = "imsg"
    CSS_PATH = "app.tcss"

    BINDINGS = [
        Binding("ctrl+k", "open_search", "Search", show=False),
        Binding("ctrl+n", "new_chat", "New", show=False),
        Binding("ctrl+a", "attach_file", "Attach", show=False),
        Binding("ctrl+b", "toggle_sidebar", "Sidebar", show=False),
        Binding("ctrl+t", "cycle_theme", "Theme", show=False),
        Binding("ctrl+r", "refresh_all", "Refresh", show=False),
        Binding("ctrl+u", "toggle_unread", "Unread", show=False),
        Binding("ctrl+q", "quit", "Quit", show=False),
        Binding("escape", "handle_escape", "Back", show=False),
        Binding("slash", "focus_filter", "Filter", show=False),
        Binding("question_mark", "open_help", "Help", show=False),
        Binding("o", "open_latest_attachment", "Open attachment", show=False),
        Binding("j", "next_chat", "Next chat", show=False),
        Binding("k", "prev_chat", "Previous chat", show=False),
    ]

    def __init__(
        self,
        client: ImsgBackend | None = None,
        *,
        initial_theme: str = "textual-dark",
    ) -> None:
        super().__init__()
        self.client: ImsgBackend = client or CliImsgClient()
        self._initial_theme = (
            initial_theme if initial_theme in CURATED_THEMES else CURATED_THEMES[0]
        )
        self.chats: list[Chat] = []
        self.filtered_chats: list[Chat] = []
        self.active_chat_id: int | None = None
        self.messages_by_chat: dict[int, list[Message]] = {}
        self.unread_only: bool = False
        self.filter_query: str = ""
        self.staged_attachment: str | None = None
        self._permission_blocked: bool = False
        self._suppress_highlight: bool = False
        self._render_lock = asyncio.Lock()

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static("imsg", id="topbar-brand")
            yield Static("○ Connecting...", id="topbar-status")
            yield Static("", id="topbar-spacer")
            yield Static("^K Search  ^N New  ^A Attach  ^T Theme  ? Help", id="topbar-hints")

        with Horizontal(id="workspace"):
            with Vertical(id="sidebar"):
                with Horizontal(id="sidebar-toolbar"):
                    yield Input(placeholder="Filter chats (/)...", id="chat-filter")
                with Horizontal(id="sidebar-meta"):
                    yield Static("0 chats", id="sidebar-count")
                    yield Static("", id="unread-badge")
                yield ListView(id="chat-list")

            with Vertical(id="chat-pane"):
                with Horizontal(id="thread-header"):
                    with Vertical(id="thread-header-info"):
                        yield Static("Messages", id="thread-title")
                        yield Static("Select a conversation", id="thread-subtitle")
                    yield Static("", id="thread-actions-hint")

                with VerticalScroll(id="message-scroll"):
                    yield Static("Loading conversations...", classes="empty-state")

                with Vertical(id="composer-wrap"):
                    yield Static("", id="staged-attachment-bar")
                    with Horizontal(id="composer-row"):
                        yield Input(placeholder="Type a message...", id="composer-input")
                        yield Button("Send", id="send-btn", variant="primary")

    def on_mount(self) -> None:
        self.theme = self._initial_theme
        self._update_status_badge("demo" if self.client.is_demo else "connecting")
        self._load_initial_data()

    # ── Status & Header Helpers ──────────────────────────────────────────────

    def _update_status_badge(self, state: str, detail: str = "") -> None:
        badge = self.query_one("#topbar-status", Static)
        badge.remove_class("live", "demo", "offline")
        if state == "live":
            badge.update(f"● Live ({self.theme})")
            badge.add_class("live")
        elif state == "demo":
            badge.update(f"● Demo ({self.theme})")
            badge.add_class("demo")
        elif state == "offline":
            label = f"○ {detail}" if detail else "○ Offline"
            badge.update(label)
            badge.add_class("offline")
        else:
            badge.update("○ Connecting...")

    def _get_active_chat(self) -> Chat | None:
        if self.active_chat_id is None:
            return None
        return next((c for c in self.chats if c.id == self.active_chat_id), None)

    def _update_thread_header(self, chat: Chat | None) -> None:
        title = self.query_one("#thread-title", Static)
        subtitle = self.query_one("#thread-subtitle", Static)
        hint = self.query_one("#thread-actions-hint", Static)
        if chat is None:
            title.update("Messages")
            subtitle.update("Select a conversation or press Ctrl+N")
            hint.update("")
            return
        title.update(chat.display_name)
        subtitle.update(chat.subtitle or chat.identifier)
        msgs = self.messages_by_chat.get(chat.id, [])
        has_att = any(m.attachments for m in msgs)
        hint.update(Text("[o] Open file") if has_att else "")

    # ── Data Loading & Live Watcher ──────────────────────────────────────────

    @work(exclusive=True, group="load_chats")
    async def _load_initial_data(self) -> None:
        self._permission_blocked = False
        try:
            self.chats = await self.client.list_chats(limit=60, unread_only=self.unread_only)
        except ImsgPermissionError as exc:
            self._permission_blocked = True
            self._update_status_badge("offline", "Full Disk Access needed")
            await self._show_permission_notice(str(exc))
            return
        except ImsgError as exc:
            self._update_status_badge("offline", "Error")
            self.notify(str(exc), severity="error")
            await self._show_empty_state(f"Unable to load chats:\n{exc}")
            return

        await self._render_sidebar()
        self._update_status_badge("demo" if self.client.is_demo else "live")

        if self.filtered_chats:
            target_id = (
                self.active_chat_id
                if any(c.id == self.active_chat_id for c in self.filtered_chats)
                else self.filtered_chats[0].id
            )
            await self.select_chat(target_id)
        else:
            self.active_chat_id = None
            self._update_thread_header(None)
            await self._show_empty_state(
                "No unread conversations." if self.unread_only else "No conversations found."
            )

        self._start_watcher()
        self._resolve_missing_contacts()

    @work(exclusive=True, group="resolve_contacts")
    async def _resolve_missing_contacts(self) -> None:
        """Resolve unresolved group-chat participant handles in the background."""
        if self._permission_blocked:
            return

        # Prioritize most recent chats first so visible sidebar rows update first
        handles: list[str] = []
        seen: set[str] = set()
        for chat in self.chats:
            if not chat.is_group and chat.identifier and not chat.contact_name:
                if chat.identifier not in seen:
                    seen.add(chat.identifier)
                    handles.append(chat.identifier)
            for p in chat.participants:
                if p and p not in chat.participant_names and p not in seen:
                    seen.add(p)
                    handles.append(p)

        if not handles:
            return

        batch_size = 12
        for start in range(0, len(handles), batch_size):
            batch = handles[start : start + batch_size]
            resolved = await self.client.resolve_contacts(batch)
            if not resolved:
                # If contacts are unavailable, stop immediately
                if getattr(self.client, "_contacts_unavailable", False):
                    return
                continue

            active_thread_changed = False
            for chat in self.chats:
                if not chat.is_group and chat.identifier in resolved and not chat.contact_name:
                    chat.contact_name = resolved[chat.identifier]
                for p in chat.participants:
                    if p in resolved:
                        chat.participant_names[p] = resolved[p]

            for cid, msgs in self.messages_by_chat.items():
                for msg in msgs:
                    if msg.sender and not msg.sender_name and msg.sender in resolved:
                        msg.sender_name = resolved[msg.sender]
                        if cid == self.active_chat_id:
                            active_thread_changed = True

            await self._render_sidebar()
            self._update_thread_header(self._get_active_chat())
            if active_thread_changed and self.active_chat_id is not None:
                await self._render_thread(self.active_chat_id, scroll_to_end=False)

    @work(exclusive=True, group="watch_stream")
    async def _start_watcher(self) -> None:
        if self._permission_blocked:
            return
        backoff = 1.0
        while True:
            try:
                async for event_msg in self.client.watch():
                    backoff = 1.0
                    await self._handle_watch_event(event_msg)
            except asyncio.CancelledError:
                return
            except ImsgPermissionError as exc:
                self._permission_blocked = True
                self._update_status_badge("offline", "Full Disk Access needed")
                await self._show_permission_notice(str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                self._update_status_badge("offline", "Reconnecting...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 15.0)
                if not self.client.is_demo:
                    self.log.warning(f"imsg watch error: {exc}")
                continue
            await asyncio.sleep(2.0)

    async def _handle_watch_event(self, event_msg: Message) -> None:
        # Handle live tapback reaction events
        if event_msg.is_reaction and event_msg.reacted_to_guid:
            thread = self.messages_by_chat.get(event_msg.chat_id, [])
            target = next((m for m in thread if m.guid == event_msg.reacted_to_guid), None)
            if target is not None:
                emoji = event_msg.reaction_emoji or "👍"
                if event_msg.is_reaction_add:
                    target.reactions.append(
                        Reaction(
                            emoji=emoji,
                            reaction_type=event_msg.reaction_type,
                            sender=event_msg.sender,
                            sender_name=event_msg.sender_name,
                            is_from_me=event_msg.is_from_me,
                        )
                    )
                else:
                    target.reactions = [
                        r
                        for r in target.reactions
                        if not (r.emoji == emoji and r.sender == event_msg.sender)
                    ]
                if event_msg.chat_id == self.active_chat_id:
                    await self._render_thread(event_msg.chat_id, scroll_to_end=False)
            return

        # Find or create chat entry in sidebar
        chat = next((c for c in self.chats if c.id == event_msg.chat_id), None)
        if chat is None and event_msg.chat_id:
            chat = Chat(
                id=event_msg.chat_id,
                identifier=event_msg.chat_identifier or event_msg.sender,
                name=event_msg.chat_name,
                contact_name=event_msg.sender_name if not event_msg.is_from_me else "",
                last_message_at=event_msg.created_at or datetime.now().astimezone(),
                last_message_preview=event_msg.preview_text,
                unread_count=0 if event_msg.is_from_me else 1,
            )
            self.chats.insert(0, chat)
        elif chat is not None:
            if event_msg.created_at:
                chat.last_message_at = event_msg.created_at
            preview = event_msg.preview_text
            if preview:
                chat.last_message_preview = preview
            if not event_msg.is_from_me and event_msg.chat_id != self.active_chat_id:
                chat.unread_count += 1
            if event_msg.sender and event_msg.sender_name:
                chat.participant_names[event_msg.sender] = event_msg.sender_name

        # Re-sort chats by newest activity
        self.chats.sort(
            key=lambda c: c.last_message_at.timestamp() if c.last_message_at else 0.0,
            reverse=True,
        )
        await self._render_sidebar()

        # Update cached message history if loaded
        if event_msg.chat_id in self.messages_by_chat:
            thread = self.messages_by_chat[event_msg.chat_id]
            existing_idx = next(
                (
                    i
                    for i, m in enumerate(thread)
                    if (event_msg.guid and m.guid == event_msg.guid)
                    or (event_msg.id and m.id == event_msg.id)
                ),
                None,
            )
            if existing_idx is not None:
                thread[existing_idx] = event_msg
            else:
                opt_idx = next(
                    (
                        i
                        for i, m in enumerate(thread)
                        if m.id < 0
                        and m.is_from_me
                        and event_msg.is_from_me
                        and m.text == event_msg.text
                    ),
                    None,
                )
                if opt_idx is not None:
                    thread[opt_idx] = event_msg
                else:
                    thread.append(event_msg)

            if event_msg.chat_id == self.active_chat_id:
                await self._render_thread(event_msg.chat_id, scroll_to_end=True)

        if not event_msg.is_from_me and event_msg.chat_id != self.active_chat_id:
            who = chat.display_name if chat else event_msg.display_sender
            snippet = event_msg.preview_text[:60]
            self.notify(f"{who}: {snippet}", timeout=4)

    # ── Sidebar Rendering & Filtering ────────────────────────────────────────

    async def _render_sidebar(self) -> None:
        q = self.filter_query.strip().lower()
        self.filtered_chats = [
            c
            for c in self.chats
            if (not self.unread_only or c.has_unread)
            and (
                not q
                or q in c.display_name.lower()
                or q in c.identifier.lower()
                or q in c.last_message_preview.lower()
            )
        ]

        list_view = self.query_one("#chat-list", ListView)
        self._suppress_highlight = True
        try:
            await list_view.clear()
            items = [ChatListItem(chat) for chat in self.filtered_chats]
            if items:
                await list_view.extend(items)
            active_index = next(
                (i for i, c in enumerate(self.filtered_chats) if c.id == self.active_chat_id),
                None,
            )
            if active_index is not None:
                list_view.index = active_index
            elif self.filtered_chats:
                list_view.index = 0
        finally:
            self._suppress_highlight = False

        count_label = self.query_one("#sidebar-count", Static)
        noun = "chat" if len(self.filtered_chats) == 1 else "chats"
        count_label.update(f"{len(self.filtered_chats)} {noun}")

        unread_badge = self.query_one("#unread-badge", Static)
        unread_badge.update(Text("[Unread]") if self.unread_only else "")

    async def select_chat(self, chat_id: int) -> None:
        self.active_chat_id = chat_id
        chat = self._get_active_chat()
        if chat is not None and chat.unread_count > 0:
            chat.unread_count = 0
            await self._render_sidebar()
        self._update_thread_header(chat)
        self._load_history(chat_id)

    @work(exclusive=True, group="load_history")
    async def _load_history(self, chat_id: int) -> None:
        if chat_id not in self.messages_by_chat:
            await self._show_empty_state("Loading messages...")
        try:
            messages = await self.client.get_history(chat_id, limit=60)
        except ImsgPermissionError as exc:
            self._permission_blocked = True
            await self._show_permission_notice(str(exc))
            return
        except ImsgError as exc:
            self.notify(f"Failed to load history: {exc}", severity="error")
            return

        self.messages_by_chat[chat_id] = messages
        chat = next((c for c in self.chats if c.id == chat_id), None)
        if chat is not None and messages:
            latest = messages[-1]
            sidebar_dirty = False
            if not chat.last_message_preview and latest.preview_text:
                chat.last_message_preview = latest.preview_text
                sidebar_dirty = True
            for m in messages:
                if m.sender and m.sender_name and m.sender not in chat.participant_names:
                    chat.participant_names[m.sender] = m.sender_name
                    sidebar_dirty = True
                elif m.sender and not m.sender_name and m.sender in chat.participant_names:
                    m.sender_name = chat.participant_names[m.sender]
            if sidebar_dirty:
                await self._render_sidebar()

        if self.active_chat_id == chat_id:
            self._update_thread_header(chat)
            await self._render_thread(chat_id, scroll_to_end=True)

        # Resolve any remaining unknown sender handles in this opened thread
        missing_senders = [
            m.sender
            for m in messages
            if m.sender and not m.is_from_me and not m.sender_name
        ]
        if missing_senders:
            resolved = await self.client.resolve_contacts(missing_senders)
            if resolved:
                for m in messages:
                    if m.sender in resolved and not m.sender_name:
                        m.sender_name = resolved[m.sender]
                if chat is not None:
                    for handle, name in resolved.items():
                        chat.participant_names[handle] = name
                    await self._render_sidebar()
                if self.active_chat_id == chat_id:
                    self._update_thread_header(chat)
                    await self._render_thread(chat_id, scroll_to_end=False)

    # ── Message Thread Rendering ─────────────────────────────────────────────

    async def _show_empty_state(self, text: str) -> None:
        async with self._render_lock:
            scroll = self.query_one("#message-scroll", VerticalScroll)
            await scroll.remove_children()
            await scroll.mount(Static(text, classes="empty-state"))

    async def _show_permission_notice(self, detail: str) -> None:
        async with self._render_lock:
            scroll = self.query_one("#message-scroll", VerticalScroll)
            await scroll.remove_children()
            await scroll.mount(PermissionNotice(detail))

    async def _render_thread(self, chat_id: int, *, scroll_to_end: bool = True) -> None:
        async with self._render_lock:
            scroll = self.query_one("#message-scroll", VerticalScroll)
            await scroll.remove_children()
            messages = self.messages_by_chat.get(chat_id, [])
            if not messages:
                await scroll.mount(
                    Static("No messages in this conversation yet.", classes="empty-state")
                )
                return

            chat = self._get_active_chat()
            is_group = bool(chat and chat.is_group)

            last_day: str | None = None
            last_sender: str | None = None
            widgets = []
            for msg in messages:
                day = format_day_divider(msg.created_at)
                if day and day != last_day:
                    widgets.append(DayDivider(day))
                    last_day = day
                    last_sender = None

                show_sender = (
                    is_group and not msg.is_from_me and msg.display_sender != last_sender
                )
                widgets.append(MessageBubble(msg, show_sender=show_sender))
                last_sender = "me" if msg.is_from_me else msg.display_sender

            await scroll.mount(*widgets)
            if scroll_to_end:
                self.call_after_refresh(scroll.scroll_end, animate=False)

    # ── Sending Messages ─────────────────────────────────────────────────────

    def _update_staged_attachment_bar(self) -> None:
        bar = self.query_one("#staged-attachment-bar", Static)
        if self.staged_attachment:
            name = Path(self.staged_attachment).name
            bar.update(f"Attached: {name}  (Esc to remove)")
            bar.add_class("visible")
        else:
            bar.update("")
            bar.remove_class("visible")

    @work(exclusive=False, group="send")
    async def _send_current_message(self) -> None:
        if self.active_chat_id is None:
            self.notify("Select a conversation first (or press Ctrl+N).", severity="warning")
            return

        composer = self.query_one("#composer-input", Input)
        text = composer.value.strip()
        file_path = self.staged_attachment
        if not text and not file_path:
            return

        chat_id = self.active_chat_id
        composer.value = ""
        self.staged_attachment = None
        self._update_staged_attachment_bar()

        optimistic = Message(
            id=-int(datetime.now().timestamp() * 1000),
            chat_id=chat_id,
            is_from_me=True,
            text=text,
            created_at=datetime.now().astimezone(),
            attachments=(
                [Attachment(transfer_name=Path(file_path).name, original_path=file_path)]
                if file_path
                else []
            ),
        )
        self.messages_by_chat.setdefault(chat_id, []).append(optimistic)
        await self._render_thread(chat_id, scroll_to_end=True)

        try:
            await self.client.send_message(chat_id=chat_id, text=text, file_path=file_path)
        except ImsgError as exc:
            thread = self.messages_by_chat.get(chat_id, [])
            self.messages_by_chat[chat_id] = [m for m in thread if m.id != optimistic.id]
            await self._render_thread(chat_id, scroll_to_end=True)
            composer.value = text
            self.staged_attachment = file_path
            self._update_staged_attachment_bar()
            self.notify(f"Send failed: {exc}", severity="error")
            return

        chat = next((c for c in self.chats if c.id == chat_id), None)
        if chat is not None:
            chat.last_message_at = optimistic.created_at
            chat.last_message_preview = optimistic.preview_text
            await self._render_sidebar()

    # ── Event Handlers ───────────────────────────────────────────────────────

    @on(Input.Changed, "#chat-filter")
    async def _on_filter_changed(self, event: Input.Changed) -> None:
        self.filter_query = event.value
        await self._render_sidebar()

    @on(Input.Submitted, "#chat-filter")
    async def _on_filter_submitted(self) -> None:
        if self.filtered_chats:
            await self.select_chat(self.filtered_chats[0].id)
            self.query_one("#composer-input", Input).focus()

    @on(ListView.Selected, "#chat-list")
    async def _on_chat_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, ChatListItem):
            await self.select_chat(event.item.chat.id)
            self.query_one("#composer-input", Input).focus()

    @on(ListView.Highlighted, "#chat-list")
    async def _on_chat_highlighted(self, event: ListView.Highlighted) -> None:
        if self._suppress_highlight:
            return
        if isinstance(event.item, ChatListItem) and event.item.chat.id != self.active_chat_id:
            await self.select_chat(event.item.chat.id)

    @on(Input.Submitted, "#composer-input")
    def _on_composer_submitted(self) -> None:
        self._send_current_message()

    @on(Button.Pressed, "#send-btn")
    def _on_send_pressed(self) -> None:
        self._send_current_message()

    @on(AttachmentChip.OpenRequested)
    def _on_attachment_clicked(self, event: AttachmentChip.OpenRequested) -> None:
        self._open_attachment(event.attachment)

    @on(PermissionNotice.RetryPressed)
    def _on_perm_retry(self) -> None:
        self._load_initial_data()

    @on(PermissionNotice.DemoPressed)
    def _on_perm_demo(self) -> None:
        self.client = DemoImsgClient()
        self.messages_by_chat.clear()
        self.active_chat_id = None
        self._load_initial_data()

    @work(exclusive=False)
    async def _open_attachment(self, attachment: Attachment) -> None:
        if attachment.missing or not attachment.best_path:
            self.notify("Attachment file is not available locally.", severity="warning")
            return
        path = Path(attachment.best_path)
        if not path.exists():
            self.notify(f"File not found on disk: {path.name}", severity="warning")
            return
        proc = await asyncio.create_subprocess_exec("open", str(path))
        await proc.wait()

    # ── Actions / Keybindings ────────────────────────────────────────────────

    def _is_typing_in_input(self) -> bool:
        return isinstance(self.focused, Input)

    def action_open_search(self) -> None:
        def _on_pick(chat_id: int | None) -> None:
            if chat_id is not None:
                self.run_worker(self.select_chat(chat_id), exclusive=False)
                self.query_one("#composer-input", Input).focus()

        self.push_screen(SearchModal(self.client, self.chats), _on_pick)

    def action_new_chat(self) -> None:
        def _on_submit(result: tuple[str, str] | None) -> None:
            if result is not None:
                to, body = result
                self._send_new_chat(to, body)

        self.push_screen(NewChatModal(), _on_submit)

    @work(exclusive=False)
    async def _send_new_chat(self, to: str, body: str) -> None:
        try:
            res = await self.client.send_message(to=to, text=body)
        except ImsgError as exc:
            self.notify(f"Could not send message: {exc}", severity="error")
            return
        self.notify(f"Sent to {to}")
        new_chat_id = res.get("chat_id") if isinstance(res, dict) else None
        if isinstance(new_chat_id, int):
            self.active_chat_id = new_chat_id
        self._load_initial_data()

    def action_attach_file(self) -> None:
        def _on_attach(path: str | None) -> None:
            if path:
                self.staged_attachment = path
                self._update_staged_attachment_bar()
                self.query_one("#composer-input", Input).focus()

        self.push_screen(AttachFileModal(), _on_attach)

    def action_toggle_sidebar(self) -> None:
        sidebar = self.query_one("#sidebar")
        sidebar.toggle_class("hidden")

    def action_cycle_theme(self) -> None:
        try:
            idx = CURATED_THEMES.index(self.theme)
        except ValueError:
            idx = -1
        next_theme = CURATED_THEMES[(idx + 1) % len(CURATED_THEMES)]
        self.theme = next_theme
        if self._permission_blocked:
            self._update_status_badge("offline", "Full Disk Access needed")
        else:
            self._update_status_badge("demo" if self.client.is_demo else "live")
        self.notify(f"Theme: {next_theme}", timeout=2)

    def action_refresh_all(self) -> None:
        self.messages_by_chat.clear()
        self._load_initial_data()
        self.notify("Refreshed", timeout=1.5)

    def action_toggle_unread(self) -> None:
        self.unread_only = not self.unread_only
        self._load_initial_data()

    def action_focus_filter(self) -> None:
        if self._is_typing_in_input():
            return
        sidebar = self.query_one("#sidebar")
        sidebar.remove_class("hidden")
        self.query_one("#chat-filter", Input).focus()

    def action_open_help(self) -> None:
        if self._is_typing_in_input():
            return
        self.push_screen(HelpModal())

    def action_open_latest_attachment(self) -> None:
        if self._is_typing_in_input() or self.active_chat_id is None:
            return
        messages = self.messages_by_chat.get(self.active_chat_id, [])
        for msg in reversed(messages):
            if msg.attachments:
                self._open_attachment(msg.attachments[-1])
                return
        self.notify("No attachments in this chat.", timeout=2)

    def action_next_chat(self) -> None:
        if self._is_typing_in_input():
            return
        chat_list = self.query_one("#chat-list", ListView)
        chat_list.focus()
        chat_list.action_cursor_down()

    def action_prev_chat(self) -> None:
        if self._is_typing_in_input():
            return
        chat_list = self.query_one("#chat-list", ListView)
        chat_list.focus()
        chat_list.action_cursor_up()

    async def action_handle_escape(self) -> None:
        if self.staged_attachment:
            self.staged_attachment = None
            self._update_staged_attachment_bar()
            return
        filter_input = self.query_one("#chat-filter", Input)
        if filter_input.has_focus and filter_input.value:
            filter_input.value = ""
            self.filter_query = ""
            await self._render_sidebar()
            return
        self.query_one("#chat-list", ListView).focus()

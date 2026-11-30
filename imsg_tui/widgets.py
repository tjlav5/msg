"""Reusable Textual widgets for imsg-tui."""

from __future__ import annotations

from collections import Counter

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message as TextualMessage
from textual.widgets import Button, Label, ListItem, Static

from imsg_tui.models import (
    Attachment,
    Chat,
    Message,
    format_day_divider,
    format_message_time,
    format_relative_time,
)


class ChatListItem(ListItem):
    """A clean two-line conversation row in the sidebar."""

    def __init__(self, chat: Chat) -> None:
        super().__init__()
        self.chat = chat

    def compose(self) -> ComposeResult:
        dot = "●" if self.chat.has_unread else " "
        time_label = format_relative_time(self.chat.last_message_at)
        preview = self.chat.sidebar_preview
        title_classes = "chat-title unread" if self.chat.has_unread else "chat-title"

        with Vertical(classes="chat-row"):
            with Horizontal(classes="chat-row-top"):
                yield Static(dot, classes="chat-dot")
                yield Static(Text(self.chat.display_name, no_wrap=True, overflow="ellipsis"), classes=title_classes)
                yield Static(time_label, classes="chat-time")
            yield Static(Text(preview, no_wrap=True, overflow="ellipsis"), classes="chat-preview")


class DayDivider(Static):
    """Centered date separator between message days."""

    def __init__(self, label: str) -> None:
        super().__init__(f"──── {label} ────", classes="day-divider")

    @classmethod
    def from_message(cls, message: Message) -> DayDivider:
        return cls(format_day_divider(message.created_at) or "Messages")


class AttachmentChip(Static):
    """Clickable inline attachment indicator that opens the file in macOS Preview."""

    class OpenRequested(TextualMessage):
        def __init__(self, attachment: Attachment) -> None:
            super().__init__()
            self.attachment = attachment

    def __init__(self, attachment: Attachment) -> None:
        self.attachment = attachment
        prefix = "↗ " if not attachment.missing else "× "
        super().__init__(Text(f"[{prefix}{attachment.summary}]"), classes="attachment-chip")

    def on_click(self) -> None:
        self.post_message(self.OpenRequested(self.attachment))


class MessageBubble(Vertical):
    """A left- or right-aligned rounded message card."""

    def __init__(self, message: Message, *, show_sender: bool = False) -> None:
        direction = "outgoing" if message.is_from_me else "incoming"
        classes = f"msg-row {direction}"
        if message.is_unsent:
            classes += " unsent"
        super().__init__(classes=classes)
        self.message = message
        self.show_sender = show_sender

    def compose(self) -> ComposeResult:
        msg = self.message
        if self.show_sender and not msg.is_from_me:
            yield Static(Text(msg.display_sender), classes="msg-sender")

        with Vertical(classes="msg-bubble"):
            if msg.is_unsent:
                yield Static(Text("Message unsent"), classes="msg-text unsent")
            elif msg.text:
                yield Static(Text(msg.text), classes="msg-text")

            if msg.attachments:
                with Vertical(classes="msg-attachments"):
                    for att in msg.attachments:
                        yield AttachmentChip(att)

        if msg.reactions:
            counts = Counter(r.emoji for r in msg.reactions)
            pills = "  ".join(
                f"{emoji} ×{count}" if count > 1 else emoji
                for emoji, count in counts.items()
            )
            yield Static(Text(pills), classes="msg-reactions")

        meta_parts: list[str] = []
        time_str = format_message_time(msg.created_at)
        if time_str:
            meta_parts.append(time_str)
        if msg.is_edited and not msg.is_unsent:
            meta_parts.append("edited")
        if meta_parts:
            yield Static(" · ".join(meta_parts), classes="msg-meta")


class PermissionNotice(Vertical):
    """Friendly onboarding card when Full Disk Access hasn't been granted yet."""

    class RetryPressed(TextualMessage):
        pass

    class DemoPressed(TextualMessage):
        pass

    def __init__(self, detail: str) -> None:
        super().__init__(id="permission-card")
        self.detail = detail

    def compose(self) -> ComposeResult:
        yield Label("Full Disk Access needed for Messages", id="permission-title")
        yield Static(
            Text(
                "1. System Settings -> Privacy & Security -> Full Disk Access\n"
                "2. Enable Terminal (and Contacts under Privacy & Security)\n"
                "3. Restart Terminal.app, then press Retry\n"
                "Or explore the UI right now in Demo Mode:"
            ),
            id="permission-body",
        )
        with Horizontal(id="permission-buttons"):
            yield Button("Retry", id="perm-retry", variant="primary")
            yield Button("Demo Mode", id="perm-demo", variant="default")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "perm-retry":
            self.post_message(self.RetryPressed())
        elif event.button.id == "perm-demo":
            self.post_message(self.DemoPressed())

"""Data models and defensive JSON parsers for imsg CLI output."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REACTION_EMOJI_MAP: dict[str, str] = {
    "love": "❤️",
    "like": "👍",
    "dislike": "👎",
    "laugh": "😂",
    "emphasis": "‼️",
    "question": "❓",
}


def parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO8601 string or unix timestamp into a local-timezone datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone() if value.tzinfo else value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).astimezone()
        except (ValueError, OSError, OverflowError):
            return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
            return dt.astimezone() if dt.tzinfo else dt
        except ValueError:
            return None
    return None


def format_relative_time(dt: datetime | None, now: datetime | None = None) -> str:
    """Format a timestamp concisely for the chat sidebar (e.g. '2m', '3h', 'Tue')."""
    if dt is None:
        return ""
    ref = now or datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ref.tzinfo)
    delta = ref - dt
    seconds = int(delta.total_seconds())
    if seconds < 45:
        return "now"
    if seconds < 3600:
        return f"{max(1, seconds // 60)}m"
    if dt.date() == ref.date():
        return dt.strftime("%-I:%M%p").lower()
    if delta.days == 1:
        return "yest"
    if delta.days < 7:
        return dt.strftime("%a")
    if dt.year == ref.year:
        return dt.strftime("%b %-d")
    return dt.strftime("%m/%d/%y")


def format_message_time(dt: datetime | None) -> str:
    """Format a timestamp for individual messages (e.g. '11:32 AM')."""
    if dt is None:
        return ""
    return dt.strftime("%-I:%M %p")


def format_day_divider(dt: datetime | None, now: datetime | None = None) -> str:
    """Format a date divider label for the message timeline."""
    if dt is None:
        return ""
    ref = now or datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ref.tzinfo)
    diff = (ref.date() - dt.date()).days
    if diff == 0:
        return "Today"
    if diff == 1:
        return "Yesterday"
    if diff < 7:
        return dt.strftime("%A")
    if dt.year == ref.year:
        return dt.strftime("%a, %b %-d")
    return dt.strftime("%b %-d, %Y")


def format_handle(handle: str) -> str:
    """Format a US phone number cleanly if applicable, otherwise return as-is."""
    raw = (handle or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if raw.startswith("+1") and len(digits) == 11:
        return f"({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
    if len(digits) == 10 and "@" not in raw and not raw.startswith("chat"):
        return f"({digits[0:3]}) {digits[3:6]}-{digits[6:]}"
    return raw


def format_bytes(size: int) -> str:
    """Format byte size into a compact human-readable string."""
    if size <= 0:
        return ""
    units = ("B", "KB", "MB", "GB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{size} B"


def _first_non_empty(*values: Any) -> str:
    for v in values:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


@dataclass(slots=True)
class Attachment:
    filename: str = ""
    transfer_name: str = ""
    uti: str = ""
    mime_type: str = ""
    total_bytes: int = 0
    is_sticker: bool = False
    missing: bool = False
    original_path: str = ""
    converted_path: str = ""

    @property
    def best_path(self) -> str:
        raw = self.original_path or self.converted_path or self.filename
        if raw.startswith("~"):
            return str(Path(raw).expanduser())
        return raw

    @property
    def display_name(self) -> str:
        if self.transfer_name:
            return self.transfer_name
        if self.original_path:
            return Path(self.original_path).name
        if self.filename:
            return Path(self.filename).name
        return "Attachment"

    @property
    def kind_label(self) -> str:
        if self.is_sticker:
            return "Sticker"
        mime = (self.mime_type or "").lower()
        if mime.startswith("image/"):
            return "Image"
        if mime.startswith("video/"):
            return "Video"
        if mime.startswith("audio/"):
            return "Audio"
        if mime == "application/pdf":
            return "PDF"
        return "File"

    @property
    def summary(self) -> str:
        parts = [f"{self.kind_label}: {self.display_name}"]
        size_str = format_bytes(self.total_bytes)
        if size_str:
            parts.append(size_str)
        if self.missing:
            parts.append("unavailable")
        return " · ".join(parts)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Attachment:
        return cls(
            filename=str(data.get("filename") or ""),
            transfer_name=str(data.get("transfer_name") or data.get("transferName") or ""),
            uti=str(data.get("uti") or ""),
            mime_type=str(data.get("mime_type") or data.get("mimeType") or ""),
            total_bytes=int(data.get("total_bytes") or data.get("totalBytes") or 0),
            is_sticker=bool(data.get("is_sticker") or data.get("isSticker") or False),
            missing=bool(data.get("missing") or False),
            original_path=str(data.get("original_path") or data.get("originalPath") or ""),
            converted_path=str(data.get("converted_path") or data.get("convertedPath") or ""),
        )


@dataclass(slots=True)
class Reaction:
    emoji: str
    reaction_type: str = ""
    sender: str = ""
    sender_name: str = ""
    is_from_me: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Reaction:
        rtype = str(data.get("reaction_type") or data.get("type") or "").lower()
        emoji = _first_non_empty(
            data.get("reaction_emoji"),
            data.get("emoji"),
            REACTION_EMOJI_MAP.get(rtype, ""),
            rtype,
            "👍",
        )
        return cls(
            emoji=emoji,
            reaction_type=rtype,
            sender=str(data.get("sender") or ""),
            sender_name=str(data.get("sender_name") or data.get("senderName") or ""),
            is_from_me=bool(data.get("is_from_me") or data.get("isFromMe") or False),
        )


@dataclass(slots=True)
class Message:
    id: int
    chat_id: int
    guid: str = ""
    sender: str = ""
    sender_name: str = ""
    is_from_me: bool = False
    text: str = ""
    created_at: datetime | None = None
    chat_identifier: str = ""
    chat_name: str = ""
    reply_to_guid: str = ""
    edited_at: datetime | None = None
    unsent_at: datetime | None = None
    attachments: list[Attachment] = field(default_factory=list)
    reactions: list[Reaction] = field(default_factory=list)
    # Standalone reaction event fields (from `imsg watch --reactions`)
    is_reaction: bool = False
    reaction_type: str = ""
    reaction_emoji: str = ""
    is_reaction_add: bool = True
    reacted_to_guid: str = ""

    @property
    def display_sender(self) -> str:
        if self.is_from_me:
            return "You"
        if self.sender_name:
            return self.sender_name
        if self.sender:
            return format_handle(self.sender)
        return "Unknown"

    @property
    def is_unsent(self) -> bool:
        return self.unsent_at is not None

    @property
    def is_edited(self) -> bool:
        return self.edited_at is not None

    @property
    def preview_text(self) -> str:
        if self.is_unsent:
            return "Message unsent"
        clean = " ".join((self.text or "").split())
        if clean:
            return clean
        if self.attachments:
            if len(self.attachments) == 1:
                return f"[{self.attachments[0].kind_label}]"
            return f"[{len(self.attachments)} attachments]"
        return ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Message:
        raw_attachments = data.get("attachments") or []
        attachments = [
            Attachment.from_dict(a) for a in raw_attachments if isinstance(a, dict)
        ]

        raw_reactions = data.get("reactions") or []
        reactions = [
            Reaction.from_dict(r) for r in raw_reactions if isinstance(r, dict)
        ]

        rtype = str(data.get("reaction_type") or data.get("reactionType") or "").lower()
        remoji = _first_non_empty(
            data.get("reaction_emoji"),
            data.get("reactionEmoji"),
            REACTION_EMOJI_MAP.get(rtype, ""),
        )

        # Some imsg commands use `created_at` or `date`
        created = parse_timestamp(
            data.get("created_at") or data.get("createdAt") or data.get("date")
        )
        edited = parse_timestamp(data.get("edited_at") or data.get("editedAt"))
        unsent = parse_timestamp(data.get("unsent_at") or data.get("unsentAt"))

        is_reaction = bool(data.get("is_reaction") or data.get("isReaction") or False)
        is_reaction_add = data.get("is_reaction_add")
        if is_reaction_add is None:
            is_reaction_add = data.get("isReactionAdd", True)

        return cls(
            id=int(data.get("id") or data.get("rowid") or 0),
            chat_id=int(data.get("chat_id") or data.get("chatId") or 0),
            guid=str(data.get("guid") or ""),
            sender=str(data.get("sender") or data.get("handle") or ""),
            sender_name=_first_non_empty(
                data.get("sender_name"),
                data.get("senderName"),
                data.get("contact_name"),
                data.get("contactName"),
            ),
            is_from_me=bool(data.get("is_from_me") or data.get("isFromMe") or False),
            text=str(data.get("text") or ""),
            created_at=created,
            chat_identifier=str(
                data.get("chat_identifier") or data.get("chatIdentifier") or ""
            ),
            chat_name=str(data.get("chat_name") or data.get("chatName") or ""),
            reply_to_guid=str(
                data.get("reply_to_guid") or data.get("replyToGuid") or ""
            ),
            edited_at=edited,
            unsent_at=unsent,
            attachments=attachments,
            reactions=reactions,
            is_reaction=is_reaction,
            reaction_type=rtype,
            reaction_emoji=remoji,
            is_reaction_add=bool(is_reaction_add),
            reacted_to_guid=str(
                data.get("reacted_to_guid") or data.get("reactedToGuid") or ""
            ),
        )


@dataclass(slots=True)
class Chat:
    id: int
    identifier: str = ""
    guid: str = ""
    name: str = ""
    contact_name: str = ""
    service: str = ""
    is_group: bool = False
    participants: list[str] = field(default_factory=list)
    participant_names: dict[str, str] = field(default_factory=dict)
    last_message_at: datetime | None = None
    unread_count: int = 0
    last_message_preview: str = ""

    @property
    def display_name(self) -> str:
        # 1. Explicit group display name (ignoring raw chat1234... fallback)
        if self.is_group and self.name and not self.name.startswith("chat") and self.name != self.identifier:
            return self.name
        # 2. Resolved contact name for 1:1 chats
        if self.contact_name:
            return self.contact_name
        # 3. Non-raw name
        if self.name and self.name != self.identifier and not self.name.startswith("chat"):
            return self.name
        # 4. Participant names for group chats (use crisp first names when multiple)
        if self.participants:
            resolved: list[str] = []
            for p in self.participants:
                full = self.participant_names.get(p)
                if full:
                    resolved.append(full.split()[0] if len(self.participants) > 1 else full)
                else:
                    resolved.append(format_handle(p))
            if len(resolved) <= 3:
                return ", ".join(resolved)
            return f"{', '.join(resolved[:3])} +{len(resolved) - 3}"
        # 5. Formatted identifier fallback
        return format_handle(self.identifier) or f"Chat #{self.id}"

    @property
    def subtitle(self) -> str:
        parts: list[str] = []
        if self.is_group:
            count = len(self.participants)
            if count:
                full_names = [
                    self.participant_names.get(p) or format_handle(p)
                    for p in self.participants[:4]
                ]
                suffix = f" +{count - 4}" if count > 4 else ""
                joined = f"{', '.join(full_names)}{suffix}"
                # Avoid repeating identical phone numbers if unnamed and unresolved
                if joined != self.display_name:
                    parts.append(joined)
                else:
                    parts.append(f"Group · {count} people")
            else:
                parts.append("Group")
        elif self.identifier and format_handle(self.identifier) != self.display_name:
            parts.append(format_handle(self.identifier))
        if self.service:
            parts.append(self.service)
        return " · ".join(parts)

    @property
    def sidebar_preview(self) -> str:
        """Concise second line for the sidebar that never duplicates display_name."""
        if self.last_message_preview:
            return self.last_message_preview
        if self.is_group:
            parts: list[str] = []
            if self.participants:
                parts.append(f"Group · {len(self.participants)} people")
            else:
                parts.append("Group")
            if self.service:
                parts.append(self.service)
            return " · ".join(parts)
        if self.subtitle:
            return self.subtitle
        return self.service or "Direct message"

    @property
    def has_unread(self) -> bool:
        return self.unread_count > 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Chat:
        raw_participants = data.get("participants") or []
        participants: list[str] = []
        participant_names: dict[str, str] = {}
        for item in raw_participants:
            if isinstance(item, str) and item.strip():
                participants.append(item.strip())
            elif isinstance(item, dict):
                handle = _first_non_empty(
                    item.get("handle"), item.get("identifier"), item.get("address")
                )
                if handle:
                    participants.append(handle)
                    pname = _first_non_empty(
                        item.get("contact_name"), item.get("name"), item.get("display_name")
                    )
                    if pname and pname != handle:
                        participant_names[handle] = pname

        identifier = str(
            data.get("identifier") or data.get("chat_identifier") or data.get("chatIdentifier") or ""
        )
        name = _first_non_empty(data.get("name"), data.get("display_name"), data.get("displayName"))
        contact_name = _first_non_empty(
            data.get("contact_name"), data.get("contactName")
        )
        is_group = bool(
            data.get("is_group")
            or data.get("isGroup")
            or len(participants) > 1
            or identifier.startswith("chat")
        )
        service = str(data.get("service") or "")
        unread = int(data.get("unread_count") or data.get("unreadCount") or 0)
        if not unread and (data.get("has_unread") or data.get("is_unread")):
            unread = 1

        last_at = parse_timestamp(
            data.get("last_message_at")
            or data.get("lastMessageAt")
            or data.get("updated_at")
        )
        preview = _first_non_empty(
            data.get("last_message_text"),
            data.get("last_message"),
            data.get("preview"),
        )

        return cls(
            id=int(data.get("id") or data.get("chat_id") or data.get("rowid") or 0),
            identifier=identifier,
            guid=str(data.get("guid") or data.get("chat_guid") or ""),
            name=name,
            contact_name=contact_name,
            service=service,
            is_group=is_group,
            participants=participants,
            participant_names=participant_names,
            last_message_at=last_at,
            unread_count=unread,
            last_message_preview=preview,
        )

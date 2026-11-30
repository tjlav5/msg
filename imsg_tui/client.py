"""Async client wrappers for the `imsg` CLI plus a built-in Demo client."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import AsyncIterator, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from imsg_tui.models import Attachment, Chat, Message, Reaction


class ImsgError(RuntimeError):
    """Base error raised when invoking the imsg CLI fails."""


class ImsgPermissionError(ImsgError):
    """Raised when macOS blocks access to ~/Library/Messages/chat.db."""


class ImsgNotFoundError(ImsgError):
    """Raised when the `imsg` executable cannot be located."""


def parse_json_lines(raw: str) -> list[dict[str, Any]]:
    """Parse either NDJSON (one JSON object per line) or a single JSON object/array."""
    text = raw.strip()
    if not text:
        return []
    # First try parsing as a single JSON payload (array or object)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
        if isinstance(parsed, dict):
            return [parsed]
    except json.JSONDecodeError:
        pass

    # Fall back to NDJSON line-by-line parsing
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or not (line.startswith("{") or line.startswith("[")):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            items.append(obj)
        elif isinstance(obj, list):
            items.extend(item for item in obj if isinstance(item, dict))
    return items


def fold_messages_and_reactions(messages: list[Message]) -> list[Message]:
    """Attach standalone reaction records to their target messages and sort chronologically."""
    normal: list[Message] = []
    by_guid: dict[str, Message] = {}
    pending_reactions: list[Message] = []

    for msg in messages:
        if msg.is_reaction and msg.reacted_to_guid:
            pending_reactions.append(msg)
        else:
            normal.append(msg)
            if msg.guid:
                by_guid[msg.guid] = msg

    for react_msg in pending_reactions:
        target = by_guid.get(react_msg.reacted_to_guid)
        if target is None:
            continue
        emoji = react_msg.reaction_emoji or "👍"
        if react_msg.is_reaction_add:
            target.reactions.append(
                Reaction(
                    emoji=emoji,
                    reaction_type=react_msg.reaction_type,
                    sender=react_msg.sender,
                    sender_name=react_msg.sender_name,
                    is_from_me=react_msg.is_from_me,
                )
            )
        else:
            target.reactions = [
                r
                for r in target.reactions
                if not (
                    r.emoji == emoji
                    and r.sender == react_msg.sender
                    and r.is_from_me == react_msg.is_from_me
                )
            ]

    normal.sort(
        key=lambda m: (
            m.created_at.timestamp() if m.created_at else 0.0,
            m.id,
        )
    )
    return normal


class ImsgBackend(Protocol):
    is_demo: bool

    async def list_chats(self, limit: int = 60, unread_only: bool = False) -> list[Chat]: ...

    async def get_history(self, chat_id: int, limit: int = 50) -> list[Message]: ...

    async def send_message(
        self,
        *,
        chat_id: int | None = None,
        to: str | None = None,
        text: str = "",
        file_path: str | None = None,
    ) -> dict[str, Any]: ...

    async def search(self, query: str, limit: int = 40) -> list[Message]: ...

    async def resolve_contact(self, address: str) -> str | None: ...

    async def resolve_contacts(self, addresses: Iterable[str]) -> dict[str, str]: ...

    def watch(self, since_rowid: int | None = None) -> AsyncIterator[Message]: ...


class CliImsgClient:
    """Async client backed by the local `imsg` CLI binary."""

    is_demo: bool = False

    def __init__(
        self,
        binary: str | None = None,
        db_path: str | None = None,
    ) -> None:
        self.binary = binary or shutil.which("imsg") or "/opt/homebrew/bin/imsg"
        self.db_path = db_path
        self._contact_cache: dict[str, str | None] = {}
        self._contacts_unavailable: bool = False

    def _base_cmd(self, subcommand: str) -> list[str]:
        if not Path(self.binary).exists() and shutil.which(self.binary) is None:
            raise ImsgNotFoundError(
                f"Could not find `imsg` executable at {self.binary!r}. "
                "Install it or pass --imsg-bin."
            )
        cmd = [self.binary, subcommand]
        if self.db_path:
            cmd.extend(["--db", self.db_path])
        return cmd

    def _check_for_permission_error(self, output: str) -> None:
        lower = output.lower()
        if (
            "authorization denied" in lower
            or "full disk access" in lower
            or "cannot access messages database" in lower
            or "operation not permitted" in lower
        ):
            raise ImsgPermissionError(
                "macOS blocked access to ~/Library/Messages/chat.db.\n"
                "Grant Full Disk Access to Terminal.app in System Settings -> "
                "Privacy & Security -> Full Disk Access, then restart Terminal."
            )

    async def _run_json(self, args: list[str], timeout: float = 20.0) -> list[dict[str, Any]]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise ImsgNotFoundError(f"Could not execute {args[0]!r}") from exc

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise ImsgError(f"Command timed out: {' '.join(args[:3])}") from exc

        stdout = stdout_bytes.decode("utf-8", errors="replace")
        stderr = stderr_bytes.decode("utf-8", errors="replace")
        combined = f"{stdout}\n{stderr}"

        self._check_for_permission_error(combined)

        if proc.returncode != 0:
            err_msg = (stderr or stdout).strip() or f"imsg exited with code {proc.returncode}"
            raise ImsgError(err_msg)

        return parse_json_lines(stdout)

    async def list_chats(self, limit: int = 60, unread_only: bool = False) -> list[Chat]:
        cmd = self._base_cmd("chats") + ["--limit", str(limit), "--json"]
        if unread_only:
            cmd.append("--unread-only")
        rows = await self._run_json(cmd)
        chats = [Chat.from_dict(row) for row in rows]
        # Seed contact cache from resolved chats
        for chat in chats:
            if not chat.is_group and chat.identifier and chat.contact_name:
                self._contact_cache[chat.identifier] = chat.contact_name
            for handle, name in chat.participant_names.items():
                self._contact_cache[handle] = name
        # Immediately propagate already-known names into group chats (0 extra calls)
        for chat in chats:
            for handle in chat.participants:
                cached = self._contact_cache.get(handle)
                if cached and handle not in chat.participant_names:
                    chat.participant_names[handle] = cached
        chats.sort(
            key=lambda c: c.last_message_at.timestamp() if c.last_message_at else 0.0,
            reverse=True,
        )
        return chats

    async def get_history(self, chat_id: int, limit: int = 50) -> list[Message]:
        cmd = self._base_cmd("history") + [
            "--chat-id",
            str(chat_id),
            "--limit",
            str(limit),
            "--attachments",
            "--json",
        ]
        rows = await self._run_json(cmd)
        messages = [Message.from_dict(row) for row in rows]
        for msg in messages:
            if msg.sender and msg.sender_name:
                self._contact_cache[msg.sender] = msg.sender_name
            elif msg.sender and msg.sender in self._contact_cache:
                cached = self._contact_cache[msg.sender]
                if cached:
                    msg.sender_name = cached
        return fold_messages_and_reactions(messages)

    async def send_message(
        self,
        *,
        chat_id: int | None = None,
        to: str | None = None,
        text: str = "",
        file_path: str | None = None,
    ) -> dict[str, Any]:
        cmd = self._base_cmd("send")
        if chat_id is not None:
            cmd.extend(["--chat-id", str(chat_id)])
        elif to:
            cmd.extend(["--to", to])
        else:
            raise ImsgError("Either chat_id or recipient (`to`) is required to send.")

        if text:
            cmd.extend(["--text", text])
        if file_path:
            expanded = str(Path(file_path).expanduser())
            cmd.extend(["--file", expanded])
        cmd.append("--json")
        rows = await self._run_json(cmd, timeout=30.0)
        return rows[0] if rows else {"ok": True}

    async def search(self, query: str, limit: int = 40) -> list[Message]:
        clean = query.strip()
        if not clean:
            return []
        cmd = self._base_cmd("search") + [
            "--query",
            clean,
            "--limit",
            str(limit),
            "--json",
        ]
        rows = await self._run_json(cmd)
        messages = [Message.from_dict(row) for row in rows]
        for msg in messages:
            if msg.sender and not msg.sender_name:
                cached = self._contact_cache.get(msg.sender)
                if cached:
                    msg.sender_name = cached
        return messages

    async def resolve_contact(self, address: str) -> str | None:
        key = address.strip()
        if not key or self._contacts_unavailable:
            return None
        if key in self._contact_cache:
            return self._contact_cache[key]
        cmd = self._base_cmd("nickname") + ["--address", key, "--local", "--json"]
        try:
            rows = await self._run_json(cmd, timeout=5.0)
        except ImsgError:
            self._contact_cache[key] = None
            return None
        name: str | None = None
        if rows:
            row = rows[0]
            if row.get("contacts_unavailable"):
                self._contacts_unavailable = True
                return None
            for field_name in (
                "local_contact_name",
                "localContactName",
                "display_name",
                "displayName",
                "contact_name",
                "contactName",
                "name",
                "nickname",
            ):
                val = row.get(field_name)
                if isinstance(val, str) and val.strip() and val.strip() != key:
                    name = val.strip()
                    break
        self._contact_cache[key] = name
        return name

    async def resolve_contacts(
        self, addresses: Iterable[str], *, concurrency: int = 6
    ) -> dict[str, str]:
        """Resolve multiple handles concurrently with caching and early exit if Contacts is unavailable."""
        unique = [addr.strip() for addr in dict.fromkeys(addresses) if addr and addr.strip()]
        resolved: dict[str, str] = {}
        pending: list[str] = []

        for addr in unique:
            if addr in self._contact_cache:
                cached = self._contact_cache[addr]
                if cached:
                    resolved[addr] = cached
            else:
                pending.append(addr)

        if not pending or self._contacts_unavailable:
            return resolved

        # Probe first address sequentially so we detect contacts_unavailable in 1 call
        first = pending.pop(0)
        first_name = await self.resolve_contact(first)
        if first_name:
            resolved[first] = first_name
        if self._contacts_unavailable or not pending:
            return resolved

        sem = asyncio.Semaphore(max(1, concurrency))

        async def _lookup(addr: str) -> tuple[str, str | None]:
            async with sem:
                return addr, await self.resolve_contact(addr)

        results = await asyncio.gather(*(_lookup(a) for a in pending))
        for addr, name in results:
            if name:
                resolved[addr] = name
        return resolved

    async def watch(self, since_rowid: int | None = None) -> AsyncIterator[Message]:
        cmd = self._base_cmd("watch") + [
            "--attachments",
            "--reactions",
            "--debounce",
            "250ms",
            "--json",
        ]
        if since_rowid is not None:
            cmd.extend(["--since-rowid", str(since_rowid)])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            assert proc.stdout is not None
            while True:
                line_bytes = await proc.stdout.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if "authorization denied" in line.lower() or "full disk access" in line.lower():
                    self._check_for_permission_error(line)
                if not line.startswith("{"):
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(payload, dict):
                    continue
                msg = Message.from_dict(payload)
                if msg.sender and not msg.sender_name and not msg.is_from_me:
                    cached = self._contact_cache.get(msg.sender)
                    if cached:
                        msg.sender_name = cached
                    else:
                        resolved = await self.resolve_contact(msg.sender)
                        if resolved:
                            msg.sender_name = resolved
                yield msg

            # Check if process exited with permission error on stderr
            if proc.stderr is not None:
                stderr_text = (await proc.stderr.read()).decode("utf-8", errors="replace")
                if stderr_text:
                    self._check_for_permission_error(stderr_text)
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()


class DemoImsgClient:
    """Self-contained realistic demo backend so the UI can be previewed & tested anytime."""

    is_demo: bool = True

    def __init__(self) -> None:
        now = datetime.now().astimezone()
        self._next_msg_id = 500
        self._watch_queue: asyncio.Queue[Message] = asyncio.Queue()

        self._chats: list[Chat] = [
            Chat(
                id=1,
                identifier="+14155550142",
                contact_name="Alex Rivera",
                service="iMessage",
                is_group=False,
                participants=["+14155550142"],
                last_message_at=now - timedelta(minutes=2),
                unread_count=1,
                last_message_preview="Still on for coffee at 12:30?",
            ),
            Chat(
                id=2,
                identifier="chat9012834",
                name="Weekend Hiking",
                service="iMessage",
                is_group=True,
                participants=["+14155550142", "+14155550199", "sam@example.com"],
                participant_names={
                    "+14155550142": "Alex Rivera",
                    "+14155550199": "Maya Lin",
                    "sam@example.com": "Sam Patel",
                },
                last_message_at=now - timedelta(minutes=24),
                unread_count=2,
                last_message_preview="Sam: Trailhead parking fills up fast after 8am",
            ),
            Chat(
                id=3,
                identifier="+16175550108",
                contact_name="Mom",
                service="iMessage",
                is_group=False,
                participants=["+16175550108"],
                last_message_at=now - timedelta(hours=3),
                unread_count=0,
                last_message_preview="Call me when you have a free minute!",
            ),
            Chat(
                id=4,
                identifier="+12125550177",
                contact_name="Jordan Ellis",
                service="SMS",
                is_group=False,
                participants=["+12125550177"],
                last_message_at=now - timedelta(days=1, hours=2),
                unread_count=0,
                last_message_preview="Sounds good, see you Thursday",
            ),
        ]

        self._history: dict[int, list[Message]] = {
            1: [
                Message(
                    id=101,
                    chat_id=1,
                    guid="demo-101",
                    sender="+14155550142",
                    sender_name="Alex Rivera",
                    is_from_me=False,
                    text="Morning! Did you try out that new terminal Messages UI?",
                    created_at=now - timedelta(days=1, hours=1),
                ),
                Message(
                    id=102,
                    chat_id=1,
                    guid="demo-102",
                    is_from_me=True,
                    text="Just got it running right inside macOS Terminal.app. Super clean and snappy.",
                    created_at=now - timedelta(days=1, minutes=55),
                    reactions=[Reaction(emoji="🔥", sender_name="Alex Rivera")],
                ),
                Message(
                    id=103,
                    chat_id=1,
                    guid="demo-103",
                    sender="+14155550142",
                    sender_name="Alex Rivera",
                    is_from_me=False,
                    text="Nice — way lighter than keeping the full app open.",
                    created_at=now - timedelta(minutes=8),
                ),
                Message(
                    id=104,
                    chat_id=1,
                    guid="demo-104",
                    sender="+14155550142",
                    sender_name="Alex Rivera",
                    is_from_me=False,
                    text="Still on for coffee at 12:30?",
                    created_at=now - timedelta(minutes=2),
                ),
            ],
            2: [
                Message(
                    id=201,
                    chat_id=2,
                    guid="demo-201",
                    sender="+14155550199",
                    sender_name="Maya Lin",
                    is_from_me=False,
                    text="Mapped out the Dipsea -> Steep Ravine loop for Saturday!",
                    created_at=now - timedelta(hours=2),
                    attachments=[
                        Attachment(
                            transfer_name="steep-ravine-map.png",
                            mime_type="image/png",
                            total_bytes=1_420_000,
                        )
                    ],
                ),
                Message(
                    id=202,
                    chat_id=2,
                    guid="demo-202",
                    is_from_me=True,
                    text="Count me in! I'll bring extra snacks and water.",
                    created_at=now - timedelta(hours=1, minutes=40),
                    reactions=[
                        Reaction(emoji="❤️", sender_name="Maya Lin"),
                        Reaction(emoji="👍", sender_name="Sam Patel"),
                    ],
                ),
                Message(
                    id=203,
                    chat_id=2,
                    guid="demo-203",
                    sender="sam@example.com",
                    sender_name="Sam Patel",
                    is_from_me=False,
                    text="Trailhead parking fills up fast after 8am, let's aim to leave by 7:30.",
                    created_at=now - timedelta(minutes=24),
                ),
            ],
            3: [
                Message(
                    id=301,
                    chat_id=3,
                    guid="demo-301",
                    sender="+16175550108",
                    sender_name="Mom",
                    is_from_me=False,
                    text="Call me when you have a free minute! Sending love.",
                    created_at=now - timedelta(hours=3),
                ),
            ],
            4: [
                Message(
                    id=401,
                    chat_id=4,
                    guid="demo-401",
                    is_from_me=True,
                    text="Does Thursday afternoon still work to drop off the guitar amp?",
                    created_at=now - timedelta(days=1, hours=3),
                ),
                Message(
                    id=402,
                    chat_id=4,
                    guid="demo-402",
                    sender="+12125550177",
                    sender_name="Jordan Ellis",
                    is_from_me=False,
                    text="Sounds good, see you Thursday",
                    created_at=now - timedelta(days=1, hours=2),
                ),
            ],
        }

    async def list_chats(self, limit: int = 60, unread_only: bool = False) -> list[Chat]:
        chats = [c for c in self._chats if (not unread_only or c.has_unread)]
        chats.sort(
            key=lambda c: c.last_message_at.timestamp() if c.last_message_at else 0.0,
            reverse=True,
        )
        return chats[:limit]

    async def get_history(self, chat_id: int, limit: int = 50) -> list[Message]:
        msgs = list(self._history.get(chat_id, []))
        return msgs[-limit:]

    async def send_message(
        self,
        *,
        chat_id: int | None = None,
        to: str | None = None,
        text: str = "",
        file_path: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now().astimezone()
        target_chat: Chat | None = None

        if chat_id is not None:
            target_chat = next((c for c in self._chats if c.id == chat_id), None)
        elif to:
            target_chat = next((c for c in self._chats if c.identifier == to), None)
            if target_chat is None:
                new_id = max((c.id for c in self._chats), default=0) + 1
                target_chat = Chat(
                    id=new_id,
                    identifier=to,
                    service="iMessage",
                    participants=[to],
                    last_message_at=now,
                )
                self._chats.insert(0, target_chat)
                self._history[new_id] = []

        if target_chat is None:
            raise ImsgError("Chat not found")

        self._next_msg_id += 1
        attachments: list[Attachment] = []
        if file_path:
            p = Path(file_path).expanduser()
            attachments.append(
                Attachment(
                    transfer_name=p.name,
                    original_path=str(p),
                    total_bytes=p.stat().st_size if p.exists() else 0,
                )
            )

        msg = Message(
            id=self._next_msg_id,
            chat_id=target_chat.id,
            guid=f"demo-{self._next_msg_id}",
            is_from_me=True,
            text=text,
            created_at=now,
            attachments=attachments,
        )
        self._history.setdefault(target_chat.id, []).append(msg)
        target_chat.last_message_at = now
        target_chat.last_message_preview = msg.preview_text
        target_chat.unread_count = 0
        await self._watch_queue.put(msg)

        # Schedule a friendly simulated reply for demo chat #1
        if target_chat.id == 1 and text:
            asyncio.create_task(self._simulate_reply(target_chat))

        return {"ok": True, "id": msg.id, "chat_id": target_chat.id}

    async def _simulate_reply(self, chat: Chat) -> None:
        await asyncio.sleep(1.2)
        self._next_msg_id += 1
        now = datetime.now().astimezone()
        reply = Message(
            id=self._next_msg_id,
            chat_id=chat.id,
            guid=f"demo-{self._next_msg_id}",
            sender=chat.identifier,
            sender_name=chat.contact_name or chat.display_name,
            is_from_me=False,
            text="Awesome, see you there!",
            created_at=now,
        )
        self._history.setdefault(chat.id, []).append(reply)
        chat.last_message_at = now
        chat.last_message_preview = reply.preview_text
        await self._watch_queue.put(reply)

    async def search(self, query: str, limit: int = 40) -> list[Message]:
        q = query.strip().lower()
        if not q:
            return []
        hits: list[Message] = []
        chat_map = {c.id: c for c in self._chats}
        for chat_id, msgs in self._history.items():
            chat = chat_map.get(chat_id)
            for msg in msgs:
                if q in (msg.text or "").lower():
                    hit = Message(
                        id=msg.id,
                        chat_id=msg.chat_id,
                        guid=msg.guid,
                        sender=msg.sender,
                        sender_name=msg.sender_name,
                        is_from_me=msg.is_from_me,
                        text=msg.text,
                        created_at=msg.created_at,
                        chat_name=chat.display_name if chat else "",
                        chat_identifier=chat.identifier if chat else "",
                    )
                    hits.append(hit)
        hits.sort(
            key=lambda m: m.created_at.timestamp() if m.created_at else 0.0,
            reverse=True,
        )
        return hits[:limit]

    async def resolve_contact(self, address: str) -> str | None:
        for chat in self._chats:
            if chat.identifier == address and chat.contact_name:
                return chat.contact_name
            if address in chat.participant_names:
                return chat.participant_names[address]
        return None

    async def resolve_contacts(self, addresses: Iterable[str]) -> dict[str, str]:
        resolved: dict[str, str] = {}
        for addr in addresses:
            name = await self.resolve_contact(addr)
            if name:
                resolved[addr] = name
        return resolved

    async def watch(self, since_rowid: int | None = None) -> AsyncIterator[Message]:
        while True:
            msg = await self._watch_queue.get()
            yield msg

"""LINE factory tools: revisions, native mentions, QR, sharing and receipts.

Translations use the application's durable delivery boundary. Explicit /ack
notices persist before translation and schedule unanswered-member reminders.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import jsonify, request, render_template
from itsdangerous import URLSafeTimedSerializer, BadSignature
from linebot.v3.messaging import Message, TextMessage, FlexMessage, FlexContainer, QuickReply, QuickReplyItem, PostbackAction

import line_quick_reply
import line_card_design
import line_message_ui
import line_command_catalog
import line_ack_reminders
import line_ack_receipts
import line_ack_completion
import line_ack_stopped
import line_translation_delivery as delivery
from line_factory_store import FeatureStore, configured_store, StoreError, encode, measure_storage, mark_delivery
import translation_retry_queue as queue

BUILD_ID = "2026-09-11.2-early-stop-card"
_EVENT = ContextVar("factory_line_event", default=None)
_STATION = ContextVar("factory_selected_station", default=None)
_CONTROL_REPLY = ContextVar("factory_control_reply", default=False)
_QUIET_NOTICE_CONTROL = ContextVar("factory_quiet_notice_control", default=False)
NOTICE_TTL = 7 * 86400
NOTICE_ACTIONS = {"factory_ack", "factory_help", "factory_receipts"}
NOTICE_CONTROL_ACTIONS = NOTICE_ACTIONS | {"factory_stop"}
NOTICE_MANAGEMENT_ACTIONS = {"factory_receipts", "factory_stop"}
DEFAULTS = {"translation_mode": "all", "edit_translation": True, "native_mentions": True,
            "sharing": True, "station_tools": True, "acknowledgements": "command",
            "ack_reminder_enabled": False, "ack_reminder_minutes": 30, "ack_reminder_repeat": True}
_USER = re.compile(r"U[0-9a-f]{32}\Z")
_CODE = re.compile(r"[A-Za-z0-9\u3400-\u9fff][A-Za-z0-9\u3400-\u9fff_.-]{0,39}\Z")
_WORK = re.compile(r"PMI|檢[驗測查]|检[验测查]|生產|生产|產量|设备|設備|班[別次]|交[接班]|"
                   r"入[庫帐帳]|出[貨库庫]|包裝|包装|秤[重料]|標[籤签]|工[單单]|"
                   r"\b(?:produksi|periksa|pemeriksaan|shift|mesin|timbang|gudang|label)\b", re.I)


class SupersededMessage(queue.LeaseLostError):
    """A newer original/cancellation owns the operation now."""


def field(obj, name, default=None):
    if isinstance(obj, dict):
        if name in obj:
            return obj[name]
        pieces = name.split("_")
        return obj.get(pieces[0] + "".join(p.title() for p in pieces[1:]), default)
    return getattr(obj, name, default)


def source_ids(event):
    src = field(event, "source", {})
    return (field(src, "group_id") or field(src, "room_id") or field(src, "user_id") or "",
            field(src, "user_id", "") or "")


def is_bot_admin(host, uid):
    """Use the bot's existing admin registry, including bootstrap admins."""
    if not _USER.fullmatch(str(uid or "")):
        return False
    check = host.get("is_group_admin")
    if callable(check):
        return bool(check(uid))
    entry = host.get("admin_users", {}).get(uid, {})
    return isinstance(entry, dict) and entry.get("is_admin") is True


def owner_or_admin(host, uid, owner):
    return bool(_USER.fullmatch(str(uid or "")) and (uid == owner or is_bot_admin(host, uid)))


def event_identity(event):
    message = field(event, "message", {})
    mid = str(field(message, "id", "") or "")
    if field(event, "type") == "messageEdited":
        raw = str(field(event, "timestamp", 0)) + ":" + str(field(message, "text", ""))
        return mid + ":edit:" + hashlib.sha256(raw.encode()).hexdigest()[:20]
    return mid


def postback_identity(event):
    return "pbk:" + str(field(event, "webhook_event_id") or field(event, "reply_token") or "")


def mentions_bot(message):
    return any(field(item, "is_self", False) is True
               for item in field(field(message, "mention", {}), "mentionees", []) or [])


def native_mentions(message):
    """Only signed webhook mention metadata creates a real mention, never names."""
    raw = str(field(message, "text", "") or "")
    encoded = raw.encode("utf-16-le")
    result = []
    for item in field(field(message, "mention", {}), "mentionees", []) or []:
        if field(item, "is_self", False):
            continue  # Messaging API cannot mention a bot.
        kind, uid = field(item, "type"), field(item, "user_id", "")
        if kind != "all" and (kind != "user" or not _USER.fullmatch(str(uid))):
            continue
        try:
            start, length = int(field(item, "index")), int(field(item, "length"))
            if start < 0 or length <= 0 or (start + length) * 2 > len(encoded):
                continue
            label = encoded[start * 2:(start + length) * 2].decode("utf-16-le")
        except (TypeError, ValueError, UnicodeError):
            continue
        if not label.strip():
            continue
        result.append({"label": label, "type": kind, "userId": uid if kind == "user" else ""})
        if len(result) == 20:
            break
    return result


def ack_recipient_scope(message, mentions):
    """Select scope from the original LINE message, never translated names."""
    if any(item["type"] == "all" for item in mentions):
        return "all"
    raw = bytearray(str(field(message, "text", "") or "").encode("utf-16-le"))
    users = [item for item in field(field(message, "mention", {}), "mentionees", []) or []
             if field(item, "type") == "user"]
    # A person actually named All remains an individual mention. Only literal
    # @all outside native user spans is the command's all-members shorthand.
    for item in users:
        try:
            start, length = int(field(item, "index")), int(field(item, "length"))
            if start >= 0 and length > 0 and (start + length) * 2 <= len(raw):
                raw[start * 2:(start + length) * 2] = b" \x00" * length
        except (TypeError, ValueError):
            pass
    if re.search(r"(?<![A-Za-z0-9_@])@all(?![A-Za-z0-9_])", raw.decode("utf-16-le", errors="replace"), re.I):
        return "all"
    if users:
        if sum(not field(item, "is_self", False) for item in users) != sum(
                item["type"] == "user" for item in mentions):
            raise ValueError("未取得指定成員的 LINE 身分，請重新使用 @ 選人後發送指令。\n"
                             "Identitas anggota belum tersedia. Pilih anggota melalui @ lalu kirim lagi.")
        return "mentioned"
    return "all"


def text_with_mentions(message, mentions):
    """Escape literal braces; preserve all text while substituting known spans."""
    obj = message.to_dict() if hasattr(message, "to_dict") else copy.deepcopy(message)
    if obj.get("type") != "text" or not mentions:
        return obj
    value, substitution = obj.get("text", ""), {}
    spans = []
    for item in sorted(mentions, key=lambda x: len(x["label"]), reverse=True):
        start = value.find(item["label"])
        while start >= 0 and any(start < end and start + len(item["label"]) > begin for begin, end, _ in spans):
            start = value.find(item["label"], start + len(item["label"]))
        if start < 0:
            continue
        spans.append((start, start + len(item["label"]), item))
    if not spans:
        return obj
    parts, end = [], 0
    for index, (begin, finish, item) in enumerate(sorted(spans)):
        key = "person" + str(index)
        parts.append(value[end:begin].replace("{", "{{").replace("}", "}}"))
        parts.append("{" + key + "}")
        mentionee = {"type": item["type"]}
        if item["type"] == "user":
            mentionee["userId"] = item["userId"]
        substitution[key] = {"type": "mention", "mentionee": mentionee}
        end = finish
    parts.append(value[end:].replace("{", "{{").replace("}", "}}"))
    text = "".join(parts)
    if delivery.utf16_units(text) > 5000:
        return obj  # Braces can expand at the framing limit; keep readable text.
    obj.update(type="textV2", text=text, substitution=substitution)
    return obj


def station_prompt():
    station = _STATION.get()
    if not station:
        return ""
    # Context identifies the referent only; it must never append an SOP action.
    return ("\n<selected_factory_station>使用者已選定以下設備／站別背景。"
            "僅用於消除原文簡稱歧義；不得把背景或作業說明添加到譯文，"
            "不得覆寫原文明確指定的其他設備、數字、動作或否定。\n" +
            encode({k: station.get(k, "") for k in ("code", "name_zh", "name_id", "context")}) +
            "\n</selected_factory_station>")


def station_scope():
    return hashlib.sha256(station_prompt().encode()).hexdigest()[:16] if _STATION.get() else ""


def measure_delivery(kind):
    """Include pre-translation storage and LINE delivery in request timing."""
    def decorate(fn):
        @wraps(fn)
        def run(*args, **kwargs):
            import webhook_runtime
            with measure_storage() as stats, webhook_runtime.timing_scope():
                timing = webhook_runtime.event_timing(args[0] if args else None)
                from flask import current_app, has_app_context
                if has_app_context():
                    logger = current_app.logger
                else:
                    import logging
                    logger = logging.getLogger("app")
                logger.info("[TranslationStart] kind=%s trace=%s ingress_ms=%s queue_ms=%s uptime_ms=%s",
                            kind, timing["trace"], timing["ingress_ms"], timing["queue_ms"], timing["uptime_ms"])
                try:
                    return fn(*args, **kwargs)
                finally:
                    ai_ms, attempts = webhook_runtime.ai_timing()
                    sent = stats["delivered_ms"]
                    event_sent = (timing["event_age_ms"] + round(sent)
                                  if timing["event_age_ms"] is not None and sent is not None else None)
                    logger.info("[DeliveryPerf] kind=%s total=%dms sent=%s storage=%dms storage_calls=%d storage_skipped=%d "
                                "trace=%s ingress_ms=%s queue_ms=%s event_sent_ms=%s uptime_ms=%s ai_ms=%s ai_attempts=%s",
                                kind, (time.monotonic() - stats["started"]) * 1000,
                                (str(round(stats["delivered_ms"])) + "ms") if stats["delivered_ms"] is not None else "none",
                                stats["milliseconds"], stats["requests"], stats["skipped"],
                                timing["trace"], timing["ingress_ms"], timing["queue_ms"], event_sent,
                                timing["uptime_ms"], ai_ms, attempts)
                    logger.info("[TranslationStages] trace=%s inclusive_ms=%s",
                                timing["trace"], json.dumps(webhook_runtime.stage_snapshot(),
                                                         sort_keys=True, separators=(",", ":")))
        return run
    return decorate


class FactoryHub:
    def __init__(self, app, host, store=None):
        self.app, self.h = app, host
        self.menu = host.get("quick_reply_menu") or line_quick_reply.Menu(host)
        self._store = store
        self._pid = os.getpid()
        self._lock = threading.RLock()
        self._insight_cache = {}
        self._revision_db = None
        self._member_seen = {}
        self.reminders = line_ack_reminders.NoticeService(self)
        self.reminder_worker = line_ack_reminders.NoticeWorker(self.reminders, app.logger)

    def _reset_after_fork(self):
        if self._pid == os.getpid():
            return
        # A preloaded parent may fork while its poller holds a storage lock.
        # Child workers must not inherit locked mutexes or HTTP sessions.
        old = self._store
        self._pid, self._lock = os.getpid(), threading.RLock()
        self._revision_db, self._insight_cache = None, {}
        self._member_seen = {}
        if old is not None:
            self._store = FeatureStore(path=old.path, url=old.url, token=old.token, command=old._override)
            self._store.prefix = old.prefix

    @property
    def store(self):
        self._reset_after_fork()
        with self._lock:
            if self._store is None:
                self._store = configured_store()
            return self._store

    def settings(self):
        return self.h.get("factory_line_settings") or {}

    def options(self, group):
        return {**DEFAULTS, **self.settings().get("groups", {}).get(group, {}), **self.menu.factory_options(group)}

    def ack_options(self, group):
        # Read only for explicit notices and the poller, never normal translations.
        shared = self.store.get("ack-settings") or {}
        return {**self.options(group), **shared.get("groups", {}).get(group, {})}

    def remember_members(self, group, members):
        """Keep IDs even when optional name lookup fails; use the local journal.

        This adds no cloud lookup to ordinary translation. The reminder outbox
        snapshots the discovered members into its own shared durable storage.
        """
        if not str(group).startswith(("C", "R")):
            return
        clean = {uid: self._short(name or "未取得姓名 / Nama belum tersedia", 80)
                 for uid, name in members.items() if isinstance(uid, str) and _USER.fullmatch(uid)}
        if not clean:
            return
        try:
            self._reset_after_fork()
            with self._lock:
                changed = {uid: name for uid, name in clean.items() if self._member_seen.get((group, uid)) != name}
                if not changed:
                    return
                def merge(old):
                    old = old or {}
                    for uid, name in changed.items():
                        if uid not in old or name != "未取得姓名 / Nama belum tersedia":
                            old[uid] = name
                    return old
                self.revisions.update("known-members:" + group, merge, 365 * 86400)
                if len(self._member_seen) > 5000:
                    self._member_seen.clear()
                self._member_seen.update({(group, uid): name for uid, name in changed.items()})
        except Exception:
            self.app.logger.warning("[FactoryMembers] local member journal unavailable")

    def known_members(self, group):
        try:
            members = self.revisions.get("known-members:" + group) or {}
        except Exception:
            members = {}
        members.update(self.h.get("group_user_names", {}).get(group, {}))
        return {uid: str(name or "未取得姓名 / Nama belum tersedia") for uid, name in members.items()
                if isinstance(uid, str) and _USER.fullmatch(uid)}

    def observe_members(self, event):
        group, uid = source_ids(event)
        members = {uid: self._member_name(group, uid)} if _USER.fullmatch(str(uid)) else {}
        for item in native_mentions(field(event, "message", {})):
            if item["type"] == "user":
                members[item["userId"]] = item["label"].lstrip("@")
        self.remember_members(group, members)

    @staticmethod
    def ack_settings_version(document):
        return hashlib.sha256(encode(document or {}).encode()).hexdigest()[:24]

    def _rev_key(self, group, message):
        return "revision:" + hashlib.sha256((group + ":" + message).encode()).hexdigest()

    @property
    def revisions(self):
        self._reset_after_fork()
        # Same local persistence boundary as the durable LINE outbox. Optional
        # cloud interaction storage must not stop core translation during outage.
        path = str(queue.DB_PATH) + ".revisions"
        with self._lock:
            if self._revision_db is None or self._revision_db.path != path:
                self._revision_db = FeatureStore(path=path)
            return self._revision_db

    def _update_revision(self, key, advance):
        latest = self.revisions.update(key, advance, 30 * 86400)
        try:
            remote = self.store.merge_revision(key, latest, 30 * 86400)
            latest = self.revisions.merge_revision(key, remote, 30 * 86400)
        except StoreError:
            self.app.logger.warning("[FactoryTools] cloud interactions unavailable; local revision journal retained")
        return latest

    @contextmanager
    def message_scope(self, event, kind):
        group, uid = source_ids(event)
        self.observe_members(event)
        message = field(event, "message", {})
        mid = str(field(message, "id", "") or "")
        options = self.options(group)
        edited = field(event, "type") == "messageEdited"
        text = str(field(message, "text", "") or "")
        command = text.startswith("/") or bool(self.h.get("_detect_control_shortcut", lambda _: None)(text))
        filtered = (edited and (not options["edit_translation"] or command)) or (
            kind == "text" and group.startswith(("C", "R")) and not command and
            options["translation_mode"] == "mentioned" and not mentions_bot(message)
        )
        if filtered and not edited:
            yield False
            return
        identity = event_identity(event)
        timestamp = int(field(event, "timestamp", 0) or 0)
        revision = {"group_id": group, "message_id": mid, "identity": identity,
                    "timestamp": timestamp, "edited": edited,
                    "order": str(field(event, "webhook_event_id", "") or ""),
                    "mentions": native_mentions(message), "user_id": uid}
        if group and mid:
            key = self._rev_key(group, mid)
            def advance(old):
                if old:
                    if old.get("cancelled"):
                        return old
                    old_order = (old.get("timestamp", 0), old.get("order", ""))
                    new_order = (timestamp, revision["order"])
                    if old.get("identity") != identity and (not edited or new_order <= old_order):
                        return old
                return {**revision, "cancelled": False}
            latest = self._update_revision(key, advance)
            if latest.get("cancelled") or latest.get("identity") != identity:
                yield False
                return
            if edited:
                queue.cancel_source(group, mid, except_identity=identity)
                journal_factory = self.h.get("_conversation_journal")
                if journal_factory:
                    try:
                        journal_factory().invalidate_edit(group, mid, timestamp / 1000)
                    except Exception as exc:
                        self.app.logger.warning("[ConversationContext] edited evidence cleanup failed: %s", exc)
        if filtered:
            yield False
            return
        marker = _EVENT.set(revision)
        try:
            yield True
        finally:
            _EVENT.reset(marker)

    def job_key(self, group, message_id, default):
        current = _EVENT.get()
        if current and current["group_id"] == group and current["message_id"] == str(message_id):
            return group + ":" + current["identity"]
        return default

    def payload_metadata(self):
        return copy.deepcopy(_EVENT.get())

    def current(self, metadata):
        if not metadata or not metadata.get("message_id"):
            return True
        key = self._rev_key(metadata["group_id"], metadata["message_id"])
        latest = self.revisions.get(key)
        if latest is None:
            latest = self.store.get(key)
        return bool(latest and not latest.get("cancelled") and latest.get("identity") == metadata.get("identity"))

    def assert_current(self, payload):
        metadata = (payload or {}).get("factory_event")
        if metadata and not self.current(metadata):
            raise SupersededMessage("source was edited or unsent")

    def unsend(self, event):
        group, _ = source_ids(event)
        mid = str(field(field(event, "unsend", {}), "message_id", "") or "")
        if not group or not mid:
            return
        self._update_revision(self._rev_key(group, mid), lambda old: {
            **(old or {}), "group_id": group, "message_id": mid, "cancelled": True,
        })
        queue.cancel_source(group, mid)
        # Conversation evidence follows the same unsend lifecycle as replies.
        import conversation_context
        try:
            conversation_context.SourceJournal(str(queue.DB_PATH) + ".context").remove(group, mid)
        except Exception as exc:
            self.app.logger.warning("[ConversationContext] unsend cleanup failed: %s", exc)
        # Do not keep accessible copies in receipts or translation buttons.
        try:
            indexed = self.store.get("source-contexts:" + self._rev_key(group, mid)) or {}
            for token in indexed.get("tokens", []):
                self.store.delete("context:" + token)
                self.store.delete("notice:" + group + ":" + token)
            self.store.delete("source-contexts:" + self._rev_key(group, mid))
            previous_notices = self.store.recent("notice:" + group, 200)
        except StoreError:
            previous_notices = []  # Tombstone already blocks all further use.
            self.app.logger.warning("[FactoryTools] unsent source blocked; cloud cleanup deferred to TTL")
        for context in previous_notices:
            if context.get("msg_id") == mid:
                self.store.delete("context:" + context["token"])
                self.store.delete("notice:" + group + ":" + context["token"])
        cache = self.h.get("_translation_action_cache", {})
        with self.h.get("_translation_action_lock", self._lock):
            for token, context in list(cache.items()):
                if context.get("group_id") == group and context.get("msg_id") == mid:
                    cache.pop(token, None)

    def _wants_notice(self, group, record):
        return bool(self.menu.notice_rows(group, record.get("original", ""), record.get("menu_kind", "text"),
                                          requested=bool(record.get("notice_requested"))))

    @staticmethod
    def _short(value, units=160):
        value = str(value or "")
        encoded = value.encode("utf-16-le")
        return value if len(encoded) <= units * 2 else encoded[:(units - 1) * 2].decode("utf-16-le", errors="ignore") + "…"

    def _member_name(self, group, uid, *, lookup=False):
        name = self.h.get("group_user_names", {}).get(group, {}).get(uid)
        if not name and uid and lookup and callable(self.h.get("get_display_name")):
            try:
                name = self.h["get_display_name"](group, uid)
            except Exception:
                self.app.logger.warning("[FactoryReceipt] member name lookup unavailable")
        # A missing optional profile must not prevent recording the signed user.
        return self._short(name or "未取得姓名 / Nama belum tersedia", 80)

    def _notice_footer(self, token, record):
        buttons = [(row["label"], row["action"]) for row in self.menu.notice_rows(
            record.get("group_id", ""), record.get("original", ""), record.get("menu_kind", "text"), requested=True)]
        if (record.get("reminder_minutes") and not record.get("reminder_stopped_at")
                and record.get("reminder_state") != "no_pending"):
            buttons.append(("停止提醒/Stop", "factory_stop"))
        buttons = [("查看回覆/Status" if action == "factory_receipts" else label, action) for label, action in buttons]
        return line_message_ui.notice_footer(token, buttons)

    def _notice_card(self, token, text, record, view=None):
        card = line_message_ui.notice_card(token, text, record, self._notice_footer(token, record), view,
                                           assets=line_card_design.asset_base())
        return FlexMessage(alt_text=self._short("作業確認：" + str(record.get("original") or text), 350),
                           contents=FlexContainer.from_dict(card))

    def _attach_notice(self, messages, token, record):
        # Embed controls in the translated bubble so another chat message cannot
        # dismiss them. Reuse the same token; never create a second receipt.
        for index in range(len(messages) - 1, -1, -1):
            obj = messages[index].to_dict()
            bubble = obj.get("contents", {})
            if obj.get("type") != "flex" or bubble.get("type") != "bubble":
                continue
            if "action=factory_ack&token=" + token in encode(bubble):
                return messages
            footer = self._notice_footer(token, record)
            if bubble.get("footer"):
                bubble["footer"] = {"type": "box", "layout": "vertical", "spacing": "sm",
                                    "contents": [bubble["footer"], footer]}
            else:
                bubble["footer"] = footer
            if len(encode(bubble).encode()) < 28000:
                messages[index] = Message.from_dict(obj)
                return messages
        text = "📋 作業確認 / Konfirmasi #" + token[:6] + "\n" + self._short(record.get("original"), 240)
        card = self._notice_card(token, text, record)
        if messages:
            card.quick_reply = getattr(messages[-1], "quick_reply", None)
            messages[-1].quick_reply = None
        messages.append(card)
        return messages

    def get_notice(self, token, group):
        if not group or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", str(token or "")):
            return None
        row = self.store.get("notice:" + group + ":" + token)
        if not row:
            return None
        # Style controls have a 30-minute TTL. Receipts have their own seven-day
        # lifetime, including notices created by the previous release.
        if (row.get("group_id") != group or
                float(row.get("created_at", 0)) + NOTICE_TTL <= time.time() or
                not self.current(row.get("factory_event"))):
            return None
        return row

    def save_context(self, token, record, *, receipt_at=None):
        record = copy.deepcopy(record)
        record["token"] = token
        record["factory_event"] = record.get("factory_event") or self.payload_metadata()
        remaining = max(1, int(record.get("expires_at", time.time() + 86400) - time.time()))
        group, mid = record.get("group_id", ""), record.get("msg_id")
        source_key = "source-contexts:" + self._rev_key(group, mid) if group and mid else None
        notice = None
        if self._wants_notice(group, record):
            record["_notice_prepared"] = True
            members = record.get("expected", self.h.get("group_user_names", {}).get(group, {}))
            created = time.time()
            sender_id = (record.get("factory_event") or {}).get("user_id") or record.get("user_id", "")
            notice = {**record, "created_at": created, "expires_at": created + NOTICE_TTL,
                      "sender_id": sender_id, "sender_name": self._member_name(group, sender_id), "responses": {},
                      "delivery_state": "prepared",
                      "expected": {uid: str(name) for uid, name in members.items() if _USER.fullmatch(uid) and uid != sender_id},
                      "roster_basis": record.get("roster_basis", "known_chat_members")}
            # Freeze the same audience in the recovery context. A later tap
            # must never enroll its actor before checking this snapshot.
            record.update(expected=copy.deepcopy(notice["expected"]), sender_id=sender_id)
            if record.get("notice_command"):
                options = self.ack_options(group)
                pending = bool(record.get("translation_pending"))
                notice.update(wake_at=created, reminder_state="waiting_translation" if pending else "waiting_delivery",
                              reminder_minutes=options["ack_reminder_minutes"] if options["ack_reminder_enabled"] else 0,
                              reminder_repeat=options["ack_reminder_repeat"], reminder_round=0, reminder_count=0)
                if receipt_at is not None:
                    # A signed recipient tap proves the old card exists. Never
                    # expose a waiting_delivery row between repair and receipt
                    # CAS: a worker could otherwise resend the full card.
                    due = receipt_at + notice["reminder_minutes"] * 60 if notice["reminder_minutes"] else None
                    notice.update(delivery_state="delivered", delivered_at=receipt_at,
                                  reminder_due_at=due, next_reminder_at=due, wake_at=due,
                                  reminder_state="pending" if due is not None else "off")
                elif not pending:
                    notice["initial_messages"] = self._notice_messages(notice)
        self.store.save_interaction(record, remaining, source_key=source_key, notice=notice)
        return record

    def _notice_messages(self, notice):
        token, group = notice["token"], notice["group_id"]
        body = str(notice.get("original", "")) + "\n\n" + str(notice.get("translated", ""))
        heading = "📋 作業確認 / Konfirmasi #" + token[:6] + "\n"
        if delivery.utf16_units(heading + body) <= 1800:
            messages = [self._notice_card(token, heading + body, notice)]
        else:
            messages = [TextMessage(text=part) for part in delivery.split_text(body)]
            messages.append(self._notice_card(token, heading + self._short(notice.get("original"), 250), notice))
        mentions = notice.get("notice_mentions") or []
        if mentions and self.options(group)["native_mentions"]:
            # Flex text renders names literally. textV2 retains real identities.
            mention_line = TextMessage(text="📣 " + " ".join(item["label"] for item in mentions))
            messages.insert(0, Message.from_dict(text_with_mentions(mention_line, mentions)))
        if len(messages) > 5:
            raise ValueError("通知與譯文過長，請分成較短的 /ack 通知。")
        return [message.to_dict() for message in messages]

    def prepare_notice_translation(self, notice):
        """Run outside CAS; only the current lease may commit the result."""
        marker = _EVENT.set(notice.get("factory_event"))
        try:
            src, translated = self._translate_notice(notice["group_id"], notice["sender_id"], notice["original"])
            self.assert_current(notice)
            prepared = dict(notice, src=src, translated=translated, translation_pending=False,
                            reminder_state="waiting_delivery", context_pending=True, last_error="", last_error_stage="")
            prepared["initial_messages"] = self._notice_messages(prepared)
            return {key: prepared[key] for key in ("src", "translated", "translation_pending", "reminder_state",
                                                  "context_pending", "last_error", "last_error_stage", "initial_messages")}
        finally:
            _EVENT.reset(marker)

    def sync_notice_context(self, notice):
        # If a restart interrupts this write, the translated notice remains the
        # authoritative checkpoint. No model call or LINE send needs repeating.
        self.assert_current(notice)
        record = {key: copy.deepcopy(notice[key]) for key in (
            "token", "group_id", "user_id", "original", "translated", "src", "msg_id", "factory_event",
            "expires_at", "notice_requested", "notice_command", "notice_mentions", "expected", "roster_basis",
            "recipient_scope", "recipient_ids", "translation_pending") if key in notice}
        source_key = "source-contexts:" + self._rev_key(record["group_id"], record["msg_id"]) if record.get("msg_id") else None
        self.store.save_interaction(record, max(1, int(notice["expires_at"] - time.time())), source_key=source_key)

    def get_context(self, token, group=None):
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", str(token or "")):
            return None
        record = self.store.get("context:" + token)
        if (not record or record.get("translation_pending") or record.get("expires_at", 0) <= time.time() or
                (group and record.get("group_id") != group) or not self.current(record.get("factory_event"))):
            return None
        return record

    def _context_for_delivery(self, messages, payload, rendered):
        group = payload.get("group_id") or payload.get("user_id") or ""
        def tokens(value):
            if isinstance(value, dict):
                if value.get("type") == "postback":
                    params = dict(urllib.parse.parse_qsl(value.get("data") or ""))
                    token = params.get("context_token") or params.get("token")
                    if token:
                        yield token
                for child in value.values():
                    yield from tokens(child)
            elif isinstance(value, list):
                for child in value:
                    yield from tokens(child)
        seen = set()
        for message in messages:
            # Flex buttons and Quick Reply can both already own this context.
            for token in tokens(message.to_dict()):
                if token in seen:
                    continue
                seen.add(token)
                with self.h.get("_translation_action_lock", self._lock):
                    record = copy.deepcopy(self.h.get("_translation_action_cache", {}).get(token))
                if not record:
                    record = self.get_context(token, group)
                elif (record.get("expires_at", 0) <= time.time() or record.get("group_id") != group or
                      not self.current(record.get("factory_event"))):
                    record = None
                if record:
                    metadata = payload.get("factory_event")
                    if metadata and not record.get("factory_event") and str(record.get("msg_id")) == str(metadata.get("message_id")):
                        record["factory_event"] = metadata
                        record = self.save_context(token, record)
                        # Only an existing receipt needs late revision binding.
                        # Ordinary media has no receipt in command-only mode;
                        # don't spend a cloud read looking for one. The prepared
                        # marker also covers receipts from the older release.
                        if record.get("_notice_prepared"):
                            self.store.update("notice:" + group + ":" + token,
                                              lambda row: {**row, "factory_event": metadata,
                                                           "sender_id": metadata.get("user_id", ""),
                                                           "sender_name": self._member_name(group, metadata.get("user_id", ""))}
                                              if row and not row.get("factory_event") else row,
                                              7 * 86400)
                        with self.h.get("_translation_action_lock", self._lock):
                            cache = self.h.get("_translation_action_cache", {})
                            if token in cache:
                                cache[token] = record
                    return token, record
        original = (payload.get("source_text") or payload.get("ocr_text") or
                    payload.get("transcribed_text") or payload.get("document_text") or "")
        if not original:
            return None, None
        token = secrets.token_urlsafe(12)
        record = {"group_id": group, "original": str(original), "translated": rendered,
                  "src": payload.get("src_lang", "auto"), "tgt": (payload.get("target_langs") or [""])[0],
                  "msg_id": payload.get("message_id", ""), "factory_event": payload.get("factory_event"),
                  "expires_at": time.time() + 7 * 86400}
        return token, self.save_context(token, record)

    def decorate_delivery(self, messages, payload, text):
        """Create complete, serializable deliveries before their first send."""
        if _CONTROL_REPLY.get():
            return messages
        self.assert_current(payload)
        group = payload.get("group_id") or payload.get("user_id") or ""
        options = self.options(group)
        metadata = payload.get("factory_event") or self.payload_metadata() or {}
        if metadata.get("edited"):
            messages.insert(0, TextMessage(text="✏️ 原文已修改，以下為更正翻譯。\nTeks asli diedit; berikut terjemahan terbaru."))
        kind = "image" if payload.get("kind") in {"image", "video"} else "text"
        token = None
        record = {"group_id": group, "original": (payload.get("source_text") or payload.get("ocr_text") or
                  payload.get("transcribed_text") or payload.get("document_text") or ""),
                  "translated": text, "tgt": (payload.get("target_langs") or [""])[0], "menu_kind": kind}
        try:
            if self.menu.needs_context(group, kind) or payload.get("notice_requested"):
                token, record = self._context_for_delivery(messages, payload, text)
        except StoreError:
            self.app.logger.warning("[FactoryTools] interaction buttons unavailable; translation delivery continues")
        if token and self._wants_notice(group, record):
            try:
                if not record.get("_notice_prepared"):
                    record = self.save_context(token, record)
                payload["factory_notice_token"] = token
                messages = self._attach_notice(messages, token, record)
            except StoreError:
                self.app.logger.warning("[FactoryTools] receipt storage unavailable; no confirmation buttons added")
                token, record = None, None
        # No independently appended buttons. The final message owns exactly
        # the same ordered menu the administrator configured for this group.
        kind = (record or {}).get("menu_kind", kind)
        for message in messages:
            message.quick_reply = None
        if messages:
            messages[-1].quick_reply = self.menu.build(group, record, token, kind)
        if options["native_mentions"] and group.startswith(("C", "R")) and metadata.get("mentions"):
            mentions = metadata["mentions"]
            # A companion native mention preserves the existing Flex card.
            converted = False
            for index, message in enumerate(messages):
                obj = text_with_mentions(message, mentions)
                if obj.get("type") == "textV2":
                    messages[index] = Message.from_dict(obj)
                    converted = True
                    break
            if not converted:
                header = TextMessage(text="📣 " + " ".join(item["label"] for item in mentions))
                messages.insert(0, Message.from_dict(text_with_mentions(header, mentions)))
        return messages

    def delivery_accepted(self, payload, plan):
        mark_delivery()
        token = plan.get("factory_notice_token")
        if not token:
            return
        group = payload.get("group_id") or payload.get("user_id")
        try:
            self.store.update("notice:" + group + ":" + token,
                              lambda row: {**row, "delivery_state": "delivered"} if row else None,
                              7 * 86400)
        except StoreError:
            # LINE has already accepted it. Never resend just to update stats.
            self.app.logger.warning("[FactoryTools] delivery accepted; receipt status sync unavailable")

    def _signer(self):
        secret = self.h.get("LINE_CHANNEL_SECRET") or os.environ.get("LINE_CHANNEL_SECRET")
        if not secret:
            raise StoreError("尚未設定 LINE Channel Secret。")
        return URLSafeTimedSerializer(secret, salt="line-factory-member-session-v1")

    def session_url(self, group, uid, context=""):
        ticket = self._signer().dumps({"group_id": group, "user_id": uid, "context": context})
        params = urllib.parse.urlencode({"view": "factory", "session": ticket})
        liff_id = self.h.get("LIFF_ID", "").strip()
        if liff_id:
            return "https://liff.line.me/" + liff_id + "?" + params
        base = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
        if not base.startswith("https://"):
            raise StoreError("請先設定 LIFF_ID，或 HTTPS 的 PUBLIC_URL。")
        return base + "/liff/settings?" + params

    def member_session(self):
        token = request.headers.get("X-Factory-Session", "")
        try:
            data = self._signer().loads(token, max_age=600)
            if not isinstance(data, dict) or not data.get("group_id") or not data.get("user_id"):
                raise BadSignature("missing actor")
            return data
        except BadSignature as exc:
            raise PermissionError("連結已過期，請回 LINE 按「工廠工具」。 / Tautan kedaluwarsa; buka kembali dari LINE.") from exc

    def _reply(self, event, text, *, url=None, notice=None, card=None, retry_suffix=""):
        if _QUIET_NOTICE_CONTROL.get():
            return  # Notice taps may never reach reply or push fallback.
        from linebot.v3.messaging import URIAction
        group, _ = source_ids(event)
        msg = (Message.from_dict(card) if card else
               self._notice_card(notice["token"], text, notice) if notice else TextMessage(text=text))
        if url:
            msg.quick_reply = QuickReply(items=[QuickReplyItem(action=URIAction(label="開啟/Buka", uri=url))])
        marker = _CONTROL_REPLY.set(True)
        try:
            self.h["_send_reply_with_push_fallback"](
                reply_token=field(event, "reply_token"), target_id=group, message_obj=msg,
                fallback_text=text, retry_key="factory-control:" + str(field(event, "webhook_event_id") or field(event, "reply_token")) + retry_suffix)
        finally:
            _CONTROL_REPLY.reset(marker)

    def command(self, event):
        text = line_command_catalog.normalize_command(str(field(field(event, "message", {}), "text", "") or "").strip())
        match = re.fullmatch(r"/(?:ack|確認|确认)(?:\s+([\s\S]*))?", text, re.I)
        if match:
            return self._notice_command(event, (match.group(1) or "").strip())
        if text.casefold() not in {"/factory", "/工廠", "/qr", "/掃碼"}:
            return False
        group, uid = source_ids(event)
        if not uid:
            self._reply(event, "無法辨識 LINE 使用者。 / Pengguna LINE tidak teridentifikasi.")
            return True
        url = self.session_url(group, uid)
        self._reply(event, "🏭 工廠工具 / Alat pabrik\n掃描站別、查看作業說明與雙語翻譯。\n"
                          "Pindai stasiun, lihat petunjuk, dan terjemahkan.\n" + url, url=url)
        return True

    def _notice_command(self, event, content):
        group, uid = source_ids(event)
        if not group.startswith(("C", "R")) or not _USER.fullmatch(uid):
            self._reply(event, "請在群組使用 /ack 通知內容。\nGunakan /ack isi pesan di grup.")
            return True
        if not content:
            self._reply(event, "發起作業確認：/ack 通知內容\n也可使用 /確認 通知內容\n"
                              "例如：/ack 今天下班前請完成設備檢查。\n"
                              "@All 或未標記：追蹤全群；只 @ 指定成員：僅追蹤那些人。\n"
                              "請用 LINE 的 @ 選人；按了解只記錄，不另發訊息。\n"
                              "Buat konfirmasi: /ack isi pesan. @All atau tanpa mention: seluruh grup; "
                              "mention anggota tertentu: hanya mereka. Pilih anggota lewat @ di LINE. "
                              "Jawaban dicatat tanpa pesan balasan.")
            return True
        if delivery.utf16_units(content) > 1500:
            self._reply(event, "通知內容最多 1500 個 LINE 字元，請分段發起。\nMaksimal 1500 karakter per pemberitahuan.")
            return True
        rows = self.menu.notice_rows(group, content, requested=True)
        if not any(row["action"] == "factory_ack" for row in rows):
            self._reply(event, "此群組已關閉作業確認。請在後台「快捷鍵」選擇此群組，"
                              "將「作業確認觸發方式」設為「輸入 /ack 或 /確認 指令才建立」，並按「儲存此設定」。\n"
                              "Konfirmasi dinonaktifkan untuk grup ini. Aktifkan mode perintah /ack di pengaturan grup, lalu simpan.")
            return True
        mentions = native_mentions(field(event, "message", {}))
        metadata = self.payload_metadata() or {"group_id": group, "user_id": uid,
                                                "message_id": str(field(field(event, "message", {}), "id", "")),
                                                "identity": event_identity(event), "mentions": mentions}
        identity = metadata.get("identity") or str(field(event, "webhook_event_id") or "")
        if not identity:
            raise ValueError("通知缺少 LINE 訊息識別碼。")
        token = hashlib.sha256((group + ":ack:" + identity).encode()).hexdigest()[:24]
        key = "notice:" + group + ":" + token
        try:
            existing = self.store.get(key)
            if not existing:
                recipient_scope = ack_recipient_scope(field(event, "message", {}), mentions)
                self.assert_current({"factory_event": metadata})
                known = self.known_members(group)
                members = dict(known) if recipient_scope == "all" else {}
                basis = "known_chat_members"
                if recipient_scope == "mentioned":
                    basis = "explicit_mentions"
                else:
                    try:
                        ids = self.h.get("_factory_member_ids", line_ack_reminders.member_ids)(group)
                        if not isinstance(ids, list) or not ids or any(
                                not isinstance(member, str) or not _USER.fullmatch(member) for member in ids):
                            raise ValueError("LINE member list is incomplete")
                        members = {member: members.get(member) or self._member_name(group, member)
                                   for member in ids if isinstance(member, str) and _USER.fullmatch(member)}
                        basis = "line_group_members"
                    except Exception:
                        self.app.logger.info("[FactoryAck] using known chat member snapshot")
                for mention in mentions:
                    if mention["type"] == "user":
                        members.setdefault(mention["userId"], known.get(mention["userId"]) or
                                           self._short(mention["label"].lstrip("@"), 80))
                departed = self.store.get("members-left:" + group) or {}
                members = {member: name for member, name in members.items() if member not in departed and member != uid}
                self.remember_members(group, members)
                self.save_context(token, {"group_id": group, "user_id": uid, "original": content,
                    "translated": "", "src": "", "translation_pending": True,
                    "msg_id": metadata.get("message_id", ""),
                    "factory_event": metadata, "expires_at": time.time() + NOTICE_TTL,
                    "notice_requested": True, "notice_command": True, "notice_mentions": mentions,
                    "expected": members, "roster_basis": basis, "recipient_scope": recipient_scope,
                    "recipient_ids": list(members) if recipient_scope == "mentioned" else []})
            self.reminders.process(key)
            self.reminder_worker.start()
            row = self.store.get(key)
            if (row and row.get("reminder_state") == "failed" and row.get("last_error")
                    and row.get("last_error_kind") == "input"):
                self._reply(event, row["last_error"], retry_suffix=":ack-preparation-error")
            if row and row.get("delivery_state") != "delivered" and row.get("wake_at") is not None:
                import webhook_runtime
                if self.store.path and not webhook_runtime.persistent_outbox(self.store.path):
                    # A Render temporary file cannot be the only acknowledged
                    # copy of an unfinished command. Keep LINE redelivery open.
                    raise webhook_runtime.PendingWebhookWork("notice preparation or delivery is still pending")
        except StoreError:
            self.app.logger.exception("[FactoryAck] notice storage unconfirmed token=%s", token[:6])
            try:
                self._reply(event, "通知儲存暫時無法確認，請先查看群組是否已有確認卡。\n"
                                  "Penyimpanan belum terkonfirmasi; periksa apakah kartu sudah ada di grup.",
                            retry_suffix=":ack-storage-error")
            except Exception:
                # A failed status reply must not hide the StoreError needed by
                # the webhook journal to retain and retry the original command.
                self.app.logger.warning("[FactoryAck] storage error feedback unavailable")
            raise
        except ValueError as exc:
            self._reply(event, str(exc), retry_suffix=":ack-input-error")
        return True

    def _translate_notice(self, group, uid, content):
        """Use the existing translation pipeline with isolated thread context."""
        local = self.h.get("_tl")
        previous = dict(local.__dict__) if local is not None else None
        try:
            labels = [item["label"] for item in (self.payload_metadata() or {}).get("mentions", [])]
            # Leading native recipients are immutable data, not model work.
            # Preserve the exact header outside translation, including spaces,
            # mixed scripts and duplicate display names. Never parse this list
            # from guessed @name text or manufacture user IDs.
            offset = 0
            while offset < len(content):
                begin = offset + len(content[offset:]) - len(content[offset:].lstrip())
                label = next((label for label in sorted(labels, key=len, reverse=True)
                              if content.startswith(label, begin)), None)
                if not label:
                    break
                offset = begin + len(label)
            header, body = content[:offset].strip(), content[offset:].strip()
            literal_prefix = ""
            if header and body.startswith(("@", "＠")) and not any(body.startswith(label) for label in labels):
                # In /確認 @selected-users @測試新指令, the final @ is plain
                # punctuation. The text-only name parser must not hide the
                # announcement heading from the translator.
                literal_prefix, body = body[0], body[1:]
            if not body:
                raise line_ack_reminders.NoticeInputError("請在 @ 點名後加入通知內容。\nTambahkan isi pemberitahuan setelah mention.")
            if local is not None:
                local.__dict__.clear()
                local.group_id, local.user_id = group, uid
                local.from_image_ocr, local.line_mentions = False, labels
                if callable(self.h.get("get_group_tone")):
                    local.tone, local.tone_custom = self.h["get_group_tone"](group)
            probe = body
            for label in sorted(labels, key=len, reverse=True):
                probe = probe.replace(label, " ")
            src = self.h.get("detect_language", lambda _: "zh")(probe)
            configured = self.h.get("get_group_target_langs", lambda _: ["id"])(group)
            targets = [lang for lang in configured if lang != src]
            if src != "zh" and "zh" not in targets:
                targets.insert(0, "zh")
            if not targets:
                return src, ""
            if callable(self.h.get("translate_multi")):
                result = self.h["translate_multi"](body, src, targets)
            else:
                result = [(target, self.h["translate"](body, src, target)) for target in targets]
            valid = {lang: value for lang, value in result if value}
            if not valid:
                raise line_ack_reminders.NoticeTranslationError("翻譯服務未回傳內容，本次嘗試已結束。")
            return src, "\n\n".join("[" + target + "] " + (header + "\n" if header else "") +
                                    literal_prefix + valid[target] for target in targets if target in valid)
        finally:
            if local is not None:
                local.__dict__.clear()
                local.__dict__.update(previous)

    def member_presence(self, group, uid, *, left, timestamp=None):
        if _USER.fullmatch(str(uid or "")):
            if not left:
                self.remember_members(group, {uid: self._member_name(group, uid)})
            def change(row):
                row = row or {}
                if left:
                    row[uid] = timestamp or time.time()
                else:
                    row.pop(uid, None)
                return row
            self.store.update("members-left:" + group, change, 30 * 86400)

    def postback(self, event, params):
        action = params.get("action", "")
        if not action.startswith("factory_"):
            return False
        if action == "factory_help":
            return True  # Retired buttons: no read, write, recovery or feedback.
        quiet = action in NOTICE_CONTROL_ACTIONS
        marker = _QUIET_NOTICE_CONTROL.set(quiet)
        try:
            if not quiet:
                self.observe_members(event)
            return self._postback(event, params)
        except StoreError:
            self.app.logger.exception("[FactoryReceipt] action=%s storage operation unconfirmed", action)
            if quiet:
                raise  # Retain webhook recovery without a group error message.
            try:
                self._reply(event, "⚠️ 尚未確認儲存成功，請稍後重按；請勿視為已完成確認。\n"
                                  "Penyimpanan belum terkonfirmasi. Coba tekan lagi nanti.", retry_suffix=":storage-error")
            except Exception:
                self.app.logger.warning("[FactoryReceipt] error feedback delivery unavailable")
            raise  # Keep webhook redelivery possible; never acknowledge a lost write.
        finally:
            _QUIET_NOTICE_CONTROL.reset(marker)

    def _postback(self, event, params):
        action = params.get("action", "")
        group, uid = source_ids(event)
        token = params.get("token", "")
        if action in NOTICE_CONTROL_ACTIONS:
            return self._receipt_postback(event, action, token, group, uid)
        context = self.get_context(token, group) if token else None
        if action != "factory_open" and not context:
            self._reply(event, "原文已更新、收回或操作已過期，請使用最新翻譯。\nGunakan terjemahan terbaru; teks telah berubah atau tautan kedaluwarsa.")
            return True
        if action in {"factory_open", "factory_share"}:
            if action == "factory_share" and not self.options(group)["sharing"]:
                self._reply(event, "此群組已關閉分享。 / Berbagi dinonaktifkan.")
                return True
            url = self.session_url(group, uid, token if context else "")
            self._reply(event, ("📤 預覽並分享 / Pratinjau dan bagikan\n" if action == "factory_share"
                               else "🏭 工廠工具 / Alat pabrik\n") + url, url=url)
            return True
        raise ValueError("未知的工廠工具操作。")

    def stop_notice(self, group, token, actor, *, admin=False, recipient_only=False, postback=False):
        notice = self.get_notice(token, group)
        if not notice:
            raise ValueError("通知不存在或已過期。")
        def stop(row):
            if not row:
                raise ValueError("通知不存在或已過期。")
            if recipient_only and not self._notice_recipient(row, actor):
                return row
            if postback and not self._notice_manager(row, actor):
                return row
            if not postback and not admin and (not actor or actor != row.get("sender_id")):
                raise PermissionError("只有發起人或管理員可以停止提醒。")
            if row.get("reminder_stopped_at"):
                return row  # Preserve the original actor, time and frozen card.
            now = time.time()
            stopped = dict(row, reminder_stopped_at=now, stopped_by=actor,
                           reminder_state="stopped", wake_at=None,
                           pending_batch=None, lease_id="", next_reminder_at=None)
            if postback and not row.get("translation_pending"):
                # Like an understood tap, a signed stop tap proves that LINE
                # showed the card even if its delivery checkpoint was lost.
                stopped.update(delivery_state="delivered", delivered_at=row.get("delivered_at") or now)
            line_ack_stopped.prepare(stopped, now)
            return stopped
        row = self.store.update("notice:" + group + ":" + token, stop,
                                max(1, int(notice["expires_at"] - time.time())))
        # Only committed stops can announce success. The due index already
        # owns retries, including admin requests that have no webhook to replay.
        if (row and (not postback or self._notice_manager(row, actor))
                and (not recipient_only or self._notice_recipient(row, actor))):
            try:
                line_ack_stopped.send_pending(self, row)
            except StoreError:
                self.app.logger.warning("[FactoryStop] stopped; notification checkpoint pending token=%s", token[:6])
        return row

    @staticmethod
    def _notice_recipient(row, uid, departed=None):
        sender = row.get("sender_id") or (row.get("factory_event") or {}).get("user_id") or row.get("user_id")
        return bool(_USER.fullmatch(str(uid or "")) and uid != sender
                    and uid in line_ack_reminders.tracked_members(row) and uid not in (departed or {}))

    def _notice_manager(self, row, uid):
        owner = row.get("sender_id") or (row.get("factory_event") or {}).get("user_id") or row.get("user_id")
        return owner_or_admin(self.h, uid, owner)

    def _notice_management_postback(self, event, action, notice, group, uid):
        # Managing a notice is independent of its respondent list. The sender
        # and bot admins may manage it even when they were never mentioned.
        if not notice or not self._notice_manager(notice, uid):
            return True
        token = notice["token"]
        if action == "factory_stop":
            try:
                self.stop_notice(group, token, uid, postback=True)
            except ValueError:
                pass  # An expired/cancelled card must not produce group noise.
            return True
        departed = self.store.get("members-left:" + group) or {}
        name = self._member_name(group, uid)
        def record_view(row):
            if not row or not self._notice_manager(row, uid):
                return row
            row.setdefault("status_views", {}).setdefault(uid, {"at": time.time(), "name": name})
            return line_ack_reminders.finish_if_no_pending(row, departed, now=time.time())
        notice = self.store.update("notice:" + group + ":" + token, record_view,
                                   max(1, int(float(notice["created_at"]) + NOTICE_TTL - time.time())))
        if not notice or not self._notice_manager(notice, uid):
            return True
        # Only an authorized, explicitly requested status may reply. Return a
        # compact snapshot, without re-posting the notice or native @ tags.
        notice = self._finish_answered_notice(notice, departed)
        view = self._receipt_view(notice, departed)
        text = self._receipt_text(notice, "📋 回覆狀態 / Status jawaban", include_content=False, view=view)
        card = line_message_ui.receipt_message(view, notice, assets=line_card_design.asset_base())
        marker = _QUIET_NOTICE_CONTROL.set(False)
        try:
            self._reply(event, text, card=card if line_card_design.fits(card["contents"]) else None)
        finally:
            _QUIET_NOTICE_CONTROL.reset(marker)
        return True

    def _receipt_postback(self, event, action, token, group, uid):
        if action == "factory_help" or not _USER.fullmatch(str(uid or "")):
            return True
        notice_key = "notice:" + group + ":" + token
        notice = self.get_notice(token, group)
        if action in NOTICE_MANAGEMENT_ACTIONS:
            return self._notice_management_postback(event, action, notice, group, uid)
        responding = action == "factory_ack"
        # Check the frozen audience before any member/profile write or repair.
        # Legacy all-group notices also exclude the author and unlisted users.
        if notice and not self._notice_recipient(notice, uid):
            return True
        state = "understood"
        timestamp = int(field(event, "timestamp", 0) or 0) if responding else 0

        def unchanged_response(row):
            previous = row.get("responses", {}).get(uid)
            # An old needs_help timestamp must never veto an actual ack,
            # including an acknowledgement delivered out of timestamp order.
            return isinstance(previous, dict) and previous.get("status") == state

        # Repeated taps keep the original response time/name, with no profile
        # lookup or group reply. Only existing unfinished notifications resume.
        if responding and notice and _USER.fullmatch(str(uid or "")) and unchanged_response(notice):
            if action == "factory_ack":
                self._send_ack_notifications(notice, uid)
            return True
        # A valid stored button context can repair an absent initial notice,
        # e.g. from an interrupted earlier write. Do not recreate an expired or
        # superseded notice that is already present in the store.
        if responding and not notice and not self.store.get(notice_key):
            context = self.get_context(token, group)
            if context and self._wants_notice(group, context):
                context = dict(context, expected=context.get("expected", self.known_members(group)))
                if not self._notice_recipient(context, uid) or context.get("translation_pending"):
                    return True
                if self.ack_options(group)["acknowledgements"] == "off":
                    return True
                self.save_context(token, context, receipt_at=time.time())
                notice = self.get_notice(token, group)
        if not notice or not self._notice_recipient(notice, uid) or notice.get("translation_pending"):
            return True
        try:
            departed = self.store.get("members-left:" + group) or {}
        except StoreError:
            departed = {}  # An optional roster read must not lose a signed ack.
        if not self._notice_recipient(notice, uid, departed):
            return True
        if self.ack_options(group)["acknowledgements"] == "off" and responding:
            return True
        if responding:
            name = (self.h.get("group_user_names", {}).get(group, {}).get(uid)
                    or line_ack_reminders.tracked_members(notice).get(uid)
                    or "未取得姓名 / Nama belum tersedia")
            operation_id = secrets.token_hex(16)
            def record_reply(row):
                if not row or not self._notice_recipient(row, uid, departed):
                    return row
                # Recheck inside CAS: concurrent taps can both read no response
                # above, but only one response should be committed.
                if unchanged_response(row):
                    return line_ack_reminders.finish_if_no_pending(row, departed, now=time.time())
                responses = row.setdefault("responses", {})
                recorded_at = time.time()
                if (row.get("delivery_state") != "delivered" and row.get("notice_command")
                        and row.get("reminder_state") in {"waiting_delivery", "retrying"}
                        and not row.get("reminder_stopped_at")):
                    # A signed tap confirms an uncertain initial delivery (or
                    # repairs a lost notice). Retire its initial-send lease and
                    # wait the configured interval instead of broadcasting now.
                    due = recorded_at + row["reminder_minutes"] * 60 if row.get("reminder_minutes") else None
                    row.update(delivered_at=recorded_at, reminder_due_at=due, next_reminder_at=due,
                               wake_at=due, reminder_state="pending" if due is not None else "off",
                               pending_batch=None, lease_id="", attempts=0, last_error="")
                row["delivery_state"] = "delivered"  # The signed button proves receipt.
                responses[uid] = {"status": state, "name": str(name), "at": recorded_at,
                                  "event_timestamp": timestamp, "recording_id": operation_id}
                if state == "understood":
                    line_ack_receipts.prepare(row, uid, recorded_at)
                    line_ack_completion.prepare(row, recorded_at)
                return line_ack_reminders.finish_if_no_pending(row, departed, now=time.time())
            remaining = max(1, int(float(notice["created_at"]) + NOTICE_TTL - time.time()))
            notice = self.store.update(notice_key, record_reply, remaining)
            if not notice or notice.get("responses", {}).get(uid, {}).get("recording_id") != operation_id:
                return True
            self.app.logger.info("[FactoryReceipt] recorded group=%s action=%s responders=%d", group, action, len(notice["responses"]))
            if action == "factory_ack":
                self._send_ack_notifications(notice, uid)
            self._finish_answered_notice(notice, departed)
            # Each ack has a private receipt; only the final ack also creates
            # one durable group completion card, outside the group reply path.
        return True

    def _send_ack_notifications(self, notice, uid):
        # A failed private receipt must not suppress a group completion (or
        # vice versa). Preserve either failure for signed-webhook recovery.
        errors = []
        for send in (line_ack_completion.send_pending, line_ack_receipts.send_pending):
            try:
                send(self, notice, uid)
            except StoreError as exc:
                errors.append(exc)
        if errors:
            raise errors[0]

    def _finish_answered_notice(self, notice, departed):
        # Reconcile older queued notices when someone views their status. Use
        # the latest stored responses inside CAS, not the UI's snapshot.
        notice = self.reminders.reconcile_legacy_notice(notice, departed)
        finished = line_ack_reminders.finish_if_no_pending(notice, departed, now=time.time())
        if finished == notice:
            return notice
        key = "notice:" + notice["group_id"] + ":" + notice["token"]
        return self.store.update(key, lambda row: line_ack_reminders.finish_if_no_pending(
            row, departed, now=time.time())) or notice

    def _receipt_view(self, notice, departed=None):
        """Who answered and who is missing, once, for the card and the text."""
        responses = line_ack_reminders.tracked_responses(notice)
        if departed is None:
            try:
                departed = self.store.get("members-left:" + notice["group_id"]) or {}
            except StoreError:
                # The receipt is durable; optional roster information must not
                # make a status query report that acknowledgement was lost.
                departed = {}
        # A scheduler-supplied roster keeps rendering inside CAS free of I/O.
        members = line_ack_reminders.tracked_members(notice)
        pending = [members[uid] for uid in line_ack_reminders.pending_ids(notice, departed)]
        sender_id = notice.get("sender_id") or (notice.get("factory_event") or {}).get("user_id", "")
        selected = notice.get("recipient_scope") == "mentioned"
        notes = []
        unknown = line_ack_reminders.unknown_member_count(notice, departed)
        if unknown is None:
            notes.append(("info", "名單完整性尚未確認；目前只列出已辨識成員，尚無法確認全群是否都已列入。\n"
                         "Kelengkapan daftar belum terkonfirmasi; hanya anggota yang sudah dikenal yang ditampilkan."))
        elif unknown > 0:
            notes.append(("warn", "名單不完整；另有 " + str(unknown) + " 人尚未取得身分，未列於上方名單。\n"
                         "Daftar belum lengkap; identitas " + str(unknown) + " anggota belum tersedia dan belum tercantum di atas."))
        if not pending:
            notes.append(("ok", "指定成員未回覆為 0。\nSemua anggota yang ditunjuk sudah menjawab atau keluar dari grup."
                          if selected else "已知成員未回覆為 0。\nTidak ada anggota yang diketahui belum menjawab."))
        if not pending and notice.get("reminder_state") == "no_pending":
            notes.append(("ok", "此通知已自動停止提醒。\nPengingat untuk pemberitahuan ini dihentikan otomatis."))
        if notice.get("reminder_stopped_at"):
            notes.append(("stop", "此通知已停止提醒。 / Pengingat dihentikan."))
        return {"understood": [x["name"] for x in responses.values() if x["status"] == "understood"],
                "pending": pending, "selected": selected, "notes": notes,
                "sender": notice.get("sender_name") or self._member_name(notice["group_id"], sender_id)}

    def _receipt_text(self, notice, heading, *, departed=None, include_content=True, view=None):
        view = view or self._receipt_view(notice, departed)
        understood, pending = view["understood"], view["pending"]
        text = (heading + "\n通知 / Pesan #" + notice["token"][:6] + "\n發起人 / Pengirim: " + view["sender"] +
                (("\n" + self._short(notice.get("original"), 160) +
                  "\n" + self._short(notice.get("translated"), 220)) if include_content else "") +
                "\n\n✅ 了解/Paham (" + str(len(understood)) + "): " + self._short("、".join(understood) or "—", 300) +
                ("\n⏳ 指定成員未回覆/Belum menjawab (" if view["selected"] else "\n⏳ 已知成員未回覆/Belum menjawab (") +
                str(len(pending)) + "): " + self._short("、".join(pending) or "—", 300))
        marks = {"info": "ℹ️ ", "warn": "⚠️ ", "ok": "✅ ", "stop": "🛑 "}
        return self._short("\n".join([text] + [marks[tone] + line for tone, line in view["notes"]]), 1900)

    def station_catalog(self, group):
        result = {}

        def add(code, zh, idn, context=""):
            code = str(code)
            if _CODE.fullmatch(code):
                result[code.casefold()] = {"code": code, "name_zh": zh, "name_id": idn,
                                          "context": context[:1200], "sop_zh": "", "sop_id": "", "form_id": ""}

        # Legacy custom glossaries may contain codes; the production equipment
        # and station assets are separate from the phrase glossary.
        try:
            glossary = json.loads(self.h.get("_GLOSSARY_JSON", "{}"))
            for code, item in glossary.items():
                if re.fullmatch(r"[A-Z]{1,4}\d{1,3}", code) and isinstance(item, dict):
                    add(code, code, str(item.get("idn") or code), str(item.get("note_zh") or ""))
        except (TypeError, ValueError):
            pass

        stations = {}
        for name, item in self.h.get("STATION_NAMES", {}).items():
            number = item.get("no")
            context = (f"站別 {number}。" if number is not None else "") + f"所屬部門：{item.get('dept', '')}。"
            add(name, name, str(item.get("id") or name), context)
            if number is not None:
                stations.setdefault(str(number), []).append(f"{name}／{item.get('id', '')}（{item.get('dept', '')}）")

        for code, item in self.h.get("STATION_CODES", {}).items():
            number = item.get("station")
            context = f"設備代碼 {code}。" + (f"站別 {number}。" if number is not None else "")
            add(code, str(item.get("zh") or code), str(item.get("id") or code), context)
            if number is not None and str(number) not in stations:
                stations[str(number)] = []
            # The original asset explicitly documents these reused identifiers.
            # A bare code cannot determine the process; a group override can.
            if code in {"I5", "I15"}:
                add(code, f"{code} 機台（需確認製程）", f"Mesin {code} (konfirmasi proses)",
                    f"{code} 在既有資料同時用於拋光（452）與研磨（453）。單看代碼不能判定製程，"
                    "需依原文或群組確認；不得自行把研磨換成拋光，也不得把拋光換成研磨。")

        for number, names in stations.items():
            # Some numbers cover several operations (e.g. 490). Preserve the
            # alternatives rather than silently choosing the first dictionary row.
            if not names:
                names = [f"{code}／{item.get('zh', '')}／{item.get('id', '')}"
                         for code, item in self.h.get("STATION_CODES", {}).items()
                         if str(item.get("station")) == number]
            add(number, f"{number} 站", f"Stasiun {number}",
                f"站別 {number}。既有對照：" + "；".join(names) + "。同號若有多個製程，依原文或群組確認。")

        add("PMI", "PMI 鋼種檢驗", "Pemeriksaan PMI",
            "PMI 是檢驗鋼種的行為流程，不是列印標籤或檢查儀器本身。")
        for item in sorted(self.settings().get("stations", []), key=lambda row: bool(row.get("group_id"))):
            if item.get("group_id", "") in {"", group}:
                result[item["code"].casefold()] = {k: v for k, v in item.items() if k != "group_id"}
        return sorted(result.values(), key=lambda x: x["code"])

    def resolve_station(self, value, group):
        raw = str(value or "").strip()
        if raw.startswith("line-factory:"):
            raw = raw[len("line-factory:"):]
        # QR values are identifiers, never URLs to fetch or executable commands.
        if not _CODE.fullmatch(raw):
            raise ValueError("請掃描此機器人產生的站別 QR Code，或輸入設備代碼。")
        for station in self.station_catalog(group):
            if station["code"].casefold() == raw.casefold():
                return station
        raise ValueError("找不到設備／站別，請由管理員建立對照。")

    def readiness(self):
        from linebot.v3 import webhooks
        from linebot.v3 import messaging
        try:
            self.store.get("health")
            storage = self.store.kind
            path = self.store.path or ""
            persistent = storage == "upstash" or path.startswith(("/var/data/", "/data/"))
            store_error = "" if persistent else "目前使用本機資料庫；請確認資料庫路徑位於持久磁碟。"
        except Exception:
            storage, persistent, store_error = "unavailable", False, "工廠工具儲存無法連線。"
        return {"build": BUILD_ID, "liff_configured": bool(self.h.get("LIFF_ID")), "storage": storage,
                "persistent": persistent, "storage_message": store_error,
                "ack_worker_enabled": os.environ.get("FACTORY_ACK_WORKER_ENABLED", os.environ.get("REMINDERS_WORKER_ENABLED", "1")) != "0",
                "ack_last_check_at": self.reminder_worker.last_check_at,
                "ack_worker_error": self.reminder_worker.last_error,
                "edit_event_supported": hasattr(webhooks, "MessageEditedEvent"),
                "native_mentions_supported": hasattr(messaging, "TextMessageV2"),
                "form_identity_configured": bool(os.environ.get("LINE_LOGIN_CHANNEL_ID", "").strip()),
                "scan_share_console_status": "needs_client_check",
                "provider": self.h["ai_provider"].get_provider_diagnostics()}

    def update_settings(self, data):
        if not isinstance(data, dict):
            raise ValueError("設定格式不正確。")
        previous = copy.deepcopy(self.settings())
        if data.get("expected_version") != self.settings_version():
            raise ValueError("設定已變更，請重新整理後再修改，避免覆蓋其他管理員的更新。")
        result = copy.deepcopy(previous)
        group = data.get("group_id", "")
        ack_before = None
        ack_update = None
        if "options" in data:
            groups = self.h["_reminder_catalog"]()
            if group not in groups:
                raise ValueError("請選擇已加入的群組。")
            supplied = data["options"]
            if isinstance(supplied, dict) and set(supplied) & {"sharing", "station_tools", "acknowledgements"}:
                raise ValueError("公告按鈕、分享與工具入口請統一到「快捷鍵」設定。")
            if not isinstance(supplied, dict) or set(supplied) - set(DEFAULTS):
                raise ValueError("功能設定包含未知欄位。")
            touches_ack = bool(set(supplied) & {"ack_reminder_enabled", "ack_reminder_minutes", "ack_reminder_repeat"})
            ack_before = self.store.get("ack-settings") if touches_ack else None
            options = {**self.options(group), **(ack_before or {}).get("groups", {}).get(group, {}), **supplied}
            if options["translation_mode"] not in {"all", "mentioned"} or options["acknowledgements"] not in {"off", "command"}:
                raise ValueError("翻譯模式或確認模式不正確。")
            for key in ("edit_translation", "native_mentions", "sharing", "station_tools", "ack_reminder_enabled", "ack_reminder_repeat"):
                if type(options[key]) is not bool:
                    raise ValueError("開關值必須是布林值。")
            if type(options["ack_reminder_minutes"]) is not int or not 1 <= options["ack_reminder_minutes"] <= 10079:
                raise ValueError("未回覆提醒時間須為 1～10079 分鐘的整數。")
            if touches_ack:
                if data.get("expected_ack_version") != self.ack_settings_version(ack_before):
                    raise ValueError("提醒設定已變更，請重新整理後再儲存。")
                ack_update = copy.deepcopy(ack_before or {"groups": {}})
                ack_update.setdefault("groups", {})[group] = {
                    key: options[key] for key in ("ack_reminder_enabled", "ack_reminder_minutes", "ack_reminder_repeat")}
            result.setdefault("groups", {})[group] = options
        if "stations" in data:
            items = data["stations"]
            if not isinstance(items, list) or len(items) > 500:
                raise ValueError("設備清單最多 500 筆。")
            clean, seen = [], set()
            known_groups = self.h["_reminder_catalog"]()
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("設備資料格式不正確。")
                row = {key: str(item.get(key) or "").strip() for key in
                       ("code", "group_id", "name_zh", "name_id", "context", "sop_zh", "sop_id", "form_id")}
                if not _CODE.fullmatch(row["code"]) or not row["name_zh"] or not row["name_id"]:
                    raise ValueError("設備需填代碼與中文、印尼文名稱。")
                if row["group_id"] and row["group_id"] not in known_groups:
                    raise ValueError("設備指定的群組不存在。")
                if row["form_id"]:
                    form = self.h.get("forms_data", {}).get(row["form_id"])
                    if not form or form.get("status") != "active":
                        raise ValueError("設備連結的表單不存在或已關閉。")
                    targets = form.get("target_groups") or []
                    if targets and (not row["group_id"] or row["group_id"] not in targets):
                        raise ValueError("表單的開放群組與設備所屬群組不符。")
                identity = (row["group_id"], row["code"].casefold())
                if identity in seen:
                    raise ValueError("同一群組的設備代碼不能重複。")
                if any(len(row[k]) > limit for k, limit in (("name_zh", 100), ("name_id", 200), ("context", 1200),
                                                            ("sop_zh", 5000), ("sop_id", 5000), ("form_id", 80))):
                    raise ValueError("設備名稱或作業說明過長。")
                seen.add(identity)
                clean.append(row)
            result["stations"] = clean
        self.h["factory_line_settings"] = result
        if not self.h["save_settings"](force=True):
            self.h["factory_line_settings"] = previous
            raise StoreError("設定未確認持久儲存，已保留原設定。")
        if ack_update is not None and not self.store.compare_swap("ack-settings", ack_before, ack_update, 10 * 365 * 86400):
            raise ValueError("其他管理員已更新提醒設定，請重新整理確認後再儲存。")
        return result

    def settings_version(self):
        return hashlib.sha256(encode(self.settings()).encode()).hexdigest()[:24]

    def insight(self, menu, start, end, mode="summary"):
        if not re.fullmatch(r"richmenu-[0-9a-f]{32}", menu):
            raise ValueError("圖文選單 ID 不正確。")
        if mode not in {"summary", "daily"}:
            raise ValueError("統計模式不正確。")
        try:
            first, last = (datetime.strptime(value, "%Y%m%d").date() for value in (start, end))
        except (TypeError, ValueError) as exc:
            raise ValueError("請輸入統計起訖日期。") from exc
        today = datetime.now(timezone(timedelta(hours=9))).date()
        if first < today - timedelta(days=1096) or last < first or last > today or (last - first).days > (99 if mode == "daily" else 396):
            raise ValueError("日期超出 LINE 統計範圍：每日最多 100 天、彙總最多 397 天。")
        key = (menu, start, end, mode)
        with self._lock:
            cached = self._insight_cache.get(key)
            if cached and cached[0] > time.time():
                return {**cached[1], "cached": True}
            # Official endpoints are limited to 60 calls/hour, per endpoint.
            count_key = "insight-rate:" + mode
            def consume(previous):
                now = time.time()
                calls = [stamp for stamp in (previous or {}).get("calls", []) if stamp > now - 3600]
                if len(calls) >= 55:
                    raise ValueError("本小時查詢次數已接近 LINE 上限，請稍後再查。")
                return {"calls": calls + [now]}
            self.store.update(count_key, consume, 7200)
            query = urllib.parse.urlencode({"from": start, "to": end})
            url = "https://api.line.me/v2/bot/insight/richmenu/" + menu + "/" + mode + "?" + query
            req = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "")})
            try:
                with urllib.request.urlopen(req, timeout=12) as response:
                    data = json.loads(response.read(2_000_000))
            except urllib.error.HTTPError as exc:
                messages = {401: "LINE 權杖無效。", 403: "此帳號無權查詢選單統計。", 404: "找不到這個圖文選單。", 429: "LINE 查詢次數已達上限。"}
                raise ValueError(messages.get(exc.code, "LINE 暫時無法提供統計資料。")) from exc
            result = {"data": data, "timezone": "Asia/Tokyo", "cached": False,
                      "privacy_limited": not any(key in data for key in ("impression", "clicks")),
                      "note": "LINE 以 UTC+9 統計，通常次日完成；不足 20 位點擊使用者時可能不提供數據。"}
            if len(self._insight_cache) > 100:
                self._insight_cache.clear()
            self._insight_cache[key] = (time.time() + 600, result)
            return result

    def register_routes(self):
        def protected(member=False):
            from functools import wraps
            def decorate(fn):
                @wraps(fn)
                def run(*args, **kwargs):
                    try:
                        if request.content_length and request.content_length > 2_000_000:
                            return jsonify(ok=False, message="資料過大。"), 413
                        if member:
                            actor = self.member_session()
                        else:
                            if not self.h["check_manager_access"]("factory"):
                                raise PermissionError("請先以有工廠工具權限的管理員登入。")
                            actor = None
                        return fn(actor, *args, **kwargs)
                    except PermissionError as exc:
                        return jsonify(ok=False, message=str(exc)), 403
                    except ValueError as exc:
                        return jsonify(ok=False, message=str(exc)), 400
                    except SupersededMessage:
                        return jsonify(ok=False, message="原文已更新或收回，請使用最新翻譯。"), 409
                    except Exception:
                        self.app.logger.exception("[FactoryTools] request failed")
                        return jsonify(ok=False, message="操作未確認成功，請重新整理後再試。 / Muat ulang lalu coba lagi."), 503
                return run
            return decorate

        @self.app.route("/api/admin/factory", methods=["GET", "PUT"])
        @protected()
        def factory_admin(_):
            if request.method == "PUT":
                with self.h["_state_lock"]:
                    self.update_settings(request.get_json(silent=True))
            groups = self.h["_reminder_catalog"]()
            ack_settings = self.store.get("ack-settings")
            return jsonify(ok=True, settings=self.settings(), defaults=DEFAULTS,
                           settings_version=self.settings_version(),
                           ack_settings=ack_settings or {}, ack_settings_version=self.ack_settings_version(ack_settings),
                           forms=[{"id": fid, "title": f.get("title_zh", fid)} for fid, f in self.h.get("forms_data", {}).items() if f.get("status") == "active"],
                           groups=[{"id": gid, "name": data["name"]} for gid, data in groups.items()],
                           readiness=self.readiness())

        @self.app.route("/api/admin/factory/stations")
        @protected()
        def factory_stations(_):
            group = request.args.get("group_id", "")
            return jsonify(ok=True, stations=self.station_catalog(group))

        @self.app.route("/api/admin/factory/members")
        @protected()
        def factory_members(_):
            group = request.args.get("group_id", "")
            if group not in self.h["_reminder_catalog"]():
                raise ValueError("請選擇群組。")
            departed = self.store.get("members-left:" + group) or {}
            members = self.known_members(group)
            return jsonify(ok=True, group_id=group, members=[{"id": uid, "name": name}
                           for uid, name in members.items() if uid not in departed])

        @self.app.route("/api/admin/factory/receipts/stop", methods=["POST"])
        @protected()
        def factory_stop_reminder(_):
            data = request.get_json(silent=True) or {}
            group = data.get("group_id", "")
            if group not in self.h["_reminder_catalog"]():
                raise ValueError("請選擇群組。")
            row = self.stop_notice(group, data.get("token", ""),
                                   request.headers.get("X-Manager-Id", "admin"), admin=True)
            return jsonify(ok=True, reminder_state=row["reminder_state"], token=row["token"])

        @self.app.route("/api/admin/factory/qr")
        @protected()
        def factory_qr(_):
            from io import BytesIO
            import qrcode
            station = self.resolve_station(request.args.get("code"), request.args.get("group_id", ""))
            output = BytesIO()
            qrcode.make("line-factory:" + station["code"]).save(output, format="PNG")
            response = self.app.response_class(output.getvalue(), mimetype="image/png")
            response.headers["Cache-Control"] = "no-store"
            return response

        @self.app.route("/api/admin/factory/receipts")
        @protected()
        def factory_receipts(_):
            group = request.args.get("group_id", "")
            catalog = self.h["_reminder_catalog"]()
            if group not in catalog:
                raise ValueError("請選擇群組。")
            rows = self.store.recent("notice:" + group, 100)
            departed = self.store.get("members-left:" + group) or {}
            for index, row in enumerate(rows):
                row = self._finish_answered_notice(row, departed)
                rows[index] = row
                row["expired"] = float(row.get("created_at", 0)) + NOTICE_TTL <= time.time()
                row["current"] = not row["expired"] and self.current(row.get("factory_event"))
                row["pending_ids"] = line_ack_reminders.pending_ids(row, departed)
                row["unknown_member_count"] = line_ack_reminders.unknown_member_count(row, departed)
                row["expected"] = line_ack_reminders.tracked_members(row)
                row["responses"] = line_ack_reminders.tracked_responses(row)
                row["status_views"] = {uid: view for uid, view in row.get("status_views", {}).items()
                                       if self._notice_manager(row, uid)}
                for private in ("initial_messages", "pending_batch", "lease_id"):
                    row.pop(private, None)
            return jsonify(ok=True, notices=rows, group_id=group, group_name=catalog[group]["name"],
                           checked_at=time.time(), build_id=BUILD_ID)

        @self.app.route("/api/admin/factory/insight")
        @protected()
        def factory_insight(_):
            return jsonify(ok=True, **self.insight(request.args.get("menu_id", ""), request.args.get("from", ""),
                                                   request.args.get("to", ""), request.args.get("mode", "summary")))

        @self.app.route("/api/factory/session")
        @protected(member=True)
        def factory_session(actor):
            group = actor["group_id"]
            context = self.get_context(actor.get("context", ""), group) if actor.get("context") else None
            if actor.get("context") and not context:
                raise ValueError("原文已更新、收回或操作已過期，請回 LINE 開啟最新翻譯。")
            return jsonify(ok=True, liff_id=self.h.get("LIFF_ID", ""), options=self.options(group),
                           group_name=self.h.get("group_tracking", {}).get(group, {}).get("name", "工廠 / Pabrik"),
                           stations=self.station_catalog(group), context=context)

        @self.app.route("/api/factory/station", methods=["POST"])
        @protected(member=True)
        def factory_station(actor):
            if not self.options(actor["group_id"])["station_tools"]:
                raise PermissionError("此群組已關閉站別工具。")
            data = request.get_json(silent=True) or {}
            return jsonify(ok=True, station=self.resolve_station(data.get("value"), actor["group_id"]))

        @self.app.route("/api/factory/translate", methods=["POST"])
        @protected(member=True)
        def factory_translate(actor):
            group, uid = actor["group_id"], actor["user_id"]
            if not self.options(group)["station_tools"]:
                raise PermissionError("此群組已關閉站別工具。")
            data = request.get_json(silent=True) or {}
            text = str(data.get("text") or "").strip()
            if not text or len(text) > 5000:
                raise ValueError("請輸入 1～5000 字的翻譯內容。")
            station = self.resolve_station(data.get("station"), group)
            src, tgt = data.get("src", "zh"), data.get("tgt", "id")
            if src not in self.h["VALID_TARGETS"] or tgt not in self.h["VALID_TARGETS"] or src == tgt:
                raise ValueError("請選擇不同的有效來源與目標語言。")
            fingerprint = self.h["_translation_cache_asset_fingerprint"]()
            digest = hashlib.sha256(encode([group, uid, station, text, src, tgt, fingerprint]).encode()).hexdigest()
            key = "station-result:" + digest
            # Serialize identical work locally, then cache it across restarts.
            with self.h["serialize_request"](("factory-station", digest)):
                cached = self.store.get(key)
                if cached:
                    return jsonify(ok=True, **cached, cached=True)
                def consume(previous):
                    now = time.time()
                    calls = [stamp for stamp in (previous or {}).get("calls", []) if stamp > now - 60]
                    if len(calls) >= 20:
                        raise ValueError("操作頻繁，請稍後再試。 / Terlalu banyak permintaan; coba sebentar lagi.")
                    return {"calls": calls + [now]}
                self.store.update("station-rate:" + uid, consume, 120)
                marker = _STATION.set(station)
                try:
                    with self.h["_translation_job_scope"]():
                        self.h["_tl"].group_id, self.h["_tl"].user_id = group, uid
                        result = self.h["translate"](text, src, tgt)
                finally:
                    _STATION.reset(marker)
                if not result:
                    return jsonify(ok=False, message="未取得完整翻譯，請稍後重試。 / Terjemahan belum tersedia."), 503
                response = {"original": text, "translated": result, "src": src, "tgt": tgt}
                self.store.put(key, response, 600)
                return jsonify(ok=True, **response, cached=False)

        @self.app.route("/api/factory/share")
        @protected(member=True)
        def factory_share(actor):
            if not self.options(actor["group_id"])["sharing"]:
                raise PermissionError("此群組已關閉分享。")
            context = self.get_context(actor.get("context", ""), actor["group_id"])
            if not context:
                raise ValueError("原文已更新或收回，無法分享舊版。")
            text = str(context["original"]) + "\n\n" + str(context["translated"])
            chunks = delivery.split_text(text)
            if len(chunks) > 5:
                return jsonify(ok=True, messages=[], copy_text=text, too_long=True)
            return jsonify(ok=True, messages=[{"type": "text", "text": chunk} for chunk in chunks],
                           copy_text=text, too_long=False)


def install(app, host, store=None):
    hub = FactoryHub(app, host, store)
    hub.register_routes()
    app.extensions["line_factory"] = hub
    app.before_request(hub.reminder_worker.start)
    # Explicit registration: edited text has its own event class and identity.
    try:
        from linebot.v3.webhooks import MessageEditedEvent
        host["handler"].add(MessageEditedEvent)(host["handle_message"])
    except ImportError:
        app.logger.error("[FactoryTools] SDK lacks MessageEditedEvent; install line-bot-sdk>=3.25.0")
    return hub


def factory_page(app, liff_id):
    response = app.make_response(render_template("line_factory.html", liff_id=liff_id))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def entry_page(app, liff_id):
    response = app.make_response(render_template("liff_entry.html", liff_id=liff_id))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

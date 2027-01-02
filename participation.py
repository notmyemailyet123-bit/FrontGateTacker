import os
import hashlib
import logging
from datetime import datetime, date, timedelta
import pytz
import asyncio
from functools import wraps
from typing import Optional, Dict, Any, List, Tuple
from supabase import create_client, Client, ClientOptions
from dotenv import load_dotenv

load_dotenv()

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    ContextTypes,
    CommandHandler,
    MessageHandler,
    filters,
)
from http.server import HTTPServer, BaseHTTPRequestHandler
import threading
import json
import httpx

# -------------------------
# Configuration
# -------------------------
GROUP_ID = -1004495765561
PARTICIPATION_TRACKER_TOPIC_ID = 1488   # "Participation Tracker" thread
GOLDEN_VAULT_TOPIC_ID = 2               # "The Golden Vault" thread (media submissions)
AFTER_HOURS_TOPIC_ID = 8                # "After Hours" thread (chat + check-in)
ADMIN_TELE_ID = 8080823773              # @WiccanWitchoftheWest
TIMEZONE = "America/New_York"
WEEKLY_POST_HOUR = 0
WEEKLY_POST_MINUTE = 0

# Bot token
BOT_TOKEN = os.environ.get("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Please set BOT_TOKEN in environment")

# Secret shared with Telegram on every webhook delivery so forged updates are rejected
WEBHOOK_SECRET = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()

# -------------------------
# Logging
# -------------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# httpx logs every Telegram API call at INFO level, and those URLs contain the
# bot token - keep them out of the Render logs
logging.getLogger("httpx").setLevel(logging.WARNING)

# -------------------------
# Supabase
# -------------------------
SUPABASE_URL = os.environ.get("VITE_SUPABASE_URL") or os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
if not SUPABASE_URL:
    raise RuntimeError("Please set SUPABASE_URL in environment")
if not SUPABASE_SERVICE_KEY:
    raise RuntimeError("Please set SUPABASE_SERVICE_ROLE_KEY in environment")

options = ClientOptions(
    postgrest_client_timeout=30,
    storage_client_timeout=30
)
supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY, options=options)

try:
    test_result = supabase.table("members").select("user_id").limit(1).execute()
    logger.info("Supabase connection test successful.")
except Exception as e:
    logger.error(f"Supabase connection test failed: {e}", exc_info=True)
    raise RuntimeError(f"Failed to connect to Supabase: {e}")

tz = pytz.timezone(TIMEZONE)


# -------------------------
# DB utility functions
# -------------------------
def set_bot_state(key: str, value: str):
    try:
        result = supabase.table("bot_state").select("key").eq("key", key).limit(1).execute()
        if result and result.data:
            supabase.table("bot_state").update({"value": value}).eq("key", key).execute()
        elif not result.data:
            supabase.table("bot_state").insert({"key": key, "value": value}).execute()
    except Exception as e:
        logger.error(f"Error setting bot state: {e}", exc_info=True)


def get_bot_state(key: str) -> Optional[str]:
    try:
        result = supabase.table("bot_state").select("value").eq("key", key).limit(1).execute()
        return result.data[0]["value"] if result and result.data else None
    except Exception as e:
        logger.error(f"Error getting bot state: {e}", exc_info=True)
        return None


def record_chat_participation(user_id: int, year: int, month: int):
    set_bot_state(f"chat_month_{year}_{month}_{user_id}", "true")


def chat_used_last_two_months(user_id: int, now: datetime) -> bool:
    # Chat participation cannot be used in a third consecutive month:
    # blocked when it was used in BOTH of the two previous calendar months
    for back in (1, 2):
        m = now.month - back
        y = now.year
        while m <= 0:
            m += 12
            y -= 1
        if get_bot_state(f"chat_month_{y}_{m}_{user_id}") != "true":
            return False
    return True


def get_tracked_month() -> Tuple[int, int]:
    # Marks still belong to the previous month until the 6:30 AM reset on the 1st
    now = datetime.now(tz)
    if now.day == 1 and (now.hour, now.minute) < (6, 30):
        if now.month == 1:
            return now.year - 1, 12
        return now.year, now.month - 1
    return now.year, now.month


def is_last_week_of_month(now: datetime) -> bool:
    if now.month == 12:
        next_month = date(now.year + 1, 1, 1)
    else:
        next_month = date(now.year, now.month + 1, 1)
    return (next_month - now.date()).days <= 7


def add_member_db(user_id: int, first_name: str, username: Optional[str]) -> bool:
    """Add or update a member. Returns True if the member was newly created."""
    try:
        result = supabase.table("members").select("user_id").eq("user_id", user_id).limit(1).execute()

        is_new = result and not result.data
        if is_new:
            logger.info(f"Adding new member: {user_id} ({first_name} @{username or 'none'})")
            supabase.table("members").insert({
                "user_id": user_id,
                "first_name": first_name or "",
                "username": username or "",
                "added_at": datetime.now(tz).isoformat(),
                "is_admin": False,
                "gifts": 0,
                "note": False,
                "deleted": False,
                "removed_reason": "",
            }).execute()
        elif result and result.data:
            supabase.table("members").update({
                "first_name": first_name or "",
                "username": username or ""
            }).eq("user_id", user_id).execute()

        # Ensure marks row exists
        mark_result = supabase.table("marks").select("user_id").eq("user_id", user_id).limit(1).execute()
        if mark_result and not mark_result.data:
            supabase.table("marks").insert({
                "user_id": user_id,
                "mark": "❌",
                "pending_review": False
            }).execute()
        return is_new
    except Exception as e:
        logger.error(f"Error adding member {user_id}: {e}", exc_info=True)
        return False


def set_mark(user_id: int, mark: str):
    try:
        member = supabase.table("members").select("is_admin").eq("user_id", user_id).limit(1).execute()
        if member and member.data and member.data[0].get("is_admin"):
            return

        mark_result = supabase.table("marks").select("user_id").eq("user_id", user_id).limit(1).execute()
        if mark_result and mark_result.data:
            supabase.table("marks").update({"mark": mark, "pending_review": False}).eq("user_id", user_id).execute()
        elif not mark_result.data:
            supabase.table("marks").insert({"user_id": user_id, "mark": mark, "pending_review": False}).execute()
        # Record when the mark was set so the monthly reset can protect marks earned after the new month began
        set_bot_state(f"mark_ts_{user_id}", datetime.now(tz).isoformat())
    except Exception as e:
        logger.error(f"Error setting mark: {e}", exc_info=True)


def get_mark(user_id: int) -> str:
    try:
        result = supabase.table("marks").select("mark").eq("user_id", user_id).limit(1).execute()
        return result.data[0]["mark"] if result and result.data else "❌"
    except Exception as e:
        logger.error(f"Error getting mark: {e}", exc_info=True)
        return "❌"


def set_pending_review(user_id: int, pending: bool):
    try:
        mark_result = supabase.table("marks").select("mark, user_id").eq("user_id", user_id).limit(1).execute()
        if mark_result and mark_result.data:
            supabase.table("marks").update({"pending_review": pending}).eq("user_id", user_id).execute()
        elif not mark_result.data:
            supabase.table("marks").insert({"user_id": user_id, "mark": "❌", "pending_review": pending}).execute()
    except Exception as e:
        logger.error(f"Error setting pending review: {e}", exc_info=True)


def add_admin(user_id: int):
    try:
        supabase.table("members").update({"is_admin": True}).eq("user_id", user_id).execute()

        order_result = supabase.table("admin_order").select("user_id").eq("user_id", user_id).limit(1).execute()
        if order_result and not order_result.data:
            supabase.table("admin_order").insert({"user_id": user_id}).execute()

        mark_result = supabase.table("marks").select("user_id").eq("user_id", user_id).limit(1).execute()
        if mark_result and mark_result.data:
            supabase.table("marks").update({"mark": "✅", "pending_review": False}).eq("user_id", user_id).execute()
        elif not mark_result.data:
            supabase.table("marks").insert({"user_id": user_id, "mark": "✅", "pending_review": False}).execute()
    except Exception as e:
        logger.error(f"Error adding admin: {e}", exc_info=True)


def remove_admin(user_id: int):
    try:
        supabase.table("members").update({"is_admin": False}).eq("user_id", user_id).execute()
        supabase.table("admin_order").delete().eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error removing admin: {e}")


def add_gifts(user_id: int, delta: int):
    try:
        member = supabase.table("members").select("gifts").eq("user_id", user_id).limit(1).execute()
        if member and member.data:
            current_gifts = member.data[0].get("gifts", 0) or 0
            supabase.table("members").update({"gifts": current_gifts + delta}).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error adding gifts: {e}", exc_info=True)


def use_gift(user_id: int) -> bool:
    try:
        member = supabase.table("members").select("gifts").eq("user_id", user_id).limit(1).execute()
        if not member or not member.data or member.data[0].get("gifts", 0) <= 0:
            return False
        current_gifts = member.data[0]["gifts"]
        supabase.table("members").update({"gifts": current_gifts - 1}).eq("user_id", user_id).execute()
        return True
    except Exception as e:
        logger.error(f"Error using gift: {e}", exc_info=True)
        return False


def set_note(user_id: int, has_note: bool):
    try:
        supabase.table("members").update({"note": has_note}).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error setting note: {e}")


def get_member_info(user_id: int) -> Dict[str, Any]:
    try:
        result = supabase.table("members").select("*").eq("user_id", user_id).limit(1).execute()
        if not result or not result.data:
            return {}
        return result.data[0]
    except Exception as e:
        logger.error(f"Error getting member info: {e}", exc_info=True)
        return {}


def set_deleted(user_id: int, deleted: bool):
    try:
        supabase.table("members").update({"deleted": deleted}).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error setting deleted: {e}")


def remove_member_reason(user_id: int, reason: str):
    try:
        supabase.table("members").update({"removed_reason": reason}).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error setting removed reason: {e}")


def list_all_members() -> List[Dict[str, Any]]:
    try:
        result = supabase.table("members").select("*").execute()
        return result.data if result.data else []
    except Exception as e:
        logger.error(f"Error listing all members: {e}")
        return []


def get_admin_ordered() -> List[int]:
    try:
        result = supabase.table("admin_order").select("user_id").order("ord").execute()
        return [r["user_id"] for r in result.data] if result.data else []
    except Exception as e:
        logger.error(f"Error getting admin order: {e}")
        return []


def add_week_count(user_id: int, dt: datetime):
    try:
        year, iso_week, _ = dt.isocalendar()
        existing = supabase.table("weekly_counts").select("count").eq("user_id", user_id).eq("year", year).eq("iso_week", iso_week).execute()
        if existing.data and len(existing.data) > 0:
            current_count = existing.data[0]["count"]
            supabase.table("weekly_counts").update({"count": current_count + 1}).eq("user_id", user_id).eq("year", year).eq("iso_week", iso_week).execute()
        else:
            supabase.table("weekly_counts").insert({"user_id": user_id, "year": year, "iso_week": iso_week, "count": 1}).execute()
    except Exception as e:
        error_str = str(e)
        if "23503" in error_str or "foreign key constraint" in error_str.lower():
            logger.error(f"User {user_id} not found in members table when adding week count.")
        else:
            logger.error(f"Error adding week count: {e}")


def get_week_count(user_id: int, year: int, iso_week: int) -> int:
    try:
        result = supabase.table("weekly_counts").select("count").eq("user_id", user_id).eq("year", year).eq("iso_week", iso_week).execute()
        if result.data and len(result.data) > 0:
            return result.data[0]["count"]
        return 0
    except Exception as e:
        logger.error(f"Error getting week count: {e}")
        return 0


def get_weeks_for_month(year: int, month: int) -> List[Tuple[int, int]]:
    first = date(year, month, 1)
    if month == 12:
        last = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    days = (last - first).days + 1
    weeks = set()
    for d in range(days):
        dd = first + timedelta(days=d)
        y, w, _ = dd.isocalendar()
        weeks.add((y, w))
    return sorted(list(weeks))


def all_weeks_satisfied_for_user(user_id: int, year: int, month: int) -> bool:
    weeks = get_weeks_for_month(year, month)
    if not weeks:
        return False
    today = datetime.now(tz).date()
    for (y, w) in weeks:
        # Weeks that have not started yet cannot count against the member,
        # otherwise nobody qualifies until the final days of the month
        if date.fromisocalendar(y, w, 1) > today:
            continue
        # Weeks that started in the previous month carry over December counts,
        # so they must be fully inside this month to count toward qualification
        if date.fromisocalendar(y, w, 1).month != month:
            continue
        c = get_week_count(user_id, y, w)
        if c < 3:
            return False
    return True


def reset_monthly(year: int, month: int):
    try:
        # Marks earned on/after midnight of the 1st belong to the new month and survive the reset
        cutoff = tz.localize(datetime(year, month, 1, 0, 0, 0))
        members = supabase.table("members").select("user_id").eq("is_admin", False).eq("deleted", False).eq("removed_reason", "").execute()

        for member in members.data:
            user_id = member["user_id"]
            mark_result = supabase.table("marks").select("mark").eq("user_id", user_id).limit(1).execute()
            if mark_result and mark_result.data and mark_result.data[0]["mark"] != "🟡":
                ts_str = get_bot_state(f"mark_ts_{user_id}")
                if ts_str:
                    try:
                        if datetime.fromisoformat(ts_str) >= cutoff:
                            logger.info(f"Preserving mark for {user_id} - set after {cutoff.isoformat()}")
                            continue
                    except ValueError:
                        pass
                set_mark(user_id, "❌")

        # New month: removed and deleted members are gone from the list entirely.
        # Their rows are deleted (not un-flagged) so they cannot reappear with stale marks;
        # a "Present" check-in or /addmember re-creates them fresh at ❌ if they return.
        try:
            removed_members = [m for m in list_all_members() if m["deleted"] or m["removed_reason"]]
            for m in removed_members:
                uid = m["user_id"]
                supabase.table("weekly_counts").delete().eq("user_id", uid).execute()
                supabase.table("marks").delete().eq("user_id", uid).execute()
                supabase.table("members").delete().eq("user_id", uid).execute()
                logger.info(f"Monthly reset: deleted removed/deleted member {uid} ({m.get('first_name')}) from tracker")
        except Exception as e:
            logger.error(f"Error deleting removed/deleted members at reset: {e}")

        target_weeks = set(get_weeks_for_month(year, month))
        if target_weeks:
            allowed = {f"{y}:{w}" for (y, w) in target_weeks}
            all_counts = supabase.table("weekly_counts").select("user_id, year, iso_week").execute()
            for row in all_counts.data:
                if f"{row['year']}:{row['iso_week']}" not in allowed:
                    supabase.table("weekly_counts").delete().eq("user_id", row["user_id"]).eq("year", row["year"]).eq("iso_week", row["iso_week"]).execute()
    except Exception as e:
        logger.error(f"Error resetting monthly: {e}")


# -------------------------
# Formatting the participation list
# -------------------------
def format_member_line(m: Dict[str, Any], include_mark: bool = True) -> str:
    name = m["first_name"] or "Unknown"
    username = f"[@{m['username']}]" if m["username"] else ""
    uid = m["user_id"]
    gifts = " " + ("🎁" * m["gifts"]) if m["gifts"] and m["gifts"] > 0 else ""
    note = " 🔔" if m["note"] else ""
    mark = get_mark(uid)
    if m["deleted"]:
        def strikethrough(text):
            return ''.join(char + '\u0336' for char in text)
        name_struck = strikethrough(name)
        return f"{name_struck} {username}{gifts}{note} – Deleted Account"
    else:
        extras = (gifts + note).strip()
        if extras:
            extras = " " + extras
        if include_mark:
            return f"{name} {username}{extras} – {mark}"
        else:
            return f"{name} {username}{extras}"


def build_participation_text(year: int, month: int, exclude_deleted_removed: bool = False) -> str:
    dt = date(year, month, 1)
    header = f"📋 Participation Tracker — {dt.strftime('%B %Y')}\n\n"
    legend = (
        "Legend: 💎 = Rare Content Participation | 💬 = Chat Participation | ⏳ = Pending Content Review | "
        "🕒 = Pending Chat Participation (through the weeks) | ❌ = No Participation | ⚪ = Submitted Content (not vault worthy, must chat or submit rare content) | "
        "🎁 = Free Months | 🔔 = Note | 🎟️ = Free Month Used | ✅ = Permanent Check | 🟡 = Probation | ~~Name~~ = Deleted Member\n\n"
    )
    active_header = "Active Members:\n\n"
    members = list_all_members()

    admins_order = get_admin_ordered()
    admins = []
    others = []
    for m in members:
        if m["deleted"] or m["removed_reason"]:
            continue
        if m["is_admin"]:
            admins.append(m)
        else:
            others.append(m)

    admins_sorted = []
    for aid in admins_order:
        info = next((x for x in admins if x["user_id"] == aid), None)
        if info:
            admins_sorted.append(info)
    for a in admins:
        if a["user_id"] not in admins_order:
            admins_sorted.append(a)

    others_sorted = sorted(others, key=lambda x: (x["first_name"].lower() if x["first_name"] else ""))

    lines = []
    idx = 1
    for a in admins_sorted:
        lines.append(f"{idx}. {format_member_line(a)}")
        idx += 1
    for o in others_sorted:
        lines.append(f"{idx}. {format_member_line(o)}")
        idx += 1

    if exclude_deleted_removed:
        body = header + legend + active_header + "\n".join(lines)
        return body

    deleted_members = [m for m in members if m["deleted"]]
    removed_members = [m for m in members if m["removed_reason"] and not m["deleted"]]
    deleted_text = "\n\nDeleted Members:\n\n"
    deleted_lines = []
    if deleted_members:
        di = 1
        for d in deleted_members:
            deleted_lines.append(f"{di}. {format_member_line(d)}")
            di += 1
    else:
        deleted_lines.append("None")

    removed_text = "\n\nRemoved Members:\n\n"
    removed_lines = []
    if removed_members:
        ri = 1
        for r in removed_members:
            removed_lines.append(f"{ri}. {format_member_line(r, include_mark=False)} – {r['removed_reason']}")
            ri += 1
    else:
        removed_lines.append("None")

    body = header + legend + active_header + "\n".join(lines) + deleted_text + "\n".join(deleted_lines) + removed_text + "\n".join(removed_lines)
    return body


# -------------------------
# Utilities
# -------------------------
def admin_only(func):
    @wraps(func)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        if update.effective_chat.type != "private" and update.effective_chat.id != GROUP_ID:
            return

        user = update.effective_user
        uid = user.id if user else None
        if uid == ADMIN_TELE_ID:
            return await func(update, context, *args, **kwargs)
        else:
            await update.message.reply_text("Only the configured admin can use this command.")
            return
    return wrapped


def parse_username_arg(arg: str) -> str:
    return arg.lstrip("@")


async def lookup_user_by_username(username: str, context: ContextTypes.DEFAULT_TYPE):
    try:
        result = supabase.table("members").select("user_id, first_name, username").eq("username", username).limit(1).execute()
        if result and result.data:
            return (result.data[0]["user_id"], result.data[0]["first_name"], result.data[0]["username"])
    except Exception as e:
        logger.error(f"Error looking up user: {e}", exc_info=True)

    try:
        chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
        user_id = chat_member.user.id
        first_name = chat_member.user.first_name or ""
        user_username = chat_member.user.username or ""
        add_member_db(user_id, first_name, user_username)
        return (user_id, first_name, user_username)
    except Exception:
        return (None, None, None)


# -------------------------
# Command handlers
# -------------------------
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Participation tracker is running.")


async def myid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    msg = update.message
    if user:
        thread_info = f"\nThread ID: {msg.message_thread_id}" if msg and msg.message_thread_id else "\nThread ID: None (main chat)"
        await update.message.reply_text(
            f"Your Telegram User ID: {user.id}\n"
            f"Username: @{user.username or 'none'}\n"
            f"Name: {user.first_name or 'none'}"
            f"{thread_info}\n\n"
            f"Configured Thread IDs:\n"
            f"• Participation Tracker: {PARTICIPATION_TRACKER_TOPIC_ID}\n"
            f"• Golden Vault: {GOLDEN_VAULT_TOPIC_ID}\n"
            f"• After Hours: {AFTER_HOURS_TOPIC_ID}"
        )


@admin_only
async def commands_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    commands_text = """📋 Available Commands:

Member Management:
/addmember @username - Add member alphabetically
/addnew @username - Add member with 💎
/delmember @username - Move to deleted section
/remove @username REASON - Move to removed section with reason

Participation Marks:
/rc @username - Add/change 💎 (Rare Content)
/delrc @username - Remove 💎
/cp @username [@username ...] - Add/change 💬 (one reply per name, multiple names allowed)
/delcp @username - Remove 💬
/pcr @username - Add/change ⏳ (Pending Review)
/delpcr @username - Remove ⏳
/pc @username - Add/change 🕒 (Pending Chat)
/delpc @username - Remove 🕒
/np @username - Force ❌ (No Participation)
/reject @username - Add ⚪ (Rejected Content)

Gifts & Notes:
/gift @username|@everyone # - Add # gift months (@everyone = all active members)
/delgift @username|@everyone # - Remove # gift months (@everyone = all active members)
/usegift @username - Use one gift month
/note @username - Add 🔔 note
/delnote @username - Remove 🔔 note
/chatmonth @username YYYY-MM - Record a past 💬 month (counts toward the 2-month chat limit)

Admin & Special:
/admin @username - Add ✅ (exempt from tracking)
/deladmin @username - Remove ✅ (resume tracking)
/probation @username - Add 🟡
/chatcount @username - Check weekly chat counts

List Updates:
/list - Show the list for the month being edited (or current month)
/force - Update list immediately (posts to Participation Tracker)
/edit YYYY-MM - Enter edit mode for a specific month
/final YYYY-MM - Publish final monthly list, exit edit mode. Suggests non-participants for removal but never removes anyone
/commands - Show this help"""
    await update.message.reply_text(commands_text)


@admin_only
async def addmember_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = None

    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user = update.message.reply_to_message.from_user
    elif context.args:
        username = parse_username_arg(context.args[0])
        try:
            result = supabase.table("members").select("user_id, first_name, username").eq("username", username).limit(1).execute()
            if result and result.data:
                user_id = result.data[0]["user_id"]
                supabase.table("members").update({"removed_reason": "", "deleted": False}).eq("user_id", user_id).execute()
                set_mark(user_id, "❌")
                await update.message.reply_text(f"Re-added {result.data[0]['first_name']} (@{username}) to the list at ❌.")
                return
        except Exception as e:
            logger.error(f"Error looking up member for re-add: {e}", exc_info=True)
        try:
            chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
            user = chat_member.user
        except Exception:
            await update.message.reply_text("Couldn't find that user in the group. Try replying to their message with /addmember, or have them say 'Present' in After Hours.")
            return
    else:
        await update.message.reply_text("Usage: /addmember @username OR reply to a user's message with /addmember")
        return

    add_member_db(user.id, user.first_name or "", user.username or "")
    supabase.table("members").update({"removed_reason": "", "deleted": False}).eq("user_id", user.id).execute()
    set_mark(user.id, "❌")
    await update.message.reply_text(f"Added {user.first_name} (@{user.username or 'no username'}) to the list at ❌.")


@admin_only
async def addnew_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /addnew @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, user_username = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}. Make sure they're in the group.")
        return
    set_mark(user_id, "💎")
    await update.message.reply_text(f"Added {first_name} (@{user_username}) and gave 💎.")


@admin_only
async def rc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = None
    first_name = None

    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user_id = update.message.reply_to_message.from_user.id
        first_name = update.message.reply_to_message.from_user.first_name
        add_member_db(user_id, first_name or "", update.message.reply_to_message.from_user.username or "")
    elif context.args:
        username = parse_username_arg(context.args[0])
        try:
            result = supabase.table("members").select("user_id, first_name").eq("username", username).limit(1).execute()
            if result and result.data:
                user_id = result.data[0]["user_id"]
                first_name = result.data[0]["first_name"]
            else:
                pass
        except Exception as e:
            logger.error(f"Error looking up user: {e}", exc_info=True)

        if 'user_id' not in locals() or user_id is None:
            try:
                chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
                user_id = chat_member.user.id
                first_name = chat_member.user.first_name
                add_member_db(user_id, first_name or "", username)
            except Exception:
                await update.message.reply_text(f"Couldn't find user @{username}. Make sure they're in the group or reply to one of their messages.")
                return
    else:
        await update.message.reply_text("Usage: /rc @username OR reply to a message with /rc")
        return

    current_mark = get_mark(user_id)
    set_mark(user_id, "💎")
    if current_mark == "🟡":
        await update.message.reply_text(f"Set 💎 for {first_name} (probation ended).")
    else:
        await update.message.reply_text(f"Set 💎 for {first_name}.")


@admin_only
async def delrc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /delrc @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    current = get_mark(user_id)
    if current == "💎":
        set_mark(user_id, "❌")
        await update.message.reply_text(f"Removed 💎 from {first_name}.")
    else:
        await update.message.reply_text(f"{first_name} does not have 💎 currently.")


@admin_only
async def cp_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /cp @username [@username ...]")
        return
    for arg in context.args:
        username = parse_username_arg(arg)
        user_id, first_name, _ = await lookup_user_by_username(username, context)
        if not user_id:
            await update.message.reply_text(f"Couldn't find user @{username}.")
            continue
        now = datetime.now(tz)
        if chat_used_last_two_months(user_id, now):
            await update.message.reply_text(f"Blocked: {first_name} had 💬 in both of the last 2 months, so they can't use chat participation this month.")
            continue
        if is_last_week_of_month(now) and get_mark(user_id) == "❌":
            await update.message.reply_text(f"Blocked: {first_name} still has ❌. In the last week of the month, chat can't save them — they must submit content to stay alive.")
            continue
        current_mark = get_mark(user_id)
        set_mark(user_id, "💬")
        record_chat_participation(user_id, now.year, now.month)
        if current_mark == "🟡":
            await update.message.reply_text(f"Set 💬 for {first_name} (probation ended).")
        else:
            await update.message.reply_text(f"Set 💬 for {first_name}.")


@admin_only
async def delcp_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /delcp @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    current = get_mark(user_id)
    if current == "💬":
        set_mark(user_id, "❌")
        await update.message.reply_text(f"Removed 💬 from {first_name}.")
    else:
        await update.message.reply_text(f"{first_name} does not have 💬 currently.")


@admin_only
async def pcr_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /pcr @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    set_mark(user_id, "⏳")
    set_pending_review(user_id, True)
    await update.message.reply_text(f"Set ⏳ (pending review) for {first_name}.")


@admin_only
async def delpcr_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /delpcr @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    if get_mark(user_id) == "⏳":
        set_mark(user_id, "❌")
        set_pending_review(user_id, False)
        await update.message.reply_text(f"Removed ⏳ for {first_name}.")
    else:
        await update.message.reply_text(f"{first_name} did not have ⏳.")


@admin_only
async def pc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /pc @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    now = datetime.now(tz)
    if chat_used_last_two_months(user_id, now):
        await update.message.reply_text(f"Blocked: {first_name} had 💬 in both of the last 2 months, so they can't get 🕒 this month.")
        return
    if is_last_week_of_month(now) and get_mark(user_id) == "❌":
        await update.message.reply_text(f"Blocked: {first_name} still has ❌. In the last week of the month, chat can't save them — they must submit content to stay alive.")
        return
    set_mark(user_id, "🕒")
    await update.message.reply_text(f"Set 🕒 for {first_name}.")


@admin_only
async def delpc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /delpc @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    if get_mark(user_id) == "🕒":
        set_mark(user_id, "❌")
        await update.message.reply_text(f"Removed 🕒 from {first_name}.")
    else:
        await update.message.reply_text(f"{first_name} does not have 🕒.")


@admin_only
async def np_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /np @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    set_mark(user_id, "❌")
    await update.message.reply_text(f"Set ❌ for {first_name}.")


@admin_only
async def reject_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /reject @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    set_mark(user_id, "⚪")
    set_pending_review(user_id, False)
    await update.message.reply_text(f"Set ⚪ for {first_name} (rejected submission).")


@admin_only
async def gift_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /gift @username <amount>")
        return
    username = parse_username_arg(context.args[0])
    try:
        amount = int(context.args[1])
    except ValueError:
        await update.message.reply_text("Amount must be an integer.")
        return
    if username.lower() == "everyone":
        members = list_all_members()
        gifted = 0
        for m in members:
            if m["is_admin"] or m["deleted"] or m["removed_reason"]:
                continue
            add_gifts(m["user_id"], amount)
            gifted += 1
        await update.message.reply_text(f"Added {amount} 🎁 to {gifted} members.")
        return
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    add_gifts(user_id, amount)
    await update.message.reply_text(f"Added {amount} 🎁 to {first_name}.")


@admin_only
async def delgift_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /delgift @username <amount>")
        return
    username = parse_username_arg(context.args[0])
    try:
        amount = int(context.args[1])
    except ValueError:
        await update.message.reply_text("Amount must be an integer.")
        return
    if username.lower() == "everyone":
        members = list_all_members()
        gifted = 0
        for m in members:
            if m["is_admin"] or m["deleted"] or m["removed_reason"]:
                continue
            add_gifts(m["user_id"], -amount)
            gifted += 1
        await update.message.reply_text(f"Removed {amount} 🎁 from {gifted} members.")
        return
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    add_gifts(user_id, -amount)
    await update.message.reply_text(f"Removed {amount} 🎁 from {first_name}.")


@admin_only
async def note_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /note @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    set_note(user_id, True)
    await update.message.reply_text(f"Added 🔔 note for {first_name}.")


@admin_only
async def delnote_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /delnote @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    set_note(user_id, False)
    await update.message.reply_text(f"Removed 🔔 note for {first_name}.")


@admin_only
async def usegift_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /usegift @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    ok = use_gift(user_id)
    if not ok:
        await update.message.reply_text(f"{first_name} does not have any 🎁 to use.")
        return
    set_mark(user_id, "🎟️")
    await update.message.reply_text(f"Used 1 🎁 for {first_name}. Marked 🎟️.")


@admin_only
async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = None

    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user = update.message.reply_to_message.from_user
    elif context.args:
        username = parse_username_arg(context.args[0])
        try:
            chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
            user = chat_member.user
        except Exception:
            db_result = supabase.table("members").select("user_id, first_name, username").eq("username", username).limit(1).execute()
            if db_result and db_result.data:
                uid = db_result.data[0]["user_id"]
                fname = db_result.data[0]["first_name"]
                uname = db_result.data[0]["username"]
                add_member_db(uid, fname, uname)
                add_admin(uid)
                set_mark(uid, "✅")
                await update.message.reply_text(f"{fname} is now admin (✅).")
                return
            await update.message.reply_text("Couldn't find that user. Try replying to their message with /admin, or use /admin with no arguments to admin yourself.")
            return
    else:
        user = update.effective_user

    add_member_db(user.id, user.first_name or "", user.username or "")
    add_admin(user.id)
    set_mark(user.id, "✅")
    await update.message.reply_text(f"{user.first_name} is now admin (✅).")


@admin_only
async def del_admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /deladmin @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    remove_admin(user_id)
    set_mark(user_id, "❌")
    await update.message.reply_text(f"{first_name} is no longer admin. Tracking resumed.")


@admin_only
async def probation_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = None
    first_name = None

    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user_id = update.message.reply_to_message.from_user.id
        first_name = update.message.reply_to_message.from_user.first_name
        add_member_db(user_id, first_name or "", update.message.reply_to_message.from_user.username or "")
    elif context.args:
        username = parse_username_arg(context.args[0])
        try:
            result = supabase.table("members").select("user_id, first_name").eq("username", username).limit(1).execute()
            if result and result.data:
                user_id = result.data[0]["user_id"]
                first_name = result.data[0]["first_name"]
            else:
                pass
        except Exception as e:
            logger.error(f"Error looking up user: {e}", exc_info=True)

        if 'user_id' not in locals() or user_id is None:
            try:
                chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
                user_id = chat_member.user.id
                first_name = chat_member.user.first_name
                add_member_db(user_id, first_name or "", username)
            except Exception:
                await update.message.reply_text(f"Couldn't find user @{username}. Make sure they're in the group or reply to one of their messages.")
                return
    else:
        await update.message.reply_text("Usage: /probation @username OR reply to a message with /probation")
        return

    set_mark(user_id, "🟡")
    await update.message.reply_text(f"Set 🟡 for {first_name}.")


@admin_only
async def chatmonth_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /chatmonth @username YYYY-MM (records a past 💬 month for the 2-month limit)")
        return
    username = parse_username_arg(context.args[0])
    try:
        year, month = map(int, context.args[1].split("-"))
        if not (1 <= month <= 12 and 2020 <= year <= 2100):
            raise ValueError
    except ValueError:
        await update.message.reply_text("Month must look like 2025-12.")
        return
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    record_chat_participation(user_id, year, month)
    await update.message.reply_text(f"Recorded 💬 for {first_name} in {month}/{year} (counts toward the 2-month chat limit).")


@admin_only
async def chatcount_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /chatcount @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return

    now = datetime.now(tz)
    year = now.year
    month = now.month
    weeks = get_weeks_for_month(year, month)

    result = f"📊 Chat counts for {first_name} (@{username}) in {date(year, month, 1).strftime('%B %Y')}:\n\n"
    for (y, w) in weeks:
        count = get_week_count(user_id, y, w)
        status = "✅" if count >= 3 else "❌"
        result += f"Week {w}: {count} messages {status}\n"

    total = sum(get_week_count(user_id, y, w) for (y, w) in weeks)
    all_satisfied = all_weeks_satisfied_for_user(user_id, year, month)
    result += f"\nTotal: {total} messages\n"
    result += f"Qualifies for 💬: {'Yes ✅' if all_satisfied else 'No ❌'}"

    await update.message.reply_text(result)


@admin_only
async def fix_admins_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        admins = supabase.table("members").select("user_id, first_name").eq("is_admin", True).execute()

        for admin in admins.data:
            admin_id = admin["user_id"]
            mark_result = supabase.table("marks").select("user_id").eq("user_id", admin_id).limit(1).execute()
            if mark_result and mark_result.data:
                supabase.table("marks").update({"mark": "✅", "pending_review": False}).eq("user_id", admin_id).execute()
            elif mark_result and not mark_result.data:
                supabase.table("marks").insert({"user_id": admin_id, "mark": "✅", "pending_review": False}).execute()

        admin_names = ", ".join([a["first_name"] for a in admins.data])
        await update.message.reply_text(f"✅ Fixed admin marks for: {admin_names}\n\nAll admins now have ✅ and will be protected from tracking.")
    except Exception as e:
        logger.error(f"Error fixing admin marks: {e}")
        await update.message.reply_text(f"Error fixing admin marks: {str(e)}")


@admin_only
async def delmember_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /delmember @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    set_deleted(user_id, True)
    await update.message.reply_text(f"Marked {first_name} as deleted.")


@admin_only
async def remove_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /remove @username REASON")
        return
    username = parse_username_arg(context.args[0])
    reason = " ".join(context.args[1:])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    remove_member_reason(user_id, reason)
    await update.message.reply_text(f"Moved {first_name} to Removed Members with reason: {reason}")


@admin_only
async def reset_month_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        now = datetime.now(tz)
        year = now.year
        month = now.month

        reset_monthly(year, month)

        txt = build_participation_text(year, month, exclude_deleted_removed=True)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)

        await update.message.reply_text(f"✅ Monthly reset complete for {month}/{year}. All members reset to ❌. New month's list posted.")
    except Exception as e:
        logger.error(f"Error in reset_month command: {e}", exc_info=True)
        await update.message.reply_text(f"❌ Error during reset: {str(e)}")


@admin_only
async def list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        now = datetime.now(tz)
        year, month = get_tracked_month()
        if get_bot_state("edit_mode") == "true":
            try:
                year = int(get_bot_state("edit_year") or year)
                month = int(get_bot_state("edit_month") or month)
            except (TypeError, ValueError):
                pass
        txt = build_participation_text(year, month, exclude_deleted_removed=False)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await update.message.reply_text(chunk)
        else:
            await update.message.reply_text(txt)
    except Exception as e:
        logger.error(f"Error in list command: {e}", exc_info=True)
        await update.message.reply_text(f"Error showing list: {str(e)}")


@admin_only
async def force_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        year, month = get_tracked_month()
        txt = build_participation_text(year, month, exclude_deleted_removed=False)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
        await update.message.reply_text("Posted the participation list now.")
    except Exception as e:
        logger.error(f"Error in force command: {e}", exc_info=True)
        await update.message.reply_text(f"Error posting list: {str(e)}")


@admin_only
async def edit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /edit YYYY-MM (e.g., /edit 2025-11)")
        return

    try:
        year_month = context.args[0]
        year, month = map(int, year_month.split('-'))

        set_bot_state("edit_mode", "true")
        set_bot_state("edit_year", str(year))
        set_bot_state("edit_month", str(month))

        await update.message.reply_text(f"Edit mode enabled for {date(year, month, 1).strftime('%B %Y')}. Use your normal commands to make changes. When done, use /final {year_month} to finalize and post.")
    except Exception as e:
        logger.error(f"Error in edit command: {e}", exc_info=True)
        await update.message.reply_text(f"Error setting edit mode: {str(e)}")


@admin_only
async def final_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        edit_mode = get_bot_state("edit_mode") == "true"

        if not edit_mode:
            await update.message.reply_text("Not in edit mode. This command is only available after using /edit YYYY-MM")
            return

        if not context.args:
            await update.message.reply_text("Usage: /final YYYY-MM (e.g., /final 2025-11)")
            return

        year_month = context.args[0]
        year, month = map(int, year_month.split('-'))

        edit_year = int(get_bot_state("edit_year"))
        edit_month = int(get_bot_state("edit_month"))

        if year != edit_year or month != edit_month:
            await update.message.reply_text(f"Month mismatch. Currently editing {date(edit_year, edit_month, 1).strftime('%B %Y')}")
            return

        members = list_all_members()
        to_remove = []
        for m in members:
            if m["is_admin"] or m["deleted"] or m["removed_reason"]:
                continue
            mark = get_mark(m["user_id"])
            if mark not in ("💎", "💬", "🎟️", "🟡", "🟡💎", "🟡💬"):
                to_remove.append(f"{m['first_name']} (@{m['username'] or 'no username'})")

        removal_report = ""
        if to_remove:
            removal_report = "\n\n⚠️ Suggested for removal (did not participate — action NOT taken, remove by hand if desired):\n" + "\n".join(to_remove)

        txt = build_participation_text(year, month, exclude_deleted_removed=False)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)

        set_bot_state("edit_mode", "false")
        set_bot_state("edit_year", "")
        set_bot_state("edit_month", "")

        reset_note = ""
        now = datetime.now(tz)
        if (year, month) != (now.year, now.month):
            reset_monthly(now.year, now.month)
            new_txt = build_participation_text(now.year, now.month, exclude_deleted_removed=True)
            if len(new_txt) > 4096:
                chunks = [new_txt[i:i+4096] for i in range(0, len(new_txt), 4096)]
                for chunk in chunks:
                    await context.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
            else:
                await context.bot.send_message(GROUP_ID, new_txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
            reset_note = f" New month ({now.strftime('%B %Y')}) has been reset to ❌ and posted."

        await update.message.reply_text(f"Final list posted for {date(year, month, 1).strftime('%B %Y')}. Edit mode disabled. The bot did not remove anyone.{removal_report}{reset_note}")
    except Exception as e:
        logger.error(f"Error in final command: {e}", exc_info=True)
        await update.message.reply_text(f"Error posting final list: {str(e)}")


# -------------------------
# Message handler: track messages, Present check-in, Golden Vault auto-diamond
# -------------------------
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg:
        return
    chat = msg.chat
    if chat.id != GROUP_ID:
        return
    user = msg.from_user
    if not user:
        return
    if user.is_bot or user.username == "GroupAnonymousBot":
        return

    is_new_member = add_member_db(user.id, user.first_name or "", user.username or "")

    # --- "Present" check-in in After Hours ---
    if msg.message_thread_id == AFTER_HOURS_TOPIC_ID and msg.text:
        msg_text = msg.text.strip().lower()
        if msg_text.rstrip('!.?,;') == "present":
            member_info = get_member_info(user.id)
            was_removed = member_info and (member_info.get("removed_reason") or member_info.get("deleted"))
            if is_new_member:
                await context.bot.send_message(
                    GROUP_ID,
                    f"Welcome, {user.first_name}! You're now on the participation tracker. Start tracking from today.",
                    message_thread_id=AFTER_HOURS_TOPIC_ID
                )
                logger.info(f"User {user.id} ({user.first_name}) said 'Present' - added to tracker")
            elif was_removed:
                supabase.table("members").update({"removed_reason": "", "deleted": False}).eq("user_id", user.id).execute()
                set_mark(user.id, "❌")
                await context.bot.send_message(
                    GROUP_ID,
                    f"Welcome back, {user.first_name}! You're back on the participation tracker.",
                    message_thread_id=AFTER_HOURS_TOPIC_ID
                )
                logger.info(f"User {user.id} ({user.first_name}) said 'Present' - re-added after removal")
            else:
                await context.bot.send_message(
                    GROUP_ID,
                    f"{user.first_name}, you're already on the tracker — no need to check in again.",
                    message_thread_id=AFTER_HOURS_TOPIC_ID
                )
                logger.info(f"User {user.id} ({user.first_name}) said 'Present' - already tracked")
            return

    # --- Media in The Golden Vault -> auto-diamond ---
    if msg.message_thread_id == GOLDEN_VAULT_TOPIC_ID:
        has_media = (
            msg.photo or
            msg.video or
            msg.document or
            msg.audio or
            msg.voice or
            msg.video_note or
            msg.media_group_id
        )

        if has_media:
            current_mark = get_mark(user.id)
            # Auto-give diamond unless admin (admins keep ✅) or already has 💎
            if current_mark != "💎" and current_mark != "✅":
                set_mark(user.id, "💎")
                logger.info(f"Auto-set 💎 for {user.first_name} ({user.id}) - media in Golden Vault")
        return

    # --- Track weekly chat counts in After Hours ---
    if msg.message_thread_id != AFTER_HOURS_TOPIC_ID:
        return

    # Don't track admins
    info = get_member_info(user.id)
    if info and info.get("is_admin"):
        return

    if not info:
        add_member_db(user.id, user.first_name or "", user.username or "")
        info = get_member_info(user.id)
        if not info:
            logger.error(f"Cannot track weekly count for user {user.id} - not in database")
            return

    now = datetime.now(tz)

    add_week_count(user.id, now)

    chat_blocked = chat_used_last_two_months(user.id, now)

    last_week = is_last_week_of_month(now)

    current_mark = get_mark(user.id)
    if current_mark == "❌" and not chat_blocked and not last_week:
        set_mark(user.id, "🕒")

    month = now.month
    if not chat_blocked and all_weeks_satisfied_for_user(user.id, now.year, month):
        if current_mark in ("🕒", "⏳") or (current_mark == "❌" and not last_week):
            set_mark(user.id, "💬")
            record_chat_participation(user.id, now.year, now.month)


# -------------------------
# Scheduler jobs
# -------------------------
async def post_weekly(app):
    try:
        now = datetime.now(tz)
        year, month = get_tracked_month()
        txt = build_participation_text(year, month, exclude_deleted_removed=False)

        current_message_id = get_bot_state(f"weekly_msg_{year}_{month}")

        if current_message_id:
            try:
                if len(txt) > 4096:
                    chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
                    for chunk in chunks:
                        await app.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
                else:
                    await app.bot.edit_message_text(
                        chat_id=GROUP_ID,
                        message_id=int(current_message_id),
                        text=txt,
                        message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID
                    )
            except Exception as edit_error:
                logger.error(f"Error editing message, posting new: {edit_error}", exc_info=True)
                if len(txt) > 4096:
                    chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
                    for chunk in chunks:
                        await app.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
                else:
                    msg = await app.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
                    set_bot_state(f"weekly_msg_{year}_{month}", str(msg.message_id))
        else:
            if len(txt) > 4096:
                chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
                for chunk in chunks:
                    await app.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
            else:
                msg = await app.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
                set_bot_state(f"weekly_msg_{year}_{month}", str(msg.message_id))
    except Exception as e:
        logger.error(f"Error posting weekly update: {e}", exc_info=True)


def first_of_next_month(dt: date) -> date:
    if dt.month == 12:
        return date(dt.year + 1, 1, 1)
    else:
        return date(dt.year, dt.month + 1, 1)


def find_pre_final_monday(now: date) -> Optional[date]:
    next_month_start = first_of_next_month(now)
    for delta in range(0, 22):
        d = next_month_start - timedelta(days=delta)
        if d.weekday() == 0:
            if (next_month_start - d).days >= 7:
                return d
    return None


async def post_pre_final(app):
    try:
        now = datetime.now(tz)
        year, month = get_tracked_month()
        txt = build_participation_text(year, month, exclude_deleted_removed=False)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await app.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
        else:
            await app.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
    except Exception as e:
        logger.error(f"Error posting pre-final update: {e}", exc_info=True)


async def post_monthly_final(app):
    try:
        year, month = get_tracked_month()

        members = list_all_members()
        non_participants = []
        for m in members:
            if m["is_admin"] or m["deleted"] or m["removed_reason"]:
                continue
            mark = get_mark(m["user_id"])
            if mark not in ("💎", "💬", "🎟️", "🟡", "🟡💎", "🟡💬"):
                non_participants.append(f"{m['first_name']} (@{m['username'] or 'no username'})")

        txt = build_participation_text(year, month, exclude_deleted_removed=False)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await app.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
        else:
            await app.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)

        try:
            removal_note = ""
            if non_participants:
                removal_note = "\n\n⚠️ Suggested for removal (did not participate — action NOT taken, remove by hand if desired):\n" + "\n".join(non_participants)
            await app.bot.send_message(ADMIN_TELE_ID, f"Final participation posted for {year}-{month}.{removal_note}")
        except Exception:
            logger.exception("Could not notify admin about final post.")
    except Exception as e:
        logger.error(f"Error in monthly final: {e}", exc_info=True)


async def monthly_reset(app):
    try:
        now = datetime.now(tz)
        year = now.year
        month = now.month

        reset_monthly(year, month)

        txt = build_participation_text(year, month, exclude_deleted_removed=True)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await app.bot.send_message(GROUP_ID, chunk, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)
        else:
            await app.bot.send_message(GROUP_ID, txt, message_thread_id=PARTICIPATION_TRACKER_TOPIC_ID)

        try:
            await app.bot.send_message(ADMIN_TELE_ID, f"Monthly data reset for {month}/{year}. All members reset to ❌. New month's list posted.")
        except Exception:
            logger.exception("Could not notify admin about monthly reset.")
    except Exception as e:
        logger.error(f"Error in monthly reset: {e}", exc_info=True)


# -------------------------
# Webhook server for Render
# -------------------------
webhook_app = None
webhook_loop = None

class WebhookHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ('/health', '/', '/ping'):
            self.send_response(200)
            self.send_header('Content-type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'OK')
        else:
            self.send_response(404)
            self.end_headers()

    def do_HEAD(self):
        if self.path in ('/health', '/', '/ping'):
            self.send_response(200)
            self.send_header('Content-type', 'text/plain')
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == f'/{BOT_TOKEN}':
            if self.headers.get('X-Telegram-Bot-Api-Secret-Token') != WEBHOOK_SECRET:
                self.send_response(403)
                self.end_headers()
                return
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)

            try:
                update_data = json.loads(post_data.decode('utf-8'))
                update = Update.de_json(update_data, webhook_app.bot)

                asyncio.run_coroutine_threadsafe(
                    webhook_app.process_update(update),
                    webhook_loop
                )

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
            except Exception as e:
                logger.error(f"Error processing webhook: {e}", exc_info=True)
                self.send_response(500)
                self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        # Request path contains the bot token, so only the method is logged
        logger.info(f"Webhook {self.command} request")

def start_webhook_server(port=8080):
    server = HTTPServer(('0.0.0.0', port), WebhookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=False)
    thread.start()
    return server


# -------------------------
# Application startup
# -------------------------
async def main():
    global webhook_app, webhook_loop

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    webhook_app = app
    webhook_loop = asyncio.get_event_loop()

    # Handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("myid", myid_command))
    app.add_handler(CommandHandler("commands", commands_cmd))
    app.add_handler(CommandHandler("addmember", addmember_cmd))
    app.add_handler(CommandHandler("addnew", addnew_cmd))
    app.add_handler(CommandHandler("rc", rc_cmd))
    app.add_handler(CommandHandler("delrc", delrc_cmd))
    app.add_handler(CommandHandler("cp", cp_cmd))
    app.add_handler(CommandHandler("delcp", delcp_cmd))
    app.add_handler(CommandHandler("pcr", pcr_cmd))
    app.add_handler(CommandHandler("delpcr", delpcr_cmd))
    app.add_handler(CommandHandler("pc", pc_cmd))
    app.add_handler(CommandHandler("delpc", delpc_cmd))
    app.add_handler(CommandHandler("np", np_cmd))
    app.add_handler(CommandHandler("reject", reject_cmd))
    app.add_handler(CommandHandler("gift", gift_cmd))
    app.add_handler(CommandHandler("delgift", delgift_cmd))
    app.add_handler(CommandHandler("note", note_cmd))
    app.add_handler(CommandHandler("delnote", delnote_cmd))
    app.add_handler(CommandHandler("usegift", usegift_cmd))
    app.add_handler(CommandHandler("chatmonth", chatmonth_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler("deladmin", del_admin_cmd))
    app.add_handler(CommandHandler("probation", probation_cmd))
    app.add_handler(CommandHandler("chatcount", chatcount_cmd))
    app.add_handler(CommandHandler("fix_admins", fix_admins_cmd))
    app.add_handler(CommandHandler("delmember", delmember_cmd))
    app.add_handler(CommandHandler("remove", remove_cmd))
    app.add_handler(CommandHandler("reset_month", reset_month_cmd))
    app.add_handler(CommandHandler("list", list_cmd))
    app.add_handler(CommandHandler("force", force_cmd))
    app.add_handler(CommandHandler("edit", edit_cmd))
    app.add_handler(CommandHandler("final", final_cmd))

    # Catch messages in the group
    app.add_handler(MessageHandler(filters.Chat(GROUP_ID) & (~filters.COMMAND), message_handler))

    # Scheduler
    scheduler = AsyncIOScheduler(timezone=tz)

    async def weekly_job():
        await post_weekly(app)

    scheduler.add_job(
        weekly_job,
        trigger=CronTrigger(day_of_week="mon", hour=WEEKLY_POST_HOUR, minute=WEEKLY_POST_MINUTE, timezone=tz),
        id="weekly_post",
    )

    async def check_and_post_pre_final():
        today = datetime.now(tz).date()
        candidate = find_pre_final_monday(today)
        if candidate and candidate == today:
            await post_pre_final(app)

    scheduler.add_job(
        check_and_post_pre_final,
        trigger=CronTrigger(day_of_week="mon", hour=WEEKLY_POST_HOUR, minute=WEEKLY_POST_MINUTE, timezone=tz),
        id="pre_final_check",
    )

    async def monthly_final_job():
        await post_monthly_final(app)

    scheduler.add_job(
        monthly_final_job,
        trigger=CronTrigger(day="last", hour=23, minute=59, timezone=tz),
        id="monthly_final",
    )

    async def monthly_reset_job():
        if get_bot_state("edit_mode") == "true":
            logger.info("Skipping scheduled monthly reset - edit mode is active. Reset will run when /final is used.")
            return
        await monthly_reset(app)

    scheduler.add_job(
        monthly_reset_job,
        trigger=CronTrigger(day="1", hour=6, minute=30, timezone=tz),
        id="monthly_reset",
    )

    async def heartbeat_job():
        webhook_url = os.environ.get('WEBHOOK_URL')
        if not webhook_url:
            return
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{webhook_url}/health")
                logger.info(f"Heartbeat ping: {resp.status_code}")
        except Exception as e:
            logger.warning(f"Heartbeat ping failed: {e}")

    scheduler.add_job(
        heartbeat_job,
        trigger="interval",
        minutes=5,
        id="heartbeat",
    )

    scheduler.start()

    # Webhook setup
    port = int(os.environ.get('PORT', 8080))
    webhook_url = os.environ.get('WEBHOOK_URL')

    if not webhook_url:
        logger.error("WEBHOOK_URL not set in environment variables")
        raise RuntimeError("Please set WEBHOOK_URL environment variable")

    # Start health server FIRST so Render sees a response immediately
    start_webhook_server(port)
    logger.info(f"Health/webhook server started on port {port}")

    # Initialize app BEFORE making any bot API calls
    await app.initialize()
    await app.start()

    await app.bot.delete_webhook(drop_pending_updates=True)
    webhook_path = f"{webhook_url}/{BOT_TOKEN}"
    await app.bot.set_webhook(url=webhook_path, allowed_updates=Update.ALL_TYPES, secret_token=WEBHOOK_SECRET)
    logger.info("Webhook registered successfully")

    logger.info("Bot is running with webhooks...")

    while True:
        await asyncio.sleep(1)


if __name__ == "__main__":
    while True:
        try:
            asyncio.run(main())
        except KeyboardInterrupt:
            logger.info("Bot stopped by user")
            break
        except SystemExit:
            logger.info("Bot stopped by system")
            break
        except Exception as e:
            logger.error(f"Bot crashed with error: {e}", exc_info=True)
            logger.info("Restarting bot in 10 seconds...")
            import time
            time.sleep(10)

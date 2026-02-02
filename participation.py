import os
import logging
import html
from datetime import datetime, date, timedelta, timezone
import pytz
import asyncio
from functools import wraps
from typing import Optional, Dict, Any, List, Tuple
from supabase import create_client, Client, ClientOptions
from dotenv import load_dotenv

load_dotenv()

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from telegram import (
    Update,
    Bot,
    Chat,
    ChatMember,
    ChatMemberUpdated,
)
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
from urllib.parse import urlparse, parse_qs

# -------------------------
# Configuration (edit if needed)
# -------------------------
GROUP_ID = -1003744918110
ROLL_OF_KEYS_TOPIC_ID = 13  # the topic thread id for Roll of Keys
COURTYARD_TOPIC_ID = 22  # the topic thread id for The Courtyard (where chat messages are counted)
SORTING_CHAMBER_TOPIC_ID = 14  # the topic thread id for Sorting Chamber
ADMIN_TELE_ID = 8113730169  # bot admin / owner user id (int)
TIMEZONE = "America/New_York"
WEEKLY_POST_HOUR = 0  # 0:00 AM (Eastern) on the scheduled days (default)
WEEKLY_POST_MINUTE = 0

# Bot token
BOT_TOKEN = os.environ.get("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Please set BOT_TOKEN in environment")

# -------------------------
# Logging (initialize early so it can be used everywhere)
# -------------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# Supabase configuration (use service role key to bypass RLS)
SUPABASE_URL = os.environ.get("VITE_SUPABASE_URL") or os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
if not SUPABASE_URL:
    raise RuntimeError("Please set SUPABASE_URL in environment")
if not SUPABASE_SERVICE_KEY:
    raise RuntimeError("Please set SUPABASE_SERVICE_ROLE_KEY in environment - the anon key won't work!")

# Create Supabase client
logger.info(f"Initializing Supabase client with URL: {SUPABASE_URL}")
logger.info(f"Service key length: {len(SUPABASE_SERVICE_KEY) if SUPABASE_SERVICE_KEY else 0}")

# Initialize the Supabase client with proper configuration
options = ClientOptions(
    postgrest_client_timeout=30,
    storage_client_timeout=30
)
supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY, options=options)

# Test the connection
try:
    test_result = supabase.table("members").select("user_id").limit(1).execute()
    logger.info(f"Supabase connection test successful. Response: {test_result}")
except Exception as e:
    logger.error(f"Supabase connection test failed: {e}", exc_info=True)
    raise RuntimeError(f"Failed to connect to Supabase: {e}")

tz = pytz.timezone(TIMEZONE)

# Relaunch period settings
RELAUNCH_CHECKIN_DEADLINE = datetime(2026, 2, 14, 23, 59, 59, tzinfo=tz)  # Feb 14, 2026 at 11:59:59 PM
RELAUNCH_PERIOD_END = datetime(2026, 3, 1, 0, 0, 0, tzinfo=tz)  # March 1, 2026 at midnight - when tracking begins

# -------------------------
# Database helper (Supabase)
# -------------------------


# -------------------------
# DB utility functions (Supabase)
# -------------------------
def set_bot_state(key: str, value: str):
    try:
        result = supabase.table("bot_state").select("key").eq("key", key).maybe_single().execute()
        if result and result.data:
            supabase.table("bot_state").update({"value": value}).eq("key", key).execute()
        elif result:
            supabase.table("bot_state").insert({"key": key, "value": value}).execute()
    except Exception as e:
        logger.error(f"Error setting bot state: {e}", exc_info=True)


def get_bot_state(key: str) -> Optional[str]:
    try:
        result = supabase.table("bot_state").select("value").eq("key", key).maybe_single().execute()
        return result.data["value"] if result and result.data else None
    except Exception as e:
        logger.error(f"Error getting bot state: {e}", exc_info=True)
        return None


def add_member_db(user_id: int, first_name: str, username: Optional[str]):
    try:
        now = datetime.now(tz).isoformat()
        logger.info(f"Checking if member {user_id} exists in database...")
        result = supabase.table("members").select("user_id").eq("user_id", user_id).maybe_single().execute()
        logger.info(f"Member check result: {result}")

        if result and not result.data:
            logger.info(f"Adding new member: {user_id} ({first_name} @{username or 'none'})")
            insert_result = supabase.table("members").insert({
                "user_id": user_id,
                "first_name": first_name or "",
                "username": username or "",
                "added_at": now,
                "is_admin": False,
                "gifts": 0,
                "note": False,
                "deleted": False,
                "removed_reason": "",
                "returning_member": False,
                "checked_in": False
            }).execute()
            logger.info(f"Insert result: {insert_result}")
        elif result and result.data:
            # IMPORTANT: Always update username and first_name when member exists
            # This fixes the issue where bot didn't detect username/display name changes
            logger.info(f"Updating existing member {user_id}")
            update_result = supabase.table("members").update({
                "first_name": first_name or "",
                "username": username or ""
            }).eq("user_id", user_id).execute()
            logger.info(f"Update result: {update_result}")

        # Ensure marks row exists
        logger.info(f"Checking if marks row exists for {user_id}...")
        mark_result = supabase.table("marks").select("user_id").eq("user_id", user_id).maybe_single().execute()
        logger.info(f"Marks check result: {mark_result}")

        if mark_result and not mark_result.data:
            logger.info(f"Creating marks row for {user_id}")
            marks_insert = supabase.table("marks").insert({
                "user_id": user_id,
                "mark": "❌",
                "pending_review": False
            }).execute()
    except Exception as e:
        logger.error(f"Error adding member {user_id} ({first_name} @{username or 'none'}): {e}", exc_info=True)


def set_mark(user_id: int, mark: str):
    try:
        # Don't change marks for admins - they always keep ✅
        member = supabase.table("members").select("is_admin").eq("user_id", user_id).maybe_single().execute()
        if member and member.data and member.data.get("is_admin"):
            return

        mark_result = supabase.table("marks").select("user_id").eq("user_id", user_id).maybe_single().execute()
        if mark_result and mark_result.data:
            supabase.table("marks").update({"mark": mark, "pending_review": False}).eq("user_id", user_id).execute()
        elif mark_result:
            supabase.table("marks").insert({"user_id": user_id, "mark": mark, "pending_review": False}).execute()
    except Exception as e:
        logger.error(f"Error setting mark: {e}", exc_info=True)


def get_mark(user_id: int) -> str:
    try:
        result = supabase.table("marks").select("mark").eq("user_id", user_id).maybe_single().execute()
        return result.data["mark"] if result and result.data else "❌"
    except Exception as e:
        logger.error(f"Error getting mark: {e}", exc_info=True)
        return "❌"


def set_pending_review(user_id: int, pending: bool):
    try:
        mark_result = supabase.table("marks").select("mark, user_id").eq("user_id", user_id).maybe_single().execute()
        if mark_result and mark_result.data:
            supabase.table("marks").update({"pending_review": pending}).eq("user_id", user_id).execute()
        elif mark_result:
            supabase.table("marks").insert({"user_id": user_id, "mark": "❌", "pending_review": pending}).execute()
    except Exception as e:
        logger.error(f"Error setting pending review: {e}", exc_info=True)


def get_pending_review(user_id: int) -> bool:
    try:
        result = supabase.table("marks").select("pending_review").eq("user_id", user_id).maybe_single().execute()
        return result.data["pending_review"] if result and result.data else False
    except Exception as e:
        logger.error(f"Error getting pending review: {e}", exc_info=True)
        return False


def add_admin(user_id: int):
    try:
        supabase.table("members").update({"is_admin": True}).eq("user_id", user_id).execute()

        # Check if already in admin_order
        order_result = supabase.table("admin_order").select("user_id").eq("user_id", user_id).maybe_single().execute()
        if order_result and not order_result.data:
            supabase.table("admin_order").insert({"user_id": user_id}).execute()

        # Ensure admin has ✅ mark
        mark_result = supabase.table("marks").select("user_id").eq("user_id", user_id).maybe_single().execute()
        if mark_result and mark_result.data:
            supabase.table("marks").update({"mark": "✅", "pending_review": False}).eq("user_id", user_id).execute()
        elif mark_result:
            supabase.table("marks").insert({"user_id": user_id, "mark": "✅", "pending_review": False}).execute()
    except Exception as e:
        logger.error(f"Error adding admin: {e}", exc_info=True)


def remove_admin(user_id: int):
    try:
        supabase.table("members").update({"is_admin": False}).eq("user_id", user_id).execute()
        supabase.table("admin_order").delete().eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error removing admin: {e}")


def set_gifts(user_id: int, amount: int):
    try:
        supabase.table("members").update({"gifts": amount}).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error setting gifts: {e}")


def add_gifts(user_id: int, delta: int):
    try:
        member = supabase.table("members").select("gifts").eq("user_id", user_id).maybe_single().execute()
        if member and member.data:
            current_gifts = member.data.get("gifts", 0) or 0
            supabase.table("members").update({"gifts": current_gifts + delta}).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error adding gifts: {e}", exc_info=True)


def use_gift(user_id: int) -> bool:
    try:
        member = supabase.table("members").select("gifts").eq("user_id", user_id).maybe_single().execute()
        if not member or not member.data or member.data.get("gifts", 0) <= 0:
            return False
        current_gifts = member.data["gifts"]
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
        result = supabase.table("members").select("*").eq("user_id", user_id).maybe_single().execute()
        if not result or not result.data:
            return {}
        return result.data
    except Exception as e:
        logger.error(f"Error getting member info: {e}", exc_info=True)
        return {}


def set_deleted(user_id: int, deleted: bool, cross_name: bool = True):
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


def check_in_member(user_id: int):
    """Mark a returning member as checked in after they say 'Present'"""
    try:
        now = datetime.now(tz).isoformat()
        # Record the check-in in check_ins table
        existing = supabase.table("check_ins").select("user_id").eq("user_id", user_id).maybe_single().execute()
        if existing and not existing.data:
            supabase.table("check_ins").insert({
                "user_id": user_id,
                "check_in_date": now
            }).execute()

        # Update member record
        supabase.table("members").update({
            "checked_in": True,
            "check_in_date": now
        }).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error checking in member: {e}")


def mark_as_returning(user_id: int):
    """Mark a member as returning from the old group"""
    try:
        supabase.table("members").update({
            "returning_member": True
        }).eq("user_id", user_id).execute()
    except Exception as e:
        logger.error(f"Error marking as returning: {e}")


def mark_non_checkin_for_removal(cutoff_date: datetime) -> List[str]:
    """Remove returning members who didn't check in by the deadline"""
    try:
        # Get all returning members who haven't checked in
        members = supabase.table("members").select("user_id, first_name").eq("returning_member", True).eq("checked_in", False).eq("deleted", False).eq("removed_reason", "").execute()

        removed_names = []
        for member in members.data:
            user_id = member["user_id"]
            first_name = member["first_name"]
            remove_member_reason(user_id, "Did not check in for relaunch (no 'Present' by February 14 deadline)")
            removed_names.append(first_name)

        return removed_names
    except Exception as e:
        logger.error(f"Error marking non-checkin members for removal: {e}")
        return []


def get_admin_ordered() -> List[int]:
    try:
        result = supabase.table("admin_order").select("user_id").order("ord").execute()
        return [r["user_id"] for r in result.data] if result.data else []
    except Exception as e:
        logger.error(f"Error getting admin order: {e}")
        return []


def set_admin_order_append(user_id: int):
    try:
        # Check if already exists
        existing = supabase.table("admin_order").select("user_id").eq("user_id", user_id).maybe_single().execute()
        if existing and not existing.data:
            supabase.table("admin_order").insert({"user_id": user_id}).execute()
    except Exception as e:
        logger.error(f"Error appending admin order: {e}", exc_info=True)


def add_week_count(user_id: int, dt: datetime):
    try:
        year, iso_week, _ = dt.isocalendar()
        # Check if record exists
        existing = supabase.table("weekly_counts").select("count").eq("user_id", user_id).eq("year", year).eq("iso_week", iso_week).execute()
        if existing.data and len(existing.data) > 0:
            current_count = existing.data[0]["count"]
            supabase.table("weekly_counts").update({"count": current_count + 1}).eq("user_id", user_id).eq("year", year).eq("iso_week", iso_week).execute()
        else:
            supabase.table("weekly_counts").insert({"user_id": user_id, "year": year, "iso_week": iso_week, "count": 1}).execute()
    except Exception as e:
        # Check if this is a foreign key constraint error
        error_str = str(e)
        if "23503" in error_str or "foreign key constraint" in error_str.lower():
            logger.error(f"User {user_id} not found in members table when trying to add week count. This user may have been removed or never added properly.")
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
    """
    Return list of (year, iso_week) tuples that intersect the given month.
    We'll compute all dates for the month and gather unique iso weeks.
    """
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
    for (y, w) in weeks:
        c = get_week_count(user_id, y, w)
        if c < 3:
            return False
    return True


def reset_monthly(year: int, month: int):
    """
    Resets marks and weekly counts for a fresh month.
    Everyone starts with ❌ except those with admin ✅, permanent exemptions, or 🟡 (probation).
    Probation status carries over to the next month.
    Deleted and removed members are not reset.
    """
    try:
        # Get all non-admin, non-deleted, non-removed members
        members = supabase.table("members").select("user_id").eq("is_admin", False).eq("deleted", False).eq("removed_reason", "").execute()

        # Reset marks to ❌ for non-admins, excluding those on probation
        for member in members.data:
            user_id = member["user_id"]
            mark_result = supabase.table("marks").select("mark").eq("user_id", user_id).maybe_single().execute()
            if mark_result and mark_result.data and mark_result.data["mark"] != "🟡":
                supabase.table("marks").update({"mark": "❌", "pending_review": False}).eq("user_id", user_id).execute()

        # Reset weekly counts for previous months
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
def emoji_for_mark(mark: str) -> str:
    # Received mark stored directly (emoji). This function is placeholder.
    return mark


def format_member_line(m: Dict[str, Any], include_mark: bool = True) -> str:
    """
    Format line like: 3. First Name [@username] gift/note emoji – participation mark
    If deleted: strikethrough Name
    If removed and include_mark=False, will omit the mark for manual reason addition
    """
    name = m["first_name"] or "Unknown"
    username = f"[@{m['username']}]" if m["username"] else ""
    uid = m["user_id"]
    gifts = " " + ("🎁" * m["gifts"]) if m["gifts"] and m["gifts"] > 0 else ""
    note = " 🔔" if m["note"] else ""
    mark = get_mark(uid)
    if m["deleted"]:
        # Use Unicode strikethrough characters for each character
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
    # header
    dt = date(year, month, 1)
    header = f"🔑 The Roll of Keys — {dt.strftime('%B %Y')}\n\n"
    legend = (
        "Legend: 💎 = Rare Content Participation | 💬 = Chat Participation | ⏳ = Pending Content Review | "
        "🕒 = Pending Chat Participation (through the weeks) | ❌ = No Participation | ⚪ = Submitted Content (not vault worthy, must chat or submit rare content) | "
        "🎁 = Free Months | 🔔 = Note for Sam | 🎟️ = Free Month Used | ✅ = Permanent Check | 🟡 = Probation | ~~Name~~ = Deleted Member\n\n"
    )
    active_header = "Active Members:\n\n"
    members = list_all_members()

    # Check if we're in the relaunch period (before Feb 14, 2026)
    now = datetime.now(tz)
    in_relaunch_period = now <= RELAUNCH_CHECKIN_DEADLINE

    # split admins and others
    admins_order = get_admin_ordered()
    admins = []
    others = []
    for m in members:
        # Only include active members (not deleted or removed)
        if m["deleted"] or m["removed_reason"]:
            continue
        # During relaunch period, only show non-admin members who have checked in
        # Admins always show regardless of check-in status
        if in_relaunch_period and not m["is_admin"] and not m.get("checked_in", False):
            continue
        if m["is_admin"]:
            admins.append(m)
        else:
            others.append(m)
    # ensure admins in order in admin_order
    admins_sorted = []
    for aid in admins_order:
        info = next((x for x in admins if x["user_id"] == aid), None)
        if info:
            admins_sorted.append(info)
    # any admin not in order append to end
    for a in admins:
        if a["user_id"] not in admins_order:
            admins_sorted.append(a)
    # sort others alphabetically by first_name
    others_sorted = sorted(others, key=lambda x: (x["first_name"].lower() if x["first_name"] else ""))
    # build lines with numbering
    lines = []
    idx = 1
    for a in admins_sorted:
        lines.append(f"{idx}. {format_member_line(a)}")
        idx += 1
    for o in others_sorted:
        lines.append(f"{idx}. {format_member_line(o)}")
        idx += 1

    # For final monthly list, exclude deleted and removed members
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
        logger.info(f"Admin command '{func.__name__}' called in chat {update.effective_chat.id} (type: {update.effective_chat.type})")
        # Allow commands in private chat with the bot OR in the configured group
        if update.effective_chat.type != "private" and update.effective_chat.id != GROUP_ID:
            logger.info(f"Command blocked - wrong chat (expected {GROUP_ID} or private)")
            return

        user = update.effective_user
        uid = user.id if user else None
        logger.info(f"User ID: {uid}, Admin ID: {ADMIN_TELE_ID}")
        if uid == ADMIN_TELE_ID:
            logger.info(f"Admin authorization successful - executing {func.__name__}")
            return await func(update, context, *args, **kwargs)
        else:
            logger.info(f"User {uid} not authorized (admin is {ADMIN_TELE_ID})")
            await update.message.reply_text("Only the configured admin can use this command.")
            return
    return wrapped


def parse_username_arg(arg: str) -> str:
    # Accept "@username" or "username"
    return arg.lstrip("@")


def get_userid_from_mention_or_reply(arg: Optional[str], update: Update, context: ContextTypes.DEFAULT_TYPE) -> Optional[int]:
    """
    If arg provided as @username, try to resolve via get_chat or local member list.
    If command used in reply, extract from reply_to_message.from_user.
    Otherwise, return None.
    """
    if arg:
        username = parse_username_arg(arg)
        # try local lookup from DB
        try:
            result = supabase.table("members").select("user_id").eq("username", username).maybe_single().execute()
            if result and result.data:
                return result.data["user_id"]
        except Exception as e:
            logger.error(f"Error looking up user by username: {e}", exc_info=True)
        return None
    else:
        # check if reply
        if update.message and update.message.reply_to_message:
            return update.message.reply_to_message.from_user.id
        return None


# -------------------------
# Command handlers
# -------------------------
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Participation tracker is running.")


async def myid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the user their Telegram user ID and thread info"""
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
            f"• Roll of Keys: {ROLL_OF_KEYS_TOPIC_ID}\n"
            f"• Courtyard: {COURTYARD_TOPIC_ID}\n"
            f"• Sorting Chamber: {SORTING_CHAMBER_TOPIC_ID}"
        )


@admin_only
async def commands_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show all available commands"""
    commands_text = """📋 Available Commands:

Member Management:
/addmember @username - Add member alphabetically
/addnew @username - Add member with 💎
/delmember @username - Move to deleted section
/remove @username REASON - Move to removed section with reason

Participation Marks:
/rc @username - Add/change 💎 (Rare Content)
/delrc @username - Remove 💎
/cp @username - Add/change 💬 (Chat Participation)
/delcp @username - Remove 💬
/pcr @username - Add/change ⏳ (Pending Review)
/delpcr @username - Remove ⏳
/pc @username - Add/change 🕒 (Pending Chat)
/delpc @username - Remove 🕒
/np @username - Force ❌ (No Participation)
/reject @username - Add ⚪ (Rejected Content)

Gifts & Notes:
/gift @username # - Add # gift months
/delgift @username # - Remove # gift months
/usegift @username - Use one gift month
/note @username - Add 🔔 note
/delnote @username - Remove 🔔 note

Admin & Special:
/admin @username - Add ✅ (exempt from tracking)
/deladmin @username - Remove ✅ (resume tracking)
/probation @username - Add 🟡
/chatcount @username - Check weekly chat counts

Relaunch (Jan 26, 2026):
/init_relaunch - Mark all members as returning + give 🎟️ free month
/check_noncheckin - Manually remove non-checking-in members (Feb 14 deadline)
/checkedin - Show list of all checked-in members
/not_checked_in - Show list of members who haven't checked in yet

List Updates:
/list - Show current participation list
/force - Update list immediately (posts to group)
/final - Publish final monthly list
/commands - Show this help"""
    await update.message.reply_text(commands_text)


async def lookup_user_by_username(username: str, context: ContextTypes.DEFAULT_TYPE):
    """
    Lookup user by username. First tries database, then Telegram API.
    Returns tuple of (user_id, first_name, username) or (None, None, None) if not found.
    """
    # First try database lookup
    try:
        result = supabase.table("members").select("user_id, first_name, username").eq("username", username).maybe_single().execute()
        if result and result.data:
            return (result.data["user_id"], result.data["first_name"], result.data["username"])
    except Exception as e:
        logger.error(f"Error looking up user: {e}", exc_info=True)

    # Try Telegram API as fallback
    try:
        chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
        user_id = chat_member.user.id
        first_name = chat_member.user.first_name or ""
        user_username = chat_member.user.username or ""
        # Add to database
        add_member_db(user_id, first_name, user_username)
        return (user_id, first_name, user_username)
    except Exception:
        return (None, None, None)


@admin_only
async def addmember_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /addmember @username  -- adds to members table
    Can also reply to a user's message with /addmember
    """
    user = None

    # Check if replying to a message
    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user = update.message.reply_to_message.from_user
    elif context.args:
        username = parse_username_arg(context.args[0])
        try:
            chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
            user = chat_member.user
        except Exception:
            await update.message.reply_text("Couldn't find that user in the group. Try replying to their message with /addmember instead.")
            return
    else:
        await update.message.reply_text("Usage: /addmember @username OR reply to a user's message with /addmember")
        return

    add_member_db(user.id, user.first_name or "", user.username or "")
    await update.message.reply_text(f"Added {user.first_name} (@{user.username or 'no username'}) to the list.")


@admin_only
async def addnew_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /addnew @username -- adds and gives 💎
    """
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
    # /rc @username or reply to a message
    user_id = None
    first_name = None

    # Check if replying to a message
    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user_id = update.message.reply_to_message.from_user.id
        first_name = update.message.reply_to_message.from_user.first_name
    elif context.args:
        username = parse_username_arg(context.args[0])
        # First try database lookup
        try:
            result = supabase.table("members").select("user_id, first_name").eq("username", username).maybe_single().execute()
            if result and result.data:
                user_id = result.data["user_id"]
                first_name = result.data["first_name"]
            else:
                # Try Telegram API as fallback (continue below)
                pass
        except Exception as e:
            logger.error(f"Error looking up user: {e}", exc_info=True)

        if 'user_id' not in locals():
            # Try Telegram API as fallback
            try:
                chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
                user_id = chat_member.user.id
                first_name = chat_member.user.first_name
                # Add to database
                add_member_db(user_id, first_name or "", username)
            except Exception:
                await update.message.reply_text(f"Couldn't find user @{username}. Make sure they're in the group or reply to one of their messages.")
                return
    else:
        await update.message.reply_text("Usage: /rc @username OR reply to a message with /rc")
        return

    # Giving rare content ends probation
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
    # only remove the diamond if current mark is 💎
    current = get_mark(user_id)
    if current == "💎":
        set_mark(user_id, "❌")
        await update.message.reply_text(f"Removed 💎 from {first_name}.")
    else:
        await update.message.reply_text(f"{first_name} does not have 💎 currently.")


@admin_only
async def cp_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /cp @username
    if not context.args:
        await update.message.reply_text("Usage: /cp @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    # Giving chat participation ends probation
    current_mark = get_mark(user_id)
    set_mark(user_id, "💬")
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
    # /pcr @username -> set ⏳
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
    # /delpcr @username -> remove ⏳ (set to ❌)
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
    # /pc @username -> force set 🕒 pending chat status
    if not context.args:
        await update.message.reply_text("Usage: /pc @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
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
    # /np @username -> force set ❌ (No participation)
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
    # /reject @username -> set ⚪ (submitted but rejected)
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
    # /gift @username 2
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /gift @username <amount>")
        return
    username = parse_username_arg(context.args[0])
    try:
        amount = int(context.args[1])
    except ValueError:
        await update.message.reply_text("Amount must be an integer.")
        return
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    add_gifts(user_id, amount)
    await update.message.reply_text(f"Added {amount} 🎁 to {first_name}.")


@admin_only
async def delgift_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /delgift @username 1
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /delgift @username <amount>")
        return
    username = parse_username_arg(context.args[0])
    try:
        amount = int(context.args[1])
    except ValueError:
        await update.message.reply_text("Amount must be an integer.")
        return
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    add_gifts(user_id, -amount)
    await update.message.reply_text(f"Removed {amount} 🎁 from {first_name}.")


@admin_only
async def note_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /note @username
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
    # /delnote @username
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
    # /usegift @username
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
    # /admin @username -> make permanent check
    # Can also reply to a user's message with /admin
    user = None

    # Check if replying to a message
    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user = update.message.reply_to_message.from_user
    elif context.args:
        username = parse_username_arg(context.args[0])
        try:
            chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
            user = chat_member.user
        except Exception:
            await update.message.reply_text("Couldn't find that user in the group. Try replying to their message with /admin instead.")
            return
    else:
        await update.message.reply_text("Usage: /admin @username OR reply to a user's message with /admin")
        return

    add_member_db(user.id, user.first_name or "", user.username or "")
    add_admin(user.id)
    set_mark(user.id, "✅")
    await update.message.reply_text(f"{user.first_name} is now admin (✅).")


@admin_only
async def del_admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /del admin @username
    if not context.args:
        await update.message.reply_text("Usage: /del_admin @username")
        return
    username = parse_username_arg(context.args[0])
    user_id, first_name, _ = await lookup_user_by_username(username, context)
    if not user_id:
        await update.message.reply_text(f"Couldn't find user @{username}.")
        return
    remove_admin(user_id)
    # start tracking them again
    set_mark(user_id, "❌")
    await update.message.reply_text(f"{first_name} is no longer admin. Tracking resumed.")


@admin_only
async def probation_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /probation @username or reply to a message
    user_id = None
    first_name = None

    # Check if replying to a message
    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        user_id = update.message.reply_to_message.from_user.id
        first_name = update.message.reply_to_message.from_user.first_name
    elif context.args:
        username = parse_username_arg(context.args[0])
        # First try database lookup
        try:
            result = supabase.table("members").select("user_id, first_name").eq("username", username).maybe_single().execute()
            if result and result.data:
                user_id = result.data["user_id"]
                first_name = result.data["first_name"]
            else:
                # Try Telegram API as fallback (continue below)
                pass
        except Exception as e:
            logger.error(f"Error looking up user: {e}", exc_info=True)

        if 'user_id' not in locals():
            # Try Telegram API as fallback
            try:
                chat_member = await context.bot.get_chat_member(GROUP_ID, f"@{username}")
                user_id = chat_member.user.id
                first_name = chat_member.user.first_name
                # Add to database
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
async def init_relaunch_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Initialize relaunch: mark all current members as returning and give free month"""
    try:
        members = list_all_members()
        updated_count = 0

        for member in members:
            user_id = member["user_id"]
            # Skip admins and already-removed members
            if member.get("is_admin") or member.get("deleted") or member.get("removed_reason"):
                continue

            # Mark as returning member
            mark_as_returning(user_id)
            # Give free month (🎟️) for February
            set_mark(user_id, "🎟️")
            # Increment gift count (previous gifts carry over)
            add_gifts(user_id, 1)
            updated_count += 1

        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            message_thread_id=update.message.message_thread_id if update.message else None,
            text=f"✅ Relaunch initialized!\n"
                 f"• {updated_count} members marked as returning\n"
                 f"• All given 🎟️ free month for February\n"
                 f"• Returning members must say 'Present' by February 14, 2026"
        )
    except Exception as e:
        logger.error(f"Error initializing relaunch: {e}", exc_info=True)
        try:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text=f"❌ Error initializing relaunch: {str(e)}"
            )
        except Exception:
            pass


@admin_only
async def check_noncheckin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manually remove non-checking-in members by deadline"""
    try:
        removed_names = mark_non_checkin_for_removal(datetime.now(tz))
        if removed_names:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text=f"✅ Removed {len(removed_names)} non-checking-in members:\n" +
                     ", ".join(removed_names)
            )
        else:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text="✅ No non-checking-in members to remove. All returning members have checked in!"
            )
    except Exception as e:
        logger.error(f"Error checking non-checking-in members: {e}", exc_info=True)
        try:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text=f"❌ Error: {str(e)}"
            )
        except Exception:
            pass


@admin_only
async def checkedin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show list of all members who have checked in for relaunch"""
    logger.info(f"/checkedin command called by user {update.effective_user.id if update.effective_user else 'unknown'}")
    try:
        # Query members who are returning and have checked in
        logger.info("Querying database for checked-in members...")
        response = supabase.table("members").select("user_id, first_name, username").eq("returning_member", True).eq("checked_in", True).order("first_name").execute()
        logger.info(f"Query result: {len(response.data) if response.data else 0} members found")

        if not response.data:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text="📋 No members have checked in yet."
            )
            return

        # Format the list
        checked_in_list = []
        for member in response.data:
            name = member["first_name"]
            username = member.get("username", "")
            if username:
                checked_in_list.append(f"• {name} (@{username})")
            else:
                checked_in_list.append(f"• {name}")

        message_text = f"✅ Checked In Members ({len(response.data)}):\n\n" + "\n".join(checked_in_list)

        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            message_thread_id=update.message.message_thread_id if update.message else None,
            text=message_text
        )
    except Exception as e:
        logger.error(f"Error listing checked-in members: {e}", exc_info=True)
        try:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text=f"❌ Error: {str(e)}"
            )
        except Exception:
            pass


@admin_only
async def not_checked_in_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show list of all returning members who have NOT checked in yet"""
    logger.info(f"/not_checked_in command called by user {update.effective_user.id if update.effective_user else 'unknown'}")
    try:
        # Query members who are returning but have NOT checked in
        logger.info("Querying database for non-checked-in members...")
        response = supabase.table("members").select("user_id, first_name, username").eq("returning_member", True).eq("checked_in", False).eq("deleted", False).eq("removed_reason", "").order("first_name").execute()
        logger.info(f"Query result: {len(response.data) if response.data else 0} members found")

        if not response.data:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text="✅ All returning members have checked in!"
            )
            return

        # Format the list
        not_checked_in_list = []
        for member in response.data:
            name = member["first_name"]
            username = member.get("username", "")
            if username:
                not_checked_in_list.append(f"• {name} (@{username})")
            else:
                not_checked_in_list.append(f"• {name}")

        message_text = f"⏳ Not Checked In Yet ({len(response.data)}):\n\n" + "\n".join(not_checked_in_list)
        message_text += f"\n\n⚠️ Deadline: February 14, 2026"

        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            message_thread_id=update.message.message_thread_id if update.message else None,
            text=message_text
        )
    except Exception as e:
        logger.error(f"Error listing non-checked-in members: {e}", exc_info=True)
        try:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                message_thread_id=update.message.message_thread_id if update.message else None,
                text=f"❌ Error: {str(e)}"
            )
        except Exception:
            pass


@admin_only
async def chatcount_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /chatcount @username -> show weekly chat counts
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
    # Command to fix admin marks
    try:
        # Get all admins
        admins = supabase.table("members").select("user_id, first_name").eq("is_admin", True).execute()

        # Set all admins to ✅
        for admin in admins.data:
            admin_id = admin["user_id"]
            mark_result = supabase.table("marks").select("user_id").eq("user_id", admin_id).maybe_single().execute()
            if mark_result and mark_result.data:
                supabase.table("marks").update({"mark": "✅", "pending_review": False}).eq("user_id", admin_id).execute()
            elif mark_result:
                supabase.table("marks").insert({"user_id": admin_id, "mark": "✅", "pending_review": False}).execute()

        admin_names = ", ".join([a["first_name"] for a in admins.data])
        await update.message.reply_text(f"✅ Fixed admin marks for: {admin_names}\n\nAll admins now have ✅ and will be protected from tracking.")
    except Exception as e:
        logger.error(f"Error fixing admin marks: {e}")
        await update.message.reply_text(f"Error fixing admin marks: {str(e)}")


@admin_only
async def delmember_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /delmember @username -> mark as deleted (move to bottom and cross name)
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
async def addmember_cmd_alias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # alias /addmember used earlier; keep name consistent
    await addmember_cmd(update, context)


@admin_only
async def remove_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /remove @username REASON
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
    """Manually trigger a monthly reset - resets all marks to ❌ and clears weekly counts"""
    try:
        now = datetime.now(tz)
        year = now.year
        month = now.month

        # Reset all members to red X
        reset_monthly(year, month)

        # Post new month's list (exclude deleted and removed members)
        txt = build_participation_text(year, month, exclude_deleted_removed=True)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)

        await update.message.reply_text(f"✅ Monthly reset complete for {month}/{year}. All members reset to ❌. New month's list posted.")
    except Exception as e:
        logger.error(f"Error in reset_month command: {e}", exc_info=True)
        await update.message.reply_text(f"❌ Error during reset: {str(e)}")


@admin_only
async def list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the current participation list"""
    try:
        now = datetime.now(tz)
        txt = build_participation_text(now.year, now.month, exclude_deleted_removed=True)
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
        now = datetime.now(tz)
        txt = build_participation_text(now.year, now.month, exclude_deleted_removed=True)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
        await update.message.reply_text("Posted the participation list now.")
    except Exception as e:
        logger.error(f"Error in force command: {e}", exc_info=True)
        await update.message.reply_text(f"Error posting list: {str(e)}")


@admin_only
async def edit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Enter edit mode for a specific month's final list"""
    if not context.args:
        await update.message.reply_text("Usage: /edit YYYY-MM (e.g., /edit 2025-11)")
        return

    try:
        year_month = context.args[0]
        year, month = map(int, year_month.split('-'))

        # Store edit mode state
        set_bot_state("edit_mode", "true")
        set_bot_state("edit_year", str(year))
        set_bot_state("edit_month", str(month))

        await update.message.reply_text(f"Edit mode enabled for {date(year, month, 1).strftime('%B %Y')}. Use your normal commands to make changes. When done, use /final {year_month} to finalize and post.")
    except Exception as e:
        logger.error(f"Error in edit command: {e}", exc_info=True)
        await update.message.reply_text(f"Error setting edit mode: {str(e)}")


def cleanup_deleted_removed_members():
    """
    Permanently delete members marked as deleted or removed from the database.
    This should be called after the final list is posted.
    Returns the count of members deleted.
    """
    try:
        # Get all deleted and removed members
        deleted_members = supabase.table("members").select("user_id, first_name").eq("deleted", True).execute()
        removed_members = supabase.table("members").select("user_id, first_name").neq("removed_reason", "").execute()

        deleted_count = len(deleted_members.data) if deleted_members.data else 0
        removed_count = len(removed_members.data) if removed_members.data else 0

        # Delete all deleted members
        if deleted_members.data:
            for member in deleted_members.data:
                user_id = member["user_id"]
                # Delete from marks table
                supabase.table("marks").delete().eq("user_id", user_id).execute()
                # Delete from weekly_counts table
                supabase.table("weekly_counts").delete().eq("user_id", user_id).execute()
                # Delete from members table
                supabase.table("members").delete().eq("user_id", user_id).execute()

        # Delete all removed members
        if removed_members.data:
            for member in removed_members.data:
                user_id = member["user_id"]
                # Delete from marks table
                supabase.table("marks").delete().eq("user_id", user_id).execute()
                # Delete from weekly_counts table
                supabase.table("weekly_counts").delete().eq("user_id", user_id).execute()
                # Delete from members table
                supabase.table("members").delete().eq("user_id", user_id).execute()

        logger.info(f"Cleaned up {deleted_count} deleted members and {removed_count} removed members")
        return deleted_count + removed_count
    except Exception as e:
        logger.error(f"Error cleaning up deleted/removed members: {e}", exc_info=True)
        return 0


@admin_only
async def final_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Finalize the list for a specific month in edit mode"""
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

        # Verify we're finalizing the correct month
        edit_year = int(get_bot_state("edit_year"))
        edit_month = int(get_bot_state("edit_month"))

        if year != edit_year or month != edit_month:
            await update.message.reply_text(f"Month mismatch. Currently editing {date(edit_year, edit_month, 1).strftime('%B %Y')}")
            return

        # Remove non-participants (except admins, deleted, already removed, and probation)
        members = list_all_members()
        for m in members:
            if m["is_admin"]:
                continue
            if m["deleted"]:
                continue
            if m["removed_reason"]:
                continue
            mark = get_mark(m["user_id"])
            if mark not in ("💎", "💬", "🎟️", "🟡", "🟡💎", "🟡💬"):
                remove_member_reason(m["user_id"], "Did not participate (final removal)")

        # Build and post final list (including all deleted and removed members)
        txt = build_participation_text(year, month, exclude_deleted_removed=False)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)

        # Clean up deleted and removed members from database
        cleanup_count = cleanup_deleted_removed_members()

        # Clear edit mode
        set_bot_state("edit_mode", "false")
        set_bot_state("edit_year", "")
        set_bot_state("edit_month", "")

        await update.message.reply_text(f"Final list posted and non-participants moved to Removed Members. Edit mode disabled. Cleaned up {cleanup_count} deleted/removed members from database.")
    except Exception as e:
        logger.error(f"Error in final command: {e}", exc_info=True)
        await update.message.reply_text(f"Error posting final list: {str(e)}")


# -------------------------
# Message handler: track messages in group + sorting chamber submissions
# -------------------------
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg:
        return
    chat = msg.chat
    logger.info(f"Received message in chat {chat.id}, thread {msg.message_thread_id if msg.message_thread_id else 'None'}")
    if chat.id != GROUP_ID:
        logger.info(f"Ignoring message - wrong chat (expected {GROUP_ID})")
        return  # only monitor the configured group
    user = msg.from_user
    if not user:
        return
    # Ignore bots and Telegram system accounts
    if user.is_bot or user.username == "GroupAnonymousBot":
        logger.info(f"Ignoring message - from bot or system account")
        return
    logger.info(f"Processing message from user {user.id} ({user.first_name})")
    # ensure member exists in DB
    add_member_db(user.id, user.first_name or "", user.username or "")

    # Check for "Present" check-in from returning members in The Courtyard
    if msg.message_thread_id == COURTYARD_TOPIC_ID and msg.text:
        msg_text = msg.text.strip().lower()
        logger.info(f"Message in Courtyard from {user.id} ({user.first_name}): '{msg_text}'")
        # Match "present" with optional punctuation (present, present!, present., etc.)
        if msg_text.rstrip('!.?,;') == "present":
            logger.info(f"User {user.id} ({user.first_name}) said 'Present' - checking status...")

            # Check if deadline has passed (February 14, 2026)
            now = datetime.now(tz)
            if now > RELAUNCH_CHECKIN_DEADLINE:
                logger.info(f"Check-in deadline has passed. Current time: {now}, Deadline: {deadline}")
                return

            # Ensure member exists in DB before checking status
            member_info = get_member_info(user.id)
            logger.info(f"Member info for {user.id}: {member_info}")
            if not member_info:
                # Member doesn't exist, might be a new member or db error
                logger.warning(f"User {user.id} said 'Present' but doesn't exist in database after add_member_db call")
                # Try to fetch fresh info after ensuring member was added
                member_info = get_member_info(user.id)
                logger.info(f"Member info after retry for {user.id}: {member_info}")

            if member_info and member_info.get("returning_member") and not member_info.get("checked_in"):
                logger.info(f"Checking in returning member {user.id} ({user.first_name})")
                check_in_member(user.id)
                await context.bot.send_message(
                    GROUP_ID,
                    f"Welcome back, {user.first_name}! ✅ Checked in for relaunch.",
                    message_thread_id=COURTYARD_TOPIC_ID
                )
            else:
                logger.info(f"User {user.id} not eligible for check-in. Returning: {member_info.get('returning_member') if member_info else None}, Checked in: {member_info.get('checked_in') if member_info else None}")
                return

    # If user posts media in the Sorting Chamber topic -> treat as submission
    if msg.message_thread_id == SORTING_CHAMBER_TOPIC_ID:
        logger.info(f"Message detected in Sorting Chamber from {user.first_name} (@{user.username or 'none'}) - User ID: {user.id}, Thread ID: {msg.message_thread_id}")

        # Check if message contains actual media content (photos, videos, documents, or media group)
        has_media = (
            msg.photo or
            msg.video or
            msg.document or
            msg.audio or
            msg.voice or
            msg.video_note or
            msg.media_group_id  # Album/media group
        )

        logger.info(f"Media detected: {has_media} (photo={bool(msg.photo)}, video={bool(msg.video)}, document={bool(msg.document)}, audio={bool(msg.audio)}, voice={bool(msg.voice)}, video_note={bool(msg.video_note)}, media_group={bool(msg.media_group_id)})")

        if has_media:
            # Only notify if not already pending review
            already_pending = get_pending_review(user.id)
            logger.info(f"User {user.first_name} already pending review: {already_pending}")

            if not already_pending:
                # set ⏳ and mark pending_review true
                logger.info(f"Setting pending review for {user.first_name} (@{user.username or 'none'})")
                set_mark(user.id, "⏳")
                set_pending_review(user.id, True)
                # notify admin (DM the admin)
                try:
                    await context.bot.send_message(ADMIN_TELE_ID, f"Submission from {user.first_name} (@{user.username or 'none'}) needs review. User ID: {user.id}")
                    logger.info(f"Admin notified about submission from {user.first_name}")
                except Exception:
                    logger.exception("Could not notify admin.")
        else:
            logger.info(f"Message in Sorting Chamber has no media content (text only or other type)")
    # Track weekly counts for chat participation (only from The Courtyard thread and non-bot)
    if user.is_bot:
        return
    # Only count messages from The Courtyard thread (ID 102) for chat participation
    if msg.message_thread_id != COURTYARD_TOPIC_ID:
        return

    # Don't track admins at all
    info = get_member_info(user.id)
    if info and info.get("is_admin"):
        return

    # Ensure member exists before tracking weekly counts (foreign key constraint)
    if not info:
        # Try adding the member again in case the first attempt failed
        logger.warning(f"User {user.id} not found in database after add_member_db. Retrying...")
        add_member_db(user.id, user.first_name or "", user.username or "")
        # Check again
        info = get_member_info(user.id)
        if not info:
            logger.error(f"Cannot track weekly count for user {user.id} ({user.first_name} @{user.username or 'none'}) - member still not in database after retry")
            return

    now = datetime.now(tz)

    # Don't track messages during relaunch period (before March 1, 2026)
    if now < RELAUNCH_PERIOD_END:
        logger.info(f"Skipping message tracking during relaunch period. Current time: {now}, Tracking starts: {RELAUNCH_PERIOD_END}")
        return

    add_week_count(user.id, now)

    # Check if user currently has ❌ (no participation) and change to 🕒 (pending chat)
    current_mark = get_mark(user.id)
    if current_mark == "❌":
        set_mark(user.id, "🕒")

    # After incrementing count, check whether this makes the user qualify for 💬 automatically
    # Also allow users with ⏳ (pending review) to get 💬 so they have a fallback
    y = now.isocalendar()[0]
    # Determine month currently being tracked: if we are in a month, it's now.month
    month = now.month
    if all_weeks_satisfied_for_user(user.id, now.year, month):
        # promote to 💬 automatically if they have ❌, 🕒, or ⏳
        if current_mark in ("❌", "🕒", "⏳"):
            set_mark(user.id, "💬")
            await context.bot.send_message(GROUP_ID, f"Auto-updated {user.first_name} to 💬 — satisfied weekly chat requirement.", message_thread_id=COURTYARD_TOPIC_ID)


# -------------------------
# Scheduler jobs: weekly, pre-final, monthly reset + final at midnight
# -------------------------
async def post_weekly(context):
    try:
        now = datetime.now(tz)

        # Don't run during relaunch period (before March 1, 2026)
        if now < RELAUNCH_PERIOD_END:
            logger.info(f"Skipping weekly post during relaunch period. Current time: {now}, Tracking starts: {RELAUNCH_PERIOD_END}")
            return

        txt = build_participation_text(now.year, now.month, exclude_deleted_removed=True)

        # Get the stored message ID for this month
        current_message_id = get_bot_state(f"weekly_msg_{now.year}_{now.month}")

        if current_message_id:
            # Edit the existing message
            try:
                if len(txt) > 4096:
                    # If text is too long, we need to send new message (can't edit to multiple messages)
                    chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
                    for chunk in chunks:
                        await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
                else:
                    await context.bot.edit_message_text(
                        chat_id=GROUP_ID,
                        message_id=int(current_message_id),
                        text=txt,
                        message_thread_id=ROLL_OF_KEYS_TOPIC_ID
                    )
            except Exception as edit_error:
                logger.error(f"Error editing message, posting new: {edit_error}", exc_info=True)
                # If edit fails, post new message
                if len(txt) > 4096:
                    chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
                    for chunk in chunks:
                        msg = await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
                else:
                    msg = await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
                    set_bot_state(f"weekly_msg_{now.year}_{now.month}", str(msg.message_id))
        else:
            # Post new message and store its ID
            if len(txt) > 4096:
                chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
                for chunk in chunks:
                    msg = await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
            else:
                msg = await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
                set_bot_state(f"weekly_msg_{now.year}_{now.month}", str(msg.message_id))
    except Exception as e:
        logger.error(f"Error posting weekly update: {e}", exc_info=True)


def first_of_next_month(dt: date) -> date:
    if dt.month == 12:
        return date(dt.year + 1, 1, 1)
    else:
        return date(dt.year, dt.month + 1, 1)


def find_pre_final_monday(now: date) -> Optional[date]:
    """
    Find the Monday that is the last Monday such that there are at least 7 days between it and the first
    day of the next month. This matches the description: "pre-final list on the last Monday with a full 7 days before the new month starts"
    """
    next_month_start = first_of_next_month(now)
    # Examine Mondays in the previous 21 days to find the last Monday satisfying condition
    candidate = next_month_start - timedelta(days=1)
    # Move back to last Monday before next_month_start (i.e., candidate.weekday() == 0 means Monday)
    # We'll search back up to 21 days
    for delta in range(0, 22):
        d = next_month_start - timedelta(days=delta)
        if d.weekday() == 0:  # Monday
            # requires (next_month_start - d).days >= 7
            if (next_month_start - d).days >= 7:
                return d
    return None


async def post_pre_final(context):
    try:
        now = datetime.now(tz)

        # Don't run during relaunch period (before March 1, 2026)
        if now < RELAUNCH_PERIOD_END:
            logger.info(f"Skipping pre-final post during relaunch period. Current time: {now}, Tracking starts: {RELAUNCH_PERIOD_END}")
            return

        txt = build_participation_text(now.year, now.month, exclude_deleted_removed=True)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
    except Exception as e:
        logger.error(f"Error posting pre-final update: {e}", exc_info=True)


async def post_monthly_final(context):
    """Post the final participation list at 23:59 on the last day of the month"""
    try:
        now = datetime.now(tz)

        # Don't run during relaunch period (before March 1, 2026)
        if now < RELAUNCH_PERIOD_END:
            logger.info(f"Skipping monthly final during relaunch period. Current time: {now}, Tracking starts: {RELAUNCH_PERIOD_END}")
            return

        year = now.year
        month = now.month

        # Remove non-participants before posting final list
        members = list_all_members()
        for m in members:
            if m["is_admin"]:
                continue
            if m["deleted"]:
                continue
            if m["removed_reason"]:
                continue
            mark = get_mark(m["user_id"])
            if mark not in ("💎", "💬", "🎟️", "🟡", "🟡💎", "🟡💬"):
                remove_member_reason(m["user_id"], "Did not participate (final removal)")

        # Post final list (including all deleted and removed members)
        txt = build_participation_text(year, month, exclude_deleted_removed=False)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)

        try:
            await context.bot.send_message(ADMIN_TELE_ID, f"Final participation posted for {year}-{month}.")
        except Exception:
            logger.exception("Could not notify admin about final post.")
    except Exception as e:
        logger.error(f"Error in monthly final: {e}", exc_info=True)


async def monthly_reset(context):
    """Reset all marks to red X at 06:30 on the 1st day of the month and post new month's list"""
    try:
        now = datetime.now(tz)

        # Don't run during relaunch period (before March 1, 2026)
        if now < RELAUNCH_PERIOD_END:
            logger.info(f"Skipping monthly reset during relaunch period. Current time: {now}, Tracking starts: {RELAUNCH_PERIOD_END}")
            return

        year = now.year
        month = now.month

        # Reset all members to red X
        reset_monthly(year, month)

        # Post new month's list (exclude deleted and removed members)
        txt = build_participation_text(year, month, exclude_deleted_removed=True)
        if len(txt) > 4096:
            chunks = [txt[i:i+4096] for i in range(0, len(txt), 4096)]
            for chunk in chunks:
                await context.bot.send_message(GROUP_ID, chunk, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)
        else:
            await context.bot.send_message(GROUP_ID, txt, message_thread_id=ROLL_OF_KEYS_TOPIC_ID)

        try:
            await context.bot.send_message(ADMIN_TELE_ID, f"Monthly data reset for {month}/{year}. All members reset to ❌. New month's list posted.")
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
        if self.path == '/health':
            self.send_response(200)
            self.send_header('Content-type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'OK')
        else:
            self.send_response(404)
            self.end_headers()

    def do_HEAD(self):
        # Handle HEAD requests for health checks (Render uses HEAD for monitoring)
        if self.path == '/health' or self.path == '/':
            self.send_response(200)
            self.send_header('Content-type', 'text/plain')
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == f'/{BOT_TOKEN}':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)

            try:
                update_data = json.loads(post_data.decode('utf-8'))
                update = Update.de_json(update_data, webhook_app.bot)

                # Process update asynchronously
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
        logger.info(f"Webhook request: {format % args}")

def start_webhook_server(port=8080):
    server = HTTPServer(('0.0.0.0', port), WebhookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=False)
    thread.start()
    return server

# -------------------------
# Application startup: register handlers and scheduler
# -------------------------
async def main():
    global webhook_app, webhook_loop

    # Database now in Supabase - no local init needed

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
    app.add_handler(CommandHandler("admin", admin_cmd))
    # mapping `/del admin` user asked; here we register alias /del_admin
    app.add_handler(CommandHandler("deladmin", del_admin_cmd))
    app.add_handler(CommandHandler("probation", probation_cmd))
    app.add_handler(CommandHandler("chatcount", chatcount_cmd))
    app.add_handler(CommandHandler("fix_admins", fix_admins_cmd))
    app.add_handler(CommandHandler("delmember", delmember_cmd))
    app.add_handler(CommandHandler("addmember", addmember_cmd_alias))
    app.add_handler(CommandHandler("remove", remove_cmd))
    app.add_handler(CommandHandler("reset_month", reset_month_cmd))
    app.add_handler(CommandHandler("list", list_cmd))
    app.add_handler(CommandHandler("force", force_cmd))
    app.add_handler(CommandHandler("edit", edit_cmd))
    app.add_handler(CommandHandler("final", final_cmd))
    app.add_handler(CommandHandler("init_relaunch", init_relaunch_cmd))
    app.add_handler(CommandHandler("check_noncheckin", check_noncheckin_cmd))
    app.add_handler(CommandHandler("checkedin", checkedin_cmd))
    app.add_handler(CommandHandler("not_checked_in", not_checked_in_cmd))

    # Catch messages in the group
    app.add_handler(MessageHandler(filters.Chat(GROUP_ID) & (~filters.COMMAND), message_handler))

    # Scheduler
    scheduler = AsyncIOScheduler(timezone=tz)

    # Weekly post: schedule once a week (every Monday at configured hour)
    async def weekly_job():
        await post_weekly(app)

    scheduler.add_job(
        weekly_job,
        trigger=CronTrigger(day_of_week="mon", hour=WEEKLY_POST_HOUR, minute=WEEKLY_POST_MINUTE, timezone=tz),
        id="weekly_post",
    )

    # Pre-final: we cannot express "last Monday with 7 days before month" as a simple cron;
    # we schedule a job every Monday that checks the condition and posts only if the Monday is the pre-final.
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

    # Final posting at 23:59 on the last day of the month
    async def monthly_final_job():
        await post_monthly_final(app)

    scheduler.add_job(
        monthly_final_job,
        trigger=CronTrigger(day="last", hour=23, minute=59, timezone=tz),
        id="monthly_final",
    )

    # Monthly reset at 06:30 on the 1st
    async def monthly_reset_job():
        await monthly_reset(app)

    scheduler.add_job(
        monthly_reset_job,
        trigger=CronTrigger(day="1", hour=6, minute=30, timezone=tz),
        id="monthly_reset",
    )

    # February 15, 2026 cleanup: Remove non-checking-in returning members (deadline was Feb 14)
    async def february_cleanup_job():
        try:
            now = datetime.now(tz)
            # Only run on February 15, 2026
            if now.year == 2026 and now.month == 2 and now.day == 15:
                removed_names = mark_non_checkin_for_removal(now)
                if removed_names:
                    msg = f"🔔 Relaunch deadline passed (Feb 14).\n\nRemoved {len(removed_names)} non-checking-in members:\n" + ", ".join(removed_names)
                else:
                    msg = "✅ Relaunch deadline passed (Feb 14). All returning members have checked in!"
                await app.bot.send_message(ADMIN_TELE_ID, msg)
        except Exception as e:
            logger.error(f"Error in february cleanup job: {e}", exc_info=True)

    scheduler.add_job(
        february_cleanup_job,
        trigger=CronTrigger(month="2", day="15", hour=6, minute=30, timezone=tz),
        id="february_cleanup",
    )

    scheduler.start()

    # Get webhook URL from environment or construct it
    port = int(os.environ.get('PORT', 8080))
    webhook_url = os.environ.get('WEBHOOK_URL')

    if not webhook_url:
        logger.error("WEBHOOK_URL not set in environment variables")
        raise RuntimeError("Please set WEBHOOK_URL environment variable")

    # Delete any existing webhook and set new one
    await app.bot.delete_webhook(drop_pending_updates=True)
    webhook_path = f"{webhook_url}/{BOT_TOKEN}"
    await app.bot.set_webhook(url=webhook_path, allowed_updates=Update.ALL_TYPES)
    logger.info(f"Webhook set to: {webhook_path}")

    # Initialize the application
    await app.initialize()
    await app.start()

    # Start webhook server
    start_webhook_server(port)
    logger.info(f"Webhook server started on port {port}")

    # Keep the app running
    logger.info("Bot is running with webhooks...")

    # Run forever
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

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
import httpx
from urllib.parse import urlparse, parse_qs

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

# -------------------------
# Logging
# -------------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# -------------------------
# Supabase
# -------------------------
SUPABASE_URL = os.environ.get("VITE_SUPABASE_URL") or os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
if not SUPABASE_URL:
    raise RuntimeError("Please set SUPABASE_URL in environment")
if not SUPABASE_SERVICE_KEY:
    raise RuntimeError("P
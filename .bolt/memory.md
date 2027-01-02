# Project memory

## Product intent & audience

- Telegram webhook-based bot tracking monthly member participation; members post content to earn marks, reset monthly.
- Audience: community members who post rare content or chat to be counted each month.

## Brand personality & voice

- Direct, practical bot messages: what changed and what action is needed.
- Emoji shorthand for participation states (❌ no participation, 💎 rare content, 💬 chat, 🕒 chat pending).
- Auto-promotions (🕒→💬) are silent — no announcement; change only shows on the participation list.

## Visual design & UX direction

- Participation communicated via simple emoji marks (❌, 💎, 💬, 🕒); no UI beyond message formatting.
- `/list`, the pre-final Monday post, and the final monthly post include removed members (with reasons) and deleted members at the bottom; ordinary weekly participation-thread posts stay active-members-only.

## Decisions, constraints & rationale

- **Monthly reset:** 6:30 AM on the 1st (Eastern time); marks reset to ❌. Timestamp per mark; reset skips marks earned at/after midnight on the 1st.
- **Removal flow:** Removal reason stored with timestamp; `/list` surfaces removed/deleted members with reasons.
- **Pre-final Monday post:** Separate scheduled job from `/list`; includes removed (with reasons) and deleted members. Deployed via `participation.py` pushed to GitHub (Render auto-deploys). Only the last-Monday post includes removed members; earlier weekly posts don't.
- **Infrastructure:** Render (auto-deploys from GitHub push), Supabase DB in the bot's own Supabase project. `render.yaml` in repo; secrets only in Render env vars, never committed.
- **Repo:** GitHub `FrontGateTacker` (notmyemailyet123-bit), public. Live URL: `frontgatetacker.onrender.com`.
- **Codebase (audit-verified):** 33 admin commands locked to admin; webhook secret-token verification; webhook path/token removed from logs; full Telegram request URLs silenced; dependencies pinned; no injection/forgery paths.
- **Residual risk:** Bot token appeared live in Render logs before URL silencing — rotation via @BotFather still pending.
- **Operations:** APScheduler heartbeat pings `/health` every 5 min (HTTP 200 verified); webhook receives HEAD pings; ~1/sec Supabase REST calls are normal.
- **`@everyone` bulk commands:** `/gift @everyone 1` grants gift months to every active member (skips deleted/removed); `/delgift @everyone 1` reverses it.
- **Chat promotion bug (fixed):** Original check counted not-yet-started weeks, blocking qualification until month's end. Fixed to count only started weeks.
- **Cross-month week bug (fixed):** First days of a month can fall in the prior month's ISO week (e.g., Jan 1–3 in week 53), whose counts were earned in December — day-one chatters were auto-promoted to 💬. Fix: chat qualification counts only weeks that *start* inside the current month. `/delcp @username` revokes an erroneously granted 💬 and excludes it from the two-month chat limit.
- **Two-consecutive-month chat limit:** If 💬 earned in both previous two months, 🕒/💬 blocked (auto-promotion skipped; `/cp`/`/pc` refuse with explanation). One-of-two months allowed. **Caveat:** history recording is recent — Nov/Dec 💬 history unknown; nobody blocked in January unless manually flagged.

## Open questions & assumptions

- Exact DB schema beyond `members`, `marks`, `weekly_counts` not directly inspected.
- Whether other scheduled jobs need timestamp-awareness like the reset is unexplored.
- Bot token rotation via @BotFather pending; after rotating, update BOT_TOKEN in Render env vars.
- Deployment status of recent fixes (silent promotion, log silencing, gift @everyone, both chat-promotion fixes) unconfirmed — user must push `participation.py` to GitHub manually.
- Whether the 4 members who received 💬 on day one had it revoked with `/delcp` is unconfirmed.
- Which members used 💬 in both November and December (manual blocking needed for January).
- If Render runs two bot instances simultaneously they'd conflict over Telegram deliveries — old service should be deleted after recreation (duplicate existence unverified).
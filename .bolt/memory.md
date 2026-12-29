# Project memory

## Product intent & audience

- Telegram webhook-based bot tracking monthly member participation; members post content to earn marks, reset monthly.
- Audience: community members who post rare content or chat to be counted each month.

## Brand personality & voice

- Direct, practical bot messages: what changed and what action is needed.
- Emoji shorthand for participation states (❌ no participation, 💎 rare content, 💬 chat, 🕒 chat pending).
- Auto-promotions (🕒→💬) are now silent — no announcement message in chat; the change only shows on the participation list.

## Visual design & UX direction

- Participation communicated via simple emoji marks (❌, 💎, 💬, 🕒); no UI beyond message formatting.
- `/list`, the pre-final Monday post, and the final monthly post all include removed members (with reasons) and deleted members at the bottom; ordinary weekly participation-thread posts stay active-members-only.

## Decisions, constraints & rationale

- **Monthly reset:** Runs 6:30 AM on the 1st (Eastern time); marks reset to ❌. Timestamp per mark; reset skips marks earned at/after midnight on the 1st.
- **Removal flow:** Removing a member stores the removal reason with a timestamp; `/list` surfaces removed/deleted members with reasons.
- **Pre-final Monday post:** Separate scheduled job from `/list`; includes removed members with reasons and deleted members. Must be re-applied/deployed via `participation.py` in GitHub (Render auto-deploys). Only the last-Monday (pre-final) post includes removed members; earlier weekly posts don't.
- **Infrastructure:** Render (auto-deploys from GitHub push), Supabase database in the bot's own Supabase project. `render.yaml` in repo; secrets only in Render env vars, never committed.
- **Repo:** GitHub `FrontGateTacker` (notmyemailyet123-bit), public. Live URL: `frontgatetacker.onrender.com`.
- **Codebase (audit-verified):** 33 admin commands locked to admin; reset's old-week deletion only touches weeks outside current month; webhook secret-token verification added; webhook path/token removed from logs; dependencies pinned; no injection/forgery paths in user input handling.
- **Residual risk:** Bot token has repeatedly appeared in Render logs (httpx logs full Telegram API URLs). Full Telegram request URLs are now silenced in logging, but the token was exposed live — rotation via @BotFather still pending.
- **Operations:** APScheduler heartbeat pings `/health` every 5 minutes (verified working in logs, HTTP 200); webhook receives HEAD pings; Supabase REST calls at ~1/sec per message are normal.
- **`@everyone` bulk commands:** `/gift @everyone 1` grants gift months to every active member (skips deleted/removed); `/delgift @everyone 1` reverses it.
- **Chat promotion bug (fixed):** Monthly qualification check counted chat requirements for weeks that hadn't started yet, blocking qualification until month's end. Now counts only started weeks; silent 🕒→💬 promotion as soon as qualified.
- **Two-consecutive-month chat limit:** Bot records each month a member earns 💬. If 💬 in both previous two months, 🕒/💬 blocked (auto-promotion skipped; `/cp`/`/pc` refuse with explanation). One-of-two months still allowed. **Caveat:** history recording started recently — Nov/Dec 💬 history unknown; nobody blocked in January unless manually flagged.

## Open questions & assumptions

- Database schema details (exact tables/columns beyond `members`, `marks`, `weekly_counts`) not directly inspected.
- Whether other scheduled jobs need timestamp-awareness like the reset is unexplored.
- Bot token rotation via @BotFather not yet done (strongly recommended — token appeared live in logs); after rotating, update BOT_TOKEN in Render env vars.
- Whether the latest changes (silent promotion, log silencing, gift @everyone, chat promotion fix, chat limit) have been pushed to GitHub/deployed — user must copy `participation.py` into GitHub manually; Render auto-deploys.
- Which members used 💬 in both November and December (would need manual blocking for January since history wasn't recorded).
- If Render ever runs two bot instances simultaneously, they'd conflict over Telegram deliveries — old service should be deleted after recreation (unverified whether a duplicate exists).
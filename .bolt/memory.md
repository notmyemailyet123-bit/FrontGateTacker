# Project memory

## Product intent & audience

- Telegram webhook-based bot tracking monthly member participation; members post content to earn marks, reset monthly.
- Audience: community members who post rare content or chat to be counted each month.

## Brand personality & voice

- Direct, practical bot messages: what changed and what action is needed.
- Emoji shorthand for participation states (❌ no participation, 💎 rare content, 💬 chat).

## Visual design & UX direction

- Participation communicated via simple emoji marks (❌, 💎, 💬); no UI beyond message formatting.
- `/list`, the pre-final Monday post, and the final monthly post all include removed members (with reasons) and deleted members at the bottom; ordinary weekly participation-thread posts stay active-members-only.

## Decisions, constraints & rationale

- **Monthly reset:** Runs 6:30 AM on the 1st (Eastern time); marks reset to ❌. Timestamp per mark; reset skips marks earned at/after midnight on the 1st (verified in audit).
- **Removal flow:** Removing a member stores the removal reason with a timestamp; `/list` surfaces removed/deleted members with reasons.
- **Pre-final Monday post:** Separate scheduled job from `/list`; originally active-members-only, now updated to include removed members with reasons and deleted members — must be re-applied/deployed via `participation.py` in GitHub (Render auto-deploys). Only the last-Monday (pre-final) post includes removed members; earlier weekly posts don't.
- **Infrastructure:** Deployed on Render (auto-deploys from GitHub push), Supabase database in the bot's own Supabase project. `render.yaml` in repo; env vars hold secrets (never committed).
- **Repo:** GitHub `FrontGateTacker` (notmyemailyet123-bit), public; secrets only in Render env vars.
- **Codebase (audit-verified):** 33 admin commands locked to admin; reset's old-week deletion only touches weeks outside current month; webhook secret-token verification added; webhook path/token removed from logs; junk files removed/gitignored; dependencies pinned; no injection/forgery paths in user input handling.
- **Residual risk:** Bot token once appeared in logs; regeneration via @BotFather recommended.
- **Operations:** APScheduler heartbeat pings `/health` every 5 minutes; Supabase REST calls at ~1/sec per message are normal (read + update of `members`, `marks`, `weekly_counts`).

## Open questions & assumptions

- Database schema details (exact tables/columns beyond `members`, `marks`, `weekly_counts`) not directly inspected.
- Whether other scheduled jobs need timestamp-awareness like the reset is unexplored.
- Bot token regeneration via @BotFather not yet done (recommended).
- Whether the `participation.py` pre-final fix has been pushed to GitHub/deployed yet (user was instructed to update it manually).
- If Render ever runs two bot instances simultaneously, they'd conflict over Telegram deliveries — old service should be deleted after recreation (unverified whether a duplicate exists).
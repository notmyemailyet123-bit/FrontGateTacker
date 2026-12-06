# Project memory

## Product intent & audience

- Discord (or similar chat platform) bot that tracks monthly member participation.
- Members post content to earn participation marks; marks reset monthly.
- Audience: community members who post rare content or chat to be counted each month.

## Brand personality & voice

- Explanations are direct and practical; focus on what changed and what action is needed.
- Uses emoji shorthand for participation states (❌ no participation, 💎 rare content, 💬 chat).

## Visual design & UX direction

- Participation is communicated via simple emoji marks (❌, 💎, 💬).
- No UI/design surface inferred beyond bot message formatting.

## Decisions, constraints & rationale

- **Monthly reset timing:** Runs at 6:30 AM on the 1st of each month; marks reset to ❌.
- **Reset gap bug (resolved):** Timestamp recorded per mark; reset skips anyone whose mark was earned at/after midnight on the 1st, preserving it into the new month. Verified correct in full audit.
- **Infrastructure:** Bot deployed on Render; database is Supabase (bot's own project, configured on Render). Code changes require a Render redeploy to take effect. Telegram webhook-based.
- **Repo:** GitHub repo `FrontGateTacker` (notmyemailyet123-bit) made **public** after Render's GitHub app authorization lapsed (code is publicly readable; secrets live only in Render env vars, never committed).
- **Config:** Env vars include BOT_TOKEN, WEBHOOK_URL, VITE_SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY; repo has `render.yaml`.
- **Time zone:** Eastern time inferred for reset cutoff logic.
- **Full code audit (completed):** all files reviewed line by line. Fixes applied:
  - Telegram webhook secret-token verification added (rejects forged requests).
  - Webhook path (containing secret) removed from logs; bot token had appeared in logs — regeneration via @BotFather recommended as residual risk of public repo.
  - Junk files (empty leftover file causing terminal errors, cache folder) removed and gitignored.
  - Build command deduplicated pip upgrade; upgrades pip + packaging tools once.
- **Audit-verified clean:** all 33 admin commands locked to admin; reset's old-week deletion only touches weeks outside current month; no hardcoded secrets; dependency versions pinned; no injection/forgery paths in user names/reasons handling.
- **Known non-issues:** one small settings read/write per message (fine at current scale).

## Open questions & assumptions

- Exact set of participation mark types beyond ❌/💎/💬 not fully confirmed.
- Database schema details (table names, columns) not directly inspected; Supabase project is separate from the development environment.
- Whether other scheduled jobs also need timestamp-awareness is unexplored.
- Bot token regeneration with @BotFather not yet done (recommended due to public repo + prior log exposure).
- If Render ever runs two bot instances simultaneously, they'd conflict over Telegram deliveries — old service should be deleted after recreation (unverified whether any duplicate exists).
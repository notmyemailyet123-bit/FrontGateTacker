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
- **Reset gap bug (resolved):** Posts made between midnight and 6:30 AM on the 1st were being wiped by the reset. Fix: record a timestamp whenever a mark is set; during monthly reset, skip anyone whose mark was earned at or after midnight on the 1st, preserving it into the new month.
- **Infrastructure:** Bot deployed on Render; database is Supabase (bot's own project, configured on Render). Code changes require a Render redeploy to take effect.
- **Repo:** GitHub repo `FrontGateTacker` (notmyemailyet123-bit). Render's GitHub app authorization lapsed and repair attempts failed, so the user made the repo **public** as a workaround (trade-off: code is publicly readable; secrets must live only in Render env vars, never committed).
- **Build command:** `render.yaml` updated (in chat) to upgrade pip/packaging tools before installing dependencies to clear Render install warnings/failures — change still needs to be committed to GitHub to take effect.
- **Config:** Environment variables include BOT_TOKEN, WEBHOOK_URL, VITE_SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY; repo has `render.yaml` (build auto-configured from it, env vars must be rechecked if recreating a service).
- **Time zone:** Eastern time inferred for reset cutoff logic.

## Open questions & assumptions

- Exact set of participation mark types beyond ❌/💎/💬 not fully confirmed.
- Database schema details (table names, columns) not directly inspected; Supabase project is separate from the development environment.
- Whether other scheduled jobs also need timestamp-awareness is unexplored.
- Whether the updated `render.yaml` has been committed to GitHub and whether the Render deploy now succeeds is unconfirmed; if cloning still fails, exact deploy log error needed.
- Whether an old Render service was deleted after recreation (to avoid duplicate Telegram webhook conflicts) is unverified.
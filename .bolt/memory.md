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
- **Time zone:** Eastern time inferred for reset cutoff logic.

## Open questions & assumptions

- Exact set of participation mark types beyond ❌/💎/💬 not fully confirmed.
- Database schema details (table names, columns) not directly inspected; Supabase project is separate from the environment used for development.
- Whether other scheduled jobs also need timestamp-awareness is unexplored.
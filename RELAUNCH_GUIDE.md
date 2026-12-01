# Relaunch Guide — November 3, 2026

## Overview

The participation tracker bot has been completely reset and updated for the new group "After Hours." All old data, relaunch features, and outdated configuration have been removed. This guide covers everything you need to roll out the bot today.

---

## Group Configuration

| Setting | Value |
|---------|-------|
| Group ID | -1004495765561 |
| Admin (you) | @WiccanWitchoftheWest (ID: 8080823773) |
| Timezone | America/New_York (Eastern) |
| Weekly post | Every Monday at 12:00 AM ET |

## Thread Locations

| Thread | Purpose | Thread ID |
|--------|---------|-----------|
| After Hours (t.me/c/4495765561/8) | Chat, check-in ("Present"), weekly chat tracking | 8 |
| The Golden Vault (t.me/c/4495765561/2) | Media submissions — auto-diamond | 2 |
| Participation Tracker (t.me/c/4495765561/1488) | Where the bot posts and updates the list | 1488 |

---

## How It Works

### Check-In ("Present")
- Current members must say "Present" in the After Hours thread
- The bot adds them to the participation tracker immediately
- Tracking starts right away — no waiting period
- New members are added by you manually via `/addmember`

### Golden Vault (Auto-Diamond)
- When a user posts any media (photo, video, document, audio, etc.) in The Golden Vault thread, the bot automatically gives them a diamond (💎)
- This only happens if they don't already have 💎 or ✅ (admin)
- You can override this at any time with any mark command (e.g. `/reject`, `/np`, `/pcr`)

### Chat Participation
- The bot counts messages in the After Hours thread each week
- If a member sends at least 3 messages per week for every week in the month, they automatically qualify for 💬 (Chat Participation)
- While working toward 💬, their mark shows 🕒 (Pending Chat)
- Admins (✅) are not tracked

### Monthly Cycle
1. **Weekly posts** — Every Monday at 12:00 AM ET, the bot updates the participation list in the Participation Tracker thread
2. **Pre-final list** — Posted on the last Monday before month end (if there are at least 7 days before the new month)
3. **Final list** — Posted at 11:59 PM on the last day of the month. The bot SUGGESTS non-participants for removal but never removes anyone — you remove members by hand
4. **Monthly reset** — At 6:30 AM on the 1st, all marks reset to ❌ (except admins with ✅ and members on probation with 🟡). If edit mode is active, the reset is skipped and runs when /final is used instead

---

## Before You Deploy

1. **Set environment variables in Render:**
   - `BOT_TOKEN` — Your Telegram bot token
   - `WEBHOOK_URL` — Your Render service URL (e.g., `https://your-service-name.onrender.com`)

2. **Give diamonds to people who already submitted:**
   - Use `/rc @username` or `/addnew @username` for each person who submitted content to The Golden Vault before the bot was online
   - This must be done before or right after you bring the bot back

3. **Deploy:**
   - Push the code to trigger auto-deploy on Render
   - Check the logs to confirm the webhook was set successfully
   - Test with `/start` in Telegram

---

## After Deploying

1. **Add yourself as admin:**
   Reply to your own message in the group with `/admin` (or use `/admin @WiccanWitchoftheWest`)
   This gives you ✅ and exempts you from tracking

2. **Add current members manually:**
   Use `/addmember @username` for each member, or reply to their message with `/addmember`
   Members who say "Present" in After Hours will also be added automatically

3. **Post the initial list:**
   Use `/force` to post the participation list to the Participation Tracker thread immediately

---

## All Commands

### Member Management
| Command | Description |
|---------|-------------|
| `/addmember @username` | Add member to the list (alphabetically) |
| `/addnew @username` | Add member and give them 💎 |
| `/delmember @username` | Move to Deleted Members section |
| `/remove @username REASON` | Move to Removed Members with a reason |

### Participation Marks
| Command | Description |
|---------|-------------|
| `/rc @username` | Add/change 💎 (Rare Content) |
| `/delrc @username` | Remove 💎 |
| `/cp @username` | Add/change 💬 (Chat Participation) |
| `/delcp @username` | Remove 💬 |
| `/pcr @username` | Add/change ⏳ (Pending Review) |
| `/delpcr @username` | Remove ⏳ |
| `/pc @username` | Add/change 🕒 (Pending Chat) |
| `/delpc @username` | Remove 🕒 |
| `/np @username` | Force ❌ (No Participation) |
| `/reject @username` | Add ⚪ (Submitted but not vault worthy) |

### Gifts & Notes
| Command | Description |
|---------|-------------|
| `/gift @username #` | Add # gift months |
| `/delgift @username #` | Remove # gift months |
| `/usegift @username` | Use one gift month (marks 🎟️) |
| `/note @username` | Add 🔔 note |
| `/delnote @username` | Remove 🔔 note |

### Admin & Special
| Command | Description |
|---------|-------------|
| `/admin @username` | Add ✅ (exempt from tracking) |
| `/deladmin @username` | Remove ✅ (resume tracking) |
| `/probation @username` | Add 🟡 (probation carries over month to month) |
| `/chatcount @username` | Check weekly chat counts for current month |
| `/fix_admins` | Fix all admin marks to ✅ |

### List Management
| Command | Description |
|---------|-------------|
| `/list` | Show current participation list (reply only) |
| `/force` | Post/update the list in Participation Tracker |
| `/edit YYYY-MM` | Enter edit mode for a specific month |
| `/edit YYYY-MM` | Enter edit mode for a specific month |
| `/final YYYY-MM` | Finalize and post the monthly list; suggests non-participants for removal (never removes) |
| `/reset_month` | Manually trigger a monthly reset |
| `/commands` | Show all commands |
| `/start` | Check if bot is running |
| `/myid` | Show your user ID and thread info |

---

## Mark Legend

| Mark | Meaning |
|------|---------|
| 💎 | Rare Content Participation |
| 💬 | Chat Participation |
| ⏳ | Pending Content Review |
| 🕒 | Pending Chat Participation (through the weeks) |
| ❌ | No Participation |
| ⚪ | Submitted content (not vault worthy, must chat or submit rare content) |
| 🎁 | Free months available |
| 🔔 | Note for you |
| 🎟️ | Free month used |
| ✅ | Permanent check (admin, exempt from tracking) |
| 🟡 | Probation |
| ~~Name~~ | Deleted member |

---

## Tips

- **Reply method:** Most mark commands work by replying to a user's message instead of typing their @username
- **Auto-diamond override:** If someone posts media in The Golden Vault but you don't want them to have 💎, just use `/reject @username` or `/np @username` to override
- **Probation:** Members with 🟡 keep that mark through monthly resets — it only clears when they earn 💎 or 💬
- **Edit mode:** Use `/edit 2026-11` to make changes to a past month's list (the /list command shows the month being edited), then `/final 2026-11` to publish it. The bot never removes members — it only tells you who to consider removing
- **Re-adding members:** A member who was removed from the list can rejoin by saying "Present" in After Hours, or you can re-add them with `/addmember @username`

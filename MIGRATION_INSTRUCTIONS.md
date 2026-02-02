# Migration to Supabase - Instructions

## Problem
Your bot uses SQLite (`participation.db`), which gets reset every time Render redeploys. You lose all your data on restarts.

## Solution
Migrate to Supabase (PostgreSQL cloud database) for permanent data storage.

## Migration Steps

### Step 1: Deploy Migration-Capable Bot (DO NOW)

1. Download these updated files:
   - `participation.py`
   - `requirements.txt`
   - `.env`

2. Push to your Git repository

3. Render will auto-deploy

4. In Render's environment variables, add these (if not already there):
   - `VITE_SUPABASE_URL` = `https://nczhluvzdkmslssipfxp.supabase.co`
   - `VITE_SUPABASE_ANON_KEY` = (the long key from .env file)

### Step 2: Run Migration (ONE TIME ONLY)

After deployment completes, run this command in your Telegram group:

```
/migrate_to_supabase
```

This command will:
- Read all data from your current SQLite database
- Copy it to Supabase
- Set up admin order (Sam, Nope, Jay)
- Confirm migration success

**IMPORTANT**: Take a screenshot of the success message showing how many members/marks were migrated!

### Step 3: Request Supabase-Only Code

After migration succeeds, let me know and I'll give you the final version that ONLY uses Supabase (removes all SQLite code).

## What Gets Migrated

- ✅ All members (names, usernames, admin status, gifts, notes, etc.)
- ✅ All participation marks (💎, 💬, ⏳, etc.)
- ✅ Weekly message counts (for chat participation tracking)
- ✅ Admin order (Sam, Nope, Jay)
- ✅ Deleted and removed members

## After Migration

Your data will:
- ✅ Persist through restarts
- ✅ Persist through redeployments
- ✅ Be backed up by Supabase
- ✅ Be accessible from anywhere

## Troubleshooting

If migration fails:
1. Check Render logs for error messages
2. Verify environment variables are set
3. Try running `/migrate_to_supabase` again (it's safe to re-run)

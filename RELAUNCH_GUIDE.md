# Relaunch Guide - January 26, 2026

## Overview

The bot has been updated for the group relaunch on January 26, 2026. This guide explains the new features and how to use them.

## What Changed

### Configuration Updates
- **New Group ID**: -1003744918110
- **The Courtyard (Chat)**: Topic ID 22
- **Sorting Chamber**: Topic ID 14
- **Roll of Keys**: Topic ID 13

### Fixed Issues
1. **Username/Display Name Detection**: The bot now properly detects and updates member usernames and display names when they change
2. **Member Addition**: Fixed issues with adding members to the database

## New Features for Relaunch

### 1. Returning Member System

Members from the old group are marked as "returning members" and must check in by saying "Present" in The Courtyard.

**How it works:**
- Returning members type "Present" (case-insensitive) in The Courtyard topic
- Bot confirms check-in with a welcome message
- Members who don't check in by March 1, 2026 will be automatically removed

### 2. February Free Month

All members receive one free participation month for February, marked with 🎟️

### 3. Gift Carryover

Unused free-month gifts from the previous group carry over automatically

## Admin Commands

### Initial Setup (Run Once on Jan 26)

```
/init_relaunch
```

This command:
- Marks all current members as "returning members"
- Gives everyone a 🎟️ free month for February
- Increments their gift count by 1
- Skips admins and already-removed members

### Manual Cleanup (Optional)

```
/check_noncheckin
```

Manually remove non-checking-in members before the March 1 deadline if needed.

### Other Commands

All existing commands remain the same. View them with `/commands`

## Automated Processes

### March 1, 2026 Cleanup

On March 1, 2026 at 6:30 AM Eastern:
- The bot automatically removes returning members who haven't checked in
- Admin receives a notification with the list of removed members
- All other automated monthly processes continue as normal

## Workflow for Relaunch

### On January 26, 2026:
1. Run `/init_relaunch` to mark existing members as returning and give free month
2. Existing members keep all their previous data (gifts, marks, etc.)
3. New members can start joining the group normally
4. Returning members type "Present" in The Courtyard to check in
5. Bot tracks who has checked in

### On March 1, 2026:
1. Bot automatically removes non-checking-in returning members
2. Admin receives notification
3. Regular monthly tracking continues

## Member Types

- **New Members**: Join starting Jan 26, don't need to check in
- **Returning Members**: Were in old group, must say "Present" by March 1
- **Admins**: Always exempt from tracking requirements

## Database Schema

New columns added to `members` table:
- `returning_member` (boolean): Is this a returning member from old group?
- `checked_in` (boolean): Has the returning member said "Present"?
- `check_in_date` (timestamptz): When they checked in

New table `check_ins`:
- Tracks check-in history
- One record per member

## Troubleshooting

**Member didn't get marked as returning:**
- They may have been added after `/init_relaunch` was run
- Manually mark them with database access if needed

**Check-in not working:**
- Make sure they type exactly "Present" (case doesn't matter)
- Must be in The Courtyard topic (ID 22)
- Must be marked as returning member in database

**Need to extend deadline:**
- Run `/check_noncheckin` manually when ready
- Or wait for automatic March 1 cleanup

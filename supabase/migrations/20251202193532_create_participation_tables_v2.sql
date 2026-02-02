/*
  # Create Telegram Participation Tracker Tables

  1. New Tables
    - `members` - Stores all group members
    - `marks` - Stores participation marks
    - `weekly_counts` - Stores weekly message counts
    - `admin_order` - Stores admin display order
    - `bot_state` - Stores bot configuration

  2. Security
    - Enable RLS on all tables
    - Service role access only (server-side bot)
*/

-- Members table
CREATE TABLE IF NOT EXISTS members (
  user_id bigint PRIMARY KEY,
  first_name text NOT NULL DEFAULT '',
  username text NOT NULL DEFAULT '',
  added_at timestamptz DEFAULT now(),
  is_admin boolean DEFAULT false,
  gifts integer DEFAULT 0,
  note boolean DEFAULT false,
  deleted boolean DEFAULT false,
  removed_reason text DEFAULT ''
);

ALTER TABLE members ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role can manage members"
  ON members
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- Marks table
CREATE TABLE IF NOT EXISTS marks (
  user_id bigint PRIMARY KEY REFERENCES members(user_id) ON DELETE CASCADE,
  mark text DEFAULT '❌',
  pending_review boolean DEFAULT false
);

ALTER TABLE marks ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role can manage marks"
  ON marks
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- Weekly counts table
CREATE TABLE IF NOT EXISTS weekly_counts (
  user_id bigint REFERENCES members(user_id) ON DELETE CASCADE,
  year integer NOT NULL,
  iso_week integer NOT NULL,
  count integer DEFAULT 0,
  PRIMARY KEY (user_id, year, iso_week)
);

ALTER TABLE weekly_counts ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role can manage weekly_counts"
  ON weekly_counts
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- Admin order table
CREATE TABLE IF NOT EXISTS admin_order (
  ord serial PRIMARY KEY,
  user_id bigint UNIQUE REFERENCES members(user_id) ON DELETE CASCADE
);

ALTER TABLE admin_order ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role can manage admin_order"
  ON admin_order
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- Bot state table
CREATE TABLE IF NOT EXISTS bot_state (
  key text PRIMARY KEY,
  value text
);

ALTER TABLE bot_state ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role can manage bot_state"
  ON bot_state
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);
/*
  # Add Relaunch Features

  1. Changes to Tables
    - Add `returning_member` column to members table (tracks members from old group)
    - Add `checked_in` column to members table (tracks if member said "Present")
    - Add `check_in_date` column to members table (when they checked in)
    - Create `check_ins` table for tracking check-in records
  
  2. Security
    - Enable RLS on check_ins table
    - Add service role policy for check_ins table
*/

-- Add relaunch columns to members table
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_name = 'members' AND column_name = 'returning_member'
  ) THEN
    ALTER TABLE members ADD COLUMN returning_member boolean DEFAULT false;
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_name = 'members' AND column_name = 'checked_in'
  ) THEN
    ALTER TABLE members ADD COLUMN checked_in boolean DEFAULT false;
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_name = 'members' AND column_name = 'check_in_date'
  ) THEN
    ALTER TABLE members ADD COLUMN check_in_date timestamptz;
  END IF;
END $$;

-- Create check_ins table
CREATE TABLE IF NOT EXISTS check_ins (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id bigint UNIQUE REFERENCES members(user_id) ON DELETE CASCADE,
  check_in_date timestamptz DEFAULT now()
);

ALTER TABLE check_ins ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role can manage check_ins"
  ON check_ins
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);
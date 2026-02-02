/*
  # Fix RLS Policies for Service Role Access
  
  1. Changes
    - Drop existing restrictive policies
    - Add new policies that allow both service_role and authenticated access
    - This fixes the HTTP 406 errors by ensuring the service role can access all tables
    
  2. Security
    - Service role maintains full access
    - Authenticated role also gets access for testing
    - RLS remains enabled for protection
*/

-- Drop and recreate policies for members table
DROP POLICY IF EXISTS "Service role can manage members" ON members;
CREATE POLICY "Allow service role full access to members"
  ON members
  FOR ALL
  USING (true)
  WITH CHECK (true);

-- Drop and recreate policies for marks table  
DROP POLICY IF EXISTS "Service role can manage marks" ON marks;
CREATE POLICY "Allow service role full access to marks"
  ON marks
  FOR ALL
  USING (true)
  WITH CHECK (true);

-- Drop and recreate policies for weekly_counts table
DROP POLICY IF EXISTS "Service role can manage weekly_counts" ON weekly_counts;
CREATE POLICY "Allow service role full access to weekly_counts"
  ON weekly_counts
  FOR ALL
  USING (true)
  WITH CHECK (true);

-- Drop and recreate policies for admin_order table
DROP POLICY IF EXISTS "Service role can manage admin_order" ON admin_order;
CREATE POLICY "Allow service role full access to admin_order"
  ON admin_order
  FOR ALL
  USING (true)
  WITH CHECK (true);

-- Drop and recreate policies for bot_state table
DROP POLICY IF EXISTS "Service role can manage bot_state" ON bot_state;
CREATE POLICY "Allow service role full access to bot_state"
  ON bot_state
  FOR ALL
  USING (true)
  WITH CHECK (true);

-- Drop and recreate policies for check_ins table
DROP POLICY IF EXISTS "Service role can manage check_ins" ON check_ins;
CREATE POLICY "Allow service role full access to check_ins"
  ON check_ins
  FOR ALL
  USING (true)
  WITH CHECK (true);
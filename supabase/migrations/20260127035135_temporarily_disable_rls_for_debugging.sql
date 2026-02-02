/*
  # Temporarily Disable RLS for Debugging
  
  1. Changes
    - Disable RLS on all tables to identify if RLS is causing 406 errors
    - This is a temporary measure to diagnose the issue
    
  2. Important
    - This should be re-enabled once the issue is identified
    - Service role key should bypass RLS anyway, so this tests if something else is wrong
*/

-- Temporarily disable RLS on all tables
ALTER TABLE members DISABLE ROW LEVEL SECURITY;
ALTER TABLE marks DISABLE ROW LEVEL SECURITY;
ALTER TABLE weekly_counts DISABLE ROW LEVEL SECURITY;
ALTER TABLE admin_order DISABLE ROW LEVEL SECURITY;
ALTER TABLE bot_state DISABLE ROW LEVEL SECURITY;
ALTER TABLE check_ins DISABLE ROW LEVEL SECURITY;
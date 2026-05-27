-- =====================================================================
-- AI Receptionist - Supabase schema
-- Run once after creating the Supabase project.
-- =====================================================================

-- Caller profiles ------------------------------------------------------
CREATE TABLE IF NOT EXISTS caller_profiles (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  phone_number TEXT UNIQUE NOT NULL,
  name TEXT,
  email TEXT,
  language_preference TEXT DEFAULT 'en',
  call_count INTEGER DEFAULT 0,
  last_call_at TIMESTAMPTZ,
  last_intent TEXT,
  notes TEXT,
  crm_id TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Call logs ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS call_logs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  caller_id UUID REFERENCES caller_profiles(id) ON DELETE SET NULL,
  phone_number TEXT NOT NULL,
  call_started_at TIMESTAMPTZ NOT NULL,
  call_ended_at TIMESTAMPTZ,
  duration_seconds INTEGER,
  language_detected TEXT,
  transcript TEXT,
  summary TEXT,
  outcome TEXT CHECK (outcome IN ('booked','transferred','resolved','abandoned','error')),
  tools_called JSONB DEFAULT '[]',
  latency_metrics JSONB DEFAULT '{}',
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Appointments --------------------------------------------------------
CREATE TABLE IF NOT EXISTS appointments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  caller_id UUID REFERENCES caller_profiles(id) ON DELETE SET NULL,
  call_log_id UUID REFERENCES call_logs(id) ON DELETE SET NULL,
  appointment_datetime TIMESTAMPTZ NOT NULL,
  service_type TEXT,
  status TEXT DEFAULT 'confirmed' CHECK (status IN ('confirmed','cancelled','no_show','completed')),
  confirmation_ref TEXT UNIQUE,
  google_event_id TEXT,
  notes TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Row level security --------------------------------------------------
ALTER TABLE caller_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE call_logs       ENABLE ROW LEVEL SECURITY;
ALTER TABLE appointments    ENABLE ROW LEVEL SECURITY;

-- Service role bypasses RLS, so the agent (using SUPABASE_SERVICE_ROLE_KEY)
-- has full access. Add narrower policies here if you expose these tables
-- to anon / authenticated clients in the future.

-- Indexes for hot lookups ---------------------------------------------
CREATE INDEX IF NOT EXISTS idx_caller_phone        ON caller_profiles (phone_number);
CREATE INDEX IF NOT EXISTS idx_call_logs_caller    ON call_logs       (caller_id);
CREATE INDEX IF NOT EXISTS idx_call_logs_started   ON call_logs       (call_started_at DESC);
CREATE INDEX IF NOT EXISTS idx_call_logs_phone     ON call_logs       (phone_number);
CREATE INDEX IF NOT EXISTS idx_appointments_dt     ON appointments    (appointment_datetime);
CREATE INDEX IF NOT EXISTS idx_appointments_caller ON appointments    (caller_id);

-- updated_at trigger ---------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_caller_profiles_updated_at ON caller_profiles;
CREATE TRIGGER trg_caller_profiles_updated_at
BEFORE UPDATE ON caller_profiles
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

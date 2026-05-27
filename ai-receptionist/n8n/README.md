# n8n Workflows — AI Receptionist

The agent calls n8n webhooks for all business-side I/O (calendar, CRM, SMS, alerts).
Import each JSON in this directory into your self-hosted n8n instance and wire up
the credentials marked `REPLACE_ME` in the JSON.

## Common setup

1. **Deploy n8n** (Docker or n8n.cloud).
2. **Create credentials** in n8n → *Credentials*:
   - `Supabase service role` — URL + service role key (matches `SUPABASE_*` in your `.env`)
   - `Google Calendar account` — OAuth2
   - `HubSpot account` — OAuth2 or Private App
   - `Twilio account` — Account SID + Auth Token
   - `Slack bot` — bot token with `chat:write` + `link_names`
3. **Set n8n env vars** (Settings → Variables, or n8n start env):
   - `GOOGLE_CALENDAR_ID` — the calendar all bookings go on
   - `TWILIO_FROM_NUMBER` — outbound caller ID
   - `ONCALL_OPERATOR_PHONE` — number to ring on escalation
4. **Import workflows** (`Workflows → + → Import from File`), one JSON at a time.
5. **Activate** each workflow with the toggle in the top-right.
6. **Copy webhook URLs** — they appear in the Webhook node after activation. Your
   `N8N_BASE_URL` should be the common base of all five (e.g.
   `https://your-n8n.domain.com/webhook`).
7. **Optional but recommended:** set `N8N_WEBHOOK_SECRET` in your `.env` and add a
   header check (`X-Webhook-Secret`) at the top of each workflow.

## Workflow contracts

### 1. `check_availability`
- **Path:** `POST /webhook/check_availability`
- **Input:**
  ```json
  { "date": "2025-06-12", "time_preference": "morning|afternoon|evening|any",
    "service_type": "general|follow-up|telehealth|...", "caller_phone": "+92..." }
  ```
- **Response:**
  ```json
  { "slots": ["10:00 AM", "10:30 AM"],
    "next_available_date": "2025-06-13",
    "next_available_dates": ["2025-06-13", "2025-06-14", "2025-06-16"] }
  ```
- **External:** Google Calendar (read events).
- **Latency target:** < 2 s.
- **Errors:** workflow returns `{ "error": "..." }`; the agent then says
  "I couldn't check availability — want me to transfer you?"

### 2. `book_appointment`
- **Path:** `POST /webhook/book_appointment`
- **Input:**
  ```json
  { "date": "2025-06-12", "time": "14:30", "caller_name": "Ali",
    "caller_phone": "+92...", "service_type": "general", "notes": "..." }
  ```
- **Response:**
  ```json
  { "success": true, "event_id": "abc123",
    "confirmation_ref": "+92...|2025-06-12|14:30|general",
    "datetime_formatted": "Thursday, June 12, 2025 at 2:30 PM" }
  ```
- **External:** Google Calendar (create event), HubSpot (upsert contact),
  Supabase (idempotency check on `appointments.confirmation_ref`).
- **Idempotency:** same input ⇒ same `confirmation_ref`, no duplicate calendar event.
- **Side effect:** triggers `send_confirmation_sms` separately (the agent calls
  that workflow after this one succeeds).

### 3. `lookup_caller`
- **Path:** `POST /webhook/lookup_caller`
- **Input:** `{ "phone_number": "+92..." }`
- **Response:**
  ```json
  { "found": true, "name": "Ali Khan", "call_count": 3,
    "last_intent": "book appointment", "language": "ur" }
  ```
- **Not found:** `{ "found": false }`
- **External:** Supabase (`caller_profiles`) + HubSpot (`contact` search).
- **Latency target:** < 500 ms.

### 4. `send_confirmation_sms`
- **Path:** `POST /webhook/send_confirmation_sms`
- **Input:**
  ```json
  { "phone_number": "+92...", "appointment_datetime": "Thursday, June 12 at 2:30 PM",
    "business_name": "Acme Clinic", "confirmation_ref": "abc123" }
  ```
- **Response:** `{ "sent": true, "message_sid": "SM..." }`
- **External:** Twilio SMS.
- **Template:** "Your appointment at {business_name} is confirmed for {datetime}.
  Ref: {ref}. Reply CANCEL to cancel."

### 5. `escalate_to_human`
- **Path:** `POST /webhook/escalate_to_human`
- **Input:**
  ```json
  { "caller_phone": "+92...", "reason": "caller requested manager",
    "call_summary_so_far": "...", "language": "en" }
  ```
- **Response:** `{ "operator_notified": true, "estimated_wait": "2 minutes" }`
- **External:** Slack (post to `#incoming-transfers`) + Twilio (SMS the on-call
  operator).
- The agent ALSO issues a SIP `REFER` via the LiveKit SIP API (best-effort) — see
  `src/tools.py:_try_sip_transfer`.

## Local development

You can run n8n locally with Docker:

```bash
docker run -it --rm \
  -p 5678:5678 \
  -e N8N_BASIC_AUTH_ACTIVE=true \
  -e N8N_BASIC_AUTH_USER=admin \
  -e N8N_BASIC_AUTH_PASSWORD=changeme \
  -v ~/.n8n:/home/node/.n8n \
  n8nio/n8n
```

Then in your `.env`: `N8N_BASE_URL=http://localhost:5678/webhook`.

## Error handling expectations

- Every workflow should respond within `tool_call_timeout_seconds` (default 4 s).
- On any node failure, return a JSON body containing `error` so the Python tools
  in `src/tools.py` return a graceful sentence instead of a crash.
- Use n8n's *Error Workflow* feature to fan-out failures to Sentry / Slack.

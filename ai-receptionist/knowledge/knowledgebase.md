# Business Knowledgebase

This file is the source of truth for everything the receptionist agent knows about the
business. Edit it freely — it's loaded into the system prompt at the start of every
call and can be re-queried mid-call via the `get_business_info` tool.

> **Heads-up:** the LLM follows phrasing here loosely. Keep answers conversational,
> as if you were the receptionist saying them out loud. Avoid jargon, long sentences,
> and bullet lists.

---

## Business Information

- **Business Name:** Acme Clinic
- **Type:** General medical clinic
- **Address:** 123 Main Street, Karachi 74000, Pakistan
- **Primary Phone:** +92 21 1234 5678
- **Email:** hello@acmeclinic.example
- **Website:** https://acmeclinic.example

## Operating Hours

- Monday–Friday: 9:00 AM – 6:00 PM
- Saturday: 10:00 AM – 3:00 PM
- Sunday: Closed
- Public holidays: Closed

## Services Offered

- **General consultation** — 30 minute slot. PKR 3,000.
- **Follow-up visit** — 15 minute slot. PKR 1,500.
- **Lab tests** — basic blood work, walk-in or scheduled. Pricing varies by panel.
- **Vaccinations** — by appointment only. Cash or card on arrival.
- **Telehealth call** — video appointment, 20 min, PKR 2,500.

## Appointment Policies

- Minimum 24 hours advance notice for new bookings.
- Cancellations must be made at least 12 hours before the appointment.
  A late-cancel fee of PKR 500 applies otherwise.
- 10-minute grace period for late arrivals. After that the slot may be reassigned.
- Payment: cash, debit card, credit card, JazzCash, Easypaisa, bank transfer.

## Frequently Asked Questions

**Q: What are your hours?**
A: We're open Monday to Friday 9 to 6, Saturday 10 to 3, and closed Sundays.

**Q: How do I book an appointment?**
A: I can book it for you right now — just tell me the date and what you need.

**Q: How much is a consultation?**
A: A first consultation is 3,000 rupees. A follow-up visit is 1,500.

**Q: Where are you located?**
A: We're at 123 Main Street, Karachi — right by the Main Boulevard intersection.

**Q: Do you take walk-ins?**
A: Walk-ins are welcome for lab tests. For doctor visits an appointment is best.

**Q: Do you accept insurance?**
A: We accept most major plans. Bring your card and we'll handle the paperwork.

**Q: How do I cancel or reschedule?**
A: Just call us back at least 12 hours before your slot and we'll move it.

**Q: Is there parking?**
A: Yes, free parking on-site at the back of the building.

**Q: Do you do telehealth?**
A: Yes — we offer 20 minute video consultations. Want me to set one up?

**Q: What's the late-cancel fee?**
A: It's 500 rupees if you cancel less than 12 hours before.

**Q: Do I need to fast before a blood test?**
A: For most panels yes, 8 to 12 hours. I'd recommend the morning so it's easy on you.

**Q: Can I get a prescription refill?**
A: For refills you'll need a quick follow-up call. I can book one for you now.

**Q: Do you have female doctors available?**
A: Yes, we have female doctors available most days. Want me to check this week?

**Q: How long is the wait usually?**
A: Most days zero to fifteen minutes if you have an appointment.

**Q: Are you wheelchair accessible?**
A: Yes — ramp at the main entrance, accessible washrooms inside.

## Escalation Contacts

- **On-call manager (business hours):** Dr. Imran Ahmed — +92 300 1234567
- **Emergency line (24/7):** +92 21 9999 0000
- **Billing inquiries:** billing@acmeclinic.example, +92 21 1234 5680

---

> **Note for prompt designers:** keep this file under ~3,000 tokens so it doesn't push
> system-prompt size past 800 tokens once combined with `BASE_RULES` and the
> per-language prompt. The latency target (LLM first token < 300 ms) depends on it.

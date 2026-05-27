"""One-time LiveKit SIP trunk + dispatch-rule setup.

Run this script once after provisioning your LiveKit project + Vobiz SIP trunk:

    python sip_setup.py

It will:
  1. Create (or update) an inbound trunk that accepts traffic from Vobiz IPs.
  2. Create a dispatch rule that routes every inbound call into an `agent-call-*`
     room and dispatches our LiveKit worker (named `ai-receptionist`).

Environment variables required (from `.env`):
  LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET,
  VOBIZ_TRUNK_NUMBERS (comma-separated DIDs, e.g. "+92211234567,+92211234568"),
  VOBIZ_ALLOWED_IPS   (comma-separated IPs/CIDRs, e.g. "203.0.113.10,203.0.113.11")
"""

from __future__ import annotations

import asyncio
import os
import sys

from src.config import settings


def _split_env(name: str) -> list[str]:
    raw = os.getenv(name, "")
    return [v.strip() for v in raw.split(",") if v.strip()]


async def setup() -> None:
    try:
        from livekit import api  # type: ignore
    except ImportError:
        print("livekit-api is not installed. Run `pip install -r requirements.txt`.")
        sys.exit(1)

    numbers = _split_env("VOBIZ_TRUNK_NUMBERS")
    allowed_ips = _split_env("VOBIZ_ALLOWED_IPS")
    if not numbers:
        print("ERROR: VOBIZ_TRUNK_NUMBERS env var is empty.")
        sys.exit(1)

    lkapi = api.LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )

    # ---- 1. Inbound trunk -------------------------------------------
    trunk = api.SIPInboundTrunkInfo(
        name="vobiz-inbound",
        numbers=numbers,
        allowed_addresses=allowed_ips,
        krisp_enabled=True,
    )
    created_trunk = await lkapi.sip.create_sip_inbound_trunk(
        api.CreateSIPInboundTrunkRequest(trunk=trunk)
    )
    print(f"✔ Inbound trunk: {created_trunk.sip_trunk_id} (numbers={numbers})")

    # ---- 2. Dispatch rule (room-per-call, dispatch to ai-receptionist) ----
    rule = api.SIPDispatchRuleInfo(
        name="ai-receptionist-dispatch",
        trunk_ids=[created_trunk.sip_trunk_id],
        rule=api.SIPDispatchRule(
            dispatch_rule_individual=api.SIPDispatchRuleIndividual(
                room_prefix="agent-call-",
            )
        ),
        room_config=api.RoomConfiguration(
            agents=[api.RoomAgentDispatch(agent_name="ai-receptionist")],
        ),
    )
    created_rule = await lkapi.sip.create_sip_dispatch_rule(
        api.CreateSIPDispatchRuleRequest(dispatch_rule=rule)
    )
    print(f"✔ Dispatch rule: {created_rule.sip_dispatch_rule_id}")

    print("\nSetup complete. Test by dialing one of:\n" + "\n".join(f"  - {n}" for n in numbers))


if __name__ == "__main__":
    asyncio.run(setup())

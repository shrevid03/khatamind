"""Check your Kipps.AI setup: auth, WhatsApp agents, templates, and create KhataMind's
custom fields + tags on your Contacts. Optional: --test-contact +91XXXXXXXXXX

    python scripts/kipps_check.py
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from khatamind.config import settings  # noqa: E402
from khatamind.kipps import KippsClient  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-contact", help="phone number to upsert as a test contact")
    args = ap.parse_args()
    if not settings.kipps_api_key:
        sys.exit("Set KIPPS_API_KEY in .env first")
    k = KippsClient(settings)
    print("Organisation:", json.dumps(k._req("GET", "/tenant/user-profile/"), default=str)[:300])
    agents = k._req("GET", "/integrations/external/whatsapp/agents/")
    print("WhatsApp agents:", json.dumps(agents, indent=1)[:800])
    if settings.whatsapp_agent_uuid:
        tpls = k._req("GET", "/integrations/external/whatsapp/templates/", params={"agent_uuid": settings.whatsapp_agent_uuid})
        names = {t.get("name") for t in tpls}
        print("Templates:", sorted(names))
        missing = [v for v in settings.templates.values() if v not in names]
        print("Missing KhataMind templates:", missing or "none")
    k.ensure_schema()
    print("Custom fields + tags ensured.")
    if args.test_contact:
        c = k.upsert_contact(args.test_contact, tags=["khatamind"], custom_fields={"khata_stage": "new"},
                             first_name="KhataMind Test")
        print("Contact:", json.dumps(c, default=str)[:400])


if __name__ == "__main__":
    main()

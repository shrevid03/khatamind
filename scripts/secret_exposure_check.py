"""Check whether Kipps read endpoints return third-party secrets, on YOUR OWN account only.

    MOCK_KIPPS=false python scripts/secret_exposure_check.py

Read-only GET requests with your own API key. It prints field NAMES and whether each holds a value, never the
values. Run it after connecting WhatsApp / creating a campaign, so there is something to read. See
docs/security-report.md. Do not run it against anyone else's account.
"""
from __future__ import annotations

import os
import sys

import httpx

SECRETS = {"whatsapp_access_token", "whatsapp_webhook_token", "freshchat_api_token", "webhook_secret", "llm_api_key",
           "stt_api_key", "realtime_api_key", "page_access_token", "app_secret", "verify_token"}
PATHS = ["/integrations/whatsapp-user/", "/campaign/campaigns/"]


def main() -> None:
    key = os.environ.get("KIPPS_API_KEY")
    if not key:
        sys.exit("Set KIPPS_API_KEY (your own account).")
    h = {"Authorization": f"Api-Key {key}"}
    for path in PATHS:
        r = httpx.get("https://backend.kipps.ai" + path, headers=h, timeout=30)
        print(f"{path} -> HTTP {r.status_code}")
        if r.status_code != 200:
            continue
        body = r.json()
        items = body.get("results", body) if isinstance(body, dict) else body
        items = items if isinstance(items, list) else [items]
        print(f"  objects: {len(items)}")
        for it in items[:5]:
            found = {k: ("VALUE RETURNED" if it.get(k) else "empty") for k in it if k in SECRETS}
            print(f"  secret-like fields: {found or 'none'}")


if __name__ == "__main__":
    main()

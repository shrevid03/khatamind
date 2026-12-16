# Deploying KhataMind on Render (free plan)

Kipps must be able to reach KhataMind over the internet: the agent's API Functions call it, and Razorpay
webhooks (test mode) refuse tunnel hosts such as ngrok. `render.yaml` in the repo root describes the service.

## Steps

1. Sign in at https://dashboard.render.com with GitHub and allow Render to see `khatamind`.
2. **New → Blueprint** → pick the `khatamind` repo → Render reads `render.yaml`.
3. Fill in the values marked as secrets:
   - `KIPPS_API_KEY`: from Kipps → Developer → Access Developer Tools.
   - `KIPPS_SEND_ALLOWLIST` and `OWNER_WHATSAPP`: your own test phone, with country code (`+91...`).
     Live WhatsApp messages and voice calls go **only** to these numbers (credit guard).
   - `KIPPS_WHATSAPP_AGENT_UUID`: leave empty at first; `python scripts/kipps_check.py` finds it.
   - The optional keys (Anthropic, Razorpay test) can stay empty.
4. **Apply**. The first build takes a few minutes. The app URL looks like `https://khatamind-xxxx.onrender.com`.
   `PUBLIC_BASE_URL` is filled in automatically from Render's `RENDER_EXTERNAL_URL`.
5. Open `<URL>/health`, then the dashboard at `<URL>/`. Render generated `TOOLS_API_TOKEN`
   (Environment tab): the dashboard asks for it, and the Kipps API Functions send it as
   `Authorization: Bearer <token>` (see `docs/kipps-setup.md`, step 5).

## Things to know about the free plan

* **It sleeps after about 15 minutes without traffic** and takes up to a minute to wake. Kipps API Functions
  time out after about 5 seconds, so the first WhatsApp message after a sleep can fail. Before testing or
  recording, open `<URL>/health` once and wait for it to load. For longer sessions, a free uptime pinger
  (for example cron-job.org) calling `<URL>/health` every 10 minutes keeps it awake.
* **The disk is temporary.** The SQLite database resets on every redeploy or restart. With
  `SEED_DEMO_DATA=true` the synthetic demo shop is recreated each time. Do not treat it as a real ledger.
* Secrets live only in Render's Environment tab, never in the repository.

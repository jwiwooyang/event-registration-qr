# Hosting from your own computer (no card, no cost)

The app runs on your computer and an **ngrok tunnel** gives it a public `https://` address. No card is needed, and phone cameras work because the address is HTTPS. It suits a small event. The trade-off: **the site is only up while this computer is on, awake and online**, and the data lives on this computer.

ngrok's free terms change. Check <https://ngrok.com/pricing> and your dashboard, in particular that the free plan still includes one fixed domain.

## Know these limits first
- **Visitors see a warning page once.** On the free plan ngrok shows a "You are about to visit..." page the first time someone opens the link in a browser. They tap **Visit Site** and it does not return in that browser. Tell attendees in your invitation, or use the paid plan to remove it.
- **The computer is the server.** Keep it plugged in, on reliable wifi, and do not close the lid. The start script keeps a Mac awake while it runs.
- **One computer only.** Never run two copies.
- **Back up daily** (see the end).
- **Use a spare or your main computer you trust.** Attendee names and emails are stored on it. Keep it locked when you walk away and use disk encryption (FileVault on a Mac).

## Setup (one time, about 20 minutes)

1. **Make a free ngrok account** at ngrok.com and sign in to the dashboard.
2. **Claim your free domain**: dashboard > Domains > create the free one. You get a name like `quiet-fox-1234.ngrok-free.app`. Copy it.
3. **Install ngrok and connect it** (your authtoken is in the dashboard under Your Authtoken):
   ```bash
   brew install ngrok
   ngrok config add-authtoken YOUR_TOKEN
   ```
   No Homebrew? Download ngrok from its site instead.
4. **Install the app** (skip if you already ran it here):
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements-lock.txt
   cp .env.example .env
   ```
5. **Edit `.env`.** Set these (full list in [`.env.example`](../.env.example)):
   ```
   STAFF_PIN=a-strong-6-digit-pin
   NGROK_DOMAIN=quiet-fox-1234.ngrok-free.app
   PUBLIC_URL=https://quiet-fox-1234.ngrok-free.app
   TRUST_PROXY=1
   PORT=8000
   EVENT_NAME=...
   EVENT_DATE=...
   EVENT_LOCATION=...
   ORGANIZER_NAME=...
   PRIVACY_CONTACT=you@example.org
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USER=you@gmail.com
   SMTP_PASSWORD=your-app-password
   MAIL_FROM=you@gmail.com
   ```
   For Gmail you need 2-step verification and an **App Password**. Home networks normally allow port 587.
6. **Start with a clean database.** If you tested earlier, move `data/event.db` somewhere else first so test attendees do not carry over.
7. **Check the settings:**
   ```bash
   .venv/bin/flask --app app doctor
   .venv/bin/flask --app app test-email you@your-inbox
   ```
   Fix anything `doctor` lists. Check the test email arrives with the QR showing.

## Run it
```bash
scripts/start_local.sh
```
It starts the app, waits until `/healthz` answers, keeps the Mac awake, and opens the tunnel. Leave that window open. **Ctrl+C stops everything.** Your public address is `https://` plus your `NGROK_DOMAIN`.

Then, from a second terminal:
```bash
python scripts/smoke_test.py https://quiet-fox-1234.ngrok-free.app --email you@your-inbox
```
If the smoke test is blocked by ngrok's warning page, open the address in a browser once and tap **Visit Site**, or run the smoke test against `http://localhost:8000` instead.

Finish with [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md): real phones, a rehearsal, consent for existing attendees.

## Day to day
- **Restart after a reboot or crash:** run `scripts/start_local.sh` again. Links keep working because the domain is fixed.
- **Updating the code:** stop it, `git pull`, start it again. Do not do this during the event.
- **Sleep and wifi:** a sleeping computer is an offline site. Scanners can queue check-ins offline and sync later, but attendees cannot register while it is down.
- **If the wifi is unreliable:** share your phone's hotspot to the computer as a backup.

## Get an email if it goes down
**1. The watchdog (on this computer).** In a **second Terminal window**, leave this running:
```bash
.venv/bin/python scripts/watchdog.py
```
It checks your public address every minute, the way an attendee would. After two misses in a row it emails you (one email per outage, plus one when it is back). It uses your `.env` mail settings and emails `ALERT_EMAIL`, or `PRIVACY_CONTACT` if that is not set. Check it works with `scripts/watchdog.py --test`. It catches a crashed app, a dropped tunnel or a closed script.

**2. A free outside monitor (recommended too).** The watchdog stops if the computer sleeps, loses power or loses wifi, which are the likeliest problems. A monitor on someone else's servers still sees those. Make a free account at uptimerobot.com (no card), add an **HTTP(s)** monitor for `https://your-domain/healthz`, set the alert to your email, and a 5-minute check. ngrok's warning page only appears for browsers, so this check is not blocked. If it reports the site as down while it works, tell me.

## Back up
The database and daily backups are in `data/`. Copy `data/backups/` to a USB stick or a cloud folder every day, and once more before doors open. The CSV export on the Attendees page is a paper fallback too.

## If you outgrow this
Moving to a hosted server later is easy: copy `data/event.db` over and follow [DEPLOY.md](DEPLOY.md) or [DEPLOY_FREE.md](DEPLOY_FREE.md).

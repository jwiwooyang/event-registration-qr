# Event Registration + QR Ticketing

A small, self-hosted system for running an event, styled as an 80s hardware terminal (see [docs/DESIGN.md](docs/DESIGN.md)). **Full reference: [docs/DOCUMENTATION.md](docs/DOCUMENTATION.md).**

1. **Register** – a web form (a four-line CRT screen) collects Full Name, Email, Organization and Contact Number into SQLite.
2. **Generate** – every new registration gets a unique ticket ID and a QR code PNG (`data/qrcodes/`).
3. **Email** – the attendee is emailed their ticket with the QR embedded inline (and attached as a PNG).
4. **Check in** – staff scan the QR with a phone/tablet camera or a USB/Bluetooth barcode scanner and the attendee is marked **Checked in**. Duplicate and invalid tickets are flagged.

Plus a staff **Attendees** dashboard (search, resend email, undo check-in, CSV export).

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-lock.txt   # exact tested versions (requirements.txt lists the loose ones)
cp .env.example .env          # optional, see below
python app.py                 # http://localhost:8000
```

| Page | URL | Who |
| --- | --- | --- |
| Prompt (landing) | `/` | public |
| Booking (registration form) | `/register` | public |
| Event view (date, venue, schedule…) | `/event` | public |
| Ticket (shown after registering) | `/ticket/<id>` | attendee |
| Resend my ticket | `/resend` | attendee |
| Scanner (with Undo last check-in) | `/checkin` | staff (PIN) |
| Walk-in registration (registers and checks in at the door) | `/walkin` | staff (PIN) |
| Attendees dashboard | `/admin` | staff (PIN) |

The staff PIN is `STAFF_PIN` in `.env`. If unset, a random 6-digit PIN is printed in the terminal at startup.

## Customising the event

- Name, date and venue: `EVENT_NAME`, `EVENT_DATE`, `EVENT_LOCATION` in `.env`. The wordmark engraved on the device is the first word of the name.
- Event view content (schedule, speakers, sponsors…): edit [`event.json`](event.json). Each item has a coin icon (`calendar`, `map-pin`, `clock`, `mic`, `ticket`, `users`), a colour and rows of text.
- Look and feel: design tokens are CSS custom properties at the top of `static/style.css`; sounds and animations live in `static/device.js`. Sound can be toggled in the nav bar and is always off on staff pages. Motion respects `prefers-reduced-motion`.

## Deploying

- Set `PUBLIC_URL` (e.g. `https://events.example.com`) so ticket links in emails point at your site, and `TRUST_PROXY=1` if a reverse proxy sits in front. With an `https://` `PUBLIC_URL` the session cookie is marked `Secure`.
- **Hosting:** see [docs/DEPLOY.md](docs/DEPLOY.md) (a ready-made Render blueprint, and what any other host needs), [docs/DEPLOY_FREE.md](docs/DEPLOY_FREE.md) for a free Oracle Cloud server, or [docs/DEPLOY_LAPTOP.md](docs/DEPLOY_LAPTOP.md) to run it from your own computer with no card. For Vercel with a Postgres database, see [docs/DEPLOY_VERCEL.md](docs/DEPLOY_VERCEL.md).
- Start with `gunicorn app:app` (config in `gunicorn.conf.py`: one worker, four threads, `PORT`). A `Procfile` is included. Use one worker on purpose: the rate limits, email retries and backups live in the process.
- Before going live run `flask --app app doctor` (checks your configuration and warns about test data), `flask --app app test-email you@inbox` (sends a sample ticket) and `python scripts/smoke_test.py https://your-site` (the full attendee and staff journey). See [docs/LAUNCH_CHECKLIST.md](docs/LAUNCH_CHECKLIST.md).
- Set `STAFF_PIN`. If you don't, a PIN is generated once and kept in `data/staff_pin`, so every worker and restart uses the same one.
- `CAPACITY` caps registrations (0 = unlimited). Emails are sent in the background when SMTP is configured; the attendee's ticket page is shown immediately and staff can see delivery status.
- Limits (per client IP, in memory per process): 5 wrong PINs per 15 minutes and 20 registrations per hour (`LOGIN_LIMIT`, `REGISTER_LIMIT`). A device that has signed in with the right PIN before carries a signed "staff device" cookie (30 days) and gets a 4x wider login limit, so strangers on the same Wi-Fi can't lock your staff out. Restarting the server clears all lockouts.
- **Behind a proxy, set `TRUST_PROXY=1`.** Otherwise every visitor shares the proxy's IP and the limits apply to everyone at once; the Attendees page shows a warning banner when it sees proxy headers without that setting. Only set it when a proxy really sits in front, because it trusts the `X-Forwarded-For` header.
- Emails that fail or get stuck are retried automatically (after 2, 4, 8 and 16 minutes, up to 5 attempts in total); staff can still press **Resend**.
- Ticket pages and QR images are sent with `private, no-store`, so proxies and shared caches never keep them.

## Day-to-day operation

- **Sign-in:** staff enter their name and the PIN. The name is written to the activity log next to every check-in, edit, resend and delete, and the session ends after `STAFF_SESSION_HOURS` (12).
- **Attendees page:** search covers everyone (name, email, organization, phone, ticket id), 50 per page. Each row can be resent, **edited** (fix a typo; a changed email gets the ticket) or deleted. A **Duplicate?** tag appears when two registrations share a phone number. A banner appears if any ticket could not be emailed.
- **Backups:** a copy of the database is made automatically every 24 hours into `data/backups/` (newest 14 kept, file permissions `600`). Run one by hand with `flask --app app backup`. These files contain personal data, so treat them like the database; copy them somewhere off the server too.
- **Printing:** the ticket page has a Print button; the print layout is a plain black-and-white ticket.
- **Logs:** one line per action (`audit action=checkin ticket=… actor=Name @ ip`), failed emails and wrong PINs, at `LOG_LEVEL`.

## Privacy and data

- `/privacy` explains what is collected and why, who can see it, how long it is kept and how to ask for deletion. Set `ORGANIZER_NAME` and `PRIVACY_CONTACT` (and, if you have one, your real `PRIVACY_RETENTION` wording). The registration form requires a ticked consent box, and each registration stores when the person agreed and which version of the notice (`PRIVACY_VERSION` in `app.py`).
- Staff can delete a single attendee from the Attendees page. To delete in bulk after the event, run `flask --app app purge --days 30` (dry run) and then add `--yes`. It removes the rows, QR images, saved emails and audit entries for everyone who registered more than that many days ago. If your privacy notice promises deletion, schedule this.
- This is a plain description of what the software does, not legal advice. If you have attendees in the EU/UK or similar, have the notice reviewed for your situation.
- `GET /healthz` returns `{"status":"ok"}` (or 503 if the database is unreachable) for uptime monitors and hosting health checks.

## Dependencies

`requirements-lock.txt` pins every package. CI installs from it and runs `pip-audit` against it on Python 3.12, and Dependabot proposes updates weekly. Python 3.9 stays on Pillow 11.3.0 and python-dotenv 1.2.1 because newer releases need Python 3.10; the published advisories against them concern decoding untrusted images and writing `.env` files, neither of which this app does. Use Python 3.10+ in production to get the patched versions.

## Licenses

Third-party code and licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Email setup

With no `SMTP_HOST` set, emails are written to `data/outbox/<ticket>.eml` (open one in Mail to preview). That's handy for development.

To send real email through Gmail, turn on 2-step verification, create an [App Password](https://myaccount.google.com/apppasswords), and set `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` in `.env`. SendGrid, Mailgun, SES etc. work the same way via their SMTP credentials.

If sending fails, registration still succeeds; the attendee sees their ticket on screen and staff can hit **Resend** on the dashboard.

## Event-day scanning

- **Phone / tablet camera:** open `/checkin`, sign in, tap *Start camera*. Browsers only allow camera access on **HTTPS or localhost**, so for phones deploy behind HTTPS or use a tunnel (e.g. `ngrok http 8000`).
- **Barcode scanner on a laptop:** USB/Bluetooth scanners act as keyboards. Click the code field on `/checkin` and scan; the ticket ID is typed and submitted with Enter.
- **Third-party scanner apps:** the QR payload is just the ticket ID (e.g. `TKT-1A2B3C4D5E6F`). Any app can read it; paste or type it into the code field.

## Verifying each step

```bash
pip install -r requirements-dev.txt
pytest
```

The tests cover: all four fields captured in the DB, validation and duplicate-email handling, a unique QR PNG per registration, the email containing an inline QR image, and the full check-in / duplicate / invalid / undo flow.

## Configuration

See [`.env.example`](.env.example): `EVENT_NAME`, `EVENT_DATE`, `EVENT_LOCATION`, `STAFF_PIN`, `SMTP_*`, `MAIL_FROM`, `PORT`, `DATA_DIR`.

## Production notes

- Run behind HTTPS with a real WSGI server, e.g. `pip install gunicorn && gunicorn -w 2 app:app`. Use a single host: data lives in SQLite under `DATA_DIR`.
- Back up `data/event.db`. It contains attendee personal data; keep the repo and `data/` private.
- Ticket IDs are random (48 bits) and act as the ticket secret, so don't publish QR codes.

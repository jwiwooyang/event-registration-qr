# Event Registration + QR Ticketing

A small, self-hosted system for running an event, styled as an 80s hardware terminal (see [docs/DESIGN.md](docs/DESIGN.md)):

1. **Register** – a web form (a four-line CRT screen) collects Full Name, Email, Organization and Contact Number into SQLite.
2. **Generate** – every new registration gets a unique ticket ID and a QR code PNG (`data/qrcodes/`).
3. **Email** – the attendee is emailed their ticket with the QR embedded inline (and attached as a PNG).
4. **Check in** – staff scan the QR with a phone/tablet camera or a USB/Bluetooth barcode scanner and the attendee is marked **Checked in**. Duplicate and invalid tickets are flagged.

Plus a staff **Attendees** dashboard (search, resend email, undo check-in, CSV export).

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # optional, see below
python app.py                 # http://localhost:5000
```

| Page | URL | Who |
| --- | --- | --- |
| Prompt (landing) | `/` | public |
| Booking (registration form) | `/register` | public |
| Event view (date, venue, schedule…) | `/event` | public |
| Ticket (shown after registering) | `/ticket/<id>` | attendee |
| Scanner | `/checkin` | staff (PIN) |
| Attendees dashboard | `/admin` | staff (PIN) |

The staff PIN is `STAFF_PIN` in `.env`. If unset, a random 6-digit PIN is printed in the terminal at startup.

## Customising the event

- Name, date and venue: `EVENT_NAME`, `EVENT_DATE`, `EVENT_LOCATION` in `.env`. The wordmark engraved on the device is the first word of the name.
- Event view content (schedule, speakers, sponsors…): edit [`event.json`](event.json). Each item has a coin icon (`calendar`, `map-pin`, `clock`, `mic`, `ticket`, `users`), a colour and rows of text.
- Look and feel: design tokens are CSS custom properties at the top of `static/style.css`; sounds and animations live in `static/device.js`. Sound can be toggled in the nav bar and is always off on staff pages. Motion respects `prefers-reduced-motion`.

## Email setup

With no `SMTP_HOST` set, emails are written to `data/outbox/<ticket>.eml` (open one in Mail to preview). That's handy for development.

To send real email through Gmail, turn on 2-step verification, create an [App Password](https://myaccount.google.com/apppasswords), and set `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` in `.env`. SendGrid, Mailgun, SES etc. work the same way via their SMTP credentials.

If sending fails, registration still succeeds; the attendee sees their ticket on screen and staff can hit **Resend** on the dashboard.

## Event-day scanning

- **Phone / tablet camera:** open `/checkin`, sign in, tap *Start camera*. Browsers only allow camera access on **HTTPS or localhost**, so for phones deploy behind HTTPS or use a tunnel (e.g. `ngrok http 5000`).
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

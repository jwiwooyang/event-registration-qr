# Event Registration + QR Ticketing: Documentation

A self-hosted system for running one event: people register on a web form, get a QR ticket by email, and staff scan the QR at the door to mark them **Checked in**. It runs as one small Python (Flask) program with one SQLite file, and has a retro-hardware look.

This document is the full reference. For a quick start, see the [README](../README.md).

**Contents**

1. [What it does](#1-what-it-does)
2. [How it fits together](#2-how-it-fits-together)
3. [Install and run](#3-install-and-run)
4. [Configuration reference](#4-configuration-reference)
5. [User guide: attendees](#5-user-guide-attendees)
6. [User guide: staff](#6-user-guide-staff)
7. [Organizer guide](#7-organizer-guide)
8. [Data](#8-data)
9. [HTTP reference](#9-http-reference)
10. [Command-line tools](#10-command-line-tools)
11. [Security](#11-security)
12. [Privacy](#12-privacy)
13. [Reliability and failure behavior](#13-reliability-and-failure-behavior)
14. [Testing and CI](#14-testing-and-ci)
15. [Troubleshooting](#15-troubleshooting)
16. [Project layout](#16-project-layout)
17. [Limits and known gaps](#17-limits-and-known-gaps)
18. [Related documents](#18-related-documents)

---

## 1. What it does

| Step | What happens |
| --- | --- |
| **Register** | The attendee fills in Full Name, Email, Organization and Contact Number and ticks the privacy box. The details are saved in SQLite. |
| **Generate** | Every registration gets a unique ticket ID (`TKT-` plus 12 random hex characters) and a QR code PNG that encodes only that ID. |
| **Email** | The attendee is emailed the ticket with the QR shown inline and attached as a PNG. The ticket also appears on screen straight away. |
| **Check in** | Staff scan the QR with a phone or tablet camera, a USB/Bluetooth barcode scanner, or by typing the code. The attendee is marked **Checked in**. A second scan says **Already checked in**; an unknown code says **Ticket not found**. |

Extras for staff: walk-in registration at the door, undo last check-in, an attendee list with search, edit, resend and delete, a CSV export, an activity log, an offline queue for scans, and automatic database backups.

## 2. How it fits together

```
 Attendee phone ──HTTPS──► reverse proxy / tunnel ──► gunicorn (1 worker, 4 threads) ──► Flask app (app.py)
 Staff phone    ──HTTPS──►                                                                │
                                                                    ┌────────────────────┼────────────────────┐
                                                               SQLite file          QR PNG files        email (SMTP)
                                                             data/event.db         data/qrcodes/      or data/outbox/*.eml
```

- **One process on purpose.** The sign-in and registration rate limits, the email-retry thread and the backup thread all live inside the process. Run one worker with several threads (`gunicorn.conf.py` does this). Do not run copies on several machines.
- **One file for data.** Everything persistent lives under `DATA_DIR` (default `data/`): the database, QR images, saved emails, backups, the session secret and, if you did not set one, the staff PIN. The host needs a disk that survives restarts.
- **No JavaScript framework.** Pages are server-rendered Jinja templates. Three small scripts add behavior: `static/device.js` (the retro console, sound, form flow), `static/checkin.js` (camera scanning, manual entry, offline queue) and `static/admin.js`. Camera decoding uses the bundled [jsQR](../THIRD_PARTY_NOTICES.md).
- **Plain CSS.** All colors, type and spacing are tokens at the top of `static/style.css`. See [DESIGN.md](DESIGN.md) for the design language.

**Background work inside the process**

| Job | What it does |
| --- | --- |
| Email sender | Sends each ticket email on a background thread so registering stays instant. |
| Email retry | A worker retries emails that failed or got stuck. See [section 13](#13-reliability-and-failure-behavior). |
| Backup | Copies the database into `data/backups/` every `BACKUP_EVERY_HOURS`. |

## 3. Install and run

You need Python 3.9 or newer. Use 3.10+ in production to get the patched Pillow and python-dotenv (see [Dependencies](#dependencies)).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-lock.txt      # exact tested versions
cp .env.example .env                      # then edit it
python app.py                             # http://localhost:8000
```

For real use run it with gunicorn:

```bash
gunicorn app:app
```

`gunicorn.conf.py` sets one worker, four threads, a 60 second timeout, request logs on stdout and the port from `PORT` (default 8000). A `Procfile` (`web: gunicorn app:app`) is included for hosts that use one.

**Where to host it.** Pick a host that gives you a persistent disk, one always-on instance, HTTPS and outgoing SMTP. Three ready-made guides:

- [DEPLOY.md](DEPLOY.md): Render (a blueprint, [`render.yaml`](../render.yaml), is included), and what any host needs.
- [DEPLOY_FREE.md](DEPLOY_FREE.md): a free Oracle Cloud server.
- [DEPLOY_LAPTOP.md](DEPLOY_LAPTOP.md): run it on your own computer behind an ngrok tunnel, no card needed.

Vercel is not suitable: it has no persistent disk and cannot run the background threads.

**Phones need HTTPS.** Browsers only allow camera access on HTTPS pages (or `localhost`), so the check-in scanner needs a real HTTPS address.

### Dependencies

`requirements.txt` lists loose minimums and `requirements-lock.txt` pins every package; install from the lock file. Runtime packages are Flask, qrcode, Pillow, python-dotenv and gunicorn. `requirements-dev.txt` adds pytest. CI installs from the lock file and runs `pip-audit` on Python 3.12, and Dependabot proposes weekly updates. Python 3.9 stays on Pillow 11.3.0 and python-dotenv 1.2.1 because newer releases need 3.10; the published advisories against those concern decoding untrusted images and writing `.env` files, neither of which this app does.

## 4. Configuration reference

All settings are environment variables. Put them in `.env` (read at startup) or set them on your host. None are required to try the app locally. Template: [`.env.example`](../.env.example).

### Event

| Variable | Default | Meaning |
| --- | --- | --- |
| `EVENT_NAME` | `Event Registration` | Shown in the page title, emails and ticket. The first word (up to 12 characters, upper-cased) becomes the wordmark engraved on the console. |
| `EVENT_DATE` | `Date to be announced` | Free text, for example `December 4, 2026`. |
| `EVENT_LOCATION` | `Venue to be announced` | Free text. |
| `CAPACITY` | `0` | Maximum registrations. `0` means unlimited. When full, the form says "Registration is full." |

### Staff access

| Variable | Default | Meaning |
| --- | --- | --- |
| `STAFF_PIN` | empty | PIN for `/checkin`, `/walkin` and `/admin`. If empty, a random 6-digit PIN is generated once and kept in `data/staff_pin`. Choose your own, 6+ digits, not a pattern. |
| `STAFF_SESSION_HOURS` | `12` | Staff must sign in again after this long. |
| `LOGIN_LIMIT` | `5` | Wrong PINs allowed per client IP per 15 minutes. Devices that signed in before get four times this. |
| `REGISTER_LIMIT` | `20` | Registrations allowed per client IP per hour. Raise it if many people register from one venue network. |
| `SECRET_KEY` | generated | Signs sessions. If unset, a key is generated once in `data/secret_key` so sessions survive restarts. |

### Email

| Variable | Default | Meaning |
| --- | --- | --- |
| `SMTP_HOST` | empty | Mail server. If empty, nothing is sent: each email is saved as `data/outbox/<ticket>.eml` instead. |
| `SMTP_PORT` | `587` | Uses STARTTLS. |
| `SMTP_USER`, `SMTP_PASSWORD` | empty | Mail login. For Gmail use an App Password. |
| `MAIL_FROM` | empty | Sender address. Falls back to `SMTP_USER`. |

### Site and proxy

| Variable | Default | Meaning |
| --- | --- | --- |
| `PUBLIC_URL` | empty (or `RENDER_EXTERNAL_URL` on Render) | The site's public address, for links in emails. With an `https://` value the session cookie is marked `Secure`. |
| `TRUST_PROXY` | empty | Set to `1` when a reverse proxy, tunnel or host sits in front. Makes the app trust `X-Forwarded-*` headers so visitors are told apart by IP. Only set it when a proxy really is in front. |
| `PORT` | `8000` | Port gunicorn listens on. |
| `DATA_DIR` | `./data` | Where all persistent files live. Put it on the persistent disk. |
| `EVENT_FILE` | `./event.json` | Path to the event-view content file. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`... |
| `WEB_THREADS` | `4` | Threads in the gunicorn worker. |

### Privacy

| Variable | Default | Meaning |
| --- | --- | --- |
| `ORGANIZER_NAME` | empty | Named in the privacy notice. Empty reads as "The organizers". |
| `PRIVACY_CONTACT` | empty | Email address for access and deletion requests. The Attendees page warns until this is set. |
| `PRIVACY_RETENTION` | "We keep your details only as long as needed to run the event, then delete them." | Replace with your real policy, then follow it. |

### Operations

| Variable | Default | Meaning |
| --- | --- | --- |
| `PAGE_SIZE` | `50` | Attendees per page. |
| `BACKUP_EVERY_HOURS` | `24` | Hours between automatic backups. `0` turns them off. |
| `BACKUP_KEEP` | `14` | How many backups to keep. |

### Used only by helper scripts

| Variable | Used by | Meaning |
| --- | --- | --- |
| `NGROK_DOMAIN` | `scripts/start_local.sh` | Your free ngrok domain, for laptop hosting. |
| `ALERT_EMAIL` | `scripts/watchdog.py` | Where outage emails go. Defaults to `PRIVACY_CONTACT`. |

### Event page content

`event.json` fills the public **Event** page (`/event`). It has an `items` list; each item has `key`, `label`, `icon`, `color`, `title` and `rows` (a list of lines of text). An item with empty `rows` is hidden, so you can leave Schedule, Speakers or Sponsors empty until you have content. Icons available: `calendar`, `map-pin`, `clock`, `mic`, `ticket`, `users`. The date and venue items come from `EVENT_DATE` and `EVENT_LOCATION`.

## 5. User guide: attendees

1. **Open the link** you were sent. On the home screen tap **Start** or **Register**.
2. **Fill in** your name, email, organization and phone number. Pressing Enter on a phone keyboard moves to the next line.
3. **Read the privacy notice**, tick the box, and tap **Register**.
4. **Your ticket** appears at once with a QR code, and a copy is emailed to you. Save it to your phone or keep the email. There is a **Print** button for a paper copy.
5. **Lost your ticket?** On the register page tap "Already registered? Resend my ticket" and enter your email. You can ask for a resend about once every 10 minutes per address; the reply is the same whether or not the email exists, so no one can use it to check who is registered.
6. **At the door**, show the QR on your phone or on paper. Staff scan it.

Validation rules: name 2 to 120 characters; a valid email (up to 200); organization required (up to 160); phone 6 to 20 characters of digits with optional `+`, spaces, brackets, dashes and dots; the privacy box must be ticked. Each email can register once.

## 6. User guide: staff

### Sign in

Open `/login` (the **Staff** link in the nav). Enter **your own name** and the **staff PIN**. The name is recorded next to every action you take. You stay signed in for `STAFF_SESSION_HOURS` (12 by default).

### Check-in screen (`/checkin`)

- The top shows three counters: **Checked in**, **Still expected**, **Registered**.
- **Start camera** turns on the camera. Point it at a QR code.
- **No camera?** Type or paste the ticket code into the code field and press **Check in**. USB and Bluetooth barcode scanners work too: click the code field and scan.
- The result panel shows the outcome:
  - **Checked in** (green): name and organization.
  - **Already checked in** (amber): who and when.
  - **Ticket not found.**
- **Undo check-in** reverses the last check-in if you scanned the wrong ticket.
- **Walk-in** opens the walk-in form.

**Offline queue.** If the connection drops, scans are kept in the browser and the screen says so. When the connection returns they are sent with their original scan time and counted. Keep the page open until the queue note disappears.

### Walk-in (`/walkin`)

For people who arrive without a ticket. Enter their four details, confirm they have read the privacy notice, and tap **Register + check in**. They are registered and checked in at once, and a ticket is emailed to the address you entered.

### Attendees (`/admin`)

- **Search** covers name, email, organization, phone and ticket ID, across all attendees, 50 per page.
- Each row can be **resent** (email the ticket again), **edited** (fix a typo; if the email changes, the new address gets the ticket) or **deleted**.
- A **Duplicate?** tag marks two registrations that share a phone number (it ignores country code and leading zeros).
- A banner appears if any ticket could not be emailed.
- **Export CSV** downloads the whole list.
- **Recent activity** shows the last 10 actions (UTC times).

### Sign out

Use **Sign out** in the nav on shared devices.

## 7. Organizer guide

### Before the event

1. Choose a host from [section 3](#3-install-and-run) and deploy.
2. Fill in `.env` (at least `STAFF_PIN`, `PUBLIC_URL`, `TRUST_PROXY` if proxied, the event details, `ORGANIZER_NAME`, `PRIVACY_CONTACT` and the `SMTP_*` settings).
3. Run the readiness checks:
   ```bash
   flask --app app doctor
   flask --app app test-email you@your-inbox
   python scripts/smoke_test.py https://your-site --email you@your-inbox
   ```
4. Start with an empty database. Move `data/event.db` aside if you tested.
5. Work through [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md): real phones, camera scan test, a rehearsal.
6. Optional: a watchdog and an outside uptime monitor ([DEPLOY_LAPTOP.md](DEPLOY_LAPTOP.md) explains both).

### On the day

- Each staff member signs in with their own name.
- Keep one spare scanning device.
- Download the CSV shortly before doors open as a paper fallback.
- Do not deploy or restart during the event.

### After the event

1. Export the CSV and take a final backup.
2. Copy `data/backups/` somewhere safe.
3. If your privacy notice promises deletion, run `flask --app app purge --days N --yes` ([section 10](#10-command-line-tools)).

### Backups

A consistent copy of the database is made every 24 hours into `data/backups/` (newest 14 kept, file mode `600`). Make one by hand with `flask --app app backup`. Backups hold personal data and sit on the same disk as the database, so copy them off the server as well. To restore, stop the app and replace `data/event.db` with a backup file.

## 8. Data

Everything is stored in SQLite (`data/event.db`).

### `attendees`

| Column | Meaning |
| --- | --- |
| `id` | Row number. |
| `ticket_id` | Unique ticket code, `TKT-` plus 12 random hex characters (48 bits). It is the ticket's secret, so do not publish QR codes. |
| `full_name`, `organization`, `phone` | As entered. |
| `email` | Unique, compared without regard to case. |
| `created_at` | Registration time, UTC, ISO format. |
| `email_status` | `pending`, `sending`, `sent`, `failed` or `saved` (written to `data/outbox/` because SMTP is not set). |
| `email_attempts`, `email_attempt_at` | Delivery tries and the time of the latest one. |
| `checked_in_at` | Time of check-in, UTC. Empty means not checked in. |
| `consent_at`, `consent_version` | When the person agreed and to which version of the privacy notice. |

### `audit`

One row per staff action: `id`, `at`, `action` (`register`, `walkin`, `checkin`, `undo`, `resend`, `edit`, `delete`, `purge`), `ticket_id`, `actor` (the staff name), `detail`.

### Schema versions

The schema is upgraded automatically on startup. `PRAGMA user_version` is currently **4**: v2 added `audit`, v3 added the email retry columns, v4 added the consent columns.

### Files under `DATA_DIR`

| Path | Contents |
| --- | --- |
| `event.db` | The database. |
| `qrcodes/` | One QR PNG per ticket. |
| `outbox/` | Saved `.eml` files when SMTP is off. |
| `backups/` | Automatic and manual database copies. |
| `secret_key` | Session signing key (mode `600`). |
| `staff_pin` | Generated PIN, only if `STAFF_PIN` is not set. |

### CSV export columns

`ticket_id, full_name, email, organization, phone, registered_at_utc, email_status, checked_in_at_utc, consent_at_utc, consent_version`. Values starting with `=`, `+`, `-` or `@` are prefixed so spreadsheets do not run them as formulas. Times are UTC.

## 9. HTTP reference

### Pages

| Method and path | Who | Purpose |
| --- | --- | --- |
| `GET /` | public | Home (the console prompt). |
| `GET /event` | public | Event details, from `event.json`. |
| `GET /register`, `POST /register` | public | Registration form and submit. |
| `GET /privacy` | public | Privacy notice. |
| `GET /ticket/<ticket_id>` | holder of the link | The ticket page with the QR. Not cached. |
| `GET /ticket/<ticket_id>/qr.png` | holder of the link | The QR image. Not cached. |
| `GET, POST /resend` | public | Email a ticket again. |
| `GET /healthz` | public | `{"status":"ok"}`, or 503 if the database is unreachable. For uptime monitors. |
| `GET, POST /login`, `POST /logout` | staff | Sign in and out. |
| `GET /checkin` | staff | Scanner. |
| `GET, POST /walkin` | staff | Walk-in registration. |
| `GET /admin` | staff | Attendee list. Query: `q` (search), `page`. |
| `GET, POST /admin/edit/<ticket_id>` | staff | Edit an attendee. |
| `GET /admin/export.csv` | staff | CSV download. |

### JSON API (staff session required)

All are `POST` with a JSON body `{"code": "<ticket id>"}`. Without a staff session they return `401` with `{"status":"error"}`. Codes are upper-cased and trimmed.

| Path | Success | Other outcomes |
| --- | --- | --- |
| `/api/checkin` | `200 {"status":"ok","message":"Checked in", name, organization, ticket_id, checked_in_at, total, checked_in}` | `409 {"status":"duplicate","message":"Already checked in", ...}`; `404 {"status":"invalid"}` |
| `/api/undo` | `200 {"status":"ok","message":"Check-in undone"}` | `404 invalid` |
| `/api/resend` | `200 {"status":"ok","email_status":"..."}` | `429` if sent in the last 30 seconds; `404 invalid` |
| `/api/delete` | `200 {"status":"ok","message":"Attendee deleted"}` | `404 invalid` |

`/api/checkin` also accepts `"at": "<ISO time>"` for scans queued offline. The time is used only if it is in the past and within the last three days; otherwise the server uses the current time.

### Rate limits

| Action | Limit | Response |
| --- | --- | --- |
| Wrong staff PIN | `LOGIN_LIMIT` per IP per 15 minutes (four times that for devices that signed in before) | `429` "Too many attempts" |
| Registration | `REGISTER_LIMIT` per IP per hour | `429` |
| Resend by an attendee | once per 10 minutes per email address | Same neutral message either way |
| Resend by staff | once per 30 seconds per ticket | `429` |

Limits are counted in memory per process, so a server restart clears them.

## 10. Command-line tools

Run with `flask --app app <command>` from the project folder (virtual environment active, `.env` in place).

| Command | What it does |
| --- | --- |
| `doctor` | Checks the configuration is ready for a real event: Python version, PIN strength, `PUBLIC_URL`, event details, privacy contact, SMTP login, writable data folder, database, test data, backups. Prints `ok`, `WARN` or `FIX` per line and exits 1 if anything must be fixed. `--skip-smtp` skips the mail login. |
| `test-email <address>` | Sends a sample ticket through your mail settings to prove delivery and that the QR shows. |
| `backup` | Makes a database backup now. |
| `purge --days N [--yes]` | Lists, or with `--yes` deletes, everyone who registered more than N days ago: rows, QR images, saved emails and their audit entries. Without `--yes` it is a dry run. |

### Scripts

| Script | What it does |
| --- | --- |
| `scripts/smoke_test.py <url> [--email you@inbox]` | Runs the whole attendee journey against a live site: pages, registration, QR, duplicate refusal. With `STAFF_PIN` set it also signs in, scans, undoes, and deletes its test attendee. Standard library only. |
| `scripts/start_local.sh` | Starts the app and an ngrok tunnel on your own computer. See [DEPLOY_LAPTOP.md](DEPLOY_LAPTOP.md). |
| `scripts/watchdog.py` | Checks `/healthz` every minute and emails you when the site stops answering and when it recovers. `--test` sends a sample alert. |

## 11. Security

| Area | What the app does |
| --- | --- |
| **Staff access** | One shared PIN plus a per-person name for the audit log. PIN comparison is constant-time. A successful sign-in starts a fresh session that expires after `STAFF_SESSION_HOURS`. |
| **Brute force** | Wrong-PIN attempts are limited per IP. Devices that signed in before carry a signed `staff_device` cookie (30 days) and get a wider limit, so strangers on the same wifi cannot lock your staff out. |
| **CSRF** | Login, logout, walk-in and edit forms carry a per-session token that must be present and match. The JSON API requires the staff session cookie (`SameSite=Lax`) and a JSON body. |
| **Cookies** | `HttpOnly`, `SameSite=Lax`, and `Secure` when `PUBLIC_URL` is `https://`. |
| **Headers** | `Content-Security-Policy` (scripts and styles only from the site itself, no framing, forms post only to the site), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`. |
| **Caching** | Staff pages and the API are `no-store`; tickets and QR images are `private, no-store` so proxies never keep them. |
| **Spam** | A hidden honeypot field on the form, plus the registration rate limit. |
| **Injection** | SQL uses bound parameters throughout. Templates auto-escape. CSV export defuses formula-leading characters. The redirect after sign-in accepts only paths on the same site. |
| **Ticket secrecy** | Ticket IDs are random (48 bits) and act as the secret, so the ticket page and QR are shown only to someone who has the ID. The resend form never reveals whether an email is registered. |
| **Secrets** | The session key and generated PIN are stored with mode `600`. SMTP credentials come from the environment and are never logged. |
| **Proxies** | With `TRUST_PROXY=1` the app trusts one hop of `X-Forwarded-*`. If it sees those headers without the setting, it logs a warning and the Attendees page shows a banner. |

Not covered: this is one shared PIN, not individual accounts; the rate limits are per process; the software has not had an independent security audit.

## 12. Privacy

- The form requires a ticked consent box, and each registration stores **when** the person agreed and **which version** of the privacy notice (`PRIVACY_VERSION` in `app.py`, currently `2026-11-29`).
- `/privacy` explains what is collected, why, who sees it, how long it is kept and how to ask for deletion. Set `ORGANIZER_NAME`, `PRIVACY_CONTACT` and, if you have one, your real `PRIVACY_RETENTION` text.
- Staff can delete one attendee from the Attendees page. After the event, `purge` deletes in bulk. If your notice promises deletion, schedule it.
- Backups and CSV exports hold personal data. Keep them private and delete copies you no longer need.
- Attendees registered before the consent box existed have no consent record; `doctor` reports how many.
- This describes what the software does. It is not legal advice; if you have attendees in the EU, UK or similar, have the notice reviewed.

## 13. Reliability and failure behavior

| Situation | What happens |
| --- | --- |
| **Email cannot be sent** | Registration still succeeds and the ticket shows on screen. The attendee's status becomes `failed`, the Attendees page shows a banner, and staff can press **Resend**. |
| **Email retries** | Failed emails retry automatically after 2, 4, 8 and 16 minutes, up to 5 attempts in total. Emails stuck in `pending` or `sending` are picked up after 5 minutes. |
| **No SMTP configured** | Emails are saved as `.eml` files in `data/outbox/` and shown as `saved`. |
| **Event is full** | The form says "Registration is full." The capacity check and the insert are one statement, so two people cannot take the last place. |
| **Same email twice** | Refused with a message to check the inbox. |
| **Staff device offline** | Scans queue in the browser with their scan time and are sent when the connection returns. |
| **Server restarts** | Sessions survive (persistent secret key). Rate-limit counters reset. |
| **Server unreachable** | `/healthz` fails, so uptime monitors and the watchdog can alert you. |

## 14. Testing and CI

```bash
pip install -r requirements-dev.txt
pytest
```

There are 92 tests, run in a few seconds. They cover: all four fields captured, validation and duplicate emails, a unique QR per registration, the email's inline QR, the full check-in, duplicate, invalid and undo flow, offline scan times, capacity, rate limits, CSRF, security headers, CSV formula safety, privacy and consent, walk-ins, edit, search and paging, backups, purge, `doctor`, retry logic, and deployment-file consistency.

The tests never read your real `.env`, so they can never send real email.

GitHub Actions ([`.github/workflows/tests.yml`](../.github/workflows/tests.yml)) runs the suite on Python 3.9 and 3.12 on every push and pull request to `main`, plus a `pip-audit` vulnerability check on 3.12.

What automated tests cannot cover, and you must check yourself: real email delivery and spam placement, camera scanning on real phones, Android and Firefox, screen readers, and how the CSV opens in Excel. [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md) lists these.

## 15. Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| Phone camera will not start on `/checkin` | The page is not on HTTPS. Use an HTTPS address or a tunnel. Also check the browser's camera permission. |
| "Too many attempts" at staff login | Too many wrong PINs from one IP. Wait up to 15 minutes, or restart the server to clear limits. |
| Everyone is rate-limited at once, or a banner mentions proxy headers | A proxy is in front but `TRUST_PROXY=1` is not set. Set it. |
| Ticket emails do not arrive | Run `flask --app app test-email you@inbox` and read the error. For Gmail you need an App Password and port 587. Check spam. Port 25 is often blocked by hosts; 587 normally is not. |
| Emails link to the wrong address | Set `PUBLIC_URL` to your real `https://` address. |
| `doctor` says SMTP login failed | Wrong credentials, or the provider blocks the connection. The message includes the reason. |
| Registrations vanish after a restart | The host's disk is temporary. Move `DATA_DIR` to a persistent disk. |
| "Registration is full." | `CAPACITY` is reached. Raise it in `.env` and restart. |
| Site is down | Check the computer or host is on and online, run `scripts/start_local.sh` or restart the service, and read the logs. |
| `pytest` fails on a fresh machine | Install from `requirements-lock.txt` and `requirements-dev.txt`, use Python 3.9+. |

Logs: one line per action (`audit action=checkin ticket=... actor=Name`), plus failed emails and wrong PINs, at `LOG_LEVEL`. Under gunicorn they go to the terminal or your host's log view.

## 16. Project layout

```
app.py                  The whole application: routes, database, email, rate limits, CLI commands
event.json              Content for the public Event page
templates/              Jinja pages (base, index, register, ticket, event, login, checkin, walkin, admin, edit,
                        resend, privacy) and the ticket email; _ui.html holds the shared console components
static/
  style.css             Design tokens and all styling, including the print layout
  device.js             Console behavior: sound, typing, form flow
  checkin.js            Scanner: camera, manual entry, offline queue, undo
  admin.js              Attendee page actions
  vendor/jsQR.js        QR decoder (license alongside)
tests/                  pytest suite (conftest.py keeps tests away from your real .env)
scripts/                smoke_test.py, start_local.sh, watchdog.py
docs/                   This file, DESIGN, DEPLOY, DEPLOY_FREE, DEPLOY_LAPTOP, LAUNCH_CHECKLIST
gunicorn.conf.py        Production server settings
Procfile, render.yaml   Hosting configuration
requirements*.txt       Dependencies (lock file for installs)
.github/                CI workflow and Dependabot
.env.example            Settings template
THIRD_PARTY_NOTICES.md  Licenses of bundled code
```

## 17. Limits and known gaps

- One server and one SQLite file. Do not run several copies, and do not host it where the disk is temporary.
- One shared staff PIN, not per-person accounts.
- Rate limits are in memory and reset on restart.
- No ticket types, payments, wallet passes or second languages.
- The retro look favors a small screen; the design is tested at phone width down to 320 px but Android, Firefox and screen readers were not tested.
- Email delivery depends on your provider; Gmail allows roughly 500 messages a day.
- Times are stored and shown in UTC in the CSV and activity log.

## 18. Related documents

| Document | What it covers |
| --- | --- |
| [README](../README.md) | Quick start and day-to-day notes. |
| [DESIGN.md](DESIGN.md) | The retro-hardware design language and the changes made after device testing. |
| [DEPLOY.md](DEPLOY.md) | Hosting overview and the Render blueprint. |
| [DEPLOY_FREE.md](DEPLOY_FREE.md) | Step by step on a free Oracle Cloud server. |
| [DEPLOY_LAPTOP.md](DEPLOY_LAPTOP.md) | Hosting from your own computer with ngrok, plus the watchdog and outside monitor. |
| [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md) | What to verify before going live. |
| [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) | Licenses of bundled code. |

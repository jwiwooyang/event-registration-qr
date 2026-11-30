# Deploying

The app keeps everything in a SQLite file and a `data/` folder (database, QR images, backups, the staff PIN). So it needs a host that gives it **a disk that survives restarts** and a single always-on process.

## Why not Vercel

Vercel runs code as short-lived serverless functions with no persistent disk, so registrations would vanish whenever a function restarts. It also cannot run the background email-retry and backup threads, and the in-memory rate limits are not shared between instances. Hosting it there would mean porting the app to a hosted Postgres database and scheduled jobs. If you ever want that, it is a separate piece of work.

## Recommended: Render

The repo includes a blueprint ([`render.yaml`](../render.yaml)) and a Python version file (`.python-version`, 3.12, the version the tests run on). Rendering it creates the service, the disk and the settings in one go.

Check [Render's pricing](https://render.com/pricing) first. At the time of writing you need a **paid instance** (about $7 a month) plus a small disk (about $0.25 per GB a month). The free plan cannot attach a disk, and it blocks outgoing mail on port 587, which tickets need.

1. Make a Render account and connect your GitHub account.
2. **New > Blueprint**, choose the `event-registration-qr` repository, and apply.
3. Render asks for the values marked in the blueprint. Fill them in:
   - `STAFF_PIN`: a strong 6-digit PIN (not a pattern like 123456).
   - `EVENT_NAME`, `EVENT_DATE`, `EVENT_LOCATION`: your real details.
   - `ORGANIZER_NAME` and `PRIVACY_CONTACT`: who runs the event, and an email address for data requests.
   - `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`: your mail account. For Gmail that is `smtp.gmail.com` and an App Password. For anything bigger than a small event use SendGrid, Mailgun or SES instead (Gmail allows about 500 emails a day).
4. Wait for the first deploy to go green (Render checks `/healthz`). Your site is at the `https://<name>.onrender.com` address Render shows; the app picks that up automatically for email links.
5. In the service's **Shell** tab run:
   ```bash
   flask --app app doctor
   flask --app app test-email you@your-inbox
   ```
   Fix anything `doctor` lists, and check the test email arrives with the QR showing.
6. From your own computer run the smoke test against the live address:
   ```bash
   python scripts/smoke_test.py https://<name>.onrender.com --email you@your-inbox
   STAFF_PIN=... python scripts/smoke_test.py https://<name>.onrender.com
   ```
7. Work through [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md): real phones, a rehearsal, consent for existing attendees.

### Custom domain
Add the domain under the service's **Settings > Custom Domains**, follow Render's DNS instructions, then set `PUBLIC_URL=https://your.domain` in the environment so email links use it, and redeploy.

### Things to know on Render
- **One instance only.** A disk can only be attached to a single instance, so the app cannot be scaled out, and each deploy restarts it with a short gap. **Do not deploy during the event.**
- Data lives on the disk at `/var/data`. The app makes its own database backups there every 24 hours, but that is the same disk, so copy `/var/data/backups/` somewhere else too (Render's SSH access works for this).
- To start with a clean database, do not carry test data over: use a fresh disk or delete `/var/data/event.db` before real registrations begin.
- Pushes to the connected branch redeploy automatically. Turn auto-deploy off in the service settings if you want to control the timing.

## Free: Oracle Cloud

If you do not want to pay, [DEPLOY_FREE.md](DEPLOY_FREE.md) walks through Oracle's Always Free server (a real server with a disk, so it takes longer to set up than Render).

## No card at all: your own computer

If you cannot pay or get a card, [DEPLOY_LAPTOP.md](DEPLOY_LAPTOP.md) runs the app on your computer behind a free ngrok tunnel. Fine for a small event; the site is only up while the computer is on.

## Other hosts

Any host works if it gives you: a persistent disk or volume, one always-on instance, HTTPS, and outgoing SMTP. Set these and run the same way:

| Setting | Value |
| --- | --- |
| Install | `pip install -r requirements-lock.txt` |
| Start | `gunicorn app:app` (reads `PORT`; config in `gunicorn.conf.py`) |
| Health check | `/healthz` |
| Python | 3.10 or newer (3.12 is what the tests use) |
| Disk / volume | mount it and set `DATA_DIR` to that path |
| Proxy | `TRUST_PROXY=1` |
| URL | `PUBLIC_URL=https://your.domain` |

Fly.io (a volume), Railway (a volume) and a small VPS (the disk is just there) all fit. The rest of the settings are in [`.env.example`](../.env.example).

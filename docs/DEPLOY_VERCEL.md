# Deploying on Vercel

Vercel runs the app as short-lived functions with no permanent disk. When `DATABASE_URL` is set, the app keeps its data in Postgres instead of the SQLite file, and `vercel.json` replaces the background email-retry thread with a job that runs every 15 minutes.

1. Import the GitHub repository as a Vercel project.
2. In the project's **Storage** tab, create a **Neon** Postgres database in **Singapore** (the functions run there too; change `regions` in `vercel.json` if you pick another region) and connect it to the project. This sets `DATABASE_URL`. The app creates its tables on first start.
3. Under **Settings > Environment Variables** add:

| Setting | Value |
| --- | --- |
| `STAFF_PIN` | 6+ digits, not a pattern |
| `CRON_SECRET` | 16+ random characters. Without it, failed emails are not retried automatically |
| `EVENT_NAME`, `EVENT_DATE`, `EVENT_LOCATION` | your event |
| `ORGANIZER_NAME`, `PRIVACY_CONTACT` | shown in the privacy notice |
| `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | your mail account. Without them nobody is emailed and attendees are told to save their QR code |

4. Redeploy so the settings take effect, then run the smoke test against the live address:
   ```bash
   STAFF_PIN=... python scripts/smoke_test.py https://<project>.vercel.app --email you@your-inbox
   ```

`PUBLIC_URL` and `TRUST_PROXY` are filled in automatically. Set `PUBLIC_URL` only for a custom domain.

## Good to know
- **Backups:** the app's own backups are off. Check how far back your database plan can restore, and use **Export CSV** before and during the event.
- **Preview deployments** use the same database as the live site unless you connect a separate one, so do not test with them during an event.
- **Speed:** the first visit after a quiet spell is slower while the function and the database wake up.
- **Existing SQLite data** is not copied over.

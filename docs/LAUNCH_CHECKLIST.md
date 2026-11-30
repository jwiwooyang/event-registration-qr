# Launch checklist

Tick these off before you go live. Section 0 shows which of the four original steps are proven and which still need your own test.

## Three commands that do most of the checking

Run these on the server (or locally with your production `.env`). They tell you what is left, so you do not have to work from this list by hand.

```bash
flask --app app doctor                       # is the configuration ready? lists what to fix and warns about test data
flask --app app test-email you@your-inbox    # sends a real sample ticket through your mail settings
python scripts/smoke_test.py https://your-site --email you@your-inbox    # the whole attendee journey against the live site
STAFF_PIN=... python scripts/smoke_test.py https://your-site             # same, plus sign-in, scan, undo; deletes its test attendee
```

Aim for "0 to fix" from `doctor`, and "All checks passed" from the smoke test. The phone, camera and people steps below are the parts only you can do.

## 0. The four steps

| Step | Proven so far | Still to prove |
| --- | --- | --- |
| 1. Registration form | Test entries were submitted locally and every field landed in the database. | Re-test on the live URL. |
| 2. QR generation | Each registration creates a unique QR image. It was decoded and the ID matched. | Nothing extra. |
| 3. Email | The email is built correctly (QR inline and attached). Only saved as files so far; **never sent to a real inbox.** | Section B. |
| 4. Scanner | The decode and check-in logic works, and the phone layout was checked in the iOS Simulator. **Never scanned with a real camera.** | Section C. |

## A. Hosting
- [ ] Follow [DEPLOY.md](DEPLOY.md) (Render blueprint included; [DEPLOY_FREE.md](DEPLOY_FREE.md) for a free Oracle server, [DEPLOY_LAPTOP.md](DEPLOY_LAPTOP.md) to run from your own computer). Pick a host with a **persistent disk**. The app keeps everything in `data/` (database, QR images, backups). Hosts with a temporary filesystem wipe it on restart.
- [ ] Use **Python 3.10 or later**, so you get the patched Pillow and python-dotenv.
- [ ] Install from the lock file: `pip install -r requirements-lock.txt` (gunicorn is included).
- [ ] Start it with `gunicorn app:app`. The repo's `gunicorn.conf.py` sets one worker with four threads and reads `PORT`, so the rate limits and the email-retry thread live in one process. A `Procfile` is included for hosts that use one.
- [ ] Put it on **HTTPS** with a real domain. Phone cameras refuse to scan over plain HTTP.
- [ ] Create `.env` on the server (it is not in the repo). Start from `.env.example`.

## B. Email (step 3)
- [ ] Choose a sender. A normal Gmail account allows about 500 emails a day; use SendGrid, Mailgun or SES for more.
- [ ] Set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`. For Gmail you need 2-step verification and an App Password.
- [ ] Run `flask --app app test-email you@your-inbox` (or the smoke test with `--email`), then check:
  - [ ] It arrives within a minute.
  - [ ] The QR shows inside the email body (try Gmail, Apple Mail, Outlook if you can).
  - [ ] It is not in spam, and "View ticket" links to your real domain, not localhost.
  - [ ] The attached PNG opens.
- [ ] If you send from your own domain, set up SPF and DKIM so mail is not marked as spam.

## C. Scanner (step 4)
- [ ] On a **real iPhone and a real Android phone**, open `/checkin` over HTTPS, allow the camera, and scan a ticket on another screen and one printed on paper.
- [ ] Try poor light and a dim or cracked screen.
- [ ] Try the fallbacks: typing a code, and a USB barcode scanner on a laptop if you have one.
- [ ] Test the offline queue: airplane mode on, scan, reconnect, confirm it syncs.
- [ ] Test **Walk-in**, **Undo last check-in**, and scanning the same ticket twice (it should say "Already checked in").

## D. Settings to fill in `.env`
- [ ] `STAFF_PIN`: a strong 6-digit PIN, shared only with staff.
- [ ] `PUBLIC_URL`: your `https://` address.
- [ ] `TRUST_PROXY=1`: only if a proxy sits in front. The Attendees page warns you if it should be set.
- [ ] `EVENT_NAME`, `EVENT_DATE`, `EVENT_LOCATION`.
- [ ] `ORGANIZER_NAME` and `PRIVACY_CONTACT`: the Attendees page nags until the contact is set.
- [ ] `CAPACITY`, if you have a seat limit.
- [ ] Edit `event.json` for the schedule, speakers and sponsors. Empty sections stay hidden.

## E. Data and privacy
- [ ] **Start with a clean database.** Move or delete `data/event.db` so no test data carries over (`doctor` warns if it finds `@example.*` addresses).
- [ ] **Three people have no consent record:** Rabano Viviene Tricia Bico, Viviene Rabano, Chae Riu. They registered before the consent checkbox existed. Ask them to re-register or delete them.
- [ ] Read `/privacy` as an attendee would. It describes what the software does and is not legal advice; have it reviewed if you have EU or UK attendees.
- [ ] Decide how long you keep data, set `PRIVACY_RETENTION` to match, and schedule `flask --app app purge --days N --yes` for after the event.
- [ ] **Copy backups off the server.** The app makes a daily copy in `data/backups/`, but that is the same disk.

## F. Dress rehearsal (a day or two before)
- [ ] Run the whole flow with 3 to 5 people on their own phones: register, get the email, scan in.
- [ ] Open the CSV export and check how phone numbers look in Excel.
- [ ] Run the smoke test against the live site (see the top of this file).
- [ ] Check `/healthz` and point a free uptime monitor at it.
- [ ] Confirm the logs show staff actions and any email failures.

## G. Event day
- [ ] Phones or tablets charged, brightness up, a power bank handy.
- [ ] Reliable internet at the entrance, with a hotspot as backup.
- [ ] Each staff member signs in with their own name.
- [ ] Download the CSV attendee list shortly before doors open as a paper fallback.
- [ ] A second scanning device ready.

## After the event
- [ ] Export the CSV, take a final backup, then run the purge if you promised deletion.

## Repo housekeeping
- [ ] Keep an eye on **Dependabot pull requests**. Merge the ones whose tests pass and read the notes on major version jumps. Ones that need Python 3.10+ (for example click 8.5, pytest 9) will fail on the 3.9 test run; wait until you drop 3.9.
- [ ] Never commit `.env`. It is git-ignored; check before sharing the repo.

## Limits to know about
- One server with a SQLite database: do not run it on several machines.
- Rate limits live in memory and reset when the server restarts.
- No ticket types, wallet passes or second languages.
- Android, Firefox, real screen readers and real hardware were not tested, so the rehearsal above is your safety net.

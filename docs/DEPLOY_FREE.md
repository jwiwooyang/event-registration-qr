# Deploying for free on Oracle Cloud

Oracle's "Always Free" tier includes a small virtual server with its own disk. That is exactly what this app needs: one always-on process, a disk that survives restarts, and outgoing mail on port 587. You run the server yourself, so expect about an hour for the first setup.

Oracle's free-tier terms change. Check the current limits at <https://www.oracle.com/cloud/free/> before you start, and treat the points marked **check** below as things to confirm, not promises.

## 1. Before you start
- A **card** for identity verification. You are not charged while you stay on Always Free resources.
- A **domain name** that points at the server. Caddy needs one to get an HTTPS certificate, and phone cameras will not scan over plain HTTP. If you have none, a free subdomain from <https://www.duckdns.org> works.
- Gmail with 2-step verification and an **App Password** (or another SMTP account) for sending tickets.

## 2. Create the server
1. Sign up at oracle.com/cloud/free. **Pick your home region carefully: it cannot be changed later**, and free servers are sometimes out of stock in busy regions.
2. **Compute > Instances > Create instance.**
   - Image: **Ubuntu 24.04**.
   - Shape: an Always Free one. `VM.Standard.E2.1.Micro` (1 GB RAM) is enough for this app. An Ampere A1 (ARM) shape also works and is bigger, but is often out of stock.
   - Networking: keep "assign a public IPv4 address".
   - Upload or paste your SSH public key (or let Oracle generate one and download it).
3. When it is running, note the **public IP**. Under **Networking > IP management** you can reserve it so it never changes.
4. Point your domain's **A record** at that IP (for DuckDNS, set it in their dashboard).

## 3. Open the web ports
Two separate firewalls block ports 80 and 443 by default. Open both.

1. In the Oracle console: your instance > its **subnet** > **Security list** > **Add ingress rules**: source `0.0.0.0/0`, TCP, destination port `80`, and again for `443`.
2. On the server itself (Oracle's Ubuntu image ships with restrictive iptables rules):
   ```bash
   ssh ubuntu@YOUR_IP
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo apt-get update && sudo apt-get install -y iptables-persistent
   sudo netfilter-persistent save
   ```
   Do **not** open port 8000: the app only listens locally, and Caddy talks to it.

## 4. Install the app
```bash
sudo apt-get install -y python3 python3-venv git
```

The repository is private, so give the server a read-only **deploy key**:
```bash
ssh-keygen -t ed25519 -f ~/.ssh/deploy -N ""
cat ~/.ssh/deploy.pub
```
On GitHub open the repository > **Settings > Deploy keys > Add deploy key**, paste that line, leave "write access" unticked. Then:
```bash
printf 'Host github.com\n  IdentityFile ~/.ssh/deploy\n' >> ~/.ssh/config
git clone git@github.com:jwiwooyang/event-registration-qr.git app
cd app
python3 -m venv .venv
.venv/bin/pip install -r requirements-lock.txt
cp .env.example .env
chmod 600 .env
nano .env
```
Set at least these in `.env` (the full list is in [`.env.example`](../.env.example)):
```
STAFF_PIN=a-strong-6-digit-pin
PUBLIC_URL=https://your.domain
TRUST_PROXY=1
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
Data (database, QR images, backups) goes in `/home/ubuntu/app/data/` on the server's disk, which survives restarts.

## 5. Run it as a service
Create `/etc/systemd/system/event.service` (`sudo nano ...`):
```ini
[Unit]
Description=Event registration
After=network-online.target
Wants=network-online.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/app
ExecStart=/home/ubuntu/app/.venv/bin/gunicorn app:app --bind 127.0.0.1:8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now event
systemctl status event          # should say "active (running)"
curl -s http://127.0.0.1:8000/healthz
```

## 6. HTTPS with Caddy
Install Caddy from its official repository (<https://caddyserver.com/docs/install#debian-ubuntu-raspbian>), then put this in `/etc/caddy/Caddyfile`, replacing everything in it:
```
your.domain {
    reverse_proxy 127.0.0.1:8000
}
```
```bash
sudo systemctl reload caddy
```
Caddy gets and renews the certificate by itself. Open `https://your.domain/healthz`; it should answer ok.

## 7. Check it is ready
```bash
cd ~/app
.venv/bin/flask --app app doctor
.venv/bin/flask --app app test-email you@your-inbox
```
Fix anything `doctor` lists, and check the test email arrives with the QR showing. Then from your own computer:
```bash
python scripts/smoke_test.py https://your.domain --email you@your-inbox
STAFF_PIN=... python scripts/smoke_test.py https://your.domain
```
Finish with [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md): real phones, a rehearsal, consent for existing attendees. Start with an empty database: do not copy your local `data/` folder over.

## Things to know
- **Idle servers may be reclaimed. Check this.** Oracle has said it may reclaim Always Free servers that sit nearly idle for a week. A quiet registration site could look idle. Watch your account email for notices, and ask Oracle's documentation whether upgrading the account to "Pay As You Go" (which stays free within the Always Free limits) exempts you. Backups below are your protection either way.
- **Copy backups off the server.** The app makes a daily copy in `data/backups/`, but that is the same disk. From your own computer, every day and again before doors open:
  ```bash
  scp -r ubuntu@YOUR_IP:app/data/backups ./event-backups-$(date +%F)
  ```
- **Updating:** `cd ~/app && git pull && .venv/bin/pip install -r requirements-lock.txt && sudo systemctl restart event`. There is a few seconds' gap, so **do not update during the event**.
- **Logs:** `journalctl -u event -f` shows staff actions and email failures.
- **Mail:** Oracle blocks outgoing port 25 but normally allows 587, which is what the app uses. If `test-email` times out, that is the first thing to check.
- **Updates to the OS:** run `sudo apt-get update && sudo apt-get upgrade` now and then, but not on event day.
- One server, one process: do not run it on several machines.

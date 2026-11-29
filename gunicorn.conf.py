"""Production settings for `gunicorn app:app` (picked up automatically from this directory).

One worker with several threads on purpose: the login/registration rate limits and the email-retry and backup
threads live inside the process, so a single worker keeps them consistent. SQLite handles this load easily.
"""
import os

bind = f"0.0.0.0:{os.getenv('PORT', '8000')}"
workers = 1
threads = int(os.getenv("WEB_THREADS", "4"))
timeout = 60
accesslog = "-"   # request log to stdout
errorlog = "-"    # errors and the app's own log lines to stderr

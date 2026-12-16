#!/usr/bin/env python3
"""
The Pleasant Ridge Gazette — Sanitized Evergy Outage Watcher (Gmail IMAP)
Checks Gmail for the latest email from noreply@alerts.evergy.com and writes
a strictly sanitized, public-safe status flag (no street address or email PII)
to data/power_status.json and public/data/power_status.json.
"""

import email
import imaplib
import json
import os
from datetime import datetime, timezone
from email.header import decode_header
from email.utils import parsedate_to_datetime

GAZETTE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDS_FILE = r"C:\Constellation\data\imap_credentials.json"
OUT_PATHS = [
    os.path.join(GAZETTE_DIR, "data", "power_status.json"),
    os.path.join(GAZETTE_DIR, "public", "data", "power_status.json"),
]


def get_credentials():
    user = os.environ.get("GMAIL_IMAP_USER", "").strip()
    pw = os.environ.get("GMAIL_IMAP_PASS", "").strip()
    if user and pw:
        return user, pw
    if os.path.exists(CREDS_FILE):
        with open(CREDS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d.get("user", "").strip(), d.get("app_password", "").strip()
    return None, None


def decode_mime_str(val):
    if not val:
        return ""
    parts = decode_header(val)
    out = []
    for chunk, enc in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(chunk)
    return "".join(out).strip()


def main():
    user, pw = get_credentials()
    if not user or not pw:
        print("[POWER] No IMAP credentials available; skipping Evergy Gmail check.")
        return

    imap = imaplib.IMAP4_SSL("imap.gmail.com", 993)
    try:
        imap.login(user, pw)
        status, _ = imap.select('"[Gmail]/All Mail"', readonly=True)
        if status != "OK":
            imap.select("INBOX", readonly=True)

        typ, data = imap.search(None, 'FROM', '"noreply@alerts.evergy.com"')
        if typ != "OK" or not data or not data[0].strip():
            print("[POWER] No Evergy alert emails found.")
            return

        msg_ids = data[0].split()
        latest_id = msg_ids[-1]
        typ, msg_data = imap.fetch(latest_id, "(BODY.PEEK[HEADER.FIELDS (SUBJECT DATE)])")
        if typ != "OK" or not msg_data or not msg_data[0]:
            return

        msg = email.message_from_bytes(msg_data[0][1])
        subject = decode_mime_str(msg.get("Subject", ""))
        date_raw = msg.get("Date", "")
        try:
            last_dt = parsedate_to_datetime(date_raw).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            last_dt = date_raw

        subj_low = subject.lower()
        if "new outage" in subj_low or ("outage" in subj_low and "restored" not in subj_low):
            power_state = "OUTAGE_ACTIVE"
            label = "Outage Active"
        else:
            power_state = "NORMAL"
            label = "Normal"

        payload = {
            "status": power_state,
            "label": label,
            "lastAlertSubject": "New Outage" if power_state == "OUTAGE_ACTIVE" else "Outage Restored",
            "lastAlertAt": last_dt,
            "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "Evergy Alerts (Sanitized)",
        }

        for p in OUT_PATHS:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            print(f"[SAVED] {p}")

        print(f"[SUCCESS] Evergy Power Status: {label} (last alert: {payload['lastAlertSubject']} @ {last_dt})")
    finally:
        try:
            imap.logout()
        except Exception:
            pass


if __name__ == "__main__":
    main()

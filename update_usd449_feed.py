#!/usr/bin/env python3
"""
The Pleasant Ridge Gazette — Automated USD 449 Dispatch Scraper
Pulls live district events from https://www.easton449.org/api/calendars/133491/events
and updates data/usd449.json, data/usd449.js, public/data/usd449.json, and public/data/usd449.js.
"""

import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

GAZETTE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_PATHS = [
    os.path.join(GAZETTE_DIR, "data", "usd449.json"),
    os.path.join(GAZETTE_DIR, "public", "data", "usd449.json"),
]
JS_PATHS = [
    os.path.join(GAZETTE_DIR, "data", "usd449.js"),
    os.path.join(GAZETTE_DIR, "public", "data", "usd449.js"),
]

CAL_API = "https://www.easton449.org/api/calendars/133491/events"

TIER1_RE = re.compile(
    r"no school|1/2 day|half day|early release|late start|break|holiday|grading|"
    r"end of.*quarter|end of.*semester|closed|conference|in-?service|professional dev",
    re.I,
)
TIER2_RE = re.compile(
    r"deadline|due|picture|retake|form|permission|physical|fee|order|part(?:y|ies)|"
    r"hot chocolate|grinchmas|dress|spirit|concert|band|choir|induction|ceremony|"
    r"meeting|board|fine arts|showcase|banquet",
    re.I,
)


def detect_scope(title: str, cal_name: str):
    text = f"{title} {cal_name}".upper()
    scopes = []
    if re.search(r"\bPRES\b|ELEMENTARY", text):
        scopes.append("pres")
    if re.search(r"\bPRMS\b|MIDDLE SCHOOL|\bMS\b", text):
        scopes.append("prms")
    if re.search(r"\bPRHS\b|HIGH SCHOOL|\bHS\b", text):
        scopes.append("prhs")
    if not scopes:
        return ["district"], "All Grades PK–12"
    labels = {"pres": "PK–5", "prms": "6–8", "prhs": "9–12"}
    return scopes, ", ".join(labels[s] for s in scopes)


def fmt_time(ev: dict):
    st = ev.get("start_time") or ""
    if ev.get("all_day") or not st or st == "00:00:00":
        m = re.search(r"@\s*(\d{1,2}:\d{2}\s*(?:AM|PM)?)", ev.get("title", ""), re.I)
        if m:
            return m.group(1).strip(), "", m.group(1).strip()
        return "", "", "See District Calendar"
    try:
        dt = datetime.strptime(st[:8], "%H:%M:%S")
        t_str = dt.strftime("%I:%M %p").lstrip("0")
        return t_str, "", t_str
    except Exception:
        return "", "", st


def fmt_date_badge(date_str: str):
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return dt.strftime("%a, %b %d").replace(" 0", " ")
    except Exception:
        return date_str


def main():
    now_ct = datetime.now(timezone(timedelta(hours=-6)))
    start_dt = now_ct.date()
    end_dt = start_dt + timedelta(days=13)

    url = (
        f"{CAL_API}?start_date={start_dt.isoformat()}"
        f"&end_date={end_dt.isoformat()}&view_source=event-slider"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (PleasantRidgeGazette/2.0)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    events = payload.get("data", {}).get("events", [])
    print(f"[USD449] Fetched {len(events)} live events ({start_dt} to {end_dt})")

    # Load existing file to preserve meta.buildings, mealPricing, and lunchline template
    existing = {}
    if os.path.exists(OUT_PATHS[0]):
        try:
            with open(OUT_PATHS[0], "r", encoding="utf-8") as f:
                existing = json.load(f)
        except Exception:
            existing = {}

    tier1, tier2, tier3 = [], [], []
    seen = set()

    for ev in sorted(events, key=lambda x: (x.get("start_date", ""), x.get("start_time") or "")):
        title = (ev.get("title") or "").strip()
        sdate = (ev.get("start_date") or "")[:10]
        if not title or not sdate or (sdate, title) in seen:
            continue
        seen.add((sdate, title))

        scope, grades_label = detect_scope(title, ev.get("calendar_name") or "")
        st_str, en_str, t_str = fmt_time(ev)
        date_badge = fmt_date_badge(sdate)
        loc = (ev.get("address") or "").strip() or "USD 449 / Easton Campus"
        desc = re.sub(r"<[^>]+>", " ", ev.get("description") or "").strip()
        if not desc:
            desc = f"Official USD 449 district calendar event ({ev.get('calendar_name') or 'District'})."

        item = {
            "id": f"usd449-{ev.get('id', len(seen))}",
            "title": title,
            "date": date_badge,
            "startTime": st_str,
            "endTime": en_str,
            "time": t_str,
            "scope": scope,
            "grades": [],
            "gradesLabel": grades_label,
            "location": loc,
            "description": desc,
            "actionUrl": ev.get("event_url") or "https://www.easton449.org/page/page_calendar?calID=133491",
            "actionLabel": "District Calendar",
        }

        if TIER1_RE.search(title):
            item["badge"] = "Schedule / Calendar"
            item["badgeType"] = "amber"
            tier1.append(item)
        elif TIER2_RE.search(title):
            item["badge"] = "Parent / Student Info"
            item["badgeType"] = "green"
            tier2.append(item)
        else:
            item["badge"] = "Athletics & Gatherings"
            item["badgeType"] = "blue"
            item["admission"] = "See District Listing"
            tier3.append(item)

    date_range_str = f"{start_dt.strftime('%b %d').replace(' 0', ' ')} – {end_dt.strftime('%b %d, %Y').replace(' 0', ' ')}"
    iso_week = start_dt.isocalendar()[1]

    meta = existing.get("meta", {})
    meta["edition"] = f"Vol. II · Week {iso_week} Dispatch (Live District Feed)"
    meta["dateRange"] = date_range_str
    meta["asOf"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["source"] = "https://www.easton449.org/page/page_calendar?calID=133491"

    output = {
        "meta": meta,
        "tier1_schedule_disruptions": tier1,
        "tier2_gear_deadlines_action": tier2,
        "tier3_marquee_gatherings": tier3,
        "tier4_lunchline_tracker": existing.get("tier4_lunchline_tracker", []),
    }

    for path in OUT_PATHS:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
        print(f"[SAVED] {path}")

    js_content = f"// Auto-generated by update_usd449_feed.py\nwindow.GAZETTE_USD449_DATA = {json.dumps(output, indent=2, ensure_ascii=False)};\n"
    for path in JS_PATHS:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(js_content)
        print(f"[SAVED] {path}")

    print(f"[SUCCESS] USD 449 Dispatch updated: {len(tier1)} Tier 1, {len(tier2)} Tier 2, {len(tier3)} Tier 3 events.")


if __name__ == "__main__":
    main()

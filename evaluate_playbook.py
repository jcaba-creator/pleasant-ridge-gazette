#!/usr/bin/env python3
"""
The Pleasant Ridge Gazette — Cross-Domain Playbook & Exception Engine
Synthesizes Fuel, 5-Store Groceries, USD 449 Dispatch, NWS Weather/Alerts,
USGS Stranger Creek Hydrology, Open-Meteo Soil/Frost/Wind, and Open-Meteo AQI
into actionable exceptions and 4-Zone Playbook cards.

Outputs:
  - data/playbook.json, data/playbook.js
  - public/data/playbook.json, public/data/playbook.js

Optional Push Notifications (zero-cost via GitHub Secrets or local env):
  - NTFY_TOPIC         -> https://ntfy.sh/<topic>
  - ALERT_WEBHOOK_URL  -> JSON POST (Discord/Slack/Google Chat)
  - SMTP_USER / SMTP_PASS / ALERT_EMAIL_TO -> Gmail SSL digest
"""

import json
import os
import re
import smtplib
import ssl
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

GAZETTE_DIR = os.path.dirname(os.path.abspath(__file__))

OUT_JSON = [
    os.path.join(GAZETTE_DIR, "data", "playbook.json"),
    os.path.join(GAZETTE_DIR, "public", "data", "playbook.json"),
]
OUT_JS = [
    os.path.join(GAZETTE_DIR, "data", "playbook.js"),
    os.path.join(GAZETTE_DIR, "public", "data", "playbook.js"),
]
STATE_PATH = os.path.join(GAZETTE_DIR, "data", "alert_state.json")

# Upstream endpoints
NWS_GRID_URL = "https://api.weather.gov/gridpoints/EAX/34,68/forecast/hourly"
NWS_ALERTS_URL = "https://api.weather.gov/alerts/active?zone=KSZ103"
USGS_URL = "https://waterservices.usgs.gov/nwis/iv/?format=json&sites=06891850&parameterCd=00065"
OPEN_METEO_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude=39.345&longitude=-95.115"
    "&hourly=temperature_2m,wind_gusts_10m,soil_temperature_0cm,precipitation_probability"
    "&temperature_unit=fahrenheit&wind_speed_unit=mph&forecast_days=3&timezone=America%2FChicago"
)
AQI_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality"
    "?latitude=39.345&longitude=-95.115&current=us_aqi,pm2_5"
)
PATHOGEN_URL = "https://pleasant-ridge-gazette-public.vercel.app/api/pathogen-radar/"


def fetch_json(url, headers=None, timeout=10):
    hdrs = {"User-Agent": "ThePleasantRidgeGazette/2.0", "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def load_local_json(rel_path):
    p = os.path.join(GAZETTE_DIR, rel_path)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def parse_usd449_upcoming(usd449, now_ct):
    """Find Tier 1 disruptions occurring within the next 72 hours."""
    upcoming = []
    year = now_ct.year
    today = now_ct.date()
    cutoff = today + timedelta(days=3)

    for ev in usd449.get("tier1_schedule_disruptions", []):
        d_str = ev.get("date", "")
        # Format like "Fri, Dec 18"
        m = re.search(r"([A-Za-z]{3})\s+(\d{1,2})", d_str)
        if not m:
            continue
        try:
            dt = datetime.strptime(f"{m.group(1)} {m.group(2)} {year}", "%b %d %Y").date()
            if dt < today - timedelta(days=30):
                dt = dt.replace(year=year + 1)
            if today <= dt <= cutoff:
                upcoming.append((dt.isoformat(), ev.get("title", "District Event"), d_str))
        except Exception:
            continue
    return upcoming


def send_notifications(new_alerts, overall_status):
    if not new_alerts:
        return {"sent": False, "reason": "no_new_alerts"}

    lines = [f"[Pleasant Ridge Gazette — {overall_status}] {len(new_alerts)} new corridor alert(s):"]
    for a in new_alerts:
        lines.append(f"• [{a['severity']}] {a['title']}: {a['summary']} ({a['zone']})")
    body = "\n".join(lines)
    sent_channels = []

    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip()
    if ntfy_topic:
        try:
            req = urllib.request.Request(
                f"https://ntfy.sh/{ntfy_topic}",
                data=body.encode("utf-8"),
                headers={
                    "Title": f"Gazette Alert: {overall_status}",
                    "Priority": "high" if overall_status == "RED" else "default",
                },
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10).read()
            sent_channels.append("ntfy")
        except Exception as e:
            print(f"[WARN] ntfy failed: {e}")

    webhook = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
    if webhook:
        try:
            payload = json.dumps({"text": body, "content": body}).encode("utf-8")
            req = urllib.request.Request(
                webhook,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10).read()
            sent_channels.append("webhook")
        except Exception as e:
            print(f"[WARN] webhook failed: {e}")

    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    email_to = os.environ.get("ALERT_EMAIL_TO", "").strip()
    if smtp_user and smtp_pass and email_to:
        try:
            msg = EmailMessage()
            msg["Subject"] = f"[Pleasant Ridge Gazette] {overall_status}: {new_alerts[0]['title']}"
            msg["From"] = smtp_user
            msg["To"] = email_to
            msg.set_content(body)
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=15) as srv:
                srv.login(smtp_user, smtp_pass)
                srv.send_message(msg)
            sent_channels.append("email")
        except Exception as e:
            print(f"[WARN] email failed: {e}")

    return {"sent": bool(sent_channels), "channels": sent_channels}


def main():
    now_ct = datetime.now(timezone(timedelta(hours=-6)))
    gas = load_local_json("gas_prices.json")
    groceries = load_local_json(os.path.join("data", "groceries.json"))
    usd449 = load_local_json(os.path.join("data", "usd449.json"))

    exceptions = []
    signals = {}

    # 1. USGS Stranger Creek (06891850)
    creek_ft = None
    try:
        u = fetch_json(USGS_URL)
        series = u.get("value", {}).get("timeSeries", [])
        if series:
            val = series[0].get("values", [{}])[0].get("value", [{}])[0].get("value")
            if val is not None:
                creek_ft = float(val)
    except Exception as e:
        print(f"[WARN] USGS fetch: {e}")

    signals["strangerCreekFt"] = creek_ft
    if creek_ft is not None:
        if creek_ft >= 15.0:
            exceptions.append({
                "id": "hydro-red",
                "severity": "RED",
                "category": "Hydrology",
                "title": f"Stranger Creek Flood Risk ({creek_ft:.1f} ft)",
                "summary": "Low-water crossings on 247th St & Mill St approaching flood stage (17.0 ft). Reroute Zone 4 transit.",
                "zone": "Zone 4: On the Road",
            })
        elif creek_ft >= 12.0:
            exceptions.append({
                "id": "hydro-amber",
                "severity": "AMBER",
                "category": "Hydrology",
                "title": f"Stranger Creek Rising ({creek_ft:.1f} ft)",
                "summary": "Monitor Easton bridge approaches; avoid low-water crossings after heavy rain.",
                "zone": "Zone 4: On the Road",
            })

    # 2. Open-Meteo 72h Air, Soil Temp, Wind Gusts
    min_temp_48h = None
    min_soil_48h = None
    max_gust_24h = None
    try:
        om = fetch_json(OPEN_METEO_URL)
        h = om.get("hourly", {})
        temps = [x for x in (h.get("temperature_2m") or [])[:48] if x is not None]
        soils = [x for x in (h.get("soil_temperature_0cm") or [])[:48] if x is not None]
        gusts = [x for x in (h.get("wind_gusts_10m") or [])[:24] if x is not None]
        if temps:
            min_temp_48h = min(temps)
        if soils:
            min_soil_48h = min(soils)
        if gusts:
            max_gust_24h = max(gusts)
    except Exception as e:
        print(f"[WARN] Open-Meteo fetch: {e}")

    signals["minAirTemp48hF"] = min_temp_48h
    signals["minSoilTemp48hF"] = min_soil_48h
    signals["maxWindGust24hMph"] = max_gust_24h

    if min_temp_48h is not None and min_temp_48h <= 28.0:
        sev = "RED" if min_temp_48h <= 20.0 else "AMBER"
        exceptions.append({
            "id": f"freeze-{sev.lower()}",
            "severity": sev,
            "category": "Homestead & Weather",
            "title": f"Hard Freeze Window ({min_temp_48h:.0f}°F Low / {min_soil_48h:.0f}°F Soil)",
            "summary": "Check livestock waterers, outdoor spigots, and barn heat lamps before nightfall.",
            "zone": "Zone 1: AM Shift / Zone 3: PM Shift",
        })

    if max_gust_24h is not None and max_gust_24h >= 20.0:
        exceptions.append({
            "id": "wind-burn-amber",
            "severity": "AMBER",
            "category": "Burn & Property",
            "title": f"High Wind Gusts ({max_gust_24h:.0f} mph)",
            "summary": "Hold brush burns and outdoor spraying over the next 24 hours.",
            "zone": "Zone 3: PM Shift",
        })

    # 3. Open-Meteo US AQI
    us_aqi = None
    try:
        aq = fetch_json(AQI_URL)
        us_aqi = aq.get("current", {}).get("us_aqi")
    except Exception as e:
        print(f"[WARN] AQI fetch: {e}")

    signals["usAqi"] = us_aqi
    if us_aqi is not None and us_aqi >= 101:
        exceptions.append({
            "id": "aqi-amber",
            "severity": "AMBER",
            "category": "Air Quality",
            "title": f"Elevated US AQI ({us_aqi})",
            "summary": "Unhealthy air quality for sensitive groups; limit prolonged outdoor exertion.",
            "zone": "Zone 1: AM Shift",
        })

    # 4. NWS Active Alerts (KSZ103)
    try:
        alerts_json = fetch_json(NWS_ALERTS_URL, headers={"Accept": "application/geo+json"})
        for feat in alerts_json.get("features", [])[:3]:
            props = feat.get("properties", {})
            ev_name = props.get("event", "NWS Alert")
            exceptions.append({
                "id": f"nws-{re.sub(r'[^a-z0-9]+', '-', ev_name.lower()).strip('-')}",
                "severity": "RED" if props.get("severity") in ("Extreme", "Severe") else "AMBER",
                "category": "NWS Alert",
                "title": ev_name,
                "summary": props.get("headline") or "Active National Weather Service advisory for Leavenworth County.",
                "zone": "Zone 4: On the Road",
            })
    except Exception as e:
        print(f"[WARN] NWS Alerts fetch: {e}")

    # 5. USD 449 Tier 1 Disruptions in next 72 hours
    upcoming_school = parse_usd449_upcoming(usd449, now_ct)
    signals["usd449Upcoming72h"] = [f"{d}: {t}" for _, t, d in upcoming_school]
    if upcoming_school:
        summary_list = "; ".join(f"{t} ({d})" for _, t, d in upcoming_school[:3])
        exceptions.append({
            "id": f"usd449-72h-{upcoming_school[0][0]}",
            "severity": "AMBER",
            "category": "USD 449 Schedule",
            "title": f"{len(upcoming_school)} School Schedule Shift(s) in Next 72h",
            "summary": summary_list,
            "zone": "Zone 2: W2 Office / Family Logistics",
        })

    # 6. CDC Pathogen Radar
    try:
        pr = fetch_json(PATHOGEN_URL)
        signals["pathogenWarning"] = bool(pr.get("warningActive"))
        signals["pathogenSampleDate"] = pr.get("sampleDate")
        if pr.get("warningActive"):
            dom = pr.get("dominantPathogen", {})
            exceptions.append({
                "id": f"pathogen-{pr.get('sampleDate', 'surge')}",
                "severity": "AMBER",
                "category": "Pathogen Radar",
                "title": f"{dom.get('name', 'Respiratory')} Surge ({dom.get('category', 'High')})",
                "summary": pr.get("actionable", {}).get("schoolForecast")
                or "Elevated wastewater viral load in Leavenworth County; prep contingency childcare & meds.",
                "zone": "Zone 2: W2 Office",
            })
    except Exception as e:
        print(f"[WARN] Pathogen fetch: {e}")

    # 7. Errand & Budget Optimization (Fuel + Groceries)
    cheapest_fuel = gas.get("cheapest_station", {})
    fuel_name = cheapest_fuel.get("name", "Corridor Station")
    fuel_price = cheapest_fuel.get("price")
    max_tank_savings = gas.get("max_tank_savings")

    stores = groceries.get("stores", [])
    optimal_store = min(stores, key=lambda s: s.get("true_total", 9999)) if stores else {}
    store_name = optimal_store.get("name", "Optimal Store")
    store_total = optimal_store.get("true_total")

    signals["cheapestFuel"] = {"name": fuel_name, "price": fuel_price, "savings15Gal": max_tank_savings}
    signals["optimalGrocery"] = {"name": store_name, "trueTotal": store_total}

    # Build Cross-Domain Playbook Cards
    playbook_cards = []
    if fuel_price and store_total:
        playbook_cards.append({
            "id": "play-errand-loop",
            "zone": "Zone 4: On the Road",
            "title": "Optimal Corridor Errand Loop",
            "detail": (
                f"Fill up at {fuel_name} (${fuel_price:.2f}/gal, saves ${max_tank_savings:.2f}/tank) "
                f"and run grocery pickup at {store_name} (${store_total:.2f} true basket total)."
            ),
            "status": "green",
        })

    if upcoming_school:
        playbook_cards.append({
            "id": "play-school-prep",
            "zone": "Zone 2: W2 Office",
            "title": "72-Hour School Schedule Shift",
            "detail": f"Adjust pickup/childcare coverage for: {'; '.join(f'{t} ({d})' for _, t, d in upcoming_school[:3])}.",
            "status": "amber",
        })

    if min_temp_48h is not None and min_temp_48h <= 32.0:
        playbook_cards.append({
            "id": "play-homestead-freeze",
            "zone": "Zone 1: AM Shift",
            "title": "Homestead Freeze & Soil Check",
            "detail": (
                f"48h low {min_temp_48h:.0f}°F (soil {min_soil_48h:.0f}°F), max gust {max_gust_24h or 0:.0f} mph, "
                f"Stranger Creek {creek_ft or 0:.1f} ft, US AQI {us_aqi or 'N/A'}."
            ),
            "status": "amber" if min_temp_48h <= 28.0 else "green",
        })

    # Determine overall status
    if any(e["severity"] == "RED" for e in exceptions):
        overall = "RED"
    elif exceptions:
        overall = "AMBER"
    else:
        overall = "GREEN"

    # Diff against previous alert state for notifications
    prev_state = {}
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                prev_state = json.load(f)
        except Exception:
            prev_state = {}

    prev_ids = set(prev_state.get("active_ids", []))
    curr_ids = [e["id"] for e in exceptions]
    new_alerts = [e for e in exceptions if e["id"] not in prev_ids]

    notify_result = send_notifications(new_alerts, overall)

    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(
            {
                "updated_at": now_ct.isoformat(),
                "overall_status": overall,
                "active_ids": curr_ids,
            },
            f,
            indent=2,
        )

    output = {
        "updatedAt": now_ct.isoformat(),
        "updatedHuman": now_ct.strftime("%A, %b %d, %Y · %I:%M %p CT").replace(" 0", " "),
        "overallStatus": overall,
        "exceptionCount": len(exceptions),
        "exceptions": exceptions,
        "playbookCards": playbook_cards,
        "signals": signals,
        "notification": notify_result,
    }

    for p in OUT_JSON:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
        print(f"[SAVED] {p}")

    js_text = f"// Auto-generated by evaluate_playbook.py\nwindow.GAZETTE_PLAYBOOK_DATA = {json.dumps(output, indent=2, ensure_ascii=False)};\n"
    for p in OUT_JS:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(js_text)
        print(f"[SAVED] {p}")

    print(f"[SUCCESS] Playbook evaluated: {overall} ({len(exceptions)} exceptions, {len(playbook_cards)} cards)")


if __name__ == "__main__":
    main()

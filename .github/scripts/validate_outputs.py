#!/usr/bin/env python3
"""Validate generated agenda data before publishing GitHub Pages."""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from icalendar import Calendar

ROOT = Path(__file__).resolve().parents[2]
TZ = ZoneInfo("Europe/Paris")
NOW = datetime.now(TZ)
VTT_TERMS = ("vtt", "vttae", "enduro", "endurando", "cross-country", "downhill")


def as_local(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)
    if isinstance(value, date):
        return datetime.combine(value, time.min, TZ)
    raise ValueError(f"Type de date ICS inattendu : {type(value).__name__}")


def validate_calendar(path: Path):
    if not path.exists() or path.stat().st_size == 0:
        raise ValueError(f"{path.name}: fichier absent ou vide")
    cal = Calendar.from_ical(path.read_bytes())
    events = list(cal.walk("VEVENT"))
    if not events:
        raise ValueError(f"{path.name}: aucun VEVENT")
    uids = set()
    for number, event in enumerate(events, 1):
        uid = str(event.get("UID", "")).strip()
        if not uid or uid in uids:
            raise ValueError(f"{path.name}: UID absent ou doublonné à l'événement {number}")
        uids.add(uid)
        start_prop = event.get("DTSTART")
        if not start_prop:
            raise ValueError(f"{path.name}: DTSTART absent à l'événement {number}")
        start = start_prop.dt
        end_prop = event.get("DTEND")
        if end_prop:
            end = end_prop.dt
            if as_local(end) <= as_local(start):
                raise ValueError(f"{path.name}: DTEND non postérieur à DTSTART pour {uid}")
            # DTEND est exclusif pour les événements sur journée entière.
            if isinstance(end, date) and not isinstance(end, datetime):
                if end <= NOW.date():
                    raise ValueError(f"{path.name}: événement terminé conservé ({uid})")
            elif as_local(end) <= NOW:
                raise ValueError(f"{path.name}: événement terminé conservé ({uid})")
        elif isinstance(start, date) and not isinstance(start, datetime):
            if start < NOW.date():
                raise ValueError(f"{path.name}: événement passé sans DTEND confirmé ({uid})")
        elif as_local(start) < NOW:
            raise ValueError(f"{path.name}: événement passé sans DTEND confirmé ({uid})")
        if not str(event.get("URL", "")).startswith(("https://", "http://")):
            raise ValueError(f"{path.name}: URL source invalide pour {uid}")
    return events, uids


def main():
    web_events, web_uids = validate_calendar(ROOT / "evenements-web.ics")
    vtt_events, vtt_uids = validate_calendar(ROOT / "evenements.ics")
    if not vtt_uids.issubset(web_uids):
        raise ValueError("Le calendrier VTT contient des UID absents de l'agenda complet")
    for event in vtt_events:
        haystack = " ".join(str(event.get(k, "")) for k in ("SUMMARY", "DESCRIPTION", "CATEGORIES")).casefold()
        if not any(term in haystack for term in VTT_TERMS):
            raise ValueError(f"Événement non VTT dans evenements.ics : {event.get('UID')}")
    news_path = ROOT / "actualites.json"
    payload = json.loads(news_path.read_text(encoding="utf-8"))
    if not isinstance(payload.get("items"), list):
        raise ValueError("actualites.json: items doit être une liste")
    for item in payload["items"]:
        if not all(item.get(k) for k in ("title", "description", "source", "url", "published")):
            raise ValueError("actualites.json: article incomplet")
        if not str(item["url"]).startswith(("https://", "http://")):
            raise ValueError("actualites.json: URL invalide")
        if item.get("latitude") is not None or item.get("longitude") is not None:
            lat, lon = item.get("latitude"), item.get("longitude")
            if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
                raise ValueError("actualites.json: coordonnées non numériques")
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("actualites.json: coordonnées hors limites")
            if not item.get("location_name") or item.get("location_status") != "approximate":
                raise ValueError("actualites.json: géolocalisation sans commune/precision")
    print(f"Validation OK : {len(web_events)} événements web, {len(vtt_events)} événements VTT, {len(payload['items'])} actualités.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"::error::{type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)

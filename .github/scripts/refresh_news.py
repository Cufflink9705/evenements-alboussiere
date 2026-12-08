#!/usr/bin/env python3
"""Collect fresh local, French and international headlines from public Google News RSS."""
from __future__ import annotations
import json, re, sys, html
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "actualites.json"
NOW = datetime.now(timezone.utc)
QUERIES = [
    ("local", "actualité Ardèche Drôme Valence Privas Annonay"),
    ("france", "actualité France"),
    ("international", "actualité internationale"),
]
HEADERS = {"User-Agent": "AgendaAlboussiereNews/1.0 (public RSS reader)"}
items, seen, errors = [], set(), []
for category, query in QUERIES:
    url = "https://news.google.com/rss/search?" + urlencode({
        "q": query, "hl": "fr", "gl": "FR", "ceid": "FR:fr"
    })
    try:
        response = requests.get(url, headers=HEADERS, timeout=(10, 25))
        response.raise_for_status()
        root = ET.fromstring(response.content)
        for node in root.findall("./channel/item"):
            title = (node.findtext("title") or "").strip()
            link = (node.findtext("link") or "").strip()
            description = re.sub(r"<[^>]+>", " ", node.findtext("description") or "")
            description = re.sub(r"\\s+", " ", html.unescape(description)).strip()
            pub = node.findtext("pubDate") or ""
            source_node = node.find("source")
            source = (source_node.text or "").strip() if source_node is not None else "Source RSS"
            try:
                published = parsedate_to_datetime(pub)
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
                published = published.astimezone(timezone.utc)
            except (TypeError, ValueError):
                continue
            max_age = timedelta(days=7) if category == "local" else timedelta(hours=48)
            age = NOW - published
            if not title or not link.startswith("http") or age < timedelta(minutes=-10) or age > max_age:
                continue
            key = re.sub(r"\\W+", "", title.casefold())
            if key in seen:
                continue
            seen.add(key)
            items.append({
                "category": category, "title": title,
                "description": description[:600], "source": source,
                "url": link, "published": published.isoformat()
            })
    except Exception as exc:
        errors.append(f"{category}: {type(exc).__name__}: {exc}")

items.sort(key=lambda x: x["published"], reverse=True)
payload = {
    "generated_at": NOW.isoformat(),
    "timezone": "UTC",
    "window_hours": {"local": 168, "france": 48, "international": 48},
    "items": items,
    "source_errors": errors,
}
OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
print(f"{len(items)} actualité(s) retenue(s), {len(errors)} erreur(s) de source.")
if not items:
    print("::error::Aucune actualité fraîche récupérée : publication refusée pour éviter une page vide ou périmée.")
    sys.exit(1)

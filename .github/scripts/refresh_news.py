#!/usr/bin/env python3
"""Collect recent local, French and international news from dedicated RSS feeds."""
from __future__ import annotations

import html
import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "actualites.json"
NOW = datetime.now(timezone.utc)
LOCAL_WINDOW = timedelta(days=7)
NEWS_WINDOW = timedelta(hours=48)
HEADERS = {
    "User-Agent": "AgendaAlboussiereNews/2.0 (+https://github.com/Cufflink9705/evenements-alboussiere)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.7",
}
TIMEOUT = (10, 25)

# Flux locaux dédiés à la Drôme et à l'Ardèche.
LOCAL_FEEDS = [
    ("Le Dauphiné Libéré — Ardèche", "https://www.ledauphine.com/ardeche/rss"),
    ("Le Dauphiné Libéré — Drôme", "https://www.ledauphine.com/drome/rss"),
    ("France 3 — Ardèche", "https://france3-regions.franceinfo.fr/auvergne-rhone-alpes/ardeche/rss"),
    ("France 3 — Drôme", "https://france3-regions.franceinfo.fr/auvergne-rhone-alpes/drome/rss"),
    ("ici — Drôme-Ardèche", "https://www.ici.fr/rss/drome-ardeche/rubrique/infos.xml"),
    ("Porte de DrômArdèche", "https://www.portededromardeche.fr/actualites/feed"),
]

# Requêtes de secours indépendantes : un terme géographique simple par flux.
GOOGLE_QUERIES = [
    ("local", "Ardèche"),
    ("local", "Drôme"),
    ("local", "Valence Drôme"),
    ("local", "Privas Ardèche"),
    ("local", "Annonay Ardèche"),
    ("france", "actualité France"),
    ("international", "actualité internationale"),
]

BROADCAST_PATTERNS = [
    r"\breplay\b",
    r"\ben replay\b",
    r"\bprogramme tv\b",
    r"\bémission du (?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\b",
    r"\binédit\b",
]
URL_TEXT = re.compile(r"https?://\S+", re.I)
TAG_TEXT = re.compile(r"<[^>]+>")
SPACE = re.compile(r"\s+")

session = requests.Session()
session.headers.update(HEADERS)
items: list[dict] = []
seen_urls: set[str] = set()
seen_titles: set[str] = set()
source_status: list[dict] = []
source_errors: list[str] = []


def plain(value: str | None) -> str:
    value = html.unescape(value or "")
    value = TAG_TEXT.sub(" ", value)
    value = URL_TEXT.sub("", value)
    return SPACE.sub(" ", value).strip(" \t\r\n-–|")


def norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).casefold()
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", value)


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        try:
            dt = parsedate_to_datetime(value.strip())
        except (TypeError, ValueError, OverflowError):
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def child_text(node: ET.Element, *names: str) -> str:
    wanted = {name.casefold() for name in names}
    for child in list(node):
        local = child.tag.rsplit("}", 1)[-1].casefold()
        if local in wanted:
            if child.text:
                return child.text.strip()
            href = child.attrib.get("href")
            if href:
                return href.strip()
    return ""


def extract_entries(xml_text: str):
    root = ET.fromstring(xml_text)
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1].casefold() not in {"item", "entry"}:
            continue
        yield (
            child_text(node, "title"),
            child_text(node, "link"),
            child_text(node, "description", "summary", "content", "encoded"),
            child_text(node, "pubDate", "published", "updated", "date"),
            child_text(node, "source"),
        )


def add_entry(category: str, title: str, link: str, description: str,
              published: datetime, source: str, max_age: timedelta) -> bool:
    age = NOW - published
    if not title or not link.startswith(("http://", "https://")):
        return False
    if age < timedelta(minutes=-10) or age > max_age:
        return False

    title = plain(title)
    description = plain(description)
    source = plain(source) or urlparse(link).netloc.removeprefix("www.")
    if not title:
        return False

    # Écarte les horaires TV et les annonces de replay qui polluent les flux.
    haystack = f"{title} {description}".casefold()
    if any(re.search(pattern, haystack, re.I) for pattern in BROADCAST_PATTERNS):
        return False

    if source:
        title = re.sub(rf"\s*[-–|]\s*{re.escape(source)}\s*$", "", title, flags=re.I).strip()
    if not title:
        return False

    title_key = norm(title)
    parsed = urlparse(link)
    url_key = (parsed.netloc.casefold() + parsed.path.rstrip("/")).casefold()
    if not title_key or title_key in seen_titles or url_key in seen_urls:
        return False

    # Les flux répètent souvent le titre dans la description.
    if norm(description) == title_key:
        description = ""

    seen_titles.add(title_key)
    seen_urls.add(url_key)
    items.append({
        "category": category,
        "title": title,
        "description": description[:500],
        "source": source,
        "url": link,
        "published": published.isoformat(),
    })
    return True


# 1) Flux locaux spécialisés, en priorité pour conserver le classement local.
local_success = 0
for source, url in LOCAL_FEEDS:
    try:
        response = session.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        added = 0
        for title, link, description, raw_date, _feed_source in extract_entries(response.text):
            published = parse_date(raw_date)
            if published and add_entry("local", title, link, description,
                                       published, source, LOCAL_WINDOW):
                added += 1
        local_success += 1
        source_status.append({"name": source, "ok": True, "articles_added": added})
    except Exception as exc:
        source_errors.append(f"{source}: {type(exc).__name__}: {exc}")
        source_status.append({"name": source, "ok": False, "error": str(exc)})

# 2) Google News complète les flux locaux et fournit les grands titres nationaux.
google_success = 0
for category, query in GOOGLE_QUERIES:
    url = "https://news.google.com/rss/search?" + urlencode({
        "q": query, "hl": "fr", "gl": "FR", "ceid": "FR:fr"
    })
    max_age = LOCAL_WINDOW if category == "local" else NEWS_WINDOW
    try:
        response = session.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        added = 0
        for title, link, description, raw_date, source in extract_entries(response.text):
            published = parse_date(raw_date)
            if published and add_entry(category, title, link, description,
                                       published, source, max_age):
                added += 1
        google_success += 1
        source_status.append({
            "name": f"Google News — {query}", "ok": True, "articles_added": added
        })
    except Exception as exc:
        source_errors.append(f"Google News — {query}: {type(exc).__name__}: {exc}")
        source_status.append({
            "name": f"Google News — {query}", "ok": False, "error": str(exc)
        })

items.sort(key=lambda item: item["published"], reverse=True)
limits = {"local": 25, "france": 25, "international": 20}
kept: list[dict] = []
for category, limit in limits.items():
    kept.extend([item for item in items if item["category"] == category][:limit])
kept.sort(key=lambda item: item["published"], reverse=True)

counts = {
    category: sum(1 for item in kept if item["category"] == category)
    for category in limits
}
payload = {
    "generated_at": NOW.isoformat(),
    "timezone": "UTC",
    "window_hours": {"local": 168, "france": 48, "international": 48},
    "counts": counts,
    "source_summary": {
        "local_feeds_successful": local_success,
        "local_feeds_total": len(LOCAL_FEEDS),
        "google_queries_successful": google_success,
        "google_queries_total": len(GOOGLE_QUERIES),
    },
    "sources": source_status,
    "source_errors": source_errors,
    "items": kept,
}
OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
total = len(kept)
print(
    f"{total} articles retenus : {counts['local']} locaux, "
    f"{counts['france']} France, {counts['international']} international. "
    f"Flux locaux OK : {local_success}/{len(LOCAL_FEEDS)}."
)
if not kept:
    print("::error::Aucune actualité récente récupérée : publication refusée.")
    sys.exit(1)
if local_success == 0:
    print("::warning::Aucun flux local n'a répondu ; consulter le détail des sources.")

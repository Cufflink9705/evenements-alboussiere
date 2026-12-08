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

# Flux locaux dédiés à la Drôme et à l'Ardèche. Ils évitent de dépendre d'une
# requête Google News contenant plusieurs communes à la fois (trop restrictive).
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
    r"\bvendredi \d{1,2} décembre à \d{1,2}h",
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
    value = value.strip()
    try:
        # Handles RFC 822 RSS dates and ISO-8601 Atom dates.
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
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
        local = node.tag.rsplit("}", 1)[-1].casefold()
        if local not in {"item", "entry"}:
            continue
        title = child_text(node, "title")
        link = child_text(node, "link")
        description = child_text(node, "description", "summary", "content", "encoded")
        published = child_text(node, "pubDate", "published", "updated", "date")
        yield title, link, description, published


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

    # Drop television schedules and replay listings masquerading as news.
    haystack = f"{title} {description}".casefold()
    if any(re.search(pattern, haystack, re.I) for pattern in BROADCAST_PATTERNS):
        return False

    # Remove a source suffix already supplied separately by the RSS feed.
    if source:
        title = re.sub(rf"\s*[-–|]\s*{re.escape(source)}\s*$", "", title, flags=re.I).strip()
    if not title:
        return False

    title_key = norm(title)
    parsed = urlparse(link)
    url_key = (parsed.netloc.casefold() + parsed.path.rstrip("/")).casefold()
    if title_key in seen_titles or url_key in seen_urls:
        return False

    # Feed descriptions often repeat the headline verbatim. Keep the card clean.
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


# 1) Load geography-specific feeds first so an article repeated by a national
#    feed keeps its local classification.
local_success = 0
for source, url in LOCAL_FEEDS:
    try:
        response = session.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        entries = list(extract_entries(response.text))
        added = 0
        for title, link, description, raw_date in entries:
            published = parse_date(raw_date)
            if published and add_entry("local", title, link, description, published,
                                       source, LOCAL_WINDOW):
                added += 1
        local_success += 1
        source_status.append({"name": source, "ok": True, "articles_added": added})
    except Exception as exc:
        message = f"{source}: {type(exc).__name__}: {exc}"
        source_errors.append(message)
        source_status.append({"name": source, "ok": False, "error": str(exc)})

# 2) Google News is a fallback for local reporting and the main French/world
#    headlines. Local searches are intentionally narrow and separate.
google_success = 0
for category, query in GOOGLE_QUERIES:
    url = "https://news.google.com/rss/search?" + urlencode({
        "q": query,
        "hl": "fr",
        "gl": "FR",
        "ceid": "FR:fr",
    })
    max_age = LOCAL_WINDOW if category == "local" else NEWS_WINDOW
    try:
        response = session.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        entries = list(extract_entries(response.text))
        added = 0
        for title, link, description, raw_date in entries:
            published = parse_date(raw_date)
            source = ""
            # Google News places its publisher in a nested <source> element.
            try:
                root = ET.fromstring(response.text)
                break
            except ET.ParseError:
                root = None
        if root is not None:
            for node in root.findall("./channel/item"):
                title = child_text(node, "title")
                link = child_text(node, "link")
                description = child_text(node, "description")
                raw_date = child_text(node, "pubDate")
                source_node = next((c for c in list(node)
                                    if c.tag.rsplit("}", 1)[-1].casefold() == "source"), None)
                source = plain(source_node.text if source_node is not None else "")
                published = parse_date(raw_date)
                if published and add_entry(category, title, link, description,
                                           published, source, max_age):
                    added += 1
        google_success += 1
        source_status.append({"name": f"Google News — {query}", "ok": True,
                              "articles_added": added})
    except Exception as exc:
        message = f"Google News — {query}: {type(exc).__name__}: {exc}"
        source_errors.append(message)
        source_status.append({"name": f"Google News — {query}", "ok": False,
                              "error": str(exc)})

# Avoid a very long page while keeping a useful spread of recent articles.
items.sort(key=lambda item: item["published"], reverse=True)
limits = {"local": 25, "france": 25, "international": 20}
counts_before_limit = {
    category: sum(1 for item in items if item["category"] == category)
    for category in limits
}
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

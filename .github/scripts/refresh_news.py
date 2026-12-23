#!/usr/bin/env python3
"""Collect recent local, French and international news from dedicated RSS feeds."""
from __future__ import annotations

import difflib
import html
import json
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "actualites.json"
NOW = datetime.now(timezone.utc)
PARIS = ZoneInfo("Europe/Paris")
LOCAL_WINDOW = timedelta(days=7)
NEWS_WINDOW = timedelta(hours=36)
DISPLAY_WINDOW = timedelta(hours=24)
HEADERS = {
    "User-Agent": "AgendaAlboussiereNews/2.0 (+https://github.com/Cufflink9705/evenements-alboussiere)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.7",
}
TIMEOUT = (8, 15)

# Flux locaux dédiés à la Drôme et à l'Ardèche.
LOCAL_FEEDS = [
    ("Le Dauphiné Libéré — Ardèche", "https://www.ledauphine.com/ardeche/rss"),
    ("Le Dauphiné Libéré — Drôme", "https://www.ledauphine.com/drome/rss"),
    ("Le Dauphiné Libéré — Département Ardèche", "https://www.ledauphine.com/departement/ardeche/rss"),
    ("Le Dauphiné Libéré — Valence Rhône-Crussol", "https://www.ledauphine.com/edition-valence-rhone-crussol-vallee-de-la-drome/rss"),
    ("Le Dauphiné Libéré — Annonay Nord-Ardèche", "https://www.ledauphine.com/edition-annonay-nord-ardeche/rss"),
    ("Le Dauphiné Libéré — Aubenas Privas Vallée du Rhône", "https://www.ledauphine.com/edition-aubenas-privas-vallee-du-rhone/rss"),
    ("France 3 — Ardèche", "https://france3-regions.franceinfo.fr/auvergne-rhone-alpes/ardeche/rss"),
    ("France 3 — Drôme", "https://france3-regions.franceinfo.fr/auvergne-rhone-alpes/drome/rss"),
    ("ICI — Drôme-Ardèche — À la une", "https://www.ici.fr/rss/drome-ardeche/a-la-une.xml"),
    ("ICI — Drôme-Ardèche — Infos", "https://www.ici.fr/rss/drome-ardeche/rubrique/infos.xml"),
    ("ICI — Drôme-Ardèche — Culture", "https://www.ici.fr/rss/drome-ardeche/rubrique/culture.xml"),
    ("ICI — Drôme-Ardèche — Vie quotidienne", "https://www.ici.fr/rss/drome-ardeche/rubrique/vie-quotidienne.xml"),
    ("ICI — Drôme-Ardèche — Émissions", "https://www.ici.fr/rss/drome-ardeche/emissions.xml"),
    ("ICI — Drôme-Ardèche — Dailymotion", "https://www.dailymotion.com/rss/user/icidromeardeche/1"),
    ("Porte de DrômArdèche", "https://www.portededromardeche.fr/actualites/feed"),
]

# Requêtes de secours indépendantes : un terme géographique simple par flux.
DIRECT_NEWS_FEEDS = [
    ("france", "franceinfo — Titres", "https://www.francetvinfo.fr/titres.rss"),
    ("france", "France 24 — Français", "https://www.france24.com/fr/rss"),
    ("international", "BBC News — Monde", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("international", "The Guardian — Monde", "https://www.theguardian.com/world/rss"),
    ("international", "Euronews", "https://www.euronews.com/rss"),
    ("international", "Al Jazeera — Monde", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("international", "Deutsche Welle", "https://rss.dw.com/rdf/rss-en-all"),
]

GOOGLE_QUERIES = [
    ("local", "Ardèche"),
    ("local", "Drôme"),
    ("local", "Valence Drôme"),
    ("local", "Privas Ardèche"),
    ("local", "Annonay Ardèche"),
    ("france", "actualité France"),
    ("france", "site:lemonde.fr/france"),
    ("france", "site:publicsenat.fr/actualites"),
    ("international", "actualité internationale"),
    ("international", "site:reuters.com/world"),
    ("international", "site:apnews.com/world-news"),
    ("international", "site:bbc.com/news/world"),
    ("international", "site:theguardian.com/world"),
    ("international", "site:france24.com/en/international"),
    ("international", "site:euronews.com"),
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
CREDIT_RE = re.compile(r"(?:Photograph|Photo|Crédit photo|Crédit|©)\s*[:：]?\s*([^|•<\n]+)", re.I)

session = requests.Session()
session.headers.update(HEADERS)
items: list[dict] = []
seen_urls: set[str] = set()
seen_titles: set[str] = set()
source_status: list[dict] = []
source_errors: list[str] = []
image_errors: list[str] = []


def plain(value: str | None) -> str:
    value = html.unescape(value or "")
    value = TAG_TEXT.sub(" ", value)
    value = URL_TEXT.sub("", value)
    return SPACE.sub(" ", value).strip(" \t\r\n-–|")


def norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).casefold()
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", value)


def canonical_url(link: str) -> str:
    parsed = urlparse(link or "")
    host = parsed.netloc.casefold().removeprefix("www.")
    return (host + parsed.path.rstrip("/")).casefold()


try:
    previous_payload = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
except Exception:
    previous_payload = {}
previous_items = previous_payload.get("items", []) if isinstance(previous_payload, dict) else []
previous_by_url = {
    canonical_url(item.get("url", "")): item
    for item in previous_items
    if isinstance(item, dict) and item.get("url")
}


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


def raw_date_only(value: str | None) -> bool:
    return bool(value) and not re.search(r"(?:T|\s)\d{1,2}:\d{2}", value)


def is_recent(item: dict) -> bool:
    published = parse_date(item.get("published"))
    if not published:
        return False
    if item.get("date_only"):
        return published.astimezone(PARIS).date() == NOW.astimezone(PARIS).date()
    age = NOW - published
    return timedelta(minutes=-10) <= age <= DISPLAY_WINDOW


def infer_department(category: str, title: str, description: str, link: str, source: str):
    if category != "local":
        return None
    path = urlparse(link).path.casefold()
    text = norm(" ".join((title, description)))
    source_key = norm(source)
    if "ardeche-07" in path or "/ardeche/" in path:
        return ("07", "Ardèche")
    if "drome-26" in path or "/drome/" in path:
        return ("26", "Drôme")
    ardeche_terms = ("saintmartindevalamas", "leteil", "lemps", "annonay", "privas",
                     "aubenas", "guilherandgranges", "saintperay", "alboussiere",
                     "peaugres", "lalouvesc", "davezieux", "lalevade", "tournonsurrhone")
    drome_terms = ("romanssurisere", "valence", "laveyron", "saintvallier", "crest",
                   "montelimar", "pierrelatte", "loriolsurdrome", "porteslesvalence",
                   "saintagnanenvercors", "tainlhermitage", "nyons")
    if any(term in text for term in ardeche_terms):
        return ("07", "Ardèche")
    if any(term in text for term in drome_terms):
        return ("26", "Drôme")
    if "ardeche" in source_key and "drome" not in source_key:
        return ("07", "Ardèche")
    if "drome" in source_key and "ardeche" not in source_key:
        return ("26", "Drôme")
    return None


def copy_previous_metadata(item: dict) -> None:
    old = previous_by_url.get(canonical_url(item.get("url", "")))
    if not old:
        return
    for key in ("image", "image_note", "department", "department_name", "updated_at", "update_note", "date_only", "latitude", "longitude", "location_name", "location_precision", "location_status"):
        if key in old and (key not in item or not item.get(key)):
            item[key] = old[key]


def seed_previous_items() -> None:
    for old in previous_items:
        if not isinstance(old, dict) or old.get("category") not in {"local", "france", "international"}:
            continue
        if not old.get("title") or not old.get("url") or not is_recent(old):
            continue
        record = dict(old)
        key = canonical_url(record["url"])
        title_key = norm(record["title"])
        title_signature = f"{record['category']}:{title_key}"
        if not key or not title_key or key in seen_urls or title_signature in seen_titles:
            continue
        seen_urls.add(key)
        seen_titles.add(title_signature)
        if record.get("category") == "local" and not record.get("department"):
            dept = infer_department("local", record.get("title", ""), record.get("description", ""), record.get("url", ""), record.get("source", ""))
            if dept:
                record["department"], record["department_name"] = dept
        items.append(record)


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


def media_metadata(node: ET.Element) -> dict:
    image_url = ""
    credit = ""
    for child in node.iter():
        local = child.tag.rsplit("}", 1)[-1].casefold()
        attrs = {str(k).casefold(): v for k, v in child.attrib.items()}
        if local in {"content", "thumbnail", "enclosure"} and not image_url:
            candidate = attrs.get("url") or attrs.get("href") or ""
            media_type = attrs.get("type", "").casefold()
            is_image = local == "thumbnail" or media_type.startswith("image/")
            if candidate and is_image:
                image_url = candidate
        if local in {"credit", "copyright"} and child.text and not credit:
            credit = plain(child.text)
    return {"url": image_url, "credit": credit}


def extract_entries(xml_text: str):
    root = ET.fromstring(xml_text)
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1].casefold() not in {"item", "entry"}:
            continue
        link = child_text(node, "link")
        if not link:
            for child in node:
                if child.tag.rsplit("}", 1)[-1].casefold() == "link":
                    link = child.attrib.get("href", "")
                    if link:
                        break
        yield (
            child_text(node, "title"),
            link,
            child_text(node, "description", "summary", "content", "encoded"),
            child_text(node, "pubDate", "published", "updated", "date"),
            child_text(node, "source"),
            media_metadata(node),
        )


def add_entry(category: str, title: str, link: str, description: str,
              published: datetime, source: str, max_age: timedelta,
              date_only: bool = False, rss_media: dict | None = None) -> bool:
    age = NOW - published
    if not title or not link.startswith(("http://", "https://")):
        return False
    if age < timedelta(minutes=-10) or age > max_age:
        return False
    title = plain(title)
    description = plain(description)
    source = plain(source) or urlparse(link).netloc.removeprefix("www.")
    if not title or not description:
        return False
    haystack = f"{title} {description}".casefold()
    if any(re.search(pattern, haystack, re.I) for pattern in BROADCAST_PATTERNS):
        return False
    if source:
        title = re.sub(rf"\s*[-–|]\s*{re.escape(source)}\s*$", "", title, flags=re.I).strip()
    if not title or norm(description) == norm(title):
        return False
    title_key = norm(title)
    title_signature = f"{category}:{title_key}"
    url_key = canonical_url(link)
    near_duplicate = any(
        existing.startswith(category + ":") and
        difflib.SequenceMatcher(None, title_key, existing.split(":", 1)[1]).ratio() >= 0.96
        for existing in seen_titles
    )
    if not title_key or title_signature in seen_titles or near_duplicate or url_key in seen_urls:
        return False
    record = {
        "category": category, "title": title, "description": description[:500],
        "source": source, "url": link, "published": published.isoformat(),
    }
    if date_only:
        record["date_only"] = True
    if rss_media and rss_media.get("url") and rss_media.get("credit"):
        image_url = urljoin(link, rss_media["url"])
        if urlparse(image_url).scheme in {"http", "https"}:
            record["image"] = {"url": image_url, "alt": title[:240], "credit": rss_media["credit"][:180], "caption": ""}
    if category == "local":
        dept = infer_department(category, title, description, link, source)
        if dept:
            record["department"], record["department_name"] = dept
    copy_previous_metadata(record)
    if not record.get("image"):
        record.setdefault("image_note", "Aucun visuel avec crédit photographique explicite récupéré à la source.")
    seen_titles.add(title_signature)
    seen_urls.add(url_key)
    items.append(record)
    return True


class ArticleMetaParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.og_image = self.og_alt = self.twitter_image = self.twitter_alt = ""
        self.figure_depth = 0
        self.caption_depth = 0
        self.figure_image = self.figure_alt = ""
        self.caption_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").casefold()
            if key == "og:image" and not self.og_image:
                self.og_image = attrs.get("content", "")
            elif key == "og:image:alt" and not self.og_alt:
                self.og_alt = attrs.get("content", "")
            elif key == "twitter:image" and not self.twitter_image:
                self.twitter_image = attrs.get("content", "")
            elif key == "twitter:image:alt" and not self.twitter_alt:
                self.twitter_alt = attrs.get("content", "")
        elif tag == "figure":
            self.figure_depth += 1
        elif tag == "img" and self.figure_depth and not self.figure_image:
            self.figure_image = attrs.get("src") or attrs.get("data-src") or ""
            self.figure_alt = attrs.get("alt") or ""
        elif tag == "figcaption":
            self.caption_depth += 1

    def handle_data(self, data):
        if self.caption_depth:
            self.caption_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "figcaption" and self.caption_depth:
            self.caption_depth -= 1
        elif tag == "figure" and self.figure_depth:
            self.figure_depth -= 1


def enrich_article(item: dict) -> None:
    original_url = item.get("url", "")
    host = urlparse(original_url).netloc.casefold().removeprefix("www.")
    needs_redirect = "news.google.com" in host
    copy_previous_metadata(item)
    # ICI and its Dailymotion channel are discovered through their RSS feeds only.
    # Do not fetch article pages where the publisher's crawl rules prohibit it.
    if host.endswith("ici.fr") or host.endswith("dailymotion.com"):
        if not item.get("image"):
            item["image_note"] = "Métadonnées RSS uniquement : page éditeur non parcourue."
        return
    if item.get("image") and not needs_redirect:
        return
    try:
        response = session.get(original_url, timeout=(6, 12), allow_redirects=True)
        response.raise_for_status()
        final_url = response.url or original_url
        if final_url and "news.google.com" not in urlparse(final_url).netloc.casefold():
            item["url"] = final_url
        copy_previous_metadata(item)
        if item.get("image"):
            return
        parser = ArticleMetaParser()
        parser.feed(response.text[:2_000_000])
        caption = plain(" ".join(parser.caption_parts))
        match = CREDIT_RE.search(caption) or CREDIT_RE.search(response.text)
        credit = plain(match.group(1)) if match else ""
        image_url = parser.og_image or parser.twitter_image or parser.figure_image
        alt = plain(parser.og_alt or parser.twitter_alt or parser.figure_alt)
        caption_clean = plain(CREDIT_RE.sub("", caption))
        if not alt:
            alt = caption_clean
        if image_url and alt and credit:
            item["image"] = {
                "url": urljoin(final_url, image_url), "alt": alt[:240],
                "credit": credit[:180], "caption": caption_clean[:320],
            }
            item.pop("image_note", None)
        elif not item.get("image"):
            item["image_note"] = "Aucun visuel avec crédit photographique explicite récupéré à la source."
    except Exception as exc:
        if not item.get("image"):
            item["image_note"] = "Visuel non récupéré à la source."
        image_errors.append(f"{item.get('source', '')} — {original_url} — {type(exc).__name__}: {exc}")


# 1) Flux locaux spécialisés, en priorité pour conserver le classement local.
seed_previous_items()

local_success = 0
for source, url in LOCAL_FEEDS:
    try:
        response = session.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        added = 0
        for title, link, description, raw_date, _feed_source, rss_media in extract_entries(response.text):
            published = parse_date(raw_date)
            if published and add_entry("local", title, link, description,
                                       published, source, LOCAL_WINDOW, raw_date_only(raw_date), rss_media):
                added += 1
        local_success += 1
        source_status.append({"name": source, "ok": True, "articles_added": added})
    except Exception as exc:
        source_errors.append(f"{source}: {type(exc).__name__}: {exc}")
        source_status.append({"name": source, "ok": False, "error": str(exc)})

# 2) Flux directs nationaux et internationaux : moins de dépendance à Google News.
direct_success = 0
for category, source, url in DIRECT_NEWS_FEEDS:
    try:
        response = session.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        added = 0
        for title, link, description, raw_date, _feed_source, rss_media in extract_entries(response.text):
            published = parse_date(raw_date)
            if published and add_entry(category, title, link, description,
                                       published, source, NEWS_WINDOW, raw_date_only(raw_date), rss_media):
                added += 1
        direct_success += 1
        source_status.append({"name": source, "ok": True, "articles_added": added})
    except Exception as exc:
        source_errors.append(f"{source}: {type(exc).__name__}: {exc}")
        source_status.append({"name": source, "ok": False, "error": str(exc)})

# 3) Google News complète les flux directs et sert de source de secours.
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
        for title, link, description, raw_date, source, rss_media in extract_entries(response.text):
            published = parse_date(raw_date)
            if published and add_entry(category, title, link, description,
                                       published, source, max_age, raw_date_only(raw_date), rss_media):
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

COMMUNES = {
    "Alboussière": "07", "Saint-Péray": "07", "Guilherand-Granges": "07",
    "Tournon-sur-Rhône": "07", "Annonay": "07", "Privas": "07", "Aubenas": "07",
    "Le Cheylard": "07", "Lamastre": "07", "Vernoux-en-Vivarais": "07",
    "Saint-Agrève": "07", "Bourg-Saint-Andéol": "07", "Cruas": "07",
    "Le Teil": "07", "La Voulte-sur-Rhône": "07", "Chomérac": "07",
    "Valence": "26", "Romans-sur-Isère": "26", "Bourg-de-Péage": "26",
    "Tain-l'Hermitage": "26", "Tournon-sur-Rhône": "07", "Crest": "26",
    "Die": "26", "Montélimar": "26", "Nyons": "26", "Dieulefit": "26",
    "Livron-sur-Drôme": "26", "Loriol-sur-Drôme": "26", "Saint-Vallier": "26",
    "Pierrelatte": "26", "Buis-les-Baronnies": "26", "Saint-Donat-sur-l'Herbasse": "26",
}


def find_commune(item: dict):
    haystack = norm(" ".join((item.get("title", ""), item.get("description", ""))))
    matches = [(len(norm(name)), name, code) for name, code in COMMUNES.items()
               if norm(name) and norm(name) in haystack]
    if not matches:
        return None
    _, name, code = max(matches)
    return name, code


def geocode_local_articles(records: list[dict]) -> None:
    cache = {}
    for item in records:
        if item.get("category") != "local" or not item.get("image", {}).get("url"):
            continue
        match = find_commune(item)
        if not match:
            for field in ("latitude", "longitude", "location_name"):
                item.pop(field, None)
            item["location_status"] = "not_verified"
            item["location_precision"] = None
            continue
        commune, department = match
        key = (commune, department)
        if key not in cache:
            try:
                response = session.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"q": f"{commune}, {department}, France", "format": "jsonv2", "limit": 1, "addressdetails": 1},
                    headers={"User-Agent": "AgendaAlboussiereNews/2.1 (public local news map)"},
                    timeout=(8, 15),
                )
                response.raise_for_status()
                result = response.json()
                if result:
                    first = result[0]
                    address = first.get("address", {})
                    display = norm(first.get("display_name", ""))
                    dept_name = "ardeche" if department == "07" else "drome"
                    county = norm(address.get("county", ""))
                    valid = address.get("country_code") == "fr" and (dept_name in county or dept_name in display)
                    cache[key] = (float(first["lat"]), float(first["lon"])) if valid else None
                else:
                    cache[key] = None
            except Exception as exc:
                cache[key] = None
                source_errors.append(f"Géolocalisation {commune}: {type(exc).__name__}: {exc}")
            time.sleep(1.1)
        coords = cache[key]
        if coords:
            item.update({
                "latitude": coords[0], "longitude": coords[1],
                "location_name": commune, "location_precision": "commune",
                "location_status": "approximate",
            })
        else:
            for field in ("latitude", "longitude", "location_name"):
                item.pop(field, None)
            item["location_status"] = "not_verified"
            item["location_precision"] = None


def select_items(all_items: list[dict]) -> list[dict]:
    fresh = [item for item in all_items if is_recent(item)]
    fresh.sort(key=lambda item: parse_date(item.get("published")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    local = [x for x in fresh if x.get("category") == "local"]
    drome = [x for x in local if x.get("department") == "26"]
    ardeche = [x for x in local if x.get("department") == "07"]
    selected_local = []
    for index in range(3):
        if index < len(drome):
            selected_local.append(drome[index])
        if index < len(ardeche):
            selected_local.append(ardeche[index])
    for candidate in local:
        if len(selected_local) >= 6:
            break
        if candidate not in selected_local:
            selected_local.append(candidate)
    france = [x for x in fresh if x.get("category") == "france"]
    international = [x for x in fresh if x.get("category") == "international"]
    selected_international = international[:8]
    selected_france = france[:6]
    if len(selected_international) < 8:
        selected_france = france[:max(0, 14 - len(selected_international))]
    elif len(selected_france) < 6:
        selected_international = international[:max(0, 14 - len(selected_france))]
    return selected_local + selected_france + selected_international


kept = select_items(items)
for item in kept:
    enrich_article(item)
geocode_local_articles(kept)

deduped = []
final_urls = set()
for item in kept:
    key = canonical_url(item.get("url", ""))
    if key and key not in final_urls:
        final_urls.add(key)
        deduped.append(item)
kept = deduped

counts = {category: sum(1 for item in kept if item.get("category") == category)
          for category in ("local", "france", "international")}
images_found = sum(1 for item in kept if item.get("image", {}).get("url"))
local_drome = sum(1 for item in kept if item.get("category") == "local" and item.get("department") == "26")
local_ardeche = sum(1 for item in kept if item.get("category") == "local" and item.get("department") == "07")
notes = [
    "Les articles affichés sont limités aux dernières 24 heures en heure de Paris.",
    "Les dates sans heure source ne sont retenues que si elles correspondent à la date locale du jour.",
    "Les images sans crédit photographique explicite ne sont pas intégrées.",
]
if len(kept) < 20:
    notes.append(f"{20 - len(kept)} emplacement(s) non rempli(s) : nombre de sujets fiables insuffisant dans la fenêtre de fraîcheur.")
if images_found < len(kept):
    notes.append(f"{len(kept) - images_found} article(s) sans image intégrée, faute de visuel et de crédit vérifiables.")

payload = {
    "generated_at": NOW.isoformat(),
    "timezone": "Europe/Paris",
    "window_hours": {"local": 24, "france": 24, "international": 24},
    "counts": counts,
    "source_summary": {
        "local_feeds_successful": local_success,
        "local_feeds_total": len(LOCAL_FEEDS),
        "direct_feeds_successful": direct_success,
        "direct_feeds_total": len(DIRECT_NEWS_FEEDS),
        "google_queries_successful": google_success,
        "google_queries_total": len(GOOGLE_QUERIES),
        "articles_selected": len(kept),
        "local_drome": local_drome,
        "local_ardeche": local_ardeche,
        "images_with_verified_source_and_credit": images_found,
        "images_not_retrieved": len(kept) - images_found,
        "local_articles_geolocated": sum(1 for item in kept if item.get("latitude") is not None and item.get("longitude") is not None),
        "local_articles_location_unverified": sum(1 for item in kept if item.get("category") == "local" and item.get("location_status") == "not_verified"),
    },
    "sources": source_status,
    "source_errors": source_errors,
    "image_errors": image_errors[:30],
    "notes": notes,
    "items": kept,
}
OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(
    f"{len(kept)} articles retenus : {counts['local']} locaux "
    f"({local_drome} Drôme, {local_ardeche} Ardèche), {counts['france']} France, "
    f"{counts['international']} international ; {images_found} images créditées."
)
if not kept:
    print("::error::Aucune actualité récente récupérée : publication refusée.")
    sys.exit(1)
if local_success == 0:
    print("::warning::Aucun flux local n'a répondu ; consulter le détail des sources.")
if counts["international"] < 8:
    print("::notice::Moins de huit sujets internationaux fiables dans la fenêtre des 24 heures.")

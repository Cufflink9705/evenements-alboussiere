#!/usr/bin/env python3
"""Refresh the Alboussière events calendar from public event pages and RSS discovery.

Only structured Event records with a future date, a usable location, a source URL
and a distance compatible with config.json are admitted to the public calendars.
Existing manually curated entries are retained until their end date, then pruned.
"""
from __future__ import annotations

import copy
import html
import json
import math
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime, time as dtime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from icalendar import Calendar, Event

ROOT = Path(__file__).resolve().parents[2]
TZ = ZoneInfo("Europe/Paris")
NOW = datetime.now(TZ).replace(microsecond=0)
UTC_NOW = datetime.now(timezone.utc).replace(microsecond=0)
TODAY = NOW.date()
CONFIG_PATH = ROOT / "config.json"
WEB_ICS = ROOT / "evenements-web.ics"
VTT_ICS = ROOT / "evenements.ics"
NEW_PATH = ROOT / "nouveautes.json"
WATCH_PATH = ROOT / "surveillance.json"
REPORT_PATH = ROOT / "veille.json"

HEADERS = {
    "User-Agent": "AgendaAlboussiereBot/1.0 (+https://github.com/Cufflink9705/evenements-alboussiere)",
    "Accept": "text/html,application/ld+json,application/rss+xml,application/xml;q=0.9,*/*;q=0.7",
}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
TIMEOUT = (10, 25)
MAX_BODY = 5 * 1024 * 1024
MAX_DETAIL_PAGES = 90

SOURCE_PAGES = [
    ("Valence-Romans Tourisme", "https://www.valence-romans-tourisme.com/fr/sorganiser/sorties/tous-les-evenements/"),
    ("Théâtre de Privas", "https://www.theatredeprivas.com/saison"),
    ("Ardèche Guide – Agenda", "https://www.ardeche-guide.com/agenda/"),
    ("Ardèche Guide – Temps forts", "https://www.ardeche-guide.com/agenda/agenda-top-evenement/"),
    ("Ardèche Guide – Nouveautés", "https://www.ardeche-guide.com/espace-presse/nouveautes/"),
    ("Ardèche Grand Air – Temps forts", "https://www.ardechegrandair.com/agenda/les-grands-evenements-de-lannee/"),
    ("Ardèche Grand Air – Agenda de la semaine", "https://www.ardechegrandair.com/professionnels-ardeche/agenda-de-la-semaine/"),
    ("Ardèche Hautes Vallées", "https://www.ardeche-hautes-vallees.fr/l-agenda/sport-rando-loisirs/"),
    ("Vallée de la Drôme Tourisme", "https://www.valleedeladrome-tourisme.com/votre-sejour/sortir/tout-lagenda/"),
    ("Sport-Nature VTT", "https://www.sport-nature.net/agenda-vtt/auvergne-rhone-alpes/"),
    ("Pays de Lamastre Tourisme", "https://www.pays-lamastre-tourisme.com/fr/agenda/"),
]

NEWS_QUERIES = [
    'agenda événement Ardèche Drôme décembre 2026 janvier 2027',
    'concert spectacle exposition Valence Privas Annonay janvier 2027',
    'randonnée VTT Ardèche Drôme 2027',
    'brocante bourse vide grenier Ardèche Drôme janvier 2027',
    'événement famille enfants Ardèche Drôme vacances hiver 2027',
    'compétition sportive Ardèche Drôme janvier février 2027',
]
NEWS_RSS = "https://news.google.com/rss/search"

# Priority detail pages are official, dated listings already found in the user's
# region. They are re-read daily until they leave the 60-day window.
PRIORITY_EVENT_PAGES = [
    ("Théâtre de Privas", "https://www.theatredeprivas.com/saison/26-27/octet"),
    ("Théâtre de Privas", "https://www.theatredeprivas.com/saison/26-27/mini-new"),
    ("Théâtre de Privas", "https://www.theatredeprivas.com/saison/26-27/bruno-angelini"),
    ("Théâtre de Privas", "https://www.theatredeprivas.com/saison/26-27/diner-chez-francais-de-v-giscard-destaing"),
    ("Théâtre de Privas", "https://www.theatredeprivas.com/saison/26-27/cabaret-chansons-primeur-11"),
    ("Valence-Romans Tourisme", "https://www.valence-romans-tourisme.com/fr/catalogue/detail/valence-2971053/salon-truffe-vin-chocolat-4eme-edition-7402778/"),
    ("Valence-Romans Tourisme", "https://www.valence-romans-tourisme.com/fr/catalogue/detail/valence-2971053/coupe-de-france-d-escalade-de-bloc-et-de-vitesse-8064244/"),
    ("Valence-Romans Tourisme", "https://www.valence-romans-tourisme.com/fr/catalogue/detail/conference-les-puces-electroniques-mal-connues-mais-omnipresentes-et-indispensables-8023053/"),
    ("Ardèche Guide", "https://www.ardeche-guide.com/fete-manifestation/rallye-de-monte-carlo-historique-passage-en-ardeche-125726/"),
    ("Ardèche Guide", "https://www.ardeche-guide.com/fete-manifestation/festival-international-du-premier-film-559826/"),
]

EXCLUDED = [
    "cyclotourisme", "vélo de route", "velo de route", "gravel",
    "trail", "course à pied", "course a pied", "sports collectifs",
]
VTT_TERMS = ["vtt", "vttae", "enduro", "endurando", "cross-country", "xc", "downhill", "dh"]
EXCEPTIONAL_TERMS = ["championnat de france", "coupe de france", "championnat national",
                     "compétition internationale", "competition internationale",
                     "festival national", "événement exceptionnel", "evenement exceptionnel"]
INTERESTING_TERMS = [
    "vtt", "enduro", "rando", "randonnée", "marche", "brocante", "vide-grenier",
    "bourse", "festival", "concert", "spectacle", "théâtre", "exposition",
    "patrimoine", "famille", "enfant", "marché", "fête", "competition", "compétition",
    "motocross", "rallye", "karting", "escalade", "kayak", "canoë", "boxe", "mma",
]
LINK_TERMS = [
    "evenement", "événement", "agenda", "manifestation", "sortie", "festival",
    "spectacle", "concert", "exposition", "brocante", "vide-grenier", "marche",
    "marché", "sport", "randon", "vtt", "noel", "noël", "fete", "fête",
]
CATEGORY_MAP = {
    "VTT": VTT_TERMS,
    "Sport": ["sport", "match", "compétition", "competition", "championnat",
              "tournoi", "motocross", "rallye", "karting", "boxe", "mma", "escalade"],
    "Culture et loisir": ["concert", "spectacle", "théâtre", "theatre", "cirque",
                          "danse", "humour", "musique", "exposition", "musée", "musee",
                          "visite", "conférence", "conference", "cinéma", "cinema"],
    "Vie locale": ["brocante", "vide-grenier", "bourse", "marché", "marche",
                   "foire", "fête", "fete", "salon"],
    "Famille et nature": ["enfant", "famille", "noël", "noel", "nature",
                          "animation", "atelier", "balade", "ferme", "lumières", "lumieres"],
}

class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.json_scripts = []
        self._in_json = False
        self._json_parts = []
        self.links = []
        self._anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "script" and "ld+json" in (attrs.get("type") or "").lower():
            self._in_json = True
            self._json_parts = []
        if tag.lower() == "a" and attrs.get("href"):
            self._anchor = {"href": attrs["href"], "text": []}

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._in_json:
            self.json_scripts.append("".join(self._json_parts))
            self._in_json = False
        if tag.lower() == "a" and self._anchor:
            text = " ".join("".join(self._anchor["text"]).split())
            self.links.append((self._anchor["href"], text))
            self._anchor = None

    def handle_data(self, data):
        if self._in_json:
            self._json_parts.append(data)
        if self._anchor is not None:
            self._anchor["text"].append(data)

def write_json(path: Path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def clean_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(clean_text(x) for x in value if x is not None)
    if isinstance(value, dict):
        return clean_text(value.get("name") or value.get("text") or "")
    text = re.sub(r"<[^>]+>", " ", str(value))
    return re.sub(r"\s+", " ", html.unescape(text)).strip()

def parse_date(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)
    except ValueError:
        return None

def as_start(v):
    if isinstance(v, datetime):
        return v.date()
    return v

def event_active_and_in_window(comp, days: int) -> bool:
    start_obj = comp.get("DTSTART")
    if not start_obj:
        return False
    start = start_obj.dt
    end_obj = comp.get("DTEND")
    end = end_obj.dt if end_obj else None
    horizon = TODAY + timedelta(days=days)
    if isinstance(start, datetime):
        start_local = start.replace(tzinfo=TZ) if start.tzinfo is None else start.astimezone(TZ)
        if start_local.date() > horizon:
            return False
        if isinstance(end, datetime):
            end_local = end.replace(tzinfo=TZ) if end.tzinfo is None else end.astimezone(TZ)
            return end_local >= NOW
        return start_local >= NOW
    if start > horizon:
        return False
    if isinstance(end, date):
        return end > TODAY  # DTEND is exclusive for all-day events.
    return start >= TODAY

def get_text(comp, key):
    value = comp.get(key)
    if value is None:
        return ""
    if key == "CATEGORIES":
        cats = getattr(value, "cats", None)
        if cats:
            return ", ".join(str(x) for x in cats)
    return clean_text(value)

def is_vtt_event(summary: str, description: str = "", categories: str = "") -> bool:
    hay = " ".join([summary, description, categories]).lower()
    return any(re.search(r"\b" + re.escape(term) + r"\b", hay) for term in VTT_TERMS)

def categorize(summary: str, description: str, schema_type: str = "") -> str:
    # Match complete words/phrases only. Substring matching classified words such as
    # "spectateurs" as Sport because they contain "sport", and caused false categories.
    hay = unicodedata.normalize("NFKC", f"{summary} {description} {schema_type}").casefold()
    for category, terms in CATEGORY_MAP.items():
        for term in terms:
            pattern = r"(?<!\\w)" + re.escape(term.casefold()) + r"(?:s)?(?!\\w)"
            if re.search(pattern, hay):
                return category
    return "Autre"

def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))

GEO_CACHE = {}
def geocode_locality(query: str):
    query = clean_text(query)
    if not query:
        return None
    key = query.casefold()
    if key in GEO_CACHE:
        return GEO_CACHE[key]
    try:
        r = SESSION.get("https://api-adresse.data.gouv.fr/search/", params={"q": query, "limit": 1}, timeout=TIMEOUT)
        if r.ok:
            features = r.json().get("features") or []
            if features:
                lon, lat = features[0]["geometry"]["coordinates"]
                GEO_CACHE[key] = (float(lat), float(lon))
                time.sleep(0.15)
                return GEO_CACHE[key]
    except Exception:
        pass
    GEO_CACHE[key] = None
    return None

def find_event_nodes(obj):
    found = []
    def walk(node):
        if isinstance(node, dict):
            typ = node.get("@type", [])
            types = typ if isinstance(typ, list) else [typ]
            if any("event" in str(t).lower() for t in types):
                found.append(node)
            for k, v in node.items():
                if k not in ("@context",):
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)
    walk(obj)
    return found

def extract_location(raw):
    loc = raw.get("location")
    if isinstance(loc, list):
        loc = loc[0] if loc else None
    if isinstance(loc, str):
        return {"name": clean_text(loc), "address": clean_text(loc)}
    if not isinstance(loc, dict):
        return {}
    addr = loc.get("address") or {}
    if isinstance(addr, str):
        addr_text = clean_text(addr)
        return {"name": clean_text(loc.get("name")), "address": addr_text, "query": addr_text}
    if not isinstance(addr, dict):
        addr = {}
    locality = clean_text(addr.get("addressLocality"))
    postal = clean_text(addr.get("postalCode"))
    region = clean_text(addr.get("addressRegion"))
    street = clean_text(addr.get("streetAddress"))
    country = clean_text(addr.get("addressCountry")) or "France"
    name = clean_text(loc.get("name"))
    address_parts = [street, postal, locality, region, country]
    query_parts = [postal, locality, region, country]
    return {
        "name": name or locality,
        "address": ", ".join(x for x in address_parts if x),
        "query": ", ".join(x for x in query_parts if x) or name,
        "latitude": (loc.get("geo") or {}).get("latitude") if isinstance(loc.get("geo"), dict) else None,
        "longitude": (loc.get("geo") or {}).get("longitude") if isinstance(loc.get("geo"), dict) else None,
    }

def normalize_event(raw, page_url: str, source_name: str, center, horizon_days: int):
    name = clean_text(raw.get("name"))
    description = clean_text(raw.get("description"))
    start = parse_date(raw.get("startDate"))
    end = parse_date(raw.get("endDate"))
    if not name or start is None:
        return None
    start_date = as_start(start)
    if isinstance(start, datetime) and start < NOW and (end is None or (isinstance(end, datetime) and end < NOW)):
        return None
    if start_date < TODAY or start_date > TODAY + timedelta(days=horizon_days):
        # Keep a multi-day event only when its explicit end date is still in the future.
        if not (end and as_start(end) >= TODAY and start_date <= TODAY):
            return None
    combined = f"{name} {description}".lower()
    if any(term in combined for term in EXCLUDED):
        return None
    loc = extract_location(raw)
    if not loc.get("query") and not loc.get("address") and not loc.get("name"):
        return None
    lat = loc.get("latitude")
    lon = loc.get("longitude")
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        coords = geocode_locality(loc.get("query") or loc.get("address") or loc.get("name"))
        if not coords:
            return None
        lat, lon = coords
    distance = haversine_km(center[0], center[1], lat, lon)
    if distance > 150:
        return None
    if distance > 100 and not any(term in combined for term in EXCEPTIONAL_TERMS):
        return None
    if distance > 75 and distance <= 100 and not any(term in combined for term in INTERESTING_TERMS):
        return None
    source_url = clean_text(raw.get("url")) or page_url
    if source_url.startswith("/"):
        source_url = urljoin(page_url, source_url)
    if not source_url.startswith("http"):
        source_url = page_url
    schema_type = clean_text(raw.get("@type"))
    category = categorize(name, description, schema_type)
    if category == "Autre" and is_vtt_event(name, description):
        category = "VTT"
    organizer = clean_text(raw.get("organizer"))
    if isinstance(raw.get("organizer"), dict):
        organizer = clean_text(raw["organizer"].get("name"))
    return {
        "name": name,
        "description": description[:900],
        "start": start,
        "end": end,
        "location": loc.get("address") or loc.get("name") or loc.get("query"),
        "locality_query": loc.get("query") or loc.get("address") or loc.get("name"),
        "url": source_url,
        "category": category,
        "distance_km": round(distance, 1),
        "source": source_name,
        "organizer": organizer,
        "schema_type": schema_type,
    }

def parse_html(body: str):
    parser = PageParser()
    parser.feed(body)
    events = []
    for raw_json in parser.json_scripts:
        try:
            data = json.loads(raw_json)
        except (json.JSONDecodeError, TypeError):
            continue
        events.extend(find_event_nodes(data))
    return events, parser.links


def parse_french_month(token: str):
    token = unicodedata.normalize("NFKD", token).encode("ascii", "ignore").decode("ascii").lower().rstrip(".")
    if token.startswith("jan"):
        return 1
    if token.startswith("fev"):
        return 2
    if token.startswith("mar"):
        return 3
    if token.startswith("avr"):
        return 4
    if token == "mai":
        return 5
    if token.startswith("juin"):
        return 6
    if token.startswith("juil"):
        return 7
    if token.startswith("aout"):
        return 8
    if token.startswith("sep"):
        return 9
    if token.startswith("oct"):
        return 10
    if token.startswith("nov"):
        return 11
    if token.startswith("dec"):
        return 12
    return None

def parse_french_date_tokens(text: str, allow_inferred_year: bool):
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    normalized = re.sub(r"\s+", " ", normalized)
    month_re = r"(?:jan(?:v(?:ier)?)?|fev(?:r(?:ier)?)?|mars?|avr(?:il)?|mai|juin|juil(?:let)?|aout|sept?(?:embre)?|oct(?:obre)?|nov(?:embre)?|dec(?:embre)?)"
    # Same-month ranges such as "du samedi 23 au dimanche 24 janvier 2027".
    range_match = re.search(
        rf"\b(?:du\s+)?(?P<d1>\d{{1,2}})\s+(?:au|a)\s+(?:(?:lun|mar|mer|jeu|ven|sam|dim)[a-z.]*\s+)?(?P<d2>\d{{1,2}})\s+(?P<month>{month_re})\.?\s*(?P<year>20\d{{2}})?",
        normalized, re.I
    )
    if range_match:
        month = parse_french_month(range_match.group("month"))
        year = int(range_match.group("year")) if range_match.group("year") else None
        if year is None and not allow_inferred_year:
            return None, None, None
        year = year or (TODAY.year + (1 if month < TODAY.month else 0))
        start = date(year, month, int(range_match.group("d1")))
        end = date(year, month, int(range_match.group("d2")))
        return start, end, range_match.end()
    # Cross-month or repeated-month ranges, e.g. "05 février 15 février 2027".
    token_re = re.compile(rf"\b(?P<day>\d{{1,2}})\s+(?P<month>{month_re})\.?\s*(?P<year>20\d{{2}})?", re.I)
    tokens = list(token_re.finditer(normalized))
    if not tokens:
        return None, None, None
    year_hint = next((int(token.group("year")) for token in tokens if token.group("year")), None)
    def as_date(m):
        month = parse_french_month(m.group("month"))
        year = int(m.group("year")) if m.group("year") else year_hint
        if year is None and not allow_inferred_year:
            return None
        year = year or (TODAY.year + (1 if month < TODAY.month else 0))
        try:
            candidate = date(year, month, int(m.group("day")))
        except ValueError:
            return None
        if not m.group("year") and candidate < TODAY - timedelta(days=20):
            candidate = date(year + 1, month, int(m.group("day")))
        return candidate
    start = as_date(tokens[0])
    if start is None:
        return None, None, None
    end = None
    if len(tokens) > 1:
        candidate_end = as_date(tokens[1])
        if candidate_end and candidate_end >= start and (candidate_end - start).days <= 90:
            end = candidate_end
    return start, end, tokens[0].end()

def fallback_event_from_detail(page_url: str, body: str, source_name: str):
    """Read event detail pages without JSON-LD (common on local tourism websites)."""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(body, "html.parser")
    except Exception:
        return None
    host = urlparse(page_url).netloc.lower()
    path = urlparse(page_url).path.lower()
    allowed_path = (
        "/saison/26-27/" in path or "/catalogue/detail/" in path
        or "/fete-manifestation/" in path
        or ("/agenda/" in path and "page/" not in path and "agenda-top-evenement" not in path)
    )
    if not allowed_path:
        return None
    title = ""
    h = soup.find(["h1", "h2"])
    if h:
        title = clean_text(h.get_text(" ", strip=True))
    if not title:
        meta_title = soup.find("meta", attrs={"property": "og:title"})
        if meta_title:
            title = clean_text(meta_title.get("content"))
    title = re.split(r"\s+[|–—/]\s+", title)[0].strip()
    if not title:
        return None
    page_text = soup.get_text(" ", strip=True)
    allow_inferred_year = host.endswith("theatredeprivas.com") and "/saison/26-27/" in path
    start_date, end_date, date_end = parse_french_date_tokens(page_text, allow_inferred_year)
    if start_date is None:
        t = soup.find("time", attrs={"datetime": True})
        if t:
            start_date = parse_date(t.get("datetime"))
            end_date = None
            date_end = None
    if start_date is None:
        return None
    date_zone = page_text[date_end or 0:(date_end or 0) + 100] if date_end is not None else page_text
    time_matches = list(re.finditer(r"(?:a|à)\s*(\d{1,2})\s*h(?:\s*(\d{2}))?", date_zone, re.I))
    start_value = start_date
    end_value = end_date
    if time_matches:
        hm = time_matches[0]
        hour, minute = int(hm.group(1)), int(hm.group(2) or 0)
        start_value = datetime.combine(start_date, dtime(hour, minute), TZ)
        if end_date == start_date and len(time_matches) > 1:
            hm2 = time_matches[1]
            end_value = datetime.combine(start_date, dtime(int(hm2.group(1)), int(hm2.group(2) or 0)), TZ)
    location = ""
    if host.endswith("theatredeprivas.com"):
        if "vernoux-en-vivarais" in page_text.lower() or "espace louis nodon" in page_text.lower():
            location = "Espace Louis Nodon, 07240 Vernoux-en-Vivarais, Ardèche, France"
        else:
            location = "Théâtre de Privas, place André Malraux, 07000 Privas, Ardèche, France"
    else:
        postal = re.search(r"\b(0[0-9]{4}|[1-9][0-9]{4})\s+([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’-]{1,30})", page_text)
        if postal:
            postal_code = postal.group(1)
            town = postal.group(2).strip(" -'")
            if town.lower() in {"le", "la", "les", "saint", "sainte", "bourg"}:
                rest = page_text[postal.end():].lstrip().split()
                if rest:
                    town += " " + rest[0]
            department = "Ardèche" if postal_code.startswith("07") else ("Drôme" if postal_code.startswith("26") else "France")
            location = f"{postal_code} {town.title()}, {department}, France"
        if not location and host.endswith("valence-romans-tourisme.com"):
            location = "26000 Valence, Drôme, France"
        if not location:
            towns = ["Annonay", "Privas", "Peaugres", "Le Cheylard", "Valence", "Tournon-sur-Rhône",
                     "Saint-Agrève", "Vernoux-en-Vivarais", "Meyras", "Cornas"]
            for town in towns:
                if town.lower() in page_text.lower():
                    postal_code = "07000" if town.lower() == "privas" else ("26000" if town.lower() == "valence" else "")
                    location = f"{postal_code + ' ' if postal_code else ''}{town}, France"
                    break
    if not location:
        return None
    desc_tag = soup.find("meta", attrs={"name": "description"})
    description = clean_text(desc_tag.get("content")) if desc_tag else page_text[:700]
    return {
        "name": title,
        "description": description[:900],
        "startDate": start_value.isoformat(),
        "endDate": end_value.isoformat() if end_value else None,
        "location": location,
        "url": page_url,
        "@type": "Event",
    }

def fetch_html(url: str):
    r = SESSION.get(url, timeout=TIMEOUT, allow_redirects=True)
    r.raise_for_status()
    if len(r.content) > MAX_BODY:
        raise ValueError(f"page too large: {len(r.content)} bytes")
    return r.url, r.text

def load_config():
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

def read_existing_events(days: int):
    cal = Calendar.from_ical(WEB_ICS.read_bytes())
    retained = []
    expired = 0
    for component in cal.walk("VEVENT"):
        comp = copy.deepcopy(component)
        if event_active_and_in_window(comp, days):
            comp["DTSTAMP"] = UTC_NOW
            comp["LAST-MODIFIED"] = UTC_NOW
            retained.append(comp)
        else:
            expired += 1
    return retained, expired

def event_identity(title, start, location):
    d = as_start(start).isoformat() if start else ""
    normalized = re.sub(r"[^a-z0-9]+", "", f"{title} {d} {location}".lower())
    return normalized

def event_component(data):
    component = Event()
    start = data["start"]
    end = data.get("end")
    component.add("UID", re.sub(r"[^a-z0-9-]+", "-", event_identity(data["name"], start, data["location"]))[:90] + "@evenements-alboussiere")
    component.add("DTSTAMP", UTC_NOW)
    component.add("LAST-MODIFIED", UTC_NOW)
    component.add("SUMMARY", data["name"])
    component.add("LOCATION", data["location"])
    component.add("URL", data["url"])
    desc = data.get("description") or ""
    provenance = f"Source vérifiée : {data['url']} | Découverte : {NOW.isoformat()} | Distance approximative depuis Alboussière : {data['distance_km']} km"
    if data.get("organizer"):
        provenance += f" | Organisateur : {data['organizer']}"
    component.add("DESCRIPTION", (desc + "\n\n" + provenance).strip())
    component.add("CATEGORIES", data["category"])
    if isinstance(start, datetime):
        component.add("DTSTART", start)
    else:
        component.add("DTSTART", start)
    if end:
        # Schema.org endDate is inclusive when expressed as a date; iCalendar DTEND is exclusive.
        if isinstance(start, date) and not isinstance(start, datetime) and isinstance(end, date) and not isinstance(end, datetime):
            end = end + timedelta(days=1)
        component.add("DTEND", end)
    elif isinstance(start, date) and not isinstance(start, datetime):
        component.add("DTEND", start + timedelta(days=1))
    return component

def make_calendar(components, name, desc):
    cal = Calendar()
    cal.add("PRODID", "-//Cufflink9705//Agenda Alboussiere//FR")
    cal.add("VERSION", "2.0")
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")
    cal.add("X-WR-CALNAME", name)
    cal.add("X-WR-TIMEZONE", "Europe/Paris")
    cal.add("X-WR-CALDESC", desc)
    for comp in components:
        cal.add_component(copy.deepcopy(comp))
    return cal

def save_ical(components, days):
    updated = TODAY.strftime("%d/%m/%Y")
    desc = f"Événements publics autour d’Alboussière ; horizon {days} jours ; calendrier actualisé le {updated} à {NOW.strftime('%H:%M')} (Europe/Paris)."
    web = make_calendar(components, "Agenda événements autour d’Alboussière", desc)
    WEB_ICS.write_bytes(web.to_ical())
    vtt = [e for e in components if is_vtt_event(get_text(e, "SUMMARY"), get_text(e, "DESCRIPTION"), get_text(e, "CATEGORIES"))]
    sport = make_calendar(vtt, "Agenda VTT autour d’Alboussière", f"VTT, VTTAE et enduro autour d’Alboussière ; actualisé le {updated}.")
    VTT_ICS.write_bytes(sport.to_ical())
    return len(components), len(vtt)

def fetch_source_pages(center, days):
    report = []
    candidates = []
    detail_urls = []
    successful = 0
    for name, url in SOURCE_PAGES:
        status = "ok"
        count = 0
        try:
            final_url, body = fetch_html(url)
            events, links = parse_html(body)
            successful += 1
            for raw in events:
                normalized = normalize_event(raw, final_url, name, center, days)
                if normalized:
                    candidates.append(normalized)
                    count += 1
            for href, title in links:
                full = urljoin(final_url, href)
                if not full.startswith("http") or full.rstrip("/") == final_url.rstrip("/"):
                    continue
                hint = (title + " " + full).lower()
                if any(term in hint for term in LINK_TERMS) or "/catalogue/detail/" in full or "/saison/26-27/" in full or "/fete-manifestation/" in full:
                    detail_urls.append((name, full))
        except Exception as exc:
            status = f"erreur: {type(exc).__name__}: {str(exc)[:180]}"
        report.append({"name": name, "url": url, "status": status, "events": count})
        time.sleep(0.2)

    # Search-feed discovery supplements fixed local calendars. Candidates only become
    # calendar entries when the linked page exposes a structured Event with dates/location.
    rss_success = 0
    rss_report = []
    recent_cutoff = (TODAY - timedelta(days=2)).isoformat()
    rss_candidate_urls = []
    for query in NEWS_QUERIES:
        label = "Google Actualités : " + query
        try:
            r = SESSION.get(NEWS_RSS, params={
                "q": query + " after:" + recent_cutoff,
                "hl": "fr", "gl": "FR", "ceid": "FR:fr"
            }, timeout=TIMEOUT)
            r.raise_for_status()
            root = ET.fromstring(r.content)
            items = root.findall(".//item")
            rss_success += 1
            selected = 0
            for item in items:
                title = clean_text(item.findtext("title"))
                link = clean_text(item.findtext("link"))
                desc = clean_text(item.findtext("description"))
                text_blob = (title + " " + desc).lower()
                if link and any(term in text_blob for term in INTERESTING_TERMS):
                    rss_candidate_urls.append(("Google Actualités", link))
                    selected += 1
                    if selected >= 5:
                        break
            rss_report.append({"name": label, "status": "ok", "items": len(items), "selected": selected})
        except Exception as exc:
            rss_report.append({"name": label, "status": f"erreur: {type(exc).__name__}: {str(exc)[:160]}"})
        time.sleep(0.15)

    # Visit a limited number of event detail pages to keep the daily run polite and bounded.
    seen_urls = set()
    queue = []
    for source_name, url in PRIORITY_EVENT_PAGES + detail_urls + rss_candidate_urls:
        canonical = url.split("#", 1)[0]
        if canonical not in seen_urls:
            seen_urls.add(canonical)
            queue.append((source_name, canonical))
    for source_name, url in queue[:MAX_DETAIL_PAGES]:
        try:
            final_url, body = fetch_html(url)
            raw_events, _ = parse_html(body)
            for raw in raw_events:
                normalized = normalize_event(raw, final_url, source_name, center, days)
                if normalized:
                    candidates.append(normalized)
            fallback = fallback_event_from_detail(final_url, body, source_name)
            if fallback:
                normalized = normalize_event(fallback, final_url, source_name, center, days)
                if normalized:
                    candidates.append(normalized)
        except Exception:
            pass
        time.sleep(0.25)

    return candidates, report, rss_report, successful, rss_success, len(queue[:MAX_DETAIL_PAGES])

def main():
    config = load_config()
    days = int(config.get("fenetre_jours", 60))
    center = (45.0267, 4.7295)  # centre d'Alboussière (07440), utilisé pour le filtre géographique.

    existing, expired = read_existing_events(days)
    old_ids = set()
    old_keys = set()
    old_urls = set()
    for e in existing:
        old_ids.add(get_text(e, "UID"))
        old_keys.add(event_identity(get_text(e, "SUMMARY"), e.get("DTSTART").dt, get_text(e, "LOCATION")))
        if e.get("URL"):
            old_urls.add(get_text(e, "URL"))

    candidates, source_report, rss_report, source_ok, rss_ok, detail_count = fetch_source_pages(center, days)
    if source_ok < 3 and rss_ok < 2:
        raise RuntimeError(
            f"Collecte trop incomplète : {source_ok}/{len(SOURCE_PAGES)} pages et "
            f"{rss_ok}/{len(NEWS_QUERIES)} flux de recherche accessibles. Aucune donnée publiée."
        )

    by_key = {}
    for item in candidates:
        key = event_identity(item["name"], item["start"], item["location"])
        # Keep the most complete event record when multiple sources describe the same item.
        score = sum(bool(item.get(k)) for k in ("description", "url", "location", "end")) + (1 if item.get("distance_km") <= 75 else 0)
        if key not in by_key or score > by_key[key][0]:
            by_key[key] = (score, item)

    additions = []
    for key, (_, item) in by_key.items():
        if key in old_keys or item["url"] in old_urls:
            continue
        additions.append(item)
        old_keys.add(key)
        old_urls.add(item["url"])

    all_components = existing + [event_component(x) for x in additions]
    all_components.sort(key=lambda e: (
        as_start(e.get("DTSTART").dt) if e.get("DTSTART") else date.max,
        get_text(e, "SUMMARY").casefold()
    ))
    total, vtt_total = save_ical(all_components, days)

    # Only new items from this successful scan are displayed in the 24-hour news panel.
    novelty_items = []
    for item in sorted(additions, key=lambda x: as_start(x["start"])):
        start = item["start"]
        date_label = start.strftime("%d/%m/%Y à %H:%M") if isinstance(start, datetime) else start.strftime("%d/%m/%Y")
        novelty_items.append({
            "title": item["name"],
            "date": date_label,
            "location": item["location"],
            "category": item["category"],
            "description": (item.get("description") or f"Événement repéré à environ {item['distance_km']} km d'Alboussière.")[:400],
            "url": item["url"],
        })
    write_json(NEW_PATH, {
        "generatedAt": NOW.isoformat(),
        "publishedAt": NOW.isoformat(),
        "expiresAt": (NOW + timedelta(days=1)).isoformat(),
        "items": novelty_items[:30],
    })

    # Preserve the special-watch entries; do not pretend they were revalidated by agenda scraping.
    watch = {}
    if WATCH_PATH.exists():
        try:
            watch = json.loads(WATCH_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            watch = {"results": []}
    watch["agenda_checked_at"] = NOW.isoformat()
    watch["agenda_sources_ok"] = source_ok + rss_ok
    write_json(WATCH_PATH, watch)

    config["derniere_revision"] = TODAY.isoformat()
    config["notes_veille"] = (
        f"Agenda contrôlé le {TODAY.strftime('%d/%m/%Y')} à {NOW.strftime('%H:%M')} (Europe/Paris). "
        f"{source_ok}/{len(SOURCE_PAGES)} pages d'agenda et {rss_ok}/{len(NEWS_QUERIES)} recherches RSS accessibles ; "
        f"{len(additions)} nouvel(aux) événement(s) structurés ajoutés ; {expired} événement(s) terminé(s) ou hors fenêtre supprimé(s). "
        "Les ajouts nécessitent une date, un lieu, une URL source et un filtrage géographique."
    )
    write_json(CONFIG_PATH, config)

    report = {
        "status": "ok",
        "scan_at": NOW.isoformat(),
        "timezone": "Europe/Paris",
        "schedule": "06:00 local Europe/Paris",
        "window_days": days,
        "center": config.get("centre", "Alboussière (07440)"),
        "source_pages_successful": source_ok,
        "source_pages_total": len(SOURCE_PAGES),
        "rss_successful": rss_ok,
        "rss_total": len(NEWS_QUERIES),
        "detail_pages_visited": detail_count,
        "structured_event_candidates": len(candidates),
        "new_events_added": len(additions),
        "expired_or_out_of_window_removed": expired,
        "active_events_published": total,
        "vtt_events_published": vtt_total,
        "sources": source_report,
        "rss_queries": rss_report,
        "new_events": novelty_items[:30],
    }
    write_json(REPORT_PATH, report)
    print(json.dumps({k: report[k] for k in (
        "status", "scan_at", "source_pages_successful", "source_pages_total",
        "rss_successful", "rss_total", "detail_pages_visited",
        "structured_event_candidates", "new_events_added",
        "expired_or_out_of_window_removed", "active_events_published", "vtt_events_published"
    )}, ensure_ascii=False, indent=2))
    if source_ok < 3:
        print("AVERTISSEMENT : collecte partielle ; consulter veille.json pour le détail des sources.")
    if not additions:
        print("Aucun nouvel événement structuré vérifié cette fois-ci ; les événements valides déjà présents sont conservés.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERREUR VEILLE : {type(exc).__name__}: {exc}", file=sys.stderr)
        raise

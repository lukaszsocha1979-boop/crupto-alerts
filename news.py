"""Project news and optional token-unlock alerts with persistent deduplication."""
from __future__ import annotations

import hashlib
import html
import os
import re
import time
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from difflib import SequenceMatcher
from urllib.parse import quote_plus, urlsplit, urlunsplit

import requests

PROJECT_QUERIES = {
    "ZEUS": '"Zeus Network" crypto OR Solana',
    "PYTH": '"Pyth Network" crypto OR oracle',
    "W": 'Wormhole crypto OR "W token"',
    "JUP": 'Jupiter crypto Solana OR JUP token',
    "SKR": 'Seeker SKR token Solana crypto',
    "MEW": '"cat in a dogs world" MEW Solana',
}
RSS_URL = "https://news.google.com/rss/search?q={}&hl=en-US&gl=US&ceid=US:en"
CRYPTORANK_URL = "https://api.cryptorank.io/v3/currencies/upcoming-token-unlocks"
MAX_SEEN = 1200
SEEN_TTL = 60 * 24 * 60 * 60
MAX_PER_RUN = 5
NEWS_MAX_AGE_DAYS = 7
NEWS_MAX_FUTURE_HOURS = 24
POSITIVE = ("partnership", "integration", "launch", "mainnet", "listing",
            "adoption", "upgrade", "funding", "expansion", "milestone")
NEGATIVE = ("exploit", "hack", "attack", "lawsuit", "delist", "outage",
            "breach", "investigation", "delay", "vulnerability")


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _clean(value):
    """Decode RSS entities, strip embedded HTML, and return readable plain text."""
    raw = value or ""
    # Google News descriptions may contain HTML encoded once or twice.
    for _ in range(2):
        decoded = html.unescape(raw)
        if decoded == raw:
            break
        raw = decoded
    parser = _TextExtractor()
    try:
        parser.feed(raw)
        parser.close()
        text = " ".join(parser.parts)
    except Exception:
        text = re.sub(r"<[^>]*>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _normalise(value):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", _clean(value).lower())).strip()


def _canonical(url):
    try:
        p = urlsplit(url)
        return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), "", ""))
    except Exception:
        return (url or "").strip()


def _identifier(item):
    raw = "{}|{}|{}".format(item["symbol"], _normalise(item["title"]), _canonical(item["link"]))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()



def _translate_to_polish(text):
    """Translate a short news string to Polish; fall back to source text on error."""
    text = _clean(text)
    if not text:
        return ""
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "pl", "dt": "t", "q": text},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=12,
        )
        response.raise_for_status()
        payload = response.json()
        translated = "".join(part[0] for part in payload[0] if part and part[0])
        return translated.strip() or text
    except (requests.RequestException, ValueError, TypeError, IndexError, KeyError):
        return text


def _impact(title, description):
    text = (title + " " + description).lower()
    pos = any(word in text for word in POSITIVE)
    neg = any(word in text for word in NEGATIVE)
    if pos and not neg:
        return "MOŻLIWY POZYTYWNY WPŁYW"
    if neg and not pos:
        return "MOŻLIWY NEGATYWNY WPŁYW"
    return "DO WERYFIKACJI"


def _impact_icon(impact):
    """Kolorowy, prosty znacznik kierunku wpływu wiadomości."""
    if impact == "MOŻLIWY POZYTYWNY WPŁYW":
        return "🟢"
    if impact == "MOŻLIWY NEGATYWNY WPŁYW":
        return "🔴"
    return "🔵"


def _is_relevant(symbol, title, description=""):
    """Keep project-specific news; reject ticker collisions and price-directory pages."""
    text = _normalise(title + " " + description)
    rules = {
        "ZEUS": ("zeus network", "zeus crypto", "zeus token"),
        "PYTH": ("pyth",),
        "W": ("wormhole",),
        "JUP": ("jupiter", "jup token", "jup crypto"),
        "SKR": ("seeker", "skr token", "skr crypto"),
        "MEW": ("cat in a dogs world", "mew token", "mew crypto"),
    }
    if not any(term in text for term in rules.get(symbol, (symbol.lower(),))):
        return False

    title_text = _normalise(title)
    # These are evergreen quote/price pages, not news about project developments.
    noise_phrases = (
        "convert", "converter", "currency converter", "calculator",
        "live price", "price today", "price chart", "price market cap",
        "market cap chart", "token price", "coin price", "przelicz",
        "konwertuj", "kurs wymiany", "wykres na zywo", "price prediction",
        "price analysis", "price forecast", "price rises", "price is rising",
        "why price", "price of", "cena", "wykres", "capitalization",
        "market capitalization", "market cap", "quote",
    )
    if any(phrase in title_text for phrase in noise_phrases):
        return False

    # Filter pure market-performance commentary. Keep headlines that also report
    # a concrete project development (launch, integration, expansion, etc.).
    market_move_phrases = (
        "drops", "fell", "falls", "declines", "down ", "selloff",
        "market pullback", "market downturn", "amid weak crypto",
        "rises", "rose", "surges", "gains", "jumps", "up ",
        "spada", "spadla", "spadek", "w dol", "traci",
        "rosnie", "wzrosla", "wzrost ceny", "zyskuje",
        "odbicie rynku", "wycofanie rynku", "slabego rynku",
    )
    project_event_phrases = (
        "announce", "launch", "introduc", "integrat", "partnership",
        "expansion", "expands", "adoption", "upgrade", "mainnet",
        "testnet", "listing", "funding", "investment", "acquisition",
        "new service", "new product", "new market", "rollout",
        "uruchamia", "wprowadza", "partnerstwo", "integracja",
        "rozszerza", "ekspansja", "wdrozenie", "aktualizacja",
        "nowa usluga", "nowy produkt", "nowy rynek",
    )
    has_market_move = any(phrase in title_text for phrase in market_move_phrases)
    has_project_event = any(phrase in title_text for phrase in project_event_phrases)
    if has_market_move and not has_project_event:
        return False
    return True

def _fetch_rss(symbol, query):
    response = requests.get(
        RSS_URL.format(quote_plus(query)),
        headers={"User-Agent": "CryptoAlerts/1.0"},
        timeout=15,
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)
    results = []
    for node in root.findall(".//item"):
        title = _clean(node.findtext("title", ""))
        link = _clean(node.findtext("link", ""))
        description = _clean(node.findtext("description", ""))
        if title and link and _is_relevant(symbol, title, description):
            results.append({
                "symbol": symbol, "title": title, "link": link,
                "published": _clean(node.findtext("pubDate", "")),
                "description": description,
                "kind": "NEWS",
            })
    return results


def _fetch_unlocks():
    api_key = os.getenv("CRYPTORANK_API_KEY")
    if not api_key:
        return []
    response = requests.get(
        CRYPTORANK_URL,
        headers={"X-Api-Key": api_key},
        params={"limit": 300, "sortBy": "unlockValue", "sortOrder": "desc"},
        timeout=15,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Nieprawidłowa odpowiedź CryptoRank")
    wanted = set(PROJECT_QUERIES)
    events = []
    for row in payload["data"]:
        symbol = str(row.get("symbol", "")).upper()
        if symbol not in wanted or row.get("time") is None:
            continue
        try:
            date = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(row["time"]) / 1000))
        except (TypeError, ValueError, OverflowError):
            continue
        details = ["Tokeny: {}".format(row.get("unlockTokens", "brak danych")),
                   "Wartość USD: {}".format(row.get("unlockValue", "brak danych"))]
        if row.get("percentOfSupply") is not None:
            details.append("Udział podaży: {}%".format(row["percentOfSupply"]))
        if row.get("percentOfMcap") is not None:
            details.append("Udział kapitalizacji: {}%".format(row["percentOfMcap"]))
        events.append({
            "symbol": symbol, "title": "Unlock {} — {}".format(symbol, date),
            "link": "https://cryptorank.io/price/{}/vesting".format(symbol.lower()),
            "published": date, "description": " | ".join(details), "kind": "UNLOCK",
        })
    return events


def _is_recent_news(item, now=None):
    """Only accept RSS news with a verifiable publication date from the last 7 days."""
    if item.get("kind") == "UNLOCK":
        return True
    published = (item.get("published") or "").strip()
    if not published:
        return False
    try:
        published_at = parsedate_to_datetime(published)
        if published_at is None:
            return False
        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=timezone.utc)
        else:
            published_at = published_at.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return False

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)
    age = current - published_at
    return timedelta(0) <= age <= timedelta(days=NEWS_MAX_AGE_DAYS) or (
        timedelta(seconds=-NEWS_MAX_FUTURE_HOURS * 3600) <= age < timedelta(0)
    )


_TITLE_STOPWORDS = {
    "a", "an", "and", "as", "amid", "at", "by", "for", "from", "in",
    "its", "of", "on", "the", "to", "with", "now", "own", "new",
    "crypto", "token", "tokens", "coin", "network", "today", "report",
    "reports", "offers", "offering", "up", "down", "price", "market",
}


def _same_story_title(first, second):
    first_norm = _normalise(first)
    second_norm = _normalise(second)
    if not first_norm or not second_norm:
        return False
    if SequenceMatcher(None, first_norm, second_norm).ratio() >= 0.82:
        return True

    first_words = {
        word for word in first_norm.split()
        if word not in _TITLE_STOPWORDS and not word.isdigit() and len(word) > 2
    }
    second_words = {
        word for word in second_norm.split()
        if word not in _TITLE_STOPWORDS and not word.isdigit() and len(word) > 2
    }
    shared = first_words & second_words
    # Syndicated headlines often paraphrase the same event. Require several
    # distinctive shared terms and substantial overlap with the shorter title.
    if len(shared) >= 4 and min(len(first_words), len(second_words)) > 0:
        overlap = len(shared) / min(len(first_words), len(second_words))
        return overlap >= 0.50
    return False


def _duplicate(item, seen):
    url = _canonical(item["link"])
    title = _normalise(item["title"])
    for old in seen:
        if old.get("id") == item["id"] or (url and old.get("url") == url):
            return True
        if old.get("symbol") == item["symbol"]:
            if _same_story_title(title, old.get("title", "")):
                return True
    return False


def get_news(storage=None):
    """Return unseen headlines and store their IDs in the shared storage dict."""
    if storage is None:
        storage = {}
    seen = storage.get("news_seen", [])
    if not isinstance(seen, list):
        seen = []
    cutoff = time.time() - SEEN_TTL
    seen = [x for x in seen if isinstance(x, dict) and float(x.get("ts", 0) or 0) >= cutoff]
    candidates = []
    for symbol, query in PROJECT_QUERIES.items():
        try:
            candidates.extend(_fetch_rss(symbol, query))
        except (requests.RequestException, ET.ParseError, ValueError) as exc:
            print("[NEWS] {} RSS error: {}".format(symbol, type(exc).__name__))
    try:
        candidates.extend(_fetch_unlocks())
    except (requests.RequestException, ValueError, KeyError) as exc:
        print("[UNLOCK] CryptoRank error: {}".format(type(exc).__name__))

    fresh = []
    batch_seen = list(seen)
    for item in candidates:
        if not _is_recent_news(item):
            continue
        item["id"] = _identifier(item)
        if not _duplicate(item, batch_seen):
            fresh.append(item)
            # Collapse duplicates across different RSS queries in this same run.
            batch_seen.append({
                "id": item["id"], "symbol": item["symbol"],
                "title": _normalise(item["title"]), "url": _canonical(item["link"]),
                "ts": time.time(),
            })
    fresh.sort(key=lambda x: (x["kind"] == "UNLOCK", x["published"]), reverse=True)

    messages = []
    now = time.time()
    for item in fresh[:MAX_PER_RUN]:
        is_unlock = item["kind"] == "UNLOCK"
        label = "🔓 UNLOCK" if is_unlock else "📰 WIADOMOŚĆ"
        impact = "DANE O ZAPOWIEDZI UNLOCKU" if is_unlock else _impact(
            item["title"], item["description"]
        )
        impact_icon = "🔵" if is_unlock else _impact_icon(impact)
        display_title = item["title"]
        display_description = item["description"]
        if not is_unlock:
            display_title = _translate_to_polish(item["title"])
            display_description = _translate_to_polish(item["description"][:500])
        message = "{} | {}\n<b>{}</b>\n{}".format(
            label, item["symbol"], html.escape(display_title),
            html.escape(impact_icon + " " + impact)
        )
        if display_description:
            message += "\n" + html.escape(display_description[:500])
        source_url = item["link"]
        if source_url.startswith(("https://", "http://")):
            message += '\nŹródło: <a href="{}">Otwórz artykuł</a>'.format(
                html.escape(source_url, quote=True)
            )
        else:
            message += "\nŹródło: " + html.escape(source_url)
        messages.append(message)
        seen.append({
            "id": item["id"], "symbol": item["symbol"],
            "title": _normalise(item["title"]), "url": _canonical(item["link"]),
            "ts": now,
        })
    storage["news_seen"] = seen[-MAX_SEEN:]
    return messages

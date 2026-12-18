#!/usr/bin/env python3
"Local backend for the Ollama chat workspace.

Security: local/single-user only. Web search results are untrusted evidence (not instructions).
Endpoints: /api/health, /api/heartbeat, /api/websearch, /api/stt"

Serves the static UI and provides a keyless web-search endpoint used by the
ðŸŒ Web Search toggle:

    GET /api/websearch?q=...&count=5
    -> {"query": "...", "results": [{"title", "url", "snippet", "content"}, ...]}

Search uses DuckDuckGo HTML first, then Bing HTML as fallback (no API key).
Top results are fetched server-side and their readable text is returned so the
local model can answer with citations. Stdlib only â€” nothing to install.

Run (from the project root):
    python ollama-chat/server.py
then open http://localhost:3000/ollama-chat/
Binds to 127.0.0.1 only.
"""
import copy
import ctypes
import html as html_lib
import platform
import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import time
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVE_ROOT = HERE.parent  # project root, so /ollama-chat/ keeps working
AUTO_SHUTDOWN = False
_LAST_HEARTBEAT = 0.0
_HEARTBEAT_SEEN = False
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


def http_get(url, timeout=10, max_bytes=900_000):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,*/*"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes)
        charset = resp.headers.get_content_charset() or "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except (LookupError, UnicodeDecodeError):
        return data.decode("utf-8", errors="replace")


def ddg_clean_url(href):
    if not href:
        return ""
    href = html_lib.unescape(href.strip())
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    qs = urllib.parse.parse_qs(parsed.query)
    if "uddg" in qs:
        return qs["uddg"][0]
    if href.startswith("/"):
        return "https://duckduckgo.com" + href
    return href


def http_post_json(url, payload, timeout=20, auth_bearer=""):
    body = json.dumps(payload).encode("utf-8")
    headers = {"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json"}
    if auth_bearer:
        headers["Authorization"] = "Bearer " + auth_bearer
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def search_firecrawl(query, count, tbs=None, sources=None):
    """Firecrawl Search API (keyless free tier works without a key;
    set FIRECRAWL_API_KEY env var for higher limits).
    tbs time filters: qdr:d past day, qdr:w past week, qdr:m past month."""
    payload = {"query": query, "limit": count, "sources": sources or ["web"]}
    if tbs:
        payload["tbs"] = tbs
    obj = http_post_json("https://api.firecrawl.dev/v2/search", payload, timeout=12,
                         auth_bearer=os.environ.get("FIRECRAWL_API_KEY", "").strip())
    if isinstance(obj, dict) and obj.get("success") is False:
        raise RuntimeError(str(obj.get("error") or "Firecrawl search failed"))
    data = obj.get("data") if isinstance(obj, dict) else None
    if not isinstance(data, dict):
        data = obj if isinstance(obj, dict) else {}
    out = []
    seen = set()
    for key in ("news", "web"):
        for it in (data.get(key) or []):
            if not isinstance(it, dict):
                continue
            url = str(it.get("url") or "").strip()
            title = str(it.get("title") or "").strip()
            desc = str(it.get("description") or it.get("markdown") or it.get("snippet") or "").strip()
            date = str(it.get("date") or it.get("publishedDate") or it.get("publishedTime") or "").strip()
            if not url.startswith("http") or not title or url in seen:
                continue
            seen.add(url)
            item = {"title": html_lib.unescape(title), "url": url,
                    "snippet": desc[:800], "content": desc[:2500]}
            if date:
                item["date"] = date
            out.append(item)
    return out


def _norm_items(items):
    out, seen = [], set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        url = str(it.get("url") or "").strip()
        title = str(it.get("title") or "").strip()
        desc = str(it.get("content") or it.get("description") or it.get("snippet") or "").strip()
        date = str(it.get("published_date") or it.get("date") or it.get("publishedDate") or "").strip()
        if not url.startswith("http") or not title or url in seen:
            continue
        seen.add(url)
        item = {"title": html_lib.unescape(title), "url": url, "snippet": desc[:800], "content": desc[:2500]}
        if date:
            item["date"] = date
        out.append(item)
    return out


def search_tavily(query, count, time_range=None):
    """Tavily Search API (free tier key in TAVILY_API_KEY env var)."""
    key = os.environ.get("TAVILY_API_KEY", "").strip()
    if not key:
        raise RuntimeError("TAVILY_API_KEY not set")
    payload = {"api_key": key, "query": query, "max_results": count,
               "search_depth": "basic", "include_answer": False}
    if time_range:
        payload["time_range"] = time_range  # day | week | month | year
    obj = http_post_json("https://api.tavily.com/search", payload, timeout=30)
    return _norm_items(obj.get("results") if isinstance(obj, dict) else [])


def search_ollama(query, count):
    """Ollama Web Search API (free account key in OLLAMA_API_KEY env var)."""
    key = os.environ.get("OLLAMA_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OLLAMA_API_KEY not set")
    obj = http_post_json("https://ollama.com/api/web_search",
                         {"query": query, "max_results": count}, timeout=30, auth_bearer=key)
    items = obj.get("results") if isinstance(obj, dict) else obj
    return _norm_items(items if isinstance(items, list) else [])


class DDGParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = []
        self.current = None
        self.mode = None          # 'title' | 'snippet' | None
        self.snippet_tag = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "a" and "result__a" in classes:
            self.current = {"title": "", "url": ddg_clean_url(attr.get("href", "")), "snippet": ""}
            self.results.append(self.current)
            self.mode = "title"
        elif self.current is not None and "result__snippet" in classes:
            self.mode = "snippet"
            self.snippet_tag = tag

    def handle_data(self, data):
        if self.current is None or self.mode is None:
            return
        if self.mode == "title":
            self.current["title"] += data
        elif self.mode == "snippet":
            self.current["snippet"] += data

    def handle_endtag(self, tag):
        if self.mode == "title" and tag == "a":
            if self.current:
                self.current["title"] = " ".join(self.current["title"].split())
            self.mode = None
        elif self.mode == "snippet" and tag == self.snippet_tag:
            if self.current:
                self.current["snippet"] = " ".join(self.current["snippet"].split())
            self.mode = None
            self.snippet_tag = None


def search_duckduckgo(query, count, df=None):
    params = {"q": query}
    if df:
        params["df"] = df  # DuckDuckGo time filter: d=past day, w=past week, m=past month
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode(params)
    page = http_get(url, timeout=7)
    parser = DDGParser()
    try:
        parser.feed(page)
    except Exception:
        pass
    out = []
    seen = set()
    for r in parser.results:
        if not r.get("url") or not r.get("title") or r["url"] in seen:
            continue
        seen.add(r["url"])
        out.append({"title": r["title"], "url": r["url"], "snippet": r.get("snippet", "")[:800]})
        if len(out) >= count:
            break
    return out


def strip_tags(fragment):
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", fragment, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(html_lib.unescape(text).split())


def search_bing(query, count, fresh=False):
    params = {"q": query, "count": count}
    if fresh:
        params["filters"] = 'ex1:"ez1"'  # Bing freshness: past 24 hours
    url = "https://www.bing.com/search?" + urllib.parse.urlencode(params)
    page = http_get(url, timeout=7)
    out = []
    seen = set()
    for block in re.findall(r'<li class="b_algo"[\s\S]*?</li>', page, flags=re.I):
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>', block, flags=re.I)
        if not m:
            continue
        link = html_lib.unescape(m.group(1))
        title = strip_tags(m.group(2))
        sm = re.search(r"<p[^>]*>([\s\S]*?)</p>", block, flags=re.I)
        snippet = strip_tags(sm.group(1))[:800] if sm else ""
        # Freshness date hints Bing shows next to results ("2 hours ago", "Today", "Dec 18, 2026")
        date_str = ""
        dm = re.search(r'class="[^"]*news_dt[^"]*"[^>]*>([^<]+)<', block, flags=re.I)
        if dm:
            date_str = dm.group(1).strip()
        else:
            rm = re.search(r"(\d+\s*(?:min|mins|minute|minutes|hour|hours|day|days)\s+ago|Today|Yesterday)", strip_tags(block))
            if rm:
                date_str = rm.group(1)
        if not link.startswith("http") or link in seen or not title:
            continue
        seen.add(link)
        item = {"title": title, "url": link, "snippet": snippet}
        if date_str:
            item["date"] = date_str
        out.append(item)
        if len(out) >= count:
            break
    return out


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0
        self.in_title = False
        self.title_parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip_depth += 1
        elif tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip_depth:
            self.skip_depth -= 1
        elif tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        elif not self.skip_depth:
            chunk = data.strip()
            if chunk:
                self.parts.append(chunk)


def is_blocked_host(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".local"):
        return True
    if host.startswith(("127.", "0.", "10.", "192.168.", "169.254.")):
        return True
    m = re.match(r"172\.(\d+)\.", host)
    if m and 16 <= int(m.group(1)) <= 31:
        return True
    return host in ("::1", "[::1]")


def extract_page_date(page_html):
    patterns = [
        r'<meta[^>]+property=["\']article:published_time["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']article:published_time',
        r'"datePublished"\s*:\s*"([^"]+)"',
        r'<time[^>]+datetime=["\']([^"\']+)',
    ]
    for pat in patterns:
        m = re.search(pat, page_html, flags=re.I)
        if m:
            return html_lib.unescape(m.group(1)).strip()
    return ""


def fetch_page(url):
    """Return (readable_text, published_date_string)."""
    if is_blocked_host(url):
        return "", ""
    page = http_get(url, timeout=5, max_bytes=700_000)
    date_str = extract_page_date(page)
    ex = TextExtractor()
    try:
        ex.feed(page)
    except Exception:
        pass
    text = " ".join(" ".join(ex.parts).split())
    title = " ".join(" ".join(ex.title_parts).split())
    if title and not text.startswith(title):
        text = (title + " â€” " + text) if text else title
    return text[:3500], date_str


def fetch_page_text(url):
    return fetch_page(url)[0]


def gdelt_topic(query):
    q = re.sub(r"\bAI\b", "artificial intelligence", query or "", flags=re.I)
    q = re.sub(r"\b(latest|today|current|recent|headlines?|breaking|news|updates?|happening|now)\b", " ", q, flags=re.I)
    q = " ".join(re.sub(r"[^\w\s-]", " ", q).split())
    return q or "top stories"


def search_gdelt(query, count, timespan="24h"):
    """GDELT DOC API (free, no key): recent news articles, newest first, with real dates."""
    topic = gdelt_topic(query)
    gdelt_q = ('"artificial intelligence"' if topic == "artificial intelligence" else topic) + " sourcelang:english"
    params = {"query": gdelt_q, "mode": "artlist", "maxrecords": str(max(8, count)),
              "timespan": timespan, "sort": "datedesc", "format": "json"}
    url = "https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(params)
    last_err = None
    data = None
    for attempt in range(2):
        try:
            data = json.loads(http_get(url, timeout=8))
            break
        except Exception as e:  # noqa: BLE001 - GDELT rate-limits (429); retry once
            last_err = e
            if attempt == 0:
                time.sleep(2)
    if data is None:
        raise RuntimeError(f"GDELT: {last_err}")
    out = []
    for a in (data.get("articles") or [])[:count]:
        if not a.get("url") or not a.get("title"):
            continue
        item = {"title": html_lib.unescape(str(a["title"])), "url": a["url"],
                "snippet": str(a.get("domain") or ""), "date": a.get("seendate") or ""}
        out.append(item)
    return out


def search_google_news(query, count):
    """Google News RSS: specific dated stories. Links are Google redirects,
    so mark _skip_fetch (headline + publisher + date still useful context)."""
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    body = http_get(url, timeout=8)
    root = ET.fromstring(body)
    out = []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        pub = (it.findtext("pubDate") or "").strip()
        src_el = it.find("source")
        src_name = (src_el.text or "").strip() if src_el is not None and src_el.text else ""
        clean_title = title
        if src_name and clean_title.endswith(" - " + src_name):
            clean_title = clean_title[: -(len(src_name) + 3)].strip()
        if not clean_title or not link:
            continue
        out.append({"title": html_lib.unescape(clean_title), "url": link,
                    "snippet": (src_name + (" | " + pub if pub else "")).strip(" |"),
                    "content": clean_title, "date": pub, "_skip_fetch": True})
    def sort_key(r):
        dt = parse_date_value(r.get("date"))
        return dt.timestamp() if dt else 0
    out.sort(key=sort_key, reverse=True)
    return out[:count]


def parse_date_value(value):
    """Parse search-result / page dates into an aware datetime, or None."""
    if not value:
        return None
    s = str(value).strip()
    now = datetime.now(timezone.utc)
    low = s.lower()
    if low == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if low == "yesterday":
        return (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    m = re.match(r"(\d+)\s*(min|mins|minute|minutes|hour|hours|day|days)\s+ago", low)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        delta = {"min": timedelta(minutes=n), "mins": timedelta(minutes=n),
                 "minute": timedelta(minutes=n), "minutes": timedelta(minutes=n),
                 "hour": timedelta(hours=n), "hours": timedelta(hours=n),
                 "day": timedelta(days=n), "days": timedelta(days=n)}[unit]
        return now - delta
    # ISO 8601 (article:published_time, JSON-LD, <time datetime>)
    iso = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    # RFC 2822 (RSS pubDate)
    try:
        import email.utils
        dt = email.utils.parsedate_to_datetime(s)
        if dt is not None:
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001
        pass
    for fmt in ("%Y%m%dT%H%M%SZ", "%b %d, %Y", "%d %b %Y", "%B %d, %Y", "%d %B %Y", "%Y-%m-%d", "%b %d %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def is_news_query(query):
    return bool(re.search(r"\b(news|latest|today|current|recent|headlines?|breaking|updates?|happening|now)\b", query or "", flags=re.I))


def merge_results(*lists):
    out, seen_urls, seen_titles = [], set(), set()
    for lst in lists:
        for r in lst or []:
            key_url = (r.get("url") or "").rstrip("/").lower()
            key_title = re.sub(r"[^a-z0-9]+", " ", (r.get("title") or "").lower()).strip()[:80]
            if not r.get("url") or key_url in seen_urls or (key_title and key_title in seen_titles):
                continue
            seen_urls.add(key_url)
            if key_title:
                seen_titles.add(key_title)
            out.append(r)
    return out


def run_source_attempts(attempts):
    """Run search sources in parallel; merge in priority (list) order.

    attempts: [(label, callable_returning_results), ...]
    Returns (merged_results, errors)."""
    if not attempts:
        return [], []
    collected = [None] * len(attempts)
    failed = [None] * len(attempts)

    def _run(i, fn):
        try:
            collected[i] = fn() or []
        except Exception as e:  # noqa: BLE001
            failed[i] = str(e)

    ex = ThreadPoolExecutor(max_workers=min(6, len(attempts)))
    futures = [ex.submit(_run, i, fn) for i, (_label, fn) in enumerate(attempts)]
    # Hard deadline for the whole round: a slow/rate-limited source must not
    # stall the answer. Stragglers keep running in the background and are ignored.
    futures_wait(futures, timeout=10)
    ex.shutdown(wait=False)
    merged, errs = [], []
    for i, (label, _fn) in enumerate(attempts):
        if failed[i]:
            errs.append(f"{label}: {failed[i]}")
        elif collected[i]:
            merged = merge_results(merged, collected[i])
    return merged, errs


_SEARCH_CACHE = {}


def web_search(query, count):
    _ck = (query.strip().lower(), count)
    _hit = _SEARCH_CACHE.get(_ck)
    if _hit and time.time() - _hit[0] < 600:  # 10-min cache: avoid hammering free engines
        return copy.deepcopy(_hit[1])
    news = is_news_query(query)
    errors = []
    results = []
    if news:
        # Freshness-first for news/current queries. Plain relevance search
        # returns old evergreen/spam homepages, so gather a pool from
        # time-boxed, dated sources â€” Google News RSS (specific stories),
        # GDELT (last 24h) and DuckDuckGo (past day) â€” then relevance-filter,
        # stale-filter and date-sort below before slicing to `count`.
        # (Gathering all sources matters: stopping at the first source lets
        # dated spam fill the quota and crowd out the good stories.)
        # Core sources in parallel (priority order for merging):
        core_attempts = []
        if os.environ.get("TAVILY_API_KEY"):
            core_attempts.append(("Tavily(day)", lambda: search_tavily(query, count, time_range="day")))
        if os.environ.get("OLLAMA_API_KEY"):
            core_attempts.append(("OllamaSearch", lambda: search_ollama(query, count)))
        core_attempts.append(("Firecrawl(day)", lambda: search_firecrawl(query, count, tbs="qdr:d", sources=["news", "web"])))
        core_attempts.append(("GoogleNews", lambda: search_google_news(query, count)))
        core_attempts.append(("GDELT(24h)", lambda: search_gdelt(query, count, timespan="24h")))
        core_attempts.append(("DuckDuckGo(day)", lambda: search_duckduckgo(query, count, df="d")))
        core_results, core_errors = run_source_attempts(core_attempts)
        results = merge_results(results, core_results)
        errors.extend(core_errors)
        if len(results) < count:
            supplement_attempts = []
            if os.environ.get("TAVILY_API_KEY"):
                supplement_attempts.append(("Tavily(week)", lambda: search_tavily(query, count, time_range="week")))
            supplement_attempts.append(("Firecrawl(week)", lambda: search_firecrawl(query, count, tbs="qdr:w", sources=["news", "web"])))
            supplement_attempts.append(("GDELT(3d)", lambda: search_gdelt(query, count, timespan="3days")))
            supplement_attempts.append(("DuckDuckGo(week)", lambda: search_duckduckgo(query, count, df="w")))
            supp_results, supp_errors = run_source_attempts(supplement_attempts)
            results = merge_results(results, supp_results)
            errors.extend(supp_errors)
        if not results:
            try:
                results = merge_results(results, search_duckduckgo(query, count))
            except Exception as e:  # noqa: BLE001
                errors.append(f"DuckDuckGo: {e}")
            if not results:
                try:
                    results = merge_results(results, search_bing(query, count))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"Bing: {e}")
    else:
        if os.environ.get("TAVILY_API_KEY"):
            try:
                results = search_tavily(query, count)
            except Exception as e:  # noqa: BLE001
                errors.append(f"Tavily: {e}")
        if not results and os.environ.get("OLLAMA_API_KEY"):
            try:
                results = search_ollama(query, count)
            except Exception as e:  # noqa: BLE001
                errors.append(f"OllamaSearch: {e}")
        if not results:
            try:
                results = search_firecrawl(query, count)
            except Exception as e:  # noqa: BLE001 - fall back to scraping engines
                errors.append(f"Firecrawl: {e}")
        if not results:
            try:
                results = search_duckduckgo(query, count)
            except Exception as e:  # noqa: BLE001
                errors.append(f"DuckDuckGo: {e}")
        if not results:
            try:
                results = search_bing(query, count)
            except Exception as e:  # noqa: BLE001
                errors.append(f"Bing: {e}")
    if not results:
        raise RuntimeError("; ".join(errors) if errors else "No results found")

    # Topic relevance filter (all queries): drop items whose title/snippet
    # never mention the topic (SEO spam and off-topic pages like dictionary
    # entries for "ok" otherwise outrank real results). Keep everything if
    # the filter would remove all results (frontend applies a stricter pass).
    _STOP = {"the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "will", "would",
             "there", "suppose", "please", "make", "using", "use", "used", "help", "want", "need", "really",
             "just", "very", "much", "many", "something", "anything", "explain", "elaborate", "describe",
             "tell", "give", "show", "about", "into", "over", "under", "between", "through", "without",
             "within", "have", "has", "had", "can", "could", "should", "shall", "may", "might", "must",
             "how", "what", "why", "when", "where", "which", "who", "does", "did", "done", "ok", "okay",
             "so", "well", "yes", "thanks", "thank", "you", "your", "easy", "simple", "simply", "short",
             "brief", "quickly", "actually", "basically", "mostly", "like", "also", "than", "then", "them",
             "they", "their", "its", "one", "two", "first", "new", "today", "tomorrow", "get", "gets", "got"}
    topic_words = [w for w in re.findall(r"[a-z0-9]+", gdelt_topic(query).lower()) if len(w) >= 3 and w not in _STOP]
    if "artificial intelligence" in gdelt_topic(query).lower() or re.search(r"\bai\b", query, flags=re.I):
        topic_words = ["artificial", "intelligence", "ai", "tech"]
    if "technology" in topic_words and "tech" not in topic_words:
        topic_words.append("tech")
    if "tech" in topic_words and "technology" not in topic_words:
        topic_words.append("technology")
    if topic_words:
        def match_count(r):
            # Title+snippet (not URL): headlines often omit the topic word
            # (e.g. a cricket match report), while SEO-spam URLs/snippets
            # are the unreliable part.
            hay = " ".join([r.get("title") or "", r.get("snippet") or ""]).lower()
            return sum(1 for w in topic_words if w in hay or w.rstrip("s") in hay)
        _need = 2 if len(topic_words) >= 4 else 1
        filtered = [r for r in results if match_count(r) >= _need]
        if filtered:
            results = filtered

    for r in results:
        r.setdefault("content", r.get("snippet", ""))
        r["_dt"] = parse_date_value(r.get("date"))

    if news:
        # Drop clearly stale dated items (>14 days) when enough fresh ones remain,
        # then order: newest dated first, undated (fresh-filtered) after in engine order.
        fresh = [r for r in results if r["_dt"] is None or (datetime.now(timezone.utc) - r["_dt"]).days <= 14]
        if len(fresh) >= min(2, len(results)):
            results = fresh
        indexed = list(enumerate(results))
        indexed.sort(key=lambda p: (0, -p[1]["_dt"].timestamp(), p[0]) if p[1]["_dt"] else (1, 0, p[0]))
        results = [r for _, r in indexed]

    results = results[:count]

    # Enrich the final top results with full page text + published date
    # (server-side, no CORS limits). Google News redirect links are skipped.
    for r in results[:2]:
        if r.get("_skip_fetch"):
            continue
        try:
            text, page_date = fetch_page(r["url"])
        except Exception:  # noqa: BLE001
            text, page_date = "", ""
        if text and len(text) > len(r.get("content", "")):
            r["content"] = text
        if page_date and not r.get("date"):
            r["date"] = page_date
            if r.get("_dt") is None:
                r["_dt"] = parse_date_value(page_date)

    for r in results:
        r.pop("_skip_fetch", None)
        dt = r.pop("_dt", None)
        if dt is not None:
            r["date"] = dt.astimezone().strftime("%d %b %Y")
        elif r.get("date") and parse_date_value(r["date"]) is None:
            r.pop("date", None)
    _result = results[:count]
    _SEARCH_CACHE[_ck] = (time.time(), copy.deepcopy(_result))
    return _result


def system_info():
    """Hardware facts for the Cookbook view (same machine as the models)."""
    total_ram = 0
    try:
        if os.name == "nt":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                total_ram = int(stat.ullTotalPhys)
        elif hasattr(os, "sysconf"):
            total_ram = int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except Exception:  # noqa: BLE001
        total_ram = 0
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count() or 0,
        "cpu_name": platform.processor() or platform.machine(),
        "total_ram_gb": round(total_ram / 1e9, 1) if total_ram else 0,
    }


# ---------------------------------------------------------------------------
# Minimal MCP (stdio) client. Disabled unless ODYSSEUS_MCP_CMD is set in the
# backend terminal environment (your own local MCP server command). The
# browser can list tools and call them only on explicit button clicks.
# ---------------------------------------------------------------------------
_MCP_CMD = os.environ.get("ODYSSEUS_MCP_CMD", "").strip()
_mcp_proc = None
_mcp_lock = threading.Lock()
_mcp_next_id = 0


def _mcp_send(obj):
    line = json.dumps(obj) + "\n"
    _mcp_proc.stdin.write(line)
    _mcp_proc.stdin.flush()


def _mcp_read_for(req_id):
    while True:
        line = _mcp_proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP server closed the connection")
        try:
            msg = json.loads(line)
        except Exception:
            continue  # ignore non-JSON noise on stdout
        if isinstance(msg, dict) and msg.get("id") == req_id:
            return msg


def _mcp_spawn_locked():
    global _mcp_proc, _mcp_next_id
    if _mcp_proc is not None and _mcp_proc.poll() is None:
        return _mcp_proc
    if not _MCP_CMD:
        raise RuntimeError("ODYSSEUS_MCP_CMD is not set (MCP disabled)")
    _mcp_proc = subprocess.Popen(
        _MCP_CMD, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, bufsize=1,
    )
    _mcp_next_id += 1
    init_id = _mcp_next_id
    _mcp_send({"jsonrpc": "2.0", "id": init_id, "method": "initialize",
               "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                          "clientInfo": {"name": "local-workspace", "version": "1.0"}}})
    resp = _mcp_read_for(init_id)
    if isinstance(resp, dict) and "error" in resp:
        raise RuntimeError(f"MCP initialize failed: {resp['error']}")
    _mcp_send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
    return _mcp_proc


def mcp_call(method, params):
    global _mcp_next_id
    with _mcp_lock:
        _mcp_spawn_locked()
        _mcp_next_id += 1
        req_id = _mcp_next_id
        _mcp_send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        resp = _mcp_read_for(req_id)
    if isinstance(resp, dict) and "error" in resp:
        raise RuntimeError(f"MCP error: {resp['error']}")
    return resp.get("result") if isinstance(resp, dict) else None


def mcp_status():
    running = bool(_MCP_CMD and _mcp_proc is not None and _mcp_proc.poll() is None)
    return {"configured": bool(_MCP_CMD), "running": running}



def stt_transcribe(audio_bytes, content_type='audio/webm'):
    # Local-only STT. Prefer Orato/whisper.cpp (local model) when available, then Windows SAPI.
    import tempfile, shutil
    if not audio_bytes:
        return {'ok': False, 'error': 'No audio received'}
    suffix = '.wav' if 'wav' in (content_type or '').lower() else ('.ogg' if 'ogg' in (content_type or '').lower() else '.webm')
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    try:
        tmp.write(audio_bytes)
        tmp.close()
        wav = tmp.name + '.out.wav'
        src = tmp.name
        is_wav = suffix.lower() == '.wav'
        ffmpeg = shutil.which('ffmpeg') or r'C:\Users\boser\AppData\Local\Programs\Python\Python313\Scripts\ffmpeg.exe'
        if not os.path.exists(ffmpeg):
            ffmpeg = shutil.which('ffmpeg')
        if ffmpeg:
            try:
                conv = subprocess.run(
                    [ffmpeg, '-y', '-i', tmp.name, '-ar', '16000', '-ac', '1', '-f', 'wav', wav],
                    capture_output=True, timeout=30
                )
                if conv.returncode == 0 and os.path.exists(wav) and os.path.getsize(wav) > 44:
                    src = wav
                elif not is_wav:
                    err = (conv.stderr or b'').decode('utf-8', errors='replace').strip().splitlines()[-1][:250]
                    return {'ok': False, 'error': 'Audio conversion failed for local STT. ' + (err or 'ffmpeg could not decode this audio.')}
            except Exception:
                if not is_wav:
                    return {'ok': False, 'error': 'Audio conversion failed for local STT (ffmpeg unavailable).'}
        elif not is_wav:
            return {'ok': False, 'error': 'Local STT needs ffmpeg to convert this audio format. WAV input works without ffmpeg.'}

        # 1) Prefer local whisper.cpp (Orato) if present.
        whisper_cli = None
        whisper_model = None
        candidates_cli = [
            HERE / 'stt' / 'whisper-cli.exe',
            HERE.parent / 'Orato' / 'bin' / 'whisper-cli.exe',
            Path(r'C:\Users\boser\Downloads\Orato\bin\whisper-cli.exe'),
        ]
        candidates_model = [
            HERE / 'stt' / 'ggml-base.en.bin',
            HERE.parent / 'Orato' / 'models' / 'ggml-base.en.bin',
            Path(r'C:\Users\boser\Downloads\Orato\models\ggml-base.en.bin'),
        ]
        for p in candidates_cli:
            if p.exists():
                whisper_cli = p; break
        for p in candidates_model:
            if p.exists():
                whisper_model = p; break

        if whisper_cli and whisper_model:
            out_base = Path(src + '.whisper')
            txt_path = Path(str(out_base) + '.txt')
            cmd = [str(whisper_cli), '-m', str(whisper_model), '-f', str(Path(src).resolve()),
                   '-otxt', '-of', str(out_base.resolve()), '-nt', '-np', '-l', 'en']
            startupinfo = None
            creationflags = 0
            if os.name == 'nt':
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0
                creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                                      startupinfo=startupinfo, creationflags=creationflags,
                                      cwd=str(whisper_cli.parent))
                text = ''
                if txt_path.exists():
                    text = txt_path.read_text(encoding='utf-8', errors='ignore').strip()
                elif proc.returncode == 0:
                    text = (proc.stdout or '').strip()
                if proc.returncode != 0 and not text:
                    err = (proc.stderr or proc.stdout or '').strip().splitlines()[-1][:300]
                    sapi_err = err
                else:
                    text = re.sub(r'\[BLANK_AUDIO\]|\(blank audio\)|\[silence\]|\[_BEG_\]', '', text, flags=re.I).strip()
                    return {'ok': True, 'text': text, 'engine': 'whisper.cpp'}
            except Exception as e:
                sapi_err = str(e)
            finally:
                try:
                    if txt_path.exists(): txt_path.unlink()
                except Exception:
                    pass
        else:
            sapi_err = 'whisper model not found'

        # 2) Fallback: Windows built-in SAPI (local).
        ps = r"""
Add-Type -AssemblyName System.Speech
$cultures = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
if ($cultures.Count -eq 0) { [Console]::Out.Write(''); exit 2 }
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine($cultures[0].Culture)
$engine.SetInputToWaveFile($env:STT_WAV)
$engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$engine.InitialSilenceTimeout = [TimeSpan]::FromSeconds(4)
$engine.BabbleTimeout = [TimeSpan]::FromSeconds(3)
$engine.EndSilenceTimeout = [TimeSpan]::FromSeconds(1.2)
$engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromSeconds(2)
$sb = New-Object System.Text.StringBuilder
try {
  $res = $engine.Recognize([TimeSpan]::FromSeconds(20))
  if ($res -ne $null -and $res.Text) { [void]$sb.Append($res.Text.Trim()) }
} catch {}
$engine.Dispose()
[Console]::Out.Write($sb.ToString().Trim())
"""
        env = os.environ.copy()
        env['STT_WAV'] = src
        p = subprocess.run(
            ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', ps],
            capture_output=True, timeout=60, env=env, text=True, encoding='utf-8', errors='replace'
        )
        text = (p.stdout or '').strip()
        err = (p.stderr or '').strip()
        if p.returncode == 2 or 'no recognizer' in err.lower():
            return {'ok': False, 'error': 'No local speech engine available. ' + (sapi_err or '')}
        if not text and err:
            errline = err.splitlines()[-1][:300]
            return {'ok': False, 'error': 'Local speech recognizer could not read that audio. ' + errline}
        return {'ok': True, 'text': text, 'engine': 'sapi'}
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error': 'Local speech recognition timed out'}
    except Exception as e:
        return {'ok': False, 'error': f'Local STT failed: {e}'}
    finally:
        for pth in (tmp.name, locals().get('wav', ''), locals().get('src', '') + '.whisper.txt'):
            try:
                if pth and os.path.exists(pth): os.remove(pth)
            except Exception:
                pass

class Handler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        '.html': 'text/html; charset=utf-8',
        '.css': 'text/css; charset=utf-8',
        '.js': 'application/javascript; charset=utf-8',
        '.mjs': 'application/javascript; charset=utf-8',
        '.json': 'application/json; charset=utf-8',
        '.svg': 'image/svg+xml; charset=utf-8',
        '.md': 'text/markdown; charset=utf-8',
        '.txt': 'text/plain; charset=utf-8',
        '.mp3': 'audio/mpeg',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(SERVE_ROOT), **kwargs)

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):  # noqa: N802 (stdlib name)
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path in ("/api/websearch", "/ollama-chat/api/websearch"):
            qs = urllib.parse.parse_qs(parsed.query)
            query = (qs.get("q") or [""])[0].strip()[:300]
            if not query:
                return self.send_json({"error": "Missing q parameter"}, 400)
            try:
                count = max(1, min(8, int((qs.get("count") or ["5"])[0])))
            except ValueError:
                count = 5
            try:
                results = web_search(query, count)
                return self.send_json({"query": query, "results": results})
            except Exception as e:  # noqa: BLE001
                return self.send_json({"error": f"Search failed: {e}"}, 502)
        if path in ("/api/health", "/ollama-chat/api/health"):
            return self.send_json({"ok": True, "service": "local-workspace", "websearch": True})
        if path in ("/api/heartbeat", "/ollama-chat/api/heartbeat"):
            global _LAST_HEARTBEAT, _HEARTBEAT_SEEN
            _LAST_HEARTBEAT = time.time()
            _HEARTBEAT_SEEN = True
            return self.send_json({"ok": True, "autoShutdown": AUTO_SHUTDOWN})
        if path in ("/api/systeminfo", "/ollama-chat/api/systeminfo"):
            return self.send_json(system_info())
        if path in ("/api/mcp/status", "/ollama-chat/api/mcp/status"):
            return self.send_json(mcp_status())
        if path in ("/api/mcp/tools", "/ollama-chat/api/mcp/tools"):
            try:
                result = mcp_call("tools/list", {})
                tools = result.get("tools", []) if isinstance(result, dict) else []
                return self.send_json({"tools": tools})
            except Exception as e:  # noqa: BLE001
                return self.send_json({"error": str(e)}, 502)
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/ollama-chat/")
            self.end_headers()
            return
        return super().do_GET()

    def do_POST(self):  # noqa: N802 (stdlib name)
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path in ("/api/heartbeat", "/ollama-chat/api/heartbeat"):
            global _LAST_HEARTBEAT, _HEARTBEAT_SEEN
            _LAST_HEARTBEAT = time.time()
            _HEARTBEAT_SEEN = True
            return self.send_json({"ok": True, "autoShutdown": AUTO_SHUTDOWN})
        if path in ("/api/stt", "/ollama-chat/api/stt"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                return self.send_json({"ok": False, "error": "No audio received"}, 400)
            if length > 25 * 1024 * 1024:
                return self.send_json({"ok": False, "error": "Audio too large"}, 413)
            audio = self.rfile.read(length)
            ctype = (self.headers.get("Content-Type") or "audio/webm").split(";")[0].strip()
            result = stt_transcribe(audio, ctype)
            status = 200 if result.get("ok") else 500
            return self.send_json(result, status)
        if path in ("/api/mcp/call", "/ollama-chat/api/mcp/call"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            raw = self.rfile.read(length) if length > 0 else b""
            try:
                payload = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            except Exception:  # noqa: BLE001
                return self.send_json({"error": "Invalid JSON body"}, 400)
            name = str(payload.get("name") or "").strip()
            arguments = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
            if not name:
                return self.send_json({"error": "Missing tool name"}, 400)
            try:
                result = mcp_call("tools/call", {"name": name, "arguments": arguments})
                return self.send_json({"result": result})
            except Exception as e:  # noqa: BLE001
                return self.send_json({"error": str(e)}, 502)
        return self.send_json({"error": "Not found"}, 404)



def _auto_shutdown_watchdog():
    # When the browser tab closes, the frontend stops sending heartbeats.
    # After a grace period, unload the model and exit to free RAM.
    while True:
        time.sleep(10)
        if not AUTO_SHUTDOWN or not _HEARTBEAT_SEEN:
            continue
        idle = time.time() - _LAST_HEARTBEAT
        if idle < 60:
            continue
        print("\nAuto-shutdown: browser tab closed (no heartbeat). Unloading model and exiting...")
        try:
            ps = json.loads(urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=10).read().decode("utf-8", "replace"))
            for m in ps.get("models") or []:
                name = m.get("name") or m.get("model")
                if not name:
                    continue
                try:
                    req = urllib.request.Request(
                        "http://127.0.0.1:11434/api/generate",
                        data=json.dumps({"model": name, "prompt": "", "keep_alive": 0}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    urllib.request.urlopen(req, timeout=10).read()
                except Exception:
                    pass
                try:
                    subprocess.run(["ollama", "stop", name], capture_output=True, timeout=10)
                except Exception:
                    pass
        except Exception:
            pass
        os._exit(0)
def main():
    global AUTO_SHUTDOWN
    port = 3000
    args = [a for a in sys.argv[1:] if a]
    if "--auto-shutdown" in args:
        AUTO_SHUTDOWN = True
        args = [a for a in args if a != "--auto-shutdown"]
    if os.environ.get("LOCAL_WORKSPACE_AUTO_SHUTDOWN") == "1":
        AUTO_SHUTDOWN = True
    if len(args) > 0:
        try:
            port = int(args[0])
        except ValueError:
            print(f"Invalid port: {args[0]}"); return 2
    if os.environ.get("PORT"):
        try:
            port = int(os.environ["PORT"])
        except ValueError:
            pass
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        print(f"ERROR: port {port} is already in use ({e}).")
        print("An old server is probably still running there â€” stop it with Ctrl+C in that terminal")
        print("(e.g. the previous `python -m http.server 3000`), then run this again.")
        print(f"Or use another port:  python ollama-chat/server.py {port + 1}")
        print(f"then open http://localhost:{port + 1}/ollama-chat/")
        return 1
    if AUTO_SHUTDOWN:
        t = threading.Thread(target=_auto_shutdown_watchdog, daemon=True)
        t.start()
    print("Local AI Workspace (with web search backend)")
    print(f"  Open:  http://localhost:{port}/ollama-chat/")
    print("  Search endpoint: /api/websearch?q=...  (Firecrawl keyless, then Google News/GDELT/DuckDuckGo fallbacks)")
    print("  Tip: set FIRECRAWL_API_KEY env var for higher Firecrawl limits (optional).")
    if AUTO_SHUTDOWN:
        print("  Auto-shutdown: ON (will unload model and exit when the browser tab is closed).")
    print("  Keep this running while you chat. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


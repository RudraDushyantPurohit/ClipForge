"""
Earnings Data & Transcript Pre-Fetcher
Retrieves live market snapshots (Yahoo Finance), SEC EDGAR 8-K Exhibit 99.1
official earnings releases & 10-Q metadata, and Bing/Google News RSS +
online earnings call transcript snippets to ground LLM research.
All network calls are fault-tolerant and degrade gracefully to empty dicts.
"""
from __future__ import annotations

import datetime as dt
import html
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import requests

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_SEC_HEADERS = {
    "User-Agent": "ClipForgeEarningsResearch research@clipforge.local",
    "Accept": "application/json, text/html",
}

_PREFERRED_TRANSCRIPT_DOMAINS = (
    "fool.com",
    "stockanalysis.com",
    "finance.yahoo.com",
    "thestreet.com",
    "investing.com",
    "insidermonkey.com",
    "roic.ai",
    "earningscall.ai",
    "sec.gov",
    "cnbc.com",
    "reuters.com",
)

_SKIP_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "twitter.com",
    "x.com",
    "facebook.com",
    "reddit.com",
    "linkedin.com",
)


def _fmt_pct(val: float | None) -> str | None:
    if val is None:
        return None
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.2f}%"


def fetch_market_snapshot(ticker: str) -> dict:
    """
    Fetch 1-year daily price history from Yahoo Finance public chart API.
    Returns price levels and multi-timeframe returns, or {} on failure.
    """
    symbol = (ticker or "").strip().upper()
    if not symbol:
        return {}

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    try:
        resp = requests.get(
            url,
            params={"range": "1y", "interval": "1d", "includePrePost": "true"},
            headers=_BROWSER_HEADERS,
            timeout=10,
        )
        if not resp.ok:
            return {}
        payload = resp.json()
        result = (payload.get("chart") or {}).get("result") or []
        if not result:
            return {}

        data = result[0]
        meta = data.get("meta") or {}
        timestamps = data.get("timestamp") or []
        quote = ((data.get("indicators") or {}).get("quote") or [{}])[0]
        closes_raw = quote.get("close") or []
        highs_raw = quote.get("high") or []
        lows_raw = quote.get("low") or []

        pairs = [
            (ts, c)
            for ts, c in zip(timestamps, closes_raw)
            if ts is not None and c is not None
        ]
        if len(pairs) < 2:
            return {}

        latest_ts, _ = pairs[-1]
        last_close = float(pairs[-1][1])
        prev_day_close = float(pairs[-2][1])

        def _pct_from_offset(trading_days: int) -> float | None:
            if len(pairs) <= trading_days:
                return None
            base = float(pairs[-1 - trading_days][1])
            return ((last_close - base) / base) * 100.0 if base else None

        latest_year = dt.datetime.fromtimestamp(latest_ts, dt.timezone.utc).year
        ytd_base = None
        for ts, c in pairs:
            if dt.datetime.fromtimestamp(ts, dt.timezone.utc).year == latest_year:
                ytd_base = float(c)
                break
        ytd_pct = ((last_close - ytd_base) / ytd_base) * 100.0 if ytd_base else None

        valid_highs = [float(h) for h in highs_raw if h is not None]
        valid_lows = [float(l) for l in lows_raw if l is not None]
        wk52_high = float(meta.get("fiftyTwoWeekHigh") or (max(valid_highs) if valid_highs else last_close))
        wk52_low = float(meta.get("fiftyTwoWeekLow") or (min(valid_lows) if valid_lows else last_close))
        pct_off_high = ((last_close - wk52_high) / wk52_high) * 100.0 if wk52_high else None

        day_pct = ((last_close - prev_day_close) / prev_day_close) * 100.0 if prev_day_close else None

        return {
            "symbol": symbol,
            "company_name": meta.get("longName") or meta.get("shortName") or symbol,
            "currency": meta.get("currency", "USD"),
            "last_close": round(last_close, 2),
            "prev_close": round(prev_day_close, 2),
            "last_trade_date": dt.datetime.fromtimestamp(latest_ts, dt.timezone.utc).strftime("%Y-%m-%d"),
            "day_pct": _fmt_pct(day_pct),
            "5d_pct": _fmt_pct(_pct_from_offset(5)),
            "1m_pct": _fmt_pct(_pct_from_offset(21)),
            "3m_pct": _fmt_pct(_pct_from_offset(63)),
            "ytd_pct": _fmt_pct(ytd_pct),
            "1y_pct": _fmt_pct(((last_close - float(pairs[0][1])) / float(pairs[0][1])) * 100.0 if pairs[0][1] else None),
            "52wk_low": round(wk52_low, 2),
            "52wk_high": round(wk52_high, 2),
            "pct_off_52wk_high": _fmt_pct(pct_off_high),
        }
    except Exception:
        return {}


def _clean_html_to_text(raw_html: str) -> str:
    """Strip scripts/styles/tags and collapse whitespace."""
    text = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav)[^>]*>.*?</\1>", " ", raw_html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def _unwrap_bing_url(link: str) -> str:
    if not link:
        return ""
    parsed = urlparse(link)
    if "bing.com" in parsed.netloc:
        qs = parse_qs(parsed.query)
        if "url" in qs and qs["url"]:
            return unquote(qs["url"][0])
    return link


def _search_bing_news_rss(query: str, max_results: int = 8) -> list[dict]:
    """Query Bing News RSS for direct article links + multi-sentence descriptions."""
    try:
        url = f"https://www.bing.com/news/search?q={quote_plus(query)}&format=rss"
        resp = requests.get(url, headers=_BROWSER_HEADERS, timeout=12)
        if not resp.ok:
            return []
        root = ET.fromstring(resp.text)
        items = []
        for el in root.findall(".//item"):
            title = (el.findtext("title") or "").strip()
            raw_link = (el.findtext("link") or "").strip()
            direct_url = _unwrap_bing_url(raw_link)
            desc = _clean_html_to_text(el.findtext("description") or "")
            pub_date = (el.findtext("pubDate") or "").strip()
            if not direct_url.startswith("http"):
                continue
            domain = urlparse(direct_url).netloc.lower()
            if any(bad in domain for bad in _SKIP_DOMAINS):
                continue
            items.append({
                "title": title,
                "url": direct_url,
                "snippet": desc,
                "pub_date": pub_date,
            })
            if len(items) >= max_results:
                break
        return items
    except Exception:
        return []


def _search_google_news_rss(query: str, max_results: int = 8) -> list[dict]:
    """Query Google News RSS for headlines & source attribution."""
    try:
        url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
        resp = requests.get(url, headers=_BROWSER_HEADERS, timeout=12)
        if not resp.ok:
            return []
        root = ET.fromstring(resp.text)
        items = []
        for el in root.findall(".//item"):
            title = (el.findtext("title") or "").strip()
            link = (el.findtext("link") or "").strip()
            pub_date = (el.findtext("pubDate") or "").strip()
            if not title:
                continue
            items.append({
                "title": title,
                "url": link,
                "snippet": "",
                "pub_date": pub_date,
            })
            if len(items) >= max_results:
                break
        return items
    except Exception:
        return []


MARKET_NEWS_MAX_AGE = dt.timedelta(hours=48)


def fetch_market_coverage(topic: str, now: dt.datetime) -> list[dict]:
    """Return recent, dated market coverage for the clip topic."""
    query = f"{topic[:120]} industry stock market outlook"
    for search in (_search_bing_news_rss, _search_google_news_rss):
        stories = {}
        for item in search(query, max_results=8):
            try:
                published = parsedate_to_datetime(item["pub_date"])
            except (ValueError, TypeError, OverflowError):
                continue
            source = item["url"]
            if (published.tzinfo is not None and now - MARKET_NEWS_MAX_AGE <= published <= now
                    and source.startswith("https://") and item["title"]):
                stories[source] = {"headline": item["title"], "url": source,
                                   "published_at": published.astimezone(dt.timezone.utc).isoformat()}
        if stories:
            return list(stories.values())
    return []


def _score_transcript_candidate(item: dict, ticker: str, quarter: str) -> int:
    url = item.get("url", "").lower()
    title = item.get("title", "").lower()
    score = 0
    if "transcript" in title or "transcript" in url or "earnings_call" in url:
        score += 6
    if "earnings call" in title or "conference call" in title:
        score += 4
    if ticker.lower() in title or ticker.lower() in url:
        score += 3
    if quarter.lower() in title or quarter.lower() in url:
        score += 2
    if any(dom in url for dom in _PREFERRED_TRANSCRIPT_DOMAINS):
        score += 3
    if "news.google.com" in url:
        score -= 5  # Google News wrapper URLs don't resolve directly via simple GET
    return score


def _extract_relevant_excerpt(full_text: str, max_chars: int = 5500) -> str:
    """
    Extract high-signal windows from a transcript or SEC release:
    headline highlights, segment tables, guidance/outlook, capex/cash flow, and Q&A.
    """
    if len(full_text) <= max_chars:
        return full_text

    head = full_text[:2200]
    mid_hits = []
    keywords = (
        "segment", "cloud", "guidance", "outlook", "capex", "capital expenditure",
        "free cash flow", "repurchase", "dividend", "question-and-answer", "q&a",
    )
    lower = full_text.lower()
    for kw in keywords:
        idx = lower.find(kw, 1800)
        if idx != -1:
            start = max(1800, idx - 220)
            end = min(len(full_text), idx + 900)
            snippet = full_text[start:end].strip()
            if snippet not in mid_hits:
                mid_hits.append(snippet)
        if sum(len(s) for s in mid_hits) > max_chars - 2400:
            break

    combined = head + "\n...\n" + "\n...\n".join(mid_hits)
    return combined[:max_chars]


def _fetch_sec_earnings_release(ticker: str, quarter: str, fy: str) -> dict:
    """
    Look up SEC CIK, recent 8-K (Item 2.02) / 10-Q filings, and download Exhibit 99.1
    official earnings press release when available.
    """
    symbol = (ticker or "").strip().upper()
    if not symbol:
        return {}
    try:
        r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=_SEC_HEADERS, timeout=8)
        if not r.ok:
            return {}
        mapping = r.json()
        cik_str = None
        title = None
        for entry in mapping.values():
            if str(entry.get("ticker", "")).upper() == symbol:
                cik_str = str(entry["cik_str"]).zfill(10)
                title = entry.get("title")
                break
        if not cik_str:
            return {}

        sub_r = requests.get(f"https://data.sec.gov/submissions/CIK{cik_str}.json", headers=_SEC_HEADERS, timeout=10)
        if not sub_r.ok:
            return {"cik": cik_str, "company_name": title}

        recent = ((sub_r.json().get("filings") or {}).get("recent") or {})
        forms = recent.get("form") or []
        dates = recent.get("filingDate") or []
        report_dates = recent.get("reportDate") or []
        acc_nums = recent.get("accessionNumber") or []
        primary_docs = recent.get("primaryDocument") or []
        items_list = recent.get("items") or []

        cik_int = str(int(cik_str))
        filings = []
        target_exhibit_url = None
        target_exhibit_text = ""

        # Prefer Item 2.02 8-K filings matching the target year if possible
        year_digits = re.sub(r"\D", "", fy or "")
        if len(year_digits) == 2:
            year_digits = "20" + year_digits

        candidates_8k = []
        for form, fdate, rdate, acc, doc, items in zip(
            forms, dates, report_dates, acc_nums, primary_docs, items_list
        ):
            if form in ("10-Q", "10-K", "8-K"):
                acc_clean = acc.replace("-", "")
                doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/{doc}"
                if len(filings) < 6:
                    filings.append({
                        "form": form,
                        "filing_date": fdate,
                        "report_date": rdate,
                        "items": items,
                        "url": doc_url,
                    })
                if form == "8-K" and ("2.02" in str(items)):
                    year_match = 1 if (year_digits and (year_digits in fdate or year_digits in rdate)) else 0
                    candidates_8k.append((year_match, fdate, acc_clean))

        # Check up to 3 Item 2.02 8-Ks for Exhibit 99.1 matching the target quarter/year
        candidates_8k.sort(key=lambda x: (x[0], x[1]), reverse=True)
        q_num = re.sub(r"\D", "", quarter or "")
        q_words = {
            "1": ("first quarter", "q1"),
            "2": ("second quarter", "q2"),
            "3": ("third quarter", "q3"),
            "4": ("fourth quarter", "q4", "full year"),
        }.get(q_num, ())

        for _, fdate, acc_clean in candidates_8k[:3]:
            idx_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/index.json"
            try:
                ir = requests.get(idx_url, headers=_SEC_HEADERS, timeout=8)
                if not ir.ok:
                    continue
                dir_items = ((ir.json().get("directory") or {}).get("item") or [])
                ex_files = [
                    it.get("name", "")
                    for it in dir_items
                    if it.get("name", "").lower().endswith((".htm", ".html"))
                    and "index" not in it.get("name", "").lower()
                    and "headers" not in it.get("name", "").lower()
                    and (
                        "99" in it.get("name", "").lower()
                        or "exhibit" in it.get("name", "").lower()
                        or "earn" in it.get("name", "").lower()
                        or "press" in it.get("name", "").lower()
                    )
                ]
                ex_files.sort(key=lambda n: (0 if "99" in n.lower() else 1, len(n)))
                for fname in ex_files[:2]:
                    ex_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/{fname}"
                    er = requests.get(ex_url, headers=_SEC_HEADERS, timeout=10)
                    if not er.ok:
                        continue
                    cleaned = _clean_html_to_text(er.text)
                    head_low = cleaned[:3500].lower()
                    year_match = (not year_digits or year_digits in head_low or
                                  re.search(r'\bf(?:iscal\s+year|y)\s*' + re.escape(year_digits[-2:]) + r'\b', head_low))
                    if (q_words and not any(w in head_low for w in q_words)) or not year_match:
                        continue
                    target_exhibit_url = ex_url
                    target_exhibit_text = cleaned
                    break
                if target_exhibit_text:
                    break
            except Exception:
                continue

        return {
            "cik": cik_str,
            "company_name": title,
            "recent_filings": filings,
            "release_url": target_exhibit_url,
            "release_excerpt": _extract_relevant_excerpt(target_exhibit_text, max_chars=5500) if target_exhibit_text else "",
        }
    except Exception:
        return {}


def fetch_earnings_transcript_context(ticker: str, quarter: str, fy: str) -> dict:
    """
    Search online for the earnings call transcript, news coverage, and SEC 8-K
    press release for the target ticker/quarter/fy.
    """
    symbol = (ticker or "").strip().upper()
    q = (quarter or "").strip().upper()
    y = (fy or "").strip().upper()
    y_clean = y.replace("FY", "20") if re.fullmatch(r"FY\d{2}", y) else y.replace("FY", "")

    market_snapshot = fetch_market_snapshot(symbol)
    company_hint = (market_snapshot.get("company_name") or symbol).split()[0]
    sec_info = _fetch_sec_earnings_release(symbol, q, y_clean)

    # Search Bing News RSS (direct links + descriptions) and Google News RSS (headlines)
    bing_transcript = _search_bing_news_rss(f"{symbol} {q} {y_clean} earnings call transcript", max_results=6)
    bing_results = _search_bing_news_rss(f"{symbol} {q} {y_clean} earnings beat miss segment guidance", max_results=6)
    gnews_hits = _search_google_news_rss(f"{symbol} {q} {y_clean} earnings call transcript OR guidance OR segment", max_results=8)

    seen_urls = set()
    all_bing = []
    for item in bing_transcript + bing_results:
        u = item.get("url", "")
        if u and u not in seen_urls:
            seen_urls.add(u)
            all_bing.append(item)

    all_bing.sort(key=lambda it: _score_transcript_candidate(it, symbol, q), reverse=True)

    sources: list[str] = []
    excerpts: list[str] = []
    transcript_found = False

    if sec_info.get("release_url") and sec_info.get("release_excerpt"):
        sources.append(sec_info["release_url"])
        excerpts.append(
            f"SEC OFFICIAL EARNINGS RELEASE (8-K Exhibit 99.1 - {sec_info['release_url']}):\n"
            f"{sec_info['release_excerpt']}"
        )

    # Include Bing + Google News headlines/snippets as grounded context
    news_lines = []
    for item in all_bing[:6]:
        line = f"- {item['title']} ({item['url']})"
        if item.get("snippet"):
            line += f": {item['snippet']}"
        news_lines.append(line)
    for item in gnews_hits[:6]:
        news_lines.append(f"- {item['title']}")
    if news_lines:
        excerpts.append("NEWS & TRANSCRIPT SEARCH LEADS:\n" + "\n".join(news_lines))

    # Fetch up to 2 direct transcript / earnings articles from Bing results
    fetched_count = 0
    for item in all_bing[:5]:
        if fetched_count >= 2:
            break
        url = item["url"]
        try:
            r = requests.get(url, headers=_BROWSER_HEADERS, timeout=10)
            if not r.ok or "text/html" not in r.headers.get("Content-Type", "").lower():
                continue
            cleaned = _clean_html_to_text(r.text)
            if len(cleaned) < 700:
                continue
            if symbol.lower() not in cleaned.lower() and company_hint.lower() not in cleaned.lower():
                continue

            is_transcript = any(
                kw in cleaned.lower()
                for kw in (
                    "operator", "question-and-answer", "prepared remarks",
                    "earnings call transcript", "earnings call", "q&a session",
                )
            )
            if is_transcript and q and (q.lower() in cleaned.lower() or q.lower() in item.get("title", "").lower()) and y_clean in (cleaned + item.get("title", "")):
                transcript_found = True

            sources.append(url)
            window = _extract_relevant_excerpt(cleaned, max_chars=4200)
            label = "TRANSCRIPT / CALL ARTICLE EXCERPT" if is_transcript else "EARNINGS ARTICLE EXCERPT"
            excerpts.append(f"{label} ({url}):\n{window}")
            fetched_count += 1
        except Exception:
            continue

    return {
        "transcript_found": transcript_found,
        "sources": sources,
        "excerpt": "\n\n".join(excerpts)[:13000],
        "market_snapshot": market_snapshot,
        "sec_info": sec_info,
    }

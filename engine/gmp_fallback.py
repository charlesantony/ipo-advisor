"""Alphave GMP source adapter for the original IPO Advisor.

Preserves validate_or_fill_gmp's public contract; no changes to the model,
site, database schema, scheduler, or subscription collection.
"""
import math
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from logging_utils import logger

IST = ZoneInfo('Asia/Kolkata')
GMP_URL = 'https://www.alphave.in/ipo'
SOURCE_KIND = 'ALPHAVE_GMP'
_CACHE = None
_CACHE_SECONDS = 60
_MAX_QUOTE_AGE_MINUTES = 120


class _TextParser(HTMLParser):
    """Read the server-rendered source text, excluding scripts and styles."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.ignored += 1
        elif not self.ignored and tag in ("h3", "h4"):
            self.text.append("|" + tag.upper() + "|")

    def handle_data(self, data):
        if not self.ignored:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.ignored:
            self.ignored -= 1


def _name(s):
    s = re.sub(r'\b(?:limited|ltd|ipo)\b', ' ', str(s or '').lower())
    return re.sub(r'[^a-z0-9]', '', s)


def _num(s):
    if isinstance(s, bool) or s is None:
        return None
    s = str(s).strip().replace(',', '').replace('−', '-').replace('₹', '').replace('%', '').strip()
    # Reject ranges, missing markers, and text instead of guessing.
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', s):
        return None
    v = float(s)
    return v if math.isfinite(v) else None


def _band_high(s):
    s = str(s).strip().replace(',', '')
    m = re.fullmatch(r'₹?\s*(\d+(?:\.\d+)?)\s*(?:[–—-]\s*₹?\s*(\d+(?:\.\d+)?))?', s)
    if not m:
        return None
    low = float(m[1]); high = float(m[2] or m[1])
    return high if 0 < low <= high else None


def _date(s):
    for fmt in ('%d %b %Y', '%d %B %Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(str(s).strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _now(v=None):
    if v is None:
        return datetime.now(IST)
    if not isinstance(v, datetime):
        v = datetime.fromisoformat(str(v))
    return (v if v.tzinfo else v.replace(tzinfo=IST)).astimezone(IST)


_AMOUNT = r"[+-]?\d[\d,]*(?:\.\d+)?"
_TIME = r"\d{1,2}:\d{2}\s*[ap]m"
_DAY = r"\d{1,2}\s+[A-Za-z]+"
_WEEKDAY = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*"
_QUOTE = re.compile(
    rf"GMP\s+₹\s*({_AMOUNT})\s*\(\s*({_AMOUNT})\s*%\s+on the\s+₹\s*({_AMOUNT})"
    rf"\s+upper band\s*\)\s*,\s*at\s+({_TIME})\s*\.",
    re.I,
)
_OPEN = re.compile(
    rf"(?P<name>.+?)\s*\((?P<segment>mainboard|SME)\)\s+Bidding\s+"
    rf"{_WEEKDAY}\s+{_DAY}\s*[–—-]\s*{_WEEKDAY}\s+{_DAY}\s*,\s*"
    rf"closes\s+{_WEEKDAY}\s+(?P<close>{_DAY})(?:\s+(?P<year>\d{{4}}))?\s*\.\s*"
    rf"Price band\s+(?P<band>₹\s*{_AMOUNT}(?:\s*[–—-]\s*₹?\s*{_AMOUNT})?)\s*,",
    re.I,
)


def _fresh(observed, now):
    age = (now - observed).total_seconds() / 60
    if not 0 <= age <= _MAX_QUOTE_AGE_MINUTES:
        raise ValueError("GMP source timestamp stale or future: " + observed.isoformat())


def _time_on(day, clock):
    clock = re.sub(r"\s+", " ", clock.strip().upper())
    if not re.search(r"\s[AP]M$", clock):
        clock = re.sub(r"([AP]M)$", r" \1", clock)
    return datetime.combine(day, datetime.strptime(clock, "%I:%M %p").time(), tzinfo=IST)


def _parse_page(html, now):
    parser = _TextParser()
    parser.feed(html)
    text = " ".join(" ".join(parser.text).split()).replace("−", "-")
    # The source dates its GMP section separately from the subscription
    # readings. Do not treat a fresh subscription update as a fresh GMP.
    stamps = re.findall(
        rf"\bIPO GMP today\s+{_WEEKDAY}\s*,\s*({_DAY}\s+\d{{4}})\s*,\s*as of\s+({_TIME})\s+IST\b",
        text, re.I,
    )
    if len(stamps) != 1:
        raise ValueError("GMP source timestamp missing or ambiguous")
    day_text, clock = stamps[0]
    day = datetime.strptime(day_text, "%d %B %Y").date()
    observed = _time_on(day, clock)
    _fresh(observed, now)

    section = re.search(r"\|H3\|\s*Open for bidding now\s+(.+?)(?=\|H3\||$)", text, re.I)
    if not section:
        raise ValueError("Open IPO source section missing")
    # A heading starts each issue. Restrict extraction to that issue's
    # own section, not the summary or subscription text.
    rows = []
    for chunk in section[1].split("|H4|"):
        m = _OPEN.match(chunk.strip())
        if not m:
            continue
        row = m.groupdict()
        remainder = chunk.strip()[m.end():]
        quotes = list(_QUOTE.finditer(remainder))
        absent = re.findall(r"No grey.market premium reported\s*\(\s*₹\s*0\s*\)\s*\.", remainder, re.I)
        if len(quotes) == 1 and not absent:
            quote = quotes[0]
            row.update(gmp=quote[1], pct=quote[2], quote_price=quote[3],
                       quote_time=_time_on(day, quote[4]))
        elif not quotes and len(absent) == 1:
            row.update(gmp=None, pct=None, quote_price=None, quote_time=observed)
        else:
            continue
        rows.append(row)
    if not rows:
        raise ValueError("GMP source schema missing or empty")
    return rows, observed


def _load_page(now):
    global _CACHE
    if _CACHE and time.monotonic()-_CACHE[0] < _CACHE_SECONDS:
        rows, observed = _CACHE[1:]
        if 0 <= (now-observed).total_seconds()/60 <= _MAX_QUOTE_AGE_MINUTES:
            return rows, observed
    req = urllib.request.Request(GMP_URL, headers={'User-Agent':'IPO-Advisor/1.0', 'Accept':'text/html,application/xhtml+xml'})
    with urllib.request.urlopen(req, timeout=12) as resp:
        url = urllib.parse.urlsplit(resp.geturl())
        if url.scheme != 'https' or url.hostname not in {'www.alphave.in','alphave.in'}:
            raise ValueError('Unexpected GMP redirect')
        body = resp.read(5_000_001)
        if len(body)>5_000_000:
            raise ValueError('Unexpected GMP response size')
        html = body.decode('utf-8',errors='replace')
    rows, observed = _parse_page(html,now)
    _CACHE = (time.monotonic(),rows,observed)
    return rows, observed


def _quote(rows, record, now, observed):
    name = _name(record.get("name"))
    price = _num(record.get("price_high"))
    end = _date(record.get("end_date"))
    if not name or not price or price <= 0 or not end:
        raise ValueError("IPO identity, price or closing date unavailable")
    end_day = datetime.fromisoformat(end).date()
    # The open section displays day/month without a year for current IPOs.
    # Limit inference to an imminent close, including a January rollover.
    if not 0 <= (end_day - observed.date()).days <= 30:
        raise ValueError("IPO closing date outside current open-IPO window")
    segment = str(record.get("type") or "").upper()
    matches = []
    for row in rows:
        if _name(row["name"]) != name or _band_high(row["band"]) != price:
            continue
        if segment not in {"MAINBOARD", "SME"} or row["segment"].upper() != segment:
            continue
        if row["year"] and int(row["year"]) != end_day.year:
            continue
        try:
            closing = datetime.strptime(row["close"] + " " + str(end_day.year), "%d %b %Y").date()
        except ValueError:
            try:
                closing = datetime.strptime(row["close"] + " " + str(end_day.year), "%d %B %Y").date()
            except ValueError:
                continue
        if closing == end_day:
            matches.append(row)
    if not matches:
        raise ValueError("No exact IPO/segment/price/closing-date match")
    values = set()
    for row in matches:
        quote_time = row["quote_time"]
        _fresh(quote_time, now)
        if quote_time > observed:
            raise ValueError("GMP quote newer than source timestamp")
        if row["gmp"] is None:
            values.add((None, quote_time))
            continue
        gmp, pct, quote_price = (_num(row[k]) for k in ("gmp", "pct", "quote_price"))
        if gmp is None or pct is None or quote_price != price or gmp <= -price:
            raise ValueError("Incomplete or invalid GMP quote")
        expected = gmp * 100 / price
        # Source displays rounded percentages (typically one decimal).
        decimals = len(row["pct"].split(".")[-1]) if "." in row["pct"] else 0
        if abs(expected - pct) > 0.5 * 10 ** (-decimals) + 1e-6:
            raise ValueError("GMP percentage mismatch")
        values.add(((gmp, round(expected, 2)), quote_time))
    if len(values) != 1:
        raise ValueError("Conflicting GMP rows")
    return next(iter(values))


def validate_or_fill_gmp(record, previous=None, now_ist=None, max_carry_age_minutes=120):
    """Use the replacement GMP source; keep the original downstream contract.

    Old FinAPI/IPOWatch values and database carry-forward are not reused:
    legacy snapshots do not reliably retain quote-source provenance. A fetch
    failure is explicitly incomplete, so the existing public gate can lock.
    """
    item = dict(record or {})
    for k in ('gmp_value','gmp_gain_pct','gmp_date','gmp_source','gmp_fallback_source','gmp_raw_value','gmp_raw_gain_pct'):
        item[k] = None
    item['gmp_trends'] = []
    validation = {'complete':False,'status':'INCOMPLETE','provider_gmp_missing':True,'attempted_sources':[GMP_URL],'errors':[],'source':GMP_URL,'source_kind':SOURCE_KIND}
    item['gmp_status'] = 'FETCH_INCOMPLETE'
    try:
        now = _now(now_ist)
        rows, observed = _load_page(now)
        quote, observed = _quote(rows, item, now, observed)
        validation.update(observed_at_ist=observed.isoformat(),age_minutes=round((now-observed).total_seconds()/60,1))
        item['gmp_source'] = GMP_URL
        if quote is None or quote[0]==0:
            item['gmp_status'] = 'NOT_AVAILABLE'
            validation.update(complete=True,status="ZERO_UNVERIFIED",note="No premium reported; zero is not a verified trade quote.")
            if quote:
                item['gmp_raw_value'],item['gmp_raw_gain_pct']=quote
        else:
            gmp,pct=quote
            item.update(gmp_value=gmp,gmp_gain_pct=pct,gmp_date=observed.strftime('%d %B'),gmp_fallback_source=SOURCE_KIND,gmp_status='VERIFIED')
            item['gmp_trends']=[{'date':item['gmp_date'],'gmp':f'₹{gmp:g}','gain':f'{pct:.2f}%','source':SOURCE_KIND}]
            validation.update(complete=True,status='FALLBACK',gmp_value=gmp,gmp_gain_pct=pct)
    except Exception as exc:
        validation['errors'].append(f'{type(exc).__name__}: {exc}')
        logger.warning('GMP_SOURCE_INCOMPLETE name=%r error=%s',item.get('name'),exc)
    item['gmp_validation']=validation
    return item

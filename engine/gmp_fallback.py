"""IPO Market GMP source adapter for the original IPO Advisor.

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
GMP_URL = 'https://www.ipomarket.in/gmp'
SOURCE_KIND = 'IPOMARKET_GMP_TABLE'
_CACHE = None
_CACHE_SECONDS = 60
_MAX_QUOTE_AGE_MINUTES = 120


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.text = []
        self.table = self.row = self.cell = None
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.ignored += 1
        if self.ignored:
            return
        if tag == 'table':
            self.table = []
        elif tag == 'tr' and self.table is not None:
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.ignored:
            return
        self.text.append(data)
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self.ignored:
            self.ignored -= 1
            return
        if self.ignored:
            return
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            if self.row:
                self.table.append(self.row)
            self.row = self.cell = None
        elif tag == 'table' and self.table is not None:
            self.tables.append(self.table)
            self.table = self.row = self.cell = None


def _name(s):
    s = re.sub(r'\b(?:limited|ltd|ipo)\b', ' ', str(s or '').lower())
    return re.sub(r'[^a-z0-9]', '', s)


def _head(s):
    return re.sub(r'[^a-z0-9₹%]', '', str(s).lower())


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


def _source_timestamp(text, now):
    # Source table caption: updated 18:32 IST, 17 Dec 2026.
    # Do not manufacture a quote timestamp from the local fetch time.
    times = set()
    for m in re.finditer(r'\bupdated\s+(\d{1,2}:\d{2})\s*IST\s*,?\s*(\d{1,2}\s+[A-Za-z]+\s+\d{4})', text, re.I):
        for fmt in ('%H:%M %d %b %Y', '%H:%M %d %B %Y'):
            try:
                times.add(datetime.strptime(m[1]+' '+m[2], fmt).replace(tzinfo=IST))
                break
            except ValueError:
                pass
    if not times:
        raise ValueError('GMP source timestamp not found')
    # Both segment tables are expected to carry the same update stamp.
    observed = min(times)
    age = (now - observed).total_seconds()/60
    if not 0 <= age <= _MAX_QUOTE_AGE_MINUTES:
        raise ValueError('GMP source timestamp stale or future: '+observed.isoformat())
    return observed


def _parse_page(html, now):
    parser = _TableParser(); parser.feed(html)
    observed = _source_timestamp(' '.join(' '.join(parser.text).split()), now)
    rows = []
    schema_count = 0
    required = ('company', 'priceband', 'gmp₹', 'gmp%', 'estlisting', 'status', 'closedate')
    for table in parser.tables:
        mapping = None
        for row in table:
            headers = [_head(x) for x in row]
            if all(headers.count(k)==1 for k in required):
                mapping = {k:headers.index(k) for k in required}
                schema_count += 1
                continue
            if mapping is not None and len(row)>max(mapping.values()):
                rows.append({k:row[i] for k,i in mapping.items()})
    if not schema_count or not rows:
        raise ValueError('GMP source schema missing or empty')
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
        if url.scheme != 'https' or url.hostname not in {'www.ipomarket.in','ipomarket.in'}:
            raise ValueError('Unexpected GMP redirect')
        body = resp.read(5_000_001)
        if len(body)>5_000_000:
            raise ValueError('Unexpected GMP response size')
        html = body.decode('utf-8',errors='replace')
    rows, observed = _parse_page(html,now)
    _CACHE = (time.monotonic(),rows,observed)
    return rows, observed


def _quote(rows, record):
    name = _name(record.get('name'))
    price = _num(record.get('price_high'))
    end = _date(record.get('end_date'))
    if not name or not price or price <= 0 or not end:
        raise ValueError('IPO identity, price or closing date unavailable')
    matches = [r for r in rows if _name(r['company'])==name and _date(r['closedate'])==end and _band_high(r['priceband'])==price]
    if not matches:
        # No exact match means no validated quote, not proof that GMP is zero.
        raise ValueError('No exact IPO/price/closing-date match')
    values = set()
    for r in matches:
        if r['status'].strip().upper() not in {'OPEN','CLOSED','UPCOMING'}:
            raise ValueError('Unrecognized IPO status')
        gmp,pct,listing = (_num(r[k]) for k in ('gmp₹','gmp%','estlisting'))
        if gmp is None and pct is None and listing is None:
            values.add(None)
            continue
        if gmp is None or pct is None or listing is None or gmp <= -price:
            raise ValueError('Incomplete or invalid GMP row')
        expected = gmp*100/price
        if abs(expected-pct)>.06 or abs(price+gmp-listing)>.51:
            raise ValueError('GMP percentage or estimated price mismatch')
        values.add((gmp,round(expected,2)))
    if len(values)!=1:
        raise ValueError('Conflicting GMP rows')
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
        quote = _quote(rows,item)
        validation.update(observed_at_ist=observed.isoformat(),age_minutes=round((now-observed).total_seconds()/60,1))
        item['gmp_source'] = GMP_URL
        if quote is None or quote[0]==0:
            item['gmp_status'] = 'NOT_AVAILABLE'
            validation.update(complete=True,status='ZERO_UNVERIFIED' if quote else 'VERIFIED_ABSENT')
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

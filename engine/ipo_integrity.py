"""Public demand-mode and minimum-application validation (stdlib only)."""
import json
import math
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit

POLICY = 'demand-only-2026-12-17'


def number(v):
    if isinstance(v, bool) or v is None:
        return None
    s = str(v).strip().replace(',', '').replace('₹', '').replace('−', '-').strip()
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', s):
        return None
    n = float(s)
    return n if math.isfinite(n) else None


def canon(v):
    return re.sub(r'[^a-z0-9]', '', re.sub(r'\b(?:limited|ltd|ipo)\b', '', str(v or '').lower()))


def key(v):
    return re.sub(r'[^a-z0-9]', '', str(v or '').lower())


def gmp_table_quote(rows, name, price):
    """Offline research/audit only. Never infer GMP from a column position."""
    price = number(price)
    if not price or price <= 0:
        return None
    mapping = None
    matches = []
    for row in rows:
        h = [key(x) for x in row]
        names = {'ipo', 'iponame', 'company', 'companyname'}
        premiums = {'gmp', 'gmprs', 'gmpinr', 'greymarketpremium', 'greymarketpremiumrs'}
        prices = {'price', 'issueprice', 'issuepricers', 'issuepriceinr', 'priceband'}
        if any(x in names for x in h):
            ns = [i for i,x in enumerate(h) if x in names]
            gs = [i for i,x in enumerate(h) if x in premiums and '%' not in str(row[i]) and 'percent' not in str(row[i]).lower()]
            ps = [i for i,x in enumerate(h) if x in prices]
            mapping = (ns[0], gs[0], ps[0]) if len(ns)==len(gs)==len(ps)==1 else None
            continue
        if not mapping or len(row) <= max(mapping):
            continue
        ni,gi,pi = mapping
        if canon(row[ni]) != canon(name):
            continue
        rp, gmp = number(row[pi]), number(row[gi])
        if rp is None or abs(rp-price) > .005 or gmp is None or gmp <= -price:
            continue
        matches.append((gmp, round(gmp/price*100,2)))
    unique = set(matches)
    return next(iter(unique)) if len(unique)==1 else None


def suppress_live_gmp(record):
    """No network calls; the public engine deliberately has no GMP input."""
    item = dict(record or {})
    for f in ('gmp_value','gmp_gain_pct','gmp_date','gmp_source','gmp_fallback_source','gmp_raw_value','gmp_raw_gain_pct'):
        item[f] = None
    item['gmp_trends'] = []
    item['gmp_status'] = 'DISABLED_PUBLIC_POLICY'
    item['gmp_validation'] = {'complete': True, 'status': 'DISABLED_PUBLIC_POLICY', 'source': None, 'policy': POLICY}
    return item


def live_demand(record):
    v = record.get('subscription_validation') or {}
    total = number(record.get('total_x'))
    age = number(v.get('age_minutes'))
    if (total is None or total < 0 or not v.get('complete') or age is None or not 0 <= age <= 45 or v.get('status') == 'CARRIED_FORWARD'):
        return 'DATA PENDING'
    if total < 1:
        return 'NOT FULLY SUBSCRIBED'
    if total >= 10:
        return '10x+ TOTAL DEMAND'
    return 'FULLY SUBSCRIBED'


def application_from_lot(segment, price, lot, opening):
    price, lot = number(price), number(lot)
    if not price or price <= 0 or not lot or lot <= 0 or not lot.is_integer():
        return None
    segment = str(segment or '').upper()
    if segment == 'MAINBOARD':
        lots, tier = 1, 'Retail minimum (lot size)'
    elif segment == 'SME':
        try:
            opened = date.fromisoformat(str(opening))
        except ValueError:
            return None
        # Transitional issues can follow either process; require explicit table.
        if date(2025,6,18) <= opened < date(2025,7,12):
            return None
        lots = 2 if opened >= date(2025,7,12) else 1
        tier = 'Individual minimum (two lots)' if lots==2 else 'Retail minimum (historical one lot)'
        if lots==2 and price*lot*lots <= 200000:
            return None
    else:
        return None
    shares = int(lot)*lots
    if segment == 'MAINBOARD' and price*shares > 200000:
        return None
    return {'application_shares':shares,'application_lots':lots,'application_amount':round(price*shares,2),'application_tier':tier}


def snapshot_application(record, paths):
    """Exact identity + segment + listing date + issue price; reject ambiguity."""
    listing = record.get('listing_date')
    price = number(record.get('issue_price'))
    segment = str(record.get('ipo_type') or '').upper()
    if not listing or not price or segment not in {'MAINBOARD','SME'}:
        return None
    symbol = str(record.get('symbol') or '').upper()
    name = canon(record.get('name'))
    for path in paths:
        path = Path(path)
        if not path.is_file():
            continue
        try:
            with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute('SELECT symbol,name,ipo_type,start_date,price_high,raw_json FROM snapshots WHERE listing_date=? AND UPPER(ipo_type)=? ORDER BY fetched_at_utc DESC', (listing,segment)).fetchall()
        except sqlite3.Error:
            continue
        candidates = []
        for row in rows:
            # Exact canonical name OR exact known symbol; conflicting price is rejected.
            if not ((symbol and symbol==str(row['symbol'] or '').upper()) or (name and name==canon(row['name']))):
                continue
            if number(row['price_high']) != price:
                continue
            try:
                raw = json.loads(row['raw_json'])
                lot = re.fullmatch(r'\s*([\d,]+)\s*(?:shares?)?\s*', str(raw.get('lotSize') or ''), re.I)
            except (ValueError, AttributeError, TypeError):
                continue
            if not lot:
                continue
            result = application_from_lot(segment,price,lot.group(1),row['start_date'])
            if result:
                candidates.append(result)
        unique = {json.dumps(x,sort_keys=True) for x in candidates}
        if len(unique)==1:
            result = json.loads(next(iter(unique)))
            result['application_source'] = 'FINAPI_MATCHED_HISTORICAL_SNAPSHOT'
            return result
        if len(unique)>1:
            return None
    return None


class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables=[]; self.table=None; self.row=None; self.cell=None; self.h1=None; self.headings=[]
    def handle_starttag(self,tag,attrs):
        if tag=='table': self.table=[]
        elif tag=='tr' and self.table is not None: self.row=[]
        elif tag in ('td','th') and self.row is not None: self.cell=[]
        elif tag=='h1': self.h1=[]
    def handle_data(self,data):
        if self.cell is not None: self.cell.append(data)
        if self.h1 is not None: self.h1.append(data)
    def handle_endtag(self,tag):
        if tag in ('td','th') and self.cell is not None:
            self.row.append(' '.join(' '.join(self.cell).split())); self.cell=None
        elif tag=='tr' and self.row is not None:
            if self.row: self.table.append(self.row)
            self.row=None; self.cell=None
        elif tag=='table' and self.table is not None:
            self.tables.append(self.table); self.table=None; self.row=None; self.cell=None
        elif tag=='h1' and self.h1 is not None:
            self.headings.append(' '.join(' '.join(self.h1).split())); self.h1=None


def application_from_detail(html, record):
    """Only explicit public minimum row, identity, listing date and price band."""
    parser=Tables(); parser.feed(html)
    expected=canon(record.get('name'))
    titles=[canon(re.sub(r'\bIPO\s+(?:Details|Date.*)$','',x,flags=re.I)) for x in parser.headings]
    if not expected or expected not in titles:
        return None
    price=number(record.get('issue_price'))
    listing=str(record.get('listing_date') or '')
    date_match=price_match=False
    for table in parser.tables:
        for row in table:
            if len(row)<2: continue
            if key(row[0])=='listingdate':
                for fmt in ('%d %b %Y','%d %B %Y','%Y-%m-%d'):
                    try: date_match |= datetime.strptime(row[1],fmt).date().isoformat()==listing
                    except ValueError: pass
            if key(row[0]) in {'priceband','issueprice','ipoprice'}:
                ns=re.findall(r'\d[\d,]*(?:\.\d+)?',row[1]); price_match |= bool(ns and number(ns[-1])==price)
    if not price or not (date_match and price_match): return None
    found=[]
    for table in parser.tables:
        header=None
        for row in table:
            h=[key(x) for x in row]
            if all(x in h for x in ('lots','shares','amount')):
                labels=[i for i,x in enumerate(h) if x in {'application','who','applicant','category','investorcategory'}]
                header=(labels[0],h.index('lots'),h.index('shares'),h.index('amount')) if len(labels)==1 else None
                continue
            if not header or len(row)<=max(header): continue
            li,lo,si,ai=header; label=key(row[li]); lots,shares,amount=map(number,(row[lo],row[si],row[ai]))
            if 'min' not in label or not ('retail' in label or 'individual' in label) or 'hni' in label or 'nii' in label: continue
            if not lots or not shares or not amount or lots<=0 or shares<=0 or not lots.is_integer() or not shares.is_integer() or shares%lots or abs(amount-shares*price)>1: continue
            found.append({'application_shares':int(shares),'application_lots':int(lots),'application_amount':round(shares*price,2),'application_tier':row[li],'application_source':'IPOWATCH_EXPLICIT_APPLICATION_TABLE'})
    unique={json.dumps(x,sort_keys=True) for x in found}
    return json.loads(next(iter(unique))) if len(unique)==1 else None


def detail_candidate(record):
    # Candidate URL only, not trusted identity. Verify page content before using.
    slug=re.sub(r'[^a-z0-9]+','-',str(record.get('name') or '').lower()).strip('-')
    return 'https://ipowatch.in/'+slug+'-ipo-details/' if slug else None


def public_export(value):
    """Remove model/GMP fields from exported public JSON, not database history."""
    if isinstance(value, list):
        return [public_export(x) for x in value]
    if not isinstance(value, dict):
        return value
    drop = {'recommendation','predictions','features','evidence','training','reason','reasons','raw','model_action','model_confidence','primary_prediction_pct','ranking_score','signal_conflict','subscription_prediction_pct','predicted_gain_pct','outcome_vs_call','public_signal','research_confidence','action_priority','model_policy_version','policy_version','confidence','disclaimer'}
    cleaned = {}
    for k,v in value.items():
        token = k.lower()
        if 'gmp' in token or 'greymarketpremium' in token or token.startswith(('v1_','v2_','shadow_')) or token in drop:
            continue
        cleaned[k]=public_export(v)
    return cleaned

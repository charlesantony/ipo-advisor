/* Additive presentation override. Public feed and model policy unchanged. */
(() => {
  const segment = n => String(n.type || n.ipo_type || '').toUpperCase();
  const sourceLabel = n => {
    const v = n.subscription_validation || {};
    const s = String(v.source_kind || v.source || n.subscription_source || '').toUpperCase();
    if (s.includes('GROWW')) return 'Groww';
    if (s.includes('NSE')) return 'NSE';
    if (s.includes('BSE')) return 'BSE';
    if (s.includes('FINAPI') || s === 'PROVIDER') return 'FinAPI';
    if (s.includes('LOCAL') || s.includes('CARRIED')) return 'Last known';
    return s ? 'Other source' : 'Source unavailable';
  };
  const isClosed = n => { const d = String(n.end_date || ''); return !!d && (d < istDateKey() || (d === istDateKey() && istClockMinutes() >= (segment(n) === 'SME' ? 960 : 1020))); };
  const isUpcoming = n => String(n.start_date || '') > istDateKey();
  const isOpen = n => String(n.status || '').toUpperCase() === 'LIVE' && !!n.end_date && !isClosed(n) && !isUpcoming(n);
  const metric = (label, val, note='') => `<div class="metric compact-metric"><small>${esc(label)}</small><strong>${esc(val)}</strong>${note ? `<div class="muted compact-small">${esc(note)}</div>` : ''}</div>`;
  const x = v => { const n = integrityNumber(v); return n === null || n < 0 ? '—' : fmt(n,'x'); };
  const application = n => integrityApplication({...n, type:segment(n)});
  const status = n => isClosed(n) ? 'Bidding closed' : isUpcoming(n) ? 'Upcoming' : !isOpen(n) ? 'Status pending' : 'Bidding open';
  function card(n) {
    const a = application(n), v = n.subscription_validation || {};
    const when = v.observed_at_ist || n.subscription_observed_at_ist;
    const freshness = integrityDemand(n) === 'DATA PENDING / STALE' ? ' · stale / incomplete' : '';
    const price = n.price_low != null && n.price_high != null && Number(n.price_low) !== Number(n.price_high) ? `${money(n.price_low)}–${money(n.price_high)}` : money(n.price_high);
    return `<article class="card compact-ipo"><div class="card-head"><div class="card-title"><h3>${esc(n.name || n.symbol || 'IPO')}</h3><div class="muted compact-small">${esc(segment(n))} · Closes ${esc(shortListedDate(n.end_date) || 'unknown')}</div></div><span class="action watch">${esc(status(n))}</span></div>
      <div class="metric-grid">${metric('Minimum application',a?money(a.amount):'Pending',a?`${a.shares} shares · ${a.lots} ${a.lots===1?'lot':'lots'} · calculated`:'')}${metric('Total subscription',x(n.total_x))}${metric('QIB subscription',x(n.qib_x))}${metric('Price band',price)}</div>
      <details class="compact-detail"><summary>More details</summary><div class="compact-detail-grid"><span>NII <strong>${esc(x(n.nii_x))}</strong></span><span>${segment(n)==='SME'?'Individual / retail feed':'Retail'} <strong>${esc(x(n.retail_x))}</strong></span><span>Listing <strong>${esc(shortListedDate(n.listing_date)||'Pending')}</strong></span><span>GMP <strong>Not published</strong></span></div></details>
      <div class="compact-source muted">${esc(sourceLabel(n))}${when ? ` · ${esc(formatIstTimestamp(when))}` : ' · time unavailable'}${esc(freshness)}</div></article>`;
  }
  const sorted = rows => [...rows].sort((a,b)=>String(a.end_date||'9999').localeCompare(String(b.end_date||'9999'))||String(a.name||'').localeCompare(String(b.name||'')));
  renderLive = function(data) {
    $('liveUpdated').textContent = liveFreshnessText(data);
    const rows = sorted(v0532Filter(data?.records||[]));
    const open = rows.filter(isOpen), closed = rows.filter(isClosed), other=rows.filter(n=>!isOpen(n)&&!isClosed(n));
    const group = (name, list, collapse=false) => !list.length ? '' : collapse ? `<details class="compact-group"><summary>${esc(name)} (${list.length})</summary><div class="cards compact-inner">${list.map(card).join('')}</div></details>` : `<section class="compact-group"><h3>${esc(name)} (${list.length})</h3><div class="cards compact-inner">${list.map(card).join('')}</div></section>`;
    $('liveCards').classList.add('compact-groups');
    $('liveCards').innerHTML = `<p class="muted compact-disclaimer">Demand is not a listing-return forecast. GMP and model calls are not published during data and regulatory review.</p>` + group('Open for bidding',open) + (!open.length?'<p class="muted">No open IPOs in this filter.</p>':'') + group('Upcoming / status pending',other) + group('Recently closed',closed,true);
  };
  renderHealth = function(h,p,live) {
    const rows = v0532Filter(live?.records||[]), open=rows.filter(isOpen);
    const fresh = open.filter(n=>integrityDemand(n)!=='DATA PENDING / STALE').length;
    $('stats').innerHTML = `<div class="stat"><small>Open IPOs</small><strong>${open.length}</strong></div><div class="stat"><small>Recent demand observations (open)</small><strong>${fresh}/${open.length}</strong></div><div class="stat"><small>IPOs tracked</small><strong>${esc(fmt(h?.year_tracker_rows))}</strong></div>`;
    $('generatedAt').textContent = live?.fetched_at_ist ? `Last updated: ${formatIstTimestamp(live.fetched_at_ist)}` : 'Waiting for data…';
  };
  v0532aApplicationHtml = function(row) {
    if (!(integrityNumber(row.application_shares)>0)) return '<span class="muted">Pending verification</span>';
    const s=String(row.application_source||'').toUpperCase();
    const label=s.includes('FINAPI')?'Historical snapshot':s.includes('IPOWATCH')?'IPO Watch':s.includes('IPOMARKETS')?'IPO Markets':s?'Other source':'';
    return `${esc(fmt(row.application_shares))} shares${hasObservedValue(row.application_amount)?`<div class="muted">${esc(money(row.application_amount))}</div>`:''}${label?`<div class="muted compact-small">${esc(label)}</div>`:''}`;
  };
})();

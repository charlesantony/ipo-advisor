/*
 * IPO Advisor tracker/live consistency layer.
 *
 * Loaded after app.js. It deliberately overrides only presentation functions:
 * - tracker lifecycle status is derived from actual dates in IST
 * - active tracker rows use the latest live market data
 * - after 2:30 PM, live.json already retains the canonical decision, so the
 *   tracker continues to display that captured signal while market data updates
 * - Mainboard public guidance uses 4:30 PM IST as the recommended apply-by time
 * - SME retains the 4:00 PM IST bidding-close guidance
 */

function trackerCanon(value) {
  return String(value || "")
    .toLowerCase()
    .replace(/\(india\)/g, " ")
    .replace(/\b(limited|ltd)\b/g, " ")
    .replace(/[^a-z0-9]+/g, "");
}

function shortIstDate(dateKey) {
  if (!dateKey) return "";
  const d = new Date(`${dateKey}T00:00:00+05:30`);
  if (Number.isNaN(d.getTime())) return String(dateKey);
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
  }).format(d);
}

function isPubliclyLiveRecord(n) {
  const endDate = String(n?.end_date || "");
  return !endDate || endDate >= istDateKey();
}

const effectiveLiveSignalBeforeV059 = effectiveLiveSignal;
effectiveLiveSignal = function(n) {
  const signal = effectiveLiveSignalBeforeV059(n);
  if (signal.locked) return signal;

  const p = n?.recommendation?.predictions || {};
  const validation = n?.gmp_validation || {};
  if (
    !hasObservedValue(p.gmp_input_pct) &&
    validation.complete !== true
  ) {
    return {locked:true, action:"LOCKED"};
  }
  return signal;
};

function trackerLiveMap(live) {
  const map = new Map();
  for (const n of (live?.records || [])) {
    if (!isPubliclyLiveRecord(n)) continue;
    const key = trackerCanon(n.name || n.symbol);
    if (key) map.set(key, n);
  }
  return map;
}

function trackerLiveRecord(row, liveMap) {
  return liveMap.get(trackerCanon(row.name)) || null;
}

function trackerLifecycleStatus(row, liveRecord=null) {
  const today = istDateKey();
  const nowMinutes = istClockMinutes();

  const segment = String(
    liveRecord?.type || row.ipo_type || ""
  ).trim().toUpperCase();

  const openDate = String(
    liveRecord?.start_date || row.issue_open || ""
  );
  const closeDate = String(
    liveRecord?.end_date || row.issue_close || ""
  );

  const provider = String(row.provider_status || "").toLowerCase();
  const listed = hasObservedValue(row.actual_listing_gain_pct) ||
    provider.includes("listed");

  if (listed) {
    if (!hasObservedValue(row.actual_listing_gain_pct)) {
      return "Listed · Result pending";
    }
    const gain = Number(row.actual_listing_gain_pct);
    return Number.isFinite(gain)
      ? `Listed · ${gain >= 0 ? "+" : ""}${fmt(gain,"%")}`
      : "Listed";
  }

  if (openDate && today < openDate) {
    return `Upcoming · Opens ${shortIstDate(openDate)}`;
  }

  if (closeDate && today > closeDate) {
    return `Bidding closed · Closed ${shortIstDate(closeDate)}`;
  }

  if (openDate && closeDate && today >= openDate && today < closeDate) {
    return `Open · Closes ${shortIstDate(closeDate)}`;
  }

  if (closeDate && today === closeDate) {
    if (segment === "SME") {
      if (nowMinutes >= 16 * 60) {
        return `Bidding closed · ${shortIstDate(closeDate)}`;
      }
      return "Closing today · Bidding closes 4:00 PM IST";
    }

    // Mainboard: 4:30 PM is intentionally guidance for users, not a claim
    // that the exchange's universal bidding session ends at 4:30 PM.
    if (nowMinutes >= 16 * 60 + 30) {
      return `Apply-by time passed · ${shortIstDate(closeDate)}`;
    }
    return "Closing today · Apply by 4:30 PM IST";
  }

  // Avoid stale relative provider text such as "opens in 4d" or
  // "closes tomorrow" when exact dates are unavailable.
  if (provider.includes("open")) return "Upcoming";
  if (provider.includes("close")) return "Open";
  if (provider.includes("allot")) return "Bidding closed";
  return "—";
}

function trackerDisplayState(row, liveRecord=null) {
  if (liveRecord) {
    const rec = liveRecord.recommendation || {};
    const preds = rec.predictions || {};
    const signal = effectiveLiveSignal(liveRecord);
    return {
      signal,
      pred: signal.locked ? null : rec.primary_prediction_pct,
      gmp: preds.gmp_input_pct,
      gmpQuality:
        liveRecord.gmp_validation?.status ||
        liveRecord.gmp_status ||
        "",
      total: preds.total_subscription_x,
      confidence: signal.locked ? null : rec.research_confidence,
      source: "LIVE",
    };
  }

  const signal = effectiveTrackerSignal(row);
  return {
    signal,
    pred: signal.locked ? null : row.primary_prediction_pct,
    gmp: row.gmp_used_pct,
    gmpQuality: row.gmp_quality || "",
    total: row.total_x,
    confidence: signal.locked ? null : row.model_confidence,
    source: row.decision_source || "TRACKER",
  };
}

/*
 * Override the live-card timing text.
 * The canonical signal remains 2:30 PM IST for both market segments.
 */
finalityText = function(n, r) {
  if (r.action === "LOCKED" || r.public_signal?.locked) {
    return "Relevant data not available.";
  }

  const endDate = String(n.end_date || "");
  const today = istDateKey();
  const label = String(r.finality?.label || "");
  const canonical = Boolean(r.finality?.canonical) ||
    label.includes("CANONICAL_1430");
  const nowMinutes = istClockMinutes();

  if (!endDate) return "Closing date unavailable";

  if (endDate < today) {
    return canonical
      ? "Bidding closed · final 2:30 PM research signal retained"
      : "Bidding closed";
  }

  if (endDate > today) {
    return "Early signal · final research signal on closing day at 2:30 PM IST";
  }

  const segment = String(n.type || "").toUpperCase();

  if (segment === "SME") {
    if (nowMinutes >= 16 * 60) {
      return canonical
        ? "Bidding closed · final 2:30 PM research signal retained"
        : "Bidding closed · latest decision update pending";
    }
    if (nowMinutes >= 14 * 60 + 30) {
      return canonical
        ? "Final signal captured at 2:30 PM IST · bidding closes at 4:00 PM IST"
        : "2:30 PM decision update pending · bidding closes at 4:00 PM IST";
    }
    return "Closing today · final signal at 2:30 PM IST · bidding closes at 4:00 PM IST";
  }

  if (nowMinutes >= 16 * 60 + 30) {
    return canonical
      ? "Recommended apply-by time passed · final 2:30 PM research signal retained"
      : "Recommended apply-by time passed · latest decision update pending";
  }
  if (nowMinutes >= 14 * 60 + 30) {
    return canonical
      ? "Final signal captured at 2:30 PM IST · recommended apply by 4:30 PM IST"
      : "2:30 PM decision update pending · recommended apply by 4:30 PM IST";
  }
  return "Closing today · final signal at 2:30 PM IST · recommended apply by 4:30 PM IST";
};

/*
 * Override Tracker rendering:
 * - current live record wins for market inputs and public signal
 * - exact issue dates win for lifecycle/status wording
 * - once the 2:30 canonical signal exists, live.json already carries it, so
 *   later market updates do not overwrite the recorded research decision
 */
renderTracker = function(t) {
  const liveMap = trackerLiveMap(dashboardState.live);

  $("trackerBody").innerHTML = (t.rows || []).map(row => {
    const liveRecord = trackerLiveRecord(row, liveMap);
    const d = trackerDisplayState(row, liveRecord);
    const signal = d.signal;
    const publicAction = signal.action;
    const publicOutcome = signal.locked ? null : row.outcome_vs_call;
    const status = trackerLifecycleStatus(row, liveRecord);

    return `
    <tr>
      <td><strong>${esc(row.name)}</strong></td>
      <td>${esc(row.ipo_type)}</td>
      <td>${esc(status)}</td>
      <td>
        <span
          class="action table-action ${actionClass(publicAction)}"
          title="${signal.locked ? "Relevant data not available" : ""}"
        >
          ${esc(publicActionLabel(publicAction))}
        </span>
      </td>
      <td>${fmt(d.pred,"%")}</td>
      <td>${esc(gmpDisplayText(d.gmp, d.gmpQuality))}</td>
      <td>${fmt(d.total,"x")}</td>
      <td class="${trend(row.actual_listing_gain_pct)}">
        ${fmt(row.actual_listing_gain_pct,"%")}
      </td>
      <td>${esc(publicOutcome || "—")}</td>
    </tr>`;
  }).join("") ||
    `<tr><td colspan="9">No tracker rows yet.</td></tr>`;
};

/*
 * Ensure a newly deployed live.json refresh also updates the Tracker tab,
 * even when year_tracker.json itself has not been regenerated yet.
 */
rerenderLiveView = function() {
  const publicLive = {
    ...dashboardState.live,
    records: (dashboardState.live?.records || [])
      .filter(isPubliclyLiveRecord),
  };
  renderHealth(
    dashboardState.health,
    dashboardState.prospective,
    publicLive
  );
  renderLive(publicLive);
  renderTracker(dashboardState.tracker);
  renderListed(dashboardState.listed);
};

/* -------------------------------------------------------------------------
 * v0.5.22: show Live-only IPOs in IPO Tracker immediately.
 * The annual tracker feed can lag the Live API. These rows are presentation
 * overlays only; persisted/history rows remain unchanged.
 * ---------------------------------------------------------------------- */

function v0522TrackerSyntheticRow(n) {
  const rec = n?.recommendation || {};
  const preds = rec.predictions || {};
  return {
    tracker_key:
      `LIVE|${String(n.type || "").toUpperCase()}|` +
      trackerCanon(n.name || n.symbol),
    year: Number(String(n.start_date || "").slice(0, 4)) || 2026,
    ipo_type: String(n.type || "").toUpperCase(),
    name: n.name || n.symbol || "IPO",
    provider_status: n.status || "LIVE",
    issue_open: n.start_date || null,
    issue_close: n.end_date || null,
    issue_price: n.price_high ?? n.price_low ?? null,
    total_x: preds.total_subscription_x ?? n.total_x ?? null,
    gmp_used_pct: preds.gmp_input_pct ?? n.gmp_gain_pct ?? null,
    gmp_quality:
      n.gmp_validation?.status ||
      n.gmp_status ||
      "",
    decision_source: "LIVE_CURRENT",
    model_action: rec.action || "NOT READY",
    model_confidence: rec.research_confidence || null,
    primary_prediction_pct: rec.primary_prediction_pct ?? null,
    gmp_prediction_pct: preds.gmp_prediction_pct ?? null,
    subscription_prediction_pct:
      preds.subscription_prediction_pct ?? null,
    signal_conflict: rec.signal_conflict ? 1 : 0,
    listing_price: null,
    actual_listing_gain_pct: null,
    outcome_vs_call: null,
    public_signal: rec.public_signal || null,
  };
}


function v0525TrackerProspectiveRow(sample) {
  return {
    tracker_key: `PROSPECTIVE|${String(sample.ipo_type || "").toUpperCase()}|${trackerCanon(sample.name)}`,
    year: Number(String(sample.closing_date || "").slice(0, 4)) || 2026,
    ipo_type: String(sample.ipo_type || "").toUpperCase(),
    name: sample.name || "IPO",
    provider_status: sample.tracker_status || "Bidding closed",
    issue_open: null,
    issue_close: sample.closing_date || null,
    issue_price: null,
    total_x: sample.total_subscription_x ?? null,
    gmp_used_pct: sample.gmp_input_pct ?? null,
    gmp_quality: sample.gmp_input_pct == null ? "NOT_AVAILABLE" : "CHECKPOINT_CAPTURED",
    decision_source: "CAPTURED_1430_IST",
    model_policy_version: sample.model_policy_version || null,
    model_action: sample.v1_action || "NOT READY",
    model_confidence: sample.v1_confidence || null,
    primary_prediction_pct: sample.v1_primary_prediction_pct ?? null,
    gmp_prediction_pct: sample.gmp_prediction_pct ?? null,
    subscription_prediction_pct: sample.subscription_prediction_pct ?? null,
    signal_conflict: 0,
    listing_price: null,
    actual_listing_gain_pct: sample.actual_listing_gain_pct ?? null,
    outcome_vs_call: sample.v1_outcome || null,
    public_signal: {
      locked: !["STRONG SUBSCRIBE","SUBSCRIBE","BORDERLINE","AVOID"].includes(String(sample.v1_action || "").toUpperCase()),
      action: String(sample.v1_action || "LOCKED").toUpperCase(),
    },
  };
}

function v0531TrackerWords(value) {
  return String(value || "")
    .toLowerCase()
    .replace(/&/g, " and ")
    .replace(/\(india\)/g, " ")
    .replace(/\b(limited|ltd|private|pvt|india|the|and|of)\b/g, " ")
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

function v0531TrackerNamesAlias(left, right) {
  const a = v0531TrackerWords(left);
  const b = v0531TrackerWords(right);
  if (!a.length || !b.length) return false;

  const ka = a.join("");
  const kb = b.join("");
  if (ka === kb) return true;

  if (a.length > 1 && a[0].length <= 2 && a.slice(1).join("") === kb) {
    return true;
  }
  if (b.length > 1 && b[0].length <= 2 && b.slice(1).join("") === ka) {
    return true;
  }

  const acronymA = a.map(word => word[0]).join("");
  const acronymB = b.map(word => word[0]).join("");
  if (a.length === 1 && a[0].length >= 2 && a[0].length <= 8 &&
      b.length >= 2 && a[0] === acronymB) {
    return true;
  }
  if (b.length === 1 && b[0].length >= 2 && b[0].length <= 8 &&
      a.length >= 2 && b[0] === acronymA) {
    return true;
  }

  const shorter = ka.length <= kb.length ? ka : kb;
  const longer = ka.length > kb.length ? ka : kb;

  // Handles source aliases such as Zetwerk vs Zetwerk Manufacturing Business.
  return shorter.length >= 5 && longer.startsWith(shorter);
}

function v0531SameTrackerIpo(left, right) {
  if (
    String(left?.ipo_type || "").toUpperCase() !==
    String(right?.ipo_type || "").toUpperCase()
  ) {
    return false;
  }

  const leftClose = String(left?.issue_close || "");
  const rightClose = String(right?.issue_close || "");
  if (leftClose && rightClose && leftClose !== rightClose) {
    return false;
  }

  return v0531TrackerNamesAlias(left?.name, right?.name);
}

function v0531TrackerRowScore(row) {
  const key = String(row?.tracker_key || "");
  let score = 0;
  if (!key.startsWith("HANDOFF|")) score += 100;
  if (!key.startsWith("PROSPECTIVE|")) score += 30;
  if (!key.startsWith("LIVE|")) score += 10;
  if (row?.detail_url) score += 10;
  if (row?.actual_listing_gain_pct != null) score += 5;
  return score;
}

function v0531DedupeTrackerRows(rows) {
  const out = [];

  for (const row of (rows || [])) {
    const idx = out.findIndex(existing =>
      v0531SameTrackerIpo(existing, row)
    );

    if (idx < 0) {
      out.push(row);
      continue;
    }

    if (v0531TrackerRowScore(row) > v0531TrackerRowScore(out[idx])) {
      out[idx] = row;
    }
  }
  return out;
}

function v0531TrackerSort(rows) {
  const today = istDateKey();

  function stage(row) {
    const close = String(row?.issue_close || "");
    const open = String(row?.issue_open || "");

    // User-facing Tracker starts with completed bidding cycles, newest first.
    if (close && close < today) return 0;
    if (close && close === today) return 1;
    if (open && open <= today && (!close || close >= today)) return 1;
    if (open && open > today) return 2;
    return 3;
  }

  return [...rows].sort((a, b) => {
    const sa = stage(a);
    const sb = stage(b);
    if (sa !== sb) return sa - sb;

    if (sa === 0 || sa === 1) {
      const closeCmp = String(b.issue_close || "")
        .localeCompare(String(a.issue_close || ""));
      if (closeCmp) return closeCmp;
    }

    if (sa === 2) {
      const openCmp = String(a.issue_open || "")
        .localeCompare(String(b.issue_open || ""));
      if (openCmp) return openCmp;
    }

    return String(a.name || "").localeCompare(String(b.name || ""));
  });
}

function v0522TrackerMergedRows(t, live, prospective=dashboardState.prospective) {
  const base = v0531DedupeTrackerRows([...(t?.rows || [])]);
  const rows = [...base];

  for (const n of (live?.records || [])) {
    if (!isPubliclyLiveRecord(n)) continue;
    const candidate = v0522TrackerSyntheticRow(n);
    if (rows.some(row => v0531SameTrackerIpo(row, candidate))) continue;
    rows.push(candidate);
  }

  for (const sample of (prospective?.samples || [])) {
    const candidate = v0525TrackerProspectiveRow(sample);
    if (rows.some(row => v0531SameTrackerIpo(row, candidate))) continue;
    rows.push(candidate);
  }

  return v0531TrackerSort(
    v0531DedupeTrackerRows(rows)
  );
}


renderTracker = function(t) {
  const liveMap = trackerLiveMap(dashboardState.live);
  const rows = v0522TrackerMergedRows(
    t,
    dashboardState.live
  );

  $("trackerBody").innerHTML = rows.map(row => {
    const liveRecord = trackerLiveRecord(row, liveMap);
    const d = trackerDisplayState(row, liveRecord);
    const signal = d.signal;
    const publicAction = signal.action;
    const publicOutcome = signal.locked ? null : row.outcome_vs_call;
    const status = trackerLifecycleStatus(row, liveRecord);

    return `
    <tr>
      <td><strong>${esc(row.name)}</strong></td>
      <td>${esc(row.ipo_type)}</td>
      <td>${esc(status)}</td>
      <td>
        <span
          class="action table-action ${actionClass(publicAction)}"
          title="${signal.locked ? "Relevant data not available" : ""}"
        >
          ${esc(publicActionLabel(publicAction))}
        </span>
      </td>
      <td>${fmt(d.pred,"%")}</td>
      <td>${esc(gmpDisplayText(d.gmp, d.gmpQuality))}</td>
      <td>${fmt(d.total,"x")}</td>
      <td class="${trend(row.actual_listing_gain_pct)}">
        ${fmt(row.actual_listing_gain_pct,"%")}
      </td>
      <td>${esc(publicOutcome || "—")}</td>
    </tr>`;
  }).join("") ||
    `<tr><td colspan="9">No tracker rows yet.</td></tr>`;
};


rerenderLiveView = function() {
  const publicLive = {
    ...dashboardState.live,
    records: (dashboardState.live?.records || [])
      .filter(isPubliclyLiveRecord),
  };
  const mergedTrackerRows = v0522TrackerMergedRows(
    dashboardState.tracker,
    publicLive
  );

  renderHealth(
    {
      ...dashboardState.health,
      year_tracker_rows: mergedTrackerRows.length,
    },
    dashboardState.prospective,
    publicLive
  );
  renderLive(publicLive);
  renderTracker(dashboardState.tracker);
  renderListed(dashboardState.listed);
};

/* -------------------------------------------------------------------------
 * v0.5.32a global All / Mainboard / SME filter + Listed application gains.
 * ---------------------------------------------------------------------- */
let dashboardSegmentFilter = "ALL";

function v0532Segment(value) {
  const segment = String(value || "").trim().toUpperCase();
  if (segment === "MAINLINE" || segment === "MAINBOARD") return "MAINBOARD";
  if (segment === "SME") return "SME";
  return segment;
}

function v0532SegmentMatches(record) {
  if (dashboardSegmentFilter === "ALL") return true;
  return v0532Segment(record?.ipo_type || record?.type) ===
    dashboardSegmentFilter;
}

function v0532Filter(records) {
  return (records || []).filter(v0532SegmentMatches);
}

function v0532SignedMoney(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  const abs = Math.abs(n).toLocaleString("en-IN", {
    minimumFractionDigits: Number.isInteger(n) ? 0 : 2,
    maximumFractionDigits: 2,
  });
  if (n > 0) return `+₹${abs}`;
  if (n < 0) return `-₹${abs}`;
  return "₹0";
}

const v0532MergedRowsBeforeFilter = v0522TrackerMergedRows;
v0522TrackerMergedRows = function(t, live, prospective=dashboardState.prospective) {
  return v0532Filter(
    v0532MergedRowsBeforeFilter(t, live, prospective)
  );
};

const v0532RenderLiveBase = renderLive;
renderLive = function(data) {
  return v0532RenderLiveBase({
    ...data,
    records: v0532Filter(data?.records || []),
  });
};

const v0532RenderHealthBase = renderHealth;
renderHealth = function(h, p, live) {
  return v0532RenderHealthBase(
    h,
    p,
    {
      ...live,
      records: v0532Filter(live?.records || []),
    }
  );
};

const v0532RenderProspectiveBase = renderProspective;
renderProspective = function(p) {
  return v0532RenderProspectiveBase({
    ...p,
    samples: v0532Filter(p?.samples || []),
  });
};

function v0532aApplicationHtml(row) {
  if (!hasObservedValue(row.application_shares)) return "—";

  const shares = `${fmt(row.application_shares)} shares`;
  const amount = hasObservedValue(row.application_amount)
    ? `<div class="muted application-amount">${esc(money(row.application_amount))} application</div>`
    : "";

  return `${esc(shares)}${amount}`;
}

renderListed = function(data) {
  const records = v0532Filter(data?.records || []);
  const asOf = data?.current_prices_as_of_ist || data?.generated_at_ist;
  const availablePrices = records.filter(
    row => hasObservedValue(row.current_price)
  ).length;

  $("listedUpdated").textContent = asOf
    ? `Latest price snapshot: ${formatIstTimestamp(asOf)} · ` +
      `${fmt(availablePrices)} of ${fmt(records.length)} prices available`
    : "Waiting for listed-market data…";

  $("listedBody").innerHTML = records.map(row => `
    <tr>
      <td>
        <strong>${esc(row.name || "IPO")}</strong>
        <div class="muted listed-symbol">
          ${esc(listedIdentifier(row))}
          ${row.market ? ` · ${esc(row.market)}` : ""}
        </div>
      </td>
      <td>${esc(row.ipo_type || "—")}</td>
      <td class="price-cell application-cell">
        ${v0532aApplicationHtml(row)}
      </td>
      <td class="price-cell">${esc(money(row.issue_price))}</td>
      <td class="price-cell">
        ${priceWithReturn(row.listing_price, row.listing_return_pct)}
      </td>
      <td class="price-cell ${trend(row.listing_gain_loss)}">
        ${esc(v0532SignedMoney(row.listing_gain_loss))}
      </td>
      <td class="price-cell">
        ${priceWithReturn(row.current_price, row.current_return_pct)}
      </td>
      <td class="price-cell ${trend(row.current_gain_loss)}">
        ${esc(v0532SignedMoney(row.current_gain_loss))}
      </td>
    </tr>
  `).join("") || `
    <tr>
      <td colspan="8">No listed IPO records are available for this filter.</td>
    </tr>`;
};

function setupV0532SegmentFilter() {
  const buttons = document.querySelectorAll(
    "#ipoTypeFilter .segment-filter-button"
  );
  buttons.forEach(button => {
    button.addEventListener("click", () => {
      dashboardSegmentFilter = String(
        button.dataset.segment || "ALL"
      ).toUpperCase();

      buttons.forEach(item => {
        const active = item === button;
        item.classList.toggle("active", active);
        item.setAttribute("aria-pressed", active ? "true" : "false");
      });

      rerenderLiveView();
      renderProspective(dashboardState.prospective);
    });
  });
}

setupV0532SegmentFilter();


/* IPO Advisor data integrity: demand facts, no GMP or model advice. */
function integrityNumber(v) {
  if (v === null || v === undefined || v === "") return null;
  const x = Number(v); return Number.isFinite(x) ? x : null;
}
function integrityDemand(n) {
  const v = n.subscription_validation || {};
  const total = integrityNumber(n.total_x);
  const observedAge = v.observed_at_ist ? ageMinutes(v.observed_at_ist) : null;
  const age = observedAge === null ? integrityNumber(v.age_minutes) : observedAge;
  if (!v.complete || total === null || total < 0 || age === null || age > 45 || age < 0 || v.status === "CARRIED_FORWARD") return "DATA PENDING / STALE";
  if (total < 1) return "NOT FULLY SUBSCRIBED";
  return total >= 10 ? "10x+ TOTAL DEMAND" : "FULLY SUBSCRIBED";
}
function integrityApplication(n) {
  const lot = integrityNumber(n.lot_size), price = integrityNumber(n.price_high);
  if (!lot || !price || lot < 1 || !Number.isInteger(lot) || price < 0) return null;
  const segment = String(n.type || "").toUpperCase();
  let lots;
  if (segment === "MAINBOARD") lots = 1;
  else if (segment === "SME" && String(n.start_date || "") >= "2025-07-12") lots = 2;
  else return null;
  const amount = lots * lot * price;
  if ((segment === "SME" && amount <= 200000) || (segment === "MAINBOARD" && amount > 200000)) return null;
  return { shares: lots * lot, amount, lots };
}
function integrityMetric(label, value, note="") {
  return `<div class="metric"><small>${esc(label)}</small><strong>${esc(value)}</strong>${note ? `<div class="muted">${esc(note)}</div>` : ""}</div>`;
}
renderLive = function(data) {
  $("liveUpdated").textContent = liveFreshnessText(data);
  const records = v0532Filter(data?.records || []).slice().sort((a,b) => String(a.end_date || "9999").localeCompare(String(b.end_date || "9999")) || String(a.name || "").localeCompare(String(b.name || "")));
  $("liveCards").innerHTML = records.map(n => {
    const a = integrityApplication(n), sub = n.subscription_validation || {};
    const status = integrityDemand(n);
    const closeDate = String(n.end_date || "");
    const closed = closeDate && (closeDate < istDateKey() || (closeDate === istDateKey() && istClockMinutes() >= (n.type === "SME" ? 960 : 1020)));
    const source = sub.source_kind || sub.source || n.subscription_source || "Source not supplied";
    return `<article class="card"><div class="card-head"><div class="card-title"><h3>${esc(n.name || n.symbol || "IPO")}</h3><div class="muted">${esc(n.type || "")} · Closes ${esc(shortListedDate(n.end_date) || "Unknown")}</div></div><span class="action watch">${esc(closed ? "BIDDING CLOSED" : status)}</span></div>
    <div class="metric-grid">
    ${integrityMetric("Price band", n.price_low != null && n.price_high != null ? money(n.price_low) + " – " + money(n.price_high) : money(n.price_high))}
    ${integrityMetric("Minimum application", a ? money(a.amount) : "Pending verification", a ? `${a.shares} shares · ${a.lots} lot(s) · calculated` : "")}
    ${integrityMetric("Total demand", fmt(n.total_x,"x"), source)}
    ${integrityMetric("QIB demand", fmt(n.qib_x,"x"))}
    ${integrityMetric("NII demand", fmt(n.nii_x,"x"))}
    ${integrityMetric(n.type === "SME" ? "Individual / retail feed" : "Retail demand", fmt(n.retail_x,"x"))}
    ${integrityMetric("Listing date", shortListedDate(n.listing_date) || "Pending")}
    ${integrityMetric("Subscription observed", sub.observed_at_ist ? formatIstTimestamp(sub.observed_at_ist) : "Unknown")}
    </div><div class="card-note">Demand is not a listing-return forecast. Verify lot size, deadline and prospectus with the exchange or your broker.</div></article>`;
  }).join("") || `<div class="panel">No live IPO data available.</div>`;
};
renderHealth = function(h,p,live) {
  const r = v0532Filter(live?.records || []);
  const fresh = r.filter(n => integrityDemand(n) !== "DATA PENDING / STALE").length;
  $("stats").innerHTML = `<div class="stat"><small>Live IPO records</small><strong>${r.length}</strong></div><div class="stat"><small>Fresh demand observations</small><strong>${fresh}</strong></div><div class="stat"><small>IPOs tracked</small><strong>${esc(fmt(h?.year_tracker_rows))}</strong></div>`;
  $("generatedAt").textContent = live?.fetched_at_ist ? `Last updated: ${formatIstTimestamp(live.fetched_at_ist)}` : "Waiting for data…";
};
renderTracker = function(t) {
  const rows = v0532Filter(t?.rows || []);
  $("trackerBody").innerHTML = rows.map(r => `<tr><td><strong>${esc(r.name || "IPO")}</strong></td><td>${esc(r.ipo_type || "—")}</td><td>${esc(r.issue_close || "—")}</td><td>${esc(fmt(r.total_x,"x"))}</td><td>${esc(fmt(r.actual_listing_gain_pct,"%"))}</td></tr>`).join("");
};
renderProspective = function(p) {
  $("prospectiveStatus").textContent = "Public model audit paused while historical GMP inputs are reviewed. Original research records remain preserved separately.";
  $("prospectiveStats").textContent = "";
  $("prospectiveBody").textContent = "";
  $("progressBar").style.width = "0%";
};
const integrityRenderListedBase = renderListed;
renderListed = function(data) {
  integrityRenderListedBase(data);
  const rows = v0532Filter(data?.records || []);
  const count = rows.filter(r => integrityNumber(r.application_shares) > 0).length;
  $("listedUpdated").textContent += ` · ${count} of ${rows.length} application sizes available`;
};
const integrityAppHtmlBase = v0532aApplicationHtml;
v0532aApplicationHtml = function(row) {
  if (!(integrityNumber(row.application_shares) > 0)) return '<span class="muted">Pending verification</span>';
  const base = integrityAppHtmlBase(row);
  const source = row.application_source ? `<div class="muted">${esc(row.application_source.replaceAll("_", " "))}</div>` : "";
  return base + source;
};

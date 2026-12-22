# GA4 pull (instructions for a browser agent)

How the `ga/` tables were made. A Claude agent with Chrome DevTools tools (the
`chrome-devtools` MCP: `navigate_page`, `evaluate_script`, …) runs these steps in a
Chrome window where **a person with GA access has signed in themselves**. The agent never
types a password.

Why not the GA Data API: Google blocks the gcloud analytics scope for this account and
nobody can add a service account to the property. Instead the agent calls the same JSON
report service the GA web app uses, from inside the signed-in page. Read-only, no file
downloads.

## Rules

- Read reports only. No admin pages, no settings, no sharing.
- Never save raw page URLs: query strings can hold what people typed. Group paths in the
  browser (step 3) before anything leaves the page.
- Drop rows under the thresholds below (sources < 5 sessions, cities < 10).
- Save into `~/schemes-analytics-data/ga/`, never inside the repo. If the DevTools tool
  can only write inside the repo, write one temp JSON there, move it out at once and check
  nothing is left (`git status`).

## Steps

1. **Open GA.** `navigate_page` to
   `https://analytics.google.com/analytics/web/#/a187072312p280588414/reports/dashboard?r=firebase-overview`.
   If it shows a Google sign-in page, stop and ask the person to sign in in that window.

2. **Define the query helper** with `evaluate_script` (it stays on `window` until reload):

   ```js
   async () => {
     const xsrf = document.cookie.match(/GA_XSRF_TOKEN=([^;]+)/)[1];
     window.gaq = async (dims, metrics, start, end, limit = 100000) => {
       const req = {dimensions: dims.map(n => ({name: n, isSecondary: false})), dimensionFilters: [],
         metrics: metrics.map(n => ({name: n, isInvisible: false, isSecondary: false})), metricFilters: [],
         cardName: "x", cardId: "x", requestGrandTotal: true, dateRanges: [{startDate: start, endDate: end}],
         rowAxis: {fieldNames: dims, sorts: [{fieldName: dims[0], sortType: 1, isDesc: false, pivotSortInfos: []}],
           limit, offset: 0, metaAggTypes: []}};
       const body = {entity: {propertyId: "280588414", identityBlendingStrategy: 2}, requests: [req],
         reportId: "x", reportTitle: "x", guid: crypto.randomUUID().toUpperCase(),
         reportingRequestMetadata: {isDefault: false, reportType: 0, hasNonDefaultFilter: false, comparisonCount: 1, isFromFirebase: false}};
       const r = await fetch("/analytics/app/data/v2/venus?accessmode=read&dataset=a187072312p280588414&hl=en_US&gamonitor=gafe&state=app.reports.reports.explorer",
         {method: "POST", headers: {"content-type": "application/json;charset=UTF-8", "x-gafe4-xsrf-token": xsrf}, body: JSON.stringify(body)});
       const t = await r.text();
       if (!r.ok) return {error: r.status, t: t.slice(0, 300)};
       const resp = JSON.parse(t.replace(/^\)\]\}',\n/, "")).default.responses[0];
       return {rows: resp.responseRows.map(x => [...x.dimensionCompoundValues.map(v => v.value), ...x.metricCompoundValues.map(v => v.value)]),
               n: resp.overallRowCount, trunc: resp.metadata.dataTruncationReasons};
     };
     return "ok";
   }
   ```

   Check it with `await window.gaq(["year_month"], ["total_sessions"], "2026-11-01", "2026-11-30")`
   (one row). If GA changes its internal service and this fails, open any report, list its
   network requests, read one `venus` request body and adjust.

   Internal names that work: dimensions `date`, `year_month`, `session_primary_channel_group`,
   `session_source_medium`, `landing_page`, `unified_page_path_screen`, `event_name`,
   `device_category`, `language`, `city`; metrics `total_sessions`, `total_users`, `new_users`,
   `total_engaged_sessions`, `screen_page_views`, `event_count`, `user_engagement_duration`.

3. **Pull every table in one `evaluate_script`.** Set `S`/`E` to the window (2026 run:
   `2024-12-28` to `2026-12-15`). Return `{meta, out}`, where `out` maps file name → CSV text:

   ```js
   async () => {
     const S = "2024-12-28", E = "2026-12-15";
     const csv = (cols, rows) => [cols.join(","), ...rows.map(r => r.map(v => { v = String(v);
       return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }).join(","))].join("\n");
     const group = p => { p = String(p).trim().split("?")[0].replace(/\/+$/, "") || "/";
       if (p === "(not set)") return "(not set)"; if (p === "/") return "home";
       if (p.startsWith("/schemes/")) return "scheme page"; if (p === "/schemes" || p.startsWith("/catalog")) return "catalog";
       if (p.startsWith("/search")) return "search results"; if (p.startsWith("/chat")) return "chat";
       if (p.startsWith("/contribute")) return "contribute"; if (p.startsWith("/feedback")) return "feedback";
       if (/^\/(about|faq|terms|privacy|whats-new|developers?)/.test(p)) return "info pages"; return "other"; };
     const grp2 = (r, cols) => { const m = new Map(); for (const x of r.rows) { const k = x[0] + "|" + group(x[1]);
       const p = m.get(k) || [0, 0]; m.set(k, [p[0] + x[2], p[1] + x[3]]); }
       return csv(cols, [...m].map(([k, v]) => [...k.split("|"), ...v])); };
     const out = {}, meta = {};
     const q = async (name, dims, mets) => { const r = await window.gaq(dims, mets, S, E);
       meta[name] = r.error ? "ERR " + r.error : {rows: r.rows.length, n: r.n, trunc: r.trunc}; return r.error ? null : r; };
     let r;
     r = await q("daily", ["date"], ["total_sessions", "total_users", "new_users", "total_engaged_sessions", "screen_page_views"]);
     if (r) out.daily = csv(["Date", "Sessions", "Total users", "New users", "Engaged sessions", "Views"], r.rows);
     r = await q("channel", ["year_month", "session_primary_channel_group"], ["total_sessions", "total_users", "total_engaged_sessions"]);
     if (r) out.channel_month = csv(["Year month", "Channel", "Sessions", "Total users", "Engaged sessions"], r.rows);
     r = await q("source", ["year_month", "session_source_medium"], ["total_sessions"]);
     if (r) out.source_month = csv(["Year month", "Source / medium", "Sessions"], r.rows.filter(x => x[2] >= 5));
     r = await q("landing", ["year_month", "landing_page"], ["total_sessions", "total_engaged_sessions"]);
     if (r) { out.landing_month = grp2(r, ["Year month", "Landing group", "Sessions", "Engaged sessions"]);
       const by = {}; for (const x of r.rows) if (String(x[1]).startsWith("/schemes/")) (by[x[0]] ||= new Set()).add(String(x[1]).split("?")[0]);
       out.scheme_landing_distinct = csv(["Year month", "Distinct scheme pages landed on"], Object.entries(by).map(([k, v]) => [k, v.size])); }
     r = await q("channel_landing", ["year_month", "session_primary_channel_group", "landing_page"], ["total_sessions"]);
     if (r) { const m = new Map(); for (const x of r.rows) { const k = [x[0], x[1], group(x[2])].join("|"); m.set(k, (m.get(k) || 0) + x[3]); }
       out.channel_landing_month = csv(["Year month", "Channel", "Landing group", "Sessions"], [...m].map(([k, v]) => [...k.split("|"), v])); }
     r = await q("pages", ["year_month", "unified_page_path_screen"], ["screen_page_views", "total_users"]);
     if (r) out.pages_month = grp2(r, ["Year month", "Page group", "Views", "Users (sum over pages)"]);
     r = await q("events", ["year_month", "event_name"], ["event_count", "total_users"]);
     if (r) out.events_month = csv(["Year month", "Event name", "Event count", "Total users"], r.rows);
     r = await q("device", ["year_month", "device_category"], ["total_sessions", "total_users"]);
     if (r) out.device_month = csv(["Year month", "Device category", "Sessions", "Total users"], r.rows);
     r = await q("language", ["year_month", "language"], ["total_sessions", "total_users"]);
     if (r) out.language_month = csv(["Year month", "Language", "Sessions", "Total users"], r.rows);
     r = await q("city", ["year_month", "city"], ["total_sessions", "total_users"]);
     if (r) out.city_month = csv(["Year month", "City", "Sessions", "Total users"], r.rows.filter(x => x[2] >= 10));
     return {meta, out};
   }
   ```

   Save the result with the tool's `filePath` option, then write each `out[name]` to
   `~/schemes-analytics-data/ga/<name>.csv` and delete the JSON.

4. **Landing behaviour** (one row per landing group, for a recent window such as the last
   ten weeks). Run this, then write `ga/landing_behaviour.csv` with columns
   `Period, Landing group, Sessions, Engaged %, Views per session, Seconds per session,
   % opened another scheme, % outbound click, % sent chat, % agency contact click`:

   ```js
   async () => {
     const S = "2026-10-01", E = "2026-12-15";
     const group = p => { p = String(p).trim().split("?")[0].replace(/\/+$/, "") || "/"; if (p === "/") return "home";
       if (p.startsWith("/schemes/")) return "scheme page"; if (p === "/schemes" || p.startsWith("/catalog")) return "catalog"; return "other"; };
     const base = await window.gaq(["landing_page"], ["total_sessions", "total_engaged_sessions", "screen_page_views", "user_engagement_duration"], S, E);
     const ev = await window.gaq(["landing_page", "event_name"], ["total_sessions"], S, E);
     const agg = {}, evs = {};
     for (const [p, s, e, v, d] of base.rows) { const a = agg[group(p)] ||= {s: 0, e: 0, v: 0, d: 0}; a.s += s; a.e += e; a.v += v; a.d += d; }
     for (const [p, n, s] of ev.rows) { const g = group(p); (evs[g] ||= {})[n] = (evs[g][n] || 0) + s; }
     const pct = (x, a) => +((x || 0) / a.s * 100).toFixed(1);
     return ["scheme page", "catalog", "home"].map(g => { const a = agg[g], e = evs[g] || {};
       return [`${S}..${E}`, g, a.s, pct(a.e, a), +(a.v / a.s).toFixed(2), Math.round(a.d / a.s),
               pct(e.select_item, a), pct(e.click, a), pct(e.chat_message_send, a), pct(e.agency_contact_click, a)]; });
   }
   ```

   `select_item` = opened a scheme, `click` = outbound link (tracked from November 2026),
   `chat_message_send` and `agency_contact_click` are the site's own events (from October 2026).

## Check before use

- `meta` shows no `ERR` and empty `trunc` for every table.
- Monthly sessions in `channel_month.csv` match the GA Traffic acquisition report for one
  month (open it in the UI and compare).
- `grep -c "?" ~/schemes-analytics-data/ga/*.csv` finds no query strings.
- Note anything odd (bot referrals, launch spikes) in the dashboard captions, not by
  deleting rows. 2026 run: February 2026 had ~500 referral sessions from `leadsgo.io`.

/* SP-03 EC2 Rightsizing Advisor UI — proper left sidebar navigation + advice-only screen.
 * Holds NO data: fetches live evaluation from GET /rightsizing with session API key.
 * Escapes every displayed value to prevent XSS from untrusted metadata.
 */
(function () {
  "use strict";

  const choices = {};
  let lastData = null;
  let lastSource = "";

  function esc(val) {
    return String(val ?? "").replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function money(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return "$" + Number(val).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function pct(val) {
    if (val === null || val === undefined) return "—";
    return Number(val) + "%";
  }

  function statusChip(status) {
    if (status === "possible") return '<span class="chip chip-green"><span class="chip-dot"></span>possible</span>';
    if (status === "manual_review") return '<span class="chip chip-blue"><span class="chip-dot"></span>manual_review</span>';
    if (status === "insufficient_data") return '<span class="chip chip-amber"><span class="chip-dot"></span>insufficient_data</span>';
    return '<span class="chip chip-red"><span class="chip-dot"></span>' + esc(status) + "</span>";
  }

  function injectStyles() {
    if (document.getElementById("rs-styles")) return;
    const style = document.createElement("style");
    style.id = "rs-styles";
    style.textContent = [
      "body{padding-left:220px;}",
      "@media(max-width:860px){body{padding-left:0;}}",
      "#rs-sidebar{position:fixed;left:0;top:0;bottom:0;width:220px;background:#fff;border-right:1px solid #e4e7ec;",
      "z-index:45;display:flex;flex-direction:column;padding:16px 12px;}",
      "@media(max-width:860px){#rs-sidebar{display:none;}}",
      ".rs-sb-brand{display:flex;align-items:center;gap:8px;font-weight:700;font-size:0.88rem;color:#101828;",
      "padding:6px 10px 18px;border-bottom:1px solid #e4e7ec;margin-bottom:12px;}",
      ".rs-sb-label{font-size:0.68rem;font-weight:600;text-transform:uppercase;letter-spacing:0.06em;",
      "color:#667085;padding:4px 10px 8px;}",
      ".rs-nav-btn{width:100%;display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:7px;",
      "border:none;background:transparent;color:#475467;font-family:inherit;font-size:0.85rem;font-weight:500;",
      "cursor:pointer;text-align:left;margin-bottom:3px;transition:background 0.14s,color 0.14s;}",
      ".rs-nav-btn:hover{background:#f2f4f7;color:#101828;}",
      ".rs-nav-btn.active{background:#eff8ff;color:#175cd3;font-weight:600;}",
      ".rs-sb-foot{margin-top:auto;padding:10px;border-top:1px solid #e4e7ec;font-size:0.74rem;color:#667085;line-height:1.45;}",
      "#rs-screen{position:fixed;top:0;right:0;bottom:0;left:220px;z-index:42;background:#f6f7f9;overflow-y:auto;display:none;}",
      "@media(max-width:860px){#rs-screen{left:0;}}",
      "#rs-screen.open{display:block;}",
      ".rs-bar{height:56px;background:#fff;border-bottom:1px solid #e4e7ec;display:flex;align-items:center;",
      "justify-content:space-between;padding:0 24px;position:sticky;top:0;z-index:5;}",
      ".rs-wrap{max-width:1240px;margin:0 auto;padding:24px;}",
      ".rs-row{cursor:pointer;}",
      ".rs-detail-row{display:none;background:#f9fafb;}",
      ".rs-detail-row.open{display:table-row;}",
      ".rs-detail-grid{display:grid;grid-template-columns:1fr 1fr;gap:18px;padding:8px 0;}",
      "@media(max-width:780px){.rs-detail-grid{grid-template-columns:1fr;}}",
      ".rs-notes{margin:0;padding-left:18px;font-size:0.82rem;color:#475467;line-height:1.6;}",
      ".rs-usage-pill{font-family:var(--font-mono,monospace);font-size:0.75rem;color:#344054;line-height:1.5;}",
      ".rs-choice-btn{padding:4px 9px;font-size:0.74rem;font-weight:600;border-radius:6px;border:1px solid #d0d5dd;",
      "background:#fff;color:#344054;cursor:pointer;margin-right:4px;}",
      ".rs-choice-btn.picked-yes{background:#ecfdf3;border-color:#067647;color:#067647;}",
      ".rs-choice-btn.picked-no{background:#fef3f2;border-color:#b42318;color:#b42318;}",
    ].join("");
    document.head.appendChild(style);
  }

  function getApiKey() {
    if (typeof sessionKey === "string" && sessionKey.trim()) return sessionKey.trim();
    const input = document.getElementById("apiKeyInput");
    return input ? input.value.trim() : "";
  }

  function setActiveNav(which) {
    const pBtn = document.getElementById("rs-nav-pipeline");
    const rBtn = document.getElementById("rs-nav-rightsizing");
    if (pBtn) pBtn.classList.toggle("active", which === "pipeline");
    if (rBtn) rBtn.classList.toggle("active", which === "rightsizing");
  }

  function renderReport(data, container) {
    const counts = (data.summary && data.summary.counts) || {};
    const rows = (data.instances || []).map(function (r, idx) {
      const detailId = "rs-det-" + idx;
      const before = r.before;
      const after = r.after;

      let usageInline = '<span class="muted">—</span>';
      if (before && after) {
        usageInline =
          '<div class="rs-usage-pill">Now: CPU ' + esc(pct(before.cpu_avg_pct)) + " / Mem " + esc(pct(before.mem_avg_pct)) +
          "<br><strong>After: CPU " + esc(pct(after.cpu_avg_pct)) + " / Mem " + esc(pct(after.mem_avg_pct)) + "</strong></div>";
      } else if (before) {
        usageInline =
          '<div class="rs-usage-pill">Now: CPU ' + esc(pct(before.cpu_avg_pct)) + " / Mem " + esc(pct(before.mem_avg_pct)) + "</div>";
      }

      let actionCell = '<span class="muted" style="font-size:0.76rem;">No resize</span>';
      if (r.status === "possible") {
        const picked = choices[r.instance_id] || "";
        actionCell =
          '<div class="rs-choices" data-id="' + esc(r.instance_id) + '">' +
          '<button type="button" class="rs-choice-btn ' + (picked === "plan" ? "picked-yes" : "") + '" data-choice="plan">' +
          (picked === "plan" ? "✓ Planned" : "Plan Resize") + "</button>" +
          '<button type="button" class="rs-choice-btn ' + (picked === "skip" ? "picked-no" : "") + '" data-choice="skip">' +
          (picked === "skip" ? "Skipped" : "Keep Current") + "</button>" +
          "</div>";
      }

      let detailHtml = "";
      if (before) {
        const aft = after || {};
        detailHtml +=
          '<div><div class="kpi-label" style="margin-bottom:6px;">Full Usage Comparison (30-Day)</div>' +
          '<table><thead><tr><th>Usage</th><th>Before (measured)</th><th>After (estimated)</th></tr></thead><tbody>' +
          "<tr><td>Average CPU</td><td class='num'>" + esc(pct(before.cpu_avg_pct)) + "</td><td class='num'>" + esc(pct(aft.cpu_avg_pct)) + "</td></tr>" +
          "<tr><td>p95 CPU</td><td class='num'>" + esc(pct(before.cpu_p95_pct)) + "</td><td class='num'>" + esc(pct(aft.cpu_p95_pct)) + "</td></tr>" +
          "<tr><td>Average memory</td><td class='num'>" + esc(pct(before.mem_avg_pct)) + "</td><td class='num'>" + esc(pct(aft.mem_avg_pct)) + "</td></tr>" +
          "<tr><td>p95 memory</td><td class='num'>" + esc(pct(before.mem_p95_pct)) + "</td><td class='num'>" + esc(pct(aft.mem_p95_pct)) + "</td></tr>" +
          "</tbody></table></div>";
      } else {
        detailHtml += '<div class="muted" style="font-size:0.84rem;">No complete 27+ day CPU &amp; memory history available.</div>';
      }

      if (r.notes && r.notes.length) {
        detailHtml +=
          '<div><div class="kpi-label" style="margin-bottom:6px;">Risks &amp; Downtime Notes</div><ul class="rs-notes">' +
          r.notes.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") +
          "</ul></div>";
      } else {
        detailHtml += '<div><div class="kpi-label" style="margin-bottom:6px;">Why</div><div class="muted" style="font-size:0.84rem;">' + esc(r.reason) + "</div></div>";
      }

      return (
        '<tr class="rs-row" data-detail="' + esc(detailId) + '">' +
        '<td class="mono"><strong>' + esc(r.instance_id) + "</strong><br><span class='muted' style='font-size:0.74rem;'>" + esc(r.current_type) + " → " + esc(r.suggested_type || "no change") + "</span></td>" +
        "<td>" + usageInline + "</td>" +
        "<td>" + statusChip(r.status) + "</td>" +
        '<td class="num">' + esc(money(r.current_monthly_cost)) + "<br><span class='muted' style='font-size:0.74rem;'>New: " + esc(money(r.new_monthly_cost)) + "</span></td>" +
        '<td class="num"><strong>' + esc(money(r.projected_monthly_saving)) + "</strong></td>" +
        '<td style="font-size:0.8rem;">' + esc(r.reason) + "</td>" +
        "<td>" + actionCell + "</td>" +
        "</tr>" +
        '<tr class="rs-detail-row" id="' + esc(detailId) + '"><td colspan="7"><div class="rs-detail-grid">' + detailHtml + "</div></td></tr>"
      );
    }).join("");

    container.innerHTML =
      '<div class="surface kpi-strip">' +
      '<div class="kpi-cell"><div class="kpi-label">Possible</div><div class="kpi-value num" style="color:#067647;">' + esc(counts.possible || 0) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Not possible</div><div class="kpi-value num" style="color:#b42318;">' + esc(counts.not_possible || 0) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Insufficient data</div><div class="kpi-value num" style="color:#b54708;">' + esc(counts.insufficient_data || 0) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Total saving (' + esc(data.label) + ')</div><div class="kpi-value num" style="color:#175cd3;">' + esc(money(data.summary && data.summary.total_projected_monthly_saving)) + "/mo</div></div>" +
      "</div>" +
      '<div class="surface" style="margin-bottom:14px;padding:12px 16px;font-size:0.82rem;color:#475467;">' +
      "<strong>" + esc(data.label) + "</strong> — advice only (never resizes or stops automatically). " +
      "Compare <strong>Now vs. After</strong> CPU &amp; memory, then mark <em>Plan Resize</em> or <em>Keep Current</em> as your choice. Click any row for p95 metrics &amp; risk notes." +
      "</div>" +
      '<div class="surface" style="overflow-x:auto;"><table><thead><tr>' +
      "<th>Instance &amp; Size</th><th>CPU / Memory (Now → After)</th><th>Status</th><th>Cost (Now / New)</th><th>Saving</th><th>Reason</th><th>Your Choice</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>";

    container.querySelectorAll(".rs-row").forEach(function (row) {
      row.addEventListener("click", function (ev) {
        if (ev.target.closest(".rs-choice-btn")) return;
        const target = document.getElementById(row.getAttribute("data-detail"));
        if (target) target.classList.toggle("open");
      });
    });

    container.querySelectorAll(".rs-choice-btn").forEach(function (btn) {
      btn.addEventListener("click", function (ev) {
        ev.stopPropagation();
        const wrap = btn.closest(".rs-choices");
        const iid = wrap.getAttribute("data-id");
        choices[iid] = btn.getAttribute("data-choice");
        renderReport(data, container);
      });
    });
  }

  async function runRightsizing() {
    const body = document.getElementById("rs-body");
    const runBtn = document.getElementById("rs-run");
    if (runBtn) {
      runBtn.disabled = true;
      runBtn.textContent = "Analyzing…";
    }
    body.innerHTML = '<div class="surface" style="padding:28px;text-align:center;color:#667085;">Analyzing EC2 instances…</div>';

    const key = getApiKey();
    const hdrs = (typeof getAuthHeaders === "function")
      ? getAuthHeaders({ "Content-Type": "application/json" })
      : { "Content-Type": "application/json", "X-API-Key": key };
    const src = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    const windowDays = Number((document.getElementById("windowDaysSelect") || {}).value || 30);
    const cacheKey = src + ":" + windowDays;
    const payload = { data_source: src, window_days: windowDays };
    if (src === "aws") {
      const regionEl = document.getElementById("awsRegion");
      const akEl = document.getElementById("awsKey");
      const skEl = document.getElementById("awsSecret");
      payload.aws = {
        region: regionEl ? (regionEl.value.trim() || "us-east-1") : "us-east-1",
        access_key_id: akEl ? akEl.value.trim() : "",
        secret_access_key: skEl ? skEl.value.trim() : ""
      };
    }

    try {
      const res = await fetch("/rightsizing", {
        method: "POST",
        headers: hdrs,
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        body.innerHTML = '<div class="callout callout-red">Failed to load rightsizing (' + esc(res.status) + "): sign in with a valid API key first.</div>";
        return;
      }
      const data = await res.json();
      lastData = data;
      lastSource = cacheKey;
      renderReport(data, body);
    } catch (err) {
      body.innerHTML = '<div class="callout callout-red">Error: ' + esc(err.message) + "</div>";
    } finally {
      if (runBtn) {
        runBtn.disabled = false;
        runBtn.textContent = "▶ Run Rightsizing Analysis";
      }
    }
  }

  function openRightsizing() {
    setActiveNav("rightsizing");
    const screen = document.getElementById("rs-screen");
    const body = document.getElementById("rs-body");
    screen.classList.add("open");
    const src = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    const windowDays = Number((document.getElementById("windowDaysSelect") || {}).value || 30);
    const cacheKey = src + ":" + windowDays;
    if (lastData && lastSource === cacheKey) {
      renderReport(lastData, body);
    } else {
      body.innerHTML =
        '<div class="surface empty-panel">' +
        'Click <strong>▶ Run Rightsizing Analysis</strong> above to evaluate all EC2 instances for <strong>' + esc(src) + " (" + esc(windowDays) + "d window)</strong>." +
        "</div>";
    }
  }

  function openPipeline() {
    setActiveNav("pipeline");
    const screen = document.getElementById("rs-screen");
    if (screen) screen.classList.remove("open");
  }

  function init() {
    injectStyles();
    if (document.getElementById("rs-sidebar")) return;

    const sb = document.createElement("aside");
    sb.id = "rs-sidebar";
    sb.innerHTML =
      '<div class="rs-sb-brand"><span>SP-03 FinOps</span></div>' +
      '<div class="rs-sb-label">Navigation</div>' +
      '<button type="button" class="rs-nav-btn active" id="rs-nav-pipeline">6-Node Pipeline</button>' +
      '<button type="button" class="rs-nav-btn" id="rs-nav-rightsizing">Rightsizing Advisor</button>' +
      '<div class="rs-sb-foot"><strong>Advice only:</strong> Rightsizing never stops or resizes EC2 instances automatically.</div>';
    document.body.appendChild(sb);

    document.getElementById("rs-nav-pipeline").addEventListener("click", openPipeline);
    document.getElementById("rs-nav-rightsizing").addEventListener("click", openRightsizing);

    const screen = document.createElement("div");
    screen.id = "rs-screen";
    screen.innerHTML =
      '<div class="rs-bar">' +
      '<div class="brand"><span>EC2 Rightsizing Advisor</span><span class="chip chip-blue">Projected, advice only</span></div>' +
      '<div style="display:flex;gap:8px;align-items:center;">' +
      '<button type="button" class="btn btn-primary btn-sm" id="rs-run">▶ Run Rightsizing Analysis</button>' +
      '<button type="button" class="btn btn-secondary btn-sm" id="rs-close">← Back to Pipeline</button>' +
      "</div>" +
      "</div>" +
      '<div class="rs-wrap" id="rs-body"></div>';
    document.body.appendChild(screen);

    document.getElementById("rs-run").addEventListener("click", runRightsizing);
    document.getElementById("rs-close").addEventListener("click", openPipeline);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

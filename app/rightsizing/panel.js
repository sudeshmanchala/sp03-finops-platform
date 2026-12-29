/* SP-03 EC2 Rightsizing Advisor UI (left toggle + separate screen, advice only).
 * Holds NO data: fetches live evaluation from GET /rightsizing with session API key.
 */
(function () {
  "use strict";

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
      "#rs-toggle{position:fixed;left:0;top:50%;transform:translateY(-50%);z-index:40;",
      "background:#101828;color:#fff;border:none;border-radius:0 8px 8px 0;padding:12px 10px;",
      "font-family:inherit;font-size:0.78rem;font-weight:600;cursor:pointer;writing-mode:vertical-rl;",
      "letter-spacing:0.04em;box-shadow:0 2px 8px rgba(16,24,40,0.18);}",
      "#rs-toggle:hover{background:#1d2939;}",
      "#rs-screen{position:fixed;inset:0;z-index:50;background:#f6f7f9;overflow-y:auto;display:none;}",
      "#rs-screen.open{display:block;}",
      ".rs-bar{height:56px;background:#fff;border-bottom:1px solid #e4e7ec;display:flex;align-items:center;",
      "justify-content:space-between;padding:0 24px;position:sticky;top:0;z-index:5;}",
      ".rs-wrap{max-width:1240px;margin:0 auto;padding:24px;}",
      ".rs-row{cursor:pointer;}",
      ".rs-detail-row{display:none;background:#f9fafb;}",
      ".rs-detail-row.open{display:table-row;}",
      ".rs-detail-grid{display:grid;grid-template-columns:1fr 1fr;gap:18px;padding:6px 0;}",
      "@media(max-width:780px){.rs-detail-grid{grid-template-columns:1fr;}}",
      ".rs-notes{margin:0;padding-left:18px;font-size:0.82rem;color:#475467;line-height:1.6;}",
    ].join("");
    document.head.appendChild(style);
  }

  function getApiKey() {
    if (typeof sessionKey === "string" && sessionKey.trim()) return sessionKey.trim();
    const input = document.getElementById("apiKeyInput");
    return input ? input.value.trim() : "";
  }

  function renderReport(data, container) {
    const counts = (data.summary && data.summary.counts) || {};
    const rows = (data.instances || []).map(function (r, idx) {
      const detailId = "rs-det-" + idx;
      let detailHtml = "";
      if (r.before) {
        const after = r.after || {};
        detailHtml +=
          '<div><div class="kpi-label" style="margin-bottom:6px;">Usage comparison</div>' +
          '<table><thead><tr><th>Usage</th><th>Before (measured)</th><th>After (estimated)</th></tr></thead><tbody>' +
          "<tr><td>Average CPU</td><td class='num'>" + esc(pct(r.before.cpu_avg_pct)) + "</td><td class='num'>" + esc(pct(after.cpu_avg_pct)) + "</td></tr>" +
          "<tr><td>p95 CPU</td><td class='num'>" + esc(pct(r.before.cpu_p95_pct)) + "</td><td class='num'>" + esc(pct(after.cpu_p95_pct)) + "</td></tr>" +
          "<tr><td>Average memory</td><td class='num'>" + esc(pct(r.before.mem_avg_pct)) + "</td><td class='num'>" + esc(pct(after.mem_avg_pct)) + "</td></tr>" +
          "<tr><td>p95 memory</td><td class='num'>" + esc(pct(r.before.mem_p95_pct)) + "</td><td class='num'>" + esc(pct(after.mem_p95_pct)) + "</td></tr>" +
          "</tbody></table></div>";
      } else {
        detailHtml += '<div class="muted" style="font-size:0.84rem;">No complete 27+ day usage snapshot available.</div>';
      }

      if (r.notes && r.notes.length) {
        detailHtml +=
          '<div><div class="kpi-label" style="margin-bottom:6px;">Notes &amp; risks</div><ul class="rs-notes">' +
          r.notes.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") +
          "</ul></div>";
      } else {
        detailHtml += '<div><div class="kpi-label" style="margin-bottom:6px;">Notes</div><div class="muted" style="font-size:0.84rem;">' + esc(r.reason) + "</div></div>";
      }

      return (
        '<tr class="rs-row" data-detail="' + esc(detailId) + '">' +
        '<td class="mono"><strong>' + esc(r.instance_id) + "</strong></td>" +
        '<td class="mono">' + esc(r.current_type) + "</td>" +
        '<td class="mono">' + esc(r.suggested_type || "—") + "</td>" +
        "<td>" + statusChip(r.status) + "</td>" +
        '<td class="num">' + esc(money(r.current_monthly_cost)) + "</td>" +
        '<td class="num">' + esc(money(r.new_monthly_cost)) + "</td>" +
        '<td class="num"><strong>' + esc(money(r.projected_monthly_saving)) + "</strong></td>" +
        "<td>" + esc(r.reason) + "</td>" +
        "</tr>" +
        '<tr class="rs-detail-row" id="' + esc(detailId) + '"><td colspan="8"><div class="rs-detail-grid">' + detailHtml + "</div></td></tr>"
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
      "<strong>" + esc(data.label) + "</strong> · Catalog: <span class='mono'>" + esc(data.catalog_provenance) + "</span> · " +
      esc(data.price_note) + " · Click any row to compare before/after usage and risks." +
      "</div>" +
      '<div class="surface" style="overflow-x:auto;"><table><thead><tr>' +
      "<th>Instance</th><th>Current type</th><th>Suggested type</th><th>Status</th><th>Current cost</th><th>New cost</th><th>Saving</th><th>Reason</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>";

    container.querySelectorAll(".rs-row").forEach(function (row) {
      row.addEventListener("click", function () {
        const target = document.getElementById(row.getAttribute("data-detail"));
        if (target) target.classList.toggle("open");
      });
    });
  }

  async function openScreen() {
    const screen = document.getElementById("rs-screen");
    const body = document.getElementById("rs-body");
    screen.classList.add("open");
    body.innerHTML = '<div class="surface" style="padding:28px;text-align:center;color:#667085;">Loading rightsizing analysis…</div>';

    const key = getApiKey();
    try {
      const res = await fetch("/rightsizing", { headers: { "X-API-Key": key } });
      if (!res.ok) {
        body.innerHTML = '<div class="callout callout-red">Failed to load rightsizing (' + esc(res.status) + "): sign in with a valid API key first.</div>";
        return;
      }
      const data = await res.json();
      renderReport(data, body);
    } catch (err) {
      body.innerHTML = '<div class="callout callout-red">Error: ' + esc(err.message) + "</div>";
    }
  }

  function init() {
    injectStyles();
    if (document.getElementById("rs-toggle")) return;

    const btn = document.createElement("button");
    btn.id = "rs-toggle";
    btn.type = "button";
    btn.textContent = "Rightsizing";
    btn.addEventListener("click", openScreen);
    document.body.appendChild(btn);

    const screen = document.createElement("div");
    screen.id = "rs-screen";
    screen.innerHTML =
      '<div class="rs-bar">' +
      '<div class="brand"><span>SP-03 EC2 Rightsizing Advisor</span><span class="chip chip-blue">Projected, advice only</span></div>' +
      '<button type="button" class="btn btn-secondary btn-sm" id="rs-close">← Back to console</button>' +
      "</div>" +
      '<div class="rs-wrap" id="rs-body"></div>';
    document.body.appendChild(screen);

    document.getElementById("rs-close").addEventListener("click", function () {
      screen.classList.remove("open");
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

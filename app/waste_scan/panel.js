/* SP-03 AWS Waste Scanner UI — Elastic IPs, EBS Snapshots, Load Balancers, RDS.
 * Placed directly below Storage Optimizer using matching rs-nav-btn class.
 * Advice-only, reads selectedSource + live AWS creds, escapes every value.
 */
(function () {
  "use strict";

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

  function statusChip(status) {
    if (status === "waste_found") return '<span class="chip chip-red"><span class="chip-dot"></span>waste_found</span>';
    if (status === "manual_review") return '<span class="chip chip-blue"><span class="chip-dot"></span>manual_review</span>';
    if (status === "missing_owner") return '<span class="chip chip-amber"><span class="chip-dot"></span>missing_owner</span>';
    if (status === "insufficient_data") return '<span class="chip chip-amber"><span class="chip-dot"></span>insufficient_data</span>';
    return '<span class="chip chip-green"><span class="chip-dot"></span>' + esc(status) + "</span>";
  }

  function authHdrs(extra) {
    if (typeof getAuthHeaders === "function") return getAuthHeaders(extra || {});
    const input = document.getElementById("apiKeyInput");
    const key = (typeof sessionKey === "string" && sessionKey.trim()) ? sessionKey.trim() : (input ? input.value.trim() : "");
    return Object.assign({ "X-API-Key": key }, extra || {});
  }

  function setNavActive(which) {
    ["rs-nav-pipeline", "rs-nav-rightsizing", "sc-nav-scheduler", "st-nav-storage", "ws-nav-waste"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) el.classList.toggle("active", id === which);
    });
  }

  function injectStyles() {
    if (document.getElementById("ws-styles")) return;
    const style = document.createElement("style");
    style.id = "ws-styles";
    style.textContent = "#ws-screen{position:fixed;top:0;right:0;bottom:0;left:220px;z-index:45;background:#f6f7f9;overflow-y:auto;display:none;}@media(max-width:860px){#ws-screen{left:0;}}#ws-screen.open{display:block;}";
    document.head.appendChild(style);
  }

  function renderReport(data, body) {
    const s = data.summary;
    const warnHtml = (data.warnings && data.warnings.length)
      ? '<div class="callout callout-amber" style="margin-bottom:14px;"><div><strong>Some live checks were skipped (add read permissions to IAM policy):</strong><br>' +
        data.warnings.map(esc).join("<br>") + "</div></div>"
      : "";

    const rowsHtml = data.resources.length
      ? data.resources.map(function (r) {
          return (
            "<tr>" +
            '<td><strong>' + esc(r.category) + "</strong></td>" +
            '<td class="mono"><strong>' + esc(r.resource_id) + "</strong><br><span class='muted' style='font-size:0.74rem;'>" + esc(r.detail) + "</span></td>" +
            '<td class="mono" style="font-size:0.76rem;">env=' + esc(r.env || "missing") + "<br>owner=" + esc(r.owner || "missing") + "</td>" +
            '<td class="mono" style="font-size:0.78rem;">' + esc(r.metric_summary) + "</td>" +
            "<td>" + statusChip(r.status) + "</td>" +
            '<td class="num">' + esc(money(r.current_monthly_cost)) + "</td>" +
            '<td class="num"><strong>' + esc(money(r.projected_monthly_saving)) + "</strong></td>" +
            '<td style="font-size:0.79rem;max-width:260px;"><strong>' + esc(r.recommendation) + "</strong><br><span class='muted'>" + esc(r.reason) + "</span></td>" +
            "</tr>"
          );
        }).join("")
      : '<tr><td colspan="8" class="muted" style="text-align:center;padding:24px;">No Elastic IPs, Snapshots, Load Balancers, or RDS instances found in this region.</td></tr>';

    body.innerHTML =
      '<div class="surface kpi-strip">' +
      '<div class="kpi-cell"><div class="kpi-label">Total Scanned</div><div class="kpi-value num">' + esc(s.total_resources) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Waste Found</div><div class="kpi-value num" style="color:#b42318;">' + esc(s.counts.waste_found) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Prod / Manual Review</div><div class="kpi-value num" style="color:#175cd3;">' + esc(s.counts.manual_review) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Projected Saving</div><div class="kpi-value num" style="color:#067647;">' + esc(money(s.total_projected_monthly_saving)) + "/mo</div></div>" +
      "</div>" +
      warnHtml +
      '<div class="surface" style="overflow-x:auto;"><div class="inspector-head"><h2>AWS Waste Scan — EIPs, Snapshots, Load Balancers &amp; RDS (' + esc(data.data_source) + ")</h2></div>" +
      "<table><thead><tr><th>Service</th><th>Resource</th><th>Tags</th><th>Metric</th><th>Status</th><th>Cost/mo</th><th>Saving/mo</th><th>Recommendation</th></tr></thead><tbody>" +
      rowsHtml + "</tbody></table></div>";
  }

  async function runScan() {
    const body = document.getElementById("ws-body");
    const runBtn = document.getElementById("ws-run-btn");
    if (!body) return;
    if (runBtn) { runBtn.disabled = true; runBtn.textContent = "Scanning…"; }
    body.innerHTML = '<div class="surface empty-panel">Scanning Elastic IPs, EBS Snapshots, Load Balancers &amp; RDS…</div>';

    const src = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    const windowDays = Number((document.getElementById("windowDaysSelect") || {}).value || 30);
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
      const res = await fetch("/waste-scan", {
        method: "POST",
        headers: authHdrs({ "Content-Type": "application/json" }),
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        body.innerHTML = '<div class="callout callout-red">Failed to scan (' + esc(res.status) + "): " + esc(await res.text()) + "</div>";
        return;
      }
      lastData = await res.json();
      lastSource = src;
      renderReport(lastData, body);
    } catch (err) {
      body.innerHTML = '<div class="callout callout-red">Error: ' + esc(err.message) + "</div>";
    } finally {
      if (runBtn) { runBtn.disabled = false; runBtn.innerHTML = "&#9654; Run Waste Scan"; }
    }
  }

  function ensureScreen() {
    if (document.getElementById("ws-screen")) return;
    injectStyles();
    const scr = document.createElement("div");
    scr.id = "ws-screen";
    scr.innerHTML =
      '<div class="app-nav">' +
      '<div class="brand"><span>Waste Scanner</span><span class="brand-sep">/</span><span class="brand-sub">EIP · Snapshots · LB · RDS (advice only)</span></div>' +
      '<div class="nav-actions">' +
      '<button type="button" class="btn btn-primary btn-sm" id="ws-run-btn">&#9654; Run Waste Scan</button>' +
      "</div></div>" +
      '<div class="container" id="ws-body"></div>';
    document.body.appendChild(scr);
    document.getElementById("ws-run-btn").addEventListener("click", runScan);
  }

  function openScreen() {
    ensureScreen();
    ["rs-screen", "sc-screen", "st-screen"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) el.classList.remove("open");
    });
    document.getElementById("ws-screen").classList.add("open");
    setNavActive("ws-nav-waste");
    const curSrc = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    if (lastData && lastSource === curSrc) {
      renderReport(lastData, document.getElementById("ws-body"));
    } else {
      document.getElementById("ws-body").innerHTML =
        '<div class="surface empty-panel">Click <strong>Run Waste Scan</strong> to check ' +
        (curSrc === "aws" ? "your <strong>live AWS account</strong>" : "the <strong>fixture dataset</strong>") +
        " for unused Elastic IPs, old EBS Snapshots, empty Load Balancers, and idle RDS databases.</div>";
    }
  }

  function mountNavLink() {
    const sidebar = document.getElementById("rs-sidebar");
    const storBtn = document.getElementById("st-nav-storage");
    if (!sidebar || !storBtn || document.getElementById("ws-nav-waste")) return false;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "ws-nav-waste";
    btn.className = "rs-nav-btn";
    btn.textContent = "Waste Scanner";
    btn.addEventListener("click", openScreen);
    storBtn.insertAdjacentElement("afterend", btn);

    ["rs-nav-pipeline", "rs-nav-rightsizing", "sc-nav-scheduler", "st-nav-storage"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener("click", function () {
          const scr = document.getElementById("ws-screen");
          if (scr) scr.classList.remove("open");
          btn.classList.remove("active");
        });
      }
    });
    return true;
  }

  const timer = setInterval(function () {
    if (mountNavLink()) clearInterval(timer);
  }, 200);
})();

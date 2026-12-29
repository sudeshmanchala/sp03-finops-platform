/* SP-03 EC2 Schedule Advisor UI — adds sidebar link + 24-hour activity heatmap.
 * Holds NO data: fetches from POST /scheduler on explicit button click and caches result.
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

  function statusChip(status) {
    if (status === "schedule_recommended") return '<span class="chip chip-green"><span class="chip-dot"></span>schedule</span>';
    if (status === "always_active") return '<span class="chip chip-blue"><span class="chip-dot"></span>always_active</span>';
    if (status === "idle_all_day") return '<span class="chip chip-amber"><span class="chip-dot"></span>idle_all_day</span>';
    if (status === "insufficient_data") return '<span class="chip chip-amber"><span class="chip-dot"></span>insufficient_data</span>';
    return '<span class="chip chip-red"><span class="chip-dot"></span>' + esc(status) + "</span>";
  }

  function injectStyles() {
    if (document.getElementById("sc-styles")) return;
    const style = document.createElement("style");
    style.id = "sc-styles";
    style.textContent = [
      "#sc-screen{position:fixed;top:0;right:0;bottom:0;left:220px;z-index:43;background:#f6f7f9;overflow-y:auto;display:none;}",
      "@media(max-width:860px){#sc-screen{left:0;}}",
      "#sc-screen.open{display:block;}",
      ".sc-heatmap{display:flex;gap:2px;align-items:center;margin-top:4px;}",
      ".sc-cell{width:8px;height:18px;border-radius:2px;background:#e4e7ec;}",
      ".sc-cell.active{background:#067647;}",
      ".sc-cell.med{background:#175cd3;}",
      ".sc-axis{display:flex;justify-content:space-between;width:238px;font-size:0.65rem;color:#667085;font-family:var(--font-mono,monospace);margin-top:2px;}",
      ".sc-choice-btn{padding:4px 9px;font-size:0.74rem;font-weight:600;border-radius:6px;border:1px solid #d0d5dd;",
      "background:#fff;color:#344054;cursor:pointer;margin-right:4px;}",
      ".sc-choice-btn.picked-yes{background:#ecfdf3;border-color:#067647;color:#067647;}",
      ".sc-choice-btn.picked-no{background:#fef3f2;border-color:#b42318;color:#b42318;}",
    ].join("");
    document.head.appendChild(style);
  }

  function getApiKey() {
    if (typeof sessionKey === "string" && sessionKey.trim()) return sessionKey.trim();
    const input = document.getElementById("apiKeyInput");
    return input ? input.value.trim() : "";
  }

  function setNavActive(which) {
    ["rs-nav-pipeline", "rs-nav-rightsizing", "sc-nav-scheduler"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) el.classList.toggle("active", id === which);
    });
  }

  function renderHeatmap(hourly, threshold) {
    if (!hourly || hourly.length !== 24) return '<span class="muted" style="font-size:0.76rem;">No 24h data</span>';
    const cells = hourly.map(function (cpu, h) {
      const cls = cpu >= threshold ? "sc-cell active" : "sc-cell";
      return '<span class="' + cls + '" title="' + String(h).padStart(2, "0") + ":00 UTC · CPU " + esc(cpu) + '%"></span>';
    }).join("");
    return '<div class="sc-heatmap">' + cells + '</div><div class="sc-axis"><span>00h</span><span>06h</span><span>12h</span><span>18h</span><span>23h</span></div>';
  }

  function renderReport(data, container) {
    const counts = (data.summary && data.summary.counts) || {};
    const threshold = data.threshold_cpu_pct || 10;
    const rows = (data.instances || []).map(function (r) {
      let actionCell = '<span class="muted" style="font-size:0.76rem;">No schedule</span>';
      if (r.status === "schedule_recommended") {
        const picked = choices[r.instance_id] || "";
        actionCell =
          '<div class="sc-choices" data-id="' + esc(r.instance_id) + '">' +
          '<button type="button" class="sc-choice-btn ' + (picked === "plan" ? "picked-yes" : "") + '" data-choice="plan">' +
          (picked === "plan" ? "✓ Scheduled" : "Plan Schedule") + "</button>" +
          '<button type="button" class="sc-choice-btn ' + (picked === "keep" ? "picked-no" : "") + '" data-choice="keep">' +
          (picked === "keep" ? "24/7 Kept" : "Keep 24/7") + "</button>" +
          "</div>";
      }

      return (
        "<tr>" +
        '<td class="mono"><strong>' + esc(r.instance_id) + "</strong><br><span class='muted' style='font-size:0.74rem;'>" + esc(r.instance_type) + " · env=" + esc(r.env || "missing") + "</span></td>" +
        "<td>" + renderHeatmap(r.hourly_cpu, threshold) + "</td>" +
        '<td class="mono" style="font-size:0.76rem;">Active: <strong>' + esc(r.active_window) + "</strong><br>Off: " + esc(r.off_window) + "</td>" +
        "<td>" + statusChip(r.status) + "</td>" +
        '<td class="num">' + esc(money(r.current_monthly_cost)) + "<br><span class='muted' style='font-size:0.74rem;'>Sched: " + esc(money(r.scheduled_monthly_cost)) + "</span></td>" +
        '<td class="num"><strong>' + esc(money(r.projected_monthly_saving)) + "</strong><br><span class='muted' style='font-size:0.74rem;'>" + esc(r.saving_pct) + "%</span></td>" +
        "<td>" + actionCell + "</td>" +
        "</tr>"
      );
    }).join("");

    container.innerHTML =
      '<div class="surface kpi-strip">' +
      '<div class="kpi-cell"><div class="kpi-label">Schedulable</div><div class="kpi-value num" style="color:#067647;">' + esc(counts.schedule_recommended || 0) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Always active (24/7)</div><div class="kpi-value num" style="color:#175cd3;">' + esc(counts.always_active || 0) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Protected / skipped</div><div class="kpi-value num" style="color:#b42318;">' + esc((counts.not_eligible || 0) + (counts.idle_all_day || 0)) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Off-hours saving (' + esc(data.label) + ')</div><div class="kpi-value num" style="color:#175cd3;">' + esc(money(data.summary && data.summary.total_projected_monthly_saving)) + "/mo</div></div>" +
      "</div>" +
      '<div class="surface" style="margin-bottom:14px;padding:12px 16px;font-size:0.82rem;color:#475467;">' +
      "<strong>" + esc(data.label) + "</strong> — Green bars = active hours (CPU ≥ " + esc(threshold) + "%), gray bars = idle off-hours. " +
      "Hover any hour bar to inspect average CPU % (UTC)." +
      "</div>" +
      '<div class="surface" style="overflow-x:auto;"><table><thead><tr>' +
      "<th>Instance</th><th>24-Hour Activity (UTC)</th><th>Window</th><th>Status</th><th>Cost (24/7 / Sched)</th><th>Saving</th><th>Your Choice</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>";

    container.querySelectorAll(".sc-choice-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const iid = btn.closest(".sc-choices").getAttribute("data-id");
        choices[iid] = btn.getAttribute("data-choice");
        renderReport(data, container);
      });
    });
  }

  async function runScheduler() {
    const body = document.getElementById("sc-body");
    const runBtn = document.getElementById("sc-run");
    if (runBtn) {
      runBtn.disabled = true;
      runBtn.textContent = "Analyzing…";
    }
    body.innerHTML = '<div class="surface" style="padding:28px;text-align:center;color:#667085;">Analyzing 24-hour EC2 activity…</div>';

    const key = getApiKey();
    const src = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    const windowDays = Number((document.getElementById("windowDaysSelect") || {}).value || 30);
    const cacheKey = src + ":" + windowDays;
    const payload = { data_source: src, window_days: windowDays };
    if (src === "aws") {
      payload.aws = {
        region: (document.getElementById("awsRegion") || {}).value || "us-east-1",
        access_key_id: (document.getElementById("awsKey") || {}).value || "",
        secret_access_key: (document.getElementById("awsSecret") || {}).value || ""
      };
    }

    try {
      const res = await fetch("/scheduler", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-API-Key": key },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        body.innerHTML = '<div class="callout callout-red">Failed to load schedule analysis (' + esc(res.status) + "): sign in with a valid API key first.</div>";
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
        runBtn.textContent = "▶ Run Schedule Analysis";
      }
    }
  }

  function openScheduler() {
    const rsScreen = document.getElementById("rs-screen");
    if (rsScreen) rsScreen.classList.remove("open");
    setNavActive("sc-nav-scheduler");
    const screen = document.getElementById("sc-screen");
    const body = document.getElementById("sc-body");
    screen.classList.add("open");
    const src = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    const windowDays = Number((document.getElementById("windowDaysSelect") || {}).value || 30);
    const cacheKey = src + ":" + windowDays;
    if (lastData && lastSource === cacheKey) {
      renderReport(lastData, body);
    } else {
      body.innerHTML =
        '<div class="surface empty-panel">' +
        'Click <strong>▶ Run Schedule Analysis</strong> above to detect active vs. off-hours windows for all EC2 instances (<strong>' + esc(src) + ", " + esc(windowDays) + "d window</strong>)." +
        "</div>";
    }
  }

  function closeScheduler() {
    const screen = document.getElementById("sc-screen");
    if (screen) screen.classList.remove("open");
    setNavActive("rs-nav-pipeline");
  }

  function init() {
    injectStyles();
    if (document.getElementById("sc-nav-scheduler")) return;

    const sidebar = document.getElementById("rs-sidebar");
    if (sidebar) {
      const foot = sidebar.querySelector(".rs-sb-foot");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.id = "sc-nav-scheduler";
      btn.className = "rs-nav-btn";
      btn.textContent = "Schedule Advisor";
      btn.addEventListener("click", openScheduler);
      sidebar.insertBefore(btn, foot || null);

      const rsBtn = document.getElementById("rs-nav-rightsizing");
      if (rsBtn) rsBtn.addEventListener("click", function () {
        document.getElementById("sc-screen").classList.remove("open");
        setNavActive("rs-nav-rightsizing");
      });
      const plBtn = document.getElementById("rs-nav-pipeline");
      if (plBtn) plBtn.addEventListener("click", closeScheduler);
    }

    const screen = document.createElement("div");
    screen.id = "sc-screen";
    screen.innerHTML =
      '<div class="rs-bar">' +
      '<div class="brand"><span>EC2 Schedule Advisor</span><span class="chip chip-blue">Projected, advice only</span></div>' +
      '<div style="display:flex;gap:8px;align-items:center;">' +
      '<button type="button" class="btn btn-primary btn-sm" id="sc-run">▶ Run Schedule Analysis</button>' +
      '<button type="button" class="btn btn-secondary btn-sm" id="sc-close">← Back to Pipeline</button>' +
      "</div>" +
      "</div>" +
      '<div class="rs-wrap" id="sc-body"></div>';
    document.body.appendChild(screen);

    document.getElementById("sc-run").addEventListener("click", runScheduler);
    document.getElementById("sc-close").addEventListener("click", closeScheduler);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    setTimeout(init, 0);
  }
})();

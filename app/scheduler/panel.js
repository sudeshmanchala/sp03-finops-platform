/* SP-03 EC2 Schedule Advisor UI — persistent decisions, Scheduled (N) view, & Manager Email.
 * Holds NO fixture data: persists Plan Schedule / Keep 24/7 via /scheduler/decisions.
 * Escapes every displayed value to prevent XSS from untrusted metadata.
 */
(function () {
  "use strict";

  let choices = {};
  let savedList = [];
  let triggerLogs = [];
  let lastData = null;
  let lastSource = "";

  async function refreshTriggerLogs() {
    try {
      const res = await fetch("/scheduler/trigger-logs", { headers: authHdrs() });
      if (!res.ok) return;
      const data = await res.json();
      triggerLogs = data.logs || [];
    } catch (_) {}
  }

  async function toggleTrigger(instanceId, enabled, timeVal, tzVal) {
    const res = await fetch("/scheduler/decisions/" + encodeURIComponent(instanceId) + "/trigger", {
      method: "POST",
      headers: authHdrs({ "Content-Type": "application/json" }),
      body: JSON.stringify({ enabled: enabled, trigger_time: timeVal, tz: tzVal })
    });
    if (!res.ok) {
      alert("Trigger error: " + (await res.text()));
      return;
    }
    await refreshDecisions();
    await refreshTriggerLogs();
    renderScheduledView();
  }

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
      ".sc-axis{display:flex;justify-content:space-between;width:238px;font-size:0.65rem;color:#667085;font-family:var(--font-mono,monospace);margin-top:2px;}",
      ".sc-choice-btn{padding:4px 9px;font-size:0.74rem;font-weight:600;border-radius:6px;border:1px solid #d0d5dd;",
      "background:#fff;color:#344054;cursor:pointer;margin-right:4px;margin-bottom:3px;}",
      ".sc-choice-btn.picked-yes{background:#ecfdf3;border-color:#067647;color:#067647;}",
      ".sc-choice-btn.picked-no{background:#fef3f2;border-color:#b42318;color:#b42318;}",
      ".sc-notify-box{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:12px;}",
      ".sc-notify-box input{max-width:300px;height:34px;}",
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

  function authHdrs(extra) {
    if (typeof getAuthHeaders === "function") return getAuthHeaders(extra || {});
    return Object.assign({ "X-API-Key": getApiKey() }, extra || {});
  }

  async function refreshDecisions() {
    try {
      const res = await fetch("/scheduler/decisions", { headers: authHdrs() });
      if (!res.ok) return;
      const data = await res.json();
      savedList = data.decisions || [];
      choices = {};
      savedList.forEach(function (d) { choices[d.instance_id] = d.decision; });
      const btn = document.getElementById("sc-scheduled-btn");
      if (btn) btn.textContent = "Scheduled (" + (data.planned_count || 0) + ")";
    } catch (_) {
      // ignore transient errors
    }
  }

  async function saveDecision(row, decision, container, data) {
    const key = getApiKey();
    const res = await fetch("/scheduler/decisions", {
      method: "POST",
      headers: authHdrs({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        instance_id: row.instance_id,
        decision: decision,
        instance_type: row.instance_type,
        env: row.env,
        owner: row.owner,
        active_window: row.active_window,
        off_window: row.off_window,
        projected_monthly_saving: row.projected_monthly_saving
      })
    });
    if (!res.ok) {
      alert("Could not save decision: " + (await res.text()));
      return;
    }
    await refreshDecisions();
    renderReport(data, container);
  }

  async function removeDecision(instanceId) {
    const key = getApiKey();
    await fetch("/scheduler/decisions/" + encodeURIComponent(instanceId), {
      method: "DELETE",
      headers: authHdrs()
    });
    await refreshDecisions();
    renderScheduledView();
  }

  async function notifyManager() {
    const emailEl = document.getElementById("sc-manager-email");
    const statusEl = document.getElementById("sc-notify-result");
    const recipient = emailEl ? emailEl.value.trim() : "";
    if (statusEl) statusEl.innerHTML = '<span class="muted">Sending notification…</span>';

    const res = await fetch("/scheduler/notify-manager", {
      method: "POST",
      headers: authHdrs({ "Content-Type": "application/json" }),
      body: JSON.stringify({ recipient: recipient || null })
    });
    const out = await res.json();
    if (!res.ok) {
      if (statusEl) statusEl.innerHTML = '<div class="callout callout-red">' + esc(out.detail || "Failed") + "</div>";
      return;
    }
    const cls = out.sent ? "callout-green" : "callout-amber";
    if (statusEl) {
      statusEl.innerHTML =
        '<div class="callout ' + cls + '" style="flex-direction:column;align-items:flex-start;">' +
        "<div><strong>" + esc(out.sent ? "Email sent!" : "Dry-run preview (SMTP not set in .env)") + "</strong> — " + esc(out.note) + "</div>" +
        '<div style="font-size:0.78rem;"><strong>To:</strong> ' + esc(out.recipient) + " · <strong>Subject:</strong> " + esc(out.subject) + "</div>" +
        '<pre class="audit-log" style="width:100%;margin-top:6px;">' + esc(out.body) + "</pre>" +
        "</div>";
    }
  }

  function renderScheduledView() {
    const body = document.getElementById("sc-body");
    const planned = savedList.filter(function (d) { return d.decision === "plan"; });
    const kept = savedList.filter(function (d) { return d.decision === "keep"; });
    const totalSaving = planned.reduce(function (s, r) { return s + Number(r.projected_monthly_saving || 0); }, 0);
    const activeTriggers = planned.filter(function (r) { return r.trigger_enabled; }).length;
    const defaultTimes = ["12:30", "13:00", "13:30"];

    const buildRows = function (items, withTrigger) {
      if (!items.length) return '<tr><td colspan="7" class="muted" style="text-align:center;padding:18px;">None saved yet.</td></tr>';
      return items.map(function (r, idx) {
        const defTime = defaultTimes[idx] || "17:00";
        const utcLabel = r.trigger_time_utc ? "UTC " + esc(r.trigger_time_utc) : "Off";
        const triggerCell = withTrigger
          ? '<div style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">' +
            '<input type="text" class="sc-trig-time" data-id="' + esc(r.instance_id) + '" value="' + esc(defTime) + '" style="width:68px;height:28px;font-size:0.76rem;padding:0 6px;" title="24h HH:MM" />' +
            '<button type="button" class="sc-choice-btn ' + (r.trigger_enabled ? "picked-yes" : "") + ' sc-trig-btn" data-id="' + esc(r.instance_id) + '" data-enabled="' + (r.trigger_enabled ? "1" : "0") + '">' +
            (r.trigger_enabled ? "ON (" + utcLabel + ")" : "Enable Trigger") + "</button></div>"
          : '<span class="muted" style="font-size:0.75rem;">—</span>';
        return (
          "<tr>" +
          '<td class="mono"><strong>' + esc(r.instance_id) + "</strong><br><span class='muted' style='font-size:0.74rem;'>" + esc(r.instance_type) + " · env=" + esc(r.env || "missing") + "</span></td>" +
          '<td class="mono" style="font-size:0.78rem;">' + esc(r.active_window) + "</td>" +
          '<td class="mono" style="font-size:0.78rem;"><strong>' + esc(r.off_window) + "</strong></td>" +
          '<td class="num"><strong>' + esc(money(r.projected_monthly_saving)) + "</strong></td>" +
          "<td>" + triggerCell + "</td>" +
          '<td style="font-size:0.76rem;">' + esc(r.decided_by) + "<br><span class='muted mono'>" + esc(r.decided_at_utc) + "</span></td>" +
          '<td><button type="button" class="btn btn-secondary btn-sm sc-del-btn" data-id="' + esc(r.instance_id) + '">Remove</button></td>' +
          "</tr>"
        );
      }).join("");
    };

    const trigLogText = triggerLogs.length
      ? triggerLogs.map(function (l) {
          return "[" + l.timestamp_utc + "] " + l.instance_id + " -> " + l.recipient + " (" + l.mode + ", sent=" + l.sent + ") " + l.subject;
        }).join("\n")
      : "No automatic triggers have fired yet in this server session.";

    body.innerHTML =
      '<div class="surface kpi-strip">' +
      '<div class="kpi-cell"><div class="kpi-label">Scheduled (Plan Schedule)</div><div class="kpi-value num" style="color:#067647;">' + esc(planned.length) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Active Triggers</div><div class="kpi-value num" style="color:#175cd3;">' + esc(activeTriggers) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Total planned saving</div><div class="kpi-value num" style="color:#175cd3;">' + esc(money(totalSaving)) + "/mo</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Alert Recipient</div><div class="kpi-value" style="font-size:0.9rem;margin-top:11px;">Your account email</div></div>' +
      "</div>" +
      '<div class="surface" style="padding:14px 20px;margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">' +
      '<div style="font-size:0.83rem;color:#475467;">Enable a daily <strong>IST trigger</strong> (e.g., <code>12:30</code>, <code>13:00</code>, <code>13:30</code>) on any row below. Emails send automatically once per day to your signed-in account email.</div>' +
      '<button type="button" class="btn btn-primary btn-sm" id="sc-send-mail">Send Test Email Now</button>' +
      "</div>" +
      '<div id="sc-notify-result" style="margin-bottom:12px;"></div>' +
      '<div class="surface" style="overflow-x:auto;margin-bottom:16px;"><div class="inspector-head"><h2>Scheduled for Off-Hours Stop (' + esc(planned.length) + ")</h2></div>" +
      "<table><thead><tr><th>Instance</th><th>Active Window</th><th>Stop Window</th><th>Projected Saving</th><th>Auto Reminder (IST)</th><th>Saved By</th><th></th></tr></thead><tbody>" +
      buildRows(planned, true) + "</tbody></table></div>" +
      '<div class="surface" style="overflow-x:auto;margin-bottom:16px;"><div class="inspector-head"><h2>Kept 24/7 (' + esc(kept.length) + ")</h2></div>" +
      "<table><thead><tr><th>Instance</th><th>Active Window</th><th>Stop Window</th><th>Projected Saving</th><th>Reminder</th><th>Saved By</th><th></th></tr></thead><tbody>" +
      buildRows(kept, false) + "</tbody></table></div>" +
      '<div class="surface" style="padding:14px 20px;"><div class="kpi-label" style="margin-bottom:8px;">Automatic Trigger Log</div><pre class="audit-log">' + esc(trigLogText) + "</pre></div>";

    const sendBtn = document.getElementById("sc-send-mail");
    if (sendBtn) sendBtn.addEventListener("click", notifyManager);
    body.querySelectorAll(".sc-del-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        removeDecision(btn.getAttribute("data-id"));
      });
    });
    body.querySelectorAll(".sc-trig-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const iid = btn.getAttribute("data-id");
        const isCurrentlyOn = btn.getAttribute("data-enabled") === "1";
        const timeInput = body.querySelector('.sc-trig-time[data-id="' + iid + '"]');
        const timeVal = timeInput ? timeInput.value.trim() : "12:30";
        toggleTrigger(iid, !isCurrentlyOn, timeVal, "IST");
      });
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
    const byId = {};
    (data.instances || []).forEach(function (r) { byId[r.instance_id] = r; });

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
      "Selections are saved to PostgreSQL and appear under <strong>Scheduled</strong> above." +
      "</div>" +
      '<div class="surface" style="overflow-x:auto;"><table><thead><tr>' +
      "<th>Instance</th><th>24-Hour Activity (UTC)</th><th>Window</th><th>Status</th><th>Cost (24/7 / Sched)</th><th>Saving</th><th>Your Choice</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>";

    container.querySelectorAll(".sc-choice-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const iid = btn.closest(".sc-choices").getAttribute("data-id");
        const row = byId[iid];
        if (row) saveDecision(row, btn.getAttribute("data-choice"), container, data);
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
      await refreshDecisions();
      const res = await fetch("/scheduler", {
        method: "POST",
        headers: authHdrs({ "Content-Type": "application/json" }),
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

  async function openScheduledList() {
    await refreshDecisions();
    await refreshTriggerLogs();
    renderScheduledView();
  }

  async function openScheduler() {
    const rsScreen = document.getElementById("rs-screen");
    if (rsScreen) rsScreen.classList.remove("open");
    setNavActive("sc-nav-scheduler");
    const screen = document.getElementById("sc-screen");
    const body = document.getElementById("sc-body");
    screen.classList.add("open");
    await refreshDecisions();
    const src = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    const windowDays = Number((document.getElementById("windowDaysSelect") || {}).value || 30);
    const cacheKey = src + ":" + windowDays;
    if (lastData && lastSource === cacheKey) {
      renderReport(lastData, body);
    } else {
      body.innerHTML =
        '<div class="surface empty-panel">' +
        'Click <strong>▶ Run Schedule Analysis</strong> above to detect active vs. off-hours windows (<strong>' + esc(src) + ", " + esc(windowDays) + "d window</strong>)." +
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
      '<button type="button" class="btn btn-secondary btn-sm" id="sc-scheduled-btn">Scheduled (0)</button>' +
      '<button type="button" class="btn btn-secondary btn-sm" id="sc-close">← Back to Pipeline</button>' +
      "</div>" +
      "</div>" +
      '<div class="rs-wrap" id="sc-body"></div>';
    document.body.appendChild(screen);

    document.getElementById("sc-run").addEventListener("click", runScheduler);
    document.getElementById("sc-scheduled-btn").addEventListener("click", openScheduledList);
    document.getElementById("sc-close").addEventListener("click", closeScheduler);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    setTimeout(init, 0);
  }
})();

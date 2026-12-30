/* SP-03 EC2 Schedule Advisor UI — persistent decisions, Scheduled (N) view, & Manager Email.
 * Holds NO fixture data: persists Plan Schedule / Keep 24/7 via /scheduler/decisions.
 * Escapes every displayed value to prevent XSS from untrusted metadata.
 */
(function () {
  "use strict";

  let choices = {};
  let savedList = [];
  let triggerLogs = [];
  let recipientEmail = "";
  let emailSandbox = false;
  let resendKeyConfigured = false;
  let resendKeyMasked = "";
  let showKeyForm = false;
  let emailConfigNotice = "";
  let lastData = null;
  let lastSource = "";

  function utcToIstHhmm(utcHhmm) {
    if (!utcHhmm || !/^\d{2}:\d{2}$/.test(utcHhmm)) return "";
    const parts = utcHhmm.split(":");
    const total = (Number(parts[0]) * 60 + Number(parts[1]) + 330) % (24 * 60);
    return String(Math.floor(total / 60)).padStart(2, "0") + ":" + String(total % 60).padStart(2, "0");
  }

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
      recipientEmail = data.recipient_email || "";
      emailSandbox = Boolean(data.email_sandbox);
      resendKeyConfigured = Boolean(data.resend_key_configured);
      resendKeyMasked = data.resend_key_masked || "";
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

  async function saveResendKey() {
    const input = document.getElementById("sc-resend-key-input");
    const msgEl = document.getElementById("sc-key-msg");
    const key = input ? input.value.trim() : "";
    if (!key) {
      if (msgEl) msgEl.innerHTML = '<span style="color:#b42318;">Please paste your Resend API key first.</span>';
      return;
    }
    if (msgEl) msgEl.innerHTML = '<span class="muted">Saving API key…</span>';
    const res = await fetch("/scheduler/email-config", {
      method: "POST",
      headers: authHdrs({ "Content-Type": "application/json" }),
      body: JSON.stringify({ resend_api_key: key })
    });
    const out = await res.json();
    if (!res.ok) {
      if (msgEl) msgEl.innerHTML = '<span style="color:#b42318;">' + esc(out.detail || "Could not save key") + "</span>";
      return;
    }
    showKeyForm = false;
    emailConfigNotice = out.message || "Resend API key saved.";
    await refreshDecisions();
    renderScheduledView();
  }

  async function removeResendKey() {
    await fetch("/scheduler/email-config", { method: "DELETE", headers: authHdrs() });
    emailConfigNotice = "";
    showKeyForm = true;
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
        const defTime = utcToIstHhmm(r.trigger_time_utc) || defaultTimes[idx] || "17:00";
        const utcLabel = r.trigger_time_utc ? "UTC " + esc(r.trigger_time_utc) : "Off";
        const triggerCell = withTrigger
          ? '<div style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">' +
            '<span class="chip ' + (r.trigger_enabled ? "chip-green" : "chip-amber") + '" style="font-size:0.72rem;">' +
            (r.trigger_enabled ? "Auto ON · " + esc(defTime) + " IST (" + utcLabel + ")" : "OFF") + "</span>" +
            '<input type="text" class="sc-trig-time" data-id="' + esc(r.instance_id) + '" value="' + esc(defTime) + '" style="width:62px;height:26px;font-size:0.74rem;padding:0 6px;" title="Override IST 24h HH:MM" />' +
            '<button type="button" class="sc-choice-btn sc-trig-save" data-id="' + esc(r.instance_id) + '" style="margin:0;padding:3px 8px;">Save</button>' +
            '<button type="button" class="sc-choice-btn ' + (r.trigger_enabled ? "picked-no" : "picked-yes") + ' sc-trig-btn" data-id="' + esc(r.instance_id) + '" data-enabled="' + (r.trigger_enabled ? "1" : "0") + '" style="margin:0;padding:3px 8px;">' +
            (r.trigger_enabled ? "Turn Off" : "Turn On") + "</button></div>"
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
          const base = "[" + l.timestamp_utc + "] " + l.instance_id + " -> " + l.recipient + " (" + l.mode + ", sent=" + l.sent + ") " + l.subject;
          return l.sent ? base : base + (l.note ? "\n  Reason: " + l.note : "");
        }).join("\n")
      : "No automatic triggers have fired yet in this server session.";

    const sandboxNotice = emailSandbox && !resendKeyConfigured
      ? '<div class="callout callout-amber" style="margin-bottom:12px;"><div><strong>Configure your own Resend API key below</strong> so trigger emails deliver directly to <code>' + esc(recipientEmail || "your login email") + '</code> (free: 100 emails/day).</div></div>'
      : "";

    const shouldExpandConfig = !resendKeyConfigured || showKeyForm;
    const savedFlash = emailConfigNotice
      ? '<div class="callout callout-green" style="margin-bottom:12px;"><div><strong>Trigger Ready!</strong> ' + esc(emailConfigNotice) + "</div></div>"
      : "";

    const configCard = shouldExpandConfig
      ? '<div class="surface" style="padding:18px 20px;margin-bottom:16px;border:1px solid #d0d5dd;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">' +
        '<h3 style="margin:0;font-size:0.98rem;">Configure Email Trigger (One-Time Setup)</h3>' +
        (resendKeyConfigured ? '<button type="button" class="btn btn-secondary btn-sm" id="sc-hide-key-form">Cancel</button>' : "") +
        "</div>" +
        '<ol style="margin:0 0 12px 18px;padding:0;font-size:0.84rem;line-height:1.7;color:#344054;">' +
        '<li>Go to <a href="https://resend.com" target="_blank" rel="noopener noreferrer"><strong>resend.com</strong></a></li>' +
        '<li>Log in with the same email: <code>' + esc(recipientEmail || "your login email") + "</code></li>" +
        "<li>Go to <strong>API Keys</strong> and create/get an API key</li>" +
        "<li>Paste that key below and click <strong>Save API Key</strong></li>" +
        "</ol>" +
        '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">' +
        '<input type="password" id="sc-resend-key-input" placeholder="re_..." style="flex:1;min-width:240px;max-width:380px;height:36px;padding:0 10px;border:1px solid #d0d5dd;border-radius:6px;font-family:var(--font-mono,monospace);font-size:0.82rem;" />' +
        '<button type="button" class="btn btn-primary btn-sm" id="sc-save-key-btn">Save API Key</button>' +
        "</div>" +
        '<div id="sc-key-msg" style="font-size:0.78rem;margin-top:8px;">After saving, any EC2 instance in <strong>Scheduled</strong> will automatically send reminder emails to <code>' + esc(recipientEmail || "your login email") + "</code>.</div>" +
        "</div>"
      : '<div class="surface" style="padding:12px 20px;margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">' +
        '<div style="font-size:0.83rem;color:#067647;"><strong>Email Trigger Configured</strong> — Using your Resend API key (<code>' + esc(resendKeyMasked) + '</code>) to email <code>' + esc(recipientEmail) + "</code>.</div>" +
        '<div style="display:flex;gap:6px;">' +
        '<button type="button" class="btn btn-secondary btn-sm" id="sc-change-key-btn">Change Key</button>' +
        '<button type="button" class="btn btn-secondary btn-sm" id="sc-remove-key-btn">Remove</button>' +
        "</div></div>";

    body.innerHTML =
      '<div class="surface kpi-strip">' +
      '<div class="kpi-cell"><div class="kpi-label">Scheduled (Plan Schedule)</div><div class="kpi-value num" style="color:#067647;">' + esc(planned.length) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Active Triggers</div><div class="kpi-value num" style="color:#175cd3;">' + esc(activeTriggers) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Total planned saving</div><div class="kpi-value num" style="color:#175cd3;">' + esc(money(totalSaving)) + "/mo</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Alert Recipient</div><div class="kpi-value mono" style="font-size:0.82rem;margin-top:11px;word-break:break-all;">' + esc(recipientEmail || "Your account email") + "</div></div>" +
      "</div>" +
      savedFlash +
      sandboxNotice +
      configCard +
      '<div class="surface" style="padding:14px 20px;margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">' +
      '<div style="font-size:0.83rem;color:#475467;">Saving <strong>Plan Schedule</strong> automatically enables a daily trigger at the instance&apos;s stop-window start time. You can override the <strong>IST trigger time</strong> (24h, e.g., <code>13:00</code>) below. Emails send once per UTC day to <code>' + esc(recipientEmail || "your login email") + '</code>.</div>' +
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
    const saveKeyBtn = document.getElementById("sc-save-key-btn");
    if (saveKeyBtn) saveKeyBtn.addEventListener("click", saveResendKey);
    const changeKeyBtn = document.getElementById("sc-change-key-btn");
    if (changeKeyBtn) changeKeyBtn.addEventListener("click", function () { showKeyForm = true; renderScheduledView(); });
    const hideKeyBtn = document.getElementById("sc-hide-key-form");
    if (hideKeyBtn) hideKeyBtn.addEventListener("click", function () { showKeyForm = false; renderScheduledView(); });
    const removeKeyBtn = document.getElementById("sc-remove-key-btn");
    if (removeKeyBtn) removeKeyBtn.addEventListener("click", removeResendKey);
    body.querySelectorAll(".sc-del-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        removeDecision(btn.getAttribute("data-id"));
      });
    });
    body.querySelectorAll(".sc-trig-save").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const iid = btn.getAttribute("data-id");
        const timeInput = body.querySelector('.sc-trig-time[data-id="' + iid + '"]');
        const timeVal = timeInput ? timeInput.value.trim() : "12:30";
        toggleTrigger(iid, true, timeVal, "IST");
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

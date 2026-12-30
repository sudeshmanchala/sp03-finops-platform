/* SP-03 EBS Storage Optimizer UI — isolated advice-only screen.
 * Lists unattached volumes & gp2 -> gp3 migration candidates.
 * Holds NO fixture data and escapes every displayed value.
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
    if (status === "unattached_delete") return '<span class="chip chip-red"><span class="chip-dot"></span>unattached</span>';
    if (status === "gp2_to_gp3") return '<span class="chip chip-green"><span class="chip-dot"></span>gp2 -&gt; gp3</span>';
    if (status === "gp2_to_gp3_review") return '<span class="chip chip-blue"><span class="chip-dot"></span>gp2 -&gt; gp3 (prod)</span>';
    if (status === "io_to_gp3" || status === "io_to_gp3_review") return '<span class="chip chip-green"><span class="chip-dot"></span>io -&gt; gp3</span>';
    if (status === "st1_to_sc1") return '<span class="chip chip-green"><span class="chip-dot"></span>st1 -&gt; sc1</span>';
    if (status === "missing_owner") return '<span class="chip chip-amber"><span class="chip-dot"></span>missing_owner</span>';
    if (status === "optimal") return '<span class="chip chip-green"><span class="chip-dot"></span>optimal</span>';
    return '<span class="chip chip-amber"><span class="chip-dot"></span>' + esc(status) + "</span>";
  }

  function authHdrs(extra) {
    if (typeof getAuthHeaders === "function") return getAuthHeaders(extra || {});
    const input = document.getElementById("apiKeyInput");
    const key = (typeof sessionKey === "string" && sessionKey.trim()) ? sessionKey.trim() : (input ? input.value.trim() : "");
    return Object.assign({ "X-API-Key": key }, extra || {});
  }

  function setNavActive(which) {
    ["rs-nav-pipeline", "rs-nav-rightsizing", "sc-nav-scheduler", "st-nav-storage"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) el.classList.toggle("active", id === which);
    });
  }

  function injectStyles() {
    if (document.getElementById("st-styles")) return;
    const style = document.createElement("style");
    style.id = "st-styles";
    style.textContent = "#st-screen{position:fixed;top:0;right:0;bottom:0;left:220px;z-index:44;background:#f6f7f9;overflow-y:auto;display:none;}@media(max-width:860px){#st-screen{left:0;}}#st-screen.open{display:block;}";
    document.head.appendChild(style);
  }

  function renderReport(data, body) {
    const s = data.summary;
    const rowsHtml = data.volumes.map(function (v) {
      const attachLabel = v.attached_instance_id ? esc(v.attached_instance_id) : "Unattached";
      const encLabel = v.encrypted ? "Encrypted" : "Unencrypted";
      return (
        "<tr>" +
        '<td class="mono"><strong>' + esc(v.volume_id) + "</strong><br><span class='muted' style='font-size:0.74rem;'>" + esc(v.size_gb) + " GB · " + esc(encLabel) + "</span></td>" +
        '<td class="mono">' + esc(v.volume_type) + " -&gt; <strong>" + esc(v.target_type) + "</strong></td>" +
        '<td style="font-size:0.78rem;">' + attachLabel + "<br><span class='muted mono'>env=" + esc(v.env || "missing") + " · owner=" + esc(v.owner || "missing") + "</span></td>" +
        "<td>" + statusChip(v.status) + "</td>" +
        '<td class="num">' + esc(money(v.current_monthly_cost)) + "</td>" +
        '<td class="num">' + esc(money(v.projected_monthly_cost)) + "</td>" +
        '<td class="num"><strong>' + esc(money(v.projected_monthly_saving)) + "</strong></td>" +
        '<td style="font-size:0.79rem;max-width:280px;"><strong>' + esc(v.recommendation) + "</strong><br><span class='muted'>" + esc(v.reason) + "</span></td>" +
        "</tr>"
      );
    }).join("");

    body.innerHTML =
      '<div class="surface kpi-strip">' +
      '<div class="kpi-cell"><div class="kpi-label">Total Volumes</div><div class="kpi-value num">' + esc(s.total_volumes) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Unattached Disks</div><div class="kpi-value num" style="color:#b42318;">' + esc(s.counts.unattached_delete) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">gp2 -&gt; gp3 Candidates</div><div class="kpi-value num" style="color:#067647;">' + esc(s.counts.gp2_to_gp3) + "</div></div>" +
      '<div class="kpi-cell"><div class="kpi-label">Projected Saving</div><div class="kpi-value num" style="color:#175cd3;">' + esc(money(s.total_projected_monthly_saving)) + "/mo</div></div>" +
      "</div>" +
      '<div class="callout callout-amber" style="margin-bottom:16px;"><div><strong>' + esc(data.label) + ":</strong> Stopping an idle EC2 stops compute charges, but attached EBS volumes keep billing. This advisor never deletes or modifies any volume automatically.</div></div>" +
      '<div class="surface" style="overflow-x:auto;"><div class="inspector-head"><h2>EBS Volume Analysis (' + esc(data.data_source) + ")</h2></div>" +
      "<table><thead><tr><th>Volume</th><th>Type</th><th>Attachment &amp; Tags</th><th>Status</th><th>Current/mo</th><th>Projected/mo</th><th>Saving/mo</th><th>Recommendation</th></tr></thead><tbody>" +
      rowsHtml + "</tbody></table></div>";
  }

  async function runAnalysis() {
    const body = document.getElementById("st-body");
    const runBtn = document.getElementById("st-run-btn");
    if (!body) return;
    if (runBtn) {
      runBtn.disabled = true;
      runBtn.textContent = "Scanning…";
    }
    body.innerHTML = '<div class="surface empty-panel">Scanning EBS volumes…</div>';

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
      const res = await fetch("/storage-opt", {
        method: "POST",
        headers: authHdrs({ "Content-Type": "application/json" }),
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        body.innerHTML = '<div class="callout callout-red">Failed to scan EBS volumes (' + esc(res.status) + "): " + esc(await res.text()) + "</div>";
        return;
      }
      lastData = await res.json();
      lastSource = src;
      renderReport(lastData, body);
    } catch (err) {
      body.innerHTML = '<div class="callout callout-red">Error: ' + esc(err.message) + "</div>";
    } finally {
      if (runBtn) {
        runBtn.disabled = false;
        runBtn.innerHTML = "&#9654; Run Storage Scan";
      }
    }
  }

  function ensureScreen() {
    if (document.getElementById("st-screen")) return;
    injectStyles();
    const scr = document.createElement("div");
    scr.id = "st-screen";
    scr.innerHTML =
      '<div class="app-nav">' +
      '<div class="brand"><span>EBS Storage Optimizer</span><span class="brand-sep">/</span><span class="brand-sub">Projected, advice only</span></div>' +
      '<div class="nav-actions">' +
      '<button type="button" class="btn btn-primary btn-sm" id="st-run-btn">&#9654; Run Storage Scan</button>' +
      "</div></div>" +
      '<div class="container" id="st-body">' +
      '<div class="surface empty-panel">Click <strong>Run Storage Scan</strong> to find unattached disks and <code>gp2 -&gt; gp3</code> migration savings.</div>' +
      "</div>";
    document.body.appendChild(scr);
    document.getElementById("st-run-btn").addEventListener("click", runAnalysis);
  }

  function openScreen() {
    ensureScreen();
    ["rs-screen", "sc-screen"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) el.classList.remove("open");
    });
    document.getElementById("st-screen").classList.add("open");
    setNavActive("st-nav-storage");
    const curSrc = (typeof selectedSource === "string" && selectedSource) ? selectedSource : "fixture";
    if (lastData && lastSource === curSrc) {
      renderReport(lastData, document.getElementById("st-body"));
    } else {
      document.getElementById("st-body").innerHTML =
        '<div class="surface empty-panel">Click <strong>Run Storage Scan</strong> to scan ' +
        (curSrc === "aws" ? "your <strong>live AWS EBS volumes</strong>" : "the <strong>fixture EBS volumes</strong>") +
        " for unattached disks and <code>gp2 -&gt; gp3</code> savings.</div>";
    }
  }

  function mountNavLink() {
    const sidebar = document.getElementById("rs-sidebar");
    const schedBtn = document.getElementById("sc-nav-scheduler");
    if (!sidebar || !schedBtn || document.getElementById("st-nav-storage")) return false;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "st-nav-storage";
    btn.className = "rs-nav-btn";
    btn.textContent = "Storage Optimizer";
    btn.addEventListener("click", openScreen);
    schedBtn.insertAdjacentElement("afterend", btn);

    ["rs-nav-pipeline", "rs-nav-rightsizing", "sc-nav-scheduler"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener("click", function () {
          const scr = document.getElementById("st-screen");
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

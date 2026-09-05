const log = document.querySelector("#event-log");

const TRAFFIC_MAX_POINTS = 60;
const trafficHistory = { path_a: [], path_b: [] };
const TRAFFIC_COLORS = { path_a: "#2563eb", path_b: "#f59e0b" };
let dashboardMode = "simulation";
let refreshing = false;
let lastSample = null;

function recordTraffic(paths) {
  for (const name of ["path_a", "path_b"]) {
    const series = trafficHistory[name];
    const pps = paths?.[name]?.pps;
    series.push(typeof pps === "number" && Number.isFinite(pps) ? pps : null);
    if (series.length > TRAFFIC_MAX_POINTS) series.shift();
  }
}

function drawTrafficChart() {
  const canvas = document.querySelector("#traffic-canvas");
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const width = canvas.width, height = canvas.height;
  const left = 48, top = 18, bottom = height - 24;
  const peak = Math.max(10, ...Object.values(trafficHistory).flat().filter(v => v !== null));
  const yMax = peak * 1.15;
  ctx.clearRect(0, 0, width, height);
  ctx.font = "11px system-ui";
  for (let i = 0; i <= 4; i++) {
    const y = top + (bottom - top) * i / 4;
    ctx.strokeStyle = "#e7ecf3";
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(width - 16, y); ctx.stroke();
    ctx.fillStyle = "#64748b";
    ctx.fillText((yMax * (1 - i / 4)).toFixed(0), 4, y);
  }
  for (const name of ["path_a", "path_b"]) {
    const series = trafficHistory[name];
    ctx.strokeStyle = TRAFFIC_COLORS[name]; ctx.lineWidth = 2;
    ctx.beginPath();
    let connected = false;
    series.forEach((value, i) => {
      if (value === null) { connected = false; return; }
      const x = width - 16 - (series.length - 1 - i) * (width - left - 16) / (TRAFFIC_MAX_POINTS - 1);
      const y = bottom - value / yMax * (bottom - top);
      if (connected) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      connected = true;
    });
    ctx.stroke();
  }
  document.querySelector("#traffic-peak").textContent = `peak ${peak.toFixed(0)} pps`;
}

function appendLog(message) {
  const time = new Date().toLocaleTimeString();
  log.textContent = `[${time}] ${message}\n${log.textContent}`;
}

async function jsonFetch(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const contentType = response.headers?.get("content-type") || "";
  let data = null;
  let text = "";
  if (contentType.includes("application/json")) {
    try {
      data = await response.json();
    } catch (_error) {
      data = null;
    }
  } else {
    text = await response.text();
    try {
      data = text ? JSON.parse(text) : null;
    } catch (_error) {
      data = null;
    }
  }
  if (!response.ok) {
    throw new Error(data?.detail || text || response.statusText);
  }
  return data ?? {};
}

async function loadStatus() {
  const data = await jsonFetch("/api/status");
  dashboardMode = data.mode || "simulation";
  document.querySelector("#mode-label").textContent = dashboardMode === "live" ? "LIVE · Linux measurements" : "SIMULATION · synthetic data";
  document.querySelector("#scenario-select").disabled = dashboardMode === "live";
  for (const button of document.querySelectorAll("[data-live-only]")) button.disabled = dashboardMode !== "live";
  document.querySelector("#current-route").textContent = data.service_ip;
  const scenarioSelect = document.querySelector("#scenario-select");
  const strategySelect = document.querySelector("#strategy-select");
  scenarioSelect.innerHTML = data.scenarios.map((name) => `<option>${name}</option>`).join("");
  strategySelect.innerHTML = data.strategies.map((name) => `<option>${name}</option>`).join("");
  document.querySelector("#path-a-iface").textContent = data.paths.path_a.router_iface;
  document.querySelector("#path-a-next-hop").textContent = data.paths.path_a.next_hop;
  document.querySelector("#path-b-iface").textContent = data.paths.path_b.router_iface;
  document.querySelector("#path-b-next-hop").textContent = data.paths.path_b.next_hop;
}

function fmt(value, digits = 2) {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return number.toFixed(digits);
}

function updatePath(prefix, metrics) {
  document.querySelector(`#${prefix}-pps`).textContent = fmt(metrics.pps, 1);
  document.querySelector(`#${prefix}-bps`).textContent = fmt(metrics.bps, 1);
  document.querySelector(`#${prefix}-rtt`).textContent = fmt(metrics.rtt_ms, 1);
  document.querySelector(`#${prefix}-loss`).textContent = fmt(metrics.loss_rate, 3);
  document.querySelector(`#${prefix}-jitter`).textContent = fmt(metrics.jitter_ms, 1);
  document.querySelector(`#${prefix}-throughput`).textContent = fmt(metrics.throughput_mbps, 1);
  renderPrediction(`${prefix}-prediction`, metrics.prediction);
}

async function loadMetrics() {
  const data = await jsonFetch("/api/metrics");
  document.querySelector("#current-route").textContent = data.current_route;
  updatePath("path-a", data.paths.path_a);
  updatePath("path-b", data.paths.path_b);
  const sample = data.updated_at ?? data.step;
  if (sample !== lastSample || data.telemetry_status !== "fresh") {
    recordTraffic(data.paths);
    drawTrafficChart();
    lastSample = sample;
  }
  document.querySelector("#data-status").textContent = `${data.telemetry_status || "missing"} · ${data.source || "no source"}`;
  document.querySelector("#sample-age").textContent = data.updated_at ? `${fmt(Math.max(0, Date.now() / 1000 - data.updated_at), 1)} s ago` : "—";
  document.querySelector("#sources").textContent = dashboardMode === "live"
    ? "Packets: eBPF · RTT/loss: ping · Jitter: RTT deviation proxy · Throughput: active iperf3 probes (includes probe load)"
    : "All displayed path metrics and predictions use a synthetic environment.";
  document.querySelector("#metrics-grid").innerHTML = Object.entries(data.paths)
    .map(([name, metrics]) => `
      <div class="metric-cell">
        <strong>${name}</strong><br>
        pps ${fmt(metrics.pps, 1)}<br>
        bps ${fmt(metrics.bps, 1)}<br>
        RTT ${fmt(metrics.rtt_ms, 1)} ms<br>
        loss ${fmt(metrics.loss_rate, 3)}<br>
        jitter ${fmt(metrics.jitter_ms, 1)} ms<br>
        throughput ${fmt(metrics.throughput_mbps, 1)} Mbps
      </div>
    `)
    .join("");
}

async function loadResults() {
  const data = await jsonFetch("/api/results");
  const body = document.querySelector("#results-table tbody");
  body.innerHTML = data.rows.map((row) => `
    <tr>
      <td>${row.scenario_name}</td>
      <td>${row.strategy}</td>
      <td>${fmt(row.avg_rtt_ms, 1)}</td>
      <td>${fmt(row.loss_rate, 3)}</td>
      <td>${fmt(row.jitter_ms, 1)}</td>
      <td>${fmt(row.throughput_mbps, 1)}</td>
      <td>${row.route_flaps ?? 0}</td>
      <td>${row.sla_violations ?? 0}</td>
    </tr>
  `).join("");
}

function renderPrediction(id, prediction) {
  const element = document.querySelector(`#${id}`);
  if (!prediction) {
    element.textContent = "—";
    return;
  }
  element.textContent =
    `RTT ${fmt(prediction.next_5s_rtt, 1)} ms · ` +
    `loss ${fmt(prediction.next_5s_loss, 3)} · ` +
    `jitter ${fmt(prediction.next_5s_jitter, 1)} ms · ` +
    `${fmt(prediction.next_5s_throughput, 1)} Mbps`;
}

async function loadControl() {
  const data = await jsonFetch("/api/control");
  const status = document.querySelector("#ml-status");
  if (!data || data.enabled !== true) {
    status.textContent = "—";
    status.dataset.state = "off";
    return;
  }
  status.textContent = data.error ? "ERROR" : data.paused ? "PAUSED" : data.mode === "live" ? "MEASURED" : "SIMULATED";
  document.querySelector("#decision-reason").textContent = data.decision?.reason || "—";
  document.querySelector("#control-error").textContent = data.error || "";
  document.querySelector("#strategy-select").value = data.strategy;
  if (data.scenario) document.querySelector("#scenario-select").value = data.scenario;
  document.querySelector("#switch-history").textContent = (data.log || []).map(entry =>
    `${entry.from} → ${entry.to} · ${entry.reason}`).join("\n") || "No confirmed switches";
  status.dataset.state = data.error ? "error" : data.paused ? "off" : "on";
  document.querySelector("#ml-route").textContent = data.current_route;
  document.querySelector("#ml-strategy").textContent = data.strategy;
  renderPrediction("ml-pred-a-body", data.paths?.path_a?.prediction);
  renderPrediction("ml-pred-b-body", data.paths?.path_b?.prediction);
}

async function postControl(url, body) {
  return jsonFetch(url, { method: "POST", body: body ? JSON.stringify(body) : undefined });
}

async function refreshDashboard() {
  if (refreshing) return;
  refreshing = true;
  try { await Promise.all([loadMetrics(), loadControl()]); }
  finally { refreshing = false; }
}

document.addEventListener("click", async (event) => {
  const action = event.target?.dataset?.action;
  if (!action) return;

  try {
    if (action === "resume" || action === "pause") {
      await postControl(`/api/control/${action}`);
      await loadControl();
    }
    if (action === "force-a") {
      await jsonFetch("/api/route/force", { method: "POST", body: JSON.stringify({ path: "path_a" }) });
      appendLog("forced route to path A");
      await Promise.all([loadMetrics(), loadControl()]);
    }
    if (action === "force-b") {
      await jsonFetch("/api/route/force", { method: "POST", body: JSON.stringify({ path: "path_b" }) });
      appendLog("forced route to path B");
      await Promise.all([loadMetrics(), loadControl()]);
    }
    if (action === "impair-a") {
      await postControl("/api/control/degrade");
      appendLog("degraded path A");
      await Promise.all([loadMetrics(), loadControl()]);
    }
    if (action === "recover-a") {
      await postControl("/api/control/recover");
      appendLog("recovered path A");
      await Promise.all([loadMetrics(), loadControl()]);
    }
    if (action === "iperf-start") {
      await jsonFetch("/api/iperf/start", { method: "POST" });
      appendLog("started iperf3 server");
    }
    if (action === "iperf-stop") {
      await jsonFetch("/api/iperf/stop", { method: "POST" });
      appendLog("stopped iperf3 server");
    }
    if (action === "iperf-probe") {
      const result = await jsonFetch("/api/iperf/probe", { method: "POST", body: JSON.stringify({ seconds: 3 }) });
      document.querySelector("#iperf-throughput").textContent = `${fmt(result.throughput_mbps, 2)} Mbps`;
      document.querySelector("#iperf-retransmits").textContent = ` retransmits ${result.retransmits}`;
      appendLog(`iperf3 probe ${fmt(result.throughput_mbps, 2)} Mbps`);
    }
    if (action === "custom-add") {
      await jsonFetch("/api/route/custom", {
        method: "POST",
        body: JSON.stringify({
          destination_cidr: document.querySelector("#custom-prefix").value,
          path: document.querySelector("#custom-path").value,
        }),
      });
      appendLog("added or replaced custom route");
      await loadMetrics();
    }
    if (action === "custom-delete") {
      await jsonFetch("/api/route/custom", {
        method: "DELETE",
        body: JSON.stringify({ destination_cidr: document.querySelector("#custom-prefix").value }),
      });
      appendLog("deleted custom route");
      await loadMetrics();
    }
  } catch (error) {
    appendLog(`error: ${error.message}`);
  }
});

document.addEventListener("change", async (event) => {
  const id = event.target?.id;
  try {
    if (id === "strategy-select") {
      await postControl("/api/control/strategy", { strategy: event.target.value });
      appendLog(`strategy → ${event.target.value}`);
      await loadControl();
    }
    if (id === "scenario-select") {
      await postControl("/api/control/scenario", { scenario: event.target.value });
      appendLog(`scenario → ${event.target.value}`);
      await loadControl();
    }
  } catch (error) {
    appendLog(`control error: ${error.message}`);
  }
});

loadStatus().catch((error) => appendLog(`status error: ${error.message}`));
loadResults().catch((error) => appendLog(`results error: ${error.message}`));
refreshDashboard().catch((error) => appendLog(`refresh error: ${error.message}`));
setInterval(() => refreshDashboard().catch((error) => appendLog(`refresh error: ${error.message}`)), 1000);

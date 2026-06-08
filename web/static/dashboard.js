const log = document.querySelector("#event-log");

const TRAFFIC_MAX_POINTS = 60;
const trafficHistory = { path_a: [], path_b: [] };
const TRAFFIC_COLORS = { path_a: "#2563eb", path_b: "#f59e0b" };
const TRAFFIC_FILLS = { path_a: "rgba(37, 99, 235, 0.14)", path_b: "rgba(245, 158, 11, 0.16)" };

function recordTraffic(paths) {
  for (const name of ["path_a", "path_b"]) {
    const series = trafficHistory[name];
    const pps = Number(paths?.[name]?.pps);
    series.push(Number.isFinite(pps) ? pps : 0);
    if (series.length > TRAFFIC_MAX_POINTS) series.shift();
  }
}

function drawTrafficChart() {
  const canvas = document.querySelector("#traffic-canvas");
  // In the node smoke-test the element mock has no getContext; bail out safely.
  const ctx = canvas && typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
  if (!ctx) return;

  const width = canvas.width;
  const height = canvas.height;
  const pad = { top: 16, right: 14, bottom: 20, left: 44 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  let peak = 10;
  for (const name of ["path_a", "path_b"]) {
    for (const value of trafficHistory[name]) if (value > peak) peak = value;
  }
  const yMax = peak * 1.15;

  ctx.clearRect(0, 0, width, height);
  ctx.font = "11px ui-sans-serif, system-ui, sans-serif";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  const rows = 4;
  for (let i = 0; i <= rows; i += 1) {
    const y = pad.top + (plotH * i) / rows;
    ctx.strokeStyle = "#e7ecf3";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
    ctx.fillStyle = "#94a3b8";
    ctx.fillText((yMax * (1 - i / rows)).toFixed(0), pad.left - 7, y);
  }

  const step = plotW / (TRAFFIC_MAX_POINTS - 1);
  for (const name of ["path_a", "path_b"]) {
    const series = trafficHistory[name];
    if (series.length === 0) continue;
    const pointAt = (i) => {
      const x = width - pad.right - (series.length - 1 - i) * step;
      const y = pad.top + plotH * (1 - series[i] / yMax);
      return [x, y];
    };

    ctx.beginPath();
    ctx.moveTo(pointAt(0)[0], pad.top + plotH);
    for (let i = 0; i < series.length; i += 1) {
      const [x, y] = pointAt(i);
      ctx.lineTo(x, y);
    }
    ctx.lineTo(pointAt(series.length - 1)[0], pad.top + plotH);
    ctx.closePath();
    ctx.fillStyle = TRAFFIC_FILLS[name];
    ctx.fill();

    ctx.beginPath();
    for (let i = 0; i < series.length; i += 1) {
      const [x, y] = pointAt(i);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = TRAFFIC_COLORS[name];
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.stroke();

    const [lastX, lastY] = pointAt(series.length - 1);
    ctx.beginPath();
    ctx.arc(lastX, lastY, 3.5, 0, Math.PI * 2);
    ctx.fillStyle = TRAFFIC_COLORS[name];
    ctx.fill();
  }

  const peakEl = document.querySelector("#traffic-peak");
  if (peakEl) peakEl.textContent = `peak ${peak.toFixed(0)} pps`;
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
  const number = Number(value);
  if (!Number.isFinite(number)) return "0";
  return number.toFixed(digits);
}

function updatePath(prefix, metrics) {
  document.querySelector(`#${prefix}-pps`).textContent = fmt(metrics.pps, 1);
  document.querySelector(`#${prefix}-bps`).textContent = fmt(metrics.bps, 1);
  document.querySelector(`#${prefix}-rtt`).textContent = fmt(metrics.rtt_ms, 1);
  document.querySelector(`#${prefix}-loss`).textContent = fmt(metrics.loss_rate, 3);
  document.querySelector(`#${prefix}-jitter`).textContent = fmt(metrics.jitter_ms, 1);
  document.querySelector(`#${prefix}-throughput`).textContent = fmt(metrics.throughput_mbps, 1);
  document.querySelector(`#${prefix}-prediction`).textContent =
    `RTT ${fmt(metrics.prediction.next_5s_rtt, 1)} ms, ` +
    `loss ${fmt(metrics.prediction.next_5s_loss, 3)}, ` +
    `jitter ${fmt(metrics.prediction.next_5s_jitter, 1)} ms, ` +
    `${fmt(metrics.prediction.next_5s_throughput, 1)} Mbps`;
}

async function loadMetrics() {
  const data = await jsonFetch("/api/metrics");
  document.querySelector("#current-route").textContent = data.current_route;
  updatePath("path-a", data.paths.path_a);
  updatePath("path-b", data.paths.path_b);
  recordTraffic(data.paths);
  drawTrafficChart();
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
  status.textContent = "live";
  status.dataset.state = "on";
  document.querySelector("#ml-route").textContent = data.current_route;
  document.querySelector("#ml-strategy").textContent = data.strategy;
  renderPrediction("ml-pred-a-body", data.paths?.path_a?.prediction);
  renderPrediction("ml-pred-b-body", data.paths?.path_b?.prediction);
}

async function postControl(url, body) {
  try {
    return await jsonFetch(url, { method: "POST", body: body ? JSON.stringify(body) : undefined });
  } catch (_error) {
    return null;
  }
}

async function refreshDashboard() {
  await Promise.all([loadMetrics(), loadResults(), loadControl()]);
}

document.addEventListener("click", async (event) => {
  const action = event.target?.dataset?.action;
  if (!action) return;

  try {
    if (action === "force-a") {
      await jsonFetch("/api/route/force", { method: "POST", body: JSON.stringify({ path: "path_a" }) });
      appendLog("forced route to path A");
      await loadMetrics();
    }
    if (action === "force-b") {
      await jsonFetch("/api/route/force", { method: "POST", body: JSON.stringify({ path: "path_b" }) });
      appendLog("forced route to path B");
      await loadMetrics();
    }
    if (action === "impair-a") {
      await postControl("/api/control/degrade");
      try {
        await jsonFetch("/api/topology/impair-a", { method: "POST" });
      } catch (_error) {
        // netem impairment is optional (needs the live topology); the live ML
        // environment is already degraded above.
      }
      appendLog("degraded path A");
      await Promise.all([loadMetrics(), loadControl()]);
    }
    if (action === "recover-a") {
      await postControl("/api/control/recover");
      try {
        await jsonFetch("/api/topology/recover-a", { method: "POST" });
      } catch (_error) {
        // see impair-a
      }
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
refreshDashboard().catch((error) => appendLog(`refresh error: ${error.message}`));
setInterval(() => refreshDashboard().catch((error) => appendLog(`refresh error: ${error.message}`)), 1000);

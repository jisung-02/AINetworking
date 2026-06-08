from pathlib import Path
import shutil
import subprocess
import textwrap

import pytest


def test_dashboard_js_logs_plain_text_http_errors():
    if shutil.which("node") is None:
        pytest.skip("node is required for dashboard JavaScript smoke test")

    script = textwrap.dedent(
        """
        const fs = require('node:fs');
        const vm = require('node:vm');
        const js = fs.readFileSync('web/static/dashboard.js', 'utf8');
        const elements = new Map();
        function element(selector) {
          if (!elements.has(selector)) elements.set(selector, { textContent: '', innerHTML: '', value: '', dataset: {} });
          return elements.get(selector);
        }
        const context = {
          document: {
            querySelector: element,
            addEventListener() {},
          },
          fetch: async () => ({
            ok: false,
            statusText: 'Internal Server Error',
            headers: { get: () => 'text/plain' },
            text: async () => 'Internal Server Error',
            json: async () => { throw new SyntaxError('Unexpected token I'); },
          }),
          setInterval() {},
          Date,
          console,
        };
        vm.runInNewContext(js, context);
        setTimeout(() => {
          console.log(element('#event-log').textContent);
        }, 50);
        """
    )

    completed = subprocess.run(["node"], input=script, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)

    assert "Internal Server Error" in completed.stdout
    assert "Unexpected token" not in completed.stdout


def test_dashboard_js_refreshes_metrics_after_custom_route_change():
    if shutil.which("node") is None:
        pytest.skip("node is required for dashboard JavaScript smoke test")

    script = textwrap.dedent(
        """
        const fs = require('node:fs');
        const vm = require('node:vm');
        const js = fs.readFileSync('web/static/dashboard.js', 'utf8');
        const elements = new Map();
        let clickHandler;
        const calls = [];
        function element(selector) {
          if (!elements.has(selector)) elements.set(selector, { textContent: '', innerHTML: '', value: '', dataset: {} });
          return elements.get(selector);
        }
        element('#custom-prefix').value = '10.0.99.2/32';
        element('#custom-path').value = 'path_b';
        const metricsPayload = {
          current_route: 'path_b',
          paths: {
            path_a: { pps: 0, bps: 0, rtt_ms: 10, loss_rate: 0, jitter_ms: 2, throughput_mbps: 60, prediction: { next_5s_rtt: 10, next_5s_loss: 0, next_5s_jitter: 2, next_5s_throughput: 60 } },
            path_b: { pps: 0, bps: 0, rtt_ms: 25, loss_rate: 0, jitter_ms: 3, throughput_mbps: 55, prediction: { next_5s_rtt: 25, next_5s_loss: 0, next_5s_jitter: 3, next_5s_throughput: 55 } },
          },
        };
        const context = {
          document: {
            querySelector: element,
            addEventListener(type, handler) { if (type === 'click') clickHandler = handler; },
          },
          fetch: async (url, options = {}) => {
            calls.push([url, options.method || 'GET']);
            const payloads = {
              '/api/status': { service_ip: '10.0.99.2/32', scenarios: ['s'], strategies: ['ml'], paths: { path_a: { router_iface: 'r-a', next_hop: '10.0.10.2' }, path_b: { router_iface: 'r-b', next_hop: '10.0.20.2' } } },
              '/api/metrics': metricsPayload,
              '/api/results': { rows: [] },
              '/api/route/custom': { ok: true },
            };
            return {
              ok: true,
              headers: { get: () => 'application/json' },
              json: async () => payloads[url] ?? {},
              text: async () => JSON.stringify(payloads[url] ?? {}),
            };
          },
          setInterval() {},
          Date,
          console,
        };
        vm.runInNewContext(js, context);
        setTimeout(async () => {
          calls.length = 0;
          await clickHandler({ target: { dataset: { action: 'custom-add' } } });
          console.log(JSON.stringify(calls));
          console.log(element('#current-route').textContent);
        }, 50);
        """
    )

    completed = subprocess.run(["node"], input=script, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)

    assert '["/api/route/custom","POST"]' in completed.stdout
    assert '["/api/metrics","GET"]' in completed.stdout
    assert "path_b" in completed.stdout

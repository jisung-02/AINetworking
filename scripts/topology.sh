#!/usr/bin/env bash
set -euo pipefail

NS_CLIENT="client"
NS_ROUTER="router"
NS_MIDA="mid_a"
NS_MIDB="mid_b"
NS_SERVER="server"
SERVICE_IP="10.0.99.2/32"
DEMO_PREFIX="10.0.50.0/24"
IPERF_PIDFILE="/tmp/ainet-iperf3.pid"
IPERF_LOGFILE="/tmp/ainet-iperf3.log"

run() {
  echo "+ $*"
  "$@"
}

delete_ns_if_exists() {
  local ns="$1"
  if ip netns list | awk '{print $1}' | grep -qx "$ns"; then
    run ip netns delete "$ns"
  fi
}

teardown() {
  delete_ns_if_exists "$NS_CLIENT"
  delete_ns_if_exists "$NS_ROUTER"
  delete_ns_if_exists "$NS_MIDA"
  delete_ns_if_exists "$NS_MIDB"
  delete_ns_if_exists "$NS_SERVER"
}

create_namespaces() {
  for ns in "$NS_CLIENT" "$NS_ROUTER" "$NS_MIDA" "$NS_MIDB" "$NS_SERVER"; do
    run ip netns add "$ns"
    run ip netns exec "$ns" ip link set lo up
  done
}

link_pair() {
  local ns1="$1"
  local if1="$2"
  local ip1="$3"
  local ns2="$4"
  local if2="$5"
  local ip2="$6"

  run ip link add "$if1" type veth peer name "$if2"
  run ip link set "$if1" netns "$ns1"
  run ip link set "$if2" netns "$ns2"
  run ip netns exec "$ns1" ip addr add "$ip1" dev "$if1"
  run ip netns exec "$ns2" ip addr add "$ip2" dev "$if2"
  run ip netns exec "$ns1" ip link set "$if1" up
  run ip netns exec "$ns2" ip link set "$if2" up
}

enable_forwarding() {
  for ns in "$NS_ROUTER" "$NS_MIDA" "$NS_MIDB"; do
    run ip netns exec "$ns" sysctl -w net.ipv4.ip_forward=1
  done
}

setup_links() {
  link_pair "$NS_CLIENT" c-r 10.0.1.2/24 "$NS_ROUTER" r-c 10.0.1.1/24
  link_pair "$NS_ROUTER" r-a 10.0.10.1/24 "$NS_MIDA" a-r 10.0.10.2/24
  link_pair "$NS_MIDA" a-s 10.0.11.1/24 "$NS_SERVER" s-a 10.0.11.2/24
  link_pair "$NS_ROUTER" r-b 10.0.20.1/24 "$NS_MIDB" b-r 10.0.20.2/24
  link_pair "$NS_MIDB" b-s 10.0.21.1/24 "$NS_SERVER" s-b 10.0.21.2/24
  run ip netns exec "$NS_SERVER" ip addr add "$SERVICE_IP" dev lo
}

setup_routes() {
  run ip netns exec "$NS_CLIENT" ip route replace default via 10.0.1.1 dev c-r

  run ip netns exec "$NS_ROUTER" ip route replace 10.0.11.0/24 via 10.0.10.2 dev r-a
  run ip netns exec "$NS_ROUTER" ip route replace 10.0.21.0/24 via 10.0.20.2 dev r-b
  run ip netns exec "$NS_ROUTER" ip route replace 10.0.99.2/32 via 10.0.10.2 dev r-a

  run ip netns exec "$NS_MIDA" ip route replace 10.0.1.0/24 via 10.0.10.1 dev a-r
  run ip netns exec "$NS_MIDA" ip route replace 10.0.99.2/32 via 10.0.11.2 dev a-s

  run ip netns exec "$NS_MIDB" ip route replace 10.0.1.0/24 via 10.0.20.1 dev b-r
  run ip netns exec "$NS_MIDB" ip route replace 10.0.99.2/32 via 10.0.21.2 dev b-s

  run ip netns exec "$NS_SERVER" ip route replace 10.0.1.0/24 via 10.0.11.1 dev s-a
  # Per-path probe replies stay independent of the selected service route.
  run ip netns exec "$NS_SERVER" ip route replace 10.0.10.0/24 via 10.0.11.1 dev s-a
  run ip netns exec "$NS_SERVER" ip route replace 10.0.20.0/24 via 10.0.21.1 dev s-b
}

baseline_tc() {
  run ip netns exec "$NS_ROUTER" tc qdisc replace dev r-a root netem delay 10ms loss 0%
  run ip netns exec "$NS_ROUTER" tc qdisc replace dev r-b root netem delay 25ms loss 0%
}

impair_a() {
  run ip netns exec "$NS_ROUTER" tc qdisc replace dev r-a root netem delay 120ms 20ms loss 8%
  run ip netns exec "$NS_ROUTER" tc qdisc replace dev r-b root netem delay 25ms loss 0%
}

recover_a() {
  baseline_tc
}

route_a() {
  run ip netns exec "$NS_ROUTER" ip route replace 10.0.99.2/32 via 10.0.10.2 dev r-a
  run ip netns exec "$NS_SERVER" ip route replace 10.0.1.0/24 via 10.0.11.1 dev s-a
}

route_b() {
  run ip netns exec "$NS_ROUTER" ip route replace 10.0.99.2/32 via 10.0.20.2 dev r-b
  run ip netns exec "$NS_SERVER" ip route replace 10.0.1.0/24 via 10.0.21.1 dev s-b
}

add_demo_route() {
  run ip netns exec "$NS_ROUTER" ip route replace 10.0.50.0/24 via 10.0.20.2 dev r-b
}

delete_demo_route() {
  run ip netns exec "$NS_ROUTER" sh -c "ip route delete $DEMO_PREFIX 2>/dev/null || true"
}

start_iperf_server() {
  stop_iperf_server
  run ip netns exec "$NS_SERVER" iperf3 -s -D --pidfile "$IPERF_PIDFILE" --logfile "$IPERF_LOGFILE"
}

stop_iperf_server() {
  run ip netns exec "$NS_SERVER" sh -c 'if [ -f /tmp/ainet-iperf3.pid ]; then kill "$(cat /tmp/ainet-iperf3.pid)" 2>/dev/null || true; rm -f /tmp/ainet-iperf3.pid; fi'
}

validate_iperf_seconds() {
  local seconds="$1"
  if ! [[ "$seconds" =~ ^[0-9]+$ ]] || ((seconds < 1 || seconds > 60)); then
    echo "seconds must be an integer from 1 to 60" >&2
    exit 2
  fi
}

iperf_probe() {
  local seconds="${2:-3}"
  validate_iperf_seconds "$seconds"
  run ip netns exec "$NS_CLIENT" iperf3 -c 10.0.99.2 -t "$seconds" -J
}

status() {
  run ip netns exec "$NS_ROUTER" ip route get 10.0.99.2
  run ip netns exec "$NS_ROUTER" ip route show
  run ip netns exec "$NS_ROUTER" tc qdisc show dev r-a
  run ip netns exec "$NS_ROUTER" tc qdisc show dev r-b
}

setup() {
  teardown
  create_namespaces
  setup_links
  enable_forwarding
  setup_routes
  baseline_tc
}

case "${1:-}" in
  setup) setup ;;
  teardown) teardown ;;
  baseline) baseline_tc ;;
  impair-a) impair_a ;;
  recover-a) recover_a ;;
  route-a) route_a ;;
  route-b) route_b ;;
  add-demo-route) add_demo_route ;;
  delete-demo-route) delete_demo_route ;;
  start-iperf-server) start_iperf_server ;;
  stop-iperf-server) stop_iperf_server ;;
  iperf-probe) iperf_probe "$@" ;;
  status) status ;;
  *)
    echo "Usage: sudo scripts/topology.sh {setup|teardown|baseline|impair-a|recover-a|route-a|route-b|add-demo-route|delete-demo-route|start-iperf-server|stop-iperf-server|iperf-probe|status}" >&2
    exit 2
    ;;
esac

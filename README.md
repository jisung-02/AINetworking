# eBPF AI Routing Optimizer

Linux eBPF 텔레메트리, 미래 성능 예측, 제어된 경로 갱신을 단일 Ubuntu VM 안에서 구현한 AI 기반 라우팅 경로 최적화 데모입니다.

> **용도:** 경희대학교 컴퓨터공학과 전공과목 **AI네트워킹** 기말 프로젝트.

## AI가 의미 있는 이유

이 프로젝트는 사람이 손으로 만든 비용 공식을 모델이 흉내 내도록 학습시키지 않습니다. 대신 실제 다음 구간의 네트워크 성능, 즉 **다음 5초의 RTT·손실·지터·처리량**을 예측하도록 모델을 학습시킵니다. 그러면 컨트롤러가 그 예측을 바탕으로 워크로드(트래픽 종류)에 맞는 라우팅 결정을 내립니다.

데모는 세 가지 전략을 비교합니다.

- `static`: 항상 path A를 유지(전환하지 않음).
- `rule`: RTT 또는 손실이 임계값을 넘은 뒤에만 전환.
- `ML`: 미래 성능을 예측하고, 예측 이득이 전환 페널티와 쿨다운을 넘어설 때만 전환.

고정 시나리오는 다음과 같습니다.

- interactive predictive degradation (점진적 악화 예측),
- bulk throughput trade-off (처리량 트레이드오프),
- realtime jitter/loss stability (지터·손실 안정성),
- route flap prevention (경로 플랩 방지).

## AWS 환경

- 리전: ap-northeast-2 서울
- 인스턴스: t3.medium
- OS: Ubuntu 24.04 LTS x86_64
- 디스크: 30 GB gp3

## 설치

```bash
scripts/setup_dependencies.sh
```

AWS Ubuntu에서 이 스크립트는 eBPF, BCC, iproute2, ping, iperf3용 apt 패키지를 설치한 뒤 `.venv`를 만들고 Python 의존성을 설치합니다. `scripts/bootstrap_aws.sh`는 동일한 설치 스크립트를 감싼 AWS 친화적 래퍼입니다.

## 토폴로지

```bash
sudo scripts/topology.sh setup
sudo ip netns exec client ping -c 3 10.0.99.2
sudo scripts/topology.sh status
```

## 데모

```bash
scripts/run_demo.sh
PYTHONPATH=src .venv/bin/python -m routing_optimizer.report
```

`run_demo.sh`는 모델 기반 비교(`routing_optimizer.simulation`)를 실행합니다.
각 시나리오마다 동적이고 노이즈가 섞인 합성 환경을 만들고, 실제 scikit-learn
모델을 여러 개의 학습 롤아웃으로 학습시킨 다음, static·rule·ML 컨트롤러를
**별도의 held-out 평가 롤아웃**(모델이 본 적 없는 다른 RNG 시드) 위에서 실행합니다.
보고되는 RTT/손실/지터/처리량, 경로 플랩, SLA 결과는 각 컨트롤러가 실제로 겪은
값이며, ML의 우위는 예측 + 워크로드 효용 + 쿨다운 + 랜덤 포레스트의 트리 간 분산에서
유도한 신뢰도 페널티에서 자연히 나오는 것이지 미리 가정하지 않습니다. 모든 지표에
가우시안 노이즈가 섞이고 학습/평가 시드가 서로 분리되어 있으므로, 이는 암기가 아닌
일반화 테스트입니다. 전체 루프는 `tests/test_simulation.py`로 end-to-end 검증됩니다.

## iperf3 처리량 측정

현재 선택된 경로의 실제 처리량을 iperf3로 측정합니다.

```bash
sudo scripts/topology.sh start-iperf-server
sudo scripts/topology.sh iperf-probe 3
sudo scripts/topology.sh stop-iperf-server
```

대시보드에도 동일한 컨트롤이 있습니다.

- Start iperf3 Server
- Run iperf3 Probe
- Stop iperf3 Server

## 대시보드

터미널 1:

```bash
sudo scripts/topology.sh setup
scripts/run_observer.sh
```

터미널 2:

```bash
scripts/run_dashboard.sh
```

`http://localhost:8000`을 열거나, AWS에서는 SSH 포트 포워딩을 사용합니다.

```bash
ssh -L 8000:localhost:8000 ubuntu@AWS_HOST
```

대시보드는 path A/B 상태, 시나리오·전략 컨트롤, 경로 전환 로그, 경로 강제 전환,
장애 주입(임페어먼트) 컨트롤, 커스텀 경로 추가/삭제 컨트롤을 보여줍니다.
`scripts/run_observer.sh`는 eBPF 패킷 카운터를 `logs/ebpf_metrics.jsonl`에 기록하고,
대시보드는 이를 읽어 실시간 pps/bps 경로 지표를 표시합니다.

## 경로 추가 및 조정

경로 매니저는 실습 토폴로지를 위한 Linux 경로 명령을 안전하게 생성합니다.

```bash
PYTHONPATH=src .venv/bin/python -m routing_optimizer.controller --route path_b
sudo scripts/topology.sh add-demo-route
sudo scripts/topology.sh delete-demo-route
```

커스텀 경로 추가/삭제는 대시보드에서도 가능합니다.

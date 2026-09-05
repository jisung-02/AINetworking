# Lima에서 실측 실행

Ubuntu 24.04 ARM64, Linux 6.8, BCC 환경에서 검증했습니다. AWS 없이 로컬 Lima로 실행할 수 있습니다.

호스트의 프로젝트 디렉터리에서 기존 VM 이름을 확인하고 시작합니다.

```bash
limactl list
# 아래 testify-perf를 사용할 Ubuntu VM 이름으로 바꿉니다.
limactl start testify-perf
COPYFILE_DISABLE=1 tar --no-xattrs -cf - src scripts config web tests docs README.md requirements.txt requirements.lock pytest.ini \
  | limactl shell testify-perf -- bash -lc 'mkdir -p ~/ainetworking; cd ~/ainetworking; tar -xf -'
limactl shell testify-perf
```

이후의 명령은 VM 안의 `~/ainetworking`에서 실행합니다. 각 새 터미널에서도 먼저 `limactl shell testify-perf`로 VM에 접속합니다.

VM 안에서는 Linux용 가상환경을 새로 만듭니다. 호스트의 Mac `.venv`를 복사하지 않습니다.

```bash
cd ~/ainetworking
scripts/setup_dependencies.sh
sudo scripts/topology.sh setup
sudo scripts/topology.sh start-iperf-server
sudo ip netns exec client ping -c 3 10.0.99.2
```

`topology.sh setup`은 이 실습이 사용하는 `client/router/mid_a/mid_b/server` 네임스페이스를 다시 만듭니다. 같은 이름의 다른 실습과 동시에 실행하지 않습니다.

**터미널 1 — eBPF 관측**

```bash
cd ~/ainetworking
scripts/run_observer.sh
```

**터미널 2 — 학습·검증**

```bash
cd ~/ainetworking
PYTHONPATH=src .venv/bin/python scripts/validate_live.py --output logs/lima-validation
```

약 2~3분 동안 A 경로에 10/60/130ms 지연을 주어 학습 데이터를 수집하고, 새 실행에서 110ms 조건을 평가합니다. 예측 기반 A→B 전환, 양방향 경로 확인, 수동 전환 시 자동 제어 정지, 오래된 데이터 처리를 검사합니다. 종료 시 A 경로·기본 지연으로 복구합니다. 재실행할 때는 새 출력 폴더를 사용합니다.

**터미널 2 — 계속 측정**

```bash
scripts/run_collection.sh --duration 3600 --output logs/measured.jsonl
```

**터미널 3 — 실측 대시보드**

```bash
cd ~/ainetworking
ROUTING_MODE=live MODEL_PATH=logs/lima-validation/measured_model.joblib scripts/run_dashboard.sh
```

대시보드에서 `LIVE · Linux measurements`와 fresh 상태를 확인하고 **Resume automatic control**을 누릅니다. `Degrade Path A`/`Recover Path A`는 VM의 netem에 적용됩니다. 시뮬레이션 시나리오 선택은 비활성화됩니다. Lima의 포트 전달로 호스트의 [localhost:8000](http://localhost:8000)에 접속할 수 있습니다. 포트가 사용 중이면 `PORT=8001`을 지정합니다.

- 실제 커널의 정방향·응답 경로를 모두 확인한 뒤에만 전환 성공을 기록합니다.
- 적용 실패 시 이전 경로 복구를 시도하고 자동 제어를 멈춥니다. 대시보드에 오류와 확인된 경로를 남깁니다.
- Force Path A/B는 확인된 수동 전환 후 자동 제어를 일시 정지합니다.
- 수집이 잠시 끊기면 경로를 유지하고, 유효한 측정이 돌아오면 판단을 재개합니다. ML은 다시 최근 10초 창을 확보해야 합니다.
- iperf3 서버는 한 번에 한 시험을 처리합니다. 연속 수집 중 수동 Probe가 겹치면 해당 샘플이 누락될 수 있습니다.
- 대시보드는 로컬 루프백에 바인딩됩니다. 원격 서버는 SSH 포트 포워딩으로 접속합니다.

종료: 각 실행 터미널에서 Ctrl+C, 이후 아래 명령을 실행합니다.

```bash
sudo scripts/topology.sh stop-iperf-server
sudo scripts/topology.sh teardown
```

## 직접 수집한 로그로 학습

Observer와 iperf 서버가 실행 중인 상태에서 워크로드를 지정합니다. 기본값은 `interactive`이고 `bulk`, `realtime`도 사용할 수 있습니다.

```bash
scripts/run_collection.sh --duration 120 --traffic-type interactive --output logs/train.jsonl
PYTHONPATH=src .venv/bin/python -m routing_optimizer.model \
  --measured-log logs/train.jsonl --model models/measured_model.joblib
```

`--measured-log`는 여러 번 지정할 수 있습니다. 입력이 없거나 유효한 시간 창이 없으면 오류로 끝납니다. 실측 학습에서 합성 데이터로 자동 대체하지 않습니다. 모델에는 학습 실행 ID·트래픽 종류·시간 창·학습 행 수가 저장되며, 실측 모드에서는 합성 모델을 거부합니다.

모델에 맞게 `TRAFFIC_TYPE=bulk` 등을 지정해 대시보드를 시작합니다. 모델 없이도 실측값을 보고 static/rule 전략을 사용할 수 있지만 ML 전략은 `model_missing`으로 대기합니다.

## 설정과 문제 해결

| 환경 변수 | 기본값 | 용도 |
| --- | --- | --- |
| `ROUTING_MODE` | `simulation` | `live`로 설정하면 Linux 실측 모드 |
| `MODEL_PATH` | simulation: `models/routing_model.joblib`, live: `models/measured_model.joblib` | 사용할 모델 |
| `TELEMETRY_PATH` | `logs/measured.jsonl` | 실측 로그 |
| `TRAFFIC_TYPE` | `interactive` | `interactive`, `bulk`, `realtime`; 학습·수집과 일치해야 함 |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 대시보드 주소 |

- **missing / stale**: Observer와 수집 프로세스, `TELEMETRY_PATH`를 확인합니다. 기본 신선도 범위는 현재 시각 기준 0~5초이며 이를 벗어나면 stale입니다.
- **warming_up**: ML 입력을 위한 최근 10초의 연속 측정을 기다립니다. 샘플 간격이 5초를 넘으면 해당 창을 사용하지 않습니다.
- **incomplete_telemetry**: ping·iperf3·eBPF 중 누락된 값을 확인합니다. 완전한 관측이 돌아오면 자동으로 재시도합니다.
- **control_error**: `sudo -n` 권한, 네임스페이스, 양방향 경로를 확인하고 문제 해결 후 Resume을 누릅니다. 실습 제어 명령은 비대화형 sudo 실행이 가능한 환경을 전제로 합니다.
- **모델 거부**: `--measured-log`로 학습했는지, 모델이 선택한 `TRAFFIC_TYPE`의 측정을 포함하는지 확인합니다.

`traffic_type`은 비용 함수 선택과 데이터 라벨입니다. 선택만으로 interactive/bulk/realtime 애플리케이션 트래픽이 자동 생성되지는 않습니다. 기본 수집기는 각 타입에서도 같은 ping·TCP iperf3 프로브를 사용합니다.

[프로젝트 개요](../README.md) · [구조](architecture.md) · [평가 방법](evaluation.md)

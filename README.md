# eBPF AI Routing Optimizer

경희대학교 AI네트워킹 수업 프로젝트. Linux의 두 경로에서 네트워크 지표를 수집하고, 다음 5초 성능 예측으로 경로를 선택하는 실습입니다.

**시뮬레이션과 실측을 명시적으로 구분합니다.** 기본 실행은 시뮬레이션이며 커널 경로를 변경하지 않습니다. 실측 모드는 Ubuntu 네트워크 네임스페이스에서 동작하고, 자동 제어는 정지 상태로 시작합니다.

## 빠른 시작: Mac 또는 Linux 시뮬레이션

Python 3.12 이상을 사용합니다. 시스템 Python 환경과 분리해서 설치합니다.

```bash
git clone https://github.com/jisung-02/AINetworking.git
cd AINetworking
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
scripts/run_demo.sh
scripts/run_dashboard.sh
```

[http://localhost:8000](http://localhost:8000)에서 `SIMULATION` 표시를 확인합니다. 모델 생성과 static·rule·ML 비교가 `run_demo.sh`에 포함되어 있습니다. 시나리오·장애 주입·수동 전환은 합성 환경에만 적용됩니다. 수동 전환 후 자동 제어를 다시 시작하려면 **Resume automatic control**을 누릅니다.

```bash
.venv/bin/python -m pytest
PYTHONPATH=src .venv/bin/python -m routing_optimizer.report
```

`requirements.txt`는 직접 의존성 목록, `requirements.lock`은 검증에 사용한 버전 고정 파일입니다. 재생성: `uv pip compile requirements.txt --universal -o requirements.lock`.

## 문서

| 목적 | 문서 |
| --- | --- |
| 실제 eBPF 측정과 경로 제어 실행 | [Lima / Ubuntu 실행 안내](docs/lima.md) |
| 구성 요소·데이터 출처·제어 동작 이해 | [구조와 설계](docs/architecture.md) |
| 전략 비교와 저장된 자료 재평가 | [평가 방법](docs/evaluation.md) |
| 테스트·의존성·산출물 관리 | [개발 안내](docs/development.md) |
| 설계 선택의 근거와 한계를 비판적으로 검토 | [설계 검토 Q&A](docs/design-qa.md) |
| 실제 실행 수치와 한계 확인 | [2026-09-05 검증 기록](docs/validation/README.md) |

## 검증 범위

Lima Ubuntu에서 실제 eBPF·ping·iperf3 수집, 실측 모델 학습, A→B 자동 전환과 양방향 경로 확인을 수행했습니다. 저장된 검증 자료는 작은 실습 데이터셋입니다. 처리량 예측 오차가 크고, 합성 비교에서도 강한 규칙 기반 방식과 동등한 결과가 나오는 경우가 있습니다. 세부 수치와 재현 명령은 검증 기록에 포함되어 있습니다.

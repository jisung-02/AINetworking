# 2026-09-05 검증 기록

기준 커밋 `e1e2b13`의 구현을 개선한 뒤 수집한 검증 스냅샷입니다. 아래 결과는 기록 당시 환경과 데이터에 해당하며, 새 실행 결과는 별도 출력 폴더에 저장합니다. 실행 준비는 [Lima 안내](../lima.md), 저장된 자료의 재평가는 [평가 방법](../evaluation.md)을 참고합니다.

## 실행 환경과 테스트

| 환경 | 결과 |
| --- | --- |
| macOS ARM64, Python 3.13, requirements.lock | **142 passed** |
| Lima `testify-perf`, Ubuntu 24.04.4 ARM64, Python 3.12 | **139 passed, 3 skipped** |
| Linux 커널 | `6.8.0-134-generic` |
| BCC/eBPF | 실제 socket filter 로드·두 인터페이스 카운터 수집 확인 |
| 브라우저 | 시뮬레이션/실측 모드 구분, 실측 A→B→A 수동 전환과 PAUSED 상태 확인 |
| 기본 데모·리포트 | 12개 전략 결과 CSV, 저장 모델, 요약 Markdown, PNG 2개 생성 |

Linux에서 건너뛴 3개는 Node가 필요한 JavaScript 검사이며 Mac에서는 모두 실행했습니다. 설치된 FastAPI/Starlette의 httpx·BlockingPortal 사용에 대한 upstream deprecation 경고 2개가 남습니다.

## 실제 Linux 통합 결과

재현 명령:

```bash
sudo scripts/topology.sh setup
sudo scripts/topology.sh start-iperf-server
# 별도 터미널
scripts/run_observer.sh
# 검증 터미널
PYTHONPATH=src .venv/bin/python scripts/validate_live.py --output logs/validation-new
```

검증 당시 출력 경로는 VM의 `~/ainetworking/logs/live-validation-final/`이었습니다. 재현에 필요한 원자료는 이 문서와 함께 [live/train.jsonl](live/train.jsonl), [live/eval.jsonl](live/eval.jsonl)에 보관했습니다.

- A 경로 지연 10/60/130ms에서 학습 실행 ID 3개, 학습 관측 27개 → 양쪽 경로를 합쳐 유효 학습 행 22개.
- 별도의 실행 ID와 110ms 조건에서 평가 관측 10개, 예측 평가 행 10개.
- 워밍업 이후 `predicted_gain`으로 **A→B 자동 전환 1회**.
- 라우터의 정방향·서버의 응답 경로 모두 B로 조회됨.
- 수동 A 전환 후 자동 제어가 정지하고 실제 경로도 A로 확인됨.
- 10초 오래된 샘플에 `stale_telemetry`로 대기.
- 전체 37개 관측에서 프로브 오류 0개.
- 검증 종료 시 기본 지연과 A 경로로 복구.

상세 상태는 [live/summary.json](live/summary.json), 실측 예측 오차는 [live/measured_evaluation.json](live/measured_evaluation.json)에 있습니다.

| 실측 평가 대상 | MAE |
| --- | ---: |
| 다음 5초 RTT | 4.229 ms |
| 손실률 | 0.000 |
| RTT 편차(지터 대용) | 0.750 ms |
| 처리량 | **146.730 Mbps** |

손실률 0 오차는 이번 최종 측정에 손실을 주지 않았기 때문이며, 손실 예측 성능을 입증하지 않습니다. 처리량은 짧은 TCP 프로브와 VM의 변동성이 커서 오차가 큽니다. 22개 학습 행은 연결·제어 검증용으로 작으며, 일반 환경에서의 정확도나 ML 우위의 근거로 사용하면 안 됩니다. 프로브가 시작될 때의 TCP 상태와 VM 스케줄링이 달라 재실행 수치는 달라질 수 있습니다.

veth의 eBPF 패킷 카운터는 커널 skb 관측입니다. 오프로딩/병합 때문에 평균 크기가 MTU보다 클 수 있으며 물리 NIC의 wire packet 수와 같다고 해석하지 않습니다. 두 경로의 프로브는 순차 실행되고 eBPF 전후 카운터의 관측 구간은 JSONL의 `observer_window_start`와 `observer_timestamp`에 기록됩니다.

## 강화한 합성 비교

```bash
PYTHONPATH=src .venv/bin/python -m routing_optimizer.evaluation --output reports/reproduced-synthetic
```

학습 시드 1~6, 튜닝 7~8, 평가 20~24. 네 시나리오·네 전략·두 부하 조건·다섯 평가 시드로 **160개 실행 결과**를 저장했습니다. `rule_tuned`는 ML과 같은 워크로드 비용을 사용하지만 다음 구간을 예측하지 않고 최신 관측값으로 판단합니다. 평가용 전환 비용을 모든 후보에 8로 고정하여, 선택된 쿨다운은 5초·전환 페널티는 16입니다.

원래 부하 조건(stress=1.0), 평가 시드 5개의 평균:

| 시나리오 | ML SLA 위반 비율 | rule_tuned SLA 위반 비율 | ML 전환 횟수 | rule_tuned 전환 횟수 |
| --- | ---: | ---: | ---: | ---: |
| 점진적 악화 | 3.3% | 3.3% | 1.0 | 1.0 |
| 처리량 트레이드오프 | 16.7% | 16.7% | 1.0 | 1.0 |
| 지터·손실 안정성 | 11.3% | 22.7% | 1.0 | 2.6 |
| 플랩 억제 | 36.7% | 36.7% | 1.6 | 4.0 |

**잘 튜닝한 규칙과 동일한 결과가 나오는 시나리오도 있습니다.** ML은 이 합성 실험에서 일부 안정성 지표를 개선하지만 모든 경우에 더 좋지 않습니다. UI의 기존 SLA 열은 실행 평균의 임계값 통과 여부이며, 위 표는 각 시점의 위반 비율이라 서로 의미가 다릅니다.

- [실행별 결과](synthetic/benchmark_runs.csv)
- [평균·표준편차](synthetic/benchmark_summary.csv)
- [시드·파라미터·예측 MAE](synthetic/benchmark.json)

1.25배 지연·지터 / 0.8배 처리량 조건도 같은 파일에 있습니다. 동일한 시나리오 생성기를 사용하므로 이는 제한된 합성 분포 내의 평가입니다. Random Forest 트리 간 편차는 보정된 확률적 신뢰구간이 아닙니다.

## 발견하고 고친 회귀

- 합성 데이터로 실제 커널 경로를 변경하던 결합 제거.
- 경로 적용 실패 후에도 성공한 상태를 유지하던 문제: 양방향 조회, 복구 시도, 자동 정지.
- 초기 쿨다운이 영원히 끝나지 않는 문제.
- 일시적인 불완전 측정으로 영구 정지하는 문제: 창을 비우고 다음 유효 데이터까지 대기.
- 중복된 fresh 샘플 사이에 예측이 사라지던 문제.
- observer의 설정 주기와 실제 경과 시간이 달라 비율이 틀리던 문제.
- 긴 합성 시나리오에서 손실률이 1을 넘던 문제.
- 규칙 튜닝 후보마다 평가 목적함수가 달라지던 문제.

읽기 전용 별도 리뷰에서 나온 세 항목을 모두 회귀 테스트와 함께 반영했습니다.

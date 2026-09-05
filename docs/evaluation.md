# 평가: ML이 언제 유리한가

```bash
PYTHONPATH=src .venv/bin/python -m routing_optimizer.evaluation
```

- 학습 시드 1~6, 규칙 튜닝 시드 7~8, 평가 시드 20~24를 분리합니다.
- static, 원래의 임계값 rule, 워크로드 비용과 쿨다운을 사용하는 `rule_tuned`, ML을 같은 환경에서 비교합니다.
- `rule_tuned`는 현재 관측값을 사용하며, 고정된 평가용 전환 비용으로 파라미터를 선택합니다.
- 원래 조건과 지연·지터 1.25배 / 처리량 0.8배 조건에서 반복합니다.
- `reports/evaluation/`에 실행별 CSV, 평균·표준편차, 예측 MAE를 저장합니다.
- 평균 성능 기준 SLA 판정과 **매 시점 SLA 위반 비율**을 구분합니다.

실측 수집을 실행하려면 먼저 [Lima 실행 안내](lima.md)에 따라 Observer와 iperf3 서버를 시작합니다. 실측 모델의 예측 오차는 학습에 쓰지 않은 별도 실행으로 평가합니다.

```bash
scripts/run_collection.sh --duration 60 --output logs/eval.jsonl
PYTHONPATH=src .venv/bin/python -m routing_optimizer.evaluation \
  --model models/measured_model.joblib --measured-log logs/eval.jsonl
```

같은 run_id를 학습·평가 양쪽에 사용하면 거부합니다. Random Forest 트리 간 편차는 보수적인 전환을 위한 휴리스틱이며, 보정된 신뢰구간이 아닙니다. 고정 시나리오 합성 실험과 짧은 VM 검증으로 일반 네트워크에서 ML이 항상 우월하다고 주장하지 않습니다.

실행 결과와 제한 사항은 [검증 기록](validation/README.md)에 정리합니다.

## 저장된 실측 자료로 재현

커밋된 샘플만으로 학습·예측 평가를 다시 실행할 수 있습니다. 이 과정에는 Linux나 네트워크 권한이 필요하지 않습니다. 아래 명령은 저장소 루트에서 실행합니다.

```bash
PYTHONPATH=src .venv/bin/python -m routing_optimizer.model \
  --measured-log docs/validation/live/train.jsonl \
  --model models/reproduced_measured.joblib
PYTHONPATH=src .venv/bin/python -m routing_optimizer.evaluation \
  --model models/reproduced_measured.joblib \
  --measured-log docs/validation/live/eval.jsonl \
  --output reports/reproduced
```

이는 저장된 관측의 재평가입니다. 실제 커널 전환 검증은 `scripts/validate_live.py`로 별도 수행합니다. 원자료는 `docs/validation/`에 보존하고 새 결과는 `reports/` 또는 새 `logs/` 폴더에 출력합니다.

문서 명령을 macOS/Python 3.13에서 확인했을 때 학습 22행·평가 10행이 생성됐고 MAE는 RTT 4.727ms, 손실 0, 지터 0.759ms, 처리량 146.377Mbps였습니다. 기존 Linux 모델의 기록과 수치가 일치하지는 않았습니다. 차이의 원인은 아직 분리 검증하지 않았으며, 이 명령은 재학습 절차의 재현이지 저장된 모델의 동일 예측값 재현을 보장하지 않습니다. 검증 스냅샷의 원래 수치는 그대로 보존합니다.

## 지표와 비교 범위

- `avg_rtt_ms`, `loss_rate`, `jitter_ms`, `throughput_mbps`: 선택 경로에서 경험한 시뮬레이션 지표의 평균.
- `route_flaps`: 인접한 결정 사이의 경로 변경 횟수.
- `sla_violations`: 실행 평균이 시나리오의 임계값을 위반했는지 나타내는 0/1 값.
- `sla_violation_rate`: 평가 시점 중 SLA를 위반한 비율. 평균이 정상이어도 순간 위반이 있을 수 있습니다.
- `prediction_mae`: 이후 5초의 관측 평균과 예측값 사이 절대 오차의 평균. 손실률은 0~1 척도입니다.

`rule_tuned`의 파라미터 선택 점수는 워크로드 비용에 전환 횟수 × 고정 비용 8을 더한 값입니다. 후보의 전환 페널티는 결정에만 사용하며 평가 비용 자체를 바꾸지 않습니다. 강한 규칙 기반 비교는 오프라인 평가에만 추가되어 있고, 실시간 대시보드 전략은 static/rule/ML 세 가지입니다.

실측 검증은 작은 데이터셋에서 수집→학습→판단→경로 적용의 연결을 확인합니다. 현재 공개된 실측 자료에는 처리량 예측 오차가 크고 손실 주입 평가가 없으므로, 모든 워크로드에서 ML이 더 좋다는 결론을 낼 수 없습니다.

[프로젝트 개요](../README.md) · [개발과 검증](development.md)

# 개발과 검증

저장소 루트에서 Python 3.12 이상으로 실행합니다.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pytest
```

일반 Python 테스트는 실제 커널 경로를 변경하지 않습니다. JavaScript 동작 검사는 Node가 있으면 실행되고 없으면 건너뜁니다. 전체 검증에는 Node를 설치한 환경의 결과도 포함합니다. Linux 네트워크 동작은 [Lima 안내](lima.md)의 별도 통합 검증으로 확인합니다.

## 변경별 확인

| 변경 영역 | 우선 확인할 검사 |
| --- | --- |
| 수집·시간 창·모델 | `tests/test_observer.py`, `tests/test_measure.py`, `tests/test_dataset.py`, `tests/test_model.py` |
| 경로 선택·적용 | `tests/test_controller.py`, `tests/test_routes.py`, `tests/test_live_control.py` |
| 대시보드 | `tests/test_dashboard.py`, `tests/test_dashboard_js.py` |
| 전략 평가·리포트 | `tests/test_simulation.py`, `tests/test_experiment.py`, `tests/test_report.py` |

오류 수정에는 원래 실패를 재현하는 검사를 추가합니다. README 문구를 고정 문자열로 검사하는 대신 문서의 명령·경로·실제 실행 결과를 확인합니다.

## 의존성

`requirements.txt`에 직접 의존성을 관리하고 다음 명령으로 버전 고정 파일을 갱신합니다.

```bash
uv pip compile requirements.txt --universal -o requirements.lock
```

버전 변경 후 Mac과 Ubuntu의 지원 Python 환경에서 테스트합니다. BCC는 Ubuntu의 `python3-bpfcc` 시스템 패키지를 사용하며, 설치 스크립트는 이를 가상환경에서 읽도록 `--system-site-packages`를 사용합니다.

## 생성 파일과 검증 자료

- `logs/`: 관측 로그와 실행별 실측 검증 결과. 일반 실행 로그는 Git에서 제외합니다.
- `models/`: 생성한 joblib 모델과 메타데이터. Git에서 제외합니다.
- `data/experiments/`: 기본 데모 CSV. Git에서 제외합니다.
- `reports/`: 생성한 리포트와 평가 결과. 새 실험 결과는 커밋 여부를 검토한 후 선택합니다.
- `docs/validation/`: 재현에 필요한 검증 스냅샷. 선택한 원자료·결과·환경·한계를 함께 커밋합니다.

보관된 측정 자료의 학습·평가 재현 명령은 [평가 방법](evaluation.md)에 있습니다. 새 실험으로 기존 검증 스냅샷을 덮어쓰지 않습니다.

[프로젝트 개요](../README.md) · [구조와 설계](architecture.md) · [검증 기록](validation/README.md)

# Verdandi

생산 운영을 보호하면서 여러 데이터 소스의 수집·변환·조합을 실행하기 위한 실험 프로젝트입니다. 현재 구현은 Windows Go 프로토타입이며, 공통 Admission·Governor와 Local Executor를 포함합니다. Kubernetes Executor는 설계 범위이며 아직 구현되지 않았습니다.

## 폴더

| 위치 | 내용 | Git |
|---|---|---|
| `src/` | 최신 Go controller·worker, 공통 자원 제어, 별도 `pgengine` 모듈 | 관리 |
| `config/` | 동결된 운영 기준, 도구 버전, 네이티브 의존성 해시, 원본 위치 이력 | 관리 |
| `docs/specs/` | 통합 운영·배포 사양서와 변경 전 사본 | 관리 |
| `docs/original/` | 사용자가 붙여넣은 최초 기획서 원문 | 관리 |
| `experiments/control/` | 현재 실험 harness 원문 | 관리 |
| `experiments/archive/` | 과거 Go·C#·Rust 소스, SQL·Docker 설정, 실험 코드 | 관리 |
| `tools/` | 빌드·테스트·입력 준비·경로 변환 스크립트 | 관리 |
| `reports/` | 실험 보고서와 그림의 사본 | 관리 |
| `D:/Eidos-Reference-Archive/` | 과거 실험 기록·고유 데이터·검증용 DB | 외부 보관 |
| `artifacts/replay/` | SHA256으로 확인한 최소 재현 입력 | 제외 |
| `D:/Eidos-Reference-Archive/working/` | 향후 빌드·실험 작업 영역 | 제외 |
| `D:/Eidos-Reference-Archive/cleanup/` | 삭제·중복 제거 목록과 검증 기록 | 외부 보관 |

## 시작

Windows/amd64, Go 1.26.4, Python 환경을 사용합니다. PowerShell에서 프로젝트 루트 기준:

```powershell
python -m pip install -r requirements.txt
.\tools\build.ps1
.\tools\test.ps1
python .\tools\prepare_inputs.py --from-archive
python .\tools\run_experiment.py functional_guard --dry-run
python .\tools\run_experiment.py functional_guard
```

새 clone에는 대용량 입력과 네이티브 실행 파일이 없습니다. 의존성 제공 및 실제 DB 부하 실험의 전제는 [재현 안내](docs/REPRODUCING.md)를 참조하세요.

## 사양서와 실험 기록

- [개발 로드맵: CDC·다중 DB·운영 보호 검증](docs/ROADMAP.md)
- [기존 통합 사양서 v2.7](docs/history/Eidos-integrated-spec-v2.7.md)
- [운영·용량·거부 정책 사양](docs/specs/architecture-operating-addendum.html)
- [공통 제어 / Local·Kubernetes Executor 설계](docs/specs/architecture-deployment-v2.html)
- [실험 결과 위치와 해석](docs/EXPERIMENTS.md)
- [코드와 기록의 출처](config/source-provenance.json)

**현재 안전 처리량은 미확정입니다.** 이전 최종 반복에서 운영 기준을 충족하지 못했으며, 단일 성공 단계만으로 안전 수용량을 보장하지 않습니다. 기능 테스트의 합격은 처리 용량 인증이 아닙니다. 기존 실험은 C:/D: 디스크 배치를 사용했습니다. 이 폴더로 이동하면서 저장 장치 배치가 달라졌으므로 이전 처리량을 새 배치에 그대로 적용할 수 없습니다.

최초 기획서의 깨진 문자는 받은 원문 그대로 보존했습니다. 이 저장소는 외부 remote 없이 로컬 Git으로 관리합니다.

저장 공간 정리 후의 자료 위치와 복원 방법은 [저장 정책](docs/STORAGE.md)을 참조하세요. D: 경로는 `config/archive-location.json` 또는 `VERDANDI_ARCHIVE_DIR`로 지정합니다. 빌드·실험 출력은 D:에 생성됩니다.

정리 후 실제 빌드·D: 원본 참조·worker 장애 복구 검증은 [검증 기록](docs/RELOCATION-VALIDATION-20261020.md)을 참조하세요.

Local worker 장애는 같은 불변 입력으로 자동 재시도하며, 완료된 작업 ID는 중복 실행하지 않습니다. [자동 복구 계약과 재현](docs/AUTOMATIC-RECOVERY.md)을 참조하세요.

관리형 Local controller를 같은 실행 폴더로 재기동하면 영속 작업·게시 intent·예약을 자동 재조정합니다. [controller 복구 계약과 재현](docs/CONTROLLER-RECOVERY.md)을 참조하세요.

Combo 파이프라인 재기동 복구: [파일·DB 수집 / Backfill / Compaction / DAG 계약](docs/COMBO-RECOVERY.md). 재현 명령은 `python tools/run_experiment.py combo_recovery`입니다.

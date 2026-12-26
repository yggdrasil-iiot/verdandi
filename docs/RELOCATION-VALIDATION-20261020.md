# 정리 후 실제 빌드·최소 재현 검증 — 2026-10-20

결과: 통과.

- 현재 Go 소스로 controller와 background worker를 실제 빌드했습니다. D:의 DuckDB·SQLite 의존성은 기록된 SHA256과 일치했습니다.
- 두 Go 모듈 테스트 통과 후 제어 패키지 7개 테스트를 `-count=1`로 캐시 없이 실행하여 전부 통과했습니다.
- D: 보관소의 기존 원본·중복 참조·소스 해시 검증이 통과했습니다. C: 최소 입력 6개와 D: 작업 입력 6개의 SHA256도 확인했습니다.
- 22개 요청 중 2개 수용·20개 거부, 수용 결과 두 개를 행별로 검증했습니다. 빨간 상태·중복 시작 방지·native 일시정지·만료 지표 차단도 통과했습니다.
- worker를 강제 종료했고 하위 native 프로세스는 약 21.0ms 내 정리되었습니다. 동일한 불변 입력으로 명시적으로 다시 제출하여 600,000행을 행별 검증했습니다.
- 실제 worker 입력 경로는 모두 `D:/Eidos-Reference-Archive/working/replay/` 아래였습니다. 원천 PostgreSQL 컨테이너 두 개는 시험 전후 모두 중지 상태였습니다.
- 시험 종료 후 D: 작업 영역에서 실행 중인 프로세스는 남지 않았습니다.

## 발견한 경로 문제와 수정

실행용 CSV를 D:로 복사해도 `capture.json`의 Path가 C: 최소 입력을 가리키던 문제를 수정했습니다. `tools/run_experiment.py`는 기존 D: 복사본도 SHA256을 확인하고, 필요하면 검증된 최소 입력으로 교체한 뒤 manifest를 D: 경로로 다시 기록합니다. 보관된 원본 manifest는 변경하지 않습니다.

## 재실행

```powershell
.\tools\build.ps1
.\tools\test.ps1
go -C src test -count=1 -v ./internal/control
python .\tools\prepare_inputs.py --from-archive
python .\tools\run_experiment.py functional_guard
```

실행 기록: [relocation-20261020-101845](file:///D:/Eidos-Reference-Archive/validation/relocation-20261020-101845/). 상세 결과: [result.json](file:///D:/Eidos-Reference-Archive/working/runtime/functional-confirmed-20261020-101846/result.json). 실행 파일과 의존성 해시, 실제 worker 입력 경로 및 사후 확인은 검증 폴더의 `summary.json`에 있습니다.

운영 지표는 합성값이며 변환·장애 주입은 실제 프로세스로 실행했습니다. 이 결과는 PostgreSQL 운영 부하·처리 용량 시험의 통과나 자동 재시작 복구를 뜻하지 않습니다. 검증한 복구 방식은 worker 장애 후 동일 입력으로 명시적 재제출입니다.

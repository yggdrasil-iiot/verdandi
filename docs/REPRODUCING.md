# 재현

## 지원 범위

현재 실행 가능한 기준 코드는 `src/`의 Windows/amd64 Go 프로토타입입니다. 루트에 Go 모듈이 없으므로 `go -C src ...`를 사용합니다. `src/pgengine`은 독립 모듈입니다. 과거 C#·Rust 비교 코드는 `experiments/archive/`에 원본 상태로 보존되어 있습니다.

도구 버전은 `config/toolchain.json`, Python 패키지는 `requirements.txt`, Go 의존성은 각 모듈의 `go.mod`·`go.sum`에 고정했습니다. Windows Job Object와 프로세스 일시정지 API를 사용하므로 Linux에서 동일하게 실행되지 않습니다.

## 빌드와 단위 테스트

```powershell
.\tools\build.ps1
.\tools\test.ps1
```

네이티브 의존성은 `config/native-dependencies.json`의 버전·SHA256과 일치해야 합니다. 이 머신에서는 보존된 기존 실험 폴더에서 복사합니다. 새 clone에서는 해당 파일을 별도로 준비하여 다음처럼 지정합니다. 바이너리는 Git에 포함되지 않습니다.

```powershell
.\tools\build.ps1 -DependencyDirectory C:\path\to\native-dependencies
```

생성 파일은 `D:/Eidos-Reference-Archive/working/runtime/control/`에 저장됩니다. `verdandi-fanout.exe`, `verdandi-bg.exe`, `duckdb.exe`, `sqlite3.dll`은 같은 폴더에 있어야 합니다.

## 원본 참조·장애 복구 기능 검증

```powershell
python .\tools\prepare_inputs.py --from-archive
python .\tools\run_experiment.py functional_guard --dry-run
python .\tools\run_experiment.py functional_guard
```

입력 준비는 보존된 `pg-raw`와 `raw-60000`의 CSV를 작업 폴더로 복사하고 SHA256을 확인합니다. `capture.json`에 든 경로만 새 작업 폴더로 수정합니다. 원본 실험 폴더와 manifest는 변경하지 않습니다.

기능 검증은 600,000행 입력, 동시 요청 수용·거부, 빨간 상태, worker 중단과 재실행, 원본 참조 재사용을 확인합니다. 자체 HTTP 포트 58102를 사용합니다. 합성 운영 지표로 동작하는 기능 테스트이므로 PostgreSQL 운영 지연의 통과를 의미하지 않습니다. PostgreSQL 원천에 연결하지 않는 경로로 worker 복구를 검증합니다.

## 실제 운영 부하 반복

```powershell
python .\tools\run_experiment.py ramp_final final-low --dry-run
python .\tools\run_experiment.py ramp_final final-low --run-heavy
```

이 명령은 원천 DB에 부하를 주며, 준비 없이 실행하면 실패합니다. 기존 harness의 Docker 이름·포트·CPU affinity 등은 원래 실험 조건을 유지합니다. `experiments/control/ramp_final.py`, `ops.py`, `host_probe.py`와 `config/frozen-limits.json`을 함께 확인하세요. Docker Desktop, 기존 `eidos-mp-a-20261018`·`eidos-mp-b-20261018` 컨테이너, `eidos-mp-20261018` 네트워크, `verdandi-governor:20261017` 이미지 및 PostgreSQL fixtures가 필요합니다. 원본 Dockerfile·fixture SQL은 `experiments/archive/`에 있습니다. 기존 컨테이너 이름을 기대하는 레거시 실험이므로 새 clone의 자동 provisioning은 제공하지 않습니다.

원천 fixture는 4,000,000행 `source_records`와 100,000행 `operational` 테이블을 사용합니다. PostgreSQL 원본 수집 입력을 다시 생성하려면 `verdandi-fanout.exe pgseed <output-root> <A.csv>` 경로의 `src/pgseed.go`도 확인해야 합니다. 수집 원천과 비밀번호를 포함한 운영 설정은 각 환경에 맞게 준비해야 합니다.

`run_experiment.py`는 원문 harness를 수정하지 않고 실행용 복사본을 만듭니다. 옛 D: 경로는 D: 보관소의 `working/replay/`로 변환하고 실행 결과는 고유 태그가 붙은 폴더에 남깁니다. 재현 wrapper가 제공되지 않은 과거 실험 코드는 절대경로·외부 환경 의존성을 검토한 뒤 실행하세요.

## 기록의 해석

운영 기준은 동결된 지연·처리율·오류 기준을 그대로 사용해야 합니다. baseline 실패와 Verdandi 실행 중 실패를 구분해야 하며, 파일 이동·빌드 성공만으로 성능 통과를 선언하지 않습니다. 기존 C:/D: 배치와 지금의 단일 C: 보관 배치는 다르므로 성능 재측정이 필요합니다. 실제 부하 실험은 다른 작업이 없는 별도 측정 시간에 수행하세요.

최소 입력은 C:의 `artifacts/replay/`에 유지합니다. 실행용 사본·빌드·측정 출력은 D:의 `working/`을 사용하므로 C:에 대량 출력이 쌓이지 않습니다. D: 자료를 이동했다면 `VERDANDI_ARCHIVE_DIR`를 지정하세요. `prepare_inputs.py`는 중복 CSV 참조도 해석합니다.

## 자동 worker 복구

현재 `functional_guard`는 수동 재제출 대신 supervisor의 자동 재시도를 검사합니다. 상세한 장애 주입은 `python .\tools\run_experiment.py automatic_recovery`로 실행합니다. [자동 복구 계약](AUTOMATIC-RECOVERY.md)을 참조하세요. 원천 PostgreSQL 두 개는 중지 상태를 전제로 검사합니다.

## Controller 재기동 복구

`python .\tools\run_experiment.py controller_recovery`로 실제 강제 종료·재기동을 검증합니다. 운영 재기동은 동일한 `control-only <실행 폴더>` 명령을 사용합니다. 복구 순서·지원 범위는 [controller 계약](CONTROLLER-RECOVERY.md)을 참조하세요.

## Combo 전체 재기동 복구

`python .\tools\run_experiment.py combo_recovery`는 실제 PostgreSQL과 D: 파일을 이용해 9개 장애 지점을 검사합니다. 기존 두 DB 컨테이너를 시작하며 시험 종료 시 최초 상태로 복원합니다. [Combo 복구 계약](COMBO-RECOVERY.md)의 범위·준비 조건·판정 기준을 따릅니다. 합성 운영 지표를 쓰므로 운영 지연 인증과 구분합니다.

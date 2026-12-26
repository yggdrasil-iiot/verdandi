# Oracle 과대 트랜잭션 종료 코드 확인 근거 (2026-11-16)

## 구성
- `runs/oracle-oversize-2/`: 공식 기록 실행 결과 폴더로, 7개 판정 세부 내역이 담긴 `result.json`, 단계별 전이 파일 `steps.json`, 수집기 및 `collector-supervise` 이벤트 로그 `collector.jsonl`, 에러 출력 `collector.err`, 따라잡기 로그 `catchup.jsonl`, 설정 파일 `intake-base.properties`와 `intake.properties`, 제어기 이벤트를 담은 `control/` 디렉터리를 포함한다. [관측]
- `runs/oracle-oversize-1/`: S3 단계에서 1.5 GiB 힙 메모리 부족으로 인해 종료 코드 `78`로 다시 정지했던 직전 실행 로그 폴더이며 `result.json`은 생성되지 않았다. [관측]
- `runs/oracle-oversize-0-nolimits.out`: 바이너리 디렉터리 내 설정 부재로 수집기 실행 전 즉시 중단된 콘솔 출력 로그이다. [관측]
- `runs/oracle-oversize-1.out`: S3 재정지 및 하네스 예외가 발생한 첫 번째 통합 실행의 콘솔 출력 로그이다. [관측]
- `runs/oracle-oversize-2.out`: 7개 기준을 모두 충족하고 동기화를 완결한 공식 실행의 콘솔 출력 로그이다. [관측]
- `observations/oom-probe/`: 원천 데이터베이스 없이 8개 시나리오를 점검한 독립 JVM 프로브의 `result.json` 및 각 케이스별 표준 출력(`.out`)과 표준 에러(`.err`) 파일들을 포함한다. [관측]
- `observations/go-test.txt`: `src` 및 `src/cdc` 패키지에 대한 `go test ./...` 실행 결과 출력 파일이다. [관측]
- `scripts/manifest.py`: 근거 폴더 내 파일들과 변경된 코드 파일들의 크기 및 sha256 해시를 산출하는 파이썬 스크립트이다. [결정]
- `MANIFEST.json`: 근거 폴더 내 모든 파일과 변경 코드의 sha256 해시값 및 바이트 크기를 기록한 무결성 검증 명세서이다. [결정]
- `<repo>`, `<runs>`, `<bin>`, `<home>`: 근거 자료 내부의 로컬 디렉터리 절대 경로를 환경 독립적인 상대 식별자로 치환하여 기록하였다. [결정]

## 실행 순서
1. 저장소 루트에 Maven pom이 없으므로 `src/intake-pg`에서 `mvn -o -DskipTests package`를 실행한다(프로브가 `target/classes`를 사용하므로 먼저 빌드해야 한다).
2. 저장소 루트에서 `python experiments/vslice/probe_oom_exit.py <out-dir>`를 실행한다(`result.json` 및 사례별 `.out`/`.err`를 작성한다).
3. 저장소 루트에 Go 모듈이 없으므로 `src` 및 `src/cdc`에서 `go test ./...`를 실행한다(`TestCollectorStopReason`을 포함한다).
4. `Oracle Free` 컨테이너 가동 여부를 확인하고, `verdandi-fanout` 바이너리들과 `frozen-limits.json`, `duckdb.exe`, `sqlite3.dll`을 갖추어 `<bin-dir>`를 준비한다.
5. 저장소 루트에서 하네스 전체 명령인 `python experiments/vslice/v1_oversized_tx_oracle.py <out-dir> <bin-dir>`을 실행하며, `bin-dir`는 `verdandi-fanout` 바이너리와 `frozen-limits.json`, `duckdb.exe`, `sqlite3.dll`을 포함하고 옵션으로 `--big-heap`(기본값 `-Xmx4g`) 및 `--big-job`(기본값 `5120`)을 제공하며 `S1` 초기 동기화, `879,767`개 `INSPECTION` 행에 대한 `1`회의 `UPDATE` 및 `78` 정지인 `S2`, 더 큰 힙으로 재시작하는 `S3`를 순서대로 수행한다.
6. 증액 재시작 및 동기화 완결: S3 단계에서 힙을 `-Xmx4g`로 올린 후 수집기를 재기동하여 공백(GAP) 0건 유지와 원천 및 싱크 데이터의 일치를 하네스의 verify로 확인한다.
7. 근거 자료 및 매니페스트 생성: 실행 산출물을 `experiments/vslice/evidence/oracle-oversized-tx-20261116/`에 정리하고 `scripts/manifest.py`를 실행하여 `MANIFEST.json`을 생성한다.

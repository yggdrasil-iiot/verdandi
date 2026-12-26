# protect Oracle 아카이브 정리: 재시작 SCN 반영 (2026-11-15)

- 코드: `experiments/protect/protect_oracle.py` `kept_position()`, `archive_cleanup()`
- 증거 묶음: `experiments/protect/evidence/protect-oracle-restart-scn-20261115/`

## 문제
- OracleMain (`src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`)은 커넥터 재시작 SCN(Debezium 오프셋 scn, 여전히 필요한 가장 오래된 SCN)을 `sink_cursor.resume`에 기록하고 커밋 SCN을 `sink_cursor.src_pos`의 처음 8바이트에 기록한다 (lines 48, 295-298). [관측]
- 재시작 시 커서에서 재시작 SCN을 읽으며, 사용 가능한 가장 오래된 redo SCN이 이보다 높으면 재개하지 않고 "redo unavailable" 경로를 탄다 (lines 466-470). [관측]
- 이번 변경 전 `protect_oracle.py`의 `archive_cleanup()`은 `src_pos`의 커밋 SCN만으로 RMAN 삭제 범위를 제한했다 (git 81fa1a7). [관측]
- PR #64에서 이미 `experiments/vslice/preflight.py`의 `oracle_cursors()`가 각 컨슈머별로 min(재시작 SCN, 커밋 SCN)을 유지하도록 변경되었으나, protect 정리 작업에는 이전 규칙이 그대로 남아 있었다. [관측]
- 따라서 재시작 SCN이 커밋 SCN보다 낮을 때 protect 정리 작업이 재시작 SCN과 커밋 SCN 사이의 아카이브 redo를 삭제할 수 있었으며, 중지된 protect 수집기가 재시작할 때 redo 검사에 실패하게 된다. [추론]

## 변경
- `kept_position()`은 `verdandi-prot-sink` / `verdandisink`의 슬롯 `prot`에 대한 `sink_cursor`를 조회하여 min(재시작 SCN, 커밋 SCN)을 반환하며, `resume`이 비어 있으면(첫 재시작 지점 이전) 커밋 SCN만 반환하도록 preflight `oracle_cursors()`와 동일한 규칙을 적용한다. [관측]
- `sink_cursor` 테이블이 없거나(블록 사이에서 `protect_env.sink_reset()`에 의해 삭제됨) 해당 슬롯의 행이 없으면 보존 위치가 없는 것으로 보며, 기존과 동일하게 현재 SCN과 가장 오래된 활성 트랜잭션(`V$TRANSACTION`)을 기준 상한으로 삼는다. [관측]
- 싱크를 읽을 수 없거나(컨테이너 중지 또는 누락, 쿼리 오류) 재시작/커밋 값이 숫자가 아니면 예외를 발생시키고 정리를 거부하며, `archive_cleanup_refused` 이벤트를 출력하고 RMAN을 호출하지 않는다(기존에는 싱크 조회 실패를 무시(`check=False`)하고 현재 SCN을 상한으로 삼아 정리를 수행했다). [관측]
- `archive_cleanup` 이벤트에 `kept_position` (commit_scn, restart_scn, scn)을 함께 기록하도록 변경했다. [관측]
- 호출부 `v4_engines.between_blocks()`와 `smoke_engine.py`는 싱크가 리셋되기 전에 `archive_cleanup()`을 호출하므로 거부 시 redo를 삭제하지 않고 예외가 호출부로 전달된다. `v4_runner.run_unit()`은 그 블록을 무효로 기록하고(`block_error`) 그 시도를 끝내며, 단위는 바깥 루프가 시도 한도(`MAX_ATTEMPTS`) 안에서 다시 실행한다. `smoke_engine.py`는 남은 구간을 건너뛰고 `finally`에서 부하 컨테이너를 기다려 로그를 저장하고 정리한다. [관측]

## 확인
- 목(mock) 점검 `scripts/mock-cleanup.py`(`observations/mock-cleanup.txt` 출력)에서 도커를 스텁 처리(현재 SCN 5000, `next_change#` 1000, 1600, 2100인 아카이브 로그 시퀀스 1-3)하여 신규 코드와 81fa1a7 코드를 비교 실행한 결과 8개 케이스 모두 신규 코드가 기대값과 일치했다 (`MOCK CHECK OK`). [관측]
- 재시작 SCN 1500이 커밋 SCN 2000 미만인 케이스에서 신규 코드는 상한을 1500으로 잡아 시퀀스 1까지만 삭제했으나, 기존 코드는 상한을 2000으로 잡아 next_change# 1600인 시퀀스 2까지 삭제했다. [관측]
- 시퀀스 2는 1600에서 끝나므로 재시작 SCN 1500 이후의 redo를 담고 있을 수 있고, 기존 규칙에서는 재시작에 필요한 로그가 삭제될 수 있다. 모의 점검은 로그의 시작 SCN과 실제 재시작을 다루지 않는다. [추론]
- `resume`이 빈 케이스 및 재시작 SCN 3000이 커밋 SCN 2000을 초과한 케이스에서는 둘 다 상한 2000을 산출했고, 이전 활성 트랜잭션이 1200인 케이스는 상한 1200을 산출했다. [관측]
- 재시작 값이 'abc'이거나 싱크가 중지된 케이스에서 신규 코드는 RMAN 호출 없이 거부했으나, 기존 코드는 각각 상한 2000과 5000으로 RMAN을 실행했다. [관측]
- 테이블이나 행이 없는 케이스에서는 두 버전 모두 상한 5000을 산출했다. [관측]
- `observations/host-containers.txt`: 이 시점 호스트에 `verdandi-prot-sink`가 없다(`docker inspect` rc=1, `No such object`). [관측]
- `observations/live-query-shape.txt`: `verdandi-prot-sink`가 없어 실제 싱크인 `verdandi-cdc-sink` / `verdandivs_oracle`(슬롯 `vs_reconcile`)에서 신규 쿼리 2개를 읽기 전용으로 실행했고, `kept_position()`이 파싱하는 형식인 `t` 및 `15552939|15921005`(커밋|재시작)가 반환됨을 확인했다. [관측]
- 외부 검토 1차는 코드에 지적이 없었다. 2차는 이 문서에서 세 가지(`smoke_engine.py`의 예외 후 흐름, 시퀀스 2의 필요성을 [관측]으로 적은 것, `verdandi-prot-sink` 부재의 근거 없음)를 지적했고 모두 반영했다. 3차는 지적이 없었다. [관측]

## 한계
- 호스트에 `verdandi-prot-sink`가 없어(`observations/host-containers.txt`) 이번 변경으로 실제 protect 라이브 실행을 수행하지 못했으며, 상한 검증은 목(mock) 및 타 싱크의 쿼리 형태 검증으로 대체했다. [관측]
- 1회의 실제 커서 조회에서 재시작 SCN(15921005)이 커밋 SCN(15552939)보다 컸으며, 재시작 SCN이 커밋 SCN보다 작은 케이스는 목(mock)에서만 재현되어 실제 protect 실행 중 발생 빈도는 측정되지 않았다. [관측]

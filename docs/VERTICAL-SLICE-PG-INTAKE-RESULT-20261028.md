# 수직 기능 결과: PostgreSQL LOT 자료 요청 수용 흐름 (2026-10-28)

## 0. 문서 성격
- 설계서 `docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md` §4에 명시된 결과 보고서이다. 각 단계 S1~S5(설계서 §5)는 완료 시 자체 절을 추가한다. 설계서 §1의 완료 기준 1~4는 단계 S5에서 판정한다. S6(최소 권한 계정)은 §6.2의 후속 항목으로 §7에 추가했다.
- 원시 자료는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/` 아래에 있다.
- 호스트: 통제된 호스트가 아닌 소유자의 Windows 랩톱이다. 정확성 및 ACK 검사는 호스트 잡음의 영향을 받지 않는다. 본 보고서의 시간 수치는 참고용 단일 측정값이다.

## 1. S1 원천·수집기 일반화

### 1.1 산출물
| 파일 | 내용 |
| :--- | :--- |
| `experiments/vslice/mes_env.py` | 컨테이너 `eidos-cdc-primary`(스탠바이는 물리 복제로 수신)에 `lot`, `inspection`, `defect`, `mes_audit` 테이블을 갖춘 데이터베이스 `eidosmes`를 생성하고, 복제 계정 `repl`에 SELECT 권한을 부여하며, 발행 `eidos_mes_pub`을 생성하고 빈 원천을 seeder로 채운다. 명령은 `up [--lots N]`(기본값 LOT 2000개)과 `status`이다. |
| `src/cdc/mes.go` | seeder `mes-seed`(COPY; lot당 5~15개 inspection 및 0~2개 defect), `pgmes`용 writer(트랜잭션마다 작업 1~`max-ops`개, 하네스는 5; 작업 비율은 10% 새 lot, 60% inspection, 10% defect, 12% lot 상태 변경, 5% 재측정, 3% defect 삭제; 트랜잭션마다 `mes_audit` 토큰 1개 추가), 그리고 `verify pgmes`(`verifyMES`). |
| `src/cdc/mes_test.go` | 3개 단위 시험(`TestSameRowAcrossConverters`, `TestSameValueKeepsLargeIntegersExact`, `TestJSONKeyMatchesSourceAndSink`), 모두 통과했다. |
| `src/cdc/main.go` | `writer pgmes`와 `verify pgmes`를 디스패치하며, 새 서브커맨드 `mes-seed <dsn> <lots> <seed>`를 추가했다. |
| `src/intake-pg/` | Maven(`pom.xml`, artifactId `eidos-intake-pg`). 일반화된 Debezium Engine 3.7.0.Final 연결 코드 `eidos.intake.Main`. 수집 대상 테이블은 환경 변수 `EIDOS_INTAKE_CONFIG`가 지정하는 프로퍼티 파일에서 가져온다. 본 시나리오에서는 `src/intake-pg/mes.properties`(`tables=public.lot,public.inspection,public.defect`, `audit_table=public.mes_audit`, `publication=eidos_mes_pub`)를 사용한다. 일반화된 보존 싱크를 기록한다: `raw_changes`(추가 전용 변경 이력) 및 `state_rows`((src_pos, src_seq)로 보호되는 upsert 기반 현재 상태), 그리고 `sink_txns`, `sink_cursor`, `sink_coverage`, `sink_audit`. 2026-10-28 계약은 변경 없이 유지된다: 원천 트랜잭션 1개 = 싱크 트랜잭션 1개, 싱크 커밋 후에만 ACK, GAP 기록 및 툼스톤을 통한 재동기화로 해소, 미완료 재동기화 재시작. 행 및 키 JSON은 Jackson(`jackson-databind` 2.21.2)으로 생성한다. |
| `experiments/cdc/engine_pgmes.py`<br>`experiments/cdc/cdc_matrix.py` | 하네스 엔진 `pgmes`(원천 `eidosmes`, 싱크 데이터베이스 `eidosvs`) 및 옵션 `--collector intake`. `pgmes`와 `intake`는 함께만 사용할 수 있다. |

### 1.2 설계서와 다른 점
- 설계서 §3.2에는 코드를 `experiments/cdc/dbz`에서 `src/intake-pg/`로 이동한다고 명시되어 있다. 실제로는 이동하지 않고 복사했다: `experiments/cdc/dbz`는 비교 시험(`docs/CDC-DEBEZIUM-COMPARISON-20261028.md`)의 증거로 유지된다.
- `raw_changes`는 초기 동기화 스냅샷과 재동기화의 행, 그리고 재동기화의 툼스톤도 `txn_key` `snapshot:<위치 hex>`로 보관한다. 따라서 모든 키의 변경 이력은 스냅샷 또는 스트리밍 변경에서 시작한다.
- 원천에는 설계서 스키마(§3.1)에 없는 네 번째 테이블 `mes_audit`가 있다. 이는 검증 보조 수단이다: writer는 트랜잭션마다 1개의 토큰을 추가하고, 수집기는 이를 `sink_audit`에만 수집하며, `raw_changes`나 `state_rows`에는 기록되지 않는다.

### 1.3 장애 매트릭스
- 실행 일시: 2026-10-28 약 01:22~01:53 KST.
- 원시 자료 위치: `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/s1-matrix-20261028/` (`matrix/results.json`, 실행별 수집기 로그, `matrix.log`, 전후 원천 행 수).
- 코드 형상: 기준 커밋 `2fa0910`. 실행 시점의 코드는 커밋되지 않았으며 diff(`uncommitted.diff`)와 바이너리 해시(`binaries.sha256`)가 해당 폴더에 있다.
- 실행 조건: 6개 장애 유형 × 프라이머리/스탠바이 = 12회 실행.
- 세부 조건:
  - 각 실행마다 새 복제 슬롯 및 빈 싱크를 사용했다.
  - writer는 50 tx/s로 120초 동안 실행되었다(각 실행마다 6001개 트랜잭션 커밋, 0건 실패).
  - 실행당 10회의 kill 또는 장애 종료를 유발했다(`stall_gap` 및 `resync_crash` 제외).
  - 수집기 JVM 힙은 `-Xmx256m`이고 런타임은 JDK 25.0.2이다.
- 판정 방식: `eidos-cdc verify pgmes`와 약 1초마다 표본 추출한 ACK 불변식으로 판정했다(GAP이 열려 있는 동안의 표본은 별도로 계수하며 판정하지 않는다).
- 원천 데이터 상태:
  - 원천은 실행 간에 초기화되지 않아 계속 증가했다.
  - 매트릭스 전 원천 행 수: lot=7452, inspection=48806, defect=5826, mes_audit=18254.
  - 매트릭스 후 원천 행 수: lot=29321, inspection=178255, defect=22346, mes_audit=90266.
  - 따라서 각 실행의 초기 동기화는 더 커진 원천을 복사했다(첫 실행 활성 행 76,090개, 마지막 실행 229,922개).
- WAL 유실 및 재동기화 동작:
  - `stall_gap` 및 `resync_crash`에서는 34~37초 후 보존 WAL 상한 256MB에서 복제 슬롯이 유실되었다.
  - 수집기는 GAP을 기록하고 재동기화로 해소했다.
  - `resync_crash`에서는 재동기화 중 수집기가 1회 중단(장애 종료)되었으며 재시작 시 재동기화를 다시 수행했다.

| 노드 | 장애 | 판정 | 누락/초과/불일치 | 이력 불일치/고아 | ACK 위반/표본 (열린 GAP) | 중복 건너뜀 | audit 트랜잭션 | GAP/재동기화 | 시작 대기 (s) | 따라잡기 (s) | `raw_changes` 행 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 프라이머리 | `hard_kill` | 통과 | 0/0/0 | 0/0 | 0/60 (0) | 1211 | 6001 | 0/0 | 10.0 | 5.9 | 79974 |
| 프라이머리 | `before_sink_commit` | 통과 | 0/0/0 | 0/0 | 0/59 (0) | 487 | 6001 | 0/0 | 10.0 | 6.1 | 94045 |
| 프라이머리 | `after_sink_commit_before_ack` | 통과 | 0/0/0 | 0/0 | 0/62 (0) | 400 | 6001 | 0/0 | 12.0 | 29.6 | 107999 |
| 프라이머리 | `redeliver` | 통과 | 0/0/0 | 0/0 | 0/63 (0) | 355 | 6001 | 0/0 | 12.0 | 7.1 | 122002 |
| 프라이머리 | `stall_gap` | 통과 | 0/0/0 | 0/0 | 0/59 (12) | 0 | 3714 | 1/1 | 12.0 | 8.1 | 253522 |
| 프라이머리 | `resync_crash` | 통과 | 0/0/0 | 0/0 | 0/47 (28) | 0 | 2813 | 1/1 | 14.0 | 9.2 | 280848 |
| 스탠바이 | `hard_kill` | 통과 | 0/0/0 | 0/0 | 0/65 (0) | 1086 | 6001 | 0/0 | 16.1 | 8.2 | 163935 |
| 스탠바이 | `before_sink_commit` | 통과 | 0/0/0 | 0/0 | 0/63 (0) | 261 | 6001 | 0/0 | 16.2 | 8.6 | 177878 |
| 스탠바이 | `after_sink_commit_before_ack` | 통과 | 0/0/0 | 0/0 | 0/63 (0) | 476 | 6001 | 0/0 | 16.2 | 9.2 | 191882 |
| 스탠바이 | `redeliver` | 통과 | 0/0/0 | 0/0 | 0/63 (0) | 402 | 6001 | 0/0 | 18.5 | 9.7 | 205713 |
| 스탠바이 | `stall_gap` | 통과 | 0/0/0 | 0/0 | 0/40 (43) | 0 | 2197 | 1/1 | 18.5 | 12.5 | 419848 |
| 스탠바이 | `resync_crash` | 통과 | 0/0/0 | 0/0 | 0/39 (56) | 0 | 1448 | 1/1 | 20.8 | 30.0 | 447470 |

- "audit 트랜잭션"은 마지막 스냅샷 이후 검사된 `mes_audit` 토큰을 센다. GAP 실행에서는 재동기화 스냅샷 이후의 부분이므로 6001 미만이다.
- 모든 실행에서 `audit_txns_not_in_stream`은 0이었다.
- 매트릭스 종료 후 실행 중인 java나 `eidos-cdc` 프로세스 및 논리 복제 슬롯은 남아 있지 않았다.

### 1.4 verify 확장과 음성 시험
- `verify pgmes` 검증 항목:
  - 원천의 `lot`, `inspection`, `defect` 각각을 `state_rows`와 비교한다(누락, 초과, 불일치).
  - 마지막 스냅샷 이후의 `mes_audit` 토큰을 `sink_audit`과 대사한다.
  - 변경 이력을 검사한다: `history_mismatch` = 가장 최근 `raw_changes` 항목이 `state_rows`와 다른 키; `history_orphans` = 이력은 있으나 `state_rows` 행이 없는 키.
  - `state_equal`은 위 5개 검사 항목이 모두 0이어야 한다.
- 값 비교 방식:
  - 원천 행은 `to_jsonb`에서 오고, 싱크 행은 Debezium JSON에서 온다.
  - 타임스탬프는 RFC3339 인스턴트로 비교한다.
  - 숫자는 정확한 int64로 비교하며, 그렇지 않으면 float64 동등성으로 비교한다.
- 음성 시험(스모크 시험 싱크에서 수작업으로 실행, 보존되지 않음):
  - `state_rows` 행 하나를 변경하면 불일치 1과 `history_mismatch` 1이 발생했다.
  - `state_rows` 행 하나를 삭제하면 누락 1과 `history_orphans` 1이 발생했다.
  - 두 경우 모두 `state_equal`을 거짓으로 만들었다.
- 매트릭스 전 스모크 시험:
  - 프라이머리 전용으로 수행했다.
  - `hard_kill`, `before_sink_commit`, `stall_gap`을 시험했으며 모두 통과했다(원시 자료 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/smoke-s1/`).

### 1.5 판정
- 설계서 §5의 S1 기준(MES 스키마에 대한 장애 매트릭스 통과: 누락/초과/불일치 0, ACK 위반 0, GAP 표출)이 충족되었다.
- 12회 실행 중 12회 모두 통과했다(12/12).
- 모든 복제 슬롯 유실이 GAP으로 표출되었고 재동기화로 해소되었다.
- 추가로 변경 이력 검사(이력 불일치 및 고아) 수치도 모든 실행에서 0이었다.

## 2. S2 시점 고정 사본

### 2.1 산출물
| 파일 | 내용 |
| --- | --- |
| `src/cut.go` | 주 모듈(`eidos-fanout`)의 신규 서브커맨드 `cut <root> <sink-dsn> <slot> <spec.json>` |
| `src/cut_test.go` | 단위 시험 3건(저장된 숫자 리터럴 보존, NULL 거부, 위치 및 spec을 따르는 스냅샷 ID) |
| `src/cdc/cutverify.go` | cut 코드와 독립된 검증기 `eidos-cdc verify-cut <manifest.json> <sink-dsn> [<source-dsn>]` |
| `experiments/vslice/mes-cut.json` | cut spec(테이블 `public.lot`, `public.inspection`, `public.defect`, 키 컬럼 및 컬럼 순서) |
| `experiments/vslice/s2_cut.py` | S2 하네스 |
| `experiments/vslice/vslice.py` | S2-S5 공용 하네스 모듈 |

### 2.2 동작
- `cut`은 단일 REPEATABLE READ READ ONLY 트랜잭션(연결 이름 `eidos-cut`)에서 싱크만 읽는다. 원천에는 연결하지 않는다.
- 해당 트랜잭션에서 슬롯의 커밋 위치 P(커서 `sink_cursor`, 원천 커밋 LSN)와 최신 `sink_coverage` 레코드를 읽는다.
- 이어 `state_rows`에서 각 테이블의 현재 행을 읽는다.
- 거부 조건(종료 코드 3, 이벤트 `cut_refused`): 최신 커버리지 레코드가 GAP인 동안에는 `open_gap`, 최초 스냅샷 이전에는 `no_snapshot`이다.
- 각 테이블은 불변 CSV 세그먼트로 변환된다. 헤더는 없으며 컬럼은 spec 순서, 행은 기본 키 순서로 정렬된다.
- 값은 싱크에 저장된 리터럴을 유지한다. CSV는 빈 문자열과 NULL을 구분하지 못하므로 NULL 값은 거부된다.
- 파일은 `<root>/snapshots/<id>.part/`에 기록되고 동기화된다.
- 매니페스트 `manifest.json`(P, 원천 LSN, 커버리지 상태, spec SHA-256, 싱크 트랜잭션 수, 테이블별 `Path`, `SHA`, `Bytes`, `Rows`)이 기록된 후 폴더 이름이 `<id>`로 변경된다.
- 카탈로그 `<root>/catalog.sqlite`(테이블 `snapshots`, `snapshot_objects`)에 스냅샷을 등록한다.
- 전체 cut은 단일 카탈로그 쓰기 트랜잭션 내에서 실행된다. 카탈로그에 없는 폴더는 중단된 cut의 잔여물이며 다음 cut에서 제거된다.
- 스냅샷 ID는 16진수 P와 spec SHA-256의 앞 8자리 16진수로 구성된다.
- 변경되지 않은 싱크에 대해 다시 cut을 수행하면 파일 쓰기 없이 등록된 스냅샷을 반환한다(`cut_exists`).
- `verify-cut`은 세 가지 항목을 대사한다.
  - 파일: 매니페스트 대비 SHA-256, 크기, 행 수를 대사한다.
  - 변경 이력: 시점 고정 사본이 P까지 `raw_changes`로부터 재생된 상태(위치 <= P인 키별 최신 항목)와 일치하는지 대사한다. 이는 이후 싱크가 얼마나 진행되었든 성립한다.
  - 원천: 시점 고정 사본이 원천 테이블과 일치하는지 대사하며, P 이후 원천이 변경되지 않은 경우에 사용된다.

### 2.3 시험
- 하네스 `experiments/vslice/s2_cut.py`, 프라이머리 노드, 복제 슬롯 `vs_s2`, 수집기 `src/intake-pg`(JVM 힙 `-Xmx256m`).
- 실행 일시: 2026-10-28. 원시 데이터 경로는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/s2-cut-20261028/`(`run/steps.json`, `run/result.json`, 수집기 로그, 카탈로그 및 모든 스냅샷 폴더)이다.
- 실행 시점 코드: 기준 커밋은 `650bf21`이다. 실행 당시 코드는 커밋되지 않은 상태였으며 차분(`uncommitted.diff`)과 바이너리 해시(`binaries.sha256`)가 해당 폴더에 저장되었다.
- 단계:
  - (1) 초기 동기화 완료 후 writer가 120초 동안 50 tx/s를 수행하며 15초마다 시점 고정 사본을 생성하고 변경 이력과 대사했다.
  - (2) writer 정지 및 따라잡기 완료 후 원천과의 대사를 포함한 시점 고정 사본을 생성하고, 동일한 시점 고정 사본을 재요청했다.
  - (3) 256 MB 보존 WAL 상한에서 복제 슬롯이 유실되었다. 재시작된 수집기가 재동기화 중 정지되었고(장애 지점 `during_resync`, 종료 코드 77), GAP이 열려 있는 상태에서 시점 고정 사본을 요청했다.
  - (4) 재동기화 완료 후 원천과 대사하는 시점 고정 사본을 생성하고, 이전의 모든 시점 고정 사본(파일 및 변경 이력)을 다시 대사했다.
- 원천 행 수: 실행 전 lot=30839, inspection=187169, defect=23575, mes_audit=95268, 실행 후 lot=32704, inspection=197869, defect=25023, mes_audit=101268이다.
- writer 및 초기 동기화: writer는 6000건 커밋을 완료했고 실패는 0건이었다. 초기 동기화 소요 시간은 30.0초이다.
- 본 실행 전 스모크 시험:
  - 1차 스모크 시험에서 하네스 결함이 발견되었다. 재동기화 후 writer가 정지되어 싱크가 이미 원천과 같았으므로 따라잡기가 재동기화 커밋을 기다리지 않았고, 하네스가 GAP이 열려 있는 상태에서 시점 고정 사본을 요청했다. 닫힌 GAP까지 대기하도록 하네스를 수정했으며 해당 실행은 `smoke-s2-harness-defect`로 보존했다.
  - 2차 스모크 시험은 실행 중 시점 고정 사본 개수(50초 writer 부하 시 2회, 본 실행은 120초)를 제외한 모든 검증을 통과했다.

### 2.4 결과
| 단계 | 원천 LSN | 커버리지 | 싱크 트랜잭션 | 행 | 바이트 | 생성 시간 (s) | 대사 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 실행 중 1 | `3/6B330878` | `INITIAL_SNAPSHOT` | 811 | 243466 | 13762155 | 7.72 | 이력 일치 |
| 실행 중 2 | `3/6B86F730` | `INITIAL_SNAPSHOT` | 2151 | 246612 | 13939603 | 7.08 | 이력 일치 |
| 실행 중 3 | `3/6BBE9A60` | `INITIAL_SNAPSHOT` | 3759 | 250416 | 14155714 | 7.61 | 이력 일치 |
| 실행 중 4 | `3/6C500CE0` | `INITIAL_SNAPSHOT` | 5295 | 254001 | 14359171 | 6.89 | 이력 일치 |
| 정지 후 | `3/6C771210` | `INITIAL_SNAPSHOT` | 6000 | 255596 | 14450118 | 6.88 | 이력·원천 일치 |
| 재동기화 후 | `3/7E0971C0` | `GAP_RESYNCED` | 6000 | 255596 | 14450118 | 3.77 | 이력·원천 일치 |

- 모든 대사에서 `files_bad` 0, 변경 이력 누락/초과/불일치 0/0/0이었으며, 2회의 원천 대사에서도 원천 누락/초과/불일치 0/0/0이었다.
- 정지 후 및 재동기화 후 사본은 3개 테이블 파일 모두 SHA-256이 동일했다. 재동기화로 재구축된 상태는 GAP 발생 전의 상태와 바이트 단위로 동일했다.
- 변경되지 않은 싱크에 대한 시점 고정 사본 재요청: 0.25초 만에 동일한 ID로 `cut_exists`가 반환되었으며 아무것도 기록되지 않았다.
- GAP 표출 상태:
  - 43.2초 후 복제 슬롯이 유실되었다. 재시작된 수집기가 재동기화 중 종료 코드 77로 종료되어 최신 커버리지 레코드가 GAP으로 유지되었다.
  - GAP 표출 중 시점 고정 사본 요청은 `open_gap`(종료 코드 3, 0.16초)으로 거절되었다. 카탈로그는 요청 전후 모두 5개의 스냅샷을 유지했고 `.part` 폴더는 남지 않았다.
- 재시작 후 재동기화가 GAP을 닫았으며, 따라잡기에는 62.7초가 소요되었다.
- 전체 6개 스냅샷 최종 재대사: 모두 일치했으며 `files_bad`는 0이었다.
- 카탈로그는 성공한 시점 고정 사본당 1개씩 총 6개의 스냅샷을 보존했다.

### 2.5 판정
- 설계서 §5의 S2 기준(시점 고정 사본이 동일 LSN에서의 원천 상태와 일치, GAP 표출 중 요청 거절)이 충족되었다.
- writer 실행 중 생성된 사본은 각각 자체 위치까지의 변경 이력과 일치했고, P 이후 원천이 변경되지 않은 상태에서 생성된 사본은 원천과 일치했다.

## 3. S3 소비자

### 3.1 산출물
| 파일 | 내용 |
|---|---|
| `src/main.go` | 작업 사양의 `Views` 필드(`View` 타입: 뷰 이름 및 "name TYPE" 형식의 CSV 컬럼 정의). DuckDB 워커는 이를 통해 입력당 뷰 1개를 생성한다. 뷰가 없으면 이전 픽스처 `L`/`R`이 변경 없이 적용된다. |
| `src/task_service.go` | 뷰 사용 시 작업은 최대 4개의 입력을 가질 수 있고 입력당 1개의 뷰가 필수이며, 뷰 및 컬럼 이름은 일반 식별자여야 한다. |
| `src/task_service_test.go` | 단위 시험 `TestManagedSpecViews`. |
| `experiments/vslice/consumers.json` | 3개 테이블의 컬럼 타입 및 소비자 SQL 사양. 설계서 §3.4의 소비자 3종(소유자 결정 §7)과 S5 측정에만 사용되는 소비자 3종을 정의한다. |
| `experiments/vslice/s3_consumers.py` | S3 하네스. 컨트롤러 헬퍼는 `experiments/vslice/vslice.py`에 위치한다. |

### 3.2 요청 경로
- 소비자 3종:
  - `yield`: 라인 및 제품별 검사 수와 합격 검사 수(`inspection`과 `lot` 조인).
  - `defect_pareto`: 스테이션 및 코드별 수량 합계와 레코드 수(수량 내림차순 정렬).
  - `lot_trace`: LOT `L0000042`와 해당 검사 및 결함.
- 소비자 요청은 매니페스트의 시점 고정 사본 객체(`Path`, `SHA`, `Bytes`, `Rows`)를 각 1개의 뷰와 함께 입력으로 사용하는 작업 사양이다.
- 역할 `compute`, 리소스 메모리 192 MiB, CPU 400 milli, 스필 2048 MiB, 1 슬롯으로 컨트롤러의 `/submit`에 제출된다.
- 요청은 Admission 및 기존 작업 서비스를 거친다: 고정 사양 SHA, 최대 3회 시도, `publication_intents`를 통한 게시.
- 작업 서비스는 각 시도 전과 게시 전에 입력의 SHA-256을 다시 검사한다.
- DuckDB 워커는 시점 고정 사본 파일만 읽는다. 소비자는 원천에 일체 연결하지 않는다.

### 3.3 시험
- 실행 일시: 2026-10-28.
- 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/s3-consumers-20261028/`(`run/steps.json`, `run/result.json`, 컨트롤러 이벤트 `run/control/controller-events.jsonl`, 작업 저장소 `run/control/tasks.sqlite`, 출력).
- 베이스 커밋은 `650bf21`이며, 커밋되지 않은 diff, 미추적 파일(`untracked.tar`), 바이너리 해시가 해당 폴더에 보관되어 있다.
- 싱크: 초기 동기화 후 writer를 50 tx/s로 60초 동안 실행했다(3001 커밋, 0 실패).
- 따라잡기 16.8초 후 원천 LSN `3/7F7D3EB8`에서 267241개 행으로 시점 고정 사본 1개를 만들고 원천과 일치함을 확인했다.
- 컨트롤러: 용량 메모리 768 MiB, CPU 800 milli, 스필 4096 MiB, 3 슬롯.
- 호스트 및 원천 메트릭은 하네스에서 정상 값으로 공급했다. 수집기 메트릭 기반 Governor 입력은 S4 대상이다.
- 3개 소비자를 함께 제출했다. 각 출력은 DuckDB와 무관하게 Python에서 시점 고정 사본 파일로부터 독립적으로 계산한 동일 결과와 비교했다.
- 이후 각 소비자를 동일한 ID와 사양으로 1회 재제출하고, 동일한 ID에 바뀐 SQL로 1회 재제출했다.
- 스모크 시험: 1차 스모크 시험 실행에서는 3개 소비자를 동시에 제출했으나 2번째와 3번째 소비자가 Admission에서 `START_RATE_LIMIT`(시작 간격 750 ms)으로 거부되었고, 재시도가 없던 하네스가 중단되었다(`smoke-s3-rate-limit`로 보관).
- 하네스는 컨트롤러 내부 예약 경로와 동일하게 일시적 거부인 `START_RATE_LIMIT` 및 `RESOURCE_EXHAUSTED`를 재시도하도록 수정되었다. 2차 스모크 시험은 통과했다.

### 3.4 결과
| 소비자 | 출력 행 | 시도 | 시도 시작→게시 (s) | Python 결과와 일치 | 게시 | 같은 사양 재제출 | 바뀐 사양 재제출 |
|---|---|---|---|---|---|---|---|
| `yield` | 12 | 1 | 0.74 | 일치 | 1회 | `IDEMPOTENT`, 시도 0 | `ID_CONFLICT` (409) |
| `defect_pareto` | 48 | 1 | 0.17 | 일치 | 1회 | `IDEMPOTENT`, 시도 0 | `ID_CONFLICT` (409) |
| `lot_trace` | 31 | 1 | 0.48 | 일치 | 1회 | `IDEMPOTENT`, 시도 0 | `ID_CONFLICT` (409) |

- `defect_pareto`와 `lot_trace`는 Admission 승인 전에 각각 2회씩 `START_RATE_LIMIT`로 거부되었다. `yield`는 즉시 승인되었다.
- `task_publications`는 작업당 1행씩 총 3개 행을 가지며, 각 게시된 파일의 SHA-256은 작업의 출력과 일치한다.

### 3.5 판정
- 설계서 §5의 S3 기준(출력 1회 게시, 재제출 시 멱등)이 3개 소비자 모두에 대해 충족되었다.
- 소비자는 시점 고정 사본만 읽는다. 소비자 1개, 3개, 6개에 대한 원천 읽기 횟수는 S5에서 측정한다.

## 4. S4 Governor 통합

### 4.1 산출물

| 파일 | 내용 |
| --- | --- |
| `src/internal/control/capture.go` | 수집 메트릭 타입, 스트리밍 수집 정책, 임계값(`max_slot_wal_keep_size`의 50%인 보존 WAL 경고, 싱크 지연 64 MiB, 5 s 초과 메트릭), 수집 판정(`RETAINED_WAL_WARNING`, `CAPTURE_GAP`, `CAPTURE_BEHIND`, `CAPTURE_METRICS_STALE`), 감사 기록 `CAPTURE_STATE_CHANGED`, `/status`의 수집 상태(색상 포함). |
| `src/internal/control/capture_test.go` | 단위 시험 4건. |
| `src/internal/control/control.go` | Governor가 호스트 압박과 지표 신선도만으로도 따로 판정한다(같은 임계값, 같은 2 s 회복 지연). 스트리밍 정책이 켜지면 컨트롤러의 모드 함수가 이 정책을 거친다. |
| `src/capture_metrics.go` | `EIDOS_CAPTURE_SLOT`, `EIDOS_CAPTURE_SOURCE`, `EIDOS_CAPTURE_SINK` 설정 시 컨트롤러가 Go에서 초당 1회 샘플링 수행. 원천: `eidos-capture-metrics`로 명명된 단일 모니터링 연결을 통한 `pg_replication_slots` 카탈로그 질의 1회(WAL 헤드, 복제 슬롯 지연, 보존 WAL, `wal_status`, `conflicting`, `max_slot_wal_keep_size`), 테이블 데이터 미조회. 싱크: 커서, 최신 커버리지 기록, 마지막 싱크 커밋 이후 경과 시간. 싱크 지연 = 원천 WAL 헤드에서 싱크에 커밋된 위치를 뺀 값. 메모리 제한 환경의 Local Executor Job에서 수집기를 실행하고 Job의 피크 메모리를 보고하는 서브커맨드 `collector-job <memory-mib> <program> [args...]` 추가. |
| `src/capture_metrics_test.go` | 단위 시험 1건. |
| `src/control_integration.go` | 샘플러 연동. |
| `src/internal/local/local_windows.go` | Job 피크 메모리 리드백. |
| `experiments/vslice/s4_governor.py` | S4 하네스. |

### 4.2 정책

- 수집기는 원천 지연시간과 무관하게 복제 슬롯에서 스트리밍한다.
- 로그 기반 수집기를 일시 중지하면 원천이 보존하는 WAL만 증가한다(설계서 §3.5).

- 소비자는 보존된 사본만 읽고 원천은 절대 읽지 않는다.
- 소비자의 모드는 원천 프로브가 아닌 호스트와 수집 판정을 따른다.
- 호스트 압박, 수집의 따라잡기 지연, GAP, 또는 경고 수준의 보존 WAL 상태에서 일시 중지되거나 Admission에서 거부되는 대상은 소비자다.

- 대규모 원천 읽기(초기 동기화 및 재동기화 스냅샷)에는 `Credit("source")`가 필요하다.
- `Credit("source")`는 원천 프로브가 정상인 동안에만 부여된다.

- 원천이 전혀 응답하지 않을 때도 판정이 소비자를 중지하지는 않는다.
- 이때 스트리밍되는 데이터는 없으며, 이미 보존된 사본은 계속 사용 가능한 상태로 유지된다(S5에서 사용).

- 수집 환경 변수가 없으면 기존 정책이 변경되지 않고 그대로 유지된다(단위 시험).

### 4.3 시험
- 실행: 2026-10-28, 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/s4-governor-20261028/`에 위치한다(`run/steps.json`, `run/result.json`, 초당 1회 Governor 컨트롤러 상태 표본이 포함된 `run/timeline.json`, Admission 감사 기록 `run/control/admission.jsonl`). 기준 커밋은 `650bf21`이며, 커밋되지 않은 diff, 미추적 파일(`untracked.tar`) 및 바이너리 해시가 해당 폴더에 보존되어 있다.
- 프라이머리 노드, 복제 슬롯 `vs_s4`. 수집기는 768 MiB의 Local Executor Job(JVM 힙 `-Xmx256m`)에서 실행되었다. `writer`는 300초 동안 50 tx/s를 목표로 실행되어 12673 커밋, 0 실패를 기록했다.
- 25초 길이의 5개 단계로 진행되었으며, 각 단계에서 경량 소비자 1건(시점 고정 사본 1개에 대한 `defect_pareto`)이 제출되었다:
  - A 기준.
  - B 원천 지연: 하네스가 상한(23.8-26.8 ms)을 넘는 원천 프로브 p99 지연시간 30 ms를 주입했다.
  - C 호스트 부하: 하네스가 호스트 CPU 95%를 주입했다.
  - D 보존 WAL: 실제 상황으로 진행했다. 수집기를 중지하고 복제 슬롯이 `max_slot_wal_keep_size`(256 MB)의 50% 이상을 보존할 때까지 원천에서 WAL을 생성한 후 수집기를 재시작했다.
  - E 복구.
- 원천 프로브 및 호스트 값은 하네스 입력값이다. 수집 지표는 실제 원천 및 싱크에서 수집한 Go 표본이다.

### 4.4 결과
| 단계 | 수집 상태 | 싱크 위치 진행 | 소비자 요청 | 기타 |
| :--- | :--- | :--- | :--- | :--- |
| A 기준 | 24회 표본 모두 `NORMAL` | 진행 | 승인 후 성공 | - |
| B 원천 지연 | 24회 표본 모두 `NORMAL` | 진행 | 승인 후 성공 | 원천 판정 `PAUSED`(`SOURCE_UNHEALTHY`), `Credit("source")` 거부, 최대 싱크 지연 581000 바이트 |
| C 호스트 부하 | 24회 표본 모두 `NORMAL` | 진행 | `HOST_PRESSURE`로 거부 | 소비자 모드 `PAUSED` |
| D 보존 WAL | `NORMAL` | 수집기 중지 중 정지 | `RETAINED_WAL_WARNING`으로 거부 | 경고 시점 보존 WAL 137718968 바이트(상한 268435456의 51.3%), `wal_status` `reserved`, 수집 상태 적색, 운영 상태 적색 |
| E 복구 | `NORMAL` | 진행 | 승인 후 성공 | 소비자 모드 `NORMAL` |

- D 단계 중 `CAPTURE_STATE_CHANGED` 감사 기록: 정상 → `CAPTURE_BEHIND` → `RETAINED_WAL_WARNING` → 정상. 경고는 수집기 재시작 23.0초 후 해제되었다. 복제 슬롯은 유실되지 않았다.
- 종료 시점에 싱크는 원천과 일치했다(`eidos-cdc verify pgmes`: 320227 행, 누락/초과/불일치 0, 이력 검증 0, 감사 대상 트랜잭션 12673건 모두 스트리밍됨, GAP 0). 최종 따라잡기에는 189.8초가 소요되었다.
- Job 내 수집기 메모리: RSS 최대 354.4 MiB, 최대 작업 집합 401.0 MiB를 기록했다.
- 403.7-406.9초(`writer` 종료 후)에 4개 상태 표본에서 `CAPTURE_METRICS_STALE`이 나타났다: 표본 추출기의 원천 및 싱크 조회가 시간 초과(2초)되었다. 해당 시간 동안 소비자는 일시 중지되었다(지표가 없으면 판정은 소비자를 막는 쪽으로 동작한다). 원천 및 싱크 조회가 2초 제한 시간 하나를 공유했기 때문에 느린 원천 조회가 싱크 조회까지 실패시켰다. 현재는 각각 별도의 제한 시간을 가진다. 본 S4 실행에는 이전 코드가 사용되었다.

### 4.5 설계서와 다른 점
- 설계서 §3.5는 수집기에 안정 상태 메모리(RSS) 약 300 MB의 메모리 예산을 부여한다. Windows Job 한계는 RSS가 아닌 커밋 메모리를 계산한다. 512 MiB Job으로 진행한 첫 등록 시도는 초기 동기화 중 중단되었다: JVM이 한계를 초과하여(피크 커밋 메모리 522.7 MiB, `Out of Memory`, `exit 1`) 종료되었으며, 더 작은 원천에서 진행한 512 MiB 스모크 시험의 최대 작업 집합은 365 MiB였다. 해당 시도는 `s4-governor-20261028-job512`로 보존된다. Job 한계는 현재 768 MiB이며, 측정된 RSS 최대값 354.4 MiB는 설계 예산 범위 안에 있다.
- 스모크 시험: 첫 번째 스모크 시험 시도는 하네스의 import 순서 문제로 실패했다. 두 번째 시도는 12개 검사를 모두 통과했다.

### 4.6 판정
- 설계서 §5의 S4 기준(원천 지연 시 수집 유지, 부하 시 소비자 우선 거부)이 충족되었다.
- 12개 검사 모두 통과했다(12/12).
- 수집기가 동작한 모든 단계에서 수집은 `NORMAL` 상태를 유지했고 싱크 위치가 진행되었다. 호스트 부하 및 보존 WAL 경고 시 소비자가 거부되었으며, 복구 후 다시 승인되었다.

## 5. S5 복구·원천 오프라인·원천 읽기 증거

### 5.1 산출물
| 파일 | 내용 |
| --- | --- |
| `src/task_service.go`, `src/main.go` | 작업 사양 필드 `SourceLSN`(입력의 원천 LSN, 스냅샷의 `source_lsn`) 및 `MinSourceLSN`(요청이 받아들이는 가장 오래된 원천 LSN). 요구 위치가 입력보다 최신이면 작업 서비스가 Admission 전에 거부한다. 싱크가 해당 위치를 이미 보존하고 있으면 `SNAPSHOT_OLDER_THAN_REQUIRED`(더 최신 `cut`으로 처리 가능), 보존된 어떤 데이터도 그 위치에 이르지 못하면 `NOT_YET_RETAINED`이다. 거부 시 요구 위치, 입력 위치, 보존 위치를 전달한다. |
| `src/internal/control/capture.go`, `src/internal/control/control.go` | 컨트롤러가 아는 마지막 보존 위치(수집 지표 기준, 싱크가 응답하는 한 원천이 멈춘 동안에도 확인 가능) 및 저널링된 거부 기록. `Decision`에 `detail` 필드를 추가했다. |
| `src/task_service_test.go` | 단위 시험 `TestFreshnessRefusesDataNotRetained`. |
| `experiments/vslice/s5_recovery.py` | S5 하네스. |
| `experiments/vslice/vslice.py` | 원천 문장 로그 지원. 실행 중 원천 프라이머리가 모든 문장과 연결을 기록한다(`log_statement=all`, `log_connections=on`, `log_replication_commands=on`, 연결 이름·사용자·데이터베이스 라인 접두사). 하네스가 컨테이너 로그를 읽어 연결 이름별 문장 수, 신규 연결 수, MES 테이블(`lot`, `inspection`, `defect`, `mes_audit`의 `FROM`/`JOIN`/`COPY`)을 읽은 문장 수를 집계하며 종료 시 설정을 복원한다. `pg_stat_activity` 원천 세션 및 활성 논리 복제 슬롯도 확인한다. |
| `experiments/vslice/consumers.json` | 소비자 6개 측정용 추가 소비자 3종(`station_yield`, `lot_state_mix`, `defect_by_product`). |

### 5.2 시험
- 실행 정보 및 원시 데이터:
  - 2026-10-28 실행, 원시 데이터 경로: `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/s5-recovery-20261028-r2/`.
  - 데이터 구성: `run/steps.json`, `run/result.json`, 창별 원천 문장 로그 요약이 포함된 `run/details.json`, 초기 동기화 원천 로그 `run/source-log-initial-sync.json`, 컨트롤러 이벤트, 작업 저장소, 산출물.
  - 베이스 커밋은 `650bf21`이며 커밋되지 않은 diff, 미추적 파일(`untracked.tar`), 바이너리 해시를 해당 폴더에 보관했다.
- 실행 구성:
  - 프라이머리 노드의 단일 흐름, 복제 슬롯 `vs_s5`를 사용했다.
  - 768 MiB Local Executor Job 내 수집기, Go 수집 지표를 받는 컨트롤러, 원천 문장 로그 기록을 적용했다.
- writer 실행 중 K 강제 종료(50 tx/s, 150 s, 7501 커밋, 실패 0건):
  - 수집기를 12 s 간격으로 3회 강제 종료한 뒤 복제 슬롯에서 재시작하여 따라잡기를 수행했다.
  - 소비자 시도(`lot_trace`) 중 워커를 종료했다.
  - 소비자 시도(`yield`) 중 컨트롤러를 종료하고 동일 실행 폴더에서 재시작하여 재제출 및 멱등 처리를 확인했다.
  - 강제 종료 시점을 고정하기 위해 출력 스테이징 후 3 s 동안 시도를 붙잡아 두었다(워커의 기존 `Fault` 훅).
- writer 정지 상태의 M:
  - 단일 시점 고정 사본에서 소비자 1개, 3개, 6개 구성으로 40 s 창 3회를 측정했다.
- 원천 정지 전 R 대사:
  - 원천을 기준으로 최종 사본을 검증한 뒤, 모든 사본을 재검증했다.
- O 원천 오프라인:
  - 수집기를 정지하고 컨테이너 `eidos-cdc-primary`와 `eidos-cdc-standby`를 정지했다.
  - 최종 사본 대상 소비자, 마지막 보존 위치보다 1바이트 뒤의 요구 위치를 가진 소비자, 이전 사본(K 단계) 대상이면서 최종 사본 위치를 요구하는 소비자를 요청했다.
  - 오프라인 시험 종료 후 컨테이너를 다시 시작했다.
- 하네스 자체 원천 연결:
  - writer `eidos-test-writer`, 검증기 `eidos-test-verifier`, `postgres` 데이터베이스 대상 `psql` 프로브는 Eidos와 분리하여 집계했다.
- 이전 시도 및 결함 수정:
  - 최초 등록 실행(`s5-recovery-20261028`, 현재 폴더 이름 `s5-recovery-20261028-superseded`)은 무효로 판정되었다.
  - 하네스의 테이블 읽기 패턴이 정규식 단어 경계 대신 리터럴 백스페이스 문자를 포함하여 일치하지 않았고, 2건의 테이블 읽기 검사가 동작하지 않았다.
  - 이후 동일 폴더 재실행으로 일부가 덮어씌워졌다.
  - 패턴을 수정하고 실제 원천 문장 로그에서 확인한 후 `s5-recovery-20261028-r2`를 수행했다.
  - 스모크 실행에서 변경 없는 싱크의 `cut`이 위치가 없는 `cut_exists`를 반환하여, 하네스가 매니페스트에서 위치를 읽도록 수정했다.

### 5.3 결과

#### K 강제 종료
- 수집기: 3회 강제 종료(48.7초, 60.8초, 73.1초).
- writer 및 따라잡기(16.1초) 후 싱크는 원천과 일치했다: 380327행, 누락/초과/불일치 0/0/0, 이력 검사 0/0, 7501개 감사 트랜잭션 전수 스트리밍 완료, GAP 0.
- 중복 건너뜀: 249.
- 수집기는 정확히 1회의 스냅샷인 초기 동기화(`INITIAL_SNAPSHOT`)만 수행했다. 모든 재시작은 복제 슬롯에서 재개되었다.
- 강제 종료 구간 동안의 원천 문장 로그: 수집기의 어떤 문장도 MES 테이블을 읽지 않았다.
- 수집기의 연결들은 카탈로그 및 연결 검사를 수행했다(예: `Debezium General` 249개 문장, `Debezium Streaming` 36개, `Debezium Validate Connection` 12개, `Debezium Slot Info` 3개, 재시작 전반에 걸친 27개의 신규 복제 사용자 연결).
- 유일한 테이블 읽기는 하네스의 writer(657)와 검증기(4)에서 발생했다.
- 집계의 양성 대조: 초기 동기화 중 수집기의 스냅샷 읽기 문장이 집계되었다(`Debezium General` 37개).
- 워커 강제 종료(`lot_trace`): 시도 1 강제 종료, 시도 2 게시. 출력은 Python 결과와 일치했으며 1회 게시되었다.
- 컨트롤러 강제 종료(`yield`): 시도 1 중 컨트롤러가 강제 종료된 후 동일한 실행 폴더에서 재시작되었다. 작업이 재개되어 시도 2에서 게시되었으며, 출력은 Python 결과와 일치했다.
- 동일한 ID 및 사양으로 재제출 시 멱등 응답인 `IDEMPOTENT`가 반환되었다.
- 전체 실행에 걸쳐 13개 작업이 각각 정확히 1회 게시되었다(`task_publications`).

#### M 소비자 1, 3, 6개의 원천 읽기
| 소비자 수 | 창 (s) | Eidos 원천 문장 | 새 연결 | MES 테이블 읽기 | 활성 논리 복제 슬롯 | 소비자 결과 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 40 | `eidos-capture-metrics` 40, `Debezium General` 3 | 0 | 0 | 1 | 성공, Python 결과와 일치 |
| 3 | 40 | `eidos-capture-metrics` 40, `Debezium General` 4 | 0 | 0 | 1 | 성공, Python 결과와 일치 |
| 6 | 40 | `eidos-capture-metrics` 40, `Debezium General` 4 | 0 | 0 | 1 | 성공, Python 결과와 일치 |

- 3개 창 모두에서 Eidos 원천 연결 집합은 동일했다: 수집기의 복제 연결(`Debezium Streaming`, walsender), 수집기의 일반 연결 2개(창 내 문장은 `SELECT 1`), 감시 연결 `eidos-capture-metrics`(`pg_replication_slots` 대상 초당 1회 카탈로그 질의).
- 물리 복제 스탠바이의 `walreceiver`가 유일한 다른 walsender이다.
- 소비자, `cut`, 작업 서비스는 원천 연결을 열지 않았다.

#### R 원천 중지 전 대사
- 원천 LSN `3/9C664888`, 380327행에서의 최종 시점 고정 사본: 파일, 이력 및 원천 대사 결과가 모두 일치했다(누락/초과/불일치 0/0/0).
- 해당 실행의 3개 시점 고정 사본 전체에 대한 재대사: 모두 일치했다.

#### O 원천 오프라인
- 두 원천 컨테이너가 모두 중지된 상태에서 수집 상태는 원천 도달 불가(`source_ok` false)를 나타냈고 소비자 모드는 `NORMAL`을 유지했다.
- 마지막 보존 위치는 `3/9C664888`이었다.
- 최종 시점 고정 사본(`MinSourceLSN` = `3/9C664888`)에 대한 신규 `defect_pareto` 요청은 허용되었으며(`WITHIN_BUDGET`), 성공했고 Python 결과와 일치했다.
- 보존 위치보다 1바이트 뒤인 `3/9C664889`를 요구하는 요청은 거부되었다: `NOT_YET_RETAINED`, 세부 정보 "required 3/9C664889, inputs at 3/9C664888, retained up to 3/9C664888".
- 이전 시점 고정 사본(`3/9BB687F8`)을 대상으로 `3/9C664888`을 요구하는 요청은 거부되었다: `SNAPSHOT_OLDER_THAN_REQUIRED`, 세부 정보 "required 3/9C664888, inputs at 3/9BB687F8, retained up to 3/9C664888".
- 컨테이너를 다시 시작했으며, 원천 문장 로그 설정을 초기화했다.

### 5.4 판정
- S5 하네스의 15개 검사가 모두 통과했다.
- 설계서 §1 기준 1~3을 충족한다(4개 기준 종합은 §6 참조).

## 6. 완료 기준 판정

### 6.1 설계서 §1 완료 기준

| 기준 | 내용 | 근거 | 판정 |
| --- | --- | --- | --- |
| 소비자를 1 → 3 → 6개로 늘려도 원천 읽기 동작이 바뀌지 않는다 | 세 창 모두 Eidos의 원천 연결 구성이 같았고, 40 s당 문장 수는 감시 연결 40, 수집기 일반 연결 3-4(`SELECT 1`)였다. 새 연결 0, MES 테이블 읽기 0, 원천을 읽는 복제 연결 1개 | §5.3 M | 충족 |
| 원천 컨테이너가 중지된 상태에서 보존 데이터에 대한 신규 소비자 요청이 성공하고, 마지막 보존 위치보다 최신 데이터를 요구하는 요청은 명시적인 사유로 거부된다 | 신규 요청 성공·Python 결과와 일치; `NOT_YET_RETAINED`(보존 위치보다 1바이트 뒤), 오래된 시점 고정 사본에는 `SNAPSHOT_OLDER_THAN_REQUIRED` | §5.3 O | 충족 |
| 수집기, 컨트롤러, 워커 강제 종료 후 누락 0, 중복 0, 복제 슬롯 스트리밍 외 원천 재읽기 없음 | 수집기 3회 종료 후 싱크가 원천과 일치(누락/초과/불일치 0, 변경 이력 검사 0); 스냅샷은 초기 동기화 1회뿐이고 그 뒤 수집기의 MES 테이블 읽기 0; 워커·컨트롤러 종료 작업은 각각 1회 게시 | §5.3 K | 충족 |
| Governor가 수집 지표를 받아 수집을 보호하고, 소비자가 먼저 지연되거나 거부된다 | 원천 지연 중에도 수집 `NORMAL` 유지; 호스트 부하에서 `HOST_PRESSURE`, 보존 WAL 51.3%에서 `RETAINED_WAL_WARNING`으로 소비자 거부, 복구 후 재승인 | §4.4 | 충족 |

- 수직 기능 "승인된 원천 → 보존 데이터 → 여러 소비자 변환 → 장애 복구 → 원천 오프라인 계산"(설계서 §1)이 MES 원천에서 종단 간 실행되었고, 단계 기준 S1-S5(설계서 §5)가 모두 충족되었다(§1.5, §2.5, §3.5, §4.6, §5.4).

### 6.2 측정 범위와 후속 항목

- **호스트**: 모든 실행은 소유자의 Windows 랩톱에서 수행되었다. 정확성, ACK, 게시, 원천 읽기 결과는 호스트 잡음의 영향을 받지 않는다. 본 보고서의 시간은 단일 측정값이다. 후속 항목으로 통제된 호스트에서 시간과 용량 수치를 측정한다.

- **노드**: S2-S5는 프라이머리 노드에서 실행되었다. 수집기의 스탠바이 경로는 S1 장애 매트릭스(스탠바이 대상 6종 장애, 모두 통과)에서 다루어졌다. 후속 항목으로 스탠바이에서 S2-S5 흐름을 실행한다.

- **Governor 입력**: S4에서 원천 지연과 호스트 부하는 하네스 입력이었고, 수집 지표와 보존 WAL 경고는 실제 값이었다. 후속 항목으로 실제 원천 지연과 호스트 부하를 Governor 입력으로 사용한다.

- **계정**: 수집기는 이제 수집기 계정 `eidos_capture`를, Governor의 수집 지표는 감시 계정 `eidos_monitor`를 사용하며(둘 다 최소 권한 계정), S6(§7)에서 36개 항목 권한 매트릭스와 전체 슬라이스 흐름으로 이를 점검했다. 하네스의 writer와 검증기는 시험 계정 `postgres`를 유지한다.

- **원천 보호 측정**: Debezium Engine의 원천 보호 측정은 별도로 계획되어 있다(설계서 §6, 비교 계획서 §6).

- **초기 동기화 싱크 용량**: 수직 기능 실행 자체(S1-S5)는 자체 싱크에서 완료되었다. Debezium 보호 비교 스모크 시험에서 원천 테이블은 1,000,000행이었고 싱크는 2 GB tmpfs였으며, 초기 동기화가 싱크의 `No space left on device`로 중단되어 해당 실행은 `dbz-smoke1-intake-sink-full`로 보관되었다. 후속 항목으로 `src/intake-pg`로 원천 행 수당 초기 동기화에 필요한 싱크 공간을 측정하고, 이를 바탕으로 대형 테이블의 초기 동기화를 위한 싱크 크기를 산정한다.

- **수집기 메모리**: 초기 동기화 중 JVM이 512 MiB의 커밋 메모리를 초과한 후 수집기 Job 한도는 768 MiB로 설정되었다(§4.5). Windows Job 한도가 커밋 메모리를 계산한다는 점은 Microsoft 문서로 확인되었다(`docs/ENGINE-ENVIRONMENT-NOTES.md` R17).

## 7. S6 최소 권한 계정

### 7.1 산출물

| 파일 | 내용 |
| --- | --- |
| `experiments/vslice/mes_env.py` | 신규 서브커맨드 `accounts` 추가(`up`에서도 실행). 프라이머리에서 두 계정을 생성하거나 갱신하고(스탠바이는 복제로 반영), 프라이머리와 스탠바이에서 이미지 자체 라인보다 앞서도록 `pg_hba` 규칙을 배치한 뒤(첫 번째 일치 라인이 결정) 설정을 다시 불러온다. 수집기 계정 `eidos_capture`(`LOGIN`, `REPLICATION`, `lot`, `inspection`, `defect`, `mes_audit` 테이블에 대한 `SELECT`만 허용, 세션 한도 `CONNECTION LIMIT 4`; `pg_hba`는 `eidosmes` 대상 논리 복제 및 일반 세션만 허용하고 물리 복제(베이스 백업), 다른 모든 데이터베이스, 로컬 소켓 거부) 및 감시 계정 `eidos_monitor`(`REPLICATION` 및 테이블 권한 없는 `LOGIN`, `statement_timeout` 2 s, 세션 한도 `CONNECTION LIMIT 2`, `eidosmes`만 허용)를 구성했다. `PUBLIC`으로부터 `eidosmes` 대상 `TEMPORARY` 권한을 회수했다. |
| `experiments/cdc/engine_pgmes.py` | 수집기의 두 연결(`src/intake-pg`: 복제 연결 및 복제 슬롯을 확인하고 삭제하는 일반 연결) 모두에 `eidos_capture`를 적용했다. 이전에는 `repl`과 수퍼유저 `postgres`를 사용했다. |
| `experiments/vslice/vslice.py` | 컨트롤러의 Go 수집 지표(`EIDOS_CAPTURE_SOURCE`)에 `eidos_monitor`를 적용했다. 이전에는 수퍼유저 `postgres`를 사용했다. |
| `experiments/vslice/s6_least_privilege.py` | S6 하네스. 하네스의 writer와 검증기는 `postgres` 계정을 유지한다. |

### 7.2 시험

- 실행 정보 및 원시 데이터:
  - 2026-10-28 실행, 원시 데이터 경로: `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/s6-least-privilege-20261028-r2/`(`run/summary.json`, `run/matrix.json`, `run/flow.json`, `run/flow/`).
  - 베이스 커밋은 `6106fb5`이며 커밋되지 않은 diff, 미추적 파일(`untracked.tar`), 바이너리 해시를 해당 폴더에 보관했다.
- 프라이머리 권한 매트릭스 N:
  - TCP 경유로 각 계정의 개별 `psql` 세션에서 각 문장을 실행했다.
  - 각 계정이 작업에 필요한 권한과 거부되는 권한에 대해 총 36개 항목을 점검했다.
  - 승인된 테이블 집합 외의 테이블인 `mes_recipe`를 N을 위해 생성한 뒤 삭제했으며, 세션 종료 점검의 대상으로는 `postgres` 세션을 사용했다.
  - 합격/불합격 판정 외 관찰 항목: `REPLICATION` 속성이 수집기 작업 범위를 넘어 허용하는 동작(다른 출력 플러그인 `test_decoding`을 사용하는 복제 슬롯 생성, 이를 통한 변경 내역 읽기, 자신이 생성하지 않은 복제 슬롯 삭제)을 확인했다.
- 프라이머리 슬라이스 P:
  - 복제 슬롯 `vs_s6`, 768 MiB Local Executor Job 환경의 수집기, 원천 문장 로그 활성화(S5와 동일) 조건에서 해당 계정들로 슬라이스를 실행했다.
  - 초기 동기화, 90초 동안 50 tx/s 부하의 writer 실행 및 약 3분의 1 시점에서 수집기 1회 강제 종료 후 복제 슬롯으로부터의 재시작, 따라잡기를 진행했다.
  - 고아 복제 슬롯 경로: 수집기를 정지하고 싱크 테이블을 비운 뒤 수집기를 다시 시작했으며, 수집기가 이전 복제 슬롯을 스스로 삭제하고 다시 초기 동기화하도록 했다.
  - 컨트롤러의 수집 상태를 1초마다 표본 수집하고, 계정별 일반 세션 수를 원천의 `pg_stat_activity`에서 표본 수집했다.
- 하네스 자체 세션 집계:
  - writer `eidos-test-writer`, 검증기 `eidos-test-verifier`, `postgres` 대상 `psql` 프로브 등 하네스 세션은 Eidos와 분리하여 집계했다.
- 이전 시험 및 하네스 결함 수정:
  - 최초 등록 실행인 `s6-least-privilege-20261028`은 하네스 결함으로 13개 점검 중 4개가 실패했으나 원본 그대로 보관했다:
    - 세션 한도 점검이 계정의 이전 세션이 아직 종료 중인 상태에서 시작됨(3개 연결, 2개 거부).
    - 수집기 계정 점검에서 싱크 연결 문자열까지 집계함(싱크는 Eidos 자체 저장소).
    - 고아 복제 슬롯 경로가 의도적으로 싱크를 비우는 동안 발생한 싱크 측 오류까지 원천 수집 지표 점검에 집계함.
    - 인증 전 로그 라인(사용자 `[unknown]`)을 세션으로 집계함.
  - 각 결함을 수정(계정에 세션이 없을 때까지 대기, 원천 포트만 집계, 원천 측만 집계, 사용자 없는 라인 제외 및 문장 0개 확인)한 후 `-r2`를 실행했다.
  - 최초 실행에서도 싱크는 원천과 일치했고 다른 모든 점검은 통과했다.

### 7.3 결과

#### N 권한 행렬
- 36개 점검 항목 중 36개가 예상대로 동작했다.

| 계정 | 허용 (업무) | 거부 |
| --- | --- | --- |
| `eidos_capture` | 승인된 테이블(`lot`) 읽기, `eidosmes`로의 논리 복제 세션(`IDENTIFY_SYSTEM`) | MES 테이블 대상 `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `mes_recipe` 읽기, `public` 내 `CREATE TABLE`, 임시 테이블, `CREATE PUBLICATION`, `eidos_mes_pub`에 테이블 추가, `DROP TABLE`, `ALTER TABLE … REPLICA IDENTITY`, 서버 파일로의 `COPY`, `pg_read_file`, `postgres` 세션 종료, `pg_reload_conf`, 자체 역할 상향 또는 자체 세션 한도 해제, `SET ROLE postgres`, 다른 데이터베이스, 로컬 소켓, 물리 복제인 베이스 백업, 5번째 동시 세션("too many connections for role") |
| `eidos_monitor` | 컨트롤러의 수집 지표 질의 | `lot` 및 `mes_recipe` 읽기, 복제 슬롯 생성 및 삭제, 복제 세션, `CREATE TABLE`, 임시 테이블, 2초 초과 문장(`statement_timeout`에 의한 취소), 다른 데이터베이스, 물리 복제인 베이스 백업, 3번째 동시 세션 |

#### N 관측 항목
- `eidos_capture`는 출력 플러그인 `test_decoding`으로 복제 슬롯을 생성하고, 이를 통해 `SELECT` 권한이 없는 테이블인 `mes_recipe`의 변경 사항을 읽었다.
- `eidos_capture`는 자신이 생성하지 않은 복제 슬롯을 삭제했다.
- PostgreSQL 16 문서(`CREATE ROLE`): 복제 모드로 연결하고 복제 슬롯을 생성하거나 삭제하려면 REPLICATION 속성이 필요하며, 해당 속성을 가진 역할은 "a very highly privileged role"이다.
- 테이블 권한은 수집기 계정이 SQL로 읽는 범위를 한정하며, WAL에서 읽을 수 있는 범위는 REPLICATION 속성에 의해 한정된다.

#### P 흐름
- P 흐름은 프라이머리 노드에서 실행되었다(`-r2`).
- 초기 동기화 시간은 28.0초였다.
- writer는 50 tx/s로 90초 동안 실행되어 4,501건의 커밋을 기록했고 실패는 0건이었다.
- 1회의 수집기 강제 종료 후 복제 슬롯에서 재개되었으며, 4.0초 후 스트리밍이 재개되었고 따라잡기 시간은 15.7초였다.

- 싱크와 원천 일치: 401,403개 행에서 누락/추가/불일치 0/0/0, 이력 검증 0/0을 기록했다.
- 감사 대상인 4,501개 트랜잭션이 모두 스트리밍되었으며, GAP은 0이었다.
- 수집기 강제 종료 전반에 걸쳐 초기 동기화(`INITIAL_SNAPSHOT`)는 정확히 1회만 수행되었다.
- 고아 슬롯 경로: 수집기는 `eidos_capture` 계정으로 기존 복제 슬롯을 삭제(`orphan_slot_dropped`)하고 32.0초 만에 다시 동기화하여 싱크와 원천이 다시 일치했다.

- Governor: 1초 주기 120개 표본에서 수집 상태는 줄곧 `NORMAL`이었다.
- 감시 계정(`eidos_monitor`)의 원천 측 수집 지표는 실패하지 않았다.
- 싱크를 의도적으로 비운 동안 1개 표본에서 싱크 측 오류가 발생했다.

- 원천 문장 로그: 모든 Eidos 세션은 `eidos_capture` 또는 `eidos_monitor`(`eidos-capture-metrics`, 156개 문장)를 사용했다.
- `eidos_capture`의 Debezium 연결 세션은 `Debezium General` 374개 문장, `Debezium Streaming` 38개, `Debezium Validate Connection` 12개, `Debezium Slot Info` 3개였다.
- 수집기 자체 JDBC 연결은 4개 문장(슬롯 점검 및 슬롯 삭제)이었다.
- `postgres`를 사용한 Eidos 세션은 없었다.
- 원천 문장 로그의 80개 MES 테이블 읽기는 모두 `eidos_capture`의 `Debezium General` 세션이었다.
- `eidos_capture`의 복제 명령: `CREATE_REPLICATION_SLOT "vs_s6" LOGICAL pgoutput`, `IDENTIFY_SYSTEM`, 그리고 `publication_names`가 `eidos_mes_pub`인 3회의 `START_REPLICATION`만 사용되었으며 다른 출력 플러그인은 없었다.

- 최대 일반 세션: `eidos_capture` 2개(세션 한도 4), `eidos_monitor` 1개(세션 한도 2).
- 하네스의 `run/summary.json`에 정의된 14개 점검 항목이 모두 통과했다.

### 7.4 판정과 후속 항목
- 수집기와 Governor는 최소 권한의 두 계정으로 S5와 동일한 정확성(싱크와 원천 일치, 1회의 초기 동기화, 복제 슬롯 재개, 고아 슬롯 복구)로 슬라이스를 실행했다.
- 수집기 계정과 감시 계정의 쓰기, DDL, 다른 테이블 및 데이터베이스, 서버 파일, 다른 세션, 역할 변경, 물리 복제, 세션 한도를 초과하는 세션 시도는 모두 거부되었다.
- 이로써 §6.2의 계정 항목을 종료한다.

- **복제 슬롯 감시**: 해당 항목을 완료했다. 상세 내용은 §7.5를 참조한다.
- **REPLICATION 속성 범위**: 공장 원천에 대한 승인 패키지에는 이 속성과 그 범위(N 관측 항목)가 명시한다. 후속 항목으로 원천 DBA와 함께 원천에서 출력 플러그인을 제공하는 방식을 결정한다.
- **스탠바이**: 스탠바이 노드에서 S6 P 흐름 실측을 실행했다. 세부 결과와 검증 내역은 §7.6을 참조한다.
- **다른 엔진**: MySQL, SQL Server, Oracle 계정은 수직 기능 범위 밖이다. 후속 항목으로 엔진별로 동일한 행렬을 실행한다.
- **pg_read_all_stats**: 수집기 유휴 점검(§8.8) 시 heartbeat 주기마다 walsender의 `write_lsn` 및 `reply_time`을 확인하기 위해 수집 계정 `eidos_capture`에 `pg_read_all_stats` 역할을 추가로 부여하였다. 해당 역할은 모든 세션의 통계와 문장 텍스트를 노출하며, S6 회귀 시험 실측(`s6-least-privilege-20261030-stats-r2`)에서 `eidos_capture`가 타 계정 세션의 문장 텍스트(`postgres`의 `SELECT pg_sleep(600)`)를 읽는 동작이 확인되었다[관측]. 다만 테이블 데이터를 읽지 않고 쓰기도 수행하지 않는다. S6 회귀 시험(`s6-least-privilege-20261030-stats-r2`)에서는 권한 매트릭스 37개 항목을 포함해 14개 점검 항목이 모두 통과(14/14)되었다. 원천 DBA 작업 목록 `docs/SOURCE-DBA-CHECKLIST-PG.md`에서는 이를 선택 항목으로 명시하여 원천 소유자의 판단에 위임하며, 권한을 부여하지 않아도 기능 장애 없이 이전처럼 다음 원천 커밋 시점까지 대기한다.

### 7.5 복제 슬롯 감시

#### 산출물
| 파일 | 내용 |
| --- | --- |
| `src/internal/control/capture.go` | `Slot` 타입(이름, 유형, 출력 플러그인, 데이터베이스, 활성 상태, 슬롯을 점유한 세션의 사용자)과 `UnexpectedSlots` 함수를 구현했다. `UnexpectedSlots`는 이름, 유형, 출력 플러그인, 데이터베이스의 네 항목 모두에서 기대 슬롯과 일치하지 않는 모든 슬롯을 보고한다. 기대 슬롯은 Eidos 자체 슬롯(논리, `pgoutput`, `EIDOS_CAPTURE_SOURCE`의 데이터베이스) 및 선언된 슬롯이다. 신규 함수 `ParseKnownSlots`는 `name:physical` 또는 `name:logical:plugin:database` 형식의 선언을 읽으며, 그 밖의 다른 형식은 거부되어 컨트롤러가 시작되지 않는다. 수집 지표는 `slots_checked`와 `unexpected_slots`를 전달하며, 집합의 변경(이름, 유형, 출력 플러그인, 데이터베이스 비교)은 감사 기록에 `UNEXPECTED_SLOTS_CHANGED`로 기록된다. 슬롯을 읽을 수 없는 동안에는 마지막으로 알려진 집합이 유지된다. 소비자를 일시 중지해도 슬롯이 제거되지 않으므로 예기치 않은 슬롯은 보고만 되며 수집 판정을 변경하지 않는다. `/status`는 `capture_state`에 `unexpected_slots`를 표시한다. |
| `src/capture_metrics.go` | 동일한 감시 연결(`eidos-capture-metrics`, `eidos_monitor`)에서 매초 카탈로그 쿼리를 1회 추가 실행하여 `pg_replication_slots`의 모든 슬롯과 슬롯을 점유한 세션의 `pg_stat_activity` 사용자를 조회한다. 쉼표로 구분하는 설정 `EIDOS_CAPTURE_KNOWN_SLOTS`는 스탠바이의 물리 복제 슬롯과 같이 원천이 선언한 원천 자체의 슬롯을 위의 형식으로 선언하며, Eidos 슬롯의 데이터베이스는 `EIDOS_CAPTURE_SOURCE`에서 가져온다. |
| `src/internal/control/capture_test.go` | 단위 시험을 작성했다. 슬롯 분류(외부 슬롯, 선언되지 않은 원천 슬롯, 다른 출력 플러그인 또는 다른 데이터베이스를 사용해 Eidos 이름을 재사용하는 슬롯, 선언된 이름을 `test_decoding` 논리 슬롯으로 또는 다른 출력 플러그인으로 재사용하는 슬롯), 거부되는 선언 형식, 변경 시에만 감사 기록 작성, 슬롯을 읽을 수 없는 동안 마지막으로 알려진 집합 유지, 판정 불변을 검증한다. |
| `experiments/vslice/slot_watch.py` | 실측 하네스이다. |

#### 실측
- 실행 정보 및 원시 데이터:
  - 2026-10-28 실행, 원시 데이터 경로: `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/slot-watch-20261028-r2/`(`summary.json`, `timeline.json`, `control/admission.jsonl`).
  - 베이스 커밋은 `cb7fca8`이며 커밋되지 않은 diff, 미추적 파일(`untracked.tar`), 바이너리 해시를 해당 폴더에 보관했다.
- 실행 환경 및 설정:
  - 프라이머리에서 수집기는 `eidos_capture` 계정으로 자체 복제 슬롯 `vs_slotwatch`에서 스트리밍했다.
  - 컨트롤러의 수집 지표는 `EIDOS_CAPTURE_KNOWN_SLOTS=standby1:physical,eidos_probe_known:physical`(스탠바이를 위한 프라이머리의 물리 복제 슬롯 및 추가로 선언된 물리 복제 슬롯 1건) 설정과 함께 감시 계정 `eidos_monitor`로 실행되었다.
  - `/status` 표본은 매초 1회씩 총 35회 수집되었다.

| 단계 | `eidos_capture`의 문장 | 보고된 슬롯 | 감지 시간 |
| --- | --- | --- | --- |
| 1 | 기준선: 문장 없음 | 없음 | 0.0 s |
| 2 | `pg_create_logical_replication_slot('eidos_probe_watch', 'test_decoding')` | `eidos_probe_watch` (논리, `test_decoding`, 비활성) | 0.9 s |
| 3 | `eidos_capture`로 `pg_recvlogical` 세션을 실행하여 `eidos_probe_watch` 점유 | `eidos_probe_watch` (활성, 사용자 `eidos_capture`) | 2.2 s |
| 4 | `pg_create_physical_replication_slot('eidos_probe_watch_phys')` | `eidos_probe_watch`, `eidos_probe_watch_phys` (물리) | 0.0 s (첫 번째 폴링에서 이미 보고됨) |
| 5 | `pg_create_logical_replication_slot('eidos_probe_known', 'test_decoding')` (선언된 이름 재사용) | 위의 두 슬롯과 함께 `eidos_probe_known` (논리, `test_decoding`) | 0.8 s |
| 6 | 세 슬롯에 대해 `pg_drop_replication_slot` 실행 | 없음 | 0.6 s |

- 관측 결과 및 감사 기록:
  - 감사 기록에는 정확히 네 건의 `UNEXPECTED_SLOTS_CHANGED` 항목([`eidos_probe_watch`], [`eidos_probe_watch`, `eidos_probe_watch_phys`], [`eidos_probe_known`, `eidos_probe_watch`, `eidos_probe_watch_phys`], [])이 기록되었다.
  - 슬롯 활성화 자체만으로는 감사 기록 항목이 생성되지 않았다.
  - 35회 표본 전체에서 판정은 비어 있었고 모드는 `NORMAL`, `slots_checked`는 true였으며 수집 지표 오류는 없었다.
  - `summary.json`의 10개 검사를 모두 통과했다.
  - `standby1` 및 수집기 자체 슬롯 `vs_slotwatch`는 한 번도 보고되지 않았다.
- 이전 실행 시도:
  - `slot-watch-20261028-env-missing`: 하네스가 `EIDOS_VS_BIN`을 설정하지 않아 컨트롤러가 시작되기 전에 중단되었다. 원천에 복제 슬롯을 남기지 않았다.
  - `slot-watch-20261028`: 이름만 비교(베이스 커밋 `7f0b6b2`)했으며, 9개 검사 중 9개를 통과했고 슬롯이 0.6-1.0 s 이내에 보고되었다. 위의 수정 후 `-r2`로 대체되었으며 있는 그대로 보관되었다.

#### 판정과 후속 항목
Governor는 감시 계정만으로, S6에서 수집기 계정이 생성할 수 있다고 관측된 복제 슬롯을 약 1초 이내에 보고하고, 해당 슬롯을 점유한 세션의 사용자를 명시했다. 선언된 이름을 재사용한 슬롯도 보고되었다. 집합의 변경은 감사 기록에 기록되었다. 수집과 소비자는 이로 인해 일시 중지되지 않는다.

- **Eidos 슬롯의 출력 플러그인**: 다른 출력 플러그인 또는 다른 데이터베이스를 사용하는 Eidos 자체 슬롯의 경우는 단위 시험으로만 검증되었다. 후속 항목으로 수집기 슬롯을 `test_decoding`으로 재생성하는 실측 단계를 수행한다.
- **보고 경로**: 보고는 `/status`와 감사 기록에 존재한다. 후속 항목으로 예기치 않은 슬롯이 경보를 발생시키거나 판정을 변경해야 하는지 소유자와 결정한다.
- **알려진 슬롯 목록**: `EIDOS_CAPTURE_KNOWN_SLOTS`는 수동으로 설정된다. 후속 항목으로 공장 원천의 승인 패키지에서 이를 가져오도록 한다.
- **스탠바이**: 복제 슬롯 감시의 각 단계를 스탠바이 노드에서도 동일하게 실행했다. 세부 실측 결과는 §7.6을 참조한다.

### 7.6 스탠바이 실측

2026-10-29에 복제 슬롯 감시와 S6 최소 권한(P 흐름) 실측을 스탠바이 노드에서 실행했다. 원천 PostgreSQL 16 환경에서 스탠바이에 논리 및 물리 복제 슬롯을 구성하고, 수집기와 수집 지표가 스탠바이 환경에서도 세션 한도 내에서 정상 작동하며 슬롯 변경을 감시하는지 검증했다.

- **실행 일시 및 바이너리**: 2026-10-29 실행되었으며, §8.7과 동일한 바이너리 해시의 `bin-v1cols` 폴더 바이너리를 사용했다.
- **시험 도구 및 옵션**: `slot_watch.py` 및 `s6_least_privilege.py`에 추가된 `--node standby` 옵션을 사용했다(`v1_schema.py`는 기존 지원).
- **원시 자료 보관**: `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/` 하위에 기준 커밋 `a2e1ce1`, 미커밋 diff, 시험 도구 파일 및 바이너리 해시를 보관했다.
- **실행 후 상태**: 프라이머리 복제 슬롯은 `standby1`만 남았고 스탠바이 슬롯은 전무하며, `lot` 컬럼(`lot_id,product,line,started_at,state`) 및 복제 식별자 `d`, 발행 `eidos_mes_pub`(`lot`, `inspection`, `defect`, `mes_audit`)가 유지되었고 스탠바이의 `postgresql.auto.conf`에는 복제 설정만 보존되었다.

#### 복제 슬롯 감시

수집기는 스탠바이의 슬롯 `vs_slotwatch`에서 `eidos_capture` 계정으로 스트리밍을 수행했고, 수집 지표는 프라이머리와 동일한 `EIDOS_CAPTURE_KNOWN_SLOTS=standby1:physical,eidos_probe_known:physical` 설정으로 스탠바이를 `eidos_monitor` 계정으로 읽었다. 각 단계는 스탠바이에서 `eidos_capture` 계정으로 실행되었으며, 스탠바이 논리 슬롯 생성을 위해 시험 도구가 프라이머리에서 매초 `pg_log_standby_snapshot()`을 호출했다.

| 단계 | 보고된 슬롯 | 감지 시간 |
|---|---|---|
| 기준 상태 (슬롯 없음) | 없음 | 0.0 s |
| `eidos_probe_watch` 생성 | `eidos_probe_watch` (논리, `test_decoding`, 비활성) | 0.4 s |
| `pg_recvlogical` 연결 | `eidos_probe_watch` (활성, 사용자 `eidos_capture`) | 0.8 s |
| `eidos_probe_watch_phys` 추가 | `eidos_probe_watch`, `eidos_probe_watch_phys` (물리) | 0.4 s |
| `eidos_probe_known` 추가 (기선언 이름 재사용) | 위의 두 슬롯과 함께 `eidos_probe_known` (논리, `test_decoding`) | 0.0 s |
| 3개 슬롯 전체 삭제 | 없음 | 1.0 s |

- 첫 보고 시점에 `eidos_probe_known`은 생성 세션인 사용자 `eidos_capture`의 활성 상태로 표시되었다.
- `UNEXPECTED_SLOTS_CHANGED` 감사 기록은 정확히 4회 발행되었다: [`eidos_probe_watch`], [`eidos_probe_watch`, `eidos_probe_watch_phys`], [`eidos_probe_known`, `eidos_probe_watch`, `eidos_probe_watch_phys`], [].
- 32개 표본 전반에서 판정 비어 있음, 모드 `NORMAL`, `slots_checked` true를 유지했고 수집 지표 오류는 없었으며, 10개 검사 항목을 모두 통과했다.

#### S6 P 흐름

- **권한 매트릭스(N) 생략**: 프라이머리로부터 역할이 복제되고 스탠바이의 `pg_hba.conf` 선두 규칙이 프라이머리와 동일함을 확인한 후, `--node standby`로 P 흐름만 실행했다.
- **스트리밍 및 쓰기**: 수집기는 스탠바이 슬롯 `vs_s6`에서 스트리밍하고 수집 지표·문장 로그·세션 수는 스탠바이에서 측정했으며, writer는 프라이머리에 90초간 50 tx/s로 4,501개 커밋(실패 0건)을 기록했다.
- **동기화 및 장애 복구**: 초기 동기화 시간은 41.0초였다. 1회의 수집기 강제 종료 후 복제 슬롯에서 재개되었으며, 4.7초 후 스트리밍이 재개되었고 따라잡기 시간은 19.9초였다. 강제 종료 전후를 통틀어 `INITIAL_SNAPSHOT`은 정확히 1회 기록되었다.
- **원천과 싱크 정합성**: 싱크와 원천 일치는 423,315개 행에서 누락/추가/불일치 0/0/0, 이력 검증 0/0이었으며, 4,501개 감사 트랜잭션 전체가 스트림에 반영되었고 GAP은 0이었다.
- **고아 슬롯 경로**: 수집기가 `eidos_capture` 계정으로 기존 슬롯을 삭제하고 39.8초 만에 재동기화하여 싱크와 원천 일치를 다시 확인했다.
- **표본 및 수집 상태**: 1초 주기 132개 표본에서 수집 상태는 항상 `NORMAL`이었고 원천 측 지표 오류는 없었으며(의도적으로 싱크를 비운 1개 표본에서만 싱크 측 오류 발생), 13개 검사 항목을 모두 통과했다.
- **문장 로그 및 세션 한도**: 스탠바이의 모든 Eidos 세션은 `eidos_capture` 또는 `eidos_monitor`(`eidos-capture-metrics` 354문장)를 사용했고 `postgres` 세션은 없었다. 86회의 MES 테이블 읽기는 모두 `eidos_capture`의 `Debezium General`(373문장) 세션이었으며, 복제 명령(`CREATE_REPLICATION_SLOT "vs_s6" LOGICAL pgoutput`, `IDENTIFY_SYSTEM`, 3회의 `START_REPLICATION`) 외 다른 출력 플러그인은 없었다. 정상 세션 피크는 `eidos_capture` 2개(세션 한도 4), `eidos_monitor` 1개(세션 한도 2)를 기록했다.
- **§7.3 프라이머리 대비**: 프라이머리 P 실측(초기 동기화 28.0초, 재시작 4.0초, 따라잡기 15.7초, 401,403개 행, 고아 슬롯 재동기화 32.0초, 120개 표본) 대비 초기 동기화, 재개, 따라잡기, 고아 슬롯 재동기화 시간이 모두 길었으며, 원인은 이 실행에서 분리하지 않았다.

#### 판정

스탠바이 노드를 원천으로 하는 복제 슬롯 감시 및 S6 P 흐름은 모든 검사 항목을 통과했다. 수집기와 수집 지표는 최소 권한의 두 계정과 세션 한도 안에서 스탠바이의 복제 슬롯으로 슬라이스를 실행했고, 싱크와 원천이 일치했으며, 슬롯 집합의 변경은 감사 기록에 기록되었다.

- **권한 매트릭스(N 흐름)**: 스탠바이에서는 롤 복제와 `pg_hba.conf` 일치만 확인하고 N 흐름을 재실행하지 않았다. 후속 항목으로 기대 거부 문구를 스탠바이에 맞춘 N 행렬을 스탠바이에서도 실행한다.
- **프라이머리 스냅샷 의존**: 스탠바이 논리 슬롯 생성을 위해 시험 도구가 프라이머리에서 매초 `pg_log_standby_snapshot()`을 호출하는 환경에서만 검증되었다. 후속 항목으로 프라이머리 스냅샷 호출 주기가 길거나 부하가 높은 운영 조건에서의 스탠바이 논리 슬롯 생성 지연 및 대기 동작을 평가한다.

## 8. 원천 스키마 승인 범위·변경 감지 (V1)

설계 문서 `docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md` §4 및 §8의 원천 스키마 목록과 변경 감지를 구현했다. 2026-10-28 소유자 결정(해당 문서 §10)에 따라 변경 감지 시 신규 시점 고정 사본 생성을 차단하고, 수집 지표 연결에서 1분 간격으로 검사를 수행하며, 시점 고정 사본 저장소의 `catalog.sqlite`에 결과를 저장한다.

### 8.1 산출물

| 파일 | 내용 |
| --- | --- |
| `src/internal/control/schema.go` | 승인 범위 및 관측 타입(`TableSchema`: 이름, OID, replica identity, 위치·타입·NOT NULL 정보를 포함한 컬럼, 기본 키, 발행된 컬럼; `SourceSchema`: `UnapprovedPublished` 개수 및 SHA-256 `Fingerprint()`; `Approval`: 버전, 승인자, 시각, `publication`)을 정의했다. `CompareSchema`는 `table_missing`, `table_recreated`(OID 변경), `column_added`, `column_removed`, `column_type`, `column_not_null`, `column_position`, `primary_key`, `replica_identity`, `publication_membership`, `publication_columns`, `unapproved_published_count` 변경 유형을 반환한다. `SinkKeyDrift`는 신규 싱크 행 `raw_changes`의 JSON 키와 승인된 컬럼을 비교한다(`sink_keys`). `Controller.UpdateSchema`는 변경 집합이 변경될 때만 `SCHEMA_DRIFT_CHANGED`를 감사 기록에 기록하며, 검사 실패 시 마지막으로 알려진 변경 사항과 차단 표시(fence)를 유지한다. `/status`에 `schema_state`를 추가했다. 수집 판정은 변경에 의해 영향받지 않는다. |
| `src/internal/control/schema_test.go` | 12개 케이스로 `column_position`을 제외한 모든 카탈로그 변경 유형(각각 지문 변경 여부 검증 포함)을 검증하고, 미승인 개수가 어떤 테이블도 차단 표시하지 않고 이름을 갖지 않는 동작, 싱크 키 변경, 변경 발생 시에만 감사 기록 수행, 검사 실패 시 기존 변경 유지, 수집 판정 유지를 검증하는 단위 시험을 구현했다. |
| `src/schema_check.go` | 스키마 검사를 구현했다. 시점 고정 사본 저장소의 `catalog.sqlite`에 카탈로그 테이블 `schema_approvals`, `schema_observations`, `schema_fences`를 구성했다. 검사당 하나의 SQL 문(`/* eidos:schema-check */` 태그)을 기존 수집 지표 연결 `eidos-capture-metrics`에서 `eidos_monitor` 계정으로 실행한다. 시스템 카탈로그(`pg_class`, `pg_attribute`, `pg_constraint`, `pg_publication_tables`)와 WAL 위치만 조회하며, 승인 범위를 벗어난 발행 테이블의 개수만 반환하고 이름은 반환하지 않는다. 싱크 키 비교는 마지막 검사된 seq보다 최신인 `raw_changes` 행을 읽는다. 원천 및 싱크 읽기는 2초 단일 데드라인을 공유한다. 시점 고정 사본 생성이 카탈로그 락을 점유하더라도 수집 지표가 지연되지 않도록 별도 고루틴에서 카탈로그 쓰기를 실행한다. 신규 명령어 `schema-approve <catalog> <dsn> <publication> <approver> <tables>`는 원천을 관측하고 다음 승인 버전을 저장하며 모든 차단 표시를 해제한다. |
| `src/capture_metrics.go` | `EIDOS_SCHEMA_CATALOG`가 설정되었을 때, 수집 루프에서 `EIDOS_SCHEMA_EVERY` 표본마다(기본값 60, 즉 초당 1회 표본 기준 1분) 검사를 실행한다. |
| `src/cut.go` | 미해결 GAP 검사(open-GAP check) 후, 사양(spec)에 포함된 테이블 중 하나라도 `schema_fences`에 존재하면 사유 `schema_drift`(종료 코드 3)로 시점 고정 사본 생성을 거부한다. 이미 등록된 사본은 사용 가능한 상태로 유지된다. |
| `src/main.go` | `schema-approve` 명령어를 등록했다. |
| `experiments/vslice/v1_schema.py` | 신규 파일로, 실환경 검증용 하네스(live harness)를 구현했다. |

### 8.2 동작

- **승인 테이블 차단 표시**: 승인된 테이블에 변경(drift)이 발생하면 해당 테이블에 차단 표시(`schema_fences`)를 설정한다. 변경 사항을 원복하더라도 차단 표시는 유지되며, 새로운 승인 버전(`schema-approve`)이 등록되어야만 해제된다. 차단 표시 해제는 오직 `schema-approve` 명령어로만 가능하다.

- **범위 외 발행 테이블 감지**: 승인 범위를 벗어난 테이블이 `publication`에 추가된 경우(`unapproved_published_count`), 이는 `/status`에 보고되고 감사 기록에 기록되지만 어떤 테이블에도 차단 표시를 설정하지 않으며 대상 테이블의 이름도 저장하지 않는다.

- **싱크 키 변경 유지**: `sink_keys` 변경은 새로운 승인 버전이 등록될 때까지 유지된다.

- **시점 고정 사본 생성 차단**: 사양에 정의된 테이블 중 하나라도 `schema_fences`에 포함되어 있으면 사유 `schema_drift`(종료 코드 3)로 신규 시점 고정 사본 생성을 거부한다. 이미 등록된 사본은 계속 사용할 수 있다.

- **검사 주기 및 상태 유지**: 검사는 수집 지표 연결에서 기본 1분 간격으로 수행되며, 검사 실패 시 마지막으로 알려진 변경 사항과 차단 표시를 유지한다. 변경 집합이 변경될 때만 `SCHEMA_DRIFT_CHANGED` 감사 기록을 남기며, 수집 판정은 변경에 의해 영향받지 않는다.

### 8.3 실측

- **실행 정보**: 2026-10-28에 실행되었으며, 원시 데이터는 다음 경로에 보관되었다:
  `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/v1-schema-20261028-r2/`
  (`summary.json`, `timeline.json`, `control/admission.jsonl`, `store/catalog.sqlite`).
  기준 커밋은 `cca7e18`이며, 커밋되지 않은 diff, 미추적 파일(`untracked.tar`), 바이너리 해시도 해당 폴더에 유지된다.
- **원천 및 수집기 설정**: 프라이머리 원천에서 실행되었다. 수집기는 `eidos_capture` 계정으로 자체 복제 슬롯 `vs_v1schema`에서
  스트리밍했다. 컨트롤러 수집 지표는 `eidos_monitor` 계정으로 실행했으며,
  실행 시간 단축을 위해 결정된 60초 대신 `EIDOS_SCHEMA_EVERY=10`(10초)을 적용했다.
- **승인 범위 및 변경 절차**: 승인 대상 테이블 집합은 `public.lot`, `public.inspection`, `public.defect` 및
  하네스가 생성·발행한 프로브 테이블 `public.eidos_probe_v1`(수집기는 미수집)이다. 발행은 `eidos_mes_pub`를 사용했다.
  각 변경은 `postgres` 계정으로 수행되었으며, 감지 후 하네스가 소유자 역할을 대신해 승인자 `v1-harness`로 새 승인 버전을
  저장했다. 총 9개 승인 버전, 150개 `/status` 표본, 21개 관측이 저장되었다.

| 단계 | 문장 | 보고된 변경 | 감지 시간 | 해제 시간 |
|---|---|---|---|---|
| 1 | `ALTER TABLE public.eidos_probe_v1 ADD COLUMN c int` | `column_added` (c), `publication_columns` ([id a b] -> [id a b c]) | 8.0 s | 9.8 s |
| 2 | `ALTER COLUMN c TYPE bigint` | `column_type` (c integer -> bigint) | 9.8 s | 9.6 s |
| 3 | `ALTER COLUMN c SET NOT NULL` | `column_not_null` | 9.9 s | 9.7 s |
| 4 | `DROP COLUMN c` | `column_removed`, `publication_columns` | 9.7 s | 9.5 s |
| 5 | `DROP CONSTRAINT eidos_probe_v1_pkey, ADD PRIMARY KEY (id, a)` | `primary_key` ([id] -> [id a]) | 10.0 s | 9.6 s |
| 6 | `ALTER TABLE public.lot REPLICA IDENTITY FULL` | `public.lot`의 `replica_identity` (d -> f) | 9.8 s | 되돌린 뒤 9.6 s에 변경 해제, 승인 전까지 차단 표시 유지 |
| 7 | 단일 트랜잭션에서 `public.eidos_probe_v1`을 발행 `eidos_mes_pub`에서 제거 후 컬럼 `(id, a)`로 재추가 | `publication_columns` ([id a b] -> [id a]) | 9.6 s | 9.4 s |
| 8 | `ALTER PUBLICATION eidos_mes_pub DROP TABLE public.eidos_probe_v1` | `publication_membership` | 10.0 s | 9.6 s |
| 9 | `public.eidos_probe_v1b` 생성 및 발행 `eidos_mes_pub`에 추가 | `unapproved_published_count` (1 -> 2), 차단 표시된 테이블 없음 | 9.9 s | 되돌린 뒤 9.9 s에 변경 해제 |

- **시점 고정 사본**: 기준 시점 고정 사본(ID `000000039ff51598-7dd93100`)은 성공했다.
  `public.lot`에 차단 표시가 있는 동안에는 시점 고정 사본 생성이 거부되었고(exit 3, `schema_drift`, `["public.lot"]`),
  변경 사항을 되돌린 후에도 새 승인 전까지는 거부가 유지되었다(exit 3). 승인 후에는 중간 싱크 쓰기가 없어
  동일 ID의 `cut_exists`를 반환했다. 실측 종료 시 남은 차단 표시는 없었다. 모든 감지는 1회 점검 간격 이내에 완료되었으며
  (통과 한도: 간격 + 3 s), 감지 및 해제마다 각각 기록되어 총 18건의 `SCHEMA_DRIFT_CHANGED` 감사 기록 항목이 남았다.
  `CAPTURE_METRICS_STALE` 판정은 없었으며 `summary.json`의 13개 점검 항목이 모두 통과했다.
- **`eidos_monitor`**: 원천 문장 로그에 기록된 `eidos_monitor` 문장은 태그된 스키마 점검 문장 22건,
  수집 지표 표본 추출기 문장 446건, 기타 0건이었으며, 테이블 읽기는 0건, 최대 세션 수는 1개였다.
  `eidos_probe_v1b`와 승인 범위 외 발행 테이블인 `mes_audit`의 이름은 카탈로그 테이블에 전혀 나타나지 않았다.
- **타임아웃 단계**: `postgres` 계정으로 `pg_publication_rel`에 `ACCESS EXCLUSIVE` 락을 16초 동안 유지했다.
  점검은 락 점유 9.9초 후 오류("source: timeout: context deadline exceeded; sink: timeout: ...")를 보고하고
  직전 변경을 유지했으며, 락 해제 5.6초 후 정상으로 복귀했다.
- **원천 복원**: 실측 완료 후 원천은 복제 슬롯 `standby1`만 남기고,
  발행 `eidos_mes_pub` 대상 테이블을 `lot`, `inspection`, `defect`, `mes_audit`로 복구하며,
  `lot`의 `REPLICA IDENTITY`를 기본값으로 되돌려 복원되었다.
- **1차 시도 (`v1-schema-20261028`)**: 13개 점검 중 11개가 통과하여 대체(superseded) 상태로 보관되었다.
  두 실패는 하네스와 점검 시점 처리 문제였다. (1) 문장 로그 판독기는 첫 줄만 유지하는데 하네스가 표본 추출기 문장의
  첫 줄 외 텍스트로 `eidos_monitor` 문장을 분류하여 표본 추출기 문장이 "기타"로 집계되었다.
  (2) 승인 직후 점검이 "점검 중 승인 변경됨"으로 폐기되어 `publication_columns` 감지에 19.8초가 소요되었다.
  하네스가 첫 줄 접두어로 분류하도록 수정하고, 버전이 변경되어도 승인된 테이블 이름 집합이 유지되면
  관측을 비교하도록 `schema_check.go`를 수정하여 해결했다.

### 8.4 판정과 후속 항목

Governor는 감시 계정과 점검당 하나의 태그된 카탈로그 문장만으로 실측의 모든 승인 범위 변경을 1회 점검 간격 이내에 보고하고
감사 기록에 기록했으며, 새 승인 버전이 등록될 때까지 해당 테이블의 신규 시점 고정 사본 생성을 차단했다.
이미 등록된 사본과 수집은 정상적으로 지속되었다.

- **싱크 키 비교 (`sink_keys`)**: 수집 대상 테이블에 갱신을 수행하는 실측 하네스를 실행하여 검증을 완료했다.
  수정 전후 바이너리 대조 결과 및 상세 실측 절차는 §8.5에 기술했다.
- **`column.include.list`**: 수집기 컬럼 필터와 poll 간격을 설정하고 실측 하네스를 실행하여 검증을 완료했다.
  음성 대조 결과 및 상세 실측 절차는 §8.6에 기술했다.
- **점검 간격**: 실측에서는 결정된 60초 대신 실행 단축을 위해 10초(`EIDOS_SCHEMA_EVERY=10`)를 사용했다.
  후속 항목으로 `EIDOS_SCHEMA_EVERY=60` 조건에서 1회 실행한다.
- **화면 배치와 싱크 계정**: 소유자 결정(설계 문서 §10)에 따라 보류되었다.
  후속 항목으로 시각화 작업 착수 전에 이를 결정한다.
- **스탠바이**: V1 단계 실측을 스탠바이에서 실행했다. 세부 실행 결과와 관측 사항은 §8.7을 참조한다.

### 8.5 싱크 키 비교 실측

§8.3 실측에서 다루지 못했던 싱크 키 비교(경로 b)를 단위 시험을 넘어 실측 환경에서 검증했다.
아울러 자동 보안 검토에서 발견되어 커밋 `b615d2c`로 해결된 결함에 대한 대조 실측을 수행했다.
수정 전 수집 루프는 싱크 키를 읽자마자 마지막 비교 싱크 seq를 전진시켜, 원천 문장이 실패하거나
관측이 누락되었을 때 해당 검사가 읽은 싱크 행을 비교하지 못하는 결함이 있었다.
수정 후에는 카탈로그 고루틴이 키 비교를 완료한 뒤에만 seq가 전진하도록 개선되었다.

- **하네스 및 수집 설정**: 신규 하네스인 `experiments/vslice/v1_sinkkeys.py`를 사용했다.
  수집기는 복제 슬롯 `vs_v1sink`로부터 프라이머리 원천의 `public.lot`을 수집한다.
  승인 버전의 대상 범위는 `public.lot`, `public.inspection`, `public.defect`이며,
  검사 주기는 `EIDOS_SCHEMA_EVERY=10`으로 지정했다.
- **실행 및 데이터 보관**: 2026-10-29에 동일 단계를 대상으로 커밋 `b615d2c` 기반의 수정 후
  바이너리(`v1-sinkkeys-20261029-fixed`)와 음성 대조군인 `ab9a280` 기반의 수정 전
  바이너리(`v1-sinkkeys-20261029-old`)를 실행했다.
  실측 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/` 하위에 보관되었다.
  각 폴더에는 `summary.json`, `timeline.json`,
  감사 기록(`control/admission.jsonl`), 베이스 커밋, 바이너리 해시, 하네스 파일이 저장되었다.

| 단계 | 문장 | 수정 후 바이너리 | 수정 전 바이너리 |
| --- | --- | --- | --- |
| `transient` | `postgres` 권한으로 검사 직후 `ALTER TABLE public.lot ADD COLUMN v1probe int`, 1개 행에 `v1probe = 1`로 `UPDATE`, `ALTER TABLE public.lot DROP COLUMN v1probe` 실행 (두 검사 사이에만 컬럼이 존재하여 카탈로그 문장은 미인지) | 변경 발생 8.5초 후 `public.lot`에 대한 `sink_keys` 변경 감지(`[line lot_id product started_at state] -> [line lot_id product started_at state v1probe]`), `public.lot` 차단 표시(fence), 시점 고정 사본 거부(exit 3, `schema_drift`, `["public.lot"]`), 신규 승인 버전 적용 후 변경 해제(9.6초) 및 시점 고정 사본 생성 성공 | `public.lot`에 대한 `sink_keys` 변경 감지(상세 내용 동일), `public.lot` 차단 표시 및 시점 고정 사본 거부 발생, 신규 승인 버전 적용 후 변경 해제 및 시점 고정 사본 생성 성공 |
| `source_err` | `postgres` 권한으로 발행(publication) 카탈로그에 대해 `REVOKE SELECT ON pg_catalog.pg_publication_tables FROM PUBLIC`을 실행하여 원천 문장 실패("permission denied for view pg_publication_tables")를 유도하고 동일 일시 컬럼 변경 수행 후 `GRANT SELECT ... TO PUBLIC` 실행 | 싱크 행 도착(0.8초) 및 원천 검사 실패(8.1초) 후 복구 다음 검사(권한 복구 9.6초 후)에서 `sink_keys` 변경 감지, 차단 표시 및 시점 고정 사본 거부(exit 3), 신규 승인 버전 반영 후 해제(9.8초) 및 잔여 차단 표시 없음 | 싱크 행 도착(0.3초) 및 원천 검사 실패(8.5초) 후 복구 다음 검사(9.8초)에서 변경이 보고되지 않고 키 누락 |

- **대조 단계와 시점 고정 사본**: 단일 `public.lot` 행을 일반 `UPDATE`한 대조 단계에서는
  싱크 키와 승인 버전 컬럼이 일치하여 변경이 없었고, 두 바이너리 모두 기준 시점 고정 사본 생성에 성공했다.
  `summary.json` 검사 항목은 수정 후 바이너리 10건, 누락을 정상 기대하는 수정 전 바이너리 8건 모두 통과했다.
- **원천 복구**: 실측 완료 후 프라이머리 원천은 이전 상태와 동일하게 복구되었다.
  복제 슬롯은 `standby1`만 유지되었고, `eidos_monitor`의 `pg_publication_tables` 조회 권한 복구,
  `lot` 컬럼 `lot_id, product, line, started_at, state`, replica identity 기본값이 확인되었다.

싱크 키 비교는 보관된 싱크 행만으로 카탈로그 조회가 확인할 수 없는 컬럼 변경을 식별했다.
또한 커밋 `b615d2c`를 적용함으로써 원천 문장이 실패한 검사가 읽은 싱크 행도 다음 검사에서 비교하여
변경 감지 및 차단 표시가 완결됨을 확인했다.

### 8.6 수집기 컬럼 필터와 poll 간격

원천 변경 시각화 설계 문서(`docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md` §5.4, §10)에 따라, 초기 동기화 및 재동기화 스냅샷이 JDBC로 테이블을 직접 조회하므로 발행 컬럼 목록 지정만으로는 미승인 컬럼이 `raw_changes`와 `state_rows`로 유입되는 현상을 방지할 수 없다는 점을 고려하여 2026-10-28 수집기에서 Debezium `column.include.list`를 통해 컬럼을 필터링하기로 결정했다. 이와 별개로 Debezium 원천 보호 비교는 `poll.interval.ms` 100으로 등록되어 `PROTECTED` 판정을 받았다(`docs/PROTECTION-DBZ-RESULT-PG-20261029.md`; 기본값 500 ms에서는 사전 확인 블록의 수집 지연 p99가 1,040.5 ms였다).

| 파일 | 내용 |
| --- | --- |
| `src/schema_check.go` | 신규 명령 `schema-intake-config <catalog> <base.properties> <out.properties>` 추가. 기본 수집기 속성에 최신 승인 버전의 승인 컬럼을 `schema.table.column` 형태의 `columns=` 항목으로 작성. |
| `src/main.go` | `schema-intake-config` 명령 디스패치 추가. |
| `src/intake-pg/src/main/java/eidos/intake/Main.java` | 선택 속성 `columns`를 점을 이스케이프하여 Debezium `column.include.list`로 매핑(`public.mes_audit` 감사 테이블은 전 컬럼 유지). `EIDOS_DBZ_POLL_MS`에서 `poll.interval.ms` 지정(기본값 100). |
| `experiments/vslice/vslice.py` | `Slice.config`에서 수집기 속성 파일을 선택하도록 지원. |
| `experiments/vslice/v1_intake_columns.py` | 신규 실측 하네스 구현. |

- **실행 환경**: 2026-10-29 프라이머리 원천에서 실측을 수행했다.
  복제 슬롯은 `vs_v1cols`를 사용했다.
- **승인 범위**: `public.lot`, `public.inspection`, `public.defect`를 대상으로 지정했다.
  총 16개 승인 컬럼이 포함되었다.
- **실측 시나리오**: 승인 완료 후 `postgres` 계정으로 `public.lot`에 미승인 컬럼 `v1secret text NOT NULL DEFAULT 'secret-snapshot'`을 추가했다.
  이후 빈 싱크 상태에서 수집기를 기동했다.
- **실행 차수**: `schema-intake-config` 기반 설정을 적용한 `v1-intake-columns-20261029-filtered`를 실행했다.
  음성 대조군으로 기본 `mes.properties`를 사용한 `v1-intake-columns-20261029-unfiltered`를 함께 실행했다.
- **원시 데이터**: `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/` 경로에 보관했다.
  기준 커밋, 미커밋 diff, 바이너리 해시값, 실측 하네스 파일을 포함한다.

| 단계 | 필터 적용 | 필터 미적용(음성 대조) |
| --- | --- | --- |
| 초기 동기화 | `public.lot` 스냅샷 51,796행 수집. 키는 5개 승인 컬럼(`line`, `lot_id`, `product`, `started_at`, `state`)과 정확히 일치하며, `raw_changes` 및 `state_rows` 내 `v1secret` 포함 행 0건. | 스냅샷 52,242행 수집. 52,242행 전량의 두 테이블 모두에 `v1secret` 포함. |
| 스트림 | 1개 행에 `v1secret = 'secret-stream'` 설정 `UPDATE` 발생 후 약 1초 만에 도착. 키는 5개 승인 컬럼만 유지되며 `raw_changes` 어디에도 `secret-` 값 없음. | 키 항목에 `v1secret` 존재 확인. |
| 흐름 (필터 적용 전용) | 컬럼 제거 후 writer를 30초 동안 가동하여 싱크가 24.1초 만에 원천을 정상 추종하며 대사를 완료함(`state_equal` true, 원천 404,931행 = 싱크 라이브 행, 누락/초과/불일치 0건, 1,501개 감사 트랜잭션 전량 스트림 전송 완료, GAP 없음). | 미수행(필터 적용 단독 검증 단계). |
| 수집기 설정 확인 | Debezium 로그상 `poll.interval.ms = 100` 및 17개 패턴(16개 승인 컬럼과 `public\.mes_audit\..*`)의 `column.include.list` 적용 확인. | Debezium 로그상 `poll.interval.ms = 100` 확인, 컬럼 필터 목록 미포함. |

필터 적용 실측 7건과 음성 대조 3건의 점검 항목을 모두 통과했다. 실측 종료 후 원천 환경은 실행 전과 동일하게 슬롯 `standby1`만 남았으며, `lot` 컬럼 구성 역시 `lot_id, product, line, started_at, state` 상태로 원상 복구되었다.

- **승인 버전 반영**: 신규 승인 버전이 등록되면 감독 하위 명령이 설정을 다시 쓰고 수집기를 재기동하며, 수집기는 컬럼이 바뀐 테이블을 복제 슬롯을 유지한 채 Debezium blocking 스냅샷으로 다시 읽는다.
  구현과 실측 결과는 §8.8을 참조한다.
- **싱크 키 비교와의 관계**: 필터 적용 시 미승인 신규 컬럼이 싱크에 도달하지 않으므로 필터 미적용 설정으로 수행한 싱크 키 비교(§8.5)로는 이를 포착할 수 없다.
  설계 문서 §4.4에 명시된 대로 (a) 경로의 카탈로그 검사가 주 탐지 수단으로 유지된다.
- **스탠바이**: V1 하네스 실측을 스탠바이에서 실행하여 기능 검증을 완료했다. 상세 결과 및 잔여 한계점은 §8.7을 참조한다.
- **식별자 검증과 설정 누락**: 자동 보안 점검에서 원천 컬럼명이 검증 없이 설정 및 Debezium 정규식에 반영되던 문제를 확인하여, `schema-intake-config`가 `[A-Za-z0-9_]+` 외의 스키마·테이블·컬럼명을 거부하고 설정을 작성하지 않도록 개선했다.
  수집기도 연결 전 동일 검증과 `column.include.list` 인용 처리를 수행하며, `columns` 설정이 없으면 기동을 중단(exit 2)한다. 모든 컬럼을 받는 `columns=*`는 시험 하네스용(`src/intake-pg/mes.properties`)이며, `schema-intake-config`가 이 줄을 승인 버전의 승인 컬럼으로 대체한다.
  Go 단위 시험(`src/schema_check_test.go`)의 9개 거부 사례 및 설정 치환 검증과 함께 수집기의 비정상 입력 사전 차단 검증, 실환경 재수행(`v1-intake-columns-20261029-filtered-r3`, `v1-intake-columns-20261029-unfiltered-r3`)을 모두 통과했다.
  해당 항목은 보완과 검증이 완료되어 별도의 후속 항목은 없다.

### 8.7 스탠바이 실측

2026-10-29 신규 옵션인 `--node standby`를 적용하여 3개 V1 하네스 실측을 스탠바이 환경에서 실행했다.

- **실행 환경 및 바이너리**: `bin-v1cols` 폴더 바이너리(`94a9674` 수정 반영)를 사용했으며 검사 주기는 10초이다. 기준 커밋, 커밋되지 않은 diff, 하네스 파일, 바이너리 해시 등 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/`에 보관했다.
- **역할 및 접속 구성**: 수집기는 스탠바이(`eidos-cdc-standby`)의 논리 복제 슬롯에서 스트림을 받았고, 컨트롤러의 수집 지표와 스키마 검사는 `eidos_monitor` 계정으로 스탠바이에 연결했다.
- **원천 변경 및 관측**: 원천 변경(DDL, `REVOKE`, 잠금)은 프라이머리에서 `postgres` 계정으로 수행되어 물리 복제를 통해 스탠바이에 반영되었으며, 문장 로그와 세션 수는 스탠바이에서 측정했다.
- **실행 후 상태 확인**: 프라이머리 복제 슬롯은 `standby1`만 남고 스탠바이 복제 슬롯은 없으며, `lot` 컬럼과 replica identity는 이전과 동일하고 `eidos_monitor`의 `pg_publication_tables` 조회가 가능하다. 스탠바이의 `postgresql.auto.conf`에는 복제 설정만 유지되었다.

| 하네스 | 실행 | 결과 |
|---|---|---|
| `v1-schema` | `v1-schema-20261029-standby` | 13개 중 12개 검사 통과 (`check_timeout_then_recovered` 실패) |
| `v1-schema` (재실행) | `v1-schema-20261029-standby-r2` | 13개 중 13개 검사 통과 (잠금 16초 중 10.0초에 시간 초과 오류, 해제 5.8초 후 복구) |
| `v1-sinkkeys` | `v1-sinkkeys-20261029-standby` | 10개 중 10개 검사 통과 |
| `v1-intake-columns` | `v1-intake-columns-20261029-standby-filtered` | 7개 중 7개 검사 통과 (`poll.interval.ms = 100`, 초기 동기화 53,134행, 싱크 추종 31.0초) |
| `v1-intake-columns` (대조군) | `v1-intake-columns-20261029-standby-unfiltered` | 3개 중 3개 검사 통과 (초기 동기화 53,234행 전체와 스트림 행에 `v1secret` 포함) |

스키마 검사 실행(`v1-schema-20261029-standby`)의 세부 관측 결과는 다음과 같다.
- 9개 범위 변경이 모두 단일 검사 주기(3.8~10.0초) 이내에 감지되었으며, 승인 버전 반영 시 변경이 정상 해소되었다.
- 시점 고정 사본은 기준 생성 성공 후 `public.lot` 차단 표시 상태에서 거부(종료 코드 3, `schema_drift`)되었고, 원복 후에도 승인 전까지 거부되다가 승인 버전 반영 후 동일 ID로 `cut_exists`가 반환되었다.
- 18건의 `SCHEMA_DRIFT_CHANGED` 감사 기록이 남았고 `CAPTURE_METRICS_STALE`은 기록되지 않았으며, 미승인 명칭은 저장되지 않았다.
- 스탠바이의 `eidos_monitor` 계정은 태그된 스키마 검사 문장 22건, 샘플러 문장 446건, 기타 문장 0건, 테이블 읽기 0건을 실행했으며 피크 세션 수는 1개였다.
- 1차 실행(`v1-schema-20261029-standby`)에서는 프라이머리의 `pg_catalog.pg_publication_rel`에 대한 `ACCESS EXCLUSIVE` 잠금이 스탠바이 읽기를 차단하지 않아 `check_timeout_then_recovered` 검사가 실패했다.
  원인 조사 결과 프라이머리의 잠금 트랜잭션에서 `pg_log_standby_snapshot()`을 호출하면 스탠바이에 잠금이 반영되어 읽기가 시간 초과로 취소되었고, 호출하지 않으면 약 2초 안에 반영되지 않았다(잠금 WAL 레코드의 전송 시점 등 구체적 원인은 확인되지 않았다).
  하네스의 잠금 단계에 해당 호출을 반영한 재실행(`v1-schema-20261029-standby-r2`)에서는 잠금 16초 유지 중 10.0초에 시간 초과 오류(`source: timeout: context deadline exceeded`)가 보고되었고 잠금 해제 5.8초 후 정상 복구되어 13개 검사 항목을 모두 통과했다.

재실행(`v1-schema-20261029-standby-r2`)에서 스탠바이 검사의 2초 제한 시간 초과 경로와 해제 후 복구가 실측되었고, 13개 검사 항목을 모두 통과했다. 9회의 범위 변경 감지(2.3~10.0초), 18건의 `SCHEMA_DRIFT_CHANGED` 감사 기록, 차단 표시 중 시점 고정 사본 생성 거부(종료 코드 3, `schema_drift`)와 원복 후 승인을 거친 `cut_exists`가 1차 실행과 같이 동작했다. 감시 계정(`eidos_monitor`)은 스탠바이에서 테이블 읽기 없이 태그된 스키마 검사 문장 21건과 샘플러 문장 426건만 실행했으며 피크 세션 수는 1개였다. 스탠바이의 오류 경로(실패한 검사가 마지막 변경을 유지하고 복구됨)는 `v1-sinkkeys-20261029-standby`의 `source_err` 단계에서도 검증되었다.

- **잠금 시간 초과 경로**: 재실행(`v1-schema-20261029-standby-r2`)에서 프라이머리 잠금 트랜잭션 내 `pg_log_standby_snapshot()` 호출을 반영하여 스탠바이 검사의 시간 초과 오류와 해제 후 복구 경로를 실측했다.
- **복제 슬롯 감시와 S6**: 스탠바이 노드를 대상으로 한 복제 슬롯 감시와 S6 P 흐름 실측을 실행했다(§7.6 참조).

### 8.8 승인 버전 반영

2026-10-29 소유자 결정에 따라 신규 승인 버전에서 승인 컬럼 목록이 변경될 때, 신규 복제 슬롯을 생성하는 재동기화 대신 기존 복제 슬롯을 유지하면서 Debezium blocking 스냅샷으로 해당 테이블을 다시 읽도록 구현했다. 신규 복제 슬롯 기반 재동기화는 이전 커서와 스냅샷 시점 사이의 개별 변경을 변경 이력(`raw_changes`)에서 누락시키는 결측(`GAP_RESYNCED`와 같은 의미)을 남기지만, 기존 복제 슬롯을 유지하면 스트림이 같은 위치에서 재개되어 개별 변경이 이력에 남는다.

#### 산출물

| 파일 | 내용 |
| --- | --- |
| `src/intake-pg/src/main/java/eidos/intake/Main.java` | 승인 컬럼 구성 시 `approval_version` 필수를 검증(누락 시 종료 코드 2)하고, 신규 싱크 테이블 `sink_approval`에 복제 슬롯, 버전, 컬럼, `applied_pos`, `applied_seq`, `consistent_pos`를 기록하도록 구현했다. 복제 슬롯 재개 시 `sink_approval`과 컬럼을 비교하여 변경 및 행 존재(`SELECT EXISTS`)가 확인된 테이블에 대해 버전 0 행을 선행 기록한 후 in-process 신호 채널(`signal.enabled.channels=in-process`, 신호 `execute-snapshot`, 유형 `blocking`, 프로세스당 1회, 기동 5초 후)로 blocking 스냅샷을 요청하며, 스냅샷 행은 싱크 커서 P 위치에서 `src_seq = Integer.MAX_VALUE`로 단일 트랜잭션 적용하고 직후 복제 연결과 같은 노드에서 조회한 원천 WAL 위치 L을 기준으로 `sink_coverage`에 P..L `APPROVAL_RESYNCED` 및 `sink_approval`을 기록하도록 했다. 스냅샷 레코드는 처리 완료로 표시하지 않아 오프셋이 마지막으로 적용한 원천 트랜잭션 위치에 남는다. `consistent_pos`는 이미 기록된 더 뒤의 위치를 앞으로 되돌리지 않는다. |
| `src/collector_supervise.go` | 신규 하위 명령 `collector-supervise` 구현 파일로, 카탈로그의 최신 승인 설정을 작성하고 Local Executor Job으로 수집기를 구동하며, 폴링 주기마다 카탈로그를 확인해 신규 승인 버전 발견 시 설정을 재작성하고 Job을 중지한 뒤 수집기를 재기동하도록 구현했다. 수집기 자가 종료 시 해당 종료 코드로 종료한다. |
| `src/main.go` | 하위 명령 `collector-supervise <memory-mib> <catalog.sqlite> <base.properties> <config-out> <poll-seconds> <program> [args...]` 진입점을 등록하고 인자 파싱 및 실행 흐름을 연결했다. |
| `src/schema_check.go` | `schema-intake-config`가 `columns`와 함께 `approval_version=<n>`을 기록하도록 수정하고, 싱크 키 비교 시 싱크가 해당 승인 버전을 보유한 이후이자 `applied_seq` 이후인 행(스냅샷 행 포함)에 대해서만 승인 버전을 적용해 비교하도록 제한했다. 이전 버전에서 관측된 내역은 신규 버전과 비교하지 않고 고유 seq를 유지한다. |
| `src/cut.go` | 시점 고정 사본 생성 요청 시 싱크 버전이 카탈로그 최신 버전보다 낮으면 `approval_not_applied`, 커서가 `consistent_pos` 이전이면 `approval_catching_up` 사유로 종료 코드 3과 함께 거부하도록 신규 차단 사유를 추가했다. `sink_approval`이 없거나 `columns=*` 구성인 수집기는 대기하지 않는다. |
| `src/schema_check_test.go` | 설정 내 `approval_version` 행 출력 검증 및 싱크 키 비교 시작점(`sinkCompareFrom`)의 버전별 필터링 동작을 검증하는 단위 시험을 추가했다. |
| `experiments/vslice/v1_approval_apply.py` | 승인 버전 동적 반영 검증을 위한 신규 실측 시나리오를 작성했다. |
| `experiments/vslice/vslice.py` | `Slice.supervise` 감독 구동 루틴을 추가하고, `s6_least_privilege.py`, `cdc_matrix.py`와 함께 싱크 초기화 시 `sink_approval` 테이블을 삭제하도록 처리했다. |
| `src/intake-pg/src/main/java/eidos/intake/Main.java` | 수집기 내 유휴 원천 점검(`Handler.quiet`) 구현. Debezium `heartbeat.interval.ms=1000`(`EIDOS_DBZ_HEARTBEAT_MS`) 환경에서 커서가 L 미만이고 열린 원천 트랜잭션이 없을 때 복제 노드의 `pg_replication_slots`와 `pg_stat_replication`을 조인하여 자체 복제 슬롯 walsender의 `write_lsn` 및 `reply_time`을 확인하고 `consistent_pos`를 커서로 낮추는 기능 추가. |
| `src/cut.go` | 유휴 원천 점검 동작에 따른 시점 고정 사본 처리 주석 추가. |
| `experiments/vslice/mes_env.py` | 수집 계정 `eidos_capture`에 `pg_read_all_stats` 권한을 부여(`GRANT pg_read_all_stats TO eidos_capture`)하도록 구성 추가. |
| `experiments/vslice/s6_least_privilege.py` | `eidos_capture`의 `pg_read_all_stats` 보유 여부를 확인하는 권한 매트릭스 점검 항목 추가 및 타 계정 세션의 문장 텍스트(`SELECT pg_sleep(600)`) 확인 관측 사항 반영. |
| `experiments/vslice/spike_quiet.py` | 유휴 원천 시험 하네스 신규 작성(`applied_without_commit`, `cut_served_idle`, `consistent_event`, `sink_equals_source_idle`, `no_txn_inside_proven_range`, `sink_equals_source_after_commit`, `no_capture_writes` 점검). |
| `experiments/vslice/v1_approval_apply.py` | `--node primary|standby` 옵션 추가 및 임의의 `approval_consistent` 이벤트의 (커서, L] 구간 내 싱크 트랜잭션 부재를 검증하는 `idle_check_holds` 점검 추가. |
| `docs/SOURCE-DBA-CHECKLIST-PG.md` | 원천 DBA 작업 목록(파라미터, 선택적 `pg_read_all_stats`를 포함한 수집 계정 설정, pg_hba, publication, 기본 키/REPLICA IDENTITY 점검, 수집 해제) 문서 신규 작성. |

#### 동작

- **승인 컬럼 검증 및 비교**: 승인 컬럼 구성 시 `approval_version`이 필수이며 누락 시 종료 코드 2로 종료한다.
  복제 슬롯 재개 시 설정된 컬럼과 `sink_approval`을 테이블별로 비교하고, 원천에서 `SELECT EXISTS`로 데이터 존재 여부를 확인한다.
- **in-process blocking 스냅샷 요청**: 컬럼이 변경되고 데이터가 존재하는 테이블에 대해, 버전 행이 없으면 버전 0을 먼저 기록한 뒤 in-process 신호 채널로 스냅샷을 요청한다.
  신호 채널은 `signal.enabled.channels=in-process`이며, 신호 `execute-snapshot`, 유형 `blocking`을 기동 5초 후 프로세스당 1회 보낸다. 대기 중인 신호가 쌓이면 연속 스냅샷이 되므로 다시 보내지 않으며, 신호가 사라지면 싱크는 이전 버전에 남고 `cut`은 수집기가 다시 기동될 때까지 `approval_not_applied`로 거부된다.
- **스냅샷 생략 경로**: 컬럼이 바뀐 테이블이 없고 승인 버전만 바뀐 경우, 또는 컬럼이 바뀐 테이블이 원천에서 비어 있는 경우 blocking 스냅샷을 생략하고 신규 승인 버전을 `sink_approval`에 기록한다.
  빈 테이블을 건너뛴 경우에는 아직 스트림에 오지 않은 삭제가 남아 있을 수 있으므로, 확인 직후 읽은 원천 WAL 위치를 `consistent_pos`로 기록한다.
- **스냅샷 적용 및 위치 P 표기**: 스냅샷 행은 툼스톤 없이 싱크 커서 위치 P에서 `src_seq = Integer.MAX_VALUE`로 단일 트랜잭션 내에 일괄 적용된다.
  이는 커서 P 트랜잭션의 모든 변경 뒤이자 이후 변경 직전 위치에 해당한다.
- **P..L 구간과 시점 고정 사본 대기**: 스냅샷 행은 커서 P가 아닌 스냅샷 시점 S의 원천 상태를 담고 있다.
  P와 S 사이의 원천 커밋 내역이 이후 스트림으로 수신되어 스냅샷 행을 덮어쓰므로, 마지막 스냅샷 직후 읽은 원천 WAL 위치 L(스탠바이의 경우 재생 위치, L >= S)에 커서가 도달해야 싱크가 다시 하나의 LSN 시점과 일치한다.
- **커버리지 기록과 오프셋**: 스냅샷 적용 트랜잭션은 `sink_coverage`에 P..L 구간의 `APPROVAL_RESYNCED`를 기록하고, `sink_approval`에 `consistent_pos = L`과 스냅샷 직전 최신 이력 seq인 `applied_seq`를 기록한다.
  스냅샷 레코드에는 처리 완료 표식을 남기지 않으므로 오프셋은 마지막 적용된 원천 트랜잭션 위치에 유지된다.
- **슬롯 위치 재개**: 수집기가 새 승인 버전의 blocking 스냅샷을 요청할 때 엔진 기동 전 Debezium 오프셋 파일을 삭제하여, WAL 재개 위치 탐색 없이 복제 슬롯 위치(`confirmed_flush_lsn`)에서 스트림을 즉시 시작하고 신호 직후 스냅샷 일시 정지를 점검하도록 변경했다.
  저장된 커밋 LSN으로 인해 유휴 원천에서 다음 메시지를 대기하는 지연을 방지하기 위함이며, 복제 슬롯과 싱크 커서 사이에서 재전달되는 트랜잭션은 기존 시험 모드 `EIDOS_CDC_START=slot`과 동일하게 `sink_txns`의 키로 건너뛴다.
- **시점 고정 사본 거부**: 싱크 버전이 카탈로그 최신 버전 미만이면 `approval_not_applied`, 커서가 `consistent_pos` 이전이면 `approval_catching_up` 사유로 시점 고정 사본 생성을 거부한다.
- **유휴 원천 판정**: 스키마 승인 스냅샷(Debezium blocking snapshot) 이후 싱크가 스냅샷 시점의 원천 상태를 유지하여 커서가 L(`consistent_pos`, 스냅샷 직후 확인된 원천 WAL의 LSN)에 도달하기 전까지 시점 고정 사본 요청이 `approval_catching_up`으로 거부되고 유휴 원천에서는 다음 커밋까지 커서가 도달하지 못하던 문제를 해결하기 위해, 수집기(`src/intake-pg/src/main/java/eidos/intake/Main.java`의 `Handler.quiet`)는 커서가 L 미만인 동안 Debezium `heartbeat.interval.ms=1000`(`EIDOS_DBZ_HEARTBEAT_MS`, action query가 없어 원천에 쓰기를 수행하지 않음) 주기마다 수집기 내 열린 원천 트랜잭션이 없을 때 복제 노드의 `pg_replication_slots`와 `pg_stat_replication`을 조인하여 자체 복제 슬롯 walsender의 `write_lsn` 및 `reply_time`을 확인한다.
  `write_lsn` >= L이고 `reply_time`이 heartbeat의 `ts_ms`(모두 수집기 프로세스 시계) 이전이면 `consistent_pos`를 커서로 낮추고 `approval_consistent` 이벤트를 발생시킨다. walsender는 보고된 위치 이전에 커밋된 모든 트랜잭션을 전송하고, pgjdbc는 keepalive를 포함하여 마지막으로 읽은 위치를 `write_lsn`으로 보고하며, Debezium은 선행 데이터를 모두 전달한 후 스트림을 읽는 스레드에서 heartbeat를 방출(미완료 트랜잭션 내 오프셋 가능성으로 처리 완료 미표시)하므로 판정의 타당성이 성립하며 원천에 대한 쓰기 없이 복제 노드 뷰만 읽는다(조회 오류 시 `approval_quiet_error` 발생 후 다음 heartbeat에서 재시도하며, 갱신은 확인 대상 `consistent_pos`만 대체하여 후속 승인 정보가 유지된다).

#### 실측

- 바이너리 `bin-approval`, 스키마 검사 주기 10초, 감독 하위 명령 폴링 주기 15초 조건으로 프라이머리 원천 환경에서 실측을 수행했다.
- 실측 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/`에 베이스 커밋, 미커밋 변경 사항, 미추적 파일, 바이너리 해시와 함께 보관했다(코드가 상이한 경우 `NOTE.txt` 기록).
- 등록 실측 `v1-approval-apply-20261029-r6`에서 14개 검사 항목을 모두 통과했다.

| 단계 | 결과 |
| --- | --- |
| 기준선(`baseline`) | 승인 버전 1(`lot`, `inspection`, `defect`) 적용. 초기 동기화 40.0초 후 싱크 버전 1 확인, 시점 고정 사본 생성. |
| 컬럼 추가(`added`) | 50 tx/s 부하(40초) 중 `postgres` 권한으로 `lot` 테이블에 `v1new` 컬럼 추가. 9.3초 만에 변경 감지, 시점 고정 사본 `schema_drift`로 거부, 싱크의 `lot` 행에 `v1new` 없음. |
| 승인 반영(`approved`) | 공장 상시 트래픽을 모사한 2 tx/s 부하(150초) 중 승인 버전 2 등록. 직후 시점 고정 사본 `approval_not_applied`로 거부. 감독 하위 명령이 버전 2 설정으로 수집기 재기동 후 blocking 스냅샷 요청. 결함 주입(`during_approval_resync:1`)으로 수집기 강제 종료(종료 코드 77) 후 재기동되어 스냅샷 재요청 및 67,901행 적용. 승인 43.4초 후 싱크에 버전 2가 반영되었고 다음 시점 고정 사본은 바로 생성됨. `lot` 활성 행 67,965건 전부에 `v1new`. 싱크와 원천 526,067행 일치(누락/추가/불일치 0/0/0, 이력 불일치/고아 0/0, 감사 대상 트랜잭션 전부 스트림 반영, GAP 0). |
| 컬럼 제거(`removed`) | 50 tx/s 부하(60초) 중 `v1new` 삭제 및 승인 버전 3 등록. 승인 31.2초 후 68,423행 스냅샷 적용. 커서가 L을 지날 때까지 시점 고정 사본 2회 `approval_catching_up`으로 거부된 뒤 부하 중 생성됨. `lot` 활성 행에 `v1new` 없음, 싱크와 원천 532,987행 일치. |

- 전 구간의 커버리지 기록은 `INITIAL_SNAPSHOT`, `APPROVAL_RESYNCED`(버전 2), `APPROVAL_RESYNCED`(버전 3)이며 각각 P < L이었고 `GAP`은 없었다. writer는 2,001건, 301건, 3,001건을 커밋했고 실패는 0건이었으며, 컬럼 삭제 전까지 `sink_keys` 변경은 없었다.
- 원천 문장 로그에 `eidos_capture`의 쓰기 문장은 없었으며, 복제 명령도 `CREATE_REPLICATION_SLOT … LOGICAL pgoutput`, `IDENTIFY_SYSTEM`, `START_REPLICATION`(`publication_names` `eidos_mes_pub`)만 수행되었다.
- 사전 시험(`spike-blocking-20261029`): 스트리밍 중 in-process 신호로 `public.lot` 54,740건의 blocking 스냅샷을 약 3초 만에 완료했다.
  스냅샷 레코드의 `snapshot`(`first`~`last`)과 스트림 위치 `lsn`을 확인했고, 스트림 재개 후 40초간 2,001건 커밋 부하 뒤 원천과 싱크가 일치했다. 문장 로그에는 원천 읽기(`SELECT`)만 발생하고 잠금 문장은 없었다(`snapshot.locking.mode=none`).
- heartbeat 시험(`spike-heartbeat-20261029`): `heartbeat.interval.ms=1000` 설정 시 유휴 프라이머리에서 WAL 헤드가 `3/B25ABF88`로 진행하는 동안 heartbeat 레코드 오프셋 `lsn`이 40초간 `3/B25AAEC0`에 정체되었다.
  이에 따라 heartbeat를 위치로는 사용하지 않았다(이후 유휴 원천 판정의 점검 시점으로만 사용, 아래 `spike-quiet-20261030-grant`).
- 유휴 원천 시험(`spike-idle-20261030`, `-r2`): 재기동 시 오프셋에 커밋 LSN이 없던 run 1은 유휴 원천의 in-process 신호 직후 blocking 스냅샷이 시작되어 승인 25.9초 후 버전 2가 적용되었으나, 커밋 LSN이 있던 run 2는 WAL 재개 위치 탐색에 머물러 heartbeat 없이 60초, heartbeat(1초 간격)로 재기동한 뒤 90초 동안 스냅샷이 개시되지 않고 writer 커밋(2초) 유입 13.8초 후에야 69,316건이 적용되었다.
  스냅샷 완료 후 run 1은 walsender의 `sent_lsn`과 `write_lsn`이 L(`3/BAFBF0F8`)에 도달했으나 싱크 커서와 복제 슬롯의 `confirmed_flush_lsn`이 `3/BA654C00`에 정체되어 유휴 120초 동안 9회의 시점 고정 사본 요청이 `approval_catching_up`으로 거부된 뒤 3건 커밋 후 24.0초 만에 생성되었고, run 2는 커서와 L(`3/BB96F3B8`)이 일치하여 지연 없이 즉시 생성되었다.
- `pg_logical_emit_message` 권한 및 원천 흔적 시험: 프라이머리와 스탠바이의 `eidos_capture` 계정은 PUBLIC 기본값(`proacl` null)에 따라 `pg_logical_emit_message`의 `EXECUTE` 권한이 참(true)으로 확인되어 추가 권한 부여 없이 호출 가능하며(읽기 전용 점검, 스탠바이 호출은 미시험), 원천 문장 로그에는 쓰기 없이 `SELECT`, `BEGIN`, `COMMIT`, `ROLLBACK` 및 카탈로그 조회만 기록되었다.
  실측 종료 후 프라이머리에는 복제 슬롯 `standby1`과 `lot` 테이블 컬럼 `lot_id,product,line,started_at,state`만 유지되었다.
- 슬롯 위치 재개 실측(`spike-idle-20261030-r3`, `v1-approval-apply-20261030-slotresume`): `spike-idle-20261030-r3`에서는 writer가 없는 유휴 프라이머리(DDL 및 이후 커밋 1건, 15초 유휴)에서 재기동된 수집기가 싱크 커서와 일치하는 `3/BC325290`에서 스트림을 시작하여 150초간 기동하지 못하던 `-r2`(60초 및 heartbeat 포함 90초)와 달리 신호 직후 스냅샷이 시작되었고 추가 원천 커밋 없이 승인 19.3초 만에 승인 버전 2(69,319건)가 적용되었으나, 적용 후 LSN L이 `3/BC3252F8`로 커서를 앞서 120초 유휴 동안 시점 고정 사본 생성이 `approval_catching_up`으로 거부된 뒤 writer 커밋 7.5초 후에 생성되어 커서 초과 시의 대기가 잔존함을 확인했다. 등록된 하네스 실행 `v1-approval-apply-20261030-slotresume`에서는 스냅샷 싱크 트랜잭션 내부 결함(exit 77) 및 재요청을 포함한 14개 검사를 전수 통과했고, 각 복제 슬롯 재개가 싱크 커서 이하(스트림 `3/BDAC9B70`, 커서 `3/BDACBEC8` 등)에서 시작되어 2 tx/s에서 50.4초(승인 버전 2), 50 tx/s에서 34.8초(승인 버전 3) 만에 적용되었으며, 매 적용 후 싱크와 원천이 일치(541,887건 및 548,780건, 누락·초과·불일치 0, 이력 불일치 및 고아 0, 감사 대상 트랜잭션 전수 스트리밍 완료, GAP 없음)했고 시점 고정 사본 생성이 3회 `approval_catching_up`으로 거부된 뒤 생성되었다.
  회귀 실측인 컬럼 검증 `v1-intake-columns-20261030-slotresume` 7개 검사 및 싱크 키 검증 `v1-sinkkeys-20261030-slotresume` 10개 검사를 모두 통과했다.
- 스탠바이 승인 반영 실측(`v1-approval-apply-20261030-standby`): 프라이머리 변경 및 스탠바이의 논리 복제 슬롯에 수집기(유휴 원천 점검 도입 전, 바이너리 `bin-approval`)를 배치한 하네스(`v1_approval_apply.py --node standby`) 시험에서 14개 점검을 모두 통과하였고, 초기 동기화 54.5초, 승인 버전 2(스냅샷 71,737건)는 승인 42.1초 후, 승인 버전 3(72,201건)은 승인 24.3초 후에 적용되었다. 각 복제 슬롯 재개는 싱크 커서 이하 위치에서 스트림을 시작하였고(커서 → 스트림 시작: `3/C2A5DA88` → `3/C2A5C0D0`, `3/C2A73530` → `3/C2A73530`, `3/C390A968` → `3/C38C7698`), 매 반영 후 싱크와 원천이 일치하였으며(556,124건 및 563,044건, 누락/초과/불일치 0건, 이력 불일치 0건, 감사 대상 트랜잭션 전부 스트림 반영), 반영 후 시점 고정 사본의 `approval_catching_up` 거부는 승인 버전 2에서 0회, 승인 버전 3에서 2회였고, writer 커밋은 2,001건, 301건, 3,001건으로 실패 0건, 커버리지는 `INITIAL_SNAPSHOT` 및 2회의 `APPROVAL_RESYNCED`를 기록하며 `GAP`은 발생하지 않았다.
- 권한 미보유 유휴 원천 점검 실측(`spike-quiet-20261030`, `spike-quiet-20261030-debug`): 하네스(`spike_quiet.py`)에서 DDL 및 1건 커밋 후 15초 유휴 상태에서 추가 원천 커밋 없이 승인 17.3초 만에 승인 버전 2가 적용되었으나, 120초 동안 2초마다 요청한 시점 고정 사본이 47회 거부되어 생성되지 않았고(`postgres` 기준 walsender `write_lsn`은 L과 동일한 `3/C4EF8A90`, 커서는 `3/C4EF8988`), 디버그 실행(`spike-quiet-20261030-debug`) 결과 열린 트랜잭션 없이 매초 heartbeat가 확인되었으나 조회가 행을 반환하지 못하였다.
  이는 `pg_read_all_stats` 권한이 없는 역할은 자체 walsender라도 pid, usename 외 컬럼(`write_lsn`, `reply_time`)이 NULL로 조회되는 권한 한계로 판명되었으며(`SET ROLE eidos_capture` 확인 결과 `eidos_capture`와 `eidos_monitor` 모두 프라이머리 및 스탠바이에서 `pg_read_all_stats`와 `pg_monitor` 미보유 [관측]), 후속 조치로 소유자 결정(2026-10-30)에 따라 `experiments/vslice/mes_env.py`에서 `eidos_capture`에 `pg_read_all_stats` 권한을 부여하였다.
- 프라이머리 권한 부여 유휴 원천 점검 실측(`spike-quiet-20261030-grant`): 7개 점검을 모두 통과하였고, 추가 원천 커밋 없이 승인 22.7초 만에 승인 버전 2가 적용되었으며, `write_lsn` `3/C63275D0` 및 heartbeat 0.46초 전 reply 확인으로 L `3/C63275D0`을 커서 `3/C63274F0`으로 낮추는 `approval_consistent` 이벤트가 발생하였다. 최초 시점 고정 사본 요청은 거부 없이(0회) 승인 36.7초 만에 정상 제공되었고, 싱크와 원천이 일치하였으며(563,074건, 누락/초과/불일치 0건), 증명 구간 (커서, L] 내 사후 커밋된 싱크 트랜잭션은 0건이었고, writer 3건 커밋 후 24.8초 만에 싱크가 원천을 따라잡아 일치하였으며, 원천 문장 로그상 `eidos_capture`의 쓰기 문장은 없었다.
- 스탠바이 권한 부여 유휴 원천 점검 실측(`spike-quiet-20261030-grant-standby`): 7개 점검을 모두 통과하였고, 승인 21.2초 만에 승인 버전 2가 적용되었으며, `write_lsn` `3/C6D4F780` 및 heartbeat 0.83초 전 reply 확인으로 L `3/C6D4F780`을 커서 `3/C6D41768`로 낮추는 `approval_consistent` 이벤트가 발생하였다. 최초 시점 고정 사본 요청은 승인 30.9초 만에 정상 제공되었고 싱크와 원천이 일치하였으며(563,085건), 증명 구간 내 싱크 트랜잭션은 0건이었다. 반영 대기 중 하네스가 스탠바이 절차에 따라 프라이머리에서 0.5초 대기 루프마다 `pg_log_standby_snapshot()`을 호출하여 대기 시간 동안 프라이머리가 완전한 유휴 상태는 아니었으나, 커서와 L 사이의 WAL에는 수집 대상 트랜잭션이 전혀 기록되지 않았다.
- 최소 권한 회귀 시험 실측(`s6-least-privilege-20261030-stats-r2`): `s6_least_privilege.py` 실행에서 `eidos_capture`의 `pg_read_all_stats` 보유 확인을 포함한 권한 매트릭스 37개 전수 통과, writer 4,501건 커밋(실패 0건) 하의 P 흐름, 수집기 강제 종료 후 1회 초기 동기화, 수집 계정에 의한 고아 복제 슬롯 삭제, 고아 경로 전후 싱크-원천 일치, 수집 지표 실패 0건, 수집기 세션 수 상한 준수, 복제 명령 `pgoutput` 및 `eidos_mes_pub` 한정 사용 등 14개 점검을 모두 통과하였다. 관측 사항으로 `eidos_capture`가 타 계정 세션의 문장 텍스트(`SELECT pg_sleep(600)`)를 확인할 수 있음이 확인되었고 기존 REPLICATION 권한 관측 사항(`test_decoding` 복제 슬롯 생성, 비승인 테이블 `mes_recipe` 변경 사항 확인, 타 계정 생성 복제 슬롯 삭제)이 유지되었으며, 앞선 1차 실행(`s6-least-privilege-20261030-stats`)에서 권한 매트릭스 37개 통과 후 하네스 환경 변수 `EIDOS_VS_BIN` 미설정으로 P 흐름 시작 시 중단되었으며, 원본 그대로 보관했다.
- 부하 조건 회귀 실측(`v1-approval-apply-20261030-quiet`): 프라이머리에서 구동된 하네스 `v1_approval_apply.py`와 `pg_read_all_stats`를 보유한 `eidos_capture` 및 유휴 판정(`Handler.quiet`)를 포함한 수집기를 통해 신규 `idle_check_holds`를 포함한 15개 검사 항목을 모두 통과했다. 초기 동기화에 46.0초가 소요되었고, 2 tx/s 부하에서 승인 43.8초 후 승인 버전 2(스냅샷 74,709행)가 적용되었으며, 50 tx/s 부하에서 승인 23.2초 후 승인 버전 3(컬럼 제거)이 적용되었다. 각 적용 후 원천과 싱크의 행 수는 578,988행 및 585,918행으로 일치하였고(누락/초과/불일치 0, 이력 불일치 0, 감사 대상 트랜잭션 전부 스트림 반영), 적용 후 `approval_catching_up`으로 거부된 시점 고정 사본은 승인 버전 2에서 0회, 승인 버전 3에서 1회였다. writer는 각각 2,001회, 301회, 3,000회 커밋(실패 0건)을 기록하였고, GAP 및 `eidos_capture`의 쓰기 문장은 없었다. 부하 중에는 유휴 판정이 성공하기 전에 커밋 유입에 따라 커서가 L에 도달하여 `approval_consistent` 이벤트와 `approval_quiet_error` 이벤트는 모두 0건이었으며, 이는 유휴 판정이 커밋 유입 중 `consistent_pos`를 낮추지 않고 적용을 방해하지 않음을 보여주나 증명 구간 검사는 확인할 이벤트가 없었고, 증명 구간 검사는 구간 내 트랜잭션 0건으로 두 유휴 실행(`spike-quiet-20261030-grant`, `-grant-standby`)에서 수행되었다.
- 1차 실측(`v1-approval-apply-20261029`): 12개 중 10개 통과. 승인 버전 1에서 읽은 싱크 키가 카탈로그를 다시 읽은 뒤 승인 버전 2와 비교되어, `lot`에 버전 3까지 차단 표시가 남았다.
  수정 조치로 이전 버전 관측 결과는 신규 버전과 비교하지 않고 해당 seq를 유지하도록 개선했다.
- 2차 실측(`-r2`) 및 코드 검토: 수정 후 12개 항목을 모두 통과했다. 이후 독립 코드 검토를 통해 P로 표기된 스냅샷 행의 시점 혼재 위험, 마지막 스냅샷 레코드 완료 표식 시 미완료 원천 트랜잭션 오프셋 저장 위험, 버전 행 부재 시 차단 누락, `applied_seq`의 스냅샷 행 누락, 빈 테이블 스냅샷 미종료 문제를 도출했다.
  이에 따라 P..L 구간 적용, 오프셋 미표기, 버전 0 행 선행 기록, 행 직전 최신 이력 seq를 `applied_seq`로 기록, `SELECT EXISTS` 확인, 신호 스레드 1개로 제한을 구현했다.
- 3차 실측(`-r3`): 14개 중 13개 통과. 쓰기 부하 종료 후 버전 2가 적용되어 후속 커밋 부재로 커서가 L에 도달하지 못했다.
  이로 인해 180초 대기 시간 내내 커서가 L 이전에 머물러 `approval_catching_up` 차단이 지속되었다.
- 4차 실측(`-r4`): 유휴 원천에서 신호 전송 후 스트림 메시지가 도달할 때까지 약 300초간 blocking 스냅샷이 시작되지 않아 중단했다.
  "Streaming will now pause" 메시지는 신호 직후가 아니라 첫 스트림 메시지 수신 이후에 출력됨을 확인했다.
- 5차 실측(`-r5`)과 2차 코드 검토: 14개 항목을 모두 통과했다. 이어진 검토에서 다음 승인이 `consistent_pos`를 더 앞의 커서로 덮어쓸 수 있는 점, 유휴 원천에서 300초 주기 재전송이 연속 스냅샷으로 쌓일 수 있는 점, 원천만 보고 빈 테이블로 판단하면 아직 스트림에 오지 않은 삭제 행이 사본에 남을 수 있는 점, L을 복제 연결과 다른 노드에서 읽을 수 있는 점을 지적받았다.
  이에 따라 더 뒤의 `consistent_pos` 유지, 신호 1회, 빈 테이블 경로의 `consistent_pos`, 복제 연결 노드에서 L 조회를 반영하고 `-r6`을 실행했다.
- 회귀 실측 및 잔여 상태: 최종 바이너리로 `v1-sinkkeys-20261029-approval-r3` 10개 통과, `v1-intake-columns-20261029-approval-r3` 7개 통과를 확인했다. 실측 완료 후 프라이머리에는 복제 슬롯 `standby1`과 `lot`의 기본 컬럼(`lot_id,product,line,started_at,state`)만 남았다.

#### 판정과 후속 항목

신규 승인 버전의 컬럼 추가와 삭제는 수작업 없이 반영되었다. 감독 하위 명령이 설정을 다시 쓰고 수집기를 재기동했으며, 수집기는 복제 슬롯을 유지한 채 Debezium blocking 스냅샷으로 해당 테이블을 다시 읽었고 변경 이력에 결측이 남지 않았다. 시점 고정 사본은 싱크가 새 버전을 반영하고 하나의 LSN 시점과 일치할 때까지 거부되었다.

- **유휴 원천 시점 고정 사본 대기**: `eidos_capture` 수집 계정에 `pg_read_all_stats` 역할을 부여하여 프라이머리와 스탠바이 실측 모두에서 해소되었다. 해당 역할을 부여하지 않더라도 `approval_catching_up` 거부만 발생하고 기등록된 시점 고정 사본은 정상 사용할 수 있어 다음 원천 커밋까지의 대기가 안전하게 유지된다. 권한 부여는 원천 DBA 작업 목록(`docs/SOURCE-DBA-CHECKLIST-PG.md`)의 항목이며 각 원천 소유자가 결정한다.
  후속 항목으로 커밋이 존재하는 상태에서 증명 구간 검사를 수행할 수 있도록 적용 후 대기 중 낮은 비율(수 초당 1회 커밋)의 writer 등을 활용하여 heartbeat와 walsender 응답 사이의 유휴 판정 윈도 내부로 커밋이 도착하는 실행을 진행한다.
- **스냅샷 중 스트림 일시 중지**: blocking 스냅샷 수행 중에는 스트림 처리가 일시 중단되므로 테이블 크기에 비례하여 싱크 지연이 누적된다.
  본 실측은 약 68,000행의 `lot` 테이블에서만 수행되었으므로, 대용량 테이블 환경에서 지연을 실측하고 허용 지연 한도 또는 작업 허용 시간대를 정한다.
- **제거된 승인 컬럼의 과거 변경 이력 보존**: 승인에서 제거된 컬럼 값은 `state_rows` 및 이후 변경 이력에서는 배제되지만 이전 `raw_changes` 이력에는 그대로 남아 있다.
  보존 이력 내에서 제거된 승인 컬럼 데이터를 어떻게 취급할지 소유자와 결정한다.
- **컬럼 무변경 승인 버전 및 빈 테이블 경로**: 컬럼 목록 변경이 없는 승인 버전(타입 변경 등)과 데이터가 없는 빈 테이블은 스냅샷 없이 버전만 갱신하도록 구현했으나 실측 하네스에서 실제 동작을 검증하지 않았다.
  두 가지 특수 경로에 대한 동작 검증 단계를 하네스에 추가한다.
- **수집기 자가 종료 시 서비스 재기동**: 수집기가 자가 종료되면 감독 하위 명령도 동일한 종료 코드로 종료되며, 이후의 자동 재기동은 서비스 관리자의 역할이다(실측에서는 하네스가 담당).
  운영 환경 배포를 위한 서비스 등록 구성을 정한다.
- **스탠바이 환경**: 스탠바이 승인 버전 적용 실측(`v1-approval-apply-20261030-standby`)과 유휴 점검 실측(`spike-quiet-20261030-grant-standby`)을 통해 스탠바이 복제 슬롯 경로 시험을 통과하였다.
  §7.6에 이미 명시된 스탠바이 권한 매트릭스 외에 본 경로에 대한 추가 후속 항목은 없다.

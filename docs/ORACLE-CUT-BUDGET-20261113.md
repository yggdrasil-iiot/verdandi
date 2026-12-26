# Oracle 검증 묶음 cut·예산 (2026-11-13)

## 0. 문서 성격
* 본 문서는 `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` §2의 5단계("해당 엔진 대상 검증 묶음 중 cut 및 budget 부문 수행") 실행 결과를 기록한 등록 외 문서다.
* 완료 기준은 "두 항목 모두 정상 통과"다.
* 작성 일자는 2026-11-13이다.
* 대상 원천 데이터베이스는 `verdandi-prot-oracle`(`Oracle Database Free 23.26.3`)이며, 수집기는 4단계에서 구성한 `TCPS` `verify_identity` 기반의 `verdandi.intake.OracleMain`을 사용했다.
* 모든 실행은 공유 잠금인 `D:/vs/measure.lock`을 획득한 상태로 진행했다.
* 실행 바이너리는 `D:/vs/obin`에 빌드된 산출물을 사용했다.

## 1. 요약
* `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` 5단계의 완료 기준인 cut 및 budget 두 부문 모두 정상 통과했다.
* cut 검증(`experiments/vslice/s2_cut.py --engine oraclemes --writer-seconds 150`)에서는 실시간 cut 5건, 안정화(`quiesced`) cut 1건, 복구 후 cut 1건을 포함한 총 7건의 cut이 모두 변경 이력과 일치했고, 그중 안정화 cut과 재동기화 후 cut은 원천과도 일치함을 확인했다. 카탈로그에 7건의 스냅샷이 정상 보존되었다.
* 예산 검증(`experiments/vslice/v2_source_budget.py --engine oraclemes`)에서는 `U`, `N`, `L`, `C` 4가지 확인 항목이 모두 정상 통과했다.
* 원천 10초 최고 속도는 `U`(52,308 rows/s) > `L`(10,033 rows/s) > `C`(8,086 rows/s) 순서를 만족하여 예산 설정에 따른 속도 제한이 정상 작동함을 확인했다.
* 실행 과정에서 수집기 이벤트 출력의 백슬래시 이스케이프 누락 결함 1건을 수정하고, Oracle 원천의 행 반환량(`v$sql`의 `rows_processed`)을 직접 집계하는 방식으로 측정 방법을 보정했다.
* 최종 원시 로그는 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-cut-budget-1/`에 보관했다.

## 2. 하네스 이식
* `experiments/vslice/vslice.py`: `--engine oraclemes` 옵션을 추가하고 `engine_arg`, `slice_for`, 노드 `source`, 엔진 `ORACLEMES` 설정을 연결했다.
* `experiments/cdc/engine_oraclemes.py`: `groups+1` 회 아카이브 로그 전환과 RMAN 아카이브 redo 삭제(`DELETE NOPROMPT ARCHIVELOG ALL`)를 연계하여 cut 단계의 위치 유실을 재현하는 `stall_until_lost`를 구현했다. LogMiner는 수신자가 연결되어 있지 않을 때 위치를 보존하지 않으므로, 정지된 수집기의 재시작 SCN을 초과하도록 온라인 redo 그룹을 전환(`groups+1` 회의 `ALTER SYSTEM ARCHIVE LOG CURRENT` 문장 실행)하고 3단계의 redo 절차와 동일하게 RMAN으로 아카이브 redo를 삭제하도록 구성했다.
* `src/cdc/cutverify.go`: `verify oraclemes`와 동일한 `JSON_OBJECT` 및 텍스트 타임스탬프 판독 방식을 적용하여 Oracle 원천 DSN(`oracle://`) 대상의 `verify-cut` 비교 기능을 구현했다.
* `experiments/vslice/mes-cut-oracle.json` (신규): 싱크의 Oracle 대문자 명칭(`VERDANDIMES.LOT`, `INSPECTION`, `DEFECT` 및 해당 컬럼들)을 정의한 신규 cut 명세 파일이다.
* `experiments/vslice/s2_cut.py`: `--engine oraclemes` 옵션을 추가했다.
* `experiments/vslice/v2_source_budget.py`: `--engine oraclemes` 옵션을 추가하고, 예산 확인의 `N` 경우에서 LogMiner 복제 슬롯 대신 `v$session`의 수집 계정 세션 수를 점검하도록 구성했다. 또한 `mes-oracle.properties`의 상대 경로가 원본 파일 기준이므로 복사된 설정 파일에 트러스트스토어 절대 경로를 부여했다.

## 3. cut 결과
* 실행 명령: `experiments/vslice/s2_cut.py --engine oraclemes --writer-seconds 150` (결과 파일: `experiments/vslice/results/s2-cut-oracle.json`). 결과는 통과(`pass`)다.
* 시작 시점 원천 행 수는 `lot` 83,935, `inspection` 599,364, `defect` 68,774다.
* 초기 동기화 시간은 60.1초 소요되었다.
* 쓰기 작업자(`writer`)는 50 tx/s 속도로 150초 동안 실행되어 7,501건의 커밋을 수행했고 실패는 0건이었다.
* 5건의 실시간(`live`) cut(753,601 ~ 768,569행, 각 7.0~9.6초 소요)은 모두 변경 이력과 일치했다.
* 쓰기가 정지된 안정화(`quiesced`) cut(769,512행)은 누락 항목 0건(`source_missing` 0)을 기록하며 변경 이력 및 원천과 완전히 일치했다.
* 변경이 없는 싱크에 대한 cut 재실행은 기등록 식별자 반환(`cut_exists`)을 통해 기존 cut을 그대로 반환함을 확인했다.
* 아카이브 redo를 삭제(온라인 그룹 4개 전환)한 후 재시작한 수집기는 재동기화 도중 정지했다(고장 주입 지점 `during_resync`, 종료 코드 77). 커버리지는 `GAP`으로 전이되었고, 미해결 간극(`open_gap`, 종료 코드 3)으로 인해 cut 요청이 거부되었다. 카탈로그 스냅샷 수는 거부 전후 모두 6건으로 유지되었고 임시 `.part` 디렉터리도 남지 않았다.
* 재동기화 완료(92.7초 소요, `GAP_RESYNCED`) 후 수행한 cut은 원천과 일치했다.
* 이후 사후 재확인에서 7건의 cut이 모두 일치함을 확인했으며, 카탈로그에 7건의 스냅샷이 정상 보존되었다.
* MySQL과 달리 재동기화 후 쓰기 작업자(`writer`)를 추가 실행할 필요가 없었다. 재동기화 스냅샷 SCN 자체가 새로운 위치를 형성하기 때문이다.

## 4. 예산 결과
* 실행 명령: `experiments/vslice/v2_source_budget.py --engine oraclemes` (결과 파일: `experiments/vslice/results/v2-budget-oracle.json`). 3개 테이블 총 769,512행을 대상으로 4가지 확인 항목이 모두 정상 통과했다.
* 원천 10초 최고 속도는 `U` > `L` > `C` (52,308 > 10,033 > 8,086 rows/s) 순서를 기록했다.

| 경우 | 설정 | 결과 | 원천 10초 최고 | 예산 대비 |
|---|---|---|---|---|
| `U` | 예산 미지정 (측정 전용) | 통과 (읽기 37.2초) | 52,308 rows/s | 해당 없음 |
| `N` | 예산 미지정, 제어기 부재 | 통과 (종료 코드 2 `BUDGET_NOT_SET`, 수집 세션 개설 0건) | 해당 없음 | 해당 없음 |
| `L` | 로컬 예산 10,000 rows/s | 통과 (읽기 97.9초, 처리기 5초 최고 10,035 rows/s) | 10,033 rows/s | 1.003배 |
| `C` | 제어기 예산 8,000 rows/s (타 점유자 20초 임대 유지) | 통과 (`SOURCE_READ_BUSY` 거부 후 29.0초 대기 승인, 대기 중 송신 0바이트, 처리기 5초 최고 8,031 rows/s) | 8,086 rows/s | 1.011배 |

* `U` 경우: 예산 설정 없이 측정 전용으로 동작했으며, 37.2초 동안 읽기를 수행하여 원천 10초 최고 속도 52,308 rows/s를 기록했다.
* `N` 경우: 시작 전 세션 수 0건 상태에서 예산과 제어기 없이 실행했을 때 즉시 종료 코드 2(`BUDGET_NOT_SET`)로 거부되었으며 수집 세션이 전혀 개설되지 않았다.
* `L` 경우: 로컬 예산 10,000 rows/s 설정 하에서 97.9초 동안 읽기를 수행했다. 원천 10초 최고 속도는 10,033 rows/s(예산 대비 1.003배), 처리기 5초 최고 속도는 10,035 rows/s를 기록했다.
* `C` 경우: 타 점유자가 20초 동안 임대를 유지함에 따라 초기 요청이 `SOURCE_READ_BUSY`로 거부되었다. 대기 중 원천 전송 바이트는 0바이트였으며, 29.0초 대기 후 8,000 rows/s 속도가 승인되었다. 원천 10초 최고 속도는 8,086 rows/s(예산 대비 1.011배), 처리기 5초 최고 속도는 8,031 rows/s를 기록했다.

## 5. 발견한 결함과 측정 방법 보정
1. **수집기 공통 결함 (이벤트 라인 JSON 이스케이프 누락)**:
   - 모든 수집기(`Main`, `MySqlMain`, `OracleMain`)에서 사용하는 이벤트 작성기(`Main.event`)가 큰따옴표만 이스케이프 처리하고 있었다.
   - 4단계의 `source_tls` 이벤트에서 Windows 트러스트스토어 경로의 역슬래시(`\`)가 이스케이프 없이 전달되어 JSON 형식이 깨졌고, 첫 번째 실행(`obud1`)에서 하네스가 수집기 이벤트 판독을 중단하여 해당 실행을 제외 처리했다.
   - 조치: 큰따옴표를 작은따옴표로 변환하는 기존 방식을 유지하면서 `Main.text`가 역슬래시 및 제어 문자를 이스케이프 처리하도록 수정했다.
2. **Oracle 환경의 원천 속도 측정 방법 보정**:
   - 기존 방식(PostgreSQL 및 MySQL 적용 방식)은 원천 컨테이너의 송신 바이트 수를 전체 읽기 시간의 행당 바이트 수 단일 값으로 환산하여 행 단위 속도를 산출했다.
   - 그러나 `obud2` 실행에서 처리기가 예산 범위 내를 유지했음에도 Oracle 환경의 원천 측 계산치가 `L`과 `C`에서 예산 대비 1.17배(각각 11,684 및 9,327 rows/s)로 산출되어 4개 항목 중 2개 항목이 실패하는 왜곡이 발생했다.
   - 추가 진단 실행(`obud3`, `obud4`) 결과, 행당 송신 바이트 수가 일정하지 않음을 확인했다. 테이블 간 행당 바이트 수가 서로 다르고(`LOT` 약 30, `INSPECTION` 약 41, `DEFECT` 32~38바이트), 동일한 `INSPECTION` 테이블 내에서도 부하 실행으로 추가된 후반부 행들이 동일 행 속도에서 약 20% 더 많은 바이트를 송신했다. 그 결과 `v$session` 및 `v$sql`로 수집 세션이 읽는 테이블을 특정하여 테이블별 환산을 적용했음에도 예산 대비 1.13배로 초과 집계되었다.
   - 반면 원천 데이터베이스 자체는 스냅샷 문장들에 대해 반환한 행 수를 직접 집계한다. `v$sql`의 `rows_processed` 항목은 매 인출(fetch, 1,000행)마다 증가하며, 2.5초 주기 샘플링 시 `L`에서 샘플당 정확히 25,000행, `C`에서 20,000행으로 나타났다. 또한 각 읽기 전반의 누적 총합은 원천 전체 행 수(769,512행)와 정확히 일치했다.
   - 이에 따라 Oracle 확인에서는 원천 측 10초 최고 속도 측정 기준으로 `v$sql` `rows_processed` 기반의 행 집계치를 사용하도록 보정했다. 기존 바이트 기반 환산치도 병기 보고된다(`L`: 전체 환산 11,579 rows/s, 테이블별 환산 11,047 rows/s; `C`: 전체 환산 9,289 rows/s, 테이블별 환산 8,948 rows/s). PostgreSQL 및 MySQL은 기존 바이트 기반 방식을 그대로 유지하며 결과도 변경 없다.
   - 실행 이력: `ocut1`(cut), `obud1`(결함 1로 중단), `obud2`(바이트 환산 방식으로 4개 중 2개 실패), `obud3` 및 `obud4`(진단 실행), `obud5`(최종 통과). 원시 로그는 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-cut-budget-1/`에 저장되었다.

## 6. 변경 파일
* `experiments/vslice/vslice.py`: `--engine oraclemes` 옵션을 추가하고 `engine_arg`, `slice_for`, 노드 `source`, 엔진 `ORACLEMES` 설정을 연결했다.
* `experiments/cdc/engine_oraclemes.py`: `groups+1` 회 아카이브 로그 전환과 RMAN 아카이브 redo 삭제를 연계하여 cut 단계의 위치 유실을 재현하는 `stall_until_lost`를 구현했다.
* `src/cdc/cutverify.go`: `verify oraclemes`와 동일한 `JSON_OBJECT` 및 텍스트 타임스탬프 판독 방식을 적용하여 Oracle 원천 DSN(`oracle://`) 대상의 `verify-cut` 비교 기능을 구현했다.
* `experiments/vslice/mes-cut-oracle.json`: Oracle 대문자 명칭(`VERDANDIMES.LOT`, `INSPECTION`, `DEFECT` 및 해당 컬럼들)을 정의한 신규 cut 명세 파일이다.
* `experiments/vslice/s2_cut.py`: `--engine oraclemes` 옵션을 추가했다.
* `experiments/vslice/v2_source_budget.py`: `--engine oraclemes` 옵션을 추가하고 `N` 경우의 `v$session` 세션 점검, 트러스트스토어 절대 경로 설정, Oracle 원천 `v$sql` `rows_processed` 기반 속도 측정을 반영했다.
* `src/intake-pg/src/main/java/verdandi/intake/Main.java`: 이벤트 작성기가 쓰는 `Main.text`를 추가하여 역슬래시 및 제어 문자를 이스케이프하도록 했다.
* `experiments/vslice/results/s2-cut-oracle.json`, `experiments/vslice/results/v2-budget-oracle.json`: cut과 예산 확인의 결과를 추가했다.
* `docs/ENGINE-ENVIRONMENT-NOTES.md`, `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`: 관측 항목, 하네스 수정 이력 2건, 5단계 결과를 추가했다.

## 7. 한계와 후속 항목
* LogMiner 자체의 내부 작업은 스냅샷 예산 범위에 포함되지 않으며(R10), `rows_processed`는 데이터베이스 내부 블록이나 I/O 읽기가 아닌 원천이 스냅샷 문장들에 반환한 행 수만을 집계한다.
* 커넥터 자체에 전송 속도 제한 옵션이 부재하므로 예산 통제는 스냅샷 읽기에만 적용되며 스트리밍 단계에는 적용되지 않는다.
* 이번 확인의 스냅샷 수행 시간은 최대 약 2분으로 기본 `UNDO_RETENTION`(15분)보다 훨씬 짧았으나, 계획 §8에 따라 대규모 테이블을 낮은 예산으로 읽을 때는 `ORA-01555` 방지를 위해 undo 보존 설정을 사전 점검해야 한다.
* 장기 스냅샷 중 undo 재사용으로 인한 `ORA-01555` 위험에 대해 스냅샷 개시 전 undo 보존 상태를 확인하고 경고를 발행하는 점검 체계가 신설되었으며, 세부 내용과 운영 전제는 `docs/ORACLE-UNDO-CHECK-20261116.md`를 참조한다. [결정]
* 본 검증은 각 1회씩 수행된 단기 등록 외 확인이다.
* 복구 절차, `inventory`(자원 점검) 및 대사기(reconciler) 검증은 후속 6단계와 7단계에서 순차적으로 진행된다.

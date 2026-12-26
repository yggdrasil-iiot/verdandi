# 측정 사전 점검 (2026-11-14)

## 0. 문서 정보
- 일자: 2026-11-14/15
- 관련 PR: PR #59, PR #63 (`docs/RECONCILE-SLOWDOWN-CAUSE-20261114.md`), PR #64
- 코드 파일: `experiments/vslice/preflight.py`, `v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`, `experiments/vslice/preflight_check.sh`, `experiments/vslice/preflight_prepared/`(Go, MySQL prepared statement 실행기)
- 결과 파일: `experiments/vslice/results/v1-measurement-preflight.json`
- 증거 묶음: `experiments/vslice/evidence/measurement-preflight-20261114/`

## 1. 요약
- PR #63에서 확인된 원천 컨테이너(`verdandi-cdc-mysql`)의 남은 쿼리(processlist id 46)로 인한 대사기 지연과 FRA 누적으로 인한 Oracle 하네스 실패를 막기 위해, 측정 전 장기 실행 문과 컨테이너 CPU를 점검하고 Oracle RMAN 아카이브 redo 로그를 정리하는 사전 점검 스크립트(`experiments/vslice/preflight.py`)를 추가하고 4개 하네스에 연결했다. [관측]
- 사전 점검에서 문제 발견 시 하네스는 설정 및 프로세스를 시작하기 전에 `PREFLIGHT_FAILED (the run was not started):` 메시지와 문제 목록을 출력하고 종료 코드 78로 즉시 종료하여 비정상 상태에서의 측정을 차단한다. [관측]
- Verdandi 데이터베이스를 대상으로 수행하는 임시 점검 및 라이브 점검 쿼리에 서버 측 제한시간 설정을 의무화하고 점검 후 세션 정리를 확인하도록 규칙을 수립했다. [결정]
- 사전 점검을 적용한 7번의 하네스 측정(MySQL 433.9초, 453.2초, 465.2초; Oracle 805.7초, 815.6초, 816.6초, 842.9초)은 남은 쿼리가 있던 PR #63 실행(545.6-567.6초, 981.3초)보다 빨랐으나 PR #63의 청정 실행(411.9초, 421.9초, 741.6초, 752.6초)보다는 느렸으며, 이 차이의 원인은 확인되지 않았다. [관측]

## 2. 점검 항목

| 항목 | 대상 | 기준 | 환경 변수 |
| :--- | :--- | :--- | :--- |
| 장기 실행 문 | 기동 중인 모든 Verdandi 데이터베이스 컨테이너 (PostgreSQL `verdandi-cdc-primary`, `-standby`, `-sink`; MySQL `verdandi-cdc-mysql`, `-mysql-replica`; SQL Server `verdandi-cdc-mssql`; Oracle `verdandi-prot-oracle`). 점검 자체의 세션은 제외 | `VERDANDI_PREFLIGHT_STMT_S` 초과 실행 중인 활성 문 (PostgreSQL: `pg_stat_activity` 활성 클라이언트 백엔드; MySQL: `processlist` 명령 `Query` 및 `Execute`[`command IN ('Query', 'Execute')`], event_scheduler 및 시스템 사용자 제외; SQL Server: `sys.dm_exec_requests` 사용자 프로세스, SQLAgent 제외; Oracle: `v$session` USER ACTIVE, `last_call_et`). 각 엔진 쿼리에서 문 텍스트는 공백 및 필드 구분자를 치환하여 한 줄로 평탄화하며, 필드 개수가 잘못된 행은 문제로 처리 | `VERDANDI_PREFLIGHT_STMT_S` (기본값 60초) |
| 컨테이너 CPU 사용률 | 각 Verdandi 컨테이너 (`docker stats`) | `VERDANDI_PREFLIGHT_SAMPLES`번 표본 모두에서 `VERDANDI_PREFLIGHT_CPU_PCT`% 초과 시 문제로 판정 (표본 수가 요청 수보다 적은 경우도 문제로 판정) | `VERDANDI_PREFLIGHT_SAMPLES` (기본값 3), `VERDANDI_PREFLIGHT_CPU_PCT` (기본값 50) |
| Oracle 아카이브 및 FRA 사용률 | Oracle 컨테이너 `verdandi-prot-oracle` (Oracle 하네스 전용, `oracle=True`) | 다른 모든 점검을 통과하고 Oracle 인스턴스에 다른 사용자 세션이 접속해 있지 않은 경우에만 RMAN 정리를 실행(그렇지 않으면 건너뛰고 사유 기록; 싱크가 존재하지만 실행 중이 아니거나 쿼리 오류 또는 숫자가 아닌 값으로 확인 불가 시 문제로 판정하여 정리를 거부하고 건너뛰며 사전 점검은 종료 코드 78로 실패, 존재하지 않는 컨테이너·싱크에 없는 데이터베이스·누락된 슬롯만 위치가 없는 것으로 consumer_positions.absent에 기록)하며, `VERDANDI_ARCHIVE_KEEP_MIN`분 이전 완료된 아카이브 redo 로그 중 next_change#가 한계(현재 SCN, 보존된 모든 소비자 위치(재시작 SCN(`sink_cursor.resume`; 첫 재시작 지점 전에는 비어 있음)과 커밋 SCN(`src_pos` 앞 8바이트) 중 작은 값; 숫자가 아닌 재시작 값은 문제로 판정하여 정리 거부), 가장 오래된 열린 트랜잭션의 시작 SCN(`V$TRANSACTION`) 중 최솟값)보다 낮은 로그만을 시퀀스 순으로 삭제. FRA 한도가 0 MB 이하이거나 정리 후 FRA 사용량이 한도의 `VERDANDI_PREFLIGHT_FRA_PCT`% 초과 시 문제로 판정. 다른 하네스는 Oracle 아카이브를 건드리지 않음 | `VERDANDI_ARCHIVE_KEEP_MIN` (기본값 60), `VERDANDI_PREFLIGHT_FRA_PCT` (기본값 50) |

- `docker ps` 실패, `verdandi-*` 컨테이너 부재, `docker stats` 실패, 요청보다 적은 CPU 표본 수, 쿼리 오류, 파싱 불가능한 행, 제한시간 초과는 각각 문제가 되어 사전 점검이 실패한다. [관측]
- 점검 쿼리 자체의 제한시간으로 PostgreSQL 점검은 `statement_timeout 20000 ms`, MySQL 점검은 `MAX_EXECUTION_TIME(20000)`을 설정하며, SQL Server와 Oracle은 카탈로그 조회에 대한 서버 측 제한시간이 없어 클라이언트 제한시간으로만 한정된다(코드에 명시). [관측]
- 전체 결과는 `<run dir>/preflight.json`에 기록되며, Oracle 정리 결과에는 `other_sessions`, `bound_scn`, `through_sequence`, `deleted`가 기록된다. [관측]
- 하네스 요약(`summary.json`)의 `"preflight"` 아래에 `passed`, `problems`(Oracle의 경우 `oracle_fra` 포함) 필드가 기록되며, 하네스가 결과 사전(`res`)을 만들 때 앞서 받은 결과로 이 필드를 채운다. [관측]
- 문제 발견 시 하네스는 설정을 시작하기 전에 `PREFLIGHT_FAILED (the run was not started):` 메시지와 문제 목록을 출력하고 종료 코드 78로 종료하며, 거부된 실행 디렉터리에는 `preflight.json`과 `run.log`(그리고 확인 스크립트가 작성한 `exit.txt`, `files.txt`)만 남는다. [관측]
- `VERDANDI_PREFLIGHT=off` 설정 시 사전 점검을 건너뛰고 결과에 건너뜀(skipped)으로 기록한다(사전 점검 자체의 진단 목적). [관측]
- 4개 하네스(`v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`)는 인자 파싱 직후, 설정(Slice, reset) 및 실행의 모든 프로세스 시작 전에 `preflight.require()`를 호출한다. [관측]
- `preflight.py`는 필요한 상수(`cdc_matrix.PW`, `mes_env_mssql.SA_PW`)를 모듈 import 없이 원천 텍스트에서 직접 읽어 들여 `VERDANDI_CDC_BIN` 경로 고정으로 인한 실패(`FileNotFoundError: [WinError 2]`)를 방지하며 두 모듈은 import되지 않은 상태를 유지한다. [관측]

## 3. 임시·라이브 점검 규칙
- Verdandi 데이터베이스를 대상으로 쿼리를 실행하는 임시 점검 또는 라이브 점검은 데이터베이스 엔진이 지원하는 경우 각 쿼리에 서버 측 제한시간(MySQL: 대사기 자체의 읽기와 동일하게 `MAX_EXECUTION_TIME` 힌트, PostgreSQL: `statement_timeout`)을 부여해야 하며, 클라이언트 측 데드라인 단독으로는 서버 실행을 중단시키지 못한다(id 46). [결정]
- 점검 후에는 서버에서 해당 세션이 정리되었는지 확인해야 한다(PR #59의 reset-live-3에서 cut 후 PostgreSQL, MySQL, SQL Server에서 기존 세션이 8-57 ms 내에 정리된 것을 확인한 방식). [결정]
- 이후 사전 점검 단계에서 60초를 초과하여 실행 중인 문이 남아 있으면 다음 측정을 거부하여, 남은 쿼리가 측정 후가 아니라 측정 전에 발견되도록 한다. [결정]

## 4. 확인
- 음성 점검 스크립트(`experiments/vslice/preflight_check.sh`)는 장기 실행 문들을 시작하고 기준값 5초로 사전 점검을 실행한 뒤, loaded 종료 코드 78 및 5개 문(MySQL 텍스트, MySQL prepared, PostgreSQL 두 줄, SQL Server, Oracle) 각각에 대한 문제 발생을 확인하고, 문 종료 후 종료 코드 0으로 통과하는지 확인하며, 조건 충족 시 `NEGATIVE CHECK OK`, 실패 시 `FAILED`를 출력하고 0 또는 1로 종료한다(각 실행기의 표준 오류 `launch-*.err`, `launch-oracle.out` 보존). 음성 점검의 MySQL cross join에는 `MAX_EXECUTION_TIME(150000)`, prepared SLEEP에는 `MAX_EXECUTION_TIME(130000)`, PostgreSQL pg_sleep에는 `statement_timeout 150000`이 적용되며, 종료 트랩(exit trap)이 MySQL 문을 종료하고 PostgreSQL 문을 취소한다. [관측]
- 모의 점검(`scripts/mock-failures.py`, 출력 `observations/mock-failures.txt`)은 기존 10가지 경우(`docker ps` 실패, verdandi 컨테이너 없음, `docker stats` 실패, CPU 표본 부족, 두 줄 문 행, PostgreSQL 쿼리 오류는 모두 `passed=false` 및 문제 발생; 정상 상태는 `passed=true`; "oracle FRA limit 0"[`passed=false`, 문제 "FRA limit is 0.0 MB"], "oracle consumer positions fail"[`passed=false`, 정리 건너뜀], "oracle kept position bounds cleanup"[`passed=true`, 현재 SCN 5000보다 낮은 보존된 위치인 `bound_scn 1234`])에 실제 `oracle_cursors()`와 스텁 싱크를 사용한 3가지 경우("oracle restart SCN below commit SCN"[restart 1500, commit 2000, protect sink absent 시 `passed=true`, `bound_scn 1500`], "oracle protect sink stopped"[`passed=false`, 문제 "verdandi-prot-sink: position not checkable (running=false)", 정리 건너뜀], "oracle restart SCN not a number"[resume 'abc' 시 `passed=false`, 정리 건너뜀])를 더한 13가지 경우를 확인하여 `MOCK CHECK OK`를 출력했다. [관측]
- `preflight-check-1`(스크립트 첫 번째 시도): SQL Server와 Oracle 문은 보고되지 않았으며, 부하 상태에서 싱크 `pg_sleep`, MySQL id 345, MySQL CPU(99.24/99.69/99 %)의 3가지 문제로 실패했고, 문을 종료한 후 실행한 결과는 통과했다. [관측]
- 재현(`msys-pathconv`): `MSYS_NO_PATHCONV` 없이 실행 시 `docker exec verdandi-cdc-mssql /opt/mssql-tools18/bin/sqlcmd ...`는 종료 코드 126과 `exec: "C:/Program Files/Git/opt/mssql-tools18/bin/sqlcmd": ... no such file or directory`로 실패했고, `sqlplus -s / as sysdba`는 종료 코드 1과 SQL*Plus 사용법 안내문(`Refer to the SQL*Plus User's Guide and Reference for more information.`)을 출력하며 종료되었으며, `MSYS_NO_PATHCONV=1` 설정 시 두 명령 모두 1개 행을 반환하고 종료 코드 0으로 성공했다. [관측]
- 따라서 `preflight-check-1`에서 SQL Server와 Oracle 문이 보고되지 않은 원인은 Git Bash의 경로 변환으로 본다. 그 실행 자체의 실행기 표준 오류는 보존되지 않았으므로 이 원인은 재현으로부터 도출한 설명이다. [추론]
- `preflight-check-2`: 부하 상태에서 5가지 문제(`verdandi-cdc-sink` pg_sleep 16초, `verdandi-cdc-mysql` id 350 cross join 16초, `verdandi-cdc-mssql` 세션 59 WAITFOR 16초, `verdandi-prot-oracle` sid 224 DBMS_SESSION.SLEEP 16초, `verdandi-cdc-mysql` CPU 99.13/99.02/99.38 %)로 실패(종료 코드 78)했고, 문 종료 후 실행한 결과는 통과(종료 코드 0)했다. [관측]
- `preflight-check-3`(단언 추가 음성 점검): 부하 상태에서 6가지 문제(`verdandi-cdc-sink` 문 13422 pg_sleep 16초[두 줄로 전송되어 `SELECT pg_sleep(120)`으로 보고됨], `verdandi-cdc-mysql` 문 429 cross join 16초, `verdandi-cdc-mysql` 문 430 `SELECT /*+ MAX_EXECUTION_TIME(130000) */ SLEEP(120)` 15초[prepared statement], `verdandi-cdc-mssql` 문 59 WAITFOR 16초, `verdandi-prot-oracle` 문 224 DBMS_SESSION.SLEEP 17초, `verdandi-cdc-mysql` CPU 100.57/100.47/100.07 %)로 종료 코드 78을 기록했고, 5개 문이 모두 발견되었으며, 문 종료 후 종료 코드 0으로 통과하여 `NEGATIVE CHECK OK (loaded exit 78, after exit 0)` 및 스크립트 종료 코드 0을 기록했다. [관측]
- `preflight-refuse-mysql`: 싱크에 120초 `pg_sleep`을 실행하고 기준값을 5초로 설정했을 때, `v1_reconcile_mysql.py`는 14초 후 "verdandi-cdc-sink: statement 9060 (postgres) running 11 s: SELECT pg_sleep(120)" 메시지와 함께 종료 코드 78로 종료되었으며, 기록된 메시지는 `PREFLIGHT_FAILED (nothing was started):`였다(실행 디렉터리에는 `collector.err`와 `collector.jsonl`[모두 0바이트], `cut-lot-defect.json`, `preflight.json`, `run.log`[스크립트가 작성한 `exit.txt`, `files.txt` 포함]만 남음). [관측]
- 4개 하네스 거부 확인: 싱크에 120초 `pg_sleep`을 실행하고 기준값을 5초로 설정했을 때, `v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`는 각각 14초 후 `PREFLIGHT_FAILED (the run was not started):` 메시지와 함께 종료 코드 78로 종료되었으며, 각 실행 디렉터리에는 `preflight.json`과 `run.log`(그리고 `exit.txt`, `files.txt`)만 남았다. [관측]
- C1 적용 직후 첫 실행(`oracle-preflight-prE2-3`, `mysql-preflight-prE2-3`)은 하네스가 `verdandi-cdc`를 시작할 때 `FileNotFoundError: [WinError 2]`로 실패했다(`preflight.py`가 하네스의 `VERDANDI_CDC_BIN` 설정 전에 `cdc_matrix`를 import하여 BIN이 기본 경로로 고정되었기 때문). `preflight.py`는 이제 필요한 상수(`cdc_matrix.PW`, `mes_env_mssql.SA_PW`)를 import 없이 원천 텍스트에서 직접 읽으며 두 모듈은 import되지 않은 상태로 유지된다. 실패한 두 실행 모두 사전 점검은 통과했었으며, Oracle 실행의 경우 아카이브 정리가 수행되었다(bound_scn 14792830, sequence 196까지 7개 삭제; FRA 1,747.8 MB 11개 파일에서 536.5 MB 4개 파일로 정리). [관측]
- `run-verify-2.sh` 및 `run-verify-3.sh`가 `MSYS_NO_PATHCONV=1` 환경에서 `taskkill //F`를 실행하여 `typeperf`가 중단되지 않고 `run-verify-4.sh`의 taskkill 전까지 실행의 `host.csv`에 계속 기록되었으며, `bundle.py`가 `host.csv`의 행을 실행 종료(`exit.txt` 시점)까지만 유지하도록 수정됨에 따라 `mysql-preflight-prE2-2`의 호스트 CPU 중앙값은 11.4 %로 정정되었다(문서 첫 버전의 11.3 %는 실행 종료 후 데이터가 포함된 사본에서 계산된 값임). [관측]
- 아래 표의 7번의 하네스 측정은 측정 잠금(`D:/vs/measure.lock`) 하에서 바이너리 prE2(최종 PR #59 빌드), 단계 R2 및 R3으로 수행되었으며, 모든 확인을 통과하고 사전 점검을 통과했다. [관측]
- `oracle-preflight-prE2`에서 RMAN은 11개의 아카이브 로그를 삭제했으며, FRA 사용량은 8,192 MB 중 정리 전 2,786.8 MB(17개 파일)에서 정리 후 883.3 MB(6개 파일)가 되었다. [관측]
- `oracle-preflight-prE2-4`의 아카이브 정리에서는 다른 사용자 세션이 없음을 확인하고 bound_scn 14810968, sequence 197까지 1개의 아카이브 로그를 삭제하여, FRA 사용량은 8,192 MB 중 536.5 MB(4개 파일)에서 363.6 MB(3개 파일)로 정리되었다. [관측]
- `preflight-check-4` 음성 점검에서는 쿼리 형태 일치로 무관한 세션이 정리되던 문제(E3)를 방지하기 위해 실행별 태그 `pfcheck-25802-1794673393`을 적용하여 세션을 실행하고 `launched.txt`에 기록했다(MySQL 496, 495, PostgreSQL 16708). 5개 문이 모두 발견되어 부하 시 종료 코드 78(`loaded exit 78`)을 기록했고, 정리 단계에서는 해당 태그가 지정된 세션만 종료("mysql killed 496", "mysql killed 495", "pg cancelled 16708")한 뒤 부하 제거 후 종료 코드 0(`after exit 0`)을 확인하여 `NEGATIVE CHECK OK (loaded exit 78, after exit 0)` 및 스크립트 종료 코드 0을 기록했다. [관측]
- `oracle-preflight-prE2-5` 실행(prE2, R2, R3 모든 점검 통과, 사전 점검 통과)의 정리 단계에서는 소비자 위치로 `verdandivs_oracle`의 `vs_reconcile` 슬롯 SCN 14811577(이전 Oracle 하네스 실행 위치)을 확인했고 다른 세션은 접속해 있지 않았다. 정리 한계는 해당 위치와 동일한 `bound_scn 14811577`로 지정되어 시퀀스 199까지 2개 파일이 삭제되었으며, FRA 사용량은 8,192 MB 중 1,057.5 MB(7개 파일)에서 711.9 MB(5개 파일)로 감소했다. [관측]
- 이전 실행인 `oracle-preflight-prE2-5`(2바퀴 코드)의 한계 14811577은 verdandivs_oracle 슬롯 vs_reconcile의 커밋 SCN만을 사용했으며 verdandi-prot-sink는 읽지 않았다. [관측] 당시 verdandi-prot-sink 컨테이너가 존재하지 않아(현재 코드에서 사용하지 않는 이전 종료 컨테이너 eidos-prot-sink만 존재) protect 위치가 존재하지 않았다. [관측] 해당 시점의 vs_reconcile 재시작 SCN은 기록되지 않았으므로(해당 실행 자체가 이후 커서를 다시 씀) 삭제된 아카이브 로그 2개가 그보다 낮았는지는 알 수 없다. [근거 필요]
- 재확인 실행 `oracle-preflight-prE2-6`(prE2, R2, R3, 모든 점검 통과, 사전 점검 통과)의 정리 작업에서 consumer_positions는 verdandi-cdc-sink/verdandivs_oracle 슬롯 vs_reconcile의 커밋 SCN 15179490, 재시작 SCN 15545536, 보존 위치 15179490이었고, absent는 "verdandi-prot-sink: no container"였으며 다른 세션은 없었다. 정리 한계 bound_scn 15179490 기준으로 시퀀스 203까지 4개가 삭제되었으며, FRA는 8,192 MB 중 1,406.5 MB(9개 파일)에서 712.6 MB(5개 파일)가 되었다. [관측]
- 남은 쿼리가 실행 중이던 PR #63 측정 결과는 MySQL R3 545.6-567.6초(mysql-ab-1..4), 읽기 중앙값 35-36 ms, 판정 중앙값 246.0-254.5 ms였으며, oracle-inject-prE2는 R3 981.3초였다. [관측]

| 실행 ID | 배선 버전 | R3 초 | R3 span 초 | 읽기 중앙값 ms | 판정 중앙값 ms | MySQL 컨테이너 CPU 중앙값 % | 싱크 CPU 중앙값 % | 호스트 CPU 중앙값 % |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| oracle-preflight-prE2-4 | 수정 배선 (설정 전) | 805.7 | 689.7 | 47.0 | 216.0 | 0.4 | 23.2 | 9.0 |
| mysql-preflight-prE2-4 | 수정 배선 (설정 전) | 433.9 | 340.2 | 24.0 | 199.0 | 1.8 | 68.8 | 10.7 |
| oracle-preflight-prE2-5 | 수정 배선 (설정 전, 소비자 위치 한계) | 816.6 | 696.7 | 48.0 | 214.0 | 0.4 | 6.5 | 8.7 |
| oracle-preflight-prE2-6 | 수정 배선 (설정 전, 재시작 SCN 한계) | 842.9 | 724.0 | 51 | 228 | 0.5 | 6.7 | 10.7 |
| oracle-preflight-prE2 | 초기 배선 (설정 후) | 815.6 | 698.1 | 47 | 215 | 0.4 | 21.2 | - |
| mysql-preflight-prE2 | 초기 배선 (설정 후) | 453.2 | 351.9 | 26 | 198 | 1.9 | 73.1 | - |
| mysql-preflight-prE2-2 | 초기 배선 (설정 후) | 465.2 | 363.2 | 27.0 | 202.5 | 1.9 | 70.7 | 11.4 |
| mysql-afterkill-prE2 | - | 411.9 | 317.1 | 22 | 182 | 1.6 | 69.7 | - |
| mysql-afterkill-prC | - | 421.9 | 323.9 | 22.0 | 184.0 | 1.6 | 67.1 | - |
| oracle-afterfra-prE2 | - | 741.6 | 631.9 | 40 | 191 | 0.3 | 7.9 | - |
| oracle-afterfra-prE | - | 752.6 | 643.1 | 40.0 | 192.0 | 0.3 | 17.4 | - |

- `docker stats` 표본 중 20 %를 초과한 컨테이너는 다음과 같다: `oracle-preflight-prE2-4`에서는 `verdandi-prot-oracle`(최대 84.11 %, 중앙값 18.26 %)과 싱크(최대 101.53 %); `mysql-preflight-prE2-4`에서는 싱크(최대 101.71 %), `verdandi-cdc-mysql`(최대 49.83 %, 중앙값 1.79 %), `verdandi-prot-oracle`(최대 77.42 %, 중앙값 1.585 %); `oracle-preflight-prE2`에서는 `verdandi-prot-oracle`(최대 92.88 %)과 싱크(최대 102.96 %); `mysql-preflight-prE2`에서는 싱크(최대 105.65 %)와 `verdandi-prot-oracle`(최대 69.03 %, 중앙값 1.2 %); `mysql-preflight-prE2-2`에서는 싱크(최대 105.38 %)와 `verdandi-cdc-mysql`(최대 75.83 %, 중앙값 1.9 %). [관측]
- `oracle-preflight-prE2-6`에서 20 %를 초과하는 표본이 관측된 컨테이너는 verdandi-prot-oracle(최댓값 91.89 %, 중앙값 19.09 %) 및 싱크(최댓값 101.56 %)이다. 원천 행은 동일하다(lot=131835 inspection=879767 defect=106128 mes_audit=270592). [관측]
- 비교 대상인 PR #63 청정 실행과 원천 행 수는 동일하다(MySQL lot=114574 inspection=773149 defect=92068 audit=211594, Oracle lot=131835 inspection=879767 defect=106128 mes_audit=270592). [관측]

## 5. 남은 차이
- 7번의 사전 점검 측정(MySQL 433.9초, 453.2초, 465.2초; Oracle 805.7초, 815.6초, 816.6초, 842.9초)은 남은 쿼리가 실행 중이던 측정(MySQL 545.6-567.6초, Oracle 981.3초)보다는 모두 빨랐으나, PR #63의 청정 실행(MySQL 411.9초, 421.9초; Oracle 741.6초, 752.6초)보다는 느렸다. [관측]
- 원천 행 수는 동일했고, 사전 점검에서 60초를 초과한 문은 발견되지 않았다. MySQL 컨테이너 CPU 중앙값은 0.4-1.9 %였으나, 낮은 중앙값이 간헐적인 부하를 배제하는 것은 아니며 일시적인 최대값이 있었다(`mysql-preflight-prE2-2`에서 최대 75.83 %, `mysql-preflight-prE2-4`에서 최대 49.83 %). 호스트 CPU 중앙값은 `mysql-preflight-prE2-2` 11.4 %, `mysql-preflight-prE2-4` 10.7 %, `oracle-preflight-prE2-4` 9.0 %, `oracle-preflight-prE2-6` 10.7 %로 PR #63 A/B 측정의 17.7-18.0 %보다 낮았다. [관측]
- 이 차이의 원인은 확인되지 않았다. 측정 간에 재사용되었으며 2일 동안 기동 중이었던 싱크 데이터베이스(`verdandi-cdc-sink`)의 상태, Docker VM 자체의 상태, 디스크 상태는 측정되지 않았다. [근거 필요]
- 측정 잠금 아래에서 verdandi-cdc-sink 컨테이너를 재시작한 뒤 수행한 Oracle R2+R3 실행에서 oracle-sinkrestart-prE2-1은 R3 797.6 s, oracle-sinkrestart-prE2-2는 R3 801.7 s로, 청정 실행인 oracle-afterfra-prE2의 741.6 s 및 oracle-afterfra-prE의 752.6 s 수준으로 회복되지 않았다(docs/SINK-STATE-ISOLATION-20261115.md 참조). [관측]
- 누적된 싱크 프로세스 상태와 테이블 또는 카탈로그 비대화가 원인이라는 설명은 약화되었으나, 볼륨이 유지되었고 파일시스템과 VM 캐시를 명시적으로 초기화하지 않았으므로 싱크 영향이 배제된 것은 아니다. 또한 계산 부분(+13.5~+18.3%)에 비해 wait(+3.4%) 변화가 적었던 패턴(13:05 UTC 이후 시작)은 공유 호스트 또는 VM의 실행 속도 변화에 부합하나, 확인된 원인은 아니다. [추론]

## 6. 한계
- 사전 점검은 측정 시작 시점의 상태만을 확인하므로, 측정 진행 중에 유입되는 부하나 장기 실행 문 또는 사용량이 높은 컨테이너 없이 발생하는 지연 현상은 감지하지 못한다. [관측]
- SQL Server와 Oracle의 카탈로그 조회 점검 쿼리에는 서버 측 제한시간이 없으므로 클라이언트 대기 한도에 의해서만 제한된다. [관측]
- prepared statement에 대한 사전 점검 확인은 MySQL에서만 수행되었다. [관측]
- 후속 작업(이번 PR 대상 아님): `experiments/protect/protect_oracle.py`의 `archive_cleanup()` 역시 재시작 SCN이 아닌 `src_pos` 커밋 SCN만을 한계로 사용한다. [관측]

## 7. 증거 묶음
- 디렉터리: `experiments/vslice/evidence/measurement-preflight-20261114/`
- `runs/<run>/`:
  - `preflight-check-1`, `preflight-check-2`, `preflight-check-3`: `loaded/` 및 `after/` 디렉터리의 `preflight.json`, `result.txt` (`preflight-check-3`은 각 실행기의 표준 오류 `launch-*.err`, `launch-oracle.out` 포함)
  - `preflight-refuse-mysql`: `preflight.json`, `run.log`, `exit.txt`, `files.txt`
  - 4개 하네스 거부 실행: 각 실행의 `preflight.json`, `run.log`, `exit.txt`, `files.txt`
  - `msys-pathconv`: `MSYS_NO_PATHCONV` 없이·있이 실행한 sqlcmd·sqlplus 출력(`mssql.out`, `oracle.out`, `mssql-nopathconv.out`, `oracle-nopathconv.out`)
  - `preflight-check-4`, `oracle-preflight-prE2-5`: 묶음의 새 실행 디렉터리다(`preflight-check-4`의 `launched.txt` 포함).
  - `oracle-preflight-prE2-6`: `host.csv`를 포함하는 새 실행 디렉터리.
  - 하네스 실패 실행(`oracle-preflight-prE2-3`, `mysql-preflight-prE2-3`): `preflight.json`, `run.log`, `exit.txt` 등 실행 디렉터리의 작은 파일(목록은 `MANIFEST.json`)
  - 7개 하네스 성공 실행(`oracle-preflight-prE2`, `mysql-preflight-prE2`, `mysql-preflight-prE2-2`, `oracle-preflight-prE2-4`, `mysql-preflight-prE2-4`, `oracle-preflight-prE2-5`, `oracle-preflight-prE2-6`): `preflight.json`, `summary.json`, `steps.json`, `run.log`, `exit.txt`, `bin.sha`, `dstats.txt`, `reconcile.jsonl`, `collector.jsonl`, `catchup.jsonl` (`mysql-preflight-prE2-2`, `oracle-preflight-prE2-4`, `mysql-preflight-prE2-4`, `oracle-preflight-prE2-5`, `oracle-preflight-prE2-6`은 추가로 `host.csv` 포함, `mysql-preflight-prE2-2`는 `procs-start.txt`, `procs-end.txt` 포함)
- `scripts/`:
  - `run-verify.sh`: 거부 확인 및 초기 Oracle, MySQL 하네스 실행 스크립트
  - `run-verify-2.sh`: 호스트 카운터가 포함된 두 번째 MySQL 하네스 실행 스크립트
  - `run-verify-3.sh`: 단언 음성 점검(`preflight-check-3`), 경로 변환 재현(`msys-pathconv`), 4개 하네스 거부 확인, 수정 배선의 첫 하네스 실행(`*-prE2-3`, 실패)
  - `run-verify-4.sh`: 상수 읽기 수정 후 Oracle·MySQL 하네스 재실행(`*-prE2-4`)
  - `run-verify-5.sh`: `preflight-check-4` 및 `oracle-preflight-prE2-5` 재확인을 실행하는 스크립트다.
- `run-verify-6.sh`: `oracle-preflight-prE2-6`만을 실행하는 새 스크립트.
  - `mock-failures.py`: 모의 실패 확인 스크립트 (출력 `observations/mock-failures.txt`)
  - `bundle.py`: 소형 파일 복사, 줄바꿈(LF) 정규화, 실행 종료 시점까지의 `host.csv` 절삭 및 `MANIFEST.json` 작성 스크립트
  - `analyze.py`: 결과 JSON 재구성 스크립트 (`experiments/vslice/results/v1-measurement-preflight.json`)
- `observations/`:
  - `mock-failures.txt`: 모의 점검 실행 결과
- `MANIFEST.json`: 파일별 바이트 크기 및 sha256 해시를 기록하며, 로컬 사용자 경로는 `<home>`, `<repo>`, `<work>`로, `host.csv`의 호스트 이름은 `<host>`로 대체되었다.
- 대용량 디렉터리(`store/`, `dbz-state/`, `control/`)를 포함한 전체 실행 디렉터리는 `D:/Eidos-Reference-Archive/working/runtime/vslice/<run>`에 보존된다.

# 수집 계정 최소 권한과 키트 리허설 8 (2026-11-17)
## 0. 문서 성격
- 본 문서는 대장 I-35(승인 실행 계정), I-36(PostgreSQL 수집 계정의 `pg_read_all_stats` 보유), I-37(SQL Server Agent 상태 인증서의 개인 키 보존) 과제를 해결한 파일럿 차단 해제 작업의 세 번째 PR(PR C, 커밋 `d248a89`) 및 키트 리허설 8을 기록한 엔지니어링 문서이다. [관측]
- 실험실 환경은 PostgreSQL 주 인스턴스 `127.0.0.1:58110`(데이터베이스 `verdandimes`), SQL Server 컨테이너 `verdandi-cdc-mssql` `127.0.0.1:58130`(데이터베이스 `verdandimes`), 싱크 PostgreSQL `127.0.0.1:58112`로 구성되었다. [관측]
- 모든 과정에서 측정 잠금 `D:/vs/measure.lock`을 선점하여 진행하였으며 완료 후 슬롯 `verdandi_pilot` 및 싱크 데이터베이스 `verdandipilot8_pg`, `verdandipilot8_mssql`을 삭제하고 잠금을 해제하여 실험실을 정리하였다. [관측]
- 본 작업의 산출물과 실행 이력은 근거 폴더 `experiments/vslice/evidence/pilot-least-privilege-20261117/`에 보관하였다. [관측]
## 1. 요약
- 대장 I-36에 따라 PostgreSQL에서 `verdandi_capture`의 `pg_read_all_stats` 권한을 회수하고 SECURITY DEFINER 함수 `verdandi_ops.walsender_reply(name)`를 통해 유휴 원천 복제 상태를 확인하도록 개선하였다. [관측]
- 대장 I-37에 따라 SQL Server에서 함수 서명 직후 `ALTER CERTIFICATE verdandi_agent_status_cert REMOVE PRIVATE KEY`를 실행하여 데이터베이스의 인증서에서 개인 키를 제거하였다(master에는 공개 키만 복사된다). [관측]
- 대장 I-35와 관련하여 PostgreSQL, MySQL, SQL Server 전반에서 별도의 승인 전용 계정을 신설하지 않고 수집 계정을 승인 계정으로 일원화하여 운용하기로 결정하였다. [결정]
- 커밋 `d248a89`로 제작된 빌드 키트를 활용해 리허설 8을 수행하였으며 PostgreSQL과 SQL Server 양쪽 모두에서 정상적으로 `reconcile_pass`를 확인하였다. [관측]
## 2. 변경 전
- 대장 I-36: 기존 PostgreSQL 계정 SQL은 유휴 원천 환경에서 수집기가 `pg_stat_replication`을 통해 자체 walsender의 `write_lsn` 및 `reply_time`을 열람할 수 있도록 `verdandi_capture`에 `pg_read_all_stats`를 부여하였으나(해당 권한 부재 시 자체 세션이어도 해당 열이 NULL로 반환됨), 이 역할은 타 계정의 `pg_stat_activity.query`를 포함해 모든 세션의 통계 및 질의문 본문을 노출하는 문제를 내포하였다. [관측]
- 대장 I-37: `dbo.verdandi_agent_running`에 서명하는 인증서 `verdandi_agent_status_cert`가 데이터베이스 `verdandimes` 내에 개인 키를 유지하고 있어, 인증서 암호와 제어 권한을 가진 주체가 다른 모듈에 임의 서명하여 로그인의 `VIEW SERVER STATE` 권한으로 실행할 수 있는 잠재 위험이 존재하였다. [추론]
- 대장 I-35: 파일럿 키트 안내서에는 실험실에서 관리자 계정으로 `approve`를 실행한 것으로 기술되어 있었으며 최소 권한 기준이 수립되지 않은 상태로 [근거 필요] 표시가 붙어 있었다. [관측]
## 3. 변경
- PostgreSQL 계정 SQL(`experiments/vslice/mes_env.py`에서 정의되고 `tools/export_dba_sql.py`를 거쳐 `pilot/sql/postgresql/accounts.sql`로 추출)에 REPLICATION, SUPERUSER, CREATEDB, CREATEROLE, BYPASSRLS 권한이 배제된 NOLOGIN 역할 `verdandi_ops_owner`를 정의하고 `pg_read_all_stats`를 부여한 뒤, 스키마 `verdandi_ops` 및 고정 `search_path`를 지닌 SECURITY DEFINER 함수 `verdandi_ops.walsender_reply(name)`를 소유하도록 설정하였다. [관측]
- 상기 함수는 지정된 슬롯을 담당하고 `usename = session_user` 조건에 부합하는 walsender에 한해서만 `write_lsn`과 `reply_time`을 반환하며, PUBLIC에 대한 EXECUTE 권한을 박탈하고 `verdandi_capture`에 USAGE 및 EXECUTE를 부여하는 동시에 `verdandi_capture`의 `pg_read_all_stats` 소속을 해제하여 단일 트랜잭션으로 반영하였다. [관측]
- PostgreSQL 수집기 `src/intake-pg/src/main/java/verdandi/intake/Main.java`는 확인용 연결마다 1회 `to_regprocedure('verdandi_ops.walsender_reply(name)')`를 확인하여 `via` 값이 `function` 또는 `pg_stat_replication`인 `walsender_reply_source` 이벤트를 기록하도록 변경하였고, 함수가 존재하면 함수를 경유해 조회하며 없으면 기존 `pg_stat_replication` 직접 조회를 유지하도록 구현한 뒤 `mvn -q -o compile` 성공을 확인하였다. [관측]
- SQL Server 계정 SQL(`experiments/vslice/mes_env_mssql.py`, `pilot/sql/sqlserver/accounts.sql`)은 매 실행 시 master의 기존 인증서 로그인과 인증서, 데이터베이스 내 인증서를 정리한 후 새 인증서를 발급해 함수에 서명하고, `verdandi_capture`에 EXECUTE를 부여하며, `VIEW SERVER STATE`를 보유한 로그인 `verdandi_agent_status_login`과 함께 공개 키를 master로 복제한 다음 `ALTER CERTIFICATE verdandi_agent_status_cert REMOVE PRIVATE KEY`를 실행하도록 수정하였다. [관측]
- `experiments/vslice/s6_least_privilege.py`는 신규 함수 호출 및 `pg_read_all_stats` 권한 미보유 상태를 확인하도록 수정되었으나 이번 작업 과정에서 실행되지는 않았다. [관측]
- 본 PR에서 갱신된 문서는 `pilot/config/secrets.example.json`(`approve_dsn`에 수집 계정 지정), `docs/PILOT-KIT-GUIDE.md`(`approve` 설명 글머리), `docs/PILOT-KIT-SETTINGS.md` 2절, `docs/SOURCE-DBA-CHECKLIST-PG.md`(SQL 블록, 유휴 원천 단락, 회수 절차), `docs/SOURCE-DBA-CHECKLIST-MSSQL.md`(SQL 블록, 인증서 설명 글머리)이다. [관측]
## 4. 리허설 8: PostgreSQL
- 커밋 `d248a89`로 제작된 키트 `verdandi-0.1.0-pilot.d248a89-windows-amd64.zip`(SHA-256 `cdc7bd6a52a1b8ec3438944b9326d8a267c4e3b7acf9695c431bdf46672842a2`, 파일 `197`개)를 폴더 `<rehearsal8>`에 배치하고 `scripts/setup.py`로 설정을 완료한 후 실행 스크립트 `verdandi.ps1`의 각 명령을 구동기 `scripts/step.ps1`을 통해 기록(`runs/<engine>/procedure.log`)하며 실행하였다. [관측]
- PostgreSQL 실행 결과 `check` `1.2`초, `approve` `2.2`초(지문 `49c00896…`로 리허설 4의 관리자 승인 결과와 동일), `start` `269.7`초가 기록되었고, 수집기 이벤트 `walsender_reply_source`에서 `via=function`이 남으며 유휴 대기가 함수를 통해 정상 해소되었고, 시작 `1140.6`초 후 최초 `reconcile_pass` 달성 및 `stop` `2.5`초를 기록하였다. [관측]
- `observations/pg-privileges.txt`에서 `verdandi_capture` 계정 상태를 확인한 결과 `pg_read_all_stats` 소속 여부는 f이며, 함수 호출 시 `write_lsn` 및 `reply_time`이 정상 반환(t|t)된 반면 `pg_stat_replication` 직접 조회 시 2개 행 중 유효한 `write_lsn`과 `reply_time`은 0개였고 타 세션 질의문 조회 결과 0개 행, `verdandi_ops` 스키마 내 CREATE 거부를 확인하였다. [관측]
- `observations/pg-withdrawal.txt`에서 `verdandimes`의 postgres 계정으로 `DROP OWNED BY verdandi_ops_owner; DROP ROLE verdandi_ops_owner;` 실행 시 남은 역할 0개, 스키마 0개, 함수 0개 및 `pg_read_all_stats` 소속으로 `pg_monitor`만 남음을 확인하였으며, 계정 SQL 재실행을 통해 `verdandi_capture`의 EXECUTE 권한 t 및 `pg_read_all_stats` f 상태로 복구됨을 확인하였다. [관측]
## 5. 리허설 8: SQL Server
- SQL Server(제어기 `127.0.0.1:58202`) 실행 결과 `check` `1.1`초, `approve` `0.6`초, `start` `109`초가 기록되었고, 수집기 이벤트 `agent_status`에서 `running=1`이 기록되었으며, 시작 후 `393.3`초 시점의 첫 발생을 포함해 총 `3`회의 `reconcile_pass` 이벤트가 기록된 후 `stop` `2.2`초가 소요되었다. [관측]
- `observations/mssql-cert.txt`에서 계정 SQL을 2회 연속 실행한 뒤 확인한 결과 `verdandimes` 및 master 양쪽 모두에서 인증서가 `NO_PRIVATE_KEY` 상태로 개인 키가 안전하게 제거되었음을 확인하였다. [관측]
- 함수는 그 인증서로 서명되어 있었고 로그인이 `CONNECT SQL`과 `VIEW SERVER STATE`를 보유하며, `verdandi_capture` 계정으로 함수 실행 시 `1`이 반환되는 반면 `sys.dm_server_services` 직접 조회는 거부(Msg 297/300)됨을 확인하였다. [관측]
## 6. 승인 계정 (I-35)
- `observations/i35-approve.txt`(`scripts/i35.py`를 `<rehearsal7>` 폴더에서 구동)를 통해 수집 계정으로 신규 카탈로그에 `schema-approve`를 실행한 결과를 리허설 4의 관리자 승인과 비교 분석하였다. [관측]
- PostgreSQL의 경우 승인 대상 테이블 메타데이터와 지문이 완전히 일치하였고 양측 모두 `unapproved_published` 값이 1로 동일함을 확인하였다. [관측]
- MySQL(go-sql-driver DSN 형태)의 경우 승인 대상 테이블 메타데이터는 동일하였으나 `unapproved_readable` 집계치가 수집 계정 1개 대 관리자 4개로 달라 지문 차이가 발생하였으며, SQL Server는 리허설 7(PR #89)에서 이미 수집 계정 승인 적합성을 확인하였다. [관측]
- PostgreSQL, MySQL, SQL Server 엔진에서 별도의 승인 전용 계정을 두지 않고 수집 계정을 승인 계정으로 확정하여 운용하기로 결정하였다. [결정]
## 7. 한계와 다음 단계
- PostgreSQL에서 함수 배포 단계는 선택 절차로 유지되며, 함수가 부재하더라도 수집기는 대체 경로를 통해 수집을 지속하므로 유휴 원천에서 시점 고정 사본 대기가 다음 커밋까지 이어질 뿐이다. [결정]
- Oracle 환경에서 수집 계정을 통한 승인 결과 비교는 이번 작업에서 별도로 수행하지 못하였다. [근거 필요]
- `s6_least_privilege.py`는 스크립트 수정 후 이번 작업에서 직접 구동하여 확인하지 않았다. [관측]
- `REMOVE PRIVATE KEY` 적용으로 인해 향후 `dbo.verdandi_agent_running`을 수정해야 할 경우 `ADD SIGNATURE` 단독 적용은 불가하며 전체 계정 SQL 블록을 재실행하여 신규 인증서를 발급해야 한다. [추론]
- 수집기의 함수 부재 시 대체 실행 경로는 리허설 8에서 직접 재현되지 않았으나 본 변경 이전에 쓰이던 경로이다. [관측]
- 향후 Oracle 파일럿을 진행하기 전에 대장 I-39(유휴 원천 환경에서 Oracle 대사기의 최초 실행 처리) 해결이 선행 과제로 남아 있다. [결정]
- 수집기는 확인용 연결 수명 동안 함수의 부재 상태를 캐시하므로, 유휴 대기 중에 함수를 설치하더라도 재연결하거나 수집기를 재시작해야만 반영된다. [추론]
- 물리적 스탠바이 환경에서 해당 함수는 스탠바이 자체 뷰를 읽으나 리허설 8은 프라이머리만 다루었으므로, 스탠바이 환경 동작에 대한 확인 근거가 필요하다. [근거 필요]
- `SQL Server`의 교체 작업은 원자적이지 않아 실행이 중단될 경우 해당 블록을 다시 실행할 때까지 `Agent` 상태 함수를 사용할 수 없게 된다. [추론]

## 8. 외부 검토 후 조치
- `PR #90`의 외부 검토에 따라 `PostgreSQL` 점검표 선택 절의 `COMMIT` 직전에 `REVOKE pg_read_all_stats FROM verdandi_capture`를 추가하여 수집 계정의 과다 권한 잔존을 방지하고, 철회 절에서 로그인 롤 3개를 먼저 삭제한 뒤 `DO` 블록으로 `verdandi_ops_owner` 존재 시에만 삭제하도록 변경하였으며, `tools/export_dba_sql.py`에서 인증서가 개인 키를 유지한다는 헤더 표기를 바로잡고 `pilot/sql/sqlserver/accounts.sql` 계정 SQL을 재생성하였다. 이어 실험실 프라이머리에서 `BEGIN … ROLLBACK` 철회 실행(`observations/pg-withdrawal-guarded.txt`)을 수행하여 롤 삭제, 롤이 없을 때의 재실행 무오류, 롤백 후 4개 롤 복구를 확인하였다. [관측]

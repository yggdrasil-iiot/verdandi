# 파일럿 리허설 키트 설치·운영 안내서

## 0. 문서 정보
- 날짜는 `2026-11-17`이다. 키트는 `tools/package.ps1`로 제작되고, 실행 스크립트는 `pilot/verdandi.ps1`이며, 계정 SQL은 `tools/export_dba_sql.py`로 작성되고, 설정은 `docs/PILOT-KIT-SETTINGS.md`에 있으며, 리허설 기록은 `docs/PILOT-KIT-REHEARSAL-20261117.md`이다. [관측]
- 키트는 첫 파일럿을 위한 리허설 키트이며, 단일 Windows 호스트, 유인 운용, PostgreSQL 싱크를 대상으로 한다. Windows 서비스가 아니며 현장 설치 패키지도 아니다. [결정]

## 1. 키트가 하는 일과 하지 않는 일
- 단일 설정 파일로부터 제어기, 감독 대상 수집기, 대사기를 시작, 점검, 정지한다. 시작한 프로세스 ID를 기록하고 해당 프로세스만 정지한다. 단일 절대 경로 상태 폴더에 상태를 유지하여 재시작 시 그곳에서 재개한다. [관측]
- PostgreSQL 리허설(위 기록)에서 키트는 경로에 공백이 포함된 새 폴더에 압축 해제되었고, 다른 작업 폴더에서 실행되었으며, 실행 중의 삽입·갱신과 정지된 동안의 삭제를 수집했고, 새 초기 동기화 없이 재시작 후 재개되었으며, 정지 후 원천에 비활성 복제 슬롯만 남기고 Verdandi 세션을 남기지 않았다. [관측]
- 빌드 도구가 없는 기기에서의 설치, 서비스 수준 운용(자동 재시작 없음, 부팅 시 시작 없음), 현장이나 DBA에 의한 확인, 다른 운영체제, PostgreSQL 외의 싱크, 성능은 주장하지 않는다. 7대 핵심 약속은 실험실 하네스(`docs/CORE-CLAIMS-MATRIX-20261117.md`)로 확인되었으며, 이 키트를 통해 다시 확인한 것은 아니다. [결정]

## 2. 구성
```text
verdandi-<version>-windows-amd64/
  verdandi.ps1                 실행 스크립트
  bin/                         verdandi-fanout.exe, verdandi-cdc.exe, duckdb.exe, sqlite3.dll, frozen-limits.json
  collector/                   verdandi-intake-pg.jar, site-drivers.json, lib/ (Debezium 3.7.1, JDBC 드라이버), drivers/ (현장이 넣는 MySQL Connector/J)
  config/                      pilot.example.json, secrets.example.json, intake-<engine>.example.properties
  sql/<engine>/                accounts.sql (PostgreSQL은 pg_hba.conf.txt 포함)
  docs/                        이 안내서, 설정 참조, 핵심 약속 종합, DBA 점검 목록 4종
  LICENSE.txt, MANIFEST.json, THIRD-PARTY.txt, ORACLE-JDBC-LICENSE.txt, licenses/
```
- `MANIFEST.json`은 커밋, 빌드 도구 버전, 모든 파일의 SHA-256을 기록한다. `THIRD-PARTY.txt`는 각 제3자 구성 요소에 대해 라이선스, 저작권 줄, 원본 코드 위치 및 `licenses/`의 전문을 제공하며, `licenses/`는 라이선스 전문과 구성 요소가 담고 있는 고지 파일을 보관한다. 또한 MySQL Connector/J가 포함되지 않았음과 4개의 Oracle JDBC jar가 Oracle Free Distribution, Hosting, and Use Terms and Conditions(FUTC)에 따라 수정 없이 재배포되고 약관 사본은 `ORACLE-JDBC-LICENSE.txt`이며 이들에 비용을 청구하지 않음을 명시한다. [관측]
- 키트 최상위의 `LICENSE.txt`는 Verdandi 자체의 파일럿 이용 허락 조건(초안, `pilot/LICENSE-PILOT.txt`에서 유래함)이다. 기간 동안 지정된 현장에서 합의된 파일럿을 평가하고 실행하기 위한 용도로만 사용해야 하며, 재배포 및 역공학이 금지되고 실행 파일과 jar 파일의 원본 코드는 제공되지 않는다. 키트를 현장에 전달하기 전에 소유자는 별도의 사본에 공란(허락자, 이용자, 현장, 기간, 키트 버전, 책임 한도, 관할 법원)을 작성하여 양 당사자가 서명하거나 서면으로 합의한다. 키트 내 `LICENSE.txt`는 공란 서식으로 유지되므로 `MANIFEST.json`에 기록된 SHA-256과 계속 일치한다. [결정]

## 3. 사전 준비
- 호스트: amd64 환경의 Windows, Windows PowerShell 5.1, Java 21 이상이어야 한다(설정에 java.exe의 전체 경로를 지정한다). [관측]
- 싱크: 호스트에서 접근 가능한 비어 있는 PostgreSQL 데이터베이스이며, 첫 시작 시 수집기가 테이블을 생성한다. [관측]
- 원천 DBA: `docs/`의 엔진별 점검표(`SOURCE-DBA-CHECKLIST-PG.md`, `-MYSQL.md`, `-MSSQL.md`, `-ORACLE.md`)를 따르고, 모든 `__PASSWORD_*__` 자리표시자와 실험실 이름(`verdandimes`, `lot`, `inspection`, `defect`, `mes_audit`)을 현장의 것으로 교체한 뒤 `sql/<engine>/accounts.sql`을 실행한다. 이 SQL은 실험실 실행에 사용된 문장이자 `experiments/vslice/mes_env*.py`의 실험실 정의로부터 생성된 것이다. [관측]
- PostgreSQL의 경우 원천 DBA는 `sql/postgresql/pg_hba.conf.txt`의 내용을 기존 규칙들 앞에 추가하고 퍼블리케이션을 생성한다(점검표 6절). [관측]
- MySQL 원천의 경우 현장이 MySQL Connector/J를 직접 확보하여 키트의 `collector\drivers` 폴더에 넣으며, 키트에는 이를 포함하지 않는다(대장 `I-34`, 2026-11-17 소유자 결정). 수집기 빌드에 사용된 파일은 `mysql-connector-j-26.10.0.jar`(Maven 좌표 `com.mysql:mysql-connector-j:26.10.0`)이고, `collector\site-drivers.json`에 해당 파일명 및 SHA-256과 함께 명시되어 있으며 Maven Central이 이 좌표로 제공한다. [결정]
- 제어기는 `pilot.json`의 `controller.listen`(루프백 IP 주소와 포트, 기본값 `127.0.0.1:58102`)에서 대기하며 그 외의 호스트는 거부된다. 동일 호스트의 두 번째 키트는 자체 `controller.listen`, `state_dir`, `slot`이 필요하다. `check`는 해당 포트를 이 키트에 기록된 제어기가 아닌 다른 프로그램이 점유 중일 때 시작을 거부한다. 리허설 4에서 `58102`의 PostgreSQL 키트와 `58202`의 MySQL 키트가 단일 호스트에서 동시에 실행되었다. [관측]

## 4. 설치와 설정
- zip 파일의 압축을 임의의 폴더에 푼다. 공백이 포함된 경로에서도 동작한다. [관측]
- `config\pilot.example.json`과 `config\secrets.example.json`을 키트 폴더 외부에 복사하여 편집하며, `state_dir`, `secrets_file`, `java`는 절대 경로다. 비밀 파일은 운영자 계정만 읽을 수 있도록 유지해야 한다. 현재 사용자, SYSTEM, Administrators 외의 다른 계정이 읽을 수 있는 경우 `check`는 해당 계정 이름을 표시한 `WARN` 행을 출력하고 `icacls` 예시를 보여준다. [결정]
- 수집기 기본 설정(`collector_config`, 기본값 `config/intake-postgresql.example.properties`)은 pilot.json의 `tables`와 동일한 테이블 목록을 나열해야 하며 불일치 시 `check`가 거부한다. 해당 파일에서 역슬래시는 이스케이프 문자이므로 경로에는 슬래시를 사용하며 `ssl_truststore`는 절대 경로여야 한다. [관측]
- 모든 키, 기본값, 단위는 `docs/PILOT-KIT-SETTINGS.md`에 있다.

## 5. 실행 명령
```powershell
.\verdandi.ps1 check   -Config D:\pilot\pilot.json
.\verdandi.ps1 approve -Config D:\pilot\pilot.json
.\verdandi.ps1 start   -Config D:\pilot\pilot.json
.\verdandi.ps1 status  -Config D:\pilot\pilot.json
.\verdandi.ps1 stop    -Config D:\pilot\pilot.json
```
- `check`: 키트 파일(`LICENSE.txt` 포함), Java 버전(21 이상), 미사용 포트, 수집기 설정의 테이블 및 절대 경로를 확인하고, MySQL 설정의 경우 `collector\drivers`의 드라이버를 확인한다. `mysql-connector-j-*.jar`가 없거나(`collector\drivers`와 `collector\lib` 합산) 둘 이상이면 `FAIL`로 중단되며, SHA-256이 `collector\site-drivers.json`과 다른 파일은 `WARN` 행을 출력하고 계속 진행한다. 원천에 대한 연결은 열지 않는다. [관측]
- `approve`: 실행 스크립트에서 `approve_dsn`으로 `verdandi-fanout schema-approve`를 실행하여 승인 대상 테이블과 컬럼을 상태 폴더의 `catalog.sqlite`에 기록하며, 승인은 운영자의 명시적 결정이다. 원천의 스키마 변경 후 이를 다시 실행하면 감독 중인 수집기가 새 승인 버전을 적용한다. 별도의 추가 계정이나 권한 없이 수집 계정을 승인 계정으로 확정하였으며, 관리자 계정을 사용한 리허설 4의 승인 결과와 비교했을 때 승인 테이블 메타데이터는 PostgreSQL과 MySQL 모두 같았고 PostgreSQL은 지문까지 같았으며, MySQL은 `unapproved_readable`이 4에서 1로 줄어 지문이 달랐다(의도된 범위 축소) [결정] [관측]. 다만 Oracle 원천 환경의 수집 계정 승인은 아직 별도로 비교되지 않았다 [근거 필요].
- `start`: `check`를 실행한 후 제어기(`controller_ready` 대기), `verdandi-fanout collector-supervise` 감독 하의 수집기(`capture_started` 대기; 첫 시작 시 원천 읽기 예산 속도로 테이블을 읽는 초기 동기화가 포함됨), 대사기를 순서대로 시작한다. 프로세스 ID들은 상태 폴더의 `run\pids.json`에 기록한다. [관측]
- 구성요소를 구동한 후 `start`가 실패하면(예를 들어 수집기가 종료되거나 `collector.start_wait_s` 이내에 `capture_started`를 보고하지 않는 경우), 실행 스크립트는 `1`로 종료하기 전에 이번 `start`가 구동한 구성요소들을 중지한다. 이때 수집기가 더 일찍 종료되었더라도 메시지에는 대기 시간이 여전히 언급된다. [관측]
- `status`: 기록된 각 프로세스의 실행 여부, 제어기의 `/status`(`mode`, `capture`), 수집기 및 대사기의 마지막 이벤트를 표시한다. [관측]
- `stop`: 시작 시각이 일치하는 기록된 프로세스 ID에 대해서만 대사기, 수집기(감독 프로세스와 그 JVM), 제어기 순으로 강제 종료(`taskkill /T /F`)하며, 각각이 종료될 때까지 최대 `15`초 동안 대기한다. 이후에도 계속 실행 중인 프로세스는 `run\pids.json`에 남고 `stop`은 `1`로 종료된다. `stop`과 `status`는 `state_dir`만 읽으므로 비밀 파일 없이도 동작한다. 실험실 하네스 또한 강제 종료로 구성요소들을 중지하며, 재시작 시 상태 폴더에서 재개한다. [관측]
- 연결 문자열은 구성요소의 명령줄이나 환경 변수에 절대 전달되지 않는다. `start` 시점에 실행 스크립트는 상태 폴더 하위의 `state_dir\secrets`를 새로 생성하고, 현재 사용자를 제외한 모든 계정의 접근을 차단한 뒤(`icacls /inheritance:r /grant:r`) 내용을 기록하기 전에 결과를 확인하며, 연결 문자열당 파일 하나씩(`sink.dsn`, `monitor.dsn`, `reconcile.dsn`, `capture-<n>.dsn`) 작성하여 `@<file>` 참조로 전달한다. `approve`는 `state_dir\secrets-approve`에서 동일하게 처리하고 `schema-approve`가 종료되면 이를 삭제한다. `stop`은 모든 구성요소가 정지한 후 `state_dir\secrets`를 제거하며, 하나라도 계속 실행 중이면 감독 프로세스가 수집기를 재시작할 때 해당 파일들을 다시 읽으므로 폴더가 유지된다. [관측]
- 리허설 4에서 두 키트가 모두 실행 중일 때 8개 구성요소 프로세스의 명령줄(`Win32_Process.CommandLine`)에는 두 비밀 파일의 비밀번호가 전혀 포함되지 않았고 14개의 `@` 참조가 포함되었으며, `approve` 후 및 `stop` 후에 해당 폴더들이 사라졌다. [관측]
- 단일 상태 폴더에 대한 `approve`, `start`, `stop`은 한 번에 하나씩만 실행되며(잠금 파일 `run\launcher.lock`), 명령줄에 상태 폴더 내부 경로가 포함되어 있으나 `run\pids.json`에는 없는 키트 프로세스가 있으면 `start`가 거부되고, `stop`은 `state_dir\secrets`를 제거하기 전에 이를 정지시킨다(리허설 5). [관측]
- 재시작은 `stop` 후 `start`이며, 상태(`catalog.sqlite`, `dbz-state`, `control`)는 상태 폴더에 유지된다. 이전 시작의 로그는 `logs\<time>`으로 이동하며 가장 최신의 `log_keep` 세트가 유지된다. 실행 중에는 로그가 순환되지 않는다. [관측]
- 실행 스크립트는 콘솔에서 실행한다. 구성요소들은 실행 스크립트의 표준 핸들을 상속받으므로 출력을 파이프로 읽으면 구성요소가 정지할 때까지 대기하게 되니 대신 파일로 저장한다. [관측]
- 호스트 지표 공급기가 없으면 제어기의 연산 허용이 `PAUSED`(`METRICS_STALE`) 상태로 유지되므로 `status`에 `mode=PAUSED`로 표시된다. `capture`, `snapshot`, `reconcile` 허가는 이에 의존하지 않으며 리허설에서 동작했다. 오프라인 연산 작업에는 지표 공급기가 필요하나 키트에는 없다. [관측]

## 6. 원천 상태 확인
- PostgreSQL에서 운영자 또는 원천 DBA는 리허설에 사용된 다음 SQL로 Verdandi 객체와 세션을 확인한다. [관측]
```sql
SELECT 'slot', slot_name, active::text, coalesce(wal_status, '') FROM pg_replication_slots WHERE slot_name LIKE 'verdandi%'
UNION ALL SELECT 'session', usename, application_name, state FROM pg_stat_activity WHERE usename LIKE 'verdandi_%'
UNION ALL SELECT 'publication', pubname, '', '' FROM pg_publication;
```
- 실행 중 리허설에서는 1개의 슬롯(활성), 감시 세션 1개, 수집 세션 2개, 대사기 세션 1개가 나타났으며, 정지 후에는 비활성 슬롯만 남았다. [관측]
- MySQL, SQL Server, Oracle의 경우 각 엔진이 유지하는 항목이 점검표에 나열되어 있다. [관측]

## 7. 수집 해제
- 먼저 `stop`을 실행한다. 키트는 스스로 계정, 슬롯, 퍼블리케이션을 삭제하지 않는다. [결정]
- 원천 DBA는 엔진별 점검표의 해제 절(PostgreSQL 9절, MySQL 8절, SQL Server 7절, Oracle 7절)을 따른다. PostgreSQL에서 사용되지 않는 복제 슬롯은 `max_slot_wal_keep_size`까지 WAL을 유지하므로 삭제해야 한다. 다른 애플리케이션이 사용하는 퍼블리케이션과 같은 공유 객체는 유지한다. [관측]
- 운영자는 원천 측 정리가 완료된 후 상태 폴더를 삭제한다. 더 일찍 삭제하면 다음 시작 시 초기 동기화가 다시 실행된다. [추론]

## 8. 현장 적용 전 남은 과제
- 키트가 실행되는 동안 연결 문자열은 상태 폴더인 `state_dir\secrets` 파일들에 평문으로 존재하며, 해당 폴더는 다른 계정에 대해 차단되어 있으나 호스트 관리자가 소유권을 가져갈 수 있다 [추론]. Windows에서 구성요소의 환경이나 명령줄을 다른 로컬 계정이 읽을 수 있는지는 살펴보지 않았으며, 키트는 더 이상 그에 의존하지 않는다. [관측]
- 코드에서 제어기 포트가 더 이상 고정되지 않으며, `controller.listen`이 단일 포트를 설정한다(3절). 제어기는 키트에서 사용하지 않는 실험실의 이전 combo 모드에서만 자신의 모드를 `127.0.0.1:58100`으로 전송한다. [관측]
- 호스트 지표 공급기가 없으므로 연산 허용이 일시 중지(`PAUSED`) 상태로 유지된다(5절). [관측]
- Windows 서비스, 자동 재시작, 부팅 시 시작이 없으며 운용은 유인으로 이루어진다. [관측]
- 키트의 `LICENSE.txt`는 변호사의 점검을 거치지 않은 초안이다. 제3자 고지는 생성되어 있으나(`docs/PILOT-KIT-THIRD-PARTY-20261117.md` 13절 및 14절), `zstd-jni` 네이티브 라이브러리로 컴파일된 Zstandard 라이브러리의 저작권 고지는 포함되지 않았으며, 이러한 고지가 각 라이선스를 충족하는지는 법률 자문이 필요하다(6.5, 미결). MySQL Connector/J는 현장에서 제공하며(3절), Oracle JDBC jar들은 `ORACLE-JDBC-LICENSE.txt`와 함께 보관된다. 해당 문서는 구성 요소 목록, 주의가 필요한 구성 요소, 소유자의 선택지, 10절부터 14절까지의 결정을 담고 있다. [관측]
- 설정의 기본값은 실험실 하네스 값(원천 읽기 예산 `20000` rows/s, 대사기 청크 `5000`개 행 및 일시 정지 `200` ms, `768` MiB 작업 내 수집기 JVM `-Xmx256m`)이며 현장에 맞게 조정되지 않았다. [관측]

## 9. 근거
- `docs/PILOT-KIT-REHEARSAL-20261117.md` 및 해당 근거 폴더 `experiments/vslice/evidence/pilot-kit-20261117/`이다. [관측]
- 엔진별 7대 약속에 대한 `docs/CORE-CLAIMS-MATRIX-20261117.md`이다. [관측]
- `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 10절과 해당 근거 폴더인 `experiments/vslice/evidence/pilot-kit-mysql-driver-20261117/`에 관련 내용이 정리되어 있다(리허설 10, 현장이 공급한 MySQL Connector/J). [관측]
- `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 11절과 그 근거 폴더 `experiments/vslice/evidence/pilot-kit-oracle-jdbc-20261118/`(Oracle JDBC 약관 사본)이다. [관측]
- `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 12절 및 그 근거 폴더인 `experiments/vslice/evidence/pilot-kit-own-license-20261118/`는 Verdandi 자체 파일럿 이용 허락 조건을 다룬다. [관측]
- `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 13절 및 해당 근거 폴더 `experiments/vslice/evidence/pilot-kit-notices-20261118/`(제3자 고지, 리허설 11)이다. [관측]

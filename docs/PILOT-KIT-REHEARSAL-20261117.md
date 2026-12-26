# 파일럿 리허설 키트 리허설 기록 (2026-11-17)

## 0. 문서 정보

- 날짜는 `2026-11-17`이고, 키트는 커밋 `474dbb1`(`tools/package.ps1`, `dirty: false`)에서 빌드되었으며, 파일명은 `verdandi-0.1.0-pilot.474dbb1-windows-amd64.zip`, SHA-256은 `0052d706c701fa8b8324eeaf1b7be35225abdd6810fec54333dceebb1280566e`, 파일 수는 `195`개이고, 증거 폴더는 `experiments/vslice/evidence/pilot-kit-20261117/`이며, 안내서는 `docs/PILOT-KIT-GUIDE.md`, 설정은 `docs/PILOT-KIT-SETTINGS.md`이다. [관측]

## 1. 요약

- zip 파일은 경로에 공백이 포함된 새 폴더(`<rehearsal>`)에 압축 해제되었으며, 실행 스크립트는 키트 폴더가 아닌 `C:\`에서 `scripts/step.ps1`을 통해 실험실 PostgreSQL 16 원천 및 실험실 MySQL `8.4.11` 원천과 실험실 PostgreSQL 싱크를 상대로 각각 새 싱크 데이터베이스와 함께 실행되었다. [관측]
- 두 엔진 모두에서 `check`, `approve`, `start`, 원천에서의 변경, `stop`, 정지 중 삭제, 다시 `start`, 대사기 실행이 모두 종료 코드 0으로 완료되었으며, 싱크에는 삽입과 갱신 및 재기동 후 삭제가 반영되었고, 재기동 시 초기 동기화가 반복되지 않았으며 대사기 불일치는 없었다. [관측]
- 이는 키트가 빌드 호스트에서 실험실 데이터베이스를 상대로 동작함을 보여주며, 다른 머신에 대한 설치, 현장 호환성, 성능, 또는 일곱 가지 핵심 약속을 다시 보여주는 것은 아니다. [결정]

## 2. 절차

- 실행 동안 측정 잠금 `D:/vs/measure.lock`이 유지되었고 이후 해제되었다. [관측]
- Java `25.0.2`(호스트의 유일한 JDK이며 키트는 21 이상을 요구함)가 사용되었다. [관측]
- 각 엔진(`runs/pg`, `runs/mysql`)에 대해 동일한 절차가 적용되었으며, check, approve, start, status, `lot`에 1개 행 삽입 및 갱신, 싱크 테이블 `state_rows` 읽기, 원천 상태 나열, stop, `15` s 후 원천 상태 다시 나열, 해당 행 삭제, start, 싱크 읽기, 대사기 `reconcile_pass` 대기, stop 순으로 진행되었다. [관측]
- 리허설에는 새 이름이 사용되었으며, 이는 복제 슬롯 `verdandi_pilot`(PostgreSQL), `verdandi_pilot_mysql`(MySQL), 싱크 데이터베이스 `verdandipilot2` 및 `verdandipilot2_mysql`이고, 실험실 계정 `verdandi_capture`, `verdandi_monitor`, `verdandi_reconcile`은 이미 존재했다. [관측]

## 3. 결과

| 항목 | PostgreSQL | MySQL |
|---|---|---|
| `start` (첫 기동, 초기 동기화 포함) | `167.8` s | `97.6` s |
| 초기 동기화 행 수 | `1,837,879` | `1,091,141` |
| 허가부터 재동기화 커밋까지 | `152.4` s | `82.3` s |
| 재기동 `start` | `6.6` s | `7.3` s |
| 재기동 후 수집기 이벤트에 `resync` | 없음 | 없음 |
| 정지 중 삭제가 재기동 후 싱크에 | `deleted = t` | `deleted = t` |
| 대사기 `reconcile_pass` / `reconcile_diverged` | `1` / `0` | `1` / `0` |
| 실행 중 원천 세션 | 감시 `1`, 수집 `2`, 대사 `1`, 슬롯 활성 | 수집 `3` (`Binlog Dump GTID` `1` 포함), 대사 `1`, 감시 `1` |
| 정지 `15` s 후 | 비활성 슬롯만, 세션 없음 | 세션 없음 |
| 정지 후 Verdandi·java 프로세스 | `0` | `0` |

- 원천 읽기 예산은 `20000` rows/s였으며 스냅샷 진행 이벤트는 해당 비율 근처를 유지했고, 허가부터 재동기화 커밋까지의 시간은 행 수를 예산으로 나눈 값보다 길었으나 원인은 조사되지 않았다. [관측]
- 첫 번째 스냅샷 허가 요청은 `CONTROLLER_STARTING`으로 거부된 후 대기 끝에 승인되었으며, 해당 승인에는 `governor_mode` `PAUSED`가 수반되어 계산 수용이 일시 정지된 동안에도 원천 허가가 동작했다. [관측]
- 제어기의 `/status`는 전 과정에서 `mode=PAUSED` 및 `capture="NORMAL"`을 나타냈다. [관측]

## 4. 개발 중 발견하여 고친 점

- 커밋되지 않은 트리 빌드로 진행한 첫 리허설에서 실행 스크립트 결함 3건이 발견되어 커밋 `474dbb1` 이전에 수정되었다. `java -version`이 표준 오류로 출력되어 `$ErrorActionPreference = 'Stop'`에서 `check`가 중단되던 문제, PowerShell 5.1의 `ConvertFrom-Json`이 `pids.json`의 배열을 단일 객체로 전달하여 `status`가 실패하던 문제, 그리고 구성요소가 실행 스크립트의 표준 핸들을 상속하여 파이프로 출력을 읽는 호출자가 구성요소가 정지할 때까지 대기하던 문제(안내서에서는 파일로 저장하도록 안내하며 `scripts/step.ps1`이 이를 수행함)가 해결되었다. [관측]
- `tools/package.ps1`은 처음에 `[`, `]`(PowerShell 와일드카드 문자)가 포함된 저장소 경로에서 실패했으나, 현재는 리터럴 경로를 사용한다. [관측]

## 5. 남은 점

- 처음 리허설에서 SQL Server 및 Oracle은 키트를 통해 실행되지 않았으며, 해당 계정 SQL과 설정 템플릿은 존재하지만 실행되지 않았다(Oracle 계정 SQL은 이후 6절에서 실행함). [관측]
- 실험실 계정이 다른 하네스들에 의해 공유되므로 수집 해제는 실행되지 않았고, 이후 리허설 복제 슬롯 `verdandi_pilot`과 두 싱크 데이터베이스만 제거되었다. [관측]
- 커밋 보안 검토에서 명령줄의 연결 문자열(이미 안내서 8장에 기술됨), PostgreSQL의 `GRANT pg_read_all_stats TO verdandi_capture`, 그리고 SQL Server Agent 상태 인증서가 `ADD SIGNATURE` 이후에도 개인 키를 유지하는 점이 지적되었으며, 마지막 두 항목은 `experiments/vslice/mes_env.py` 및 `mes_env_mssql.py`의 실험실 확인 정의이므로 범위를 좁히는 작업은 별도의 실험실 실행이 필요하여 후속 과제로 남긴다. [결정]

## 6. 1차 검토 후 재확인

- 1차 외부 검토 후 실행 스크립트, SQL 내보내기, 패키지 스크립트가 변경되었으며(커밋 `1a260f8`), 해당 커밋의 키트(`verdandi-0.1.0-pilot.1a260f8-windows-amd64.zip`, SHA-256 `06ac71f7a8c0283a83fcfaaa40fdad6efe7e24fbea97bc0e308d0a37ad26952c`, `197`개 파일)를 PostgreSQL에서만(`runs/r3-pg`, `runs/r3-pgfail`, `observations/r3-console.txt`) 다시 리허설했다. [관측]
- 시작 실패: 존재하지 않는 싱크 데이터베이스에서 수집기는 `collector_job_exit` `exit 1` 후 종료되었고, `start`는 자신이 구동한 제어기를 중지한 뒤 `3.4`초 만에 `1`로 종료되었으며, Verdandi나 java 프로세스 및 `pids.json`은 남지 않았고 해당 설정의 복제 슬롯도 생성되지 않았다. [관측]
- 정상 시작에는 `167.8`초가 걸렸으며, 비밀 파일 이름을 변경했을 때 `check`는 거부(`secrets_file not found`)된 반면 `status`와 `stop`은 동작했고 프로세스는 남지 않았다. [관측]
- 키트가 실행 중일 때 동일한 설정의 `check`는 포트가 이 키트의 제어기에 의해 점유된 것으로 보고했고, 다른 설정의 `check`는 `port 58102 is in use`와 함께 시작을 거부했다. [관측]
- `CDB$ROOT` 수정 후 생성된 Oracle 계정 SQL을 실험실 픽스처로 설정된 플레이스홀더와 함께 실험실 Oracle에서 `sqlplus / as sysdba`로 실행했을 때 `ORA-`나 `SP2-` 행 없이 실행되었으며(`observations/oracle-accounts-run.txt`), 그 후 수집 계정은 네 개의 시스템 권한과 `SELECT_CATALOG_ROLE` 및 루트(`13`)와 PDB(`21`)에서의 객체 권한을 가졌다. [관측]

## 7. 리허설 4: 연결 문자열 파일과 한 호스트의 두 키트
- 커밋 `cf48670`은 실행 스크립트와 프로그램들을 변경하였고(대장 I-30, I-31), 해당 키트 `verdandi-0.1.0-pilot.cf48670-windows-amd64.zip`(SHA-256 `a73114c35d179a8de3934d55ecebabb149f502c0fdf604097c0c0b046fab7015`, `197`개 파일)을 신규 폴더 `<rehearsal4>`에 풀고 `scripts/step.ps1` 및 드라이버 `scripts/r4.ps1`을 통해 실행하였으며 증거 폴더는 `experiments/vslice/evidence/pilot-blockers-20261117/`이다. [관측]
- 단일 호스트에서 두 키트가 동시에 실행되었으며, PostgreSQL(실험실 PostgreSQL 16 원천, 기본 `127.0.0.1:58102`의 제어기, 복제 슬롯 `verdandi_pilot`, 신규 싱크 데이터베이스 `verdandipilot4`)과 MySQL(실험실 MySQL `8.4.11` 원천, `controller.listen` `127.0.0.1:58202`, 복제 슬롯 `verdandi_pilot_mysql`, 싱크 데이터베이스 `verdandipilot4_mysql`)로 구성되었고, 각 제어기는 `controller_ready`에서 자체 주소를 보고하였다. [관측]
- 각 키트의 첫 번째 `check`는 `NT AUTHORITY\Authenticated Users`와 `BUILTIN\Users`를 지목하며 `WARN`을 출력하였고(비밀 파일들이 폴더 권한을 상속받았음), `icacls`로 운영자 계정만 남긴 후 `check`는 해당 파일이 현재 사용자, SYSTEM, Administrators에 의해서만 읽기 가능하다고 보고하였다. [관측]
- 파일 참조로 연결 문자열이 전달된 상태에서 `approve`는 `3.4`초(PostgreSQL) 및 `0.6`초(MySQL)가 소요되었으며 그 후 `secrets-approve`는 존재하지 않았다. 초기 동기화를 포함하여 `start`는 `193.8`초 및 `128.8`초가 소요되었고, 이후 상태 폴더 `state_dir\secrets`는 운영자 계정만 ACL에 `(OI)(CI)(F)`로 포함된 5개 파일(PostgreSQL)을 보관하였다. [관측]
- 두 키트가 실행 중일 때 8개 구성요소 프로세스의 명령줄(`Win32_Process.CommandLine`)에는 비밀번호가 `0`회 나타났고 `@` 참조가 `14`회 포함되었으며, PostgreSQL 재시작 후에는 4개 프로세스에서 각각 `0`회 및 `8`회 나타났다. 두 비밀 파일의 모든 실험실 연결 문자열은 단일 공유 픽스처 비밀번호를 사용하므로 하나의 문자열만 확인하였다. 구성요소 환경 변수는 읽지 않았다. [관측]
- `controller.listen` `127.0.0.1:58202` 및 자체 상태 폴더 `state_dir`를 가진 세 번째 구성은 `port 58202 is in use by PID 12384`(MySQL 키트의 제어기)라는 내용과 함께 `check`에 의해 거부되었다. [관측]
- 양쪽 대사기는 `0`건의 `reconcile_diverged`와 함께 모두 `reconcile_pass`에 도달하였다(PostgreSQL은 `5000`행 단위 읽기로 `717.7`초 대기 후, MySQL은 `3`회). [관측]
- `stop`은 `1.3`초 및 `1.2`초가 소요되었고 상태 폴더 `state_dir\secrets`를 제거하였으며, 이후 PostgreSQL `start`는 신규 `resync` 이벤트 없이 `8.8`초가 소요되어 해당 폴더를 다시 생성하였고 다음 `stop`에서 이를 제거하여 Verdandi 또는 java 프로세스는 남지 않았다. [관측]
- 그 후 실험실 복제 슬롯 `verdandi_pilot`과 두 싱크 데이터베이스를 삭제하였다. [관측]

## 8. 1차 검토 후 재확인 (리허설 5)
- PR #88(커밋 `a99abb9`)에 대한 1차 외부 검토 및 자동 보안 검토(커밋 `80e1df5`) 이후, 키트 `verdandi-0.1.0-pilot.80e1df5-windows-amd64.zip`(SHA-256 `81e852110216a65af78447ab7e4139be0d207fc9296ad431735d6b3f16a21f52`, `197`개 파일)는 구동기 `scripts/r5.ps1`(`runs/r5-pg`, `runs/r5-pgx`, `runs/r5-badaddr`, `observations/r5-steps.txt`)과 함께 `<rehearsal5>`에서 PostgreSQL만을 대상으로 리허설되었다. [관측]
- `controller.listen`이 `127.999.0.1:58202`로 지정된 구성은 `check`에 의해 거부되었다(루프백 주소가 아님). [관측]
- 백그라운드에서 `start`가 실행되는 동안, 두 번째 구성 폴더에서 동일한 상태 폴더에 대해 수행된 `stop` 및 `approve`는 `another approve, start or stop is running`과 함께 각각 `0.6`초 및 `0.5`초 만에 거부되었고, `start` 자체는 `162.8`초 후 `0`으로 종료되었다. [관측]
- 키트가 실행 중인 상태에서 기록 전에 비정상 종료된 실행 스크립트를 모사하기 위해 `run\pids.json`을 삭제했다. 새로운 `start`는 미기록 프로세스 확인 단계에 도달하기 전에 포트 확인(`port 58102 is in use by PID 10412`, 기록되지 않은 제어기)에 의해 거부되었다. 이후 `stop`은 4개의 미기록 프로세스(`verdandi-fanout.exe` 2개, `java.exe`, `verdandi-cdc.exe`)를 보고하고 `1.7`초 만에 종료 코드 `0`으로 정지시켰으며, 그 후 키트 프로세스는 남아있지 않았고 `state_dir\secrets`는 존재하지 않았다. [관측]
- 수집기 연결 문자열(DSN) 해석 오류: 잘못된 형식의 연결 문자열(잘못된 URI, 잘못된 퍼센트 이스케이프, 데이터베이스 누락, 사용자 정보 누락)에서 오류는 예외 유형 또는 수집기 자체 메시지만 언급했고 암호는 포함하지 않았다(`observations/java-dsn-errors.txt`, `scripts/java/SecretsCheck.java`). [관측]
- 이후 실험실 복제 슬롯 `verdandi_pilot`과 싱크 데이터베이스 `verdandipilot5`가 삭제되었다. [관측]

## 9. 2차 검토 후 재확인 (리허설 6)
- PR #88의 2차 외부 검토에서 동일한 PowerShell 세션 내 두 번째 실행 스크립트 명령 실행 시 상태 폴더 잠금이 유지되는 현상(커밋 `80e1df5`의 키트로 재현: 두 번째 `stop`이 `another approve, start or stop is running`과 함께 거부됨) 및 `..`을 포함하여 표기된 `state_dir`이 기록되지 않은 프로세스 탐색과 일치하지 않는 문제를 발견했고, 커밋 `8da9f72`는 각 명령 종료 시 잠금을 해제하며 설정을 읽을 때 `state_dir`을 전체 경로로 변환한다. [관측]
- `<rehearsal6>`에서 구동기 `scripts/r6.ps1`(`runs/r6-pg`, `observations/r6-steps.txt`)과 함께 PostgreSQL에서 키트 `verdandi-0.1.0-pilot.8da9f72-windows-amd64.zip`(SHA-256 `0bc933faca9bc5a5e0ba7bca3c74552137e842ea7a6fe363a76212a722edd4fb`, `197`개 파일)을 대상으로 진행했으며, `state_dir`은 `<rehearsal6>/x/../pg/state`로 표기했다. [관측]
- `start`에 `164.2`초가 소요되었으며, 4개의 구성요소 명령줄은 `<rehearsal6>\pg\state`를 명시했고 `x\..` 표기는 전혀 없었다. [관측]
- `run\pids.json`을 삭제한 후 `stop`은 기록되지 않은 4개의 프로세스를 `1.8`초 만에 중지시켰으며, 키트 프로세스와 `state_dir\secrets`는 남아 있지 않았다. [관측]
- 동일한 PowerShell 세션에서 실행된 두 번의 `stop` 명령 모두 `FAIL` 줄을 출력하지 않았다. [관측]
- 그 후 실험실 복제 슬롯 `verdandi_pilot`과 싱크 데이터베이스 `verdandipilot6`을 삭제했다. [관측]

## 10. SQL Server·Oracle 키트 (리허설 7)
- 리허설 7은 `schema-approve`에 SQL Server 분기가 추가된 후(대장 I-38) SQL Server와 Oracle에서 커밋 `dc71c4f`의 키트를 가동하였으며, 전체 기록은 `docs/SQLSERVER-SCHEMA-APPROVE-20261117.md`에 있다. [관측]
- SQL Server에서는 수집 계정으로 `approve`를 수행하고 `113.5`초 만에 `start`를 마쳤으며 `reconcile_pass`가 `11`회 발생했고 스냅샷 없이 `8.5`초 만에 재기동된 반면, Oracle에서는 `approve` 및 `start`에 성공했으나 대사기가 약 `1400`초 동안 첫 순회를 마치지 못했다(대장 I-39). [관측]
- `capture_started` 이전에 정지하는 수집기에 대한 실행 스크립트 메시지는 커밋 `0252943`에서 수정되었다. [관측]

## 11. 수집 계정 최소 권한 (리허설 8)
- 커밋 `d248a89`의 변경과 리허설 8의 상세 내역은 `docs/PILOT-LEAST-PRIVILEGE-20261117.md` 및 근거 폴더 `experiments/vslice/evidence/pilot-least-privilege-20261117/`에 수록하였다. [관측]
- 리허설 8 실행 결과 PostgreSQL은 `check` `1.2`초, `approve` `2.2`초(지문 `49c00896…`), `start` `269.7`초 소요 후 `walsender_reply_source`(`via=function`) 이벤트 수신 및 `1140.6`초 시점의 첫 `reconcile_pass`, `stop` `2.5`초를 기록하였고, SQL Server는 `check` `1.1`초, `approve` `0.6`초, `start` `109`초 소요 후 `agent_status`(`running=1`) 이벤트 수신 및 `393.3`초 시점의 첫 발생을 포함한 총 `3`회의 `reconcile_pass`, `stop` `2.2`초를 기록하여 두 엔진 모두 정상 완료를 확인하였다. [관측]
- 대장 I-35 분석에 근거하여 PostgreSQL, MySQL, SQL Server 환경 전반에서 별도의 승인 전용 계정을 신설하지 않고 수집 계정을 승인 계정으로 일원화하여 운용하기로 결정하였다. [결정]

## 12. 유휴 Oracle 대사기 (리허설 9)
- 유휴 Oracle 원천의 대사기 대기 지연 문제 해결과 변경 코드(커밋 `9d30a11`)의 상세 내역은 `docs/ORACLE-IDLE-RECONCILE-20261117.md`와 근거 폴더 `experiments/vslice/evidence/oracle-idle-reconcile-20261117/`에 있다. [관측]
- 키트 리허설 9 검증에서 16개 청크 묶음 읽기와 900 s 대기 한도를 적용하여 두 차례의 순회를 각각 `1865.8` s와 `3750.6` s만에 시간 초과 없이 완료했고 116만 행(`VERDANDIMES.LOT` `136885`, `VERDANDIMES.INSPECTION` `909222`, `VERDANDIMES.DEFECT` `111286`)에 대해 대사기 불일치 0건을 확인했다. [관측]
- 유휴 원천의 1회 순회 소요 시간은 묶음 수와 데이터베이스의 다음 마이닝된 커밋 주기 간 곱에 의해 결정되므로(116만 행 기준 약 31분), 마이닝된 커밋이 전혀 없는 원천에서는 대기가 완료되지 못하며 900 s 한도는 재읽기 전 1회 대기 시간만 제한한다는 한계가 잔존한다. [추론]

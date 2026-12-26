# SQL Server 핵심 약속 확인 묶음 근거 (2026-11-16)

본 폴더는 2026년 11월 16일 이슈 I-05와 관련하여 수행한 SQL Server 핵심 약속 확인 작업의 기초 원시 기록들을 체계적으로 보관하는 근거 묶음 저장소다. 본 확인 작업에 관한 심층 분석 결과는 `docs/CORE-CHECK-MSSQL-20261116.md` 문서에 기술되어 있으며, 데이터베이스 관리자가 이행할 운영 절차는 `docs/SOURCE-DBA-CHECKLIST-MSSQL.md`에, 전체 결과 요약은 `experiments/vslice/results/core-check-mssql.json` 파일에 수록되어 있다.

## 파일

- `runs/mssql-cc-p1/`: 원천 작업 목록(inventory) 부문만을 단독으로 처음 실행한 기록 폴더다. `python experiments/vslice/v2_inventory_withdraw_mssql.py` 명령을 실행하여 수집기가 원천 데이터베이스에 119회에 걸쳐 반복 접속하는 현상과 메타데이터 조회 과정에서 유발되는 테이블 변수 쓰기 동작의 분류를 처음으로 발견하고 기록했다.
- `runs/mssql-conn-probe1/`: `experiments/vslice/probe_mssql_connections.py` 스크립트를 사용하여 40초 동안 원천 데이터베이스 연결 상태를 측정한 1차 연결 탐침 기록 폴더다. 수집기가 스트리밍을 시작하기 전에 표본을 추출하여 세션이 1개만 보였다. 내부에는 결과 파일인 `result.json`, 수집기 출력 로그 `collector.jsonl`, 수집기 오류 파일 `collector.err`, 제어 기록 디렉터리인 `control/`이 포함되어 있다.
- `runs/mssql-conn-probe2/`: 40초 동안 원천 데이터베이스 연결 상태를 측정한 2차 연결 탐침 기록 폴더다. writer를 켠 채 1차와 같이 스트리밍 전에 표본을 추출하였다(세션 1개). 이후 탐침은 새 실행 폴더에서 스트리밍을 기다리도록 바뀌었다. 내부에는 `result.json`, `collector.jsonl`, `collector.err`, `control/` 디렉터리가 보존되어 있다.
- `runs/mssql-conn-probe3/`: 연결을 하나로 유지하는 수정(held connection)을 적용하기 전에 40초 동안 실행한 3차 연결 탐침 기록 폴더다. 수집기 동작 도중 총 8회의 접속 및 접속 종료 쌍이 발생하는 현상을 관측했다. 내부에는 `result.json`, `collector.jsonl`, `collector.err`, `control/` 디렉터리가 포함되어 있다.
- `runs/mssql-conn-probe4/`: 연결을 하나로 유지하는 수정을 반영한 뒤 40초 동안 실행한 4차 연결 탐침 기록 폴더다. 수정 조치 반영 후 추가적인 접속 및 접속 종료 쌍이 0회로 억제되어 정상적으로 연결이 유지됨을 확인했다. 내부에는 `result.json`, `collector.jsonl`, `collector.err`, `control/` 디렉터리가 포함되어 있다.
- `runs/mssql-cc-full1/`: 전체 핵심 약속 확인의 1차 종합 실행 기록 폴더다. 단위(unit), 예산(budget), cut, 복구(recovery), 원천 작업 목록(inventory) 부문을 순차 실행했다. 각 부문 폴더에 `result.json`, `steps.json`, 수집기 로그가 저장되어 있으며, 각 부문의 콘솔 출력인 `<부문>.log`와 종합 보고서 파일인 `core-check.json`, `core-check.md`가 포함되어 있다.
- `runs/mssql-cc-budget2/`: 수집기의 드라이버 속성을 `selectMethod=cursor`로 바꾼 후 예산(budget) 부문만을 단독으로 실행한 기록 폴더다. 커서 방식 적용 후의 예산 대비 10초 원천 최고치와 리스 대기 결과를 보관하고 있다.
- `runs/mssql-cc-full2/`: 2차 전체 실행이자 확인 묶음의 최종 기록 폴더다. 예산(budget)과 원천 작업 목록(inventory) 부문은 2차 전체 실행의 측정치이며, cut과 복구(recovery) 부문은 추가 재실행(`--parts cut,recovery`) 결과를 반영했고, 단위(unit) 부문은 마지막 재실행(`--parts unit`) 결과를 합산하여 구성했다. 본 폴더의 `core-check.json`과 `core-check.md` 보고서는 마지막 단위 부문 재실행 시점에 생성된 것으로서 앞서 실행된 다른 부문들의 결과는 재사용(reused)된 것으로 명시하여 보고한다.
- `runs/mssql-cc-full2-attempt1/`: 2차 전체 실행 과정에서 결함이 발생하여 이후 단계에서 교체된 이전 부문들의 기록과 로그를 보존한 폴더다. 조용한 원천 시스템 환경에서 공백(GAP) 미발생으로 실패한 cut 부문, SQL Server LSN 값 처리에 대해 제어기가 HTTP 400 오류를 반환하여 비정상 종료된 복구(recovery) 부문, 그리고 필터 조건에 `TestPositionCmp`가 추가되기 전에 실행되었던 단위(unit) 부문의 원시 기록과 각 부문별 `.log` 파일들이 포함되어 있다.
- `runs/outs/`: 확인 묶음 수행 과정에서 실행된 각 명령의 콘솔 표준 출력을 모아둔 디렉터리다. 원천 작업 목록 단독 실행 출력인 `mssql-cc-p1.out`, 1차 전체 실행 출력인 `mssql-cc-full1.out`, 커서 변경 후 예산 부문 단독 실행 출력인 `mssql-cc-budget2.out`, 2차 전체 실행 출력인 `mssql-cc-full2.out`, cut 및 recovery 재실행 출력인 `mssql-cc-full2-rerun.out`, 단위 부문 최종 재실행 출력인 `mssql-cc-full2-unit.out`이 포함되어 있다.
- `observations/go-test-all.txt`: 마지막 코드 변경 사항을 반영한 직후 `src` 및 `src/cdc` 패키지 전체를 대상으로 `go test ./...` 명령을 실행한 결과 기록 파일이다. 모든 단위 확인 항목들이 결함 없이 정상(all ok) 통과되었음을 나타낸다.
- `observations/go-test-mssql.txt`: SQL Server 관련 주요 구성 요소를 확인하기 위해 `Freshness|SourcePosition|PositionCmp|MSSQL` 정규식 필터를 적용하여 `go test -v` 명령을 실행한 상세 결과 파일이다. 최신성 유지, 원천 위치 정보 파싱, 위치 비교 항목의 정상 작동을 보여준다.
- `observations/jdbc-declare-strings.txt`: `mssql-jdbc 12.4.2` 드라이버의 `SQLServerDatabaseMetaData.class` 내부에서 `declare`를 포함하는 출력 가능 문자열을 추출한 파일이다. 드라이버 내부의 테이블 변수인 `@mssqljdbc_temp_sp_columns_result`의 존재를 확인하고, Debezium SQL Server 3.7.0.Final 원본 코드 jar(sources)의 Java 파일에는 `declare` 문자열이 없음을 함께 기록했다.
- `scripts/recount.py`: 보존된 full2 데이터에서 `logout_cached`를 `pooled_logouts`로 분리하여 원천 작업 목록과 복구 부문의 원천 로그를 재계산하고, writer 추격 후 확인된 대사기 행 수를 집계하며 `--write-inventory` 실행 시 원천 작업 목록 결과 파일을 갱신하는 스크립트다.
- `observations/recount.json`: `scripts/recount.py`의 산출물로 로그인별 실행문 수, 복구 부문의 40초 집계 단위당 감시 실행문 수(39개), 대사기 처리 행 수(기존 1,146,656행, 재집계 1,150,302행, 최저 소요 시간 57.5초, 통과 소요 시간 144.4초)를 담은 결과 파일이다.
- `scripts/manifest.py`: 근거 묶음 파일들의 체크섬을 기록하고 확인하는 스크립트다. 본 근거 묶음 폴더의 모든 파일과 확인 과정에서 실행되거나 변경된 코드 파일들의 바이트 크기 및 sha256 해시를 산출하여 `MANIFEST.json`에 기록하며, `--verify` 옵션으로 무결성을 점검한다.
- `MANIFEST.json`: 본 근거 묶음 내 모든 파일과 확인 묶음 실행 및 수정 대상 코드 파일들의 크기(bytes) 및 sha256 해시값을 기록한 무결성 명세서 파일이다.

## 실행 순서

1. 원천 작업 목록 단독 1차 실행 (`runs/mssql-cc-p1/`): `v2_inventory_withdraw_mssql.py`를 실행하여 119회의 반복 접속과 테이블 변수 쓰기 동작을 식별했다.
2. 연결 상태 탐침 1단계부터 4단계 실행 (`runs/mssql-conn-probe1/` ~ `runs/mssql-conn-probe4/`): 각 40초간 표본 추출을 진행하여 유지 연결 수정 전 8회의 접속/종료 쌍이 수정 후 0회로 개선됨을 확인했다.
3. 1차 전체 확인 실행 (`runs/mssql-cc-full1/`): 단위, 예산, cut, 복구, 원천 작업 목록 부문 전체를 포괄하여 처음으로 종합 실행했다.
4. 예산 부문 2차 단독 실행 (`runs/mssql-cc-budget2/`): 커서 옵션(`selectMethod=cursor`)을 적용한 환경에서 예산 부문의 예산 대비 최고치를 단독 점검했다.
5. 2차 전체 확인 실행 (`runs/mssql-cc-full2/` 및 `runs/mssql-cc-full2-attempt1/`): 전체 부문을 재실행하였으나 조용한 원천에서의 cut 부문 실패, 복구 부문의 제어기 HTTP 400 반환, 단위 부문의 필터 누락으로 인하여 일부 부문의 교체가 필요했다.
6. cut 및 복구 부문 재실행 (`runs/mssql-cc-full2/`): 결함 원인을 조정한 뒤 `--parts cut,recovery` 옵션으로 두 부문만을 재실행하여 정상 결과를 획득했다.
7. 단위 부문 최종 재실행 (`runs/mssql-cc-full2/`): `TestPositionCmp`를 필터에 추가한 뒤 `--parts unit` 옵션으로 단위 부문을 최종 재실행했다.

모든 측정 작업은 상호 간섭에 따른 오차를 방지하기 위하여 측정 잠금(`D:/vs/measure.lock`)을 잡은 상태에서 한 번에 하나씩 순차적으로 실행했다.

## 처리 규칙

- 본 근거 묶음의 파일들은 저장소 외부의 실행 폴더로부터 텍스트 파일 위주로 복사하여 수집했다.
- 복사 대상 데이터 파일(`.csv`, `.parquet`), Debezium 상태 디렉터리(`dbz-state/`), 그리고 크기가 20MB를 초과하는 대용량 파일은 수집 대상에서 제외했다.
- 실행 기록에 남은 개인 작업 환경의 로컬 경로는 저장소 루트를 `<repo>`, 실행 결과 기본 경로를 `<runs>`, 빌드 완료된 바이너리 디렉터리를 `<bin>`, 사용자 홈 디렉터리를 `<home>`으로 일괄 치환했다.
- 64자리 16진수 값으로 표현되는 제어기의 실행 식별자 경로는 전체 경로가 Windows 경로 길이 한계를 초과하는 현상을 막기 위해 앞자리 16자로 잘라내어 축약했다.
- 외부 노출을 방지하기 위하여 텍스트 복사 처리 도중 비공개 토큰이 감지될 경우 파일 복사 작업을 즉각 중단하도록 강제했다.

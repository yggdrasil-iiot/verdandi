# 이름 변경: Eidos → Verdandi (2026-11-13)

## 1. 결정
- 2026-11-09 소유자는 제품 이름을 Eidos에서 Verdandi로 변경하고 저장소를 LivingLikeKrillin/eidos에서 yggdrasil-iiot 조직으로 이전하기로 결정했다.
- 2026-11-11 소유자는 실행 자원 이름을 포함하여 모든 흔적을 변경하도록 요구했다.
- 이는 docs/DIRECTION-CORE-CLAIMS-20261112.md의 6단계 작업이다. 과거 증거 식별자를 유지하면서 프로젝트를 verdandi로 부르는 것이 완료 기준이다.
- 2026-11-13 소유자는 코드와 함께 실행 자원을 즉시 변경하기로 결정했다.
- 이미 기록된 데이터는 그대로 유지한다.
- 저장소 이름 변경과 이전은 이번 변경 사항이 병합된 뒤 진행한다.

## 2. 바꾼 것
- Go 모듈 및 바이너리:
  - src 모듈을 verdandifanout으로 변경했다.
  - src/cdc 모듈을 verdandicdc로 변경했다.
  - src/loadgen 모듈을 verdandiload로 변경했다.
  - src/pgengine 모듈을 verdandibench로 변경했다.
  - tools/build.ps1 빌드 바이너리를 verdandi-fanout.exe, verdandi-cdc.exe, verdandi-bg.exe로 변경했다.
- 환경 변수:
  - EIDOS_* 접두사를 VERDANDI_*로 변경했다 (예: VERDANDI_SOURCE_BUDGET, VERDANDI_CONTROL_URL, VERDANDI_BREAKER_T_MS).
- Java 패키지 및 아티팩트:
  - src/intake-pg의 패키지를 verdandi.intake, 아티팩트를 verdandi-intake-pg로 변경했다.
  - experiments/cdc/dbz의 패키지를 verdandi.dbz, 아티팩트를 verdandi-dbz로 변경했다.
- OpenLineage facet 파일 및 명칭:
  - VerdandiResultMeaningDatasetFacet, VerdandiSemanticPinsDatasetFacet, VerdandiMetricVerificationDatasetFacet으로 변경했다.
- 하네스 스크립트 및 문서:
  - experiments/vslice, experiments/cdc, experiments/protect, experiments/control, experiments/sec8, tools 하네스 스크립트를 변경했다.
  - README.md 및 날짜 없는 문서(docs/GLOSSARY.md, docs/SOURCE-DBA-CHECKLIST-PG.md, docs/CDC-PG-OPERATIONS-GUIDE.md, docs/specs 내 현재 버전)를 변경했다.
- 하네스가 앞으로 생성할 자원 명칭:
  - 컨테이너: verdandi-cdc-*, verdandi-prot-*
  - 데이터베이스: verdandicdc, verdandimes, verdandisink*
  - 계정: 수집기 계정 verdandi_capture, 모니터 계정 verdandi_monitor, 대사기 계정 verdandi_reconcile
  - 발행: verdandi_pub, verdandi_mes_pub
  - 로컬 픽스처 비밀번호
- 고정 규칙 기반 기계적 변경으로 175개 파일을 수정하고, Java 패키지 폴더와 3개 facet 파일 경로를 이동했다.

## 3. 그대로 둔 것과 이유
- 날짜가 명시된 과거 기록:
  - docs/*-YYYYMMDD*.md, results 폴더의 모든 결과 파일, freeze-*.json 매니페스트를 유지했다.
  - experiments/archive, 보고서, docs/history, docs/original, 이전 사양 버전(docs/specs/*before*)을 유지했다.
  - config/source-provenance.json, config/legacy-paths.json, config/archive-location.json을 유지했다.
  - 이유: 이들은 기록이다. config/source-provenance.json과 freeze 매니페스트에 담긴 sha256 해시와 커밋 ID는 계속 유효해야 한다.
- 변경된 파일 내 보존된 증거 토큰:
  - 아카이브 경로 D:/Eidos-Reference-Archive를 유지했다.
  - Eidos-Causal-20261019, eidos-mp-a-... 같은 과거 실행 식별자를 유지했다.
  - 날짜가 포함된 네트워크 eidos-cdc-20261020을 유지했다.
  - 이유: 과거 실행의 기록 증거를 가리키는 식별자다.
- src/testdata/bifrost-release:
  - 다른 제품의 서명된 릴리스 픽스처다. 승인 ID eidos-seam-approval을 포함한다.
  - 변경 시 서명과 다이제스트가 깨져 fanout 단위 점검이 실패하므로 유지했다.
- Docker 볼륨 및 네트워크:
  - 볼륨(eidos-cdc-primary-data, eidos-cdc-standby-data, eidos-cdc-sink-data)과 네트워크는 제자리에서 이름을 변경할 수 없다.
  - 컨테이너 생성 시점의 환경 변수(POSTGRES_PASSWORD)도 기존 값을 유지하며 첫 기동 시에만 사용된다.
- 과거 실행의 중지된 클러스터:
  - eidos-prot-*, eidos-cdc-mysql, eidos-cdc-mssql, eidos-cdc-oracle 및 복제본은 제거하지 않고 유지했다.
  - 하네스는 향후 7단계에서 verdandi 명칭으로 새 클러스터를 생성한다.

## 4. 실행 자원 변경 절차
- tools/rename_runtime_verdandi.py를 실행하여 기존 데이터를 삭제하지 않고 제자리에서 변경을 수행했다.
- Primary (원천):
  - 데이터베이스: eidoscdc를 verdandicdc로, eidosmes를 verdandimes로 변경했다.
  - 역할: eidos_capture, eidos_monitor, eidos_reconcile을 verdandi_*로 변경했다. SCRAM 비밀값은 유지된다.
  - 발행: eidos_pub, eidos_mes_pub를 verdandi_pub, verdandi_mes_pub로 변경했다.
  - 모든 로그인 역할에 새 픽스처 비밀번호를 적용했다.
- Sink (싱크):
  - eidossink, eidossink_mssql, eidossink_oracle, eidossink_mysql, eidosvs 데이터베이스를 verdandi*로 변경하고 새 비밀번호를 설정했다.
- 컨테이너:
  - docker rename으로 verdandi-cdc-primary, verdandi-cdc-standby, verdandi-cdc-sink로 변경했다.
- Standby:
  - ALTER SYSTEM으로 primary_conninfo에 새 호스트 이름과 비밀번호를 설정하고 다시 불러왔다.
  - pg_stat_wal_receiver를 통해 standby가 verdandi-cdc-primary로부터 정상 스트리밍 수신함을 확인했다.
- 환경 재반영:
  - python experiments/vslice/mes_env.py up 실행으로 계정과 pg_hba를 다시 적용했다.
  - primary와 standby에서 eidos_* 계정에 대한 기존 pg_hba 설정을 제거하고 구성을 다시 불러왔다.
  - 보존된 데이터 행 수: lot 220,471, inspection 1,311,609, defect 171,244, audit 721,602행.

| 대상 자원 | 변경 전 | 변경 후 | 작업 내용 |
| :--- | :--- | :--- | :--- |
| 원천 DB | eidoscdc, eidosmes | verdandicdc, verdandimes | DB 이름 제자리 변경 |
| 싱크 DB | eidossink* | verdandisink* | DB 이름 및 비밀번호 변경 |
| 계정 역할 | eidos_capture, eidos_monitor, eidos_reconcile | verdandi_capture, verdandi_monitor, verdandi_reconcile | 역할 변경 및 SCRAM 유지 |
| 발행 | eidos_pub, eidos_mes_pub | verdandi_pub, verdandi_mes_pub | 원천 DB 내 발행 변경 |
| 컨테이너 | eidos-cdc-* | verdandi-cdc-primary, -standby, -sink | docker rename 적용 |

## 5. 확인
- Go 빌드 및 점검:
  - 모든 모듈이 빌드된다. 단위 점검을 모두 통과했다 (src/loadgen은 이전처럼 Linux 환경에서만 빌드된다).
- Maven 빌드:
  - 두 Java 수집기(verdandi-intake-pg, verdandi-dbz)가 모두 빌드된다.
- 핵심 약속 확인 묶음:
  - 변경된 클러스터와 바이너리에서 experiments/vslice/core_check.py를 실행했다.
  - 7개 핵심 약속이 모두 PASS 판정을 받았다.
  - 세부 실행 시간: parts unit 3 s, budget 639 s, cut 1,116 s, recovery 650 s, inventory 1,025 s.
  - 결과는 experiments/vslice/results/core-check-verdandi.json에 기록되었다.
  - inventory 항목에는 3개의 verdandi_* 계정만 나열된다.
- 코드베이스 점검:
  - 변경된 파일 전체를 조사한 결과, 보존 대상 토큰 외에는 Eidos 명칭이 존재하지 않는다.

## 6. 남은 일
- 이번 변경 사항이 병합된 뒤 저장소 이름을 변경하고 yggdrasil-iiot/verdandi로 이전을 진행한다.
- 본 작업 머신의 로컬 폴더 이름(작업 복사본 및 D:/Eidos-Reference-Archive)은 그대로 유지한다.
- 아카이브 경로는 과거 기록의 일부이므로 변경하지 않는다.

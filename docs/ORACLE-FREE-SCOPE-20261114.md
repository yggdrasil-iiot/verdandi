# Oracle Free 결과의 적용 범위 (2026-11-14)

## 0. 문서 성격
본 문서는 계획의 마지막 항목인 "Oracle Free 범위 문서화"를 이행하는 정리 문서이며 신규 측정 결과를 포함하지 않는다 [결정].
본 저장소에 기록된 모든 오라클 관련 시험 결과는 Oracle Database Free 환경에서 산출되었다 [관측].
이에 따라 독자가 어떤 결과가 Enterprise Edition(EE) 원천 환경으로 그대로 이관되고 어떤 항목을 EE 환경에서 추가로 확인해야 하는지 명확히 구분할 수 있도록 적용 범위를 확정하여 기술한다 [결정].

## 1. 시험 환경과 Free 제한
모든 오라클 결과는 단일 Windows 11 PC의 Docker Desktop 상에서 타 엔진 및 세션과 자원을 공유하는 단일 인스턴스 컨테이너 `verdandi-prot-oracle`(이미지 `gvenzl/oracle-free:23`, RMAN을 포함하는 non-slim, digest 고정)에서 도출되었다 [관측].
데이터베이스 버전은 Oracle AI Database 26ai Free Release 23.26.3.0.0이다 [관측].
컨테이너 메모리는 3 GB로 할당되었고, ARCHIVELOG 모드, 200 MB 크기의 온라인 redo 그룹 4개, FRA 8 GB, PDB `FREEPDB1` 구성을 사용한다 [관측].
데이터베이스 컨테이너가 1521 포트만 외부에 공개하므로 릴레이 컨테이너 `verdandi-prot-oracle-tcps`(127.0.0.1:58241 -> 2484)를 거쳐 TCPS 접속을 구성하였다 [관측].

Free 에디션은 다음과 같은 자원 및 기능 한계를 가진다:
- 호스트에 더 많은 코어가 존재하더라도 데이터베이스 처리는 최대 2개의 CPU 코어로 제한된다 [문서 확인: Oracle AI Database Free Installation Guide for Linux, Licensing Restrictions, 26ai; 2026-11-11].
- RAM 사용량은 최대 2 GB로 제한된다 [문서 확인: Oracle AI Database Free Installation Guide for Linux, Licensing Restrictions, 26ai; 2026-11-11].
- 사용자 데이터는 최대 12 GB로 제한되며 초과 시 ORA-12954 오류가 발생한다 [문서 확인: Oracle AI Database Free Installation Guide for Linux, Licensing Restrictions, 26ai; 2026-11-11].
- 논리적 환경당 단 하나의 설치만 허용되며 위반 시 ORA-00442 오류가 발생한다 [문서 확인: Oracle AI Database Free Installation Guide for Linux, Licensing Restrictions, 26ai; 2026-11-11].
- Data Guard Redo Apply 및 Active Data Guard를 지원하지 않는다 [문서 확인: Oracle 26ai Database Licensing Information, Table 1-5; 2026-11-11].
- RAC(Real Application Clusters)를 지원하지 않으며 단일 인스턴스로만 동작한다 [문서 확인: docs/O1-ORACLE-SCN-VISIBILITY-20261113.md §6].
- Free 이미지 내에 Java/PKI 관련 jar 파일이 부재하여 컨테이너 내부에서 `orapki`를 실행할 수 없었으며, 서버 지갑(wallet)은 호스트에서 `com.oracle.database.security:oraclepki` 23.26.1.0.0을 사용하여 생성하였다 [관측].

Free 환경에서 실제 동작을 확인한 핵심 기제는 다음과 같다:
- 공통 사용자(`C##CDC`, `C##VERDANDI_CAPTURE`)를 통한 CDB 루트에서의 LogMiner 실행(`DICT_FROM_ONLINE_CATALOG`, `COMMITTED_DATA_ONLY`) [관측].
- Debezium Oracle 커넥터 3.7.0.Final 환경의 `log.mining.read.only=true` 및 `online_catalog`, `hybrid` 전략 [관측].
- 보충 로깅(데이터베이스 최소 보충 로깅, 테이블 ALL COLUMNS) [관측].
- 테이블별 `FLASHBACK` 객체 권한에 기반한 `AS OF SCN` Flashback Query 및 blocking 스냅샷 조회 [관측].
- 대사기 및 수집 계정의 SQL문 실행 내역을 확인하기 위한 Unified Auditing [관측].
- RMAN 아카이브 로그 삭제 [관측].
- `verify_ca` 및 `verify_identity` 기반 TCPS 암호화 연결 [관측].
- `REFERENCES` 권한을 통한 `ALL_*` 딕셔너리 뷰 접근(직접 `SELECT` 시 ORA-41900 거부) [관측].
- LogMiner를 우회하는 `NOLOGGING` direct-path insert 동작 [관측].

## 2. Free에서 확인한 결과

| 문서 | 확인한 것 |
| :--- | :--- |
| `docs/O1-ORACLE-SCN-VISIBILITY-20261113.md` | 대사기를 위한 정확한 가시성 규칙(commit SCN <= s 일 때 `AS OF SCN s`로 가시화됨) 성립, INSERT 작업, 217,036개 마커 확인, 위반 0건 확인 [관측]. |
| `docs/R21-ORACLE-SCN-DML-20261114.md` | UPDATE, DELETE, 단일 트랜잭션 내 동일 키 DELETE+INSERT, 4행 다중 문 트랜잭션, ROLLBACK에 대해 동일 규칙 성립; 65,893개 문 실행, 131,734,970행 비교, 위반 0건 확인 [관측]. |
| `docs/DOSE-RESPONSE-ORACLE-20261113.md` | 원천 전용 dose-response 측정; 10개 블록(D0, D1 1,000, D3 3,000, D10 10,000 rows/s, DU 예산 미설정), 예산 설정 블록은 D0와 구별 불가, DU 약 73,000 rows/s에서 전 단계 p50 상승 관측 [관측]. |
| `docs/ORACLE-COLLECTOR-20261113.md`, `docs/ORACLE-COLLECTOR-TLS-20261113.md` | 수집기 초기 적재, 강제 종료(kill), redo 처리(RMAN 아카이브 삭제로 GAP 발생 시 746,188행 재동기화), 유휴 상태 확인; 수집 계정 소유 객체 0개 확인; TLS 거부 동작 확인 [관측]. |
| `docs/ORACLE-CUT-BUDGET-20261113.md` | 7개 cut 확인 항목 및 예산 U, N, L, C 통과 확인 [관측]. |
| `docs/CORE-CHECK-ORACLE-20261113.md` | 7개 핵심 약속 통과(PASS) 확인 (`online_catalog` 및 `hybrid`) [관측]. |
| `docs/ORACLE-RECONCILER-R1-R8-20261113.md` | 대사기 R1~R6 및 R8 요구조건 통과, R7(대기 인스턴스) 미적용 확인 [관측]. |
| `docs/RESYNC-LIFECYCLE-20261113.md`, `docs/ENGINE-SCHEMA-APPROVE-20261113.md`, `docs/ORACLE-APPROVAL-APPLY-20261113.md` | 재수집 절차, 수집기 감독 하 스키마 승인, 변경 컬럼 반영(`hybrid`); 단일 126,785행 트랜잭션에서 `-Xmx256m` 힙 고갈(R22) 관측 [관측]. |
| `docs/ENGINE-SCHEMA-CHECK-20261114.md` | `REFERENCES` 권한만 가진 `verdandi_monitor` 감시 계정을 통한 주기적 스키마 점검 및 fence 동작 등 17개 확인 항목 통과 [관측]. |

## 3. 범위 분류

### 3.1 에디션과 무관한 기제
- 대상: `AS OF SCN` 가시성 규칙(`O1`, `R21`에서 확인된 consistent read 메커니즘), LogMiner 커밋 SCN 기반 위치 지정, 계정 및 권한 모델(수집 계정, 대사기 계정, 감시 계정 분리; `REFERENCES` 대 `SELECT`; 원천 객체 미소유), cut 거부 및 fence 규칙(Verdandi 제어기 자체 논리), 클라이언트 측 및 리스너 설정 기반 TLS 동작, `NOLOGGING` 우회 동작 및 대사기에 의한 우회 탐지 규칙이 이에 해당한다 [추론].
- 이유: 오라클 데이터베이스 커널의 근본적인 트랜잭션 일관성 모델, 데이터 딕셔너리 권한 체계, 그리고 Verdandi 제어기 고유의 판별 논리에 기반하므로 데이터베이스 에디션 차이에 영향을 받지 않는다 [추론].
- 해소 요건: EE 원천 환경에서 동일한 권한 목록이 추가 롤 없이 유효하게 적용되는지 확인하고, Unified Auditing 기본 설정 차이 여부를 단 1회 점검하여 확인을 완료한다 [근거 필요].

### 3.2 Free 자원 제한에 묶인 수치
- 대상: 절대적 처리량 및 지연시간 측정치(dose-response p50/p99 지연시간, DU 약 73,000 rows/s 처리량, 수집기 지연 p99 약 4~5초, blocking 스냅샷 속도), 인스턴스 내부의 LogMiner 부하(R10), 힙 메모리 및 단일 트랜잭션 크기 한계(R22의 126,785행 트랜잭션 처리 중 발생한 `-Xmx256m` 힙 고갈)가 이에 해당한다 [관측/추론].
- 이유: 2개 CPU 코어, 2 GB RAM, 12 GB 사용자 데이터라는 Free 에디션의 자원 한계 하에서 관측된 수치이며, 대규모 자원을 갖춘 EE 환경의 용량을 대변하지 않는다 [추론]. 원천 보호 주장(예산 설정 시 원천을 읽지 않는 D0 상태와 구별되지 않음) 역시 이 소규모 환경에서만 확인되었다 [관측/추론]. 이에 따라 연구 항목 R14(EE 대표성)는 '일부 확인' 상태를 유지한다 [결정].
- 해소 요건: 실제 도입 대상 환경의 코어 수와 메모리 사양을 갖춘 EE 원천에서 동일한 하네스(`experiments/vslice`)를 사용하여 dose-response 및 핵심 확인을 재수행하고, 예산 설정 블록과 D0를 다시 비교하여 수치를 확정한다 [결정].

### 3.3 Free에서 확인할 수 없는 것
- 대상: Data Guard 물리적 대기(physical standby) 및 Active Data Guard 연동(대사기 R7, `docs/STANDBY-SEC8-RESULT-20261111.md`의 대기 옵션 E7, 대기 인스턴스에서의 LogMiner 실행 및 `log.mining.read.only=true` 동작), RAC 환경(인스턴스 간 SCN 전파 동작, R22), 12 GB를 초과하는 EE 데이터 규모에서 undo 압박에 따른 대형 트랜잭션, `delayed block cleanout`, ORA-01555 발생 빈도(R22)는 Free에서 확인할 수 없다 [문서 확인/관측].
- 이유: Free 에디션은 Data Guard Redo Apply 및 Active Data Guard를 지원하지 않고 단일 인스턴스로 제한되어 RAC를 지원하지 않으며, 사용자 데이터가 12 GB로 제한되기 때문이다 [문서 확인].
- 해소 요건: Data Guard 및 RAC가 구비된 EE(또는 정식 평가판) 환경에서 별도 점검을 수행해야 한다 [결정]. 해당 환경이 갖춰지기 전까지 Verdandi는 오라클 환경에서 오직 주(primary) 인스턴스만 읽도록 제한하며, 대기 인스턴스 연동 옵션은 오라클 대상에서 제외한다 [결정].

### 3.4 환경에 따른 관측
- 대상: 사용자 부하가 없을 때 Free 환경에서 하트비트 SCN 전진에 약 107초가 소요되는 현상(R27), 데이터베이스의 자체 커밋으로 인해 대사기 실행 중 발생하는 약 3초의 유휴 청크 대기, 호스트 기반 `orapki`/지갑 생성 우회 조치, 1521 단일 포트 노출에 따른 TCPS 릴레이 컨테이너(`verdandi-prot-oracle-tcps`) 구성이 이에 해당한다 [관측].
- 이유: Free 에디션 자체의 고유 제약이라기보다는 컨테이너 이미지 패키징 구성, 로컬 포트 바인딩 설정, 그리고 사용자 부하가 없는 유휴 시험 환경 조건에서 기인한 현상이다 [추론].
- 해소 요건: R27의 대기 시간은 실제 운영 데이터베이스의 자체 내부 커밋 빈도에 의해 결정되므로 실제 도입 환경에서 확인한다 [추론]. 지갑 생성과 포트 릴레이는 이 시험 환경에만 해당하며, 운영 환경에서는 그 환경의 지갑 발급과 리스너 공개 방식을 따른다 [추론].
- R26(주 인스턴스에서 `log.mining.read.only=true`의 장기 안정성)은 Free에서도 확인할 수 있는 항목이지만, 지금까지는 수 분 동안만 확인하였다 [관측]. 장기 실행으로 해소한다 [결정].

## 4. 운영상 결론
- 오라클 운영 환경을 관리하는 운영자에게 DBA 작업 목록(`docs/SOURCE-DBA-CHECKLIST-ORACLE.md`)의 계정 체계, 보충 로깅, 아카이브 로그 보존, TLS 보안 설정은 변경 없이 그대로 적용된다 [결정].
- Free 환경에서 도출된 절대 처리량 수치를 운영 환경에 그대로 대입해서는 안 되며, 도입 대상 조직은 자체 인스턴스의 코어 수와 메모리 환경에서 dose-response 및 핵심 확인을 직접 실행해야 한다 [결정].
- Data Guard 환경이 확보되어 검증되기 전까지 오라클에 대한 대기 인스턴스 연동 옵션은 적용 대상 외로 유지한다 [결정].
- Verdandi 제어기는 자원 예산과 cut 확인 항목을 기반으로 원천을 보호하므로, Free에서 확인한 기제(3.1)와 보호 규칙의 구조는 EE에서도 같은 방식으로 적용된다 [추론].

## 5. 관련 연구 항목

| 항목 | 내용 | 상태 |
| :--- | :--- | :--- |
| `R10` | LogMiner 부하 | 미확인 |
| `R14` | Free 제한과 EE 대표성 | 일부 확인 |
| `R21` | DML에 대한 AS OF SCN 가시성 규칙 | 확인 (`docs/R21-ORACLE-SCN-DML-20261114.md`) |
| `R22` | RAC, Data Guard, 대형 트랜잭션, `delayed block cleanout`, ORA-01555 | 미확인 |
| `R26` | 주 인스턴스에서 `read.only` 장기 실행 | 미확인 |
| `R27` | 무부하 원천 대기 시간 | 미확인 |

## 6. 변경 파일
- `docs/ORACLE-FREE-SCOPE-20261114.md`: Oracle Free 환경에서 확인된 결과의 적용 범위, EE 환경 이관 시 유효한 기제, 자원 제한 수치 및 추가 확인 요건을 정리한 신규 문서를 작성함.
- `docs/ENGINE-ENVIRONMENT-NOTES.md`: Oracle 절에 본 범위 정리 문서를 가리키는 항목을 추가하고 연구 항목 R14 상태 셀에 참조를 반영함.

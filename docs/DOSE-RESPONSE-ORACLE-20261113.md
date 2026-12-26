# 원천 전용 모드 용량-반응 측정 — Oracle MES (2026-11-13)

## 0. 문서 성격
- 본 문서는 docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §2 2단계의 Oracle 측정 기록이다.
- 순서는 O1 확인 시험(docs/O1-ORACLE-SCN-VISIBILITY-20261113.md), 대사기 Oracle 원천 어댑터 및 원천 전용 모드 구현, 본 측정, 보존 싱크 수집기, 전체 대사기 순으로 진행된다.
- 등록 외 측정이다.
- 원시 데이터 경로는 D:/Eidos-Reference-Archive/working/runtime/vslice/dose-oracle-1/이다.
- 요약 데이터 경로는 experiments/vslice/results/dose-mes-v1-oracle.json이다.
- 실행 하네스 경로는 experiments/vslice/v3_dose_response_oracle.py이다.

## 1. 요약
- 본 문서는 수집기와 싱크가 배제된 원천 전용 모드에서 동일한 MES 시나리오(experiments/vslice/scenario-mes-v1.json)를 적용하여 대사기의 용량-반응 관계를 관측하고 약속 7(낮은 예산은 원천 교란을 줄인다)의 방향을 확인한 기록이다.
- 설정된 예산 범위(D1: 1,000 행/초, D3: 3,000 행/초, D10: 10,000 행/초)에서는 모두 목표의 99% 이상 예산을 준수하였으며, 지연시간 영향이 대사기를 기동하지 않은 D0 대비 잡음 범위 안에서 구분되지 않았다.
- 예산 없음(DU: 약 73,000 행/초) 상태에서는 두 반복 모두 모든 국면과 종류에서 p50 지연시간이 D0보다 높게 관측되었다(쓰기 약 8.6~10.1 ms 대 D0 5.2~7.3 ms, 집계 조회 10.6~14.0 ms 대 7.0~9.1 ms).
- DU의 쓰기와 집계 조회의 꼬리 지연(p99)은 14~26 ms 범위로 MySQL DU와 같은 1초급 급증은 나타나지 않았다.
- 가장 큰 p99 지연시간은 대사기가 없는 D0 반복 1(shift5x 쓰기 118.53 ms)과 D1 반복 2(121.82 ms)에서 관측되었으며, 대사기 부하와 무관한 호스트 활동이 꼬리 지연의 가장 큰 요인으로 보인다 [근거 필요].
- 총 10개 블록의 모든 블록에서 실패나 누락 요청은 0건이었으며, 대사기 청크 재시도 및 정지도 0건이었다.
- 예산을 낮추면 원천 교란이 줄어든다는 약속 7의 방향이 Oracle 원천 전용 모드에서도 관측되었다.

## 2. 환경
- 호스트: 같은 Windows 호스트(Docker Desktop 실행 환경). 다른 세션의 SQL Server·MySQL·PostgreSQL 컨테이너가 함께 실행되는 비통제 호스트이며, 측정 잠금(D:/vs/measure.lock)을 통해 다른 세션의 측정과 시간이 겹치지 않도록 관리하였다.
- 원천 컨테이너: verdandi-prot-oracle(포트 58240, experiments/protect/protect_oracle.py 실행), Oracle AI Database 26ai Free 23.26.3.0.0.
- 리소스 및 엔진 설정: 메모리 한도 3 GB, Free 에디션 제한으로 CPU 2개(cpu_count=2), sga_target 1536M, pga_aggregate_target 512M, UNDO_RETENTION 900초, ARCHIVELOG 모드, 200 MB 크기의 리두 그룹 4개, FRA 8 GB.
- 스키마 및 데이터: VERDANDIMES(FREEPDB1), experiments/vslice/mes_env_oracle.py로 생성 및 초기 50,000개 lot 시드 데이터 구성, 모든 테이블에 ALL COLUMNS supplemental logging 적용.
- 행 수 변화: 측정 시작 시점 lot 50,609행, inspection 396,934행, defect 44,866행. 측정 종료 시점 lot 79,466행, inspection 574,385행, defect 65,712행.
- 원천 전용 모드 구성: 수집기와 싱크 없이 대사기 단독(verdandi-cdc reconcile-source)으로 부하를 인가하였다. 전용 계정 verdandi_reconcile(FREEPDB1 로컬 계정, CREATE SESSION 권한, SYS가 부여한 SELECT ON V_$DATABASE 권한, 세 개 테이블 대상 SELECT 및 FLASHBACK 권한, 프로파일 SESSIONS_PER_USER 1), node primary, 청크 크기 1,000행, 청크 문장 기한 2,000 ms, 청크 간격 1 ms.
- MES 부하: 스키마 소유자 VERDANDIMES 계정 기반의 mes-load 및 Oracle 문장 집합(src/cdc/mes_db_oracle.go) 사용.

## 3. 측정 방법
- 시나리오: experiments/vslice/scenario-mes-v1.json (PostgreSQL 및 MySQL 측정과 동일한 국면 구성).
  - 국면 구성: base 150초(30 요청/초) -> shift5x 60초(150 요청/초) -> base2 90초(30 요청/초) -> burst2x 60초(60 요청/초).
  - 트랜잭션 구성: 절반은 쓰기, 절반은 조회로 구성되며 15초마다 1회의 집계 조회를 병행 실행한다.
  - 집계 조회 문장은 Oracle 방언에 맞추어 수정되었다: 위치 기반 GROUP BY(group_by_position_enabled)가 기본적으로 비활성화되어 있으므로 GROUP BY 1, 2 대신 GROUP BY station, result를 사용하였다.
- 용량 단계:
  - D0: 대사기 없음.
  - D1: 1,000 행/초.
  - D3: 3,000 행/초.
  - D10: 10,000 행/초.
  - DU: 예산 없음.
- 블록 구성 및 반복 순서:
  - 첫 번째 반복: D0 -> D1 -> D3 -> D10 -> DU 순으로 진행.
  - 두 번째 반복: 역순인 DU -> D10 -> D3 -> D1 -> D0 순으로 진행.
  - 각 블록은 대사기 기동, 20초 안정화, 시나리오 1주기(360초), 대사기 정지로 구성된다.
  - 총 10개 블록이 수행되었으며, 모든 블록에서 실패하거나 누락된 요청은 0건이었고 대사기 청크 재시도 및 정지도 0건이었다.
- 대사기 Oracle 어댑터 읽기 동작:
  - 청크마다 V$DATABASE.CURRENT_SCN을 통해 SCN 값 s를 읽고, `SELECT TO_CHAR(key), JSON_OBJECT(... RETURNING CLOB) FROM 테이블 AS OF SCN s WHERE key > :2 ORDER BY key FETCH FIRST n ROWS ONLY` 단일 문장을 실행한다.
  - 잠금이나 별도 트랜잭션 없이 Flashback(AS OF SCN) 일관 읽기를 사용한다.
  - 세션 NLS_SORT=BINARY, NLS_COMP=BINARY, TIME_ZONE='+00:00'을 적용한다.
  - DATE 및 TIMESTAMP 열은 TO_CHAR를 통해 RFC 3339 UTC 형식으로 변환하여 읽는다.
  - 문장 기한은 컨텍스트 기한으로 관리되며, 기한 초과 시 ORA-01013으로 취소되고 동일 세션에서 다음 읽기가 정상 진행됨을 사전에 확인하였다.
  - 키 처리: NUMBER(p,0) (p<=18) 열은 bigint로 매핑하고, VARCHAR2 열(lot_id)은 C 정렬 텍스트로 처리한다.

## 4. 결과

| 국면·종류 | D0 | D1 | D3 | D10 | DU |
| :--- | :--- | :--- | :--- | :--- | :--- |
| shift5x 쓰기 | 7.31 / 5.16 | 6.16 / 7.80 | 6.29 / 6.50 | 6.21 / 7.62 | 10.06 / 9.73 |
| shift5x 읽기 | 2.77 / 1.98 | 2.45 / 2.98 | 2.48 / 2.53 | 2.47 / 2.91 | 3.76 / 3.75 |
| shift5x 집계 조회 | 8.24 / 7.01 | 8.10 / 8.63 | 6.88 / 8.73 | 7.80 / 10.69 | 14.00 / 13.61 |
| base 쓰기 | 7.06 / 6.97 | 7.49 / 6.83 | 6.51 / 6.71 | 6.45 / 7.65 | 9.02 / 9.13 |
| base 읽기 | 3.18 / 3.35 | 3.66 / 3.05 | 2.93 / 3.03 | 2.84 / 3.17 | 3.59 / 3.36 |
| base 집계 조회 | 9.09 / 8.77 | 8.46 / 8.21 | 7.20 / 8.44 | 7.82 / 9.40 | 10.56 / 12.24 |
| base2 쓰기 | 6.62 / 6.80 | 7.49 / 6.93 | 6.45 / 8.45 | 6.76 / 7.63 | 8.57 / 9.61 |
| burst2x 쓰기 | 6.07 / 5.64 | 6.58 / 5.64 | 6.04 / 6.89 | 6.17 / 7.58 | 8.59 / 9.28 |
| burst2x 집계 조회 | 7.23 / 7.22 | 7.46 / 7.69 | 6.73 / 8.30 | 8.16 / 9.20 | 11.46 / 12.60 |
*표 1: 국면 및 요청 종류별 p50 지연시간 (단위: ms, 반복 1 / 반복 2)*

| 국면·종류 | D0 | D1 | D3 | D10 | DU |
| :--- | :--- | :--- | :--- | :--- | :--- |
| shift5x 쓰기 | 118.53 / 9.15 | 10.59 / 121.82 | 12.48 / 15.60 | 11.76 / 27.46 | 18.06 / 17.72 |
| shift5x 읽기 | 57.71 / 3.36 | 3.98 / 72.58 | 4.64 / 5.43 | 3.92 / 11.22 | 7.85 / 7.65 |
| base 쓰기 | 18.06 / 24.03 | 11.07 / 14.18 | 9.83 / 10.92 | 11.00 / 28.12 | 16.30 / 15.97 |
| base2 쓰기 | 11.93 / 9.90 | 11.01 / 10.46 | 23.01 / 23.27 | 10.71 / 15.61 | 15.53 / 26.24 |
| burst2x 쓰기 | 9.59 / 10.01 | 10.45 / 9.11 | 9.86 / 17.85 | 10.29 / 27.69 | 15.47 / 15.50 |
| shift5x 집계 조회 | 9.28 / 7.59 | 8.36 / 9.75 | 7.00 / 8.77 | 8.99 / 11.46 | 14.13 / 15.08 |
*표 2: 국면 및 요청 종류별 p99 지연시간 (단위: ms, 반복 1 / 반복 2)*

| 용량 단계 | 대사기 읽기 속도 (행/초) | 블록당 청크 수 | 원천 전송 바이트/초 | FRA 사용량 (8 GB 중) |
| :--- | :--- | :--- | :--- | :--- |
| D0 | - | - | 47,474 / 47,213 | 시작: 596 MB |
| D1 | 997 / 999 | 360 / 360 | 189,901 / 187,688 | - |
| D3 | 2,993 / 2,994 | 1,080 / 1,079 | 467,554 / 473,711 | - |
| D10 | 9,942 / 9,934 | 3,591 / 3,587 | 1,438,624 / 1,441,809 | - |
| DU | 72,665 / 73,489 | 26,239 / 26,535 | 10,196,026 / 10,309,748 | 반복 1 종료: 769 MB / 측정 종료: 941 MB |
*표 3: 대사기 읽기 속도, 전송 바이트 및 FRA 사용량 (반복 1 / 반복 2)*

- 예산 준수: D1, D3, D10 단계 모두 목표의 99% 이상을 달성하였다.
- DU 관측 결과: 두 반복 모두 모든 국면과 종류에서 p50 지연시간이 D0보다 높았다(쓰기 약 8.6~10.1 ms 대 D0 5.2~7.3 ms, 집계 조회 10.6~14.0 ms 대 7.0~9.1 ms). 쓰기와 집계 조회의 꼬리 지연(p99)은 14~26 ms 범위로 MySQL DU와 같은 1초급 급증은 나타나지 않았다.
- p99 극단값: 가장 큰 p99 지연시간은 대사기가 없는 D0 반복 1(shift5x 쓰기 118.53 ms)과 D1 반복 2(121.82 ms)에서 관측되었다. 대사기 부하와 무관한 호스트 활동이 꼬리 지연의 가장 큰 요인으로 보인다 [근거 필요].
- D10 영향: D10 반복 2에서는 여러 쓰기 p99 지연시간(shift5x 27.46 ms, base 28.12 ms, burst2x 27.69 ms)이 동일 반복의 D0보다 높았으나, 반복 1에서는 D0와 같은 수준이었다. 두 반복 결과가 엇갈려 D10의 영향은 본 측정으로 구분되지 않는다.
- D1·D3 영향: D1과 D3는 D0와 잡음 범위 안에서 구분되지 않았다. 다만 D3 base2 쓰기 p99가 두 반복 모두 23 ms대(23.01 ms / 23.27 ms, D0 9.9~11.9 ms)로 나타났다는 점은 관측 사실로만 기록한다.
- 블록 수행 결과: 10개 블록 전체에서 누락되거나 실패한 요청은 0건이었으며, 대사기 청크 재시도 및 정지도 0건이었다.
- FRA 사용량 추이: 전체 8 GB 한도 중 측정 시작 시점 596 MB에서 반복 1 종료 시점 769 MB, 측정 종료 시점 941 MB로 증가하였다.

## 5. 해석
- 약속 7(낮은 예산은 원천 교란을 줄인다)의 방향이 Oracle 원천 전용 모드에서도 관측되었다. 예산이 없는 DU 상태에서는 p50 지연시간 상승이 나타났으나, 예산이 지정된 블록(D1, D3, D10)은 D0와 구분되지 않았다.
- Oracle 읽기는 Flashback(AS OF SCN) 일관 읽기로 수행되므로 잠금이 없다.
- DU 상태의 교란 기제는 CPU 2개 제한 환경 아래에서 대사기 읽기와 MES 부하 간의 CPU 경합 또는 버퍼 캐시 경합으로 추정된다 [근거 필요].
- 수집기(LogMiner)의 원천 비용 관측은 후속 단계에서 다룬다.

## 6. 변경 파일
- experiments/vslice/v3_dose_response_oracle.py: 신규 실행 하네스.
- experiments/vslice/mes_env_oracle.py: 신규(스키마, 시드, verdandi_reconcile 계정 생성).
- src/cdc/reconcile_oracle.go: 신규(Oracle 원천 어댑터와 정확 규칙).
- src/cdc/reconcile_rules_oracle.go: 신규(Oracle 원천 어댑터와 정확 규칙).
- src/cdc/reconcile_rules_oracle_test.go: 신규(Oracle 원천 어댑터와 정확 규칙).
- src/cdc/mes_db_oracle.go: 신규(mes-load·mes-seed Oracle 문장 집합, 23ai 다중 행 VALUES 시드).
- src/cdc/mes.go: Oracle DSN oracle:// 분기 추가.
- src/cdc/mes_db.go: Oracle DSN oracle:// 분기 추가.
- src/cdc/reconcile_mysql.go: Oracle DSN oracle:// 분기 추가.
- experiments/vslice/results/dose-mes-v1-oracle.json: 요약 결과 데이터.
- docs/DOSE-RESPONSE-ORACLE-20261113.md: 본 문서.

## 7. 한계와 후속 항목
- 한계:
  - 비통제 단일 호스트 환경에서 2회 반복으로 수행되었다.
  - Oracle Free(CPU 2개, SGA 1.5 GB) 제한 환경이므로 Enterprise Edition 환경을 대변할 수 있는지 여부는 확정되지 않았다(docs/ENGINE-ENVIRONMENT-NOTES.md R14).
  - 시작 시점 데이터 규모가 약 49만 행(시작 시점 lot 50,609행, inspection 396,934행, defect 44,866행) 수준이었다.
  - 프라이머리 노드에서만 측정되었다(Free 에디션은 스탠바이가 지원되지 않음).
  - 집계 조회 문장이 Oracle 방언에 맞추어 GROUP BY 형태만 다르게 적용되었다.
  - 꼬리 지연 극단값의 재현성 여부는 반복 횟수 부족으로 확인되지 않았다.
- 후속 항목:
  - OracleMain 보존 싱크 수집기 구현(Debezium Oracle 커넥터, log.mining.read.only=true, online_catalog, 쓰기 권한 제외, 자체 공백 판정).
  - TLS 적용.
  - cut 및 예산 연계.
  - 복구·인벤토리·감시 지표·DBA 체크리스트·CORE-CHECK 기록.
  - 전체 대사기 R1–R8.

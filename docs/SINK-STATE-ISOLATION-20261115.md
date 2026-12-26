# 싱크 상태 격리 실험 (2026-11-15)

## 0. 문서 정보
- 날짜: 2026-11-14/15 [관측]
- 관련 PR: PR #63, PR #64 [관측]
- 결과 파일: `experiments/vslice/results/v1-sink-state-isolation.json` [관측]
- 증거 묶음: `experiments/vslice/evidence/sink-state-isolation-20261115/` [관측]
- 본 문서에 기록된 모든 수치는 결과 파일 또는 증거 묶음 내 파일에 기록되어 있다. [관측]

## 1. 결론
- 싱크 재시작은 R3를 청정 수준(oracle-afterfra-prE2: 741.6 초, oracle-afterfra-prE: 752.6 초)으로 되돌리지 못했다(oracle-sinkrestart-prE2-1: 797.6 초, oracle-sinkrestart-prE2-2: 801.7 초). [관측]
- 누적된 싱크 프로세스 상태 및 테이블 또는 카탈로그 비대화가 원인이라는 설명은 약화되었으나, 싱크가 원인에서 배제된 것은 아니다(볼륨은 유지되었고 파일시스템과 VM 캐시는 명시적으로 초기화하지 않음). [추론]
- 계산 부분의 증가(+13.5 ~ +18.3 %)와 대기 부분의 상대적으로 작은 증가(+3.4 %, 13:05 UTC 이후 시작) 패턴은 공유 호스트 또는 VM의 실행 속도 변화와 부합하나, 확인되지 않았다. [추론]
- 보존된 증거만으로는 두 청정 실행 대비 발생한 격차의 원인을 규명할 수 없다(청정 실행에는 호스트 카운터가 존재하지 않음). [근거 필요]
- 모든 실행에 보정이 기록될 때까지는, 후보를 PR #63의 두 청정 실행과 비교하지 않고 동일한 세션 기간 내에서 측정된 비교 기준 실행(preflight가 포함된 현재 Oracle 수준은 797.6-842.9 초)과만 비교한다. [결정]

## 2. 질문과 방법
- preflight(PR #64)가 포함된 Oracle 및 MySQL 하네스 실행은 PR #63의 청정 실행보다 느렸으며, 열려 있던 용의선상은 여러 실행에 걸쳐 재사용되고 2026-11-12T10:18Z부터 기동되어 있던 싱크 `verdandi-cdc-sink`의 상태, Docker VM, 디스크였다. [관측]
- 이번 변경은 싱크 상태의 영향을 확인한다. [관측]
- 측정 잠금(measurement lock) 하에서 `scripts/run-isolate.sh`를 통해 `docker restart verdandi-cdc-sink`를 실행했다(컨테이너와 볼륨은 유지됨, 2026-11-14T18:12:43Z에 재시작 종료 코드 0 반환, 새 시작 시각 기록됨). [관측]
- 재시작 후 prE2 환경에서 두 번의 Oracle R2+R3 실행을 수행했다(청정 실행 oracle-afterfra-prE2와 동일한 바이너리 sha256 2d8fc3b991a4e49d..., 동일한 원천 행 lot=131835 inspection=879767 defect=106128 mes_audit=270592, 청정 실행과 동일한 하네스 기동; preflight 통과, 모든 점검 항목 통과). [관측]
- 실행 결과 oracle-sinkrestart-prE2-1의 R3는 797.6 초, oracle-sinkrestart-prE2-2의 R3는 801.7 초를 기록했다. [관측]

## 3. 실험 전 싱크 상태
- 각 하네스 실행은 싱크 테이블을 삭제하고 재생성하므로(experiments/vslice/vslice.py `Slice.reset()`), 실행 간에 테이블 데이터는 이어지지 않는다. [관측]
- `verdandivs_oracle` 및 `verdandivs_mysql`의 시스템 카탈로그 크기는 작다: pg_attribute 950-983 kB, pg_class 270 kB, 카탈로그당 dead tuple 2-399개. [관측]
- 싱크 컨테이너 자원 및 상태(observations/state-0-now.txt, state-1-before-restart.txt): 메모리 제한 512 MB, shared_buffers 128 MB (16384 x 8 kB), 1 CPU; pg_wal 64개 파일, 1024 MB; verdandivs_oracle 1,686,608,919 바이트. [관측]
- Docker VM 디스크 사용률은 8 %(총 1007 GB 중 70 GB 사용)이며, MySQL ibtmp1은 초기 크기 12 MB이며 MySQL 컨테이너 시작 직후 이후로 수정되지 않았다(`observations/disk-mysql-tmp.txt`, 실험 후 재수집). [관측]

## 4. 결과
| 실행 ID | 구분 | 종료 시각(UTC) | R3 초 | 읽기 합 초 | 판정 합 초 | 대기 합 초 | 따라잡기 초 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| oracle-afterfra-prE2 | 청정 | 12:42 | 741.6 | 16.6 | 75.8 | 318.0 | 40.4 |
| oracle-afterfra-prE | 청정 | 13:05 | 752.6 | 16.7 | 76.6 | 331.3 | 40.9 |
| oracle-inject-prE2 | 잔여 쿼리 주입 | 13:32 | 981.3 | 24.7 | 105.5 | 424.1 | 39.7 |
| oracle-preflight-prE2 | preflight | 14:31 | 815.6 | 19.4 | 85.5 | 335.1 | 46.5 |
| oracle-preflight-prE2-4 | preflight | 15:49 | 805.7 | 19.5 | 86.0 | 322.2 | 46.7 |
| oracle-preflight-prE2-5 | preflight | 16:49 | 816.6 | 19.7 | 85.8 | 334.7 | 46.3 |
| oracle-preflight-prE2-6 | preflight | 17:26 | 842.9 | 20.9 | 91.2 | 352.0 | 48.8 |
| oracle-sinkrestart-prE2-1 | 싱크 재시작 후 | 18:36 | 797.6 | 19.2 | 85.3 | 335.5 | 47.4 |
| oracle-sinkrestart-prE2-2 | 싱크 재시작 후 | 19:00 | 801.7 | 19.5 | 84.9 | 333.7 | 46.4 |
| 평균 비율 (이후 6개 실행 / 청정 실행 2개) | - | - | 1.089 | 1.183 | 1.135 | 1.034 | 1.157 |

- 이후 6개 실행의 청정 실행 2개 대비 평균 비율: R3 1.089, 읽기 합 1.183, 판정 합 1.135, 대기 합 1.034, catch-up 1.157, 정합 시점부터 마지막 해제까지(consistent-to-last-release) 1.093. [관측]
- 잔여 쿼리 주입 실행(oracle-inject-prE2) 이후의 모든 실행은 두 청정 실행보다 느렸으며, 이후 청정 수준으로 복귀한 실행은 없었다. [관측]
- 호스트 환경(observations/host-state.txt, 실험 후에만 수집됨): Intel Core Ultra 5 125H 랩톱(14 코어, 18 논리 프로세서), Windows 전원 관리 옵션 Balanced, 마지막 부팅 시각 2026-11-08; 청정 실행에는 호스트 카운터가 존재하지 않는다(typeperf는 이후 실행에서만 실행됨). [관측]

## 5. 자문
- 검토자 A에게 자문(읽기 전용)을 진행했다. [관측]
- "싱크 상태가 원인이 아니다"라는 결론은 지나치게 광범위하다: 확인된 1번의 재시작과 2번의 실행으로 청정 실행 시간이 회복되지 않았고, 테이블은 실행마다 리셋되며 카탈로그 비대화가 거의 없다는 점은 관측되었으나, 누적된 싱크 프로세스 상태 및 테이블/카탈로그 비대화가 원인이라는 설명이 약화되었을 뿐이며, 볼륨이 유지되었으므로 파일시스템, 캐시 또는 스토리지 상태가 모두 리셋된 것은 아니다. [추론]
- 호스트 또는 VM 연산 속도 변화는 그럴듯한 추론이나 확정된 원인은 아니다: 읽기 합, 판정 합 및 catch-up은 느려진 반면 대기 합은 상대적으로 적게 변했으나, 증가폭이 서로 동일하지 않고 CPU 측정이 아닌 경과 시간이다. 대안으로는 스케줄링 또는 백그라운드 경합, 전력 또는 발열 제한, 코어 할당, VM 또는 컨테이너 조절(throttling), 캐시 또는 I/O 변화, 원천 데이터베이스 상태, 관찰 부하가 존재한다. [추론]
- 청정 실행의 호스트 카운터가 없이는 어떠한 새로운 측정으로도 과거의 격차 원인을 규명할 수 없으며, 향후 가장 저렴한 판별 방법은 동일한 환경에서 각 실행 직전과 직후에 고정 작업량의 메모리 내 CPU 보정(경과 시간 및 프로세스 CPU 시간)을 수행하는 것이다. [추론]

## 6. 한계
- 재시작 후 Oracle 하네스만 다시 측정되었으며, MySQL 격차(preflight 433.9-465.2 초 vs 청정 411.9, 421.9 초)는 다시 측정되지 않았다. [관측]
- 두 재시작 실행(및 preflight 실행 prE2-2, -4, -5, -6)은 실행 중 연속적인 typeperf 호스트 카운터를 기록했으며(runs/<run>/host.csv), 별도의 스냅샷 observations/host-state.txt(전원 관리 옵션, CPU, 프로세스)만 실험 후에 수집되었다. PR #63의 두 청정 실행에는 호스트 카운터가 존재하지 않는다. [관측]
- 싱크 재시작은 1번만 수행되었다. [관측]
- 재시작 시 볼륨은 유지되고 Docker VM은 계속 실행되었으며, 파일시스템, VM 페이지 캐시 및 스토리지는 명시적으로 초기화되지 않아 여전히 기여 요인일 가능성이 있다. [추론]

## 7. 후속
- 모든 실행의 preflight 기록에 고정 작업량 CPU 보정과 호스트 전력 및 성능 카운터를 추가한다.
- 모든 실행에 보정이 기록될 때까지는, 후보를 PR #63의 두 청정 실행과 비교하지 않고 동일한 세션 기간 내에서 측정된 비교 기준 실행(preflight가 포함된 현재 Oracle 수준은 797.6-842.9 초)과만 비교한다. [결정]

## 8. 증거 묶음
- `observations/state-0-now.txt`: 재시작 전 현재 상태 기록 [관측]
- `observations/state-1-before-restart.txt`: 재시작 직전 상태 기록 [관측]
- `observations/state-2-after-restart.txt`: 재시작 직후 상태 기록 [관측]
- `observations/state-3-after-run-1.txt`: 첫 번째 실행 후 상태 기록 [관측]
- `observations/state-3-after-run-2.txt`: 두 번째 실행 후 상태 기록 [관측]
- `observations/restart.txt`: 재시작 로그 [관측]
- `observations/host-state.txt`: 호스트 상태 기록 [관측]
- `observations/disk-mysql-tmp.txt`: 5개의 싱크 스냅샷에서 디스크를 읽지 못해(Git Bash 경로 재작성으로 df 호출 실패) 실험 후(2026-11-14T19:19:42Z) 다시 수집한 기록이다. 싱크 볼륨과 MySQL 데이터 디렉터리가 공유하는 Docker VM 디스크는 1007 GB 중 70 GB 사용(8 %)이고, MySQL ibtmp1은 설정된 초기 크기(innodb_temp_data_file_path ibtmp1:12M:autoextend)인 12,582,912 bytes(12 MB)이며, 최종 수정 시각이 MySQL 컨테이너 시작(04:53:29Z) 직후인 2026-11-14T04:53:34Z로 2026-11-14의 모든 실행 이전이므로 컨테이너 시작 이후 확장되지 않았다. [관측]
- `runs/oracle-sinkrestart-prE2-1`: 재시작 후 1번째 실행 결과 디렉터리 [관측]
- `runs/oracle-sinkrestart-prE2-2`: 재시작 후 2번째 실행 결과 디렉터리 [관측]
- `scripts/sink-state.sh`: 싱크 상태 수집 스크립트 [관측]
- `scripts/run-isolate.sh`: 싱크 재시작 및 실행 스크립트 [관측]
- `scripts/bundle.py`: 증거 묶음 스크립트 [관측]
- `scripts/analyze.py`: 분석 스크립트 [관측]
- `MANIFEST.json`: 증거 묶음 매니페스트 파일 [관측]
- 전체 실행 디렉터리 경로: `D:/Eidos-Reference-Archive/working/runtime/vslice/<run>` [관측]

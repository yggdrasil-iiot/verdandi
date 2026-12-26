# 싱크 상태 격리 실험 증거 묶음 (2026-11-15)

## 목적
PR #64의 preflight가 포함된 Oracle 및 MySQL 하네스 실행이 PR #63의 청정 실행보다 느렸던 원인을 점검·확인하기 위함이다. 지연 원인 후보로는 2026-11-12T10:18Z부터 여러 실행에 걸쳐 재사용된 싱크 `verdandi-cdc-sink`의 상태, Docker VM, 디스크가 있었다. 이번 변경은 싱크 상태를 점검·확인한다.

각 하네스 실행 시 싱크 테이블을 삭제하고 다시 생성하므로(`experiments/vslice/vslice.py`의 `Slice.reset()`), 테이블 데이터는 실행 간에 유지되지 않는다. `verdandivs_oracle` 및 `verdandivs_mysql`의 시스템 카탈로그는 pg_attribute 950-983 kB, pg_class 270 kB, 카탈로그당 dead tuple 2-399개로 작다. 싱크 컨테이너는 메모리 한도 512 MB, shared_buffers 128 MB(16384 x 8 kB), 1 CPU이며, pg_wal 64개 파일 1024 MB, `verdandivs_oracle`은 1,686,608,919 bytes이다. Docker VM 디스크는 1007 GB 중 70 GB를 사용하여 8 % 사용 중이며, MySQL ibtmp1은 초기 크기 12 MB이며 MySQL 컨테이너 시작 직후 이후로 수정되지 않았다(`observations/disk-mysql-tmp.txt`, 실험 후 재수집).

실험은 측정 잠금 하에서 `docker restart verdandi-cdc-sink`를 수행했다(컨테이너와 볼륨 유지, 2026-11-14T18:12:43Z에 종료 코드 0으로 재시작, 새로운 시작 시각 기록). 이후 prE2에서 청정 실행 oracle-afterfra-prE2와 동일한 바이너리(sha256 2d8fc3b991a4e49d...), 동일한 원천 행(lot=131835 inspection=879767 defect=106128 mes_audit=270592), 동일한 하네스 구동으로 Oracle R2+R3 실행을 2번 진행했다(preflight 통과, 모든 점검 항목 통과).

확인된 결과와 결론은 다음과 같다.
- 싱크 재시작 후에도 R3는 청정 실행 수준으로 복귀하지 않았다. oracle-sinkrestart-prE2-1의 R3는 797.6 s(read sum 19.2 s, judge sum 85.3 s, wait sum 335.5 s, catch-up 47.4 s), oracle-sinkrestart-prE2-2의 R3는 801.7 s(read sum 19.5 s, judge sum 84.9 s, wait sum 333.7 s, catch-up 46.4 s)로, 청정 실행인 oracle-afterfra-prE2의 R3 741.6 s(12:42 종료, read sum 16.6 s, judge sum 75.8 s, wait sum 318.0 s, catch-up 40.4 s) 및 oracle-afterfra-prE의 R3 752.6 s(13:05 종료, read sum 16.7 s, judge sum 76.6 s, wait sum 331.3 s, catch-up 40.9 s)보다 느리다.
- 잔여 쿼리가 주입된 oracle-inject-prE2(13:32 종료, R3 981.3 s, read sum 24.7 s, judge sum 105.5 s, wait sum 424.1 s, catch-up 39.7 s) 이후의 모든 실행(oracle-preflight-prE2 14:31 종료 R3 815.6 s, read sum 19.4 s, judge sum 85.5 s, wait sum 335.1 s, catch-up 46.5 s; oracle-preflight-prE2-4 15:49 종료 R3 805.7 s, read sum 19.5 s, judge sum 86.0 s, wait sum 322.2 s, catch-up 46.7 s; oracle-preflight-prE2-5 16:49 종료 R3 816.6 s, read sum 19.7 s, judge sum 85.8 s, wait sum 334.7 s, catch-up 46.3 s; oracle-preflight-prE2-6 17:26 종료 R3 842.9 s, read sum 20.9 s, judge sum 91.2 s, wait sum 352.0 s, catch-up 48.8 s)은 두 청정 실행보다 느리며 청정 수준으로 회복되지 않았다.
- 누적된 싱크 프로세스 상태 및 테이블·카탈로그 비대화가 원인이라는 설명은 약화되었다. 다만 볼륨이 유지되었고 파일시스템과 VM 캐시를 명시적으로 초기화하지 않았으므로 싱크 요인이 배제된 것은 아니다.
- 13:05 UTC 이후 연산 부분(+13.5 % ~ +18.3 %)이 늘어나고 wait(+3.4 %)의 증가가 상대적으로 작은 양상(두 청정 실행 대비 이후 6번 실행의 평균 비율: R3 1.089, read sum 1.183, judge sum 1.135, wait sum 1.034, catch-up 1.157, consistent-to-last-release 1.093)은 공유 호스트 또는 VM 실행 속도 변화와 부합하나 확인되지는 않았다.
- 청정 실행에는 호스트 카운터가 없어(typeperf는 후속 실행에서만 수행) 보존된 증거만으로는 두 청정 실행 대비 발생한 차이의 원인을 특정할 수 없다(실험 후 확인된 호스트 상태: Intel Core Ultra 5 125H 랩톱, 14코어 18논리 프로세서, Windows 전원 관리 옵션 Balanced, 마지막 부팅 2026-11-08).
- 매 실행 시 캘리브레이션이 기록되기 전까지는 후보군을 PR #63의 두 청정 실행이 아닌 동일 세션 기간에 측정된 비교 기준 실행(현재 preflight를 포함한 Oracle 수준 797.6-842.9 s)과만 비교하기로 결정했다.
- 싱크 재시작 후에는 Oracle 하네스만 다시 측정되었으며, MySQL 하네스의 차이(preflight 433.9-465.2 s 대 청정 411.9 s, 421.9 s)는 다시 측정되지 않았다.
- 후속 작업(이번 변경 제외): 모든 실행의 preflight 기록에 고정 작업량의 인메모리 CPU 캘리브레이션(경과 시간 및 프로세스 CPU 시간)과 호스트 전원 및 성능 카운터를 추가한다.

## 디렉터리 구성
- `observations/`: 관측 데이터 파일
  - `state-0-now.txt`: 싱크 상태 관측 기록
  - `state-1-before-restart.txt`: 재시작 직전 싱크 상태 관측 기록
  - `state-2-after-restart.txt`: 재시작 직후 싱크 상태 관측 기록
  - `state-3-after-run-1.txt`, `state-3-after-run-2.txt`: 각 실행 후 싱크 상태 관측 기록
  - `restart.txt`: `docker restart` 출력과 종료 코드
  - `host-state.txt`: 실험 이후에만 수집된 호스트 상태 기록
  - `disk-mysql-tmp.txt`: 실험 후 다시 수집한 Docker VM 디스크 사용량과 MySQL 임시 파일 기록(싱크 스냅샷의 df 호출이 경로 변환으로 실패했기 때문)
- `runs/`: 재시작 후 2번의 실행 기록(`preflight.json`, `summary.json`, `steps.json`, `run.log`, `exit.txt`, `bin.sha`, `dstats.txt`, `reconcile.jsonl`, `collector.jsonl`, `catchup.jsonl`, `host.csv`[호스트 이름은 `<host>`로 치환됨])
  - `oracle-sinkrestart-prE2-1`
  - `oracle-sinkrestart-prE2-2`
- `scripts/`: 4개의 스크립트
  - `sink-state.sh`: 싱크와 Docker VM 상태 기록 스크립트
  - `run-isolate.sh`: 측정 잠금 하에서 싱크 재시작과 두 번의 Oracle 실행을 구동하는 스크립트
  - `bundle.py`: 작은 파일 복사, 줄바꿈(LF) 정규화, `host.csv` 실행 종료 시점 절삭과 `MANIFEST.json` 작성 스크립트
  - `analyze.py`: 결과 데이터 분석 스크립트
- `MANIFEST.json`: 증거 묶음 매니페스트 파일

## 결과 파일 재구성
```bash
python experiments/vslice/evidence/sink-state-isolation-20261115/scripts/analyze.py
```

## 개인정보 보호 및 줄바꿈 정규화
줄바꿈은 LF로 정규화했다. 로컬 경로는 `<home>`, `<repo>`, `<work>`로 치환되었으며, `host.csv` 내 호스트 이름은 `<host>`로 치환되었다.

## 전체 실행 디렉터리 보존 위치
`D:/Eidos-Reference-Archive/working/runtime/vslice/<run>`

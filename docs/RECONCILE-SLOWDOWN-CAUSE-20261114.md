# 대사기 최종 실행 지연 원인 (2026-11-14)

## 0. 문서 정보
- 본 문서의 모든 수치는 `experiments/vslice/results/v1-reconcile-slowdown-cause.json` 또는 증거 묶음(`experiments/vslice/evidence/reconcile-slowdown-20261114/`) 내 명시된 파일에 기록되어 있다. [관측]
- PR #59 및 PR #60 문서에 기록된 최종 실행(`mysql-reconcile-r3-final-1` 556.8초, `oracle-reconcile-r3-final-1` 1,015.0초)이 이전 실행(`mysql-reconcile-r3-lease-3` 422.9초, `oracle-reconcile-r3-batch-1` 737.6초)보다 느려졌으나 원인이 규명되지 않았던 현상에 대해, 측정을 통해 밝혀낸 원인을 본 문서에 기록하며, 코드 변경 없이 문서, 결과 파일과 증거 묶음만 추가한다. [관측]
- 바이너리는 prC(최종 수정 전 리스 변경), prE(PR #59 최종 수정 전 묶음 읽기), prE2(최종)를 사용하였다. [관측]
- 각 실행은 자체 실행 디렉터리를 가졌다. 예외는 최종 실행 두 디렉터리로, 두 번의 시도가 같은 디렉터리를 썼다(§6). 모든 실행은 측정 잠금(`D:/vs/measure.lock`) 하에서 수행되었다. 잠금은 잠금을 쓰는 측정끼리만 막는다. [관측]
- 컨테이너 CPU는 약 5초마다 수집된 `docker stats` 표본의 중앙값이며, R3 span은 R3 resync 후 리스 획득 시점부터 마지막 `reconcile_released`까지의 시간이다. [관측]

## 1. 결론
- 남은 쿼리가 실행 중인 상태에서는 두 바이너리 모두 느렸고, KILL 46 이후에는 두 바이너리 모두 이전 실행 시간으로 복귀하였으며, MySQL 원천에 해당 쿼리를 다시 시작했을 때 Oracle 실행이 다시 지연되었다. [관측]
- 최종 실행(`mysql-reconcile-r3-final-1` 556.8초, `oracle-reconcile-r3-final-1` 1,015.0초)의 지연은 MySQL 원천 컨테이너에 남겨진 쿼리로 인해 발생하였으며, 바이너리 변경(PR #59 리스 변경)은 지연 원인이 아니다. [추론]
- 이번 실행에서 리스 변경(prE2 대 prC)은 실행 간 편차(KILL 46 후 411.9초 대 421.9초; 쿼리 실행 중 545.6~567.6초)를 넘어서는 R3 시간 차이를 보이지 않았다. [관측]
- `MAX_EXECUTION_TIME` 힌트 적용만의 비용은 별도로 측정되지 않았으며, KILL 46 후 읽기 중앙값은 두 바이너리 모두 22 ms로 동일하였다. [관측]

## 2. 남은 쿼리
- MySQL 원천 컨테이너 `verdandi-cdc-mysql`(1 CPU 제한)에서 processlist id 46이 `SELECT count(*) FROM information_schema.columns a, information_schema.columns b, information_schema.columns c` 쿼리를 2026-11-14 20:36 KST 발견 당시까지 21,991초 동안 실행 중이었다. [관측]
- 해당 쿼리는 PR #59 작업 중 14:29 KST에 실행된 미커밋 임시 라이브 cut 확인(`zz_reset_live_test.go`)에서 유입되었다. [관측]
- 해당 쿼리에는 `MAX_EXECUTION_TIME` 힌트가 지정되지 않았으며, 클라이언트가 데드라인에 이를 cut한 후에도 MySQL 서버가 계속해서 실행하였다. [관측]
- 서버가 cut된 SELECT를 계속 실행할 수 있다는 점은 PR #59에 한계로 기록되어 있다. 대사기 자체의 읽기에는 힌트가 들어가며, 서버가 힌트가 있는 읽기를 cut 시점에 끝내는 것은 이번 측정이 아니라 PR #59의 라이브 확인(`reset-live-3`, `observations/pr59-reset-live-3-go-test.log`: PG, MySQL, SQL Server에서 이전 세션이 cut 시점 후 8~57 ms 내에 사라짐)에서 확인되었다. [관측]
- 해당 쿼리는 `mysql-reconcile-r3-lease-3`(13:58 KST) 이후, 그리고 첫 번째 MySQL 시도의 수집기가 시작된 14:45:35 KST 및 최종 실행 기간(MySQL 1차 14:47:16~15:01:33, 2차 15:28:53~15:42:18; Oracle 1차 15:03:56~15:26:44, 2차 15:44:28~16:10:24 KST) 이전에 시작되었다. [관측]
- 4번의 교차 비교 실행(`mysql-ab-1-prC`, `mysql-ab-2-prE2`, `mysql-ab-3-prE2`, `mysql-ab-4-prC`) 동안 MySQL 컨테이너의 CPU 중앙값은 99.8~100.0%였다. [관측]
- 남은 쿼리가 해당 CPU를 사용하였다. [추론]
- `KILL 46` 직후 단일 `docker stats` 표본은 0.45%였고(`observations/session-observations.txt`), 이후 수행된 `mysql-afterkill-prE2` 및 `mysql-afterkill-prC` 실행 동안의 실행별 CPU 중앙값은 각각 1.6%였다. [관측]

## 3. MySQL 교차 비교
| 실행 | 바이너리 | 조건 | 점검 | R3 초 | R3 span 초 | 읽기 중앙값 ms | 판정 중앙값 ms | MySQL CPU 중앙값 % |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| mysql-reconcile-r3-lease-3 | prC | 쿼리 실행 전 | 19/19 | 422.9 | 331.3 | 22 | 177 | 표본 없음 |
| mysql-ab-1-prC | prC | 쿼리 실행 중 | 19/19 | 548.5 | 434.5 | 35.5 | 249.0 | 99.9 |
| mysql-ab-2-prE2 | prE2 | 쿼리 실행 중 | 19/19 | 567.6 | 459.3 | 35.0 | 254.5 | 100.0 |
| mysql-ab-3-prE2 | prE2 | 쿼리 실행 중 | 19/19 | 545.6 | 431.0 | 36.0 | 246.0 | 100.0 |
| mysql-ab-4-prC | prC | 쿼리 실행 중 | 19/19 | 547.5 | 441.0 | 35 | 249 | 99.8 |
| mysql-afterkill-prE2 | prE2 | KILL 46 후 | 19/19 | 411.9 | 317.1 | 22 | 182 | 1.6 |
| mysql-afterkill-prC | prC | KILL 46 후 | 19/19 | 421.9 | 323.9 | 22.0 | 184.0 | 1.6 |

- 실행 순서는 prC, prE2, prE2, prC 순으로 교차 진행되었으며, 쿼리가 실행 중일 때는 prC와 prE2가 동일하게 느렸고, KILL 46 이후에는 두 바이너리 모두 이전 실행 수준으로 복귀하였다. [관측]
- 이번 실행에서 리스 변경(prE2 대 prC)은 실행 간 편차(KILL 46 후 411.9초 대 421.9초; 쿼리 실행 중 545.6~567.6초)를 벗어나는 R3 시간 차이를 나타내지 않았다. [관측]
- `MAX_EXECUTION_TIME` 힌트 비용 자체는 별도로 측정되지 않았으며, KILL 46 후 읽기 중앙값은 두 바이너리 모두 22 ms로 동일하였다. [관측]
- MySQL 원천 컨테이너의 남은 쿼리가 `mysql-reconcile-r3-final-1`(556.8초)의 지연을 초래하였으며, 바이너리 변경은 지연 원인이 아니다. [추론]

## 4. Oracle
| 실행 | 바이너리 | 조건 | 점검 | R3 초 | R3 span 초 | 읽기 중앙값 ms | 판정 중앙값 ms | MySQL CPU 중앙값 % |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| oracle-reconcile-r3-batch-1 | prE | 쿼리 실행 전 | 18/18 | 737.6 | 629.0 | 40.0 | 187.0 | 표본 없음 |
| oracle-reconcile-r3-final-1 | prE2 | 쿼리 실행 중 | 18/18 | 1,015.0 | 889.5 | 63.0 | 277.0 | 표본 없음 |
| oracle-afterfra-prE2 | prE2 | KILL 46 및 FRA 정리 후 | 18/18 | 741.6 | 631.9 | 40 | 191 | 0.3 |
| oracle-afterfra-prE | prE | KILL 46 및 FRA 정리 후 | 18/18 | 752.6 | 643.1 | 40.0 | 192.0 | 0.3 |
| oracle-inject-prE2 | prE2 | MySQL에 동일 쿼리 의도적 재시작, 실행 후 kill | 18/18 | 981.3 | 866.0 | 60.0 | 264.5 | 99.9 |

- 실행 순서와 연대기는 다음과 같다: KILL 46 -> mysql-afterkill-prE2, mysql-afterkill-prC -> oracle-afterkill-prE2 실패(FRA 가득 참) -> RMAN 정리 -> oracle-afterfra-prE2, oracle-afterfra-prE -> MySQL에 processlist id 340 쿼리를 의도적으로 재시작한 oracle-inject-prE2 -> 해당 실행 직후 id 340 kill(id 340 kill 후 복구 실행은 수행되지 않음). [관측]
- FRA 사용량이 8,192 MB 중 1,921.5 MB인 상태에서 MySQL에 같은 쿼리를 다시 시작한 `oracle-inject-prE2`의 R3는 981.3초로, 최종 실행 `oracle-reconcile-r3-final-1`의 1,015.0초에 가까웠다. [관측]
- 따라서 FRA 사용량이 아니라 MySQL의 쿼리 부하가 Oracle 실행 지연을 재현한 것으로 본다. [추론]
- MySQL 원천 컨테이너의 남은 쿼리가 `oracle-reconcile-r3-final-1`의 지연을 유발하였으며, PR #59 최종 수정(prE2 대 prE)은 지연 원인이 아니다. [추론]
- FRA 정리 후 재실행(`oracle-afterfra-prE2`, `oracle-afterfra-prE`) 동안 MySQL 컨테이너 CPU 중앙값은 0.3%였다. [관측]
- 1 CPU 제한인 MySQL 컨테이너의 쿼리가 다른 컨테이너에 위치한 Oracle 원천 읽기 및 싱크 측 판정을 지연시키는 현상은 규명되지 않았으며, Docker VM 내부의 호스트 수준 경합이 유력한 설명이나 측정되지 않았다. [근거 필요]

## 5. Oracle FRA
- KILL 46 이후 첫 번째 Oracle 실행(`oracle-afterkill-prE2`)은 실패하였으며, 수집기가 `runs/oracle-afterkill-prE2/collector.err`에 기록된 Debezium `LogFileNotFoundException: None of the log files contain offset SCN: 13254396 after 6 attempts.` 오류와 함께 중단되었다. [관측]
- 당시 FRA는 8,192 MB 중 8,073.6 MB에 달해 재확보 가능 공간이 0 MB였고, redo sequence 181이 ACTIVE 상태로 남아 아카이브되지 않았으며, 실패한 SCN 범위에 해당하는 V$ARCHIVED_LOG 행이 존재하지 않았다. [관측]
- FRA가 가득 차 아카이버가 중지되었다. [추론]
- RMAN에서 `DELETE NOPROMPT ARCHIVELOG ALL COMPLETED BEFORE 'SYSDATE-1/24'` 명령으로 47개 객체를 삭제하자 FRA 사용량이 535.8 MB로 감소하였고, 삭제 후 약 20초 만에 sequence 181이 아카이브 완료(12:19:51Z)되었으며 V$ARCHIVE_DEST 1이 오류 없이 VALID 상태로 복구되었다. [관측]
- FRA가 가득 찬 상태에서 데이터베이스가 신규 쓰기 수용을 중단하는지는 CURRENT redo 그룹이 여전히 사용 가능하여 확인되지 않았다. [근거 필요]
- protect/dose 하네스(`experiments/protect/protect_oracle.py archive_cleanup()`)과 달리 대사기 하네스(`experiments/vslice/v1_reconcile_oracle.py`)에는 각 실행 전 아카이브 정리가 없다. [관측]
- 이 때문에 반복 실행 과정에서 FRA가 누적되었다. [추론]
- FRA 사용량은 정리 직후 535.8 MB에서 `oracle-inject-prE2` 직전 1,921.5 MB로 증가하였으며, 그 사이에 `oracle-afterfra-prE2`와 `oracle-afterfra-prE`가 실행되었다. [관측]
- 해당 기간에 알려진 다른 Oracle 작업이 없으므로 Oracle R2+R3 실행당 약 690 MB의 아카이브가 추가되었다(2번의 실행에 걸쳐 535.8 MB -> 1,921.5 MB). [추론]

## 6. 최종 실행의 두 번 실행
- 최종 MySQL 및 Oracle 실행을 수행한 스크립트(`scripts/run-r3-final.sh`)가 두 번 실행되었으며, 두 번째 실행은 측정 잠금(`D:/vs/measure.lock`)을 대기한 후 첫 번째 실행 직후 동일한 고정 실행 디렉터리에서 실행되었다. [관측]
- 보고된 수치는 두 번째 시도의 결과이며, 첫 번째 시도의 결과 요약은 덮어쓰여졌으나 첫 번째 시도 역시 이미 느렸다(첫 번째 시도의 R3 span은 MySQL 453.1초, Oracle 776.7초). [관측]
- 이벤트 시간(KST) 기준으로 `mysql-reconcile-r3-lease-3`는 13:58에 수행되었고, 첫 번째 MySQL 시도의 수집기는 14:45:35에 시작되었으며, 최종 시도들의 실행 시간 범위는 MySQL 1차 14:47:16~15:01:33, 2차 15:28:53~15:42:18, Oracle 1차 15:03:56~15:26:44, 2차 15:44:28~16:10:24였다. [관측]
- 첫 번째 시도가 이미 지연되어 있었으므로 디렉터리 재사용이 지연 원인은 아니다. [추론]

## 7. 증거 묶음
- 증거 묶음 위치는 `experiments/vslice/evidence/reconcile-slowdown-20261114/`이다. [관측]
- `runs/<run>/`: 14개 실행 각각에 대해 실행 디렉터리에 있던 파일 중 `reconcile.jsonl`, `collector.jsonl`, `summary.json`, `steps.json`, `run.log`, `catchup.jsonl`, `dstats.txt`, `host.csv`, `mem.txt`, `bin.sha`, `exit.txt`, `inject.txt`를 보관하고, 실패한 `oracle-afterkill-prE2`만 `collector.err`도 보관한다. 실행마다 있는 파일이 다르며(예: 실패 실행에는 `summary.json`이 없고, 조사 전 실행에는 `dstats.txt`와 `bin.sha`가 없다), 실제 목록은 `MANIFEST.json`에 있다. [관측]
- `scripts/`: 각 실행을 수행한 스크립트(`run-r3-final.sh`, `run-ab.sh`, `run-after-kill.sh`, `run-after-fra.sh`, `run-inject.sh`)와 `runs/`로부터 결과 파일을 재생성하는 `analyze.py`를 보관한다. [관측]
- `observations/`: 명령 출력을 담은 `session-observations.txt`(processlist, docker inspect 한도, KILL, FRA 및 RMAN 출력, go version -m), 14:29 KST에 해당 쿼리를 생성한 세션 기록인 `origin-session-excerpt.json`, PR #59 라이브 확인 출력인 `pr59-reset-live-3-go-test.log`를 보관한다. [관측]
- `MANIFEST.json`: 자신을 제외한 묶음의 모든 파일에 대해 경로, 바이트 크기, sha256 해시를 보관하며, 사용자 로컬 경로는 `<home>`, `<repo>`, `<work>`로 대체되었고 줄바꿈은 LF로 정규화되었다. [관측]
- 대용량 실행 데이터(`store/`, `dbz-state/`): 저장소 정책(`docs/STORAGE.md`)에 따라 저장소 외부인 `D:/Eidos-Reference-Archive/working/runtime/vslice/<run>`에 유지된다. [관측]
- `.gitignore`: 저장소 전역에서 `*.jsonl`, `*.csv`, `*.log`가 제외되나, 본 PR에서 `experiments/vslice/evidence/**` 경로에 대한 예외가 추가되었다. [관측]

## 8. 남은 질문과 후속 작업
- 1 CPU 제한인 MySQL 컨테이너 내부의 쿼리가 Docker VM 내부 호스트 수준 경합을 통해 Oracle 원천 읽기 및 싱크 판정 지연을 유발하는 구체적인 기전은 측정되지 않았다. [근거 필요]
- FRA가 가득 차 아카이버가 중지되었을 때 CURRENT redo 그룹이 남아 있는 상태를 넘어 데이터베이스가 신규 쓰기 수용을 실제로 중단하는지는 점검되지 않았다. [근거 필요]
- 완료(후속 PR): 매 Oracle 대사기 실행 전 RMAN 아카이브 redo 로그를 정리하는 작업은 docs/MEASUREMENT-PREFLIGHT-20261114.md의 Oracle 하네스 사전 점검(`oracle=True`)에서 완료되었다.
- 완료(후속 PR): 각 측정 전 원천 및 싱크의 장기 실행 문을 점검하고 컨테이너 CPU를 기록하는 작업은 docs/MEASUREMENT-PREFLIGHT-20261114.md의 측정 사전 점검(`experiments/vslice/preflight.py`)을 통해 완료되었다.
- 7개의 preflight 실행(MySQL 433.9, 453.2, 465.2 s; Oracle 805.7, 815.6, 816.6, 842.9 s)은 청정 실행보다 느렸으며 싱크 재시작 실행(oracle-sinkrestart-prE2-1 797.6 s, oracle-sinkrestart-prE2-2 801.7 s) 역시 마찬가지였으나, 청정 실행의 호스트 카운터가 없어 과거의 차이 원인을 귀속할 수 없다(docs/SINK-STATE-ISOLATION-20261115.md 참조). [근거 필요]

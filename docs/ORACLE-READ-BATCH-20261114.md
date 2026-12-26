# Oracle 대사기 묶음 읽기 (2026-11-14)

## 0. 문서 성격
- [관측] 검토자 B·검토자 A 계획(PR-E)의 일부이며, PR #59(대사기 리스 cut 및 제어기 재시작 대기)를 기반으로 한다.
- [관측] 검토자 A의 네 번째 검토에서 이 브랜치 또한 MERGE OK를 반환했다.

## 1. 배경
- [관측] Oracle의 경우 대사기의 대기 목표는 현재 SCN이며 유휴 원천에서도 SCN이 계속 전진하므로, 매 청크를 읽은 후 대사기는 수집기의 다음 커밋이 싱크에 도달할 때까지 대기했다.
- [관측] 변경 전 실행인 `oracle-reconcile-r3-lease-1`에서 R3 청크 대기시간 합계는 401개 청크에 걸쳐 1,419,626 ms(청크당 중앙값 2,828 ms)였던 반면, 읽기 시간 합계는 14,959 ms였다.

## 2. 변경
- [관측] 대사기는 최대 N개의 청크를 연달아 읽은 뒤, 이들 중 가장 먼 목표에 싱크가 도달할 때까지 한 번 대기하고 나서 각 청크를 판정한다(`src/cdc/reconcile.go`, `src/cdc/reconcile_oracle.go`).
- [관측] 각 청크 읽기는 이전과 같이 먼저 리스를 획득하며, 각 청크는 자체 규칙에 따라 개별 판정된다.
- [관측] 대기가 제한시간에 도달하거나 스냅샷이 시작되면 전체 묶음을 다시 읽는다.
- [관측] 첫 번째 청크 이후의 읽기 실패는 이미 읽은 내용으로 묶음을 조기 종료하며, 첫 번째 읽기 실패는 오류를 반환한다.
- [관측] N은 `VERDANDI_RECONCILE_BATCH`가 설정되어 있으면 해당 값을 사용하고, 그렇지 않으면 어댑터의 `readBatch`(Oracle은 4)를 사용하며, 그 외에는 1을 사용한다. PostgreSQL, MySQL, SQL Server는 대기당 청크 1개를 유지한다.
- [관측] `reconcile_chunk` 이벤트는 `batch`를 포함하며, 공유 대기시간은 묶음의 첫 번째 청크에 기록되고 나머지 청크들에는 `wait_ms` 0이 기록된다.
- [관측] 루프는 Go 단위 확인(`TestReadBatchStopsAtFullAndLastChunk`, `TestReadBatchErrorAfterFirstChunk`)을 갖춘 별도 함수 `readBatch`로 분리되었다(묶음 크기 및 가득 차지 않은 청크에서의 중단, 가장 먼 대기 목표, 최소 1개 청크, 이후 읽기 오류 시 조기 종료, 첫 번째 읽기 오류 반환 확인).

## 3. 확인

| 실행 | 바이너리 | 점검 | R2 | R3 | R3 wait_ms 합 | R3 read_ms 합 | R3 judge_ms 합 |
|---|---|---|---|---|---|---|---|
| oracle-reconcile-r3-lease-1 | 묶음 읽기 전 | 17/17 | 952.5 s | 1,826.1 s | 1,419,626 | 14,959 | 74,223 |
| oracle-reconcile-r3-batch-1 | 묶음 읽기, PR #59 최종 수정 전 | 18/18 | 405.8 s | 737.6 s | 322,109 | 17,266 | 74,706 |
| oracle-reconcile-r3-final-1 | 최종, PR #59 반영 | 18/18 | 463.9 s | 1,015.0 s | 427,349 | 26,110 | 111,218 |

- [관측] 세 실행 모두 동일한 로컬 Oracle 고정 데이터(1,117,733 행, chunk 5000, budget 20000)를 대상으로 수행되었으며, R3 401개 청크에서 원천 1,117,733 행 = 싱크 1,117,733 유효 행(`state_equal true`), `reads_cut_at_lease` 0, `reads_overran_lease` 0을 기록했다.
- [관측] R3 청크 대기시간 중앙값은 `oracle-reconcile-r3-lease-1`에서 2,828 ms였고, `oracle-reconcile-r3-batch-1` 및 `oracle-reconcile-r3-final-1`에서는 0 ms였다.
- [관측] R3의 스냅샷 리스 기간은 `oracle-reconcile-r3-lease-1`에서 2번(대기 0.0 및 6.05 s), `oracle-reconcile-r3-batch-1`에서 2번(대기 0.0 및 0.0 s, 대사기 복귀 2.839 및 0.974 s), `oracle-reconcile-r3-final-1`에서 4번(대기 모두 0.0 s, 유지 113.212 / 107.311 / 105.639 / 118.792 s, 대사기 복귀 3.113 / 0.223 / 1.15 / 0.389 s)이었다.
- [관측] `oracle-reconcile-r3-final-1`은 이번 변경 및 PR #59가 다루지 않는 단계에서도 `oracle-reconcile-r3-batch-1`보다 느렸다: `judge_ms` 합 74,706 -> 111,218 ms, 초기 동기화 96.0 -> 108.1 s, 읽기 중앙값 40 -> 63 ms. 동일한 호스트에서 직전에 수행된 MySQL 실행(`mysql-reconcile-r3-final-1`) 또한 이전 실행보다 느렸다.
- KILL 46 이후 FRA 정리를 거친 실행들(oracle-afterfra-prE2 741.6초, oracle-afterfra-prE 752.6초)은 이전 실행(oracle-reconcile-r3-batch-1 737.6초) 수준을 기록하였으나, MySQL 원천에 동일 쿼리(processlist id 340)를 의도적으로 재시작한 실행(oracle-inject-prE2)에서 R3가 981.3초로 다시 지연되었으며, 해당 실행 직후 id 340을 kill하였다(이후 복구 실행은 없음). [관측] 최종 실행(oracle-reconcile-r3-final-1 1,015.0초)의 지연은 바이너리(prE2)가 아니라 MySQL 원천에 남겨졌던 쿼리 부하 때문이었다(상세 내용은 docs/RECONCILE-SLOWDOWN-CAUSE-20261114.md 참조). [추론]

## 4. 한계
- [관측] 묶음 크기 4는 이 고정 데이터에서 시도된 하나의 선택이며, 튜닝되지 않았다.
- [추론] 묶음은 가장 먼 목표까지 대기하므로, 묶음의 첫 번째 청크는 이전보다 늦게(다른 청크들을 읽는 데 걸리는 시간만큼) 판정된다.
- [추론] 바이너리당 한 번의 실행만 수행되었고 이 호스트에서 실행 간 R3 시간이 변동하므로, 개선 여부는 단일 R3 총 시간이 아니라 대기시간 합계와 중앙값으로 나타난다.
- [관측] 기본값으로 N > 1을 사용하는 것은 Oracle뿐이다.

## 5. 변경 파일
- [관측] `src/cdc/reconcile.go`, `src/cdc/reconcile_oracle.go`, `src/cdc/reconcile_batch_test.go`
- [관측] `experiments/vslice/results/v1-reconcile-oracle-r3-batch.json` (`oracle-reconcile-r3-batch-1`), `experiments/vslice/results/v1-reconcile-oracle-r3-final.json` (`oracle-reconcile-r3-final-1`)

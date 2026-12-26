# PostgreSQL 로그 기반 수집 검증 (2026-10-20)

현대 DB 트랙의 첫 검증이다. PostgreSQL 16 논리 디코딩으로 원천을 비침습 수집할 때 **누락 0·중복 게시 0**을 지킬 수 있는지 확인했다. primary slot과 standby slot을 같은 장애 매트릭스로 비교했다. 레거시 DB(SQL Server 2000~2008, Oracle 9i/10g, Access)는 별도 트랙이며 이번 범위가 아니다.

## 수집 계약

전송은 at-least-once로 두고, 정확성은 원천 위치(LSN)로 보장한다.

1. 원천 트랜잭션 하나를 싱크 트랜잭션 하나로 반영한다. 행 변경, `sink_txns(commit_lsn PK)`, `sink_cursor(end_lsn)`를 같은 싱크 트랜잭션에서 커밋한다.
2. slot의 위치 확인(`confirmed_flush_lsn`)은 **싱크 커밋 뒤에만** 보낸다. keepalive 응답도 싱크에 커밋된 위치만 보고한다.
3. 재시작하면 싱크 cursor부터 다시 받는다. 재전달된 트랜잭션은 `commit_lsn` 키 충돌로 무시된다. 행 upsert는 `(src_lsn, src_seq)`가 더 큰 경우에만 덮어쓴다.
4. slot이 사라지거나 무효화되면 조용히 이어 받지 않는다. `sink_coverage`에 `GAP`을 먼저 기록하고, 새 slot의 export snapshot으로 테이블 전체를 다시 읽는다. snapshot에 없는 행은 삭제 표시(tombstone)한다. 끝나면 `GAP_RESYNCED`로 닫는다.
5. slot이 있는데 cursor가 없는 경우는 초기 동기화 중 장애로 남은 고아 slot이다. 수집한 것이 없으므로 slot을 지우고 초기 동기화를 다시 한다.

## 환경

- `experiments/cdc/cdc_env.py up`은 기존 부하 시험용 `eidos-mp-*` 원천을 건드리지 않고 아래 컨테이너를 새로 만든다.
  - `eidos-cdc-primary`(58110): `wal_level=logical`, `max_slot_wal_keep_size=256MB`
  - `eidos-cdc-standby`(58111): `pg_basebackup` 물리 standby, `hot_standby_feedback=on`
  - `eidos-cdc-sink`(58112): 싱크
- 수집기는 `src/cdc`(모듈 `eidoscdc`, pgx v5.9.1 + pglogrepl)이다. 기존 모듈의 의존성 버전을 바꾸지 않으려고 별도 모듈로 만들었다.
- 쓰기 부하: primary에서 초당 50 트랜잭션, 트랜잭션당 INSERT/UPDATE/DELETE 1~5건, 120초.
  - 쓰기마다 같은 트랜잭션에서 `writer_audit(xid, 변경 행 수)`를 기록한다. 이것이 독립 정답 집합이다.
  - 변경 행이 0인 트랜잭션(이미 지운 id의 UPDATE/DELETE)은 pgoutput이 보내지 않으므로 판정에서 제외한다.
- 판정(`eidos-cdc verify`)은 세 가지를 모두 요구한다.
  1. primary의 `cdc_src`와 싱크의 살아 있는 행이 id·값·버전까지 일치
  2. 마지막 snapshot 이후의 audit 트랜잭션 전부가 `sink_txns`에 존재
  3. 예상하지 않은 GAP이 없음

## 장애 매트릭스와 결과

`python experiments/cdc/cdc_matrix.py <out>`. 원자료: `D:/Eidos-Reference-Archive/working/runtime/cdc/matrix-20261020/`

| 장애 | 내용 | primary | standby |
|---|---|---|---|
| hard_kill | 무작위 시점 강제 종료 10회 | PASS | PASS |
| before_sink_commit | 싱크 커밋 직전 종료 10회 | PASS | PASS |
| after_sink_commit_before_ack | 싱크 커밋 후, ACK 전 종료 10회 | PASS | PASS |
| redeliver | 위와 같되 싱크 cursor 대신 slot 위치부터 재개(재전달 강제) | PASS, 중복 10건 억제 | PASS, 중복 10건 억제 |
| stall_gap | 소비자 정지 → WAL 상한 초과로 slot 무효화 → GAP → snapshot 재동기화 | PASS | PASS |

- 모든 시나리오에서 누락 0, 초과 0, 값 불일치 0이다. 판정 대상 audit 트랜잭션(시나리오당 약 5,800건, stall_gap은 재동기화 이후 약 3,600건)이 모두 스트림에 있었다.
- **redeliver**: 재전달된 트랜잭션 10건이 `commit_lsn` 키로 모두 걸러졌다. 다른 장애 시나리오에서 중복이 0인 이유는 싱크 cursor부터 재개하기 때문이다. 이미 반영한 위치는 서버가 다시 보내지 않는다.
- **stall_gap**: 소비자가 멈춘 동안 slot이 붙잡은 WAL이 약 20MB씩 늘었다. 상한 256MB를 넘긴 직후(최대 약 273MB, 약 39초) checkpoint·restartpoint에서 `wal_status=lost`가 되었다.
  - 원천에 남는 WAL 양은 상한과 checkpoint 사이 증가분으로 묶인다. 상한을 넘은 만큼은 데이터 손실이다.
  - 그 손실은 GAP으로 기록됐고 snapshot 재동기화로 메웠다. 그 사이의 삭제는 tombstone(primary 863건, standby 792건)으로 반영됐다.
- **standby**: 논리 디코딩, snapshot export·import, slot 무효화와 재동기화가 모두 standby에서 동작했다. primary에는 수집용 연결이 하나도 없었다.

## 확인된 사실과 운영 결정

1. **standby 디코딩이 가장 비침습적이다.** primary 쪽 요구는 `wal_level=logical`(재시작 필요)과 물리 복제뿐이다. 수집 연결, 수집용 slot, snapshot 조회는 모두 standby에서 일어난다. 대가는 다음과 같다.
   - `hot_standby_feedback=on`이므로 standby의 오래된 조회가 primary의 vacuum을 늦출 수 있다.
   - standby에서 slot을 만들려면 primary의 다음 running-xacts 기록(약 15초 주기)을 기다려야 한다. 쓰기가 계속되는 동안에는 21초, 진단 실행에서는 최대 약 100초가 걸렸다. primary에서 `pg_log_standby_snapshot()`을 호출하면 앞당길 수 있지만 primary에 대한 쓰기 작업이다.
2. **WAL 상한은 필수다.** `max_slot_wal_keep_size`가 없으면 멈춘 소비자 하나가 원천 디스크를 채울 수 있다. 이 상한은 "원천 보호"와 "누락 없음" 사이의 명시적 교환이다. 상한을 넘기면 원천을 지키고 GAP을 기록한다.
3. **Governor가 감시할 원천 신호가 추가된다.** slot 지연 바이트(`pg_wal_lsn_diff`)와 `wal_status`(`reserved`→`extended`→`unreserved`→`lost`)다. `unreserved` 단계에서 경보를 내야 GAP 전에 개입할 수 있다.
4. **트랜잭션 단위 반영으로 부분 게시가 없다.** pgoutput은 커밋된 트랜잭션만 커밋 순서대로 보낸다. 수집기는 COMMIT을 받을 때까지 버퍼링한다.

## 한계 (검증하지 않은 것)

- **TOAST 미변경 열**: pgoutput은 UPDATE에서 바뀌지 않은 큰 값(TOAST)을 `u`로 보낸다. 현재 수집기는 이를 빈 값으로 처리한다. 이번 데이터는 값이 작아 드러나지 않았다. 실제 사용 전에 기존 값 유지나 `REPLICA IDENTITY FULL`을 구현해야 한다.
- 테이블 하나, 단순 타입, 텍스트 형식만 다뤘다. DDL 변경, TRUNCATE, 여러 테이블 사이의 순서는 다루지 않았다.
- 재동기화는 테이블 전체를 싱크 트랜잭션 하나로 다시 읽는다. 큰 테이블에는 청크 단위 watermark 방식이 필요하고, 원천 조회 예산은 Governor를 거쳐야 한다.
- standby 승격(failover) 뒤 slot 연속성은 다루지 않았다. PG16에는 failover slot이 없다. 승격하면 GAP 처리로 이어진다.
- 전원 장애, 디스크 유실, 네트워크 단절은 다루지 않았다. 싱크도 같은 호스트의 PostgreSQL이다.
- 쓰기 부하는 초당 50 트랜잭션으로 낮다. 처리량과 지연은 측정 대상이 아니었다.

## 다음 단계

1. 수집기와 싱크 사이에 Kafka를 넣는다. 이번 계약(위치 기반 dedupe, ACK 순서)이 Kafka를 거쳐도 유지되는지 같은 매트릭스로 확인한다. 원천 slot 지연이 Kafka 장애에 어떻게 전파되는지도 본다.
2. TOAST 처리와 청크 재동기화를 구현한다.
3. SQL Server 2016+ CDC를 같은 계약과 같은 매트릭스로 검증한다.

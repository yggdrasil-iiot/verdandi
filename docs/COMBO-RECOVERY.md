# Combo controller 재시작 복구

`combo <동일 실행 폴더> <raw 폴더> <fault>`는 파일 수집, 두 PostgreSQL의 현재 범위·과거 범위 수집(기존 Backfill), gzip Compaction, AB·BC·A1·A2 → M 변환 DAG를 재시작 후 자동 재개한다. controller 자체의 재기동은 서비스 관리자/호출자가 담당한다. 새 작업 폴더에서 생성한 v1 combo 계획이 대상이며, 과거 실험 폴더 전체의 자동 migration을 제공하지 않는다.

## 기록과 책임

| 기록 | 책임 |
|---|---|
| `combo-plan.json` | 원본 descriptor·수집 행수·Compaction 횟수·DAG 라운드·fault를 최초 실행 때 동기화해 고정. 재시작 환경변수로 작업량을 바꾸지 않음 |
| `background/store.sqlite/raw`, `cursors` | PostgreSQL 스트림별 원본 배치와 수집 커서를 동일 FULL-synchronous 트랜잭션에 저장 |
| `background/spool/sN-pP.json` | actor가 읽은 배치를 SHA·범위와 함께 Flush/Sync·닫기·rename한 뒤 커밋 요청. 응답 유실 또는 controller 장애 시 원천 조회 없이 채택 |
| `file_chunks`, `file_cursor` | B 파일의 64KiB 청크와 byte cursor를 동일 트랜잭션에 저장. 재시작은 미수집 offset에서만 원천을 읽음 |
| `background/sealed-file.csv` | 저장된 청크로 만든 전체 SHA 검증 불변 사본. B를 사용하는 변환과 Compaction은 이 사본을 읽음. 정상 사본을 재시작 때 교체하지 않음 |
| `generation-N.json`, `gen-N-attempt-epoch.gz` | 동기화한 gzip staging → 영속 intent → 최종 파일 rename → `gens` 게시. 시작 시 intent를 재조정 |
| `tasks.sqlite` | 기존 managed task 명세·시도·완료 manifest·게시 intent를 사용해 DAG 노드 복구. 라운드/노드의 고정 ID로 중복 게시 차단 |
| `admission.jsonl` | 이전 실행 트리 종료 후 compute 미완료 예약만 재구성. 이전 background 임시 예약은 회수하고, 복구 background 실행에 새 예산을 예약 |
| `background-events.jsonl` | append 방식의 세대별 수집·복구 이벤트. 재시작 때 덮어쓰지 않음 |

A·C는 기존 수집 프로토타입에서 만들어진 D: 불변 입력이다. 이번 추가 파일 어댑터 경로는 B 한 파일을 수집하고 봉인하며, DB 수집은 기존 `source_records`의 두 DB·16개 스트림을 사용한다. DB 수집 배치는 별도의 검증 부하이고, 기존 DAG의 DB 유래 B·C 입력을 실시간으로 새 배치와 조립하는 구현은 아니다.

## 복구 순서

1. 공통 Local Executor가 실행 폴더를 독점하고 이전 named Job의 프로세스 트리 종료를 확인한다. 이전 actor를 남긴 채 재수집/Compaction을 시작하지 않는다.
2. managed task 게시와 시도를 재조정하고 예약 snapshot을 재구성한다. 이전 Governor sample·permit은 폐기하며 새 정상 지표와 회복 대기를 요구한다.
3. background는 SQLite integrity와 각 DB 스트림의 raw 배치 순서·SHA·행수·커서 일치를 확인한다. 갭이나 손상은 원천 재조회로 숨기지 않고 실패한다.
4. 영속 spool을 중복 ID·SHA와 대조해 raw+cursor에 반영한다. 이미 커밋된 동일 배치는 확인만 하고 삭제한다. 그 이후에만 새로운 수집 범위를 계획한다. actor 실패 뒤에도 종료가 확인된 실행의 spool을 같은 방식으로 채택한다.
5. 파일 청크 체인과 커서를 확인하고 미수집 suffix만 읽는다. 수집 완료 시에는 원본 파일이 없어도 저장 청크로 사본을 재구성할 수 있다. 사본이 정상 존재하면 SHA 검증 후 재사용한다.
6. Compaction intent의 봉인된 staging 또는 최종 파일을 검증하고 `gens` 게시를 마친다. 게시된 generation은 재실행하지 않는다. intent 없는 미완성 `.gz.part`는 폐기하며, 커밋된 파일의 유실·손상은 실패한다.
7. AB·BC·A1·A2 분기를 공통 Admission으로 실행하고, 모두 게시되면 M을 실행한다. 이미 게시된 노드는 새 worker를 만들지 않는다. 미완료 노드만 기존 시도·기한과 불변 입력을 유지해 재개한다.
8. background 완료 후 실제 Job 트리 종료를 확인하고 예약을 반환한다. 최종 `done.status`에 active 예약과 자원 잔량을 기록한다.

## 보장 경계

“수집됨”은 파일 청크/raw 트랜잭션 또는 정상 spool로 **영속 저장된 데이터**다. 네트워크에서 읽었지만 영속 저장하기 전에 죽은 batch와 커밋 전 파일 청크는 재읽을 수 있다. 디스크에 남기지 못한 데이터를 원천 없이 복원한다고 주장하지 않는다. PostgreSQL의 연결·취소 확인용 메타데이터 질의는 데이터 범위 재조회와 별도로 취급한다.

Backfill은 기존 구현의 과거 키 범위 수집이다. 현재 범위와 독립된 stream/cursor를 가지며 같은 raw+cursor·spool 계약으로 복구된다. 저장 원본을 새 변환에 재적용하는 범용 replay/backfill planner는 이번 구현 범위가 아니다. Compaction은 기존 파일 gzip generation 경로를 복구 가능하게 만든 것이며, 원본 세그먼트를 병합·삭제하는 GC/retention 구현은 아니다. 이전 generation과 수집 raw는 보존한다.

프로세스 강제 종료와 동일 디스크의 정상 SQLite WAL 복구가 대상이다. 전원 장애·디스크 유실, 여러 controller의 분산 합의, 외부 sink exactly-once 및 Kubernetes 복구는 이 시험으로 보장하지 않는다. 현재 파일 어댑터는 불변 CSV/고정 크기·SHA 입력 계약이며 append/rotation 파일 adapter가 아니다.

## 재현과 판정

```powershell
.\tools\build.ps1
.\tools\test.ps1
python .\tools\run_experiment.py combo_recovery
```

기존 PostgreSQL 두 컨테이너와 fixture가 필요하다. 시험은 해당 두 컨테이너만 사용하고 최초 실행 상태를 finally에서 복원한다. HTTP 58100/58102 및 actor 포트를 사용하므로 같은 프로토타입 시험을 동시에 실행하지 않는다. 출력·바이너리·DB·입력 사본은 D: `working/runtime/`에 생성하며 Git에 넣지 않는다.

시험마다 DB 800행(Backfill 160행 포함), 파일 60,000행, 두 Compaction generation, 5개 DAG 결과를 검증한다. 운영 지표는 결정론적 복구 gate를 위한 합성 지표다. PostgreSQL은 실제로 읽지만 이 시험은 운영 지연 SLO나 수용 용량 인증이 아니다.

통과 조건은 다음과 같다.

- controller만 강제 종료하고 외부 시험 Job 핸들을 열어 둔 상태에서 재기동. 이전 actor/worker/engine의 생성시각을 포함한 식별자와 종료를 확인한다.
- 파일 commit, DB spool·commit, Backfill commit, Compaction intent·rename·commit, DAG 파일 설치, background 완료의 9개 장애 지점에서 자동 복구한다.
- 장애 직후 raw+cursor·spool 기준으로 확정한 범위보다 낮은 DB source query와 파일 offset 재읽기가 없다.
- raw의 연속 키·값·SHA·행수와 모든 cursor가 일치한다. DAG 각 결과의 60,000개 키가 중복 없이 기대 산술 결과와 일치하고 노드당 게시 1건이다.
- 정상 게시된 DAG 노드와 Compaction을 재실행하지 않으며 게시 intent가 남지 않는다. 최종 예약은 CPU·메모리·spill·slot 모두 0이다.
- 수집 완료 후에는 두 DB를 정지하고 시험 전용 원본 B 파일을 다른 이름으로 바꾼 상태에서도 복구된다.

최종 실행 결과: [2026-10-20 장애 주입 및 독립 감사](COMBO-RECOVERY-VALIDATION-20261020.md).

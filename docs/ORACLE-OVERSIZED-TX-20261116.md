# Oracle 과대 트랜잭션의 고유 종료 코드 (I-07)

## 0. 문서 성격
- 이 문서는 프로젝트 이슈 목록의 `I-07` 과제를 해결하기 위해 수행한 설계 변경, 구현 및 확인 결과를 정리한 공식 공학 기록이다. [결정]
- Oracle 원천 환경에서 수집기의 자바 힙 메모리 용량을 초과하는 대규모 원천 트랜잭션이 유입되었을 때, 고유 종료 코드 `78`과 원인 이벤트를 명확히 남기고 `collector-supervise`가 재시작 루프에 빠지지 않도록 개선한 내역을 기술한다. [결정]
- 단일 세션 투입 한도 내에서 운영자가 장애의 근본 원인을 즉시 식별할 수 있는 체계를 마련하는 것을 목표로 설정하였으며, 수집기 내부에서 원천 트랜잭션을 임의 분할하는 복잡한 로직은 작업 범위에서 제외하였다. [결정]
- 본 기록은 향후 유사한 메모리 고갈 문제를 분석하고 운영 조치 가이드를 제공하기 위한 기술적 근거 자료로 활용된다. [결정]

## 1. 요약
- 2026-11-13 수행된 선행 점검인 `oracle-approval-apply-2`(`docs/ORACLE-APPROVAL-APPLY-20261113.md` 8장)에서 `-Xmx256m` 설정 하에 Debezium의 `TransactionCommitConsumer` 및 `MemoryLogMinerTransactionCache`가 힙 부족으로 `java.lang.OutOfMemoryError: Java heap space`를 발생시켰다. [관측]
- 당시 엔진 정지 이벤트인 `engine_stopped`는 에러 메시지를 전달하였으나, 수집기 프로세스는 고유 구분 없이 일반 실패 코드인 종료 코드 `1`로 종료되었고, `collector-supervise` 역시 이를 영구 실패로 취급하여 종료 코드 `1`로 정지함으로써 운영자에게 일반 실패만을 표시하였다. [관측]
- Debezium의 LogMiner 메모리 캐시는 원천 트랜잭션이 커밋될 때까지 변경 내역을 자바 힙에 유지하며, 수집기는 단일 원천 트랜잭션을 하나의 싱크 트랜잭션으로 적용하므로 동일한 힙 용량으로 단순히 재시작하더라도 같은 원천 트랜잭션을 다시 만나 실패가 반복된다. [추론]
- 이에 따라 힙 고갈 상황을 식별할 수 있는 고유 종료 코드 `OUT_OF_MEMORY = 78`을 신규 정의하고, 미처리 예외 처리기를 등록하여 힙 고갈 시 `collector_out_of_memory` 이벤트를 남긴 뒤 `Runtime.halt(78)`로 프로세스를 멈추도록 변경하였다. [결정]
- `collector-supervise`(`src/collector_supervise.go`)는 수집기의 종료 코드 `78`을 수신하면 정지 사유 `out_of_memory`와 조치 안내를 담은 `collector_supervise_stopped` 이벤트를 기록하고, 재시작 루프를 돌지 않고 즉시 종료 코드 `78`로 정지하도록 수정되었다. [결정]
- 원천 연결이 없는 독립 환경에서 8가지 예외 케이스를 점검하는 자바 가상 머신 프로브(`experiments/vslice/probe_oom_exit.py`)를 통해 종료 코드 `78`과 이벤트 발행 로직의 정확성을 확인하였다. [관측]
- 실험실 Oracle 컨테이너 환경에서 879,767건을 갱신하는 대형 트랜잭션을 투입한 `oracle-oversize-2` 실행에서 수집기가 고유 종료 코드 `78`로 정상 정지하고 재시작 없이 멈추는 것을 확인하였다. [관측]
- 이후 힙을 `-Xmx4g`로 올린 조치 환경에서 수집기를 재기동하여 1,117,733건의 원천과 싱크 데이터가 온전히 일치하고 공백(GAP)이 0건으로 유지되는 완결 상태를 확인하였다. [관측]

## 2. 변경 내용
- `src/intake-pg/src/main/java/verdandi/intake/Main.java`에 고유 종료 코드 상수 `OUT_OF_MEMORY = 78`을 새로 추가하였다. [결정]
- 기존에는 재시작을 지시하는 `75`, 권한 허가 상실을 알리는 `76`, 인위적 결함 주입을 위한 `77`이 정의되어 있었으며, `78`은 미사용 상태였다. [관측]
- 에러의 원인 연쇄를 추적하여 `OutOfMemoryError` 인스턴스를 찾거나 엔진 메시지 문자열에 `java.lang.OutOfMemoryError`가 포함되어 있는지 점검하는 `outOfMemory` 메서드를 구현하였다. [결정]
- 엔진 정지 후 호출되는 `engineFailed` 메서드를 수정하여 힙 고갈 조건이 확인되면 종료 코드 `78`을 부여하고, 그 외의 일반 실패는 기존과 동일하게 `1`을 부여하도록 분기하였다. [결정]
- JVM의 기본 미처리 예외 처리기를 설정하는 `exitOnOutOfMemory` 메서드를 신설하여 모든 스레드의 비정상 종료 예외를 감시하도록 조치하였다. [결정]
- 임의의 스레드가 `OutOfMemoryError`로 종료되면 `where`(`engine` 또는 `thread <이름>`), 최대 힙 크기 `max_heap_mib`, 에러 메시지 앞 300자를 담은 `collector_out_of_memory` 이벤트를 기록한 뒤 `Runtime.halt(78)`을 호출하여 즉시 JVM을 정지시킨다. [결정]
- `OutOfMemoryError`가 아닌 일반 예외로 스레드가 종료되는 경우에는 JVM 본래의 기본 처리에 맡겨 표준 에러에 스택 트레이스만 출력하고 전체 프로세스는 지속되도록 유지하였다. [결정]
- `Main.java`의 `haltOutOfMemory`는 `where` 값과 `300`자로 제한한 오류 본문 등 모든 텍스트 생성을 `try` 내부에서 수행하고, 별도 데몬 스레드에서 `collector_out_of_memory` 이벤트를 기록하며 최대 `OOM_EVENT_WAIT_MS` = `2000` ms 동안 대기한 뒤 `finally`에서 `Runtime.halt(78)`을 호출하여 정지한다. [결정]
- 텍스트 생성이나 기록 도중 두 번째 `OutOfMemoryError`가 발생하거나 `2`초 안에 기록을 마치지 못하면 이벤트는 유실될 수 있으나, 정지 호출이 `finally`에 있으므로 종료 코드 `78`은 유지된다. [추론]
- `outOfMemory`는 원인 연쇄를 최대 `CAUSE_DEPTH` = `32`개 연결까지만 탐색하므로 `a -> b -> a`와 같은 원인 순환에서 무한히 반복되지 않으며, 이전에는 예외 자신이 스스로의 원인인 경우에만 중단되었다. [결정]
- JVM은 자체 처리기가 없는 스레드에 대해서만 기본 미처리 예외 처리기를 호출하므로, 자체 처리기를 가진 스레드를 종료시키는 `OutOfMemoryError`는 `exitOnOutOfMemory`에 의해 종료 코드 `78`로 직접 전환되지 않으나 이후 해당 오류로 엔진이 정지하면 종료 코드 `78`에 도달한다. [추론]
- 전체 4종의 수집기인 `OracleMain`, `SqlServerMain`, `MySqlMain`, `Main`(PostgreSQL) 모두에 해당 구조를 반영하였다. [결정]
- `OracleMain`과 `SqlServerMain`의 완료 콜백은 공백(GAP) 처리 로직을 마친 후 `Main.engineFailed`를 호출하도록 구성하였으며, 모든 수집기 진입점에서 `exitOnOutOfMemory`를 가장 먼저 호출하도록 등록하였다. [결정]
- `4`개 수집기(`Main`, `MySqlMain`, `OracleMain`, `SqlServerMain`)에서 성공하지 못한 각 엔진 완료 콜백의 첫 단계로 `Main.armOutOfMemoryHalt(error, message)`를 호출하도록 지정했다; 이는 힙 고갈(`outOfMemory` 판별) 시 `OOM_HALT_GRACE_MS` = `10,000` ms 후에 종료 코드 `78`로 중단하는 데몬 감시 스레드를 시작하고 스레드 시작에 실패하면 즉시 `78`로 중단하도록 하며, 콜백이 `engineFailed` 전에 `engine_stopped` 이벤트 기록(`Main`의 락 획득 및 표준 출력)을 수행하고 `Oracle`과 `SQL Server`에서 공백(GAP) 처리(싱크 기록)를 수행할 때 단계가 차단되어 종료 코드가 전달되지 못하는 상황을 방지하고, 차단이 없을 때는 `engineFailed` 전에 공백(GAP) 처리가 정상적으로 수행된다. [결정]
- 이번 확인 작업에서 SQL Server, MySQL, PostgreSQL 수집기에 과대 트랜잭션을 직접 투입하지는 않았으며 공통 로직 반영과 독립 프로브 점검으로 확인을 갈음하였다. [관측]
- 이번 수정 후 프로브 실행 결과 `8`개 사례 모두 기대한 대로 나타났다(`thread` `78`, `engine` `78`, `message` `78`, `other` `1`, `plain` `0`, `cycle` `1`, `blocked`는 `2.8` s 후 `78`, `callback`은 `10.7` s 후 `78`이며 뒤의 `2`건은 이벤트 없음). [관측]
- `oracle-oversize-1` 및 `oracle-oversize-2`의 Oracle 실행은 이번 수정 이전의 코드(이벤트를 직접 기록하고 자체 원인에서만 원인 연쇄 탐색을 중단)로 수행되었으며, 변경된 부분은 프로브로 확인한 정지 경로 및 원인 연쇄 탐색뿐이므로 Oracle 하네스는 재실행하지 않았다. [관측]
- `src/collector_supervise.go`에 `collectorOutOfMemory = 78` 상수를 선언하였다. [결정]
- 종료 코드 판별 함수인 `collectorStopReason(code)`에 `78`에 대한 분기를 추가하여 정지 사유를 `out_of_memory`로 명시하고, 권고 조치로 "수집기의 자바 힙(-Xmx)을 메모리 한도 내에서 증액하거나, 원천 트랜잭션을 분할하라"를 반환하도록 작성하였다. [결정]
- `collector-supervise`는 자식 수집기가 `78`로 종료되면 기존의 `collector_job_exit` 이벤트 직후, 종료 코드, 정지 사유, 권고 조치, 최대 작업 점유량 `peak_job_mib`, 메모리 한도 `memory_mib`를 담은 `collector_supervise_stopped` 이벤트를 발행하고 재시작 루프 없이 종료 코드 `78`로 함께 정지한다. [결정]
- 기존의 `75`와 `76` 코드는 여전히 수집기 재기동을 유도하지만, `78` 코드는 영구 정지 사유로 취급되어 재시작 시도를 사전에 차단한다. [결정]
- `src/collector_supervise_stop_test.go`에 단위 점검 함수 `TestCollectorStopReason`을 추가하여 `78` 코드에 대한 사유 문자열과 조치 권고 문자열 반환을 확인하였다. [결정]

## 3. 확인 방법
- 첫 번째 확인으로 원천 데이터베이스 연결 없이 32 MiB 크기의 최소 힙에서 수집기 클래스를 구동하는 자바 가상 머신 프로브 스크립트 `experiments/vslice/probe_oom_exit.py`를 수행하였다. [결정]
- 프로브 스크립트는 `verdandi.intake` 패키지의 프로브 클래스를 사용하여 다음 8가지 시나리오를 점검하였다. [결정]
  - `thread`: 전용 스레드가 힙을 소진시키는 경우로, 종료 코드 `78` 반환과 `where: thread filler`가 명시된 `collector_out_of_memory` 이벤트 발행을 확인. [결정]
  - `engine`: `RuntimeException` 내부에 `OutOfMemoryError`가 포함된 경우로, 원인 연쇄 검색을 거쳐 종료 코드 `78`이 부여되는지 확인. [결정]
  - `message`: 예외 객체 없이 문자열 메시지만 존재하는 경우로, 텍스트 판별을 통해 종료 코드 `78`이 부여되는지 확인. [결정]
  - `other`: 힙 문제와 무관한 `IllegalStateException`이 발생한 경우로, 이벤트 기록 없이 일반 실패 코드 `1`로 종료되는지 확인. [결정]
  - `plain`: 일반 스레드가 `IllegalStateException`을 던진 경우로, JVM이 중단되지 않고 표준 에러에 로그를 남기며 정상 코드 `0`으로 마무리되는지 확인. [결정]
  - `cycle`: `OutOfMemoryError` 없이 서로가 서로의 원인인 두 예외로 `Main.engineFailed`를 호출할 때 예상 종료 코드 `1`이 나오는지 확인한다. [결정]
  - `blocked`: 다른 스레드가 `Main`의 잠금을 끝없이 점유한 상태에서 `OutOfMemoryError`로 `Main.engineFailed`를 호출할 때 이벤트 대기 후 `collector_out_of_memory` 이벤트 없이 예상 종료 코드 `78`이 나오는지 확인한다. [결정]
  - `callback`: 다른 스레드가 `Main`의 락을 무한히 점유한 상태에서 프로브가 `OutOfMemoryError`를 동반한 완료 콜백의 단계들(`Main.armOutOfMemoryHalt` 호출 후 차단되는 `engine_stopped` 이벤트 기록)을 실행하며, 감시 스레드로부터 종료 코드 `78`이 발생하고 `collector_out_of_memory` 이벤트는 발생하지 않음을 기대 항목으로 지정했다. [결정]
- 두 번째 확인으로 실제 Oracle 데이터베이스 컨테이너 환경에서 통합 확인 스크립트 `experiments/vslice/v1_oversized_tx_oracle.py`를 실행하였다. [결정]
- 실행 환경은 단일 개발 장비의 Oracle Free 컨테이너이며, 마이닝 모드는 `log.mining.strategy=hybrid`로 설정되었다. [관측]
- 하네스 기본 규격에 따라 `collector-supervise`는 768 MiB 메모리 한도를 가진 Job 환경에서 동작하였고, 수집기의 초기 힙은 `-Xmx256m`으로 제한되었으며 처리 속도 한도는 초당 20,000건으로 지정되었다. [관측]
- 확인 착수 전 원천 테이블의 초기 데이터 건수는 `LOT` 131,835건, `INSPECTION` 879,767건, `DEFECT` 106,131건으로 총 1,117,733건이었다. [관측]
- 확인 절차는 다음 3단계 순서로 진행되었다. [결정]
  - S1 단계: `LOT`, `INSPECTION`, `DEFECT` 테이블 스키마를 승인하고 초기 동기화를 완료한다. [결정]
  - S2 단계: 원천 데이터베이스에서 단일 트랜잭션으로 `UPDATE inspection SET value = value + 1` 실행문(879,767건)을 실행하고 `COMMIT`하여 과대 트랜잭션을 투입한다. [결정]
  - S3 단계: 수집기 힙 메모리를 증액한 후 하네스가 `collector-supervise`를 다시 시작하여 싱크가 원천과 같아지는지 본다. [결정]
- 하네스는 총 7가지 핵심 기준을 평가하도록 설계되었다. [결정]
  - `S1_initial_sync`: S1 초기 동기화의 정상 완료 여부. [결정]
  - `S2_job_exit_78`: 과대 트랜잭션 유입 후 수집기 Job이 종료 코드 `78`로 정지했는지 여부. [결정]
  - `S2_out_of_memory_event`: `collector_out_of_memory` 이벤트가 정상 기록되었는지 여부. [결정]
  - `S2_supervise_stopped_out_of_memory`: `collector_supervise_stopped`의 사유가 `out_of_memory`로 명시되었는지 여부. [결정]
  - `S2_not_started_again`: 수집기 종료 후 재시작 이벤트나 재기동 지연 대기 없이 `collector-supervise`가 정지했는지 여부. [결정]
  - `S2_sink_kept_no_gap`: 수집기 정지 후 싱크의 공백(GAP)이 0건인지 여부. [결정]
  - `S3_remedy_sink_equals_source`: 힙 메모리 증액 후 재시작 시 원천과 싱크의 데이터 건수가 오차 없이 일치하는지 여부. [결정]

## 4. 결과
| 단계 | 관측 | 판정 |
| :--- | :--- | :--- |
| S1 초기 동기화 | 98.0초 소요, 1,117,733건 동기화 완결 (`S1_initial_sync`) | 충족 |
| S2 과대 트랜잭션 유입 | 879,767건 UPDATE 실행문 4.0초 소요, 24.0초 후 수집기 정지 | 충족 |
| S2 고유 종료 코드 | 수집기 종료 코드 `78`, 최대 작업 메모리 482.2 MiB (`S2_job_exit_78`) | 충족 |
| S2 힙 고갈 이벤트 | `where: engine`, `max_heap_mib: 256` 기록 (`S2_out_of_memory_event`) | 충족 |
| S2 `collector-supervise` 정지 이벤트 | `out_of_memory` 사유 및 권고 조치 기록 (`S2_supervise_stopped_out_of_memory`) | 충족 |
| S2 무한 재시작 방지 | 추가 시작 이벤트 및 지연 백오프 0건 기록 (`S2_not_started_again`) | 충족 |
| S2 싱크 일관성 유지 | 싱크 공백(GAP) 0건 (`S2_sink_kept_no_gap`) | 충족 |
| S3 힙 증액 정상화 | `-Xmx4g` 설정으로 229.0초 후 동기화 도달 (`S3_remedy_sink_equals_source`) | 충족 |

- 공식 채택 실행인 `oracle-oversize-2`에서 정의된 7개 점검 항목이 모두 참(true)으로 확인되었다. [관측]
- S1 단계에서는 3개 테이블 총 1,117,733건의 초기 동기화가 98.0초 만에 정상 완료되었다. [관측]
- S2 단계에서 879,767건을 변경하는 단일 `UPDATE` 실행문은 원천에서 4.0초 동안 수행되었으며, 실행 시작 24.0초 시점에 수집기와 `collector-supervise`가 종료 코드 `78`로 정지하였다. [관측]
- 생성된 이벤트를 확인한 결과 `where` 필드가 `engine`으로 지정되고 `max_heap_mib`가 256으로 명시된 `collector_out_of_memory` 이벤트가 정상 발행되었다. [관측]
- 수집기 프로세스 종료 직후 발행된 `collector_job_exit` 이벤트는 종료 코드 `78`과 함께 768 MiB 한도 중 최대 작업 메모리 482.2 MiB를 기록하였다. [관측]
- 연이어 발행된 `collector_supervise_stopped` 이벤트는 사유 `out_of_memory`와 함께 힙 증액 안내 문구를 정확히 포함하였다. [관측]
- `collector-supervise`는 수집기 재기동을 위한 `collector_job_started`나 `collector_restart_backoff` 이벤트를 전혀 생성하지 않고 즉시 정지하였다. [관측]
- 정지 후 싱크의 공백(GAP) 건수는 0건이었다. [관측]
- S3 단계에서 힙을 `-Xmx4g`로 올리고 작업 한도를 5,120 MiB로 증액하여 재실행했을 때, 수집기는 SCN 24921073부터 `capture_started` 이벤트를 발생시키며 안전하게 복구되었다. [관측]
- 최초 기동 시의 시작 SCN은 24920897이었으며, 증액 재시작은 SCN 24921073에서 시작하여 해당 트랜잭션을 적용하였다. [관측]
- 재기동 후 229.0초 경과 시점에 하네스의 확인(verify) 결과, 원천과 싱크의 데이터는 불일치 0건, 누락 0건, 초과 0건, 공백(GAP) 0건으로 1,117,733건이 온전히 일치하였으며 추가 메모리 고갈은 발생하지 않았다. [관측]

## 5. 실행 이력
| run | 결과 |
| :--- | :--- |
| `oracle-oversize-0-nolimits` | 바이너리 디렉터리 내 설정 파일 누락으로 수집기 미구동 중단 |
| `oracle-oversize-1` | S2 78 정지 성공, S3 힙 1.5 GiB 부족으로 78 재정지 및 하네스 예외 중단 |
| `oracle-oversize-2` | 7개 판정 기준 전원 충족, 최종 공식 기록 채택 |

- `oracle-oversize-0-nolimits`: 새 바이너리 디렉터리에 `frozen-limits.json` 파일이 포함되지 않아 하네스가 수집기를 기동하기 전에 실행을 중단하였다. [관측]
- 해당 설정 파일을 직전 바이너리 폴더에서 복사하여 옮겨 놓은 후 절차를 재개하였으며, 이 과정에서 수집기 프로세스는 기동되지 않았다. [관측]
- `oracle-oversize-1`: S1 초기 동기화가 96.0초 만에 완결된 후, S2 단계에서 종료 코드 `78`로 정상 정지하였다. [관측]
- 해당 정지는 엔진 완료 콜백이 아닌 미처리 예외 처리기를 경유하여 발생하였으며, `thread pool-1-thread-1`과 `thread mysql-cj-abandoned-connection-cleanup`에서 2건의 `collector_out_of_memory` 이벤트가 생성되었다. [관측]
- 당시 힙 크기는 256 MiB, 최대 작업 메모리는 486.8 MiB였으며, `collector-supervise`는 `out_of_memory` 사유와 함께 정지하였다. [관측]
- 그러나 이어진 S3 단계에서 힙을 `-Xmx1536m`, 작업 한도를 2,560 MiB로 설정하여 재기동하였음에도 `thread mysql-cj-abandoned-connection-cleanup` 스레드에서 힙이 재차 고갈되어 최대 1,812.9 MiB를 기록한 후 다시 종료 코드 `78`로 멈추었다. [관측]
- 이를 통해 879,767건 수준의 원천 트랜잭션을 처리하기에는 1.5 GiB 용량 역시 부족함을 확인하였다. [추론]
- 당시 하네스는 수집기의 비정상 종료를 처리하지 못하고 예외를 발생시키며 중단되어 `result.json`을 남기지 못하였다. [관측]
- 이에 따라 수집기 프로세스가 정지하더라도 S3 결과를 정상 수집할 수 있도록 하네스를 개선하였고, 하네스의 S3 힙 기본값을 `-Xmx4g` 및 작업 한도 5,120 MiB로 상향하였다. [결정]
- `oracle-oversize-2`: 개선된 하네스를 적용하여 전 과정을 정상 통과한 최종 기록이다. [관측]
- 하네스 동작 세부 사항으로, 결과 파일의 `cursor_before` 및 `cursor_after` 필드가 비어 있었는데, 이는 하네스의 SQL 조회문이 `sink_cursor` 테이블에 없는 컬럼명을 참조했기 때문으로 확인되었다. [관측]
- 해당 SQL 문은 `resume` 컬럼을 읽도록 수정되었으며, 싱크의 일관성은 공백(GAP) 수치와 재기동 시의 재개 SCN을 통해 명확히 확인되었다. [결정]
- 코드 변경 후 `src` 및 `src/cdc` 경로에서 `go test ./...` 명령을 실행하여 모든 단위 점검 항목의 성공을 확인하였다. [관측]
- 수집기 패키지 아티팩트는 `mvn -o -DskipTests package` 명령을 통해 정상 빌드되었다. [관측]

## 6. 한계
- 단일 랩탑의 단일 Oracle Free 컨테이너 환경에서 확인을 진행하였으므로, 트랜잭션 크기당 필요한 힙 메모리 공식은 수치로 정량화되지 않았다. [관측]
- 본 확인에서는 879,767건의 `INSPECTION` 갱신에 대해 256 MiB 및 1.5 GiB는 부족하고 4 GiB는 충분함을 확인하였으나, 그 사이의 중간 메모리 경계값은 시험하지 않았다. [관측]
- 수집기 자체는 원천 트랜잭션을 임의로 쪼갤 수 없으므로, 근본 해결은 운영자가 메모리 한도 내에서 힙 크기를 증액하거나 원천 트랜잭션을 작게 분할하는 작업에 의존한다. [추론]
- `collector-supervise`는 메모리 고갈을 감지하더라도 스스로 힙 메모리를 올려서 재기동하는 자율 조치 기능을 수행하지 않는다. [결정]
- 완료 콜백에서는 콜백 시작 후 최대 약 `10` s 뒤에 종료 코드 `78`로 종료되며, 일단 `haltOutOfMemory`에 도달하면 이벤트 대기로 최대 `2` s가 추가되고 종료 코드 `78`은 유지되는 반면 이벤트는 유실(`2`번째 `OutOfMemoryError` 발생 또는 `2` s 이내 기록 미완료)될 수 있다. [추론]
- 원인 탐색 과정은 원인 연쇄를 최대 `32`개 연결 고리까지만 확인하므로, 메시지 본문에 `java.lang.OutOfMemoryError`가 포함되어 있지 않다면 그보다 깊은 곳의 `OutOfMemoryError`는 발견되지 않는다. [추론]
- 실제 진행된 두 차례의 Oracle 확인 실행에서는 이벤트가 누락 없이 정상 기록되었다. [관측]
- SQL Server, MySQL, PostgreSQL 수집기에도 동일한 로직이 적용되었으나 실제 과대 트랜잭션 투입 확인은 수행되지 않았고 독립 JVM 프로브 점검으로만 확인되었다. [관측]
- 종료 코드 `78` 발생 후에는 운영자가 수동으로 조치한 후 `collector-supervise`를 다시 기동해야 하며, 재시작 시점까지 싱크는 마지막 일관된 상태를 유지하지만 원천 데이터베이스의 리두 로그는 보존되어 있어야 한다. [추론]
- 만약 운영자 조치 전에 원천 리두 로그가 삭제된다면 기존의 공백(GAP) 점검 기준이 적용된다. [결정]

## 7. 변경 파일
- `src/intake-pg/src/main/java/verdandi/intake/Main.java`: 종료 코드 상수 `OUT_OF_MEMORY = 78` 선언, `outOfMemory` 예외 판별 로직 추가, `engineFailed` 종료 코드 결정 로직 수정, JVM 미처리 예외 처리기를 등록하고 `collector_out_of_memory` 이벤트를 기록하는 `exitOnOutOfMemory` 구현. [결정]
- `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`: 완료 콜백에서 공백(GAP) 처리 후 `Main.engineFailed`를 호출하도록 수정하고 진입점 시작 부분에 `exitOnOutOfMemory` 등록. [결정]
- `src/intake-pg/src/main/java/verdandi/intake/SqlServerMain.java`: 완료 콜백에서 공백(GAP) 처리 후 `Main.engineFailed`를 호출하도록 수정하고 진입점에 `exitOnOutOfMemory` 등록. [결정]
- `src/intake-pg/src/main/java/verdandi/intake/MySqlMain.java`: 완료 콜백에서 `Main.engineFailed`를 호출하도록 수정하고 진입점에 `exitOnOutOfMemory` 등록. [결정]
- `src/collector_supervise.go`: 종료 코드 `78`에 해당하는 `collectorOutOfMemory` 상수 정의, 정지 사유와 조치 권고 문구를 매핑하는 `collectorStopReason` 함수 추가, `78` 수신 시 재시작 없이 `collector_supervise_stopped` 이벤트를 기록하고 스스로 종료 코드 `78`로 정지하도록 제어 루프 수정. [결정]
- `src/collector_supervise_stop_test.go`: `collectorStopReason` 함수의 코드 `78` 사유 및 조치 문구 반환 동작을 점검하는 단위 확인 함수 `TestCollectorStopReason` 추가. [결정]
- `experiments/vslice/probe_oom_exit.py`: 원천 연결 없이 32 MiB 힙 환경에서 8개 시나리오별 종료 코드와 이벤트 기록을 확인하는 독립 JVM 프로브 스크립트 작성. [결정]
- `experiments/vslice/v1_oversized_tx_oracle.py`: 과대 트랜잭션 투입 및 7개 기준 점검, S3 정지 관측 지원, 증액 힙 기본값 4 GiB 상향이 반영된 Oracle 통합 확인 하네스 스크립트 수정. [결정]

## 8. 근거
- 모든 확인 실행의 로그, 설정 파일, 계측 결과는 근거 폴더인 `experiments/vslice/evidence/oracle-oversized-tx-20261116/`에 보존되어 있다. [결정]
- 공식 판정 근거인 `runs/oracle-oversize-2/` 디렉터리에 7개 판정 결과와 측정값이 담긴 `result.json`, 단계별 전이 파일 `steps.json`, 수집기 및 `collector-supervise` 이벤트가 기록된 `collector.jsonl`, 제어기 이벤트 디렉터리 `control/` 등이 저장되어 있다. [관측]
- 직전 실행인 `runs/oracle-oversize-1/` 디렉터리에는 S3 단계에서 1.5 GiB 힙 부족으로 종료 코드 `78`이 재발했던 실행 로그와 표준 에러 출력이 보존되어 있다. [관측]
- 독립 JVM 프로브의 결과 파일 `observations/oom-probe/result.json` 및 시나리오별 출력 파일을 통해 원천 독립 환경에서의 동작 일관성을 확인할 수 있다. [관측]
- 근거 폴더 내 모든 파일과 수정된 코드의 크기 및 sha256 해시값은 `scripts/manifest.py` 스크립트로 생성된 `MANIFEST.json`에 명시되어 무결성을 증명한다. [결정]
- 근거 자료 내부의 로컬 디렉터리 경로는 환경 독립적인 재현성을 위해 `<repo>`, `<runs>`, `<bin>`, `<home>` 식별자로 치환하여 기록하였다. [결정]

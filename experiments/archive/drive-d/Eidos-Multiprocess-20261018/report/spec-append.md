# Go 다중 프로세스 실측

2026년 10월 18일부터 19일까지 동일한 총자원 상한과 고정 작업량으로 Go 1·4·8개를 구성마다 3회 비교했다. 정상 9회와 별도 장애 11회 모두 원본·커서·압축 세대 검증과 기존 원천 운영 기준을 통과했다. 이 결과는 제한된 Go 프로세스 풀의 실행 가능성을 뒷받침하며, 논리 노드마다 프로세스를 생성하는 근거로 사용하지 않는다.

## 실행 구성과 고정 예산

N은 Store·Governor와 Compactor를 포함한 전체 Go 프로세스 수다. N1은 한 프로세스의 goroutine으로 모든 역할을 수행한다. N4는 manager 1개·Compactor 1개·capture worker 2개다. N8은 manager 1개·Compactor 1개·capture worker 6개다. 고정 Python 감독기·운영 프로브·PostgreSQL·Docker·호스트 관측은 Go 합산 수치 밖이다. 원천별 capture 슬롯은 언제나 1개씩 총 2개로 유지했다.

모든 Go 프로세스는 하나의 Windows Job에서 CPU hard rate 10%와 합계 private commit 1GiB를 공유했다. child에는 개별 private commit 256MiB를 적용하고, 각 프로세스의 GOMAXPROCS는 2·GOMEMLIMIT은 128MiB로 설정했다. affinity는 16·17이다. GOMEMLIMIT은 soft limit이며 Job private commit은 RSS·file-backed page cache를 포함한 전체 물리 RAM 한도가 아니다. 같은 실행기의 별도 API 조회에서 실제 flags·한도와 전체 8개 프로세스의 Job 소속을 확인했다.

매 반복은 PostgreSQL 2개의 16개 고정 범위에서 총 60,000행을 확보했다. Live 분류 48,000행과 Backfill 12,000행이 공유 예산을 사용했다. NORMAL은 최대 100행·작업 완료 후 200ms, DEGRADED는 Live만 최대 25행·1초, PAUSED는 신규 허가 중단이다. Compaction은 이미 영속 확보된 200만 행·30,460,707bytes 파일을 gzip level 9로 세 번 처리하고 독립 checksum 검증 후 세대를 게시했다. 실제 세그먼트 병합·pin·고아 GC의 완성 시험은 아니다.

실행 순서는 1/4/8, 8/1/4, 4/8/1로 바꿨다. ready 이후 최소 93초, 고정 작업 완료와 종료 WAL checkpoint, 완료 후 30초를 관측했으며 완료 상한은 300초였다. CPU·Job peak에는 기동이 포함되지만 완료 시간과 운영 판정 창은 ready부터다. 운영 프로브는 원천마다 Linux 180TPS·Windows 20TPS를 시도했다. 기존 RTT p99·예정 시각 기준 p99·완료율 95% 이상·오류 0 기준을 변경하지 않았다. 60초 baseline은 건강 확인에만 사용했다.

## 자원과 운영 응답 결과

아래 값은 3회 중앙값이며 대괄호는 최소와 최대다. CPU는 종료된 worker까지 포함한 Job user+kernel 시간이다. RSS는 100ms 시점별 working set 합계의 최대이므로 공유 페이지를 중복 계수하거나 짧은 peak를 놓칠 수 있다.

| Go 총수 | CPU 초 | Job peak commit MiB | 합산 RSS peak MiB | 운영 통과 |
| --- | --- | --- | --- | --- |
| 1 | 49.23 [47.78~51.67] | 143.33 [143.32~144.23] | 109.18 [102.10~111.18] | 3/3 |
| 4 | 67.34 [54.12~73.06] | 295.47 [293.99~307.71] | 148.29 [143.21~158.98] | 3/3 |
| 8 | 70.20 [62.66~80.39] | 481.61 [479.82~485.45] | 212.54 [212.48~220.79] | 3/3 |

| Go 총수 | 완료 시간 초 중앙값과 범위 | Linux RTT p99 최대 ms | Windows RTT p99 최대 ms |
| --- | --- | --- | --- |
| 1 | 222.29 [208.08~245.15] | 9.16 | 10.71 |
| 4 | 155.47 [153.08~197.36] | 9.09 | 10.31 |
| 8 | 218.10 [185.37~243.97] | 9.09 | 11.23 |

전체 관측 창의 예정 시각 기준 p99 최대는 22.05ms였다. 각 원천의 완료 TPS는 목표 180·20에 근접했고 모두 95% 기준을 넘었다. 첫 93초와 전체 완료·tail 판정을 모두 통과했다. 완료 시간에는 감속 비율·배치 수·worker 재시작·공유 호스트 간섭이 포함되므로 4개가 항상 더 빠르다는 인과 결론을 내리지 않는다. 원천 슬롯이 두 개인 이번 구성에서 8개는 추가 수집 동시성을 만들지 않고 상주 비용을 늘렸다.

| Go 총수 | 읽기와 연결 종료 p99 중앙값 ms | 읽기 완료부터 영속 확정 p99 중앙값 ms |
| --- | --- | --- |
| 1 | 67.73 | 24.59 |
| 4 | 69.69 | 37.99 |
| 8 | 69.01 | 39.44 |

읽기 지연은 연결 생성 뒤부터 연결 종료까지이며, 영속 확정 지연에는 해시·JSON/base64·HTTP·Store 대기·FULL commit이 포함된다. N1도 같은 loopback HTTP commit을 유지했다. 따라서 이 값은 최적화된 단일 프로세스 pointer 전달과의 비교나 순수 네트워크 지연이 아니다. N1의 한 반복에서는 읽기 p99 402.26ms가 관측됐으며 해당 반복을 제외하지 않았다. 이번 계측으로 이 차이를 GC·IPC 중 하나의 원인으로 확정하지 않는다.

## 원천 예산과 장애 복구 검증

PostgreSQL 실제 SELECT 7,733건을 원자료 이벤트와 중복 없이 대조했다. 모든 경우 최대 100행, 원천별 진행 중 조회 1개, 서버 조회 시작 최소 간격 약 219ms 이상을 관측했다. 확정 범위 재조회와 기존 2초 중단 기준을 넘긴 신규 조회는 0건이었다. 서버 시각 대조에는 midpoint clock 오차 약 0.13초를 반영했다. 감속과 같은 시계 tick 또는 0.56ms 뒤의 기존 100행 허가 2건은 경계 사건으로 보존했다. 분산된 읽기의 즉시 전역 취소를 약속하지 않으며, 허가 세대·유효기간과 in-flight 완료·취소 확인을 구분한다.

장애 시험은 별도 8,000행과 Compaction 1회에서 수행했다. 1·4·8개별 capture kill·Compactor kill·durable ACK 유실, 4·8개의 worker 메모리 할당 실패를 합해 11회다. Compactor kill은 staging 256KiB 이상 누적 후 주입했다. 모든 경우 원본·커서·내용 checksum·행 수·세대를 복원했고 운영 기준을 통과했다.

| 구성 | 관측된 장애 경계와 복구 |
| --- | --- |
| 1개 | capture·Compactor kill이 Store까지 종료. 고정 Python 감독기가 이전 원천 세션 종료를 확인하고 같은 Store 재시작. 확정 커서 재개와 재조회 0회 검증 |
| 4개와 8개 | capture·Compactor kill과 단일 worker 할당 실패에서 Store PID·응답·이후 확정 유지. 해당 worker만 교체 |
| child 교체 시간 | 주입부터 새 worker ready까지 2.05~17.10초. 모두 30초 안에 교체 |
| ACK 유실 | 구성마다 1건씩 총 3건, 동일 payload 재전송·중복 ACK 회수. 확정 범위 추가 SELECT 0회 |
| 8개 OOM 합산 메모리 | Job peak private commit 583.10MiB, 1GiB 안에서 Store 생존 |
| 실패 staging | 4개 part를 게시하지 않고 보존. 생산 고아 회수와 공간 고갈 검증은 별도 조건 |

## 구현과 배치에 반영할 결정

Go의 제한된 다중 프로세스 구조는 이 프로파일에서 실행 가능했다. 논리 소스·변환 수와 OS 프로세스 수를 분리하고, worker pool을 승인된 실행 슬롯·합계 예약 예산 안에서 늘린다. 전체 Job 상한과 개별 child 상한을 모두 적용하되 Store·수집의 최소 자원, idle runtime 비용, 공유 캐시와 scratch까지 예약한다. 전체 상한 하나만으로 Store 예약을 대신하지 않는다. Native 엔진의 thread·heap도 OS 한도 안에 포함한다.

생산 기본 배치는 원천·수집 게이트웨이·연산 호스트 분리를 유지한다. 같은 원본을 여러 변환이 읽는 방식은 다음 원본 공유 설계를 따른다. 무거운 검증을 Store에 집중시키지 않고 제한된 validator로 수행한다. Source task의 취소·deadline과 장시간 Compaction의 대기 시간을 분리하며, Governor의 일시 정지를 작업 실패로 오인하지 않는다.

이 실측은 Win11·Go 1.26.4·pgx 5.7.6·PostgreSQL 16.15·SQLite 3.53.1과 동일 PC Docker Desktop의 단기 결과다. 다른 compiler는 점검 스냅샷에서 보이지 않았으나 시험 중 호스트 전체 CPU 평균은 정상 34.7%·장애 35.1%였고 Explorer·Docker VM·자체 계측 부하가 남았다. 완전 유휴·물리 호스트 분리·언어 고유의 성능 순위로 일반화하지 않는다.

수집은 PostgreSQL의 고정 범위이며 연속 유입 Live·파일 수집 fan-out의 성능 시험이 아니다. Compactor 3MiB/s pacing은 worker 입력에만 적용됐고 Store 검증·OS writeback의 물리 I/O hard cap이 아니다. 현재 세대 검증은 고정 30.46MB를 manager에 적재했고 완료 task map도 short-run 이력을 유지한다. 생산 구현에는 bounded streaming·격리 validator·활성 상태만의 heap·영속 이력 paging을 요구한다. 모든 worker 동시 OOM, Arrow mmap, 원격 캐시, 보안 sandbox, 구형 OS·드라이버, 전원 차단·100회 kill·30분 세 번·72시간 soak는 기존 F·L 출시 조건으로 유지한다. 언어 최종 선정과 생산 배치 승인을 이 단기 결과만으로 변경하지 않는다.

# 다중 변환의 원본 공유와 실행 계획

Eidos의 논리 그래프와 OS 프로세스 배치를 분리한다. A+B, B+C, A의 서로 다른 변환은 각 원천의 확정 세그먼트를 참조하는 독립 input_manifest를 가진다. 같은 승인된 수집 계약의 같은 범위를 여러 변환이 사용해도 변환 수만큼 원천을 조회하지 않는다. 수집 계약의 권한·필터·수집 주기·스키마·정합성이 다르면 자동 통합하지 않으며, 통합을 위해 원천 조회 범위를 임의 확대하지 않는다.

| 경계 | 전달과 공유 방식 | 남는 비용 |
| --- | --- | --- |
| 같은 연산 호스트 | 불변 파일과 작은 객체 참조, 호스트 캐시 재사용 | 스캔·디코딩·연산 상태·결과 메모리 |
| Arrow 호환 hot cache | 제한된 uncompressed Arrow IPC 파일을 read-only mmap | 최초 생성·메타데이터 처리·비호환 타입 변환 |
| 다른 연산 호스트 | checksum 기반 캐시, 같은 다운로드의 동시 요청 병합 | 필요한 호스트로의 실제 네트워크 전송 |
| 조인·정렬 | 승인된 worker 내부 엔진과 별도 scratch | hash table·shuffle·spill·출력 생성 |

물리 저장 객체의 같은 bytes를 재사용해도 서로 다른 발생의 event_id·occurrence_id를 합치지 않는다. 공유 원본은 반복 직렬화와 전달을 줄이지만 consumer별 스캔·압축 해제·조인 상태까지 없애지 않는다. 서로 다른 위치를 읽으면 page cache miss와 반복 I/O가 발생하므로, 실행 순서와 partition 지역성을 함께 조정한다.

영속 원본은 복구의 기준이며 Arrow·Parquet 정규화 캐시는 재생 가능한 파생 객체다. 최초 원본 확보와 다른 호스트로의 전송 비용은 남는다. 캐시가 유지되는 동안 같은 객체의 중복 다운로드를 합치되, 퇴거·장애·세대 변경 후 재전송을 허용한다. 모든 worker가 전체 객체를 받아야 하는 것은 아니며 객체 분할·열 선택·파티션 가지치기를 적용한다.

논리 노드 하나당 OS 프로세스를 만들지 않는다. Job Scheduler는 제한된 worker pool에 자원 예약이 가능한 실행 단위를 배정한다. 가벼운 승인 내장 연산은 같은 worker 안에서 묶을 수 있지만, 임의 UDF·무거운 조인·서로 다른 권한 범위를 성능을 이유로 한 프로세스에 합치지 않는다. 수집 runner 역시 동일한 driver·권한·장애 범위 안에서 여러 수집 계약을 다중화할 수 있고, 별도 격리가 필요한 계약은 실행 슬롯 확보 후 별도 runner에서 수행한다. UI에는 논리 노드별 대기·실행·실패·입력 버전을 표시한다. 사용자가 프로세스 수·RAM을 지정하지 않아도 설치 프로파일 안에서 chunk 크기와 동시성을 조정하며, source 예산은 자동 확대하지 않는다. 순환 그래프와 종료 상한이 없는 반복은 승인된 상태 처리 계약이 없으면 실행하지 않는다.

논리 입력의 batch_id·발생 범위·원본 checksum과 실제 저장 파일의 object_id·generation·offset을 분리한다. Compaction으로 물리 파일이 바뀌어도 논리 입력과 결과의 정체성은 유지한다. 실행 중 job은 물리 generation을 pin하고, 보존된 논리 입력의 재생은 검증된 새 index mapping으로 같은 원본 bytes를 찾을 수 있어야 한다. 물리 파일 주소만으로 output_id나 공통 연산의 의미를 결정하지 않는다.

InputManifest에는 객체 발생 정체성, capture_profile, immutable generation, checksum, 범위, schema, code/UDF 버전, 기준정보 snapshot과 권한 범위를 고정한다. A와 B의 확정 버전을 결합하는 것은 서로 다른 DB의 전역 snapshot을 뜻하지 않는다. 작업은 버전 결합, 이벤트 시간 창·허용 지연, 원천이 지원하는 공통 snapshot 중 승인된 계약을 선언한다.

Core의 heap에도 상한을 둔다. 활성 task·lease만 메모리에 유지하고 완료 이력·대기 manifest는 영속 저장소에서 페이지 단위로 읽는다. 그래프·구독·진단 로그·내부 채널 역시 개수와 bytes 한도를 적용해, worker 수를 제한하고도 metadata가 계속 증가하는 상황을 방지한다.

소비자별 checkpoint와 durable pin을 유지한다. 느린 소비자의 backlog는 RAM에 레코드 복사본으로 쌓지 않고 영속 참조와 진행 위치로 관리한다. 그래프·대기 작업·pin·공유 캐시·scratch·전송·보존을 모두 유한하게 제한하고, 자원이 부족하면 신규 실행을 대기시킨다. 보존 한도를 넘는 소비자는 정책에 따라 중단·만료·재처리 불가를 명시한다. 생산 보호를 위해 멈출 수 없는 원천은 기존 GAP·보존 계약을 따른다.

Store·catalog writer는 대량 본문을 통째로 메모리에 읽거나 임의 형식을 파싱하지 않는다. 원본·세대 checksum은 제한된 버퍼로 검증하고, 비싼 파싱·역압축·정규화 검증은 예약된 validator worker에 배정한다. 검증 중 metadata transaction과 capture commit 경로를 장시간 점유하지 않으며, 검증 완료 뒤 현재 lease와 generation을 짧은 조건부 transaction으로 확정한다.

Compaction은 새 generation을 검증한 후 catalog를 조건부 교체한다. 진행 중인 worker가 pin한 이전 generation은 유지하고, crash 후 lease 만료와 실행 종료를 확인한 뒤 pin을 회수한다. Windows에서는 열린 mapping의 파일 삭제·교체 제약을 고려해 기존 파일을 덮어쓰지 않는다. 공유 캐시는 worker private memory 외에 별도 호스트 예산을 가진다. 예약에는 Store·수집 최소 자원, idle runner 비용, 공유 캐시, 실행 job의 최대 작업 메모리, scratch와 안전 여유를 모두 포함한다. 전체 Job 상한 하나만으로 Store의 자원이 예약되지는 않는다. 동시에 여러 worker가 최대 메모리를 쓰는 상황에서는 새 작업을 거부하고 제어·저장 경계를 보호해야 한다. RSS 합계는 공유 페이지를 중복 계산할 수 있으며, private commit 한도만으로 page cache까지 제한됐다고 판정하지 않는다.

첫 구현은 불변 세그먼트+manifest+단일 연산 호스트의 제한된 worker pool을 우선한다. DuckDB worker는 공유 원본 파일을 읽고 자신의 임시 DB·출력만 작성하며, 여러 writer가 같은 DuckDB DB 파일을 쓰지 않는다. Arrow mmap hot cache와 호스트 간 CAS cache는 해당 경로의 실제 복사·메모리·장애 시험 후 확장한다. 공통 부분식 캐시는 입력·코드·schema·기준정보·시간대·난수와 시간 의존성·권한 정책이 같은 결정적 연산만 대상으로 하고, 읽을 때 권한 철회도 검사한다.

| 추가 시험 | 통과 기준 |
| --- | --- |
| A+B, B+C, A의 두 변환을 함께 실행 | 동일 계약 확정 범위의 원천 추가 조회 0회, 입력 checksum·버전 일치 |
| 소비자 1·10·100개 연결 | 실행 프로세스·공유 캐시·대기열이 승인 예산 안에 유지, 초과 작업 대기 |
| 한 소비자 지연·kill·OOM | 다른 소비자와 Capture Store 유지, 해당 manifest로 재개 |
| Compaction 중 기존 generation reader 유지 | pin된 원본 삭제 0건, 완료 후 안전 회수 |
| 동일 객체의 동시 원격 요청 | 캐시 유지 중 중복 전체 다운로드 0회, checksum 후 게시 |
| 연산 호스트 캐시 소실·재시작 | 영속 원본에서 복구, 생산 원천 확정 범위 재조회 0회 |

이 표는 추가 구현의 통과 기준이다. Go 1·4·8 프로세스 수집·Compaction 비교만으로 fan-out 공유나 Arrow zero-copy가 검증됐다고 표시하지 않는다.

## 활용할 오픈소스와 적용 경계

[Apache NiFi](https://nifi.apache.org/nifi-docs/nifi-in-depth.html)의 Content Repository와 FlowFile는 불변 본문과 참조·메타데이터를 분리한다. 분기에서 본문 포인터를 공유하고 실제 변경은 copy-on-write로 새 본문을 만든다. Eidos의 영속 객체·소비자 참조·backpressure 설계에 활용할 모범이다. NiFi processor는 [JVM 안에서 스레드로 실행](https://nifi.apache.org/docs/nifi-docs/html/overview)되므로 그 자체를 작업별 OS 장애 격리와 동일시하지 않는다.

[Ray의 객체 저장소](https://docs.ray.io/en/latest/ray-core/objects/serialization.html)는 노드별 불변 객체와 참조 전달을 구현하며, 같은 노드의 NumPy 배열에 zero-copy 읽기를 제공한다. 일반 객체·형변환·원격 전송까지 무복사라는 뜻은 아니다. [객체 복구](https://docs.ray.io/en/latest/ray-core/fault_tolerance/objects.html)는 owner 생존과 task lineage 조건을 가지며, ray.put 객체와 owner 장애에는 복구 제한이 있다. 원천 조회 task를 재실행하는 방식으로 Eidos의 원천 재조회 없는 복구를 대신하지 않는다. [num_cpus·memory 요청](https://docs.ray.io/en/latest/ray-core/scheduling/resources.html)은 논리 admission이고, 별도 [Linux cgroup v2 격리](https://docs.ray.io/en/latest/ray-core/resource-isolation-with-cgroupv2.html)는 Ray system 자원을 보호하는 기능이다. [Windows 지원은 Beta](https://docs.ray.io/en/latest/ray-overview/installation.html)이며 다중 노드가 미검증이므로 현재 Windows 현장 코어의 기본 backend로 바로 채택하지 않는다.

[Apache Arrow IPC](https://arrow.apache.org/docs/python/ipc.html)는 호환되는 입력을 memory-map으로 읽을 때 데이터 버퍼 복사를 줄일 수 있다. 압축·endianness 변환 등은 [추가 할당](https://arrow.apache.org/docs/cpp/api/ipc.html)이 필요할 수 있고, C Data Interface는 프로세스 간 주소 전달 프로토콜을 대신하지 않는다. [DuckDB Parquet scan](https://duckdb.org/docs/current/data/parquet/overview)은 열 선택과 filter pushdown을 제공하므로 이미 확보한 원본의 파생 세그먼트를 필요한 만큼 읽는 엔진으로 활용한다.

Eidos가 직접 책임질 부분은 승인 수집 계약의 공유 범위, 원본과 커서의 영속 확정, source Governor, input manifest·pin·lease·게시, 전체 자원 예약과 OS 경계, 소비자별 진행·보존·공간 고갈 정책이다. 최초 구현부터 범용 분산 계산 엔진과 공유 메모리 allocator를 새로 만들지 않는다.

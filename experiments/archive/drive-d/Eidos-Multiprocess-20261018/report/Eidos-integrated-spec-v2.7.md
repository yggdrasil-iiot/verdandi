# Project Eidos 통합 기획 및 아키텍처 사양서

문서 버전 2.7 · 기준일 2026년 10월 19일 · 상태 Go 다중 프로세스 실측과 공유 원본 실행 설계 반영 · 언어 선정과 생산 배치 승인 보류

Eidos는 생산 운영의 허용 범위 안에서 파일과 DB 데이터를 확보하고, 확보한 원본을 기반으로 변환·조합·재처리를 수행하는 확장형 데이터 파이프라인이다. 이름 Eidos는 산업 데이터에 업무 의미가 부여된 형상을 추출한다는 기존 철학을 유지한다. 개발 목적은 판매가 아니라 현장별 반복 연계와 장애 복구의 부담을 줄이는 것이다.

첫 구현은 원샷 파일, 누적 로그, DB 수집과 로컬 원본 저장, 격리된 Rhai·DuckDB 작업, PostgreSQL·파일 목적지까지 포함한다. PLC·OPC UA·패킷·Kafka는 같은 계약을 사용하는 후속 확장이다. 본문의 MUST는 출시 통과 조건, SHOULD는 기본 운영 정책이다. 예시 수치는 실험실 시작값이며 현장 부하 시험으로 확정한다.

# 목적과 보장 계약

기존의 Zero Impact는 검증된 운영 예산 안에서 실행하고 조건을 벗어나면 감속·중단하는 Production First로 구체화한다. 단일 정적 바이너리와 모든 구형 OS 지원을 일괄 약속하지 않고, 오프라인 배포 묶음과 검증된 OS·드라이버 조합을 제공한다. 코어 언어 확정은 보류하며 C#·Go의 최소 프로토타입·다중 DB spill 실측과 Rust의 수집·원본 저장 GC 실측을 함께 평가하고, 레거시 Windows 연계는 필요한 경우 별도 C# Framework 어댑터로 분리한다. 언어 선정의 근거와 출시 검증 조건은 구현 언어 선정과 검증 절을 따른다. 자원 상한과 장애 격리는 언어가 아니라 OS 실행 경계로 확보한다. 논리 노드 수와 실행 프로세스 수를 분리하고, 확정 원본의 참조를 공유하는 제한된 worker pool과 합계 자원 예약을 적용한다.

| 계약 | 보장 시작점 | 필수 조건 |
| --- | --- | --- |
| 원천 보호 | 승인된 수집 프로파일의 실행 허가 | 조회 계획·공유 자원 예산·운영 지연 기준 검증 |
| 작업 격리 | OS 제한 적용 확인 후 작업 실행 | 프로세스별 제한과 전체 예약 예산 |
| 원천 재조회 없는 변환 복구 | 원본 배치 영속 확정 | 입력·코드·기준정보와 상태 보존 |
| 전달 복구 | 결과와 Outbox 영속 확정 | 목적지별 멱등 계약 |
| Backfill 회수 | 원천에 과거 데이터가 남아 있음 | 재생 가능한 소스와 회수 예산 |
| 재계산 재현성 | 입력 명세 확정 | 원본·스키마·코드·기준정보 버전 고정 |

2PC와 원천 쓰기는 사용하지 않는다. 영속 확정 전 읽기 구간은 재조회될 수 있다. 원천에 재생 수단이 없는 공백은 누락 상태로 표시한다. 여러 DB의 입력 범위 고정은 원천 간 동일 시점 트랜잭션을 의미하지 않는다.

# 구현 언어 선정과 검증

## 선정 결과

기준일 2026년 10월 17일. C#과 Go의 최소 수집·복구 시험에 이어, 두 PostgreSQL 인스턴스의 각 200만 행 조인과 디스크 spill·Backfill·Compaction 동시 실행을 조건별 3회 비교했다. 동시 조건에서 Go의 합산 RSS 중앙값은 더 낮았고 CPU 시간은 거의 같았다. 그러나 원천 운영 p99의 기존 기준은 두 언어 모두 0/3회 통과했으므로 동일 호스트 프로파일을 생산용으로 승인하지 않는다. 코어 언어는 확정하지 않고 C#·Go의 현장 드라이버·운영 예산·유지보수를 함께 검증한다. 공통 DuckDB의 연산 능력과 OS 격리를 언어 고유의 우위로 해석하지 않는다. 실측 부록과 첨부 소스에 조건·원자료·장애 결과를 보존한다. Docker 역할 분리 실측에서도 동시 수집·연산의 운영 기준은 3/3회 통과하지 못했다. 이 결과를 C#·Go의 언어 차이로 해석하지 않으며 생산 배치 승인과 언어 선정을 별도로 유지한다.

2026년 10월 18일 Rust·Go·C#의 수집·원본 저장 비교와 GC 계측을 추가했다. Rust의 메모리 이점은 확인됐지만 처리 시간·CPU의 일관된 우위는 나타나지 않았다. 외부 compiler 부하는 관측되지 않았으나 OS·Docker 배경 부하가 남아 완전 유휴 조건의 정밀 지연 우위로 해석하지 않는다. GC CPU의 추정·실측 범위와 원자료는 Rust Go C# 수집과 원본 저장 GC 실측 절을 따른다.

Windows 7 SP1·Server 2008 R2 SP1 또는 기존 .NET Framework·COM·OLE DB 전용 SDK가 필요한 소스에는 C# .NET Framework 4.8 기반 최소 어댑터를 별도 호환성 프로파일로 검토한다. 기존 승인 runtime·provider를 먼저 사용하고 생산 PC의 Framework·드라이버를 자동 설치·업그레이드하지 않는다. Framework 4.x는 in-place 갱신이므로 기존 생산 프로그램에 영향을 검증해야 한다. Framework 설치 가능, 공급자 공식 지원, 현장 실증은 각각 구분한다.

Go·C#·Rust의 파일·DB 수집과 원본·커서 트랜잭션은 프로세스 강제 종료 후 확정 커서 기반 재개를 통과했다. 코어 언어 선정과 별개로 COM·OLE DB·벤더 .NET SDK가 필요한 C# 어댑터는 독립 프로세스로 선택할 수 있다. Rust를 전체 코어 필수 언어로 확정하지 않으며 작게 유지할 수집·원본 저장, Rhai 실행 worker와 입증된 네이티브 병목의 후보로 유지한다. Rust의 조인·spill 동시 운영 SLA는 이번 범위 밖이다. 코어·어댑터·worker 언어는 독립적으로 선택한다.

## 실제 요구사항 비교

| 기준 | Rust | Go | C# |
| --- | --- | --- | --- |
| 현대 Windows·Linux | 일반 Windows MSVC 기준은 Windows 10·Server 2016 이상 | Go 1.21부터 Windows 10·Server 2016 이상 | .NET 10의 정확한 OS·버전·CPU 지원 표에 맞춤 |
| Windows 7·2008 R2 | win7 전용 Tier 3, std 사전 빌드 없음, 유지·의존 crate 검증 필요 | Go 1.20이 마지막 기본 지원선, 오래된 compiler·dependency 고정 부담 | 현대 .NET은 경로 아님; Framework 4.8 호환 경로가 있으나 OS 지원 종료·사전조건 검증 필요 |
| SQL Server 접근 | Tiberius 등 후보, 구형 TDS·TLS·인증 별도 검증 | Microsoft pure Go 드라이버 존재, 구형 SQL 로그인 이슈 문서화 | Microsoft.Data.SqlClient 기본; 레거시는 검증된 ADO.NET·ODBC·OLE DB 또는 vendor provider 별도 경로 |
| Access·COM·벤더 .NET SDK | FFI·COM 래핑과 ABI 관리 필요 | Windows API·COM 래핑, C ABI에는 cgo 또는 별도 shim | Framework용 managed SDK·COM·OLE DB 연계 경로를 활용하기 쉬움; 현대 .NET에 그대로 로드된다는 뜻은 아님 |
| 프로세스 격리 | OS 프로세스와 Job Objects·cgroups | 동일 | 동일; AppDomain·Task를 격리 경계로 사용하지 않음 |
| 메모리·CPU 상한 | GC 없어도 allocator·FFI·엔진 자원은 별도 제한 | GC·GOMEMLIMIT 조정과 OS 제한 병행 | GC 설정·HeapHardLimit과 OS 제한 병행 |
| 배포 | 네이티브 묶음, CRT·드라이버·DLL 의존성 검사 | pure Go 경로는 별도 Go runtime 설치 불필요, cgo 사용 시 native 빌드·배포 관리 | self-contained로 별도 .NET 설치 없이 현대 core 배포 가능; Framework bridge는 설치된 Framework 필요 |
| 유지보수 | 메모리 안전 이점, unsafe·FFI·Tier 3·native 빌드 경계 관리 | 코어 구조 단순화 후보, 지원 Go 버전 갱신·cgo 경계 관리 | 현대 runtime·Framework bridge 버전 분리, ADO.NET·Windows 진단 활용; runtime 포함 묶음 재배포 필요 |
| 대량 조인 | 언어 자체 대신 격리 DuckDB 등 엔진 사용 | 동일 | 동일 |

언어별 고정 RAM 수치·GC 지연 순위·처리량 순위는 규정하지 않는다. 동일 OS·입력·동기화 설정·프로세스 수·자원 상한과 의미가 같은 조회에서 측정하고 드라이버 내부 차이를 명시한다. 계측의 관측 비용과 CPU 지표의 추정·실측 범위를 구분하기 전에는 보편적 성능 순위로 사용하지 않는다. C#의 Windows 연계 편의와 Go의 배포 편의는 선택상 판단이며 현장 작업 시간 절감 수치로 주장하지 않는다.

## 구형 Windows와 원격 DB의 구분

수집 실행 OS, 원천 DB 버전, 드라이버 bitness, 인증·TLS, SDK runtime은 독립 축이다. Windows 7에 SQL Server 2008이 있다는 이유로 Eidos 코어도 그 PC에서 실행할 필요는 없다. 승인된 원격 접속이 가능하면 현대 게이트웨이에서 연결 시험을 먼저 수행한다. 구형 PC 내부 bridge는 로컬 파일·COM·전용 드라이버 때문에 실제로 필요한 경우에만 배치한다.

C# Framework 4.8의 Win7 SP1 실행 경로는 Microsoft 시스템 요구사항에 존재하지만 현재 OS 공식 지원이 유지된다는 의미는 아니다. .NET Framework 4.8.1을 Win7 대상으로 선택하지 않는다. 기존 Framework가 4.8 미만이면 자동 업그레이드하지 않고 별도 대상으로 빌드 가능한 API·provider 조합을 검증하거나 원격 수집으로 전환한다. XP·Server 2003은 첫 지원 범위에서 제외한다.

Rust 일반 타깃의 OS 하한과 win7 전용 타깃을 혼동하지 않는다. win7 MSVC는 Tier 3이고 std 사전 빌드가 없으며, 현재 문서는 maintainer의 private nightly 시험을 설명한다. Tier 1과 같은 배포·회귀 수준으로 간주하지 않는다. Go 1.20 고정도 새 라이브러리가 계속 호환된다고 보장하지 않는다. 현재 Microsoft Go SQL 드라이버 README는 Go 1.25 이상을 요구하므로 최신 드라이버와 Go 1.20을 그대로 결합할 수 없다.

## 드라이버와 ABI 계약

지원 표의 행은 language 하나가 아니라 OS build·CPU·runtime/toolchain·driver 버전·source DB patch·인증·TLS·연결 방식의 조합이다. probe는 연결 성공 외에 decimal·NULL·Unicode·binary·대형 값·타임아웃·취소 확인·재접속·배치 메모리를 시험한다. 어떤 언어에서도 단일 EXE가 구형 TDS·TNS·TLS·provider 등록·라이선스 문제를 자동 해결하지 않는다.

Jet는 64-bit provider가 없으므로 필요한 경우 x86 bridge를 사용한다. x64 core는 IPC로 x86 bridge와 통신하고 같은 프로세스에 x86 DLL을 로드하지 않는다. ACE·Oracle·벤더 SDK도 provider bitness와 runtime 지원을 별도로 고정한다. C#을 선택해도 설치되지 않은 provider가 생기는 것은 아니다.

현대 .NET SQL 코드는 Microsoft.Data.SqlClient를 우선한다. System.Data.SqlClient의 신규 표준 채택은 피하고 기존 Framework/provider가 필요한 bridge는 독립 호환성 예외로 기록한다. SQL Server 2000~2008 지원은 이 선택으로 자동 승인되지 않는다. Microsoft Go 드라이버의 SQL Server 2008·2008 R2 로그인 패치 조건과 Tiberius의 SQL Server 2005 tds73 조건도 같은 시험표에서 확인한다. 암호화를 끄는 설정을 일반적인 호환성 해결책으로 채택하지 않는다.

## 자원 제어와 GC

원천 DB 부하·취소 완료·락 지속 시간은 언어가 아니라 승인된 조회·드라이버·서버 동작으로 결정된다. 세 언어 모두 서버 취소 확인 전 resource_group 슬롯을 반환하지 않는다. 프로세스 kill이 원격 SQL의 즉시 종료를 뜻하지 않는다.

Rust는 GC가 없지만 allocation·OS page fault·native 함수 실행 시간의 상한을 자동 보장하지 않는다. Go GOMEMLIMIT은 soft limit이며, .NET HeapHardLimit은 GC heap과 bookkeeping 한도다. 둘 다 전체 RSS·native SQLite·driver buffer·DuckDB의 상한이 아니다. 모든 backend에 OS memory·CPU 제한과 전체 예약 예산을 적용한다.

Windows CPU rate control API의 하한은 Windows 8·Server 2012다. Rust·Go·C# 어느 언어도 같은 API로 Win7 CPU 하드 캡을 만들 수 없다. Win7 bridge는 작은 배치·낮은 동시성·감시·중단 계약으로 한정하며 heavy worker를 금지한다. bridge도 현장 영향 기준을 못 맞추면 해당 로컬 프로파일을 승인하지 않는다.

C# worker에는 전체 메모리 예산 아래 GC 여유를 남기고, GC mode와 heap 설정을 실측으로 확정한다. Native AOT는 GC 제거 수단이 아니다. Rust·Go·C# managed 코어의 스레드 수나 비동기 작업 수를 늘리는 것으로 프로세스 격리를 대체하지 않는다.

## 배포와 유지보수 정책

현대 C# core는 .NET 10 LTS의 검증된 patch와 RID별 self-contained 디렉터리 묶음을 기본으로 한다. single-file·trimming·Native AOT는 기본 필수가 아니다. self-contained에도 OS native 전제조건과 driver DLL이 남을 수 있으므로 깨끗한 offline VM에서 점검한다. runtime 보안 수정은 묶음 재빌드·서명·회귀·배포로 반영한다. 현재 .NET 10 지원 종료일은 2028년 11월 14일이며 이보다 앞서 업그레이드 회귀를 계획한다.

단일 파일 publish는 가능한 옵션이지만 native 라이브러리를 별도 파일로 두거나 실행 시 추출할 수 있다. Native AOT는 동적 assembly 로딩·런타임 코드 생성·C++/CLI·기본 COM 등에 제한이 있으므로 벤더 adapter의 기본 배포 방식으로 강제하지 않는다. 언어를 바꾸는 대신 OS·SDK별 adapter 프로세스 묶음을 분리한다.

Go 대안은 CGO_ENABLED=0 경로와 SQLite 등 native 의존 경로를 구분한다. cgo는 교차 빌드에서 기본 비활성이고 해당 C toolchain이 필요하다. pure Go SQLite 대안을 사용할 경우 원본 확정·정전·타입·라이선스 시험을 동일 적용한다. Go는 두 개의 더 새로운 major가 나오면 기존 major 지원이 끝나므로 오래된 compiler를 core 기본으로 고정하지 않는다.

Rust는 CRT 정적 링크 선택과 crate의 native 의존성을 점검하고, Win7 custom std·ABI·SDK까지 재현 가능한 빌드에 포함한다. 전체 core를 Rust로 전환하는 결정은 구체적 병목과 유지 비용 자료가 있을 때만 재검토한다.

C# 현대 core와 Framework bridge는 IPC 메시지·fixture·업무 타입 의미를 공유하되 runtime별 프로젝트·provider dependency·진단 도구는 분리한다. .NET 10 assembly와 Framework 전용 assembly를 상호 직접 로드할 수 있다고 가정하지 않는다. 진단 패키지는 현대 .NET counters·trace·dump와 Framework/Windows용 별도 dump 도구를 구분하고 생산 시간대 수집 부하도 제한한다.

기존 Rhai 요구를 유지하는 첫 구현은 최소 Rust Rhai worker를 별도 프로세스로 제공한다. 이것은 core Rust 의무와 무관한 engine binding 선택이다. Rust build·SBOM·회귀 비용을 포함하고, 해당 비용이 이득보다 크면 UDF backend 선정 자체를 별도 변경안으로 재검토한다. DuckDB도 언어별 embedded 연결보다 독립 worker 경계를 유지한다.

## 언어 선정의 출시 검증

다음 기준은 출시 선정의 합격 조건이다. 현재 상태는 C#·Go 최소 수집·복구 및 다중 DB spill 조인·동시 유지관리 실측 완료, 언어 확정 보류다. 같은 호스트 동시 부하와 Docker 논리 역할 분리의 동시 수집·연산 프로파일은 기존 원천 운영 p99 기준을 3/3회 통과하지 못했다. 이번 단기 프로토타입 결과는 아래 L01~L08 및 F01~F24 전체 통과, 30분 교차 부하·100회 장애·전원 차단 검증을 대신하지 않는다.

| ID | 시험 | 통과 조건 |
| --- | --- | --- |
| L01 | Win11·Server2019·Ubuntu24.04 깨끗한 offline VM 배포 | 인터넷·SDK·global .NET 설치 없이 core 시작, 누락 DLL·추출 권한 오류 0건 |
| L02 | Win7 SP1·2008R2 SP1 bridge와 x86 provider | 선언한 사전조건에서 연결·타입·IPC 시험 통과, 기존 runtime·provider 자동 변경 0건; 실패 조합은 지원 제외 |
| L03 | 세 언어 공통 OS 격리 probe | 동일 제한에서 폭주 child만 종료, core 생존, 이전 세대 commit 0건; Win7 미지원 CPU hard cap을 지원으로 보고하지 않음 |
| L04 | driver matrix·취소 무응답 | 타입 roundtrip 일치, 취소 미확인 슬롯 유지, 지원 안 되는 DB patch를 승인하지 않음 |
| L05 | core 부하·GC·상주 자원 | 기존 F 운영 SLA·자원 예산 충족, idle 및 부하 시 전체 process tree RSS·CPU·GC pause·fsync p99 기록 |
| L06 | 72시간 soak와 전원·OOM | 기존 F01~F24 필수 불변식 유지, 지속적 누수·원본 재조회 없는 복구 범위 검증 |
| L07 | runtime·driver patch 갱신과 rollback | 기존 manifest·cursor·원본 재생 유지, 미지원 schema downgrade 금지, 이전 실행 복귀 가능 |
| L08 | 후보 언어의 자원·배포 기준 비교 | 동일 protocol·입력·저장 동기화·프로세스 수·자원 상한에서 비교하고 driver 내부 차이·GC 계측 범위를 명시, code·build·운영 비용을 포함해 결정 |

RSS의 idle 수치만으로 언어를 선정하지 않는다. adapter·Store·Supervisor·UDF worker를 합친 전체 process tree와 runtime GC·native allocation·임시 파일·추출 크기를 비교한다. OS별 private·commit 지표와 공유 페이지 중복을 함께 기록하며 RSS만으로 실제 물리 메모리를 단순 합산하지 않는다. 현장 담당자의 언어 숙련도는 현재 미확인이며 특정 팀의 C# 생산성을 사실로 가정하지 않는다. 그 정보가 확인되면 유지보수 평가를 갱신한다.

## 검증 근거

[Go Windows 지원 변경](https://go.dev/doc/go1.20) · [Go 지원 정책](https://go.dev/doc/devel/release) · [Go GC와 soft memory limit](https://go.dev/doc/gc-guide) · [cgo 교차 빌드](https://go.dev/cmd/cgo/) · [Microsoft Go SQL 드라이버](https://github.com/microsoft/go-mssqldb)

[Rust 일반 Windows MSVC](https://doc.rust-lang.org/stable/rustc/platform-support/windows-msvc.html) · [Rust Windows 7 MSVC](https://doc.rust-lang.org/stable/rustc/platform-support/win7-windows-msvc.html) · [Tiberius API](https://docs.rs/tiberius/latest/tiberius/)

[.NET 10 OS 표](https://github.com/dotnet/core/blob/main/release-notes/10.0/supported-os.md) · [.NET 지원 정책](https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core) · [Framework 시스템 요구사항](https://learn.microsoft.com/en-us/dotnet/framework/get-started/system-requirements) · [단일 파일 배포](https://learn.microsoft.com/en-us/dotnet/core/deploying/single-file/) · [Native AOT 제한](https://learn.microsoft.com/en-us/dotnet/core/deploying/native-aot/) · [.NET GC 설정](https://learn.microsoft.com/en-us/dotnet/core/runtime-config/garbage-collector)

[SQL 드라이버와 Jet bitness](https://learn.microsoft.com/en-us/sql/connect/connect-history) · [System.Data.SqlClient 안내](https://learn.microsoft.com/dotnet/api/system.data.sqlclient) · [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) · [CPU rate control API](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_cpu_rate_control_information)

지원 표는 변경될 수 있으므로 실제 배포에는 toolchain·runtime·driver 버전과 검증 날짜·원본 문서 revision을 고정한다.

# 첫 구현 범위와 호환성

| 항목 | 첫 구현 필수 | 후속 확장 |
| --- | --- | --- |
| 파일 | 로컬·승인된 SMB 원샷 파일, 완료 마커·안정성 확인, 누적 로그 회전·잘림 감지 | 벤더 전용 파일·FTP·SFTP |
| DB | PostgreSQL와 SQL Server 읽기 어댑터, 명시적 키 범위, 증분·Backfill | Oracle·Access·CDC |
| 데이터 처리 | 인코딩 지정, 헤더 시작행 지정 CSV, JSON·행 로그, Rhai, DuckDB 배치 조인 | 복잡한 다중 구역 포맷·Flink |
| 목적지 | PostgreSQL 조건부 Upsert, 원자적 결과 파일 게시 | Kafka·MQTT·HTTP |
| 운영 | 프로세스 격리, 예산·감속·중단, Coverage Ledger, Replay·Compaction·GC | 다중 게이트웨이 분산 조정 |

PostgreSQL 17, SQL Server 2019·2022를 기준 통합 시험 대상으로 둔다. 원 기획의 SQL Server 2000~2008·Oracle 9i/10g·Access는 독립 호환성 프로파일로 관리한다. SQL Server 2008 R2 실장비 검증은 초기 현장 확장의 우선 대상이며, 드라이버·TLS·인증·취소·타입 변환 시험을 통과하기 전에는 지원 목록에 넣지 않는다.

현대 C# .NET 10 core의 기준 실행 환경은 Linux Ubuntu 24.04 및 공식 runtime 지원 범위의 Windows 11·Server 2019 이상 조합이다. 정확한 OS build·CPU·runtime patch를 배포 지원표에 고정한다. 구형 Windows는 별도 최소 어댑터 프로파일이며 현대 core의 실행 대상으로 묶지 않는다. CPU 하드 캡 등 필수 기능이 없는 OS에서는 무거운 작업을 외부 연산 호스트로 배치한다. 현장 설치에 Docker·온라인 패키지 설치를 요구하지 않는다. 시뮬레이터의 Docker Compose는 개발 편의 옵션이다.

# 배포 구조와 프로세스 책임

기본 배포는 생산 원천 호스트, 수집·원본 저장 게이트웨이, 조인·Compaction 연산 호스트의 세 역할로 구성한다. 생산 호스트에는 heavy worker·spill·Compaction을 두지 않는다. 설비 내부 bridge는 로컬 접근이 필요한 수집·전달에 한정한다. 게이트웨이와 연산 호스트는 CPU 예약과 저장 경로를 분리하며, 연산 scratch가 생산 DB의 물리 저장장치와 경합하지 않도록 배치한다. Docker Desktop 단일 PC의 역할 분리 시험은 배치 정책의 단기 근거이며 물리 호스트 장애 격리 인증으로 사용하지 않는다. 같은 호스트 배치는 승인된 현장 지연·공간·공유 자원 프로파일을 통과해야 한다. 별도 연산 배치에도 원천 조회 예산은 필요하다.

```mermaid
flowchart LR
 subgraph S["생산 원천 호스트"]
 DB["DB · 파일 · 장치"]
 end
 subgraph G["수집과 원본 게이트웨이"]
 A["소스별 어댑터 프로세스"]
 GV["Governor · Live와 Backfill 통합 예산"]
 CS["Capture Store · 원본과 커서 확정"]
 TX["불변 세그먼트 전달 · ACK와 재시도"]
 end
 subgraph H["연산 호스트"]
 RS["수신 원본 Store · checksum과 receipt"]
 W["격리 worker · 조인과 spill"]
 CP["격리 Compaction · 세대 검증"]
 O["결과 Store · lease 검사 · Outbox"]
 end
 DB --> A --> CS --> TX --> RS
 GV -. 허가 .-> A
 RS --> W --> O
 RS --> CP
 TX -. 영속 ACK 전 원본 보존 .-> CS
 O --> K["목적지 전달 어댑터"]
```

| 프로세스 | 배치와 책임 | 소유 권한과 장애 영향 |
| --- | --- | --- |
| Supervisor | 호스트별 OS 제한 적용·자식 수명·재시작·고아 회수 | 업무 데이터 변환 금지, 하위 실행 경계별 종료 |
| Source Governor | 게이트웨이에서 원천별 Live·Backfill 통합 읽기 허가·취소 확인 | 그룹별 단일 소유자, 제어 중단 시 새 읽기 금지 |
| Job Scheduler | 논리 그래프 실행계획·제한된 worker pool·합계 자원 예약·Replay·Compaction·작업 lease | 예약 또는 입력 pin 미확보 시 시작 거부 |
| Capture Store | 게이트웨이 단일 writer, 원본·Coverage·source_cursor와 전달 대기 확정 | source_cursor 소유, 중단 시 새 수집 중단 |
| Source Adapter | 발견·제한된 읽기·타입 보존·원본 제출·취소 | 자기 원천 읽기 계정, driver·권한·장애 범위별 runner와 실행 슬롯 제한; 승인된 그룹 안에서 다중화 |
| Segment Relay | 확정 세그먼트·manifest 전송, checksum·ACK·동일 정체성 재시도 | 승인 수신 endpoint만 접근, 원천 재조회·원본 임의 삭제 금지 |
| Receiver와 Result Store | 연산 호스트 단일 writer, 불변 객체 참조·receipt·소비자 checkpoint·pin·job·generation·결과·Outbox 확정 | source_cursor 변경 금지, 현재 attempt·lease만 게시 |
| Transform Worker | 고정 입력 파싱·변환·조인·spill·결과 staging | 원본 read-only, 원천·목적지 자격증명 없음 |
| Sink Adapter | 결과 Outbox 전달·목적지별 중복과 버전 처리 | 자기 목적지 계정만 보유 |
| Compactor | 연산 호스트에서 세그먼트 재구성·검증·세대 교체 요청 | 원본 삭제 금지, 회수는 해당 Store만 수행 |

첫 구현은 store_id별 한 활성 Store와 한 writer만 허용하며, source resource_group별 하나의 Governor가 Live·Backfill의 읽기 예산을 소유한다. 게이트웨이의 source_cursor는 게이트웨이 원본 확정으로 전진한다. 연산 호스트의 수신 Store는 별도 store_id·receipt·generation·job ledger를 가지며 원천 커서를 변경하지 않는다. 하나의 SQLite WAL 파일을 두 호스트가 공유하지 않는다. 같은 원천을 읽는 여러 어댑터는 동일 Governor를 거치며, 독립 게이트웨이가 각자 전체 예산을 발급하는 구성은 금지한다.

Capture Store는 고의로 좁힌 직렬화 지점이다. 변환 엔진을 내장하지 않으며 프로토콜 드라이버를 로드하지 않는다. 처리량이 한 Store의 검증 상한을 넘으면 원천 그룹별 Store로 분리한다.

# 수집 어댑터 계약

어댑터는 코어에 로드하는 플러그인 DLL이 아니라 독립 실행 프로세스다. 로컬 연결은 Windows named pipe 또는 Unix domain socket을 사용하고, 원격 연결은 인증된 스트리밍 RPC를 사용한다. 계약은 Protobuf 등의 버전 있는 메시지로 정의한다. 파괴적 변경은 protocol_major를 올리고 호환하지 않는 어댑터는 실행하지 않는다.

| 메시지 | 필수 필드와 동작 |
| --- | --- |
| Hello | protocol_major, adapter_build, source_id, capabilities, cursor_schema |
| Describe | pause·cancel·replay·ordering·completion·snapshot 능력, 보존 범위 |
| GrantRead | grant_id, source_epoch, resource_group, lane, cursor_before, range, deadline, row·byte 상한, 예약 토큰 |
| SubmitBegin | request_id, grant_id, 예상 크기, 원본 형식·스키마·커서 해석 버전 |
| SubmitChunk | 연속 chunk_index, 길이 제한, checksum; 메모리 큐에 전체 입력 적재 금지 |
| SubmitSeal | 전체 checksum, cursor_after, coverage_evidence, completion 상태 |
| CommitAck | batch_id, capture_seq, cursor_version, durable=true |
| Pause와 Cancel | 새 읽기 중단, 실행 중 취소 결과와 남은 요청 보고 |
| ReportGap | 범위·원인·재생 가능성·근거 |
| Health | 활성 요청, 마지막 영속 확정, 최근 오류, 취소 지연 |

source_epoch는 소스 소유권 세대이며 프로세스 재시작 때 감독자가 발급한다. Commit에는 현재 세대와 cursor_version 비교가 필요하다. 이전 세대의 늦은 제출은 거부한다. 단, 재전송된 동일 request_id의 확정 결과 조회는 반환할 수 있다.

request_id는 읽기 시도 전에 Store에 예약하며, ACK가 유실되면 재조회 전에 CommitStatus(request_id)를 확인한다. 확정된 제출은 같은 batch_id를 반환하고, 같은 request_id의 다른 내용은 충돌 오류로 격리한다. 크기 초과·만료·중단된 제출은 커서를 전진시키지 않는다.

재시도는 시간 제한이 있는 지수 backoff와 jitter를 사용한다. 기본 1초·2초·4초, 이후 최대 60초다. 영구 오류는 무한 재시도하지 않는다. 감독자는 이전 소스 요청의 종료를 확인하기 전 대체 어댑터에 새 읽기 허가를 주지 않는다. 취소 확인 불가 상태는 CANCEL_UNCONFIRMED로 유지한다.

# 원본과 커서 저장 구조

capture.db는 SQLite WAL 모드와 synchronous=FULL을 사용하는 로컬 메타데이터 저장소다. 네트워크 공유에 SQLite WAL DB를 놓지 않는다. 설정 적용 후 실제 PRAGMA 값을 읽어 검증한다. 파일시스템과 저장 장치의 동기화 계약은 플랫폼 인수 시험에 포함한다.

| 논리 테이블 | 주요 필드와 제약 |
| --- | --- |
| sources | source_id PK, adapter_kind, source_epoch, resource_group, cursor_schema, status |
| cursors | source_id·lane PK, cursor_version, opaque_cursor, updated_capture_seq |
| capture_requests | request_id PK, grant_id, source_epoch, reservation, status, committed_batch_id |
| segments | segment_id PK, generation, relative_path, bytes, checksum, state |
| batches | batch_id PK, source_id, source_epoch, source_position, capture_seq, segment_id·offset·length 또는 inline_payload, checksum, schema_version, completion |
| coverage | coverage_id PK, source_id, lane, logical_range, cursor_schema, evidence, status |
| jobs | job_id PK, input_manifest_hash, code_hash, schema_hash, lookup_hash, state, lease_epoch, deadline |
| job_inputs와 pins | job_id·batch_id 또는 manifest_id, pin_reason, release_condition |
| outputs와 outbox | output_id PK, artifact_checksum, publication_version, sink_id, delivery_state, attempt |
| gaps와 quarantine | gap_id, 원인·범위·복구 가능성, 입력 참조·보류 이유 |
| compaction_plans | plan_id, old_generation, new_generation, input 목록, 검증 결과, state |

capture_seq는 Store 내부 확정 순번이며 원천 PK·이벤트 시각·업무 최신성을 대신하지 않는다. source_position은 원천 발생을 식별한다. batch_id는 전송 단위의 정체성, event_id는 원천 레코드 발생의 정체성이다. 내용 해시만으로 별개의 동일 측정을 중복 제거하지 않는다. DB 겹침 읽기의 event_id는 source_id·원천 고유 키·변경 버전으로 만들고, 불변 append는 키만으로 발생을 식별한다. 변경 버전 없이 같은 키의 수정이 가능한 프로파일은 payload hash로 관측 버전을 구분하되 모든 중간 변경을 수집했다고 주장하지 않는다. source_position·event_id의 유일성 검사는 커서 확정과 같은 트랜잭션에서 수행한다.

DB 원본은 컬럼명·타입·NULL·정밀도·타임존·바이너리를 보존한 타입 있는 행과 스키마로 기록한다. 파일 원본은 바이트를 보존하며 인코딩·파싱 규칙은 별도 버전으로 기록한다. CRC 등 전송 검사는 충돌 방지용 식별 해시와 구분한다.

소형 원본은 1 MiB 이하 inline_payload로 시작한다. 큰 입력은 최대 64 MiB 불변 세그먼트 또는 스트리밍 파일 조각으로 저장한다. 이 수치는 설정값이며 원샷 파일은 여러 조각을 하나의 완성 manifest로 묶는다. 원샷 파일 전체 완료 전에는 업무 작업에 공개하지 않는다.

# 영속 확정과 복구 순서

소형 입력은 하나의 SQLite 트랜잭션에서 원본 배치·Coverage·커서를 확정한다. 큰 입력은 다음 순서를 MUST 준수한다.

1. 제출 예약과 cursor_before를 확인하고 staging 파일에 제한된 크기로 쓴다.

2. 세그먼트 길이·전체 checksum을 검증하고 파일을 동기화한다.

3. 같은 볼륨의 최종 파일명으로 게시하고, 해당 플랫폼의 파일·디렉터리 내구성 절차를 완료한다.

4. SQLite 트랜잭션에서 batches·segments·coverage·cursor를 함께 확정한다. cursor_version과 source_epoch가 바뀌었으면 전진시키지 않는다.

5. CommitAck를 반환한다. ACK는 영속 확정 이후에만 보낸다.

재시작은 메타데이터가 참조한 세그먼트를 검증하고 활성 generation을 복구한다. 참조 없는 게시 파일·staging 파일은 유예기간 후 회수한다. 참조한 파일이 없거나 checksum이 다르면 해당 입력을 CORRUPT로 격리하고 자동 성공·자동 GC하지 않는다. inline 입력은 SQLite integrity 검사와 행 checksum으로 검증한다.

ACK 전 원천 읽기 자체까지 원자적으로 묶지 않는다. 이미 확정된 입력은 재조회 없이 복원하고, 미확정 범위만 소스의 재개 계약에 따라 다시 읽는다. 변환 실패와 전달 실패는 수집 커서를 뒤로 돌리지 않는다.

로컬 에이전트→게이트웨이 전달도 같은 request_id와 확정 ACK를 사용한다. 게이트웨이의 영속 보관을 확인하기 전 로컬 원본을 삭제하지 않는다. 게이트웨이의 별도 보존 정책이 이후 재처리를 책임진다.

# 파일 수집 상세

## 원샷 파일

완료 판단 우선순위는 명시적 완료 마커, 승인된 파일 게시 규칙, 안정성 관측 순이다. 기본 안정성 관측은 1초 간격 3회 크기·수정시각 동일이며 300ms는 완료 보장이 아니다. writer가 중간에 오래 멈출 수 있는 형식은 footer·예상 길이·건수 같은 추가 검증이 필요하다. 완료 계약이 없는 파일은 완료 추정 모드임을 표시한다.

파일 open은 생산 writer와 호환되는 읽기 공유 모드로 시도하고 실패 시 backoff한다. 생산 파일에 독점 락을 요구하지 않는다. 복사 전후 파일 식별자·크기·수정시각을 비교하고, 읽는 동안 변경되면 제출을 폐기한다. 안정성만으로 원자적 스냅샷을 만들 수 없는 생산자는 완료 마커 프로파일을 사용해야 한다.

파일 발생 식별은 volume·file_id와 파일 세대, discovery_id를 결합한다. 파일 ID를 신뢰할 수 없는 SMB에서는 경로·게시 메타데이터·생산자 ID 규칙을 명시한다. 같은 바이트의 두 다른 파일은 두 발생으로 유지한다.

post_action 기본은 none이다. archive move는 파일 전체 원본 확정과 검사 완료 후 별도 작업으로 수행한다. 같은 볼륨 rename만 원자적 이동으로 취급한다. 볼륨 간 이동은 복사·검증·목적지 확정·원본 삭제 단계로 수행하며, 원본 삭제는 설정에서 명시적으로 켠 경우만 허용한다. archive 실패가 재수집·중복 이벤트를 만들지 않도록 파일 처리 ledger를 유지한다.

## 누적 로그

커서는 file_identity·generation·byte_offset·framing_version이다. CRLF·개행·길이 프레임 규칙별 완성 레코드 경계까지만 커서를 확정한다. 미완성 꼬리는 최대 길이와 보관 한도를 둔다. raw 바이트 위치로 진행하고 문자 길이를 바이트 위치로 사용하지 않는다.

rename rotation은 기존 열린 파일을 마저 읽고 새 파일 세대로 전환한다. copytruncate는 크기 감소·교체 증거를 감지해 새 세대를 만들며, truncate 사이 잃은 바이트를 확정할 수 없으면 gap을 기록한다. 파일 감시 이벤트는 힌트로 사용하고 주기적인 제한된 디렉터리 스캔으로 누락을 보완한다. Backfill은 보존된 파일·회전 로그가 남아 있는 범위에서만 실행한다.

# DB 수집 상세

첫 구현은 승인된 테이블·컬럼·필터와 준비된 쿼리 템플릿만 실행한다. source 계정은 SELECT 최소 권한을 사용하며 DDL·DML·관리 저장 프로시저 실행을 허용하지 않는다. NOLOCK은 기본값이 아니며 정합성을 포기하는 별도 프로파일에서만 명시적으로 허용한다.

| 프로파일 | 커서와 완료 계약 | 첫 구현 정책 |
| --- | --- | --- |
| 불변 append | 고유 정렬 키와 커밋 가시성 계약 | 기본 지원 |
| 시간 기반 수정 감지 | 수정시각·고유 키, 지연 상한·겹침 재조회 | 조건부 지원 |
| 키 범위 snapshot | 고정 키 경계와 소스별 일관성 계약 | 초기 적재·Backfill |
| 식별자·변경 기준 없음 | 정확한 증분 계약 없음 | 수동·예약 snapshot만, 실시간 완전성 주장 금지 |

IDENTITY·sequence 증가가 커밋 순서를 보장하지 않는다. append 프로파일은 생산자 직렬 커밋 계약을 검증하거나, 최대 미완료 트랜잭션·지연 기록을 포괄하는 겹침 범위와 주기적 범위 재대사를 설정해야 한다. 지연 상한이 없으면 무손실 append 증분 프로파일을 승인하지 않는다. 수정시각만 있는 커서는 동률을 고유 키로 해소하며, 늦은 수정·삭제 감지는 별도 계약으로 관리한다.

keyset 조회는 WHERE key > cursor와 ORDER BY key, 배치 상한을 사용하고 OFFSET 기반 전체 재스캔을 기본으로 사용하지 않는다. 복합 키는 사전식 비교와 정확한 타입을 유지한다. 조회 계획에 적절한 접근 경로가 없으면 부하 시험 전 자동 실행하지 않는다. Fetch Size와 결과 파일 분할은 원천 스캔 비용의 상한이 아니다.

초기 기준은 resource_group별 Live·Backfill 합계 활성 SQL 1개, 한 배치 최대 100행 또는 1 MiB 중 먼저 도달하는 한도, 읽기 시작 간 최소 200ms다. 느린 배치 뒤에 지연된 허가를 몰아서 실행하지 않는다. 행 기준 이론상 최대는 원천당 500행/초이며 driver_fetch와 서버 쿼리 범위 제한을 각각 적용한다. 고정 속도 수집의 이전 Docker 시험은 동시 운영 기준을 충족하지 못했다. 이전 실제 Governor 시험은 전체 운영 기준 off 1/3회·on 2/3회였다. 최신 원인 분리 후 교차 시험에서는 기존·수정 Governor 모두 같은 첫 93초 기준을 3/3회 통과했지만, 공통 배치·실행 환경의 상태가 달라 이전 실패 해결 효과는 식별되지 않았으며 생산 승인은 보류한다. 정상 상태 100행·200ms에서 감속·중단하면 실측 평균은 원천당 약 169~296행/초였다. 1 MiB 검사는 materialize 후 적용한 시험용 제한으로 대형 행의 스트리밍 메모리 상한·동적 fanout은 별도 검증 대상이다. 1초 query timeout은 취소 요청 목표이며 서버 종료 보장은 아니다. DB별 lock timeout·statement 제한과 취소 확인을 별도로 적용한다.

소스의 오래 지속되는 트랜잭션을 Backfill 전체 동안 유지하지 않는다. 여러 DB의 결과는 소스별 확정 manifest로 결합하고, 전역 동일 시점 snapshot을 선언하지 않는다. 정확한 snapshot이 필요한 소스는 DB가 제공하는 일관성·복제 기능을 사용하고 그 부하를 별도로 승인한다.

# 부하 제어와 실행 예산

Governor는 DB 인스턴스·파일 서버·장치 통신 경로별 resource_group 예산을 관리한다. 허가는 한 배치·한 요청 단위이며 source_epoch·만료시각·저장 예약에 묶인다. 제어 연결이 끊기면 새 허가를 발급하지 않고 진행 중 허가는 만료·취소한다. 서버 취소가 확인되지 않으면 동시성 슬롯을 반환하지 않는다.

| 상태 | 진입 예시 | 동작 |
| --- | --- | --- |
| NORMAL | 운영 지연·자원·공간 기준 충족 | Live 우선, 허용된 Backfill·Compaction |
| DEGRADED | 1초 샘플 3회 임계치 초과 | Backfill·Compaction 중단, 새 읽기 감속 |
| PAUSED | 생산 응답 SLA 초과 또는 취소 미확인 | 새 원천 읽기 금지, 기존 요청 취소 |
| STORAGE_PRESSURE | 예약 제외 가용 공간 임계 도달 | 무거운 작업 중단, 안전한 GC만 |
| RECOVERING | 연속 30초 정상 | 한 단계씩 예산 복구, 반복 이상 시 재중단 |

제어 상태와 운영 관측 상태 HEALTHY·VIOLATED·UNKNOWN을 분리한다. PAUSED는 새 허가가 중단됐다는 뜻이며 운영 SLO 회복을 뜻하지 않는다. 새 수집과 연산이 없는 동안 위반이 계속되면 원천 커밋 경로·공유 환경 이상으로 분류하고 자동 증속을 금지한다. 수집 시작·종료, checkpoint·flush, 세대 교체와 GC도 같은 자원 예산과 운영 시험에 포함한다. 아래 Governor 실측의 2·4·6초 복구는 POC 설정이며 이 표의 출시 안정 관찰 조건을 대체하지 않는다.

원천 health 계약에는 source_group·capability·관측 시각·집계 창·지표 유효성·원시 유지관리 관측·압력 경보를 포함한다. PostgreSQL WAL timing 같은 driver별 지표는 capability에 따라 사용하며 NOT_APPLICABLE과 결측 UNKNOWN을 구분한다. 유지관리 존재만으로 중단하지 않고 관측된 운영·WAL 압력과 결합한다. 최신 PoC의 WAL 4.5/7ms, 유지관리 동반 3.5ms, health 만료 2초, 직렬 연산과 15초 drain은 후보 프로파일이다. 같은 C·D 분리와 memory IPC를 사용한 기존·수정 구성 모두 3/3회 통과했고 수정본은 수집량이 약 23~40% 줄었으므로, 추가 제어를 제품 기본값으로 무조건 승격하지 않는다. 계산 종료와 scratch 삭제·GC 완료를 구분하고, 제품 GC는 예약 공간과 별도 유지관리 예산으로 제어한다.

실험실 시작 임계치는 host CPU 65%·3회이며, 현장에서는 생산 응답 지연과 디스크 지연을 우선한다. 1초 샘플링 지표의 제어 반응 목표는 상태 전이 확정 후 2초 안 새 허가 중단이다. 이전에 발생한 원천 부하는 취소할 수 없으므로 쿼리 승인과 상한이 1차 보호다.

변환 작업별 memory hard limit 예시 512 MiB, CPU 0.5 core 상당, scratch 2 GiB, wall time 60초를 설정한다. DuckDB 내부 memory_limit은 OS 한도보다 낮게 두고 threads·max_temp_directory_size를 별도로 설정한다. 개별 합계 외에 호스트 전체 메모리·CPU·scratch 예약을 검사한다. 수집·Store용 예약과 OS 여유를 빼고 남은 자원만 작업에 배분한다.

OS 제한은 실제 적용 결과를 조회해 확인한다. Linux cgroups·Windows Job Objects를 활용한다. 하드 제한 미지원 플랫폼에서는 heavy worker를 실행하지 않는다. 단일 프로세스의 여러 스레드·논리 노드·프로세서 그룹은 격리 경계로 인정하지 않는다.

# 변환과 다중 소스 조합

작업 입력 manifest에는 batch_id 목록 또는 불변 manifest 참조, 원본 checksum, parser·UDF·출력 스키마 버전, 기준정보 snapshot, 분할 함수와 키 규칙을 포함한다. job_id는 이 명세와 논리 재계산 세대의 해시로 결정하고 재시도에서는 유지한다.

파싱·Rhai·DuckDB는 작업별 프로세스로 실행한다. Rhai에는 연산 수·문자열·배열·호출 깊이 제한을 적용하며 네트워크·파일 쓰기 같은 host 함수를 기본 노출하지 않는다. 업무 계산에 사용하는 현재 시각·난수는 입력으로 고정하고, 실제 실행 시각은 감사 메타데이터에만 둔다. 버전이 고정된 기준정보를 캐시에 올리며 LRU eviction이 조회 의미를 바꾸지 않게 불변 snapshot에서 재로딩한다.

DB A 생산 이력·파일 B 검사 결과·DB C 기준정보는 소스별 범위와 품목·lot·설비 키 규칙으로 결합한다. 누락 상대 입력은 WAITING_INPUT 상태로 유지하거나 명시된 부분 결과 정책을 적용한다. 지연 허용기간 만료는 COMPLETE가 아니라 INCOMPLETE로 표시한다.

큰 입력은 같은 hash partition 함수로 양쪽을 나누고, 키 쏠림과 다대다 fanout을 감시한다. 출력 행·바이트·시간 상한 초과 시 해당 분할만 실패 처리한다. 하나의 hot key를 단순히 자르면 조인 의미가 깨지므로 별도 외부 정렬·전용 큰 작업 또는 제한 오류로 처리한다.

상태 전이는 PLANNED → PINNED → RUNNING → OUTPUT_STAGED → COMMITTED다. RUNNING 실패는 RETRY_WAIT 또는 QUARANTINED로 전환한다. pin은 job 지속 상태에 연결하며 lease 만료만으로 해제하지 않는다. 재시도 횟수 초과 시 원본을 보류하고 운영자가 원인 수정·범위 제외·재실행 중 하나를 기록한다.

작업자는 원본과 코드에 읽기 권한만 가지며 원천·목적지 계정이 없다. 출력 checksum 검증 뒤 Store가 현재 lease_epoch와 입력 명세를 확인하여 결과·Outbox를 확정한다. 만료된 작업자의 결과는 게시하지 않는다.

# 목적지 전달과 결과 버전

PostgreSQL sink는 output_id 중복 방지와 엔터티별 publication_version 조건부 Upsert를 하나의 목적지 트랜잭션에서 수행한다. publication_version은 업무 최신성 규칙과 재계산 세대를 반영하며 단순 완료 시각을 사용하지 않는다. 이전 Backfill·늦은 작업 결과가 새 상태를 덮어쓰지 않아야 한다.

첫 구현의 엔터티별 비교 키는 pipeline_generation과 도메인 entity_revision의 순서쌍이다. entity_revision은 승인된 원천 변경 버전 또는 업무 순번이며 capture_seq를 임의 대체값으로 사용하지 않는다. 비교 가능한 업무 버전이 없는 전체 snapshot 재계산은 별도 dataset_generation에 적재하고 완결성 검사 후 활성 포인터를 CAS로 전환한다. 실행 시작 시 고정된 generation을 사용하므로 과거 작업이 늦게 완료돼도 새 세대를 덮어쓰지 못한다. 동일 entity_revision의 서로 다른 payload는 마지막 도착 우선으로 처리하지 않고 충돌로 격리한다.

파일 sink는 목적지 볼륨 내 임시 파일에 기록·동기화·checksum 검사 후 원자적 게시한다. 같은 output_id 재전송은 같은 논리 파일로 수렴해야 한다. 목적지 ACK가 유실되면 같은 output_id로 재전송한다. 전달 확인은 원천 커서와 별도로 기록한다.

Kafka는 후속 sink다. 파티션 내 전송 순서와 이벤트 시간 순서는 구분한다. idempotent producer만으로 프로세스 재시작·업무 재계산 전체의 중복 제거를 약속하지 않는다. 소비자의 event_id·publication_version 처리 또는 전달 계약을 별도로 둔다.

각 pipeline은 capture_order, entity_version, bounded_event_time 중 하나의 순서 의미를 선언한다. Live와 Backfill 동시 전달에 전역 시간순 FIFO를 기본 약속하지 않는다. 삭제·취소 결과는 명시된 tombstone 또는 REVOKED 이벤트로 전달하며 원천에 역방향 DELETE·UPDATE를 실행하지 않는다.

# Backfill과 Replay 정책

Backfill은 원천에서 미확보 과거 범위를 읽는 작업, Replay는 Capture Store의 확정 입력을 다시 계산하는 작업이다. 서로 다른 lane·지표·예산을 사용한다. Replay 실패를 이유로 원천 Backfill을 자동 시작하지 않는다.

Live는 데이터의 신선도, Backfill은 과거 공백 회수 책임을 갖는다. 각각의 커서와 Coverage Ledger를 둔다. Coverage 상태는 PLANNED·IN_PROGRESS·CAPTURED·GAP·EXPIRED이고, 소스별 순서·완료 증거로 범위를 확정한다. capture_seq와 최대 PK 차이만으로 완전성을 판단하지 않는다.

Backfill 우선순위는 원천 보존 만료 임박, 명시적 복구 범위, 오래된 공백 순이다. source resource_group의 통합 예산 안에서 작은 배치 하나씩 실행하며, 정상 상태의 시작 프로파일은 Live 4배치에 Backfill 1배치 예약이다. 100행·200ms이면 약 Live 400행/초·Backfill 100행/초의 상한이고 중단·I/O·작은 배치로 실제 속도는 낮아진다. Live가 승인된 신선도 예산을 위협하면 Backfill 몫을 먼저 회수한다. Live 큐가 비면 남는 몫을 Backfill에 줄 수 있으나 전체 예산은 늘리지 않는다. 예상 회수 완료가 원천 보존 만료를 넘으면 승인된 read replica·CDC·백업 export·유지관리 시간대 중 가능한 경로를 선택하며, 경로가 없으면 회수 불가 위험을 명시한다.

DB 초기 적재는 경계 H와 cursor_schema를 고정해 과거 범위와 Live 범위를 분리한다. H는 해당 커서 계약에 따른 경계이며 MAX(identity)만으로 커밋 완결성을 증명하지 않는다. 겹침 재조회와 수집 정체성 중복 방지는 필요 프로파일에 적용한다. 원천에서 이미 제거된 범위는 EXPIRED 또는 GAP으로 기록한다.

파일 Backfill은 승인된 watch·archive 디렉터리의 발생 ledger로 탐색한다. 누적 로그는 회전 파일과 저장된 바이트 범위를 사용한다. PLC 현재값·미보관 패킷 어댑터는 replay=none이며 해당 공백을 복구 성공으로 표시하지 않는다.

회수 완료는 필요한 범위가 CAPTURED이고 해당 정책의 대사 검사를 통과한 상태다. 데이터 가공 성공과 목적지 전달 완료는 별도 상태다.

# Compaction과 GC 정책

## 원본 세그먼트 Compaction

원본 의미와 발생 정체성을 보존하면서 작은 세그먼트를 병합·압축한다. 기본 후보는 1 MiB 미만 세그먼트가 32개 이상일 때이며 목표 세그먼트는 64 MiB다. 기본 실행 위치는 연산 호스트이고 Capture Store의 커밋 경로에서 동기 실행하지 않는다. 세그먼트 pin과 checksum을 확보한 뒤 격리된 compactor가 실행하고, 검증된 세대 교체만 Store에 요청한다. 초기 동시성 1·논리 I/O pacing 5 MiB/s는 조정 시작값이다. OS I/O 제한 적용을 확인하지 않은 환경에서는 이 값을 디스크 hard cap으로 표현하지 않는다. 원본 ACK·공간 예약·운영 지연 기준을 침범하면 Compaction을 보류한다.

상태는 PLANNED → WRITING → VERIFIED → SWITCHED → RECLAIMED다. 새 파일을 먼저 동기화하고 원본 건수·batch_id·checksum·범위 대응을 검증한다. 하나의 메타데이터 트랜잭션으로 generation을 교체한다. 기존 reader는 generation handle을 유지하고 기존 파일 삭제는 reader 참조가 없어졌을 때 수행한다. 작업 입력은 batch_id로 참조하므로 물리 위치 교체에 영향받지 않는다.

교체 전 장애는 기존 generation, 교체 후 장애는 새 generation으로 복구한다. 새 세그먼트·메타데이터·안전 여유의 scratch를 사전 예약하며 공간 부족 상태에서 무조건 병합하지 않는다.

## 최신 상태 축약

키별 최신값이 의미인 기준정보·설비 상태·목적지 materialization에만 적용한다. 이벤트·검사 이력은 최신값으로 축약하지 않는다. 재계산에 필요한 기준정보 버전과 tombstone은 참조·보존 정책이 끝날 때까지 유지한다.

## 보존 회수

GC 적격 조건은 필수 sink 전달 완료, 미완료 job·대사·보류 pin 없음, 재처리 보존기간 종료, 필요한 archive 전달 확정이다. DLQ·QUARANTINED 입력은 성공 입력으로 회수하지 않는다. 보류가 장기화하면 자동 삭제 대신 압력 경보와 신규 수집 제어를 실행한다.

초기 보존기간은 원본 7일, 결과 7일을 예시로 둔다. 실제 기간은 원천 재생 가능 기간·최대 처리 중단·현장 조사 요구에 맞춰 정한다. 자동 GC는 정책에서 승인한 대상만 삭제하고 모든 회수 결정을 감사 기록한다.

SQLite checkpoint는 WAL 정리, 세그먼트 Compaction은 원본 재배치, GC는 보존 종료 데이터 삭제다. 서로 대체하지 않는다. 긴 SQLite reader를 피하고 checkpoint 지연을 감시한다. 대규모 VACUUM은 생산 시간대 자동 실행하지 않는다.

# 저장 공간과 운영 절차

저장 예산은 capture, metadata·WAL, worker scratch, output, compaction scratch, emergency reserve로 나눈다. 별도 볼륨 또는 디렉터리 quota를 우선하며 논리 예약만 사용하는 플랫폼은 강제 제한 수준을 표시한다. 실제 잔여 공간과 다른 프로그램의 쓰기를 함께 감시한다.

초기 임계치는 예약 제외 사용률 70% 경고, 80% 신규 Backfill·Compaction 제한, 90% 신규 읽기 허가 중단이다. emergency reserve는 진행 중 최악 배치·메타데이터 확정·정리 로그를 수용하도록 계산하며 GC가 소비하지 않는다. 디스크를 완전히 채운 뒤 중단하는 정책은 금지한다.

재처리 가용시간은 실제 확보 원본과 필수 pin을 기준으로 계산한다. 저장 여유 시간은 남은 예약 가능 바이트를 최근 유입·회수의 순증가 속도로 나눈 예측이며 보장 시각이 아니다. 순증가가 양수일 때만 소진 예상 시간을 표시한다. Backfill 예상 완료와 원천 보존 만료를 함께 보여준다.

일상 운영은 미확정 읽기, Coverage gap, 목적지 지연, quarantine, 공간 압력, 취소 미확인, pin 장기 보류를 확인한다. 중단 시 먼저 신규 읽기·작업 허가를 닫고 확정 중인 Store 트랜잭션을 마친 뒤 종료한다. 강제 종료도 저장 불변식을 유지해야 한다.

설정 reload는 새 config_generation으로 검증 후 적용한다. 커서 해석·파일 framing·조회 키가 바뀌면 자동 이어읽기를 금지하고 마이그레이션 또는 새 source generation을 요구한다. 실행 중 작업은 기존 코드·입력 버전을 유지한다. 비밀정보는 YAML에 넣지 않고 credential_ref로 참조한다.

# 설정 명세 예시

다음은 구현할 구성 스키마의 예시이며 현재 실행 가능한 CLI를 의미하지 않는다. adapter 계약·pipeline·운영 정책을 분리하되 하나의 오프라인 배포 묶음으로 제공한다.

```yaml
version: "2.1"
instance:
  id: line03-gateway
  role: gateway
store:
  metadata: "./data/capture.db"
  segments: "./data/segments"
  synchronous: FULL
  retention_days: 7
  limits:
    capture_gib: 20
    output_gib: 4
    worker_scratch_gib: 4
    compaction_scratch_gib: 1
    emergency_gib: 1
resource_groups:
  legacy-db:
    max_active_reads: 1
    min_interval_ms: 200
    query_cancel_after_ms: 1000
    cancel_confirmation_ms: 5000
  inspection-share:
    max_active_reads: 1
sources:
  - id: production
    adapter: sqlserver
    resource_group: legacy-db
    credential_ref: production-readonly
    query_profile: production-append-v1
    cursor_contract: committed-append-v1
    max_rows: 100
    max_bytes: 1048576
    backfill:
      enabled: true
      cooldown_ms: 200
  - id: inspection
    adapter: file-batch
    resource_group: inspection-share
    watch_dir: "C:/InspectData/Output"
    pattern: "*.csv"
    completion:
      mode: marker
      marker_suffix: ".done"
    post_action: none
  - id: machine-log
    adapter: file-tail
    resource_group: inspection-share
    path: "C:/InspectData/Logs/*.log"
    framing: crlf
    max_record_bytes: 262144
pipelines:
  - id: inspection-result
    inputs: [production, inspection]
    lookup_snapshot: model-master-v17
    parser: inspection-csv-v1
    transform: "./scripts/transform.rhai"
    join_plan: "./plans/inspection.sql"
    ordering: entity_version
    worker:
      memory_mib: 512
      duckdb_memory_mib: 256
      cpu_cores: 0.5
      scratch_mib: 2048
      wall_time_ms: 60000
    sink: result-postgres
sinks:
  - id: result-postgres
    adapter: postgres
    credential_ref: mes-writer
    idempotency_key: output_id
    entity_key: [station_id, inspection_id]
    version_key: publication_version
```

Rhai 변환은 params.record·고정 params.lookup·params.run_context를 입력으로 받는다. 업무 결과에 timestamp()를 직접 넣지 않고 source_event_time 또는 고정된 logical_run_time을 사용한다. barcode substring은 길이 검증 후 수행하고, 센서 단위·보정 계수 버전도 입력 명세에 포함한다.

# 장애 주입 테스트와 통과 기준

## 시험 환경과 공통 판정

실험실 기준 호스트는 4 vCPU·8 GiB RAM, 별도 제한된 capture·scratch 볼륨이다. DB A 생산 1천만 행, DB B 검사 1천만 행, 기준정보 10만 행, 원샷 파일 1만 개, 누적 로그 10 GiB를 사용한다. 이는 처리량 약속이 아니라 대량·복구 경계를 검증할 부하다. 타입은 NULL·decimal·Unicode·binary·동일 시각·중복 내용의 다른 발생을 포함한다. 조인에는 10% hot key와 폭증 fixture를 별도로 둔다.

fixture 생성기는 원천 발생 ID·예상 행 checksum·명시적 gap의 기준 집합을 보유한다. Eidos 내부 메트릭 외에 DB query audit, 프로세스별 OS 자원, 목적지 행·버전, 원본 checksum으로 독립 판정한다.

원천 운영 부하 시험은 동일 부하 생성기로 baseline 30분과 Eidos 포함 30분을 세 번 교차 실행한다. 생산 요청 실패 증가 0건, 원천별 p99가 max(승인된 건강한 baseline×1.10, baseline+5ms) 이하, 현장 업무의 절대 SLA 이하, 승인하지 않은 쿼리 0건을 모두 충족해야 한다. 나빠진 최근 baseline으로 허용치를 자동 상향하지 않는다. 왕복 응답과 예정 발송 대비 대기 포함 응답을 함께 검사하고 실제 완료 TPS가 줄어 지연만 좋아진 경우 합격시키지 않는다. Docker 단기 반복 결과는 이 출시 시험을 대체하지 않는다.

기본 복구 시간 목표는 서비스 시작·저장소 접근 가능 시점부터 30초 안 metadata·cursor 복구와 신규 허가 준비다. 손상 검사 대상·원본 크기에 따른 별도 복구 SLA를 명시한다. 작업 강제 종료 후 재할당 목표는 lease 만료 포함 30초다. 정전과 process kill을 같은 시험으로 취급하지 않는다.

| ID | 장애 주입 | MUST 통과 기준 |
| --- | --- | --- |
| F01 | 원본 staging 중 adapter kill | cursor 불변, ACK 없음, 미완료 파일 업무 작업에 미노출 |
| F02 | 원본 확정 후 ACK 유실·adapter 재시작 | CommitStatus로 같은 batch_id 회수, 같은 source_position 중복 등록 0건 |
| F03 | cursor transaction 전·후 Store kill | 원본·커서가 모두 이전 또는 모두 새 상태, 잘못된 전진 0건 |
| F04 | VM 전원 차단·재부팅 | durable ACK 받은 모든 입력 복원, checksum 불일치 0건; ACK 전 입력은 재수집 허용 |
| F05 | 생산 writer가 파일 쓰기 중 장시간 정지 | marker 미완료 파일 수집 완료 처리 0건, writer 접근 오류 증가 0건 |
| F06 | 동일 내용의 다른 원샷 파일·이름 재사용 | 다른 발생 유지, 같은 확정 발생 재전송만 제거 |
| F07 | tail rename·copytruncate·불완전 CRLF | 검증 가능 레코드 누락·중복 0건, 회수 불가 구간 GAP 표시, 바이트 커서 일치 |
| F08 | 작은 PK 트랜잭션 지연 후 큰 PK 선커밋 | 승인된 cursor 계약에서 누락 0건; 조건 불충족이면 프로파일 실행 거부 |
| F09 | 인덱스 없는 조회·운영 부하 증가 | 미승인 쿼리 실행 0건, 상태 전이 후 2초 내 새 허가 중단 |
| F10 | DB 취소 무응답 | CANCEL_UNCONFIRMED 유지, 같은 그룹 대체 읽기 0건 |
| F11 | worker 무한 루프·메모리 폭주 | 해당 worker만 실패, Store·adapter 생존, 적용 OS 한도 확인, 재할당 30초 이내 |
| F12 | join fanout·scratch 소진 | 할당 공간 안에서 중단, capture reserve 침범 0바이트, 확정 원본 손상 0건 |
| F13 | 변환·전달 장애 중 source 접근 audit | 확정 입력 범위의 재조회 0회; Live 신규 범위·허용된 지표 조회는 별도 집계 |
| F14 | lease 만료 후 옛 worker 늦은 결과 | stale lease 결과 확정 0건, 논리 결과 한 버전 유지 |
| F15 | sink commit 뒤 ACK 유실 | 재전송 후 논리 output 중복 0건, 목적지 최신 버전 후퇴 0건 |
| F16 | Live 지속 입력 중 Backfill·Replay | 공유 동시성 예산 초과 0회, Live SLA 충족, 예약된 Backfill 몫에서 진전 |
| F17 | Backfill 원천 보존 만료 | EXPIRED·GAP 기록, 허위 CAPTURED·회수 완료 0건 |
| F18 | Compaction 각 상태에서 kill | 유효 generation 하나 선택, batch_id·원본 checksum·건수 동일 |
| F19 | reader·job pin·quarantine 존재 중 GC | 참조 입력 삭제 0건, 보존 종료·참조 해제 대상만 회수 |
| F20 | 목적지 단절·capture 공간 90% 도달 | 새 허가 중단, 미확정 커서 전진 0건, 확정 원본 자동 폐기 0건 |
| F21 | Supervisor·Governor 재시작·고아 adapter | 고아 종료 확인 전 중복 읽기 0건, lease 세대 충돌 결과 0건 |
| F22 | schema·framing·코드 변경 후 Replay | 기존 manifest 동일 결과, 호환 안 되는 cursor 자동 재사용 0건 |
| F23 | 세그먼트 비트 손상 | checksum 실패 탐지, 해당 범위 격리, 성공·GC 처리 0건 |
| F24 | 호스트 작업 합계 예산 소진 | 신규 worker 시작 거부, 수집·Store 예약 유지, 전체 부하 시험 SLA 충족 |

정전 시험은 영속 ACK 경계별 최소 100회, 각 프로세스 kill 지점은 고정 seed와 무작위 지연을 섞어 최소 100회 실행한다. 데이터 손실·잘못된 cursor 전진·stale 게시·참조 원본 삭제는 1건도 허용하지 않는다. 시간·성능 항목은 지정 호스트·데이터·설정·반복 결과를 함께 기록한다. 컨테이너·프로세스 종료만으로 물리 정전 내구성 합격을 대신하지 않는다.

# 구현 분담과 개발 단계

| 영역 | 기존 기술 활용 | 직접 구현 |
| --- | --- | --- |
| 코어 | Go 또는 C# .NET 10, OS API, SQLite binding; 최종 언어 선정 전 | Supervisor·Governor·Scheduler·Capture Store |
| 레거시 연계 | 기존 승인 Framework·provider·COM SDK | 필요 시 x86·x64 별도 C# bridge |
| 접근 | 검증된 DB 드라이버·파일 OS API, 필요시 MiNiFi | 격리 adapter runner·프로토콜·cursor 계약 |
| 저장 | SQLite·파일시스템·검증된 압축 라이브러리 | 원본 확정·Coverage·pin·세그먼트 catalog |
| 변환 | CSV·인코딩 parser, Rhai, DuckDB; Rhai 유지 시 최소 Rust worker | 입력 manifest·분할·lease·결과 확정 |
| 격리 | cgroups·Job Objects | OS 제한 검증·전체 예약·실행 허가 |
| 전달 | PostgreSQL 드라이버·후속 Kafka 클라이언트 | Outbox·멱등·결과 최신성 |
| 유지관리 | DB checkpoint·압축·checksum | Compaction 교체·GC 자격·회수 감사 |

단계 A는 파일 원샷·tail, Capture Store, 확정·ACK·재시작을 구현하고 F01~F07·F23을 통과한다. 단계 B는 PostgreSQL·SQL Server와 Governor·Coverage·Backfill을 추가하고 F08~F10·F16~F17·F21을 통과한다. 단계 C는 격리 Rhai·DuckDB·다중 소스 manifest·Outbox·목적지를 추가하고 F11~F15·F22·F24를 통과한다. 단계 D는 Compaction·GC·장기 단절·정전 전체 회귀와 F18~F20을 통과한다. 첫 현장 배포는 단계 D까지의 모든 필수 기준 통과 후 수행한다.

후속은 레거시 DB 호환성, PLC·OPC UA, 패킷 캡처 순으로 확장한다. 패킷은 별도 캡처 호스트·drop 계수·재조립·암호화 가시성 계약을 포함한다. SECS/GEM·로봇 모션·인터락 제어는 Eidos 범위에 넣지 않는다. 해당 도메인의 파일·DB·승인된 관측 데이터는 어댑터로 수집할 수 있다.

README와 예제는 설치 편의보다 운영 보호·공백 회수·작업 격리·복구 시험의 증거를 제시한다. 커뮤니티 공유는 재현 가능한 simulator·fixture·실패 로그·호환성 표 중심으로 진행한다. 기존 도구의 기능 부재나 근거 없는 메모리 비교를 차별화 근거로 사용하지 않는다.

# 기술 근거와 기존 사양 변경

| 기존 표현 | 통합 사양의 결정 |
| --- | --- |
| 단일 프로세스 Embedded WAL 중심 | 다중 프로세스와 명시적 원본 확정 경계 |
| 0% 영향·유실 0% | 승인 부하와 영속 확정 이후의 검증 가능한 계약 |
| NOLOCK 기본 강제 | 기본 금지, 허용 시 정합성 저하를 별도 프로파일로 선언 |
| Live 큐가 비어야 Backfill | Live 우선과 승인된 Backfill 몫·보존 만료 관리 |
| 최대 sequence 차이로 대사 | Coverage·원본·작업·전달 범위 각각 대사 |
| ACK 후 WAL 즉시 삭제 | 전달 버퍼와 재처리 원본의 보존 수명 분리 |
| Strict FIFO로 시계열 역전 방지 | 수집 순서·엔터티 버전·이벤트 시간 순서 분리 |
| Rust 코어 필수 | 언어 확정 보류·C#과 Go 후보 유지·레거시 C# bridge·Rust 전용 worker |
| Rust와 Rhai가 자원 안전 보장 | OS 격리와 전체 예약 예산, 엔진 제한 병행 |

SQLite WAL의 reader·checkpoint와 FULL 동기화 계약은 [SQLite WAL](https://www.sqlite.org/wal.html)과 [synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous)를 따른다. DuckDB memory_limit은 전체 프로세스 메모리 한도가 아니므로 [공식 OOM 문서](https://duckdb.org/docs/current/guides/performance/oom)에 따라 OS 제한을 병행한다. Windows CPU rate control의 지원 범위는 [Microsoft 문서](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_cpu_rate_control_information)를 따른다.

[NiFi ExecuteSQLRecord](https://nifi.apache.org/components/org.apache.nifi.processors.standard.ExecuteSQLRecord/)의 fetch hint, [MiNiFi C++](https://github.com/apache/nifi-minifi-cpp)의 수집·스크립트·영속 기능을 재사용 후보로 검토한다. [Kafka 내구성](https://kafka.apache.org/41/design/design/)과 [Flink checkpoint](https://nightlies.apache.org/flink/flink-docs-stable/docs/dev/datastream/fault-tolerance/checkpointing/)는 후속 분산 구성의 보장 경계에 적용한다. 모든 외부 엔진·드라이버는 배포 시 정확한 버전·해시·라이선스·호환성 시험 결과를 고정한다.

# Eidos C#과 Go 최소 프로토타입 실측 보고서

2026년 10월 17일. Windows 11 build 26200, 논리 CPU 18개, RAM 31.56 GiB에서 실행했다. C# .NET SDK 10.0.402의 Release self-contained win-x64와 Go 1.26.4 windows/amd64를 비교했다. Npgsql 10.0.0과 pgx/v5 5.7.6은 각 생태계의 실제 드라이버다. 따라서 결과는 언어 자체보다 이 구현·runtime·driver 조합의 비교다.

## 구현과 동일 조건

정적 UTF-8 LF CSV 300,000행(4,324,666바이트)과 전용 Docker PostgreSQL 16의 같은 300,000행을 각각 수집했다. id, station_id, raw_value 정수 열을 사용하고 1,000행씩 처리했다. DB는 PK keyset SELECT와 단일 연결, 파일은 영속 byte offset부터 읽는다. 변환은 raw_value * 10 - 25이며 결과의 두 식별 열을 보존한다. 대량 조인·범용 스크립트 엔진을 대신한 최소 변환이다.

양쪽이 동일 sqlite3.dll 3.53.1을 직접 호출한다. 명시 초기화 후 WAL, synchronous FULL, wal_autocheckpoint 0, busy_timeout 10초를 사용한다. 원본 blob·SHA256·행수·위치와 cursor 전진은 같은 BEGIN IMMEDIATE 트랜잭션에서 확정한다. 결과는 batch_id PK로 멱등 저장한다. 검증용 Python SQLite 3.45.3은 결과 읽기·integrity_check에만 사용한다.

별도 수집 EXE와 변환 EXE를 실행한다. 공통 Python 감독기는 변환 child를 suspended 상태로 만든 뒤 Job Object에 할당하고 재개한다. 일반 작업 한도는 process committed memory 256 MiB, 호스트 CPU rate 설정 5%, kill-on-job-close다. 메모리 오류 시험은 128 MiB를 사용한다. 이것은 Python 감독기를 공유하는 최소 프로토타입이며 생산용 Supervisor·Governor·별도 Capture Store IPC 구현은 아니다. collector와 worker가 같은 SQLite에 직접 쓰므로 writer 경합도 측정에 포함된다.

조건별 3회, 총 12회 순차 실행하고 두 번째 반복은 언어 순서를 뒤집었다. OS 캐시 flush나 호스트 전용 점유는 하지 않았다. warmup을 별도로 제거하지 않았다. 첫 Go 파일 실행의 ready까지 1,518ms가 걸렸으며 이후 59ms·36ms였다. 원인은 이 계측으로 분리하지 못했다. 아래는 각 지표의 반복 중앙값이며 모든 반복값은 measurements.json에 보존했다.

## 성능 결과

| 입력 | 구현 | 전체 완료 초 | CPU 초 | 합산 peak RSS MiB | 배치 지연 p95 ms |
| --- | --- | --- | --- | --- | --- |
| 파일 | C# | 1.168 | 0.844 | 92.79 | 379.36 |
| 파일 | Go | 0.773 | 0.469 | 26.76 | 315.67 |
| DB | C# | 2.127 | 2.031 | 107.07 | 150.69 |
| DB | Go | 1.770 | 1.203 | 37.09 | 133.56 |

전체 완료 시간은 collector 실행 전부터 두 프로세스 종료 감지까지로 runtime 시작·연결·저장·변환·종료 checkpoint와 20ms polling 오차를 포함한다. CPU 초는 보존한 Windows process handle의 GetProcessTimes로 수집·변환 user+kernel 시간을 합산했다. PostgreSQL 서버와 Python 감독기 CPU는 제외한다. RSS는 20ms 샘플에서 동시에 관측한 두 프로세스 working set의 합계 최대다. 공유 페이지가 중복 계산되고 짧은 peak가 누락될 수 있다. 호스트 전체 물리 RAM 소비나 OS committed memory와 같지 않다.

배치 지연은 원천 배치 읽기 시작 시각부터 결과 COMMIT 뒤 emit 시각까지다. worker 시작 대기와 backlog를 포함한다. 표의 p95는 각 실행에서 계산한 p95의 중앙값이다. microsecond UTC 시각을 사용하며 시스템 시계가 변동하지 않는 이 단일 호스트의 짧은 실행을 전제로 한다. 저장 열 committed_us와 done_us는 INSERT 시점으로 COMMIT 완료 시각이 아니다. 지연 계산에는 worker_commit 이벤트의 COMMIT 후 done_us를 사용했다.

self-contained C# 디렉터리는 83,836,201바이트, Go EXE와 공통 SQLite DLL 디렉터리는 15,009,072바이트였다. 이는 측정한 배포 방식의 차이며 C# Native AOT·trimming·single-file 최적화 비교가 아니다.

## 장애 복구 결과

두 언어와 두 입력의 모든 실행에서 원본 300,000행, cursor, 변환 결과 300,000행, SHA256, SQLite integrity_check가 일치했다. 원본 해시는 a325ed3ffef54e01c4a379f65cbd481224942384c38a5b430268722fba8fe733, 결과 해시는 26425a5bdad3cc9ce9f5a9ad898132231ea0cd96977e9b834fb8ce6b4db93880이다.

수집 배치 20에서 원본 INSERT·cursor UPDATE 뒤 COMMIT 전에 30초 대기하는 fault hook을 넣고 process kill했다. 양쪽 모두 19,000행만 확정되어 파일 cursor 250,718바이트, DB cursor 19,000을 유지했다. 재시작의 ready 위치가 그 cursor와 같았고 전체 입력·출력이 정확했다. ACK 이전 1,000행은 재조회한다. 확정되지 않은 데이터를 원천 재조회 없이 복구한다고 주장하지 않는다.

변환 결과 COMMIT 이벤트 하나를 받은 뒤 worker를 강제 종료했다. PostgreSQL 컨테이너를 실제 정지하고 DB 접속 환경변수 없이 새 worker를 실행해 나머지 결과를 복구했다. 추가 시험은 results를 비운 뒤 원천 CSV를 rename해 경로에서 제거한 상태에서 저장 원본만으로 300,000행 전부를 재계산했다.

| 시험 | C# 초 | Go 초 |
| --- | --- | --- |
| 파일 collector 재시작부터 잔여 수집 완료 | 0.620 | 0.200 |
| DB collector 재시작부터 잔여 수집 완료 | 2.127 | 0.644 |
| DB 정지 상태 worker 잔여 replay | 2.288 | 0.354 |
| 원천 파일 부재 상태 전체 변환 | 0.485 | 0.383 |

복구 시간은 각 1회 관측값이며 일반 복구 SLA가 아니다. 준비된 원본과 코드만으로 replay가 가능한 경계를 증명한다.

## 자원 격리 결과

수집 중 별도 hog child가 4MiB 배열을 계속 할당하고 페이지마다 touch하도록 했다. 128MiB process committed-memory Job 한도에서 C#·Go 모두 15초 안에 exit 2로 실패했고 별도 collector는 300,000행을 정상 확정했다. 샘플 RSS peak는 C# 118.08MiB, Go 57.17MiB였다. 서로 다른 RSS는 committed-memory 한도의 차이를 뜻하지 않는다. native thread·heap·runtime의 commit도 한도에 포함된다. 이번 시험은 메모리 할당 실패의 전파 격리이며 OS가 항상 프로세스를 즉시 kill한다는 보장은 아니다.

CPU spin child에는 호스트 CPU rate 1%를 설정하고 5초 뒤 감독기가 종료했다. CPU 시간은 C# 1.0625초, Go 1.015625초였다. 18 logical CPU 기준 관측 호스트 비율은 약 1.18%와 1.13%다. API 적용은 성공했지만 이 짧은 계측이 설정값과 정확히 일치하지 않았으므로 엄밀한 1.00% 상한 통과로 기록하지 않는다. CPU budget의 장기·다중 작업 검증은 남는다. kill-on-job-close 적용과 memory 폭주 중 collector 생존을 별도로 구분한다.

## Eidos 언어 선정에 미치는 결과

이 프로토타입에서는 Go가 CPU와 RSS를 더 적게 사용했다. 동일한 영속 원본·cursor 트랜잭션과 프로세스 경계에서는 두 언어 모두 복구를 구현할 수 있었다. 따라서 격리·복구 요구 때문에 C# 또는 Rust가 필수라는 결론은 성립하지 않는다. 이 최소 구현의 자원 결과는 Go 평가 근거이며, 현재 코어 선정에는 아래 다중 DB spill·운영 보호 시험도 함께 적용한다. COM·OLE DB·벤더 .NET SDK 때문에 필요한 C# adapter는 별도 프로세스로 선택할 수 있다.

정적 정수 fixture와 PostgreSQL 단일 원천의 최소 구현은 생산 DB SLA 보호, 여러 DB의 대량 조인·spill, 파일 rotation·CRLF·부분 쓰기, 타입 전체 호환성, Backfill·Compaction, source Governor, 공간 고갈, lease fencing, 전원 차단, Win7·x86 driver, 장시간 GC tail latency를 검증하지 않는다. 이 결과를 기존 L01~L08 또는 F01~F24 전체 통과로 대체하지 않는다. 다음 선정 단계는 대표 현장 driver와 실제 조인 engine을 붙여 사양의 같은 예산·장애 기준으로 비교하는 것이다.

[Eidos C# Go 프로토타입 소스와 실측 결과](library-file:fde1_bGliZmlsZV9TY0hUREhjMzJjbEVOWnBPV3pacXJ3_FileDrive_a92998b5e718819185b35a25e2d63b30)

# Eidos 다중 DB 조인과 운영 보호 실측

2026년 10월 17일. 이 시험은 C#과 Go의 수집·원본 저장·작업 실행 계층 위에서 동일한 DuckDB 엔진으로 디스크 spill 조인을 수행하고, 운영 트래픽 및 Backfill·Compaction이 함께 실행될 때의 경계를 비교한다. 언어 자체의 조인 알고리즘이나 C# LINQ와 Go hash join 구현을 비교한 것이 아니다.

격리된 연산 실패와 압축 원본 기반 복구는 두 구현에서 확인했다. 같은 호스트의 운영 응답 보호는 기존 사양 기준을 충족하지 못했다. Go의 RSS 절약과 거의 같은 CPU 비용을 확인했지만, 이를 언어 확정이나 생산 배포 승인 근거로 사용하지 않는다.

## 시험 구성

Windows 11 build 26200, 논리 CPU 18개, RAM 약 31.56 GiB에서 실행했다. 원천은 Docker PostgreSQL 16의 서로 다른 두 인스턴스이며 각각 CPU 1개·RAM 768MiB로 제한했다. 이종 DB 드라이버 호환성은 이번 대상이 아니다. Npgsql 10.0.0 및 pgx/v5 5.7.6, .NET SDK 10.0.402 및 Go 1.26.4, 공통 SQLite 3.53.1 및 DuckDB CLI 1.5.6을 사용했다. 정확한 이미지 digest·EXE·DLL 해시는 첨부 toolchain.txt에 있다.

각 DB에 현재 데이터 200만 행, 별도 historical_records에 Backfill 데이터 200만 행, 운영 갱신용 테이블에 10만 행을 준비했다. 조인은 총 400만 입력 행에서 200만 결과 행을 생성한다. 두 원본 CSV의 합은 약 60.9MB이고 결과는 291,570,707바이트다. 조인 시 128바이트 문자열 열을 생성해 넓은 중간 결과와 정렬을 시험했다. 모든 원천 테이블을 한꺼번에 메모리에 적재하지 않는다. 동적 원천 변경의 snapshot 정합성·늦은 커밋·hot-key 폭증은 이 정적 fixture에 포함하지 않는다.

운영 부하는 원천마다 4개 연결에서 각 50TPS의 PK UPDATE RETURNING을 시도한다. 따라서 목표 요청률은 원천당 200TPS다. 원천 수집과 별도 테이블의 운영 쓰기가 같은 DB 자원을 공유한다. 운영 생성기는 벤치마크 감독기와 별도 프로세스로 실행한다. 지연은 실제 전송한 요청의 왕복 시간이며, 예정 발송 시각 대비 대기 지연과 실제 완료 TPS도 따로 기록한다. 발송 대기를 제외한 왕복 시간만으로 업무의 전체 응답 SLA를 보장하지 않는다.

원천 수집은 5,000행 PK keyset 배치다. Live 배치 간 2ms, Backfill 30ms를 대기하며 두 흐름을 합쳐 원천별 활성 SQL 1개로 제한한다. Windows named mutex를 두 언어에 동일하게 사용한다. Go는 mutex 소유권을 보존하도록 해당 goroutine을 OS thread에 고정한다. SQLite WAL·synchronous FULL에서 원본 blob·checksum과 cursor 전진을 한 트랜잭션으로 확정한다.

공통 Python 감독기가 조인 wrapper와 그 DuckDB 자식을 같은 Windows Job Object에 배치한다. CPU rate는 job 전체에 호스트의 10%, process committed memory는 프로세스당 1GiB다. wrapper와 engine 합계 1GiB 상한이라는 뜻은 아니다. Compaction은 별도 job의 CPU 5%, process memory 256MiB다. 수집 프로세스의 메모리에는 이번 시험에서 OS hard cap을 적용하지 않았다.

조인 엔진은 HASH_JOIN 단계 64MB, 후속 정렬·출력 단계 128MB, threads 2, scratch quota 4GB를 설정했다. 엔진 내부 설정은 전체 process RSS나 native allocation의 hard cap과 다르다. DuckDB는 join.duckdb에 중간 테이블을 만든 뒤 결과를 임시 파일에 쓰고, fsync·원자적 이름 변경 후 결과 manifest를 게시한다. 엔진 프로파일과 OS 관측 spill 파일 크기를 함께 남겼다.

Compaction은 고정된 수집 원본을 스트리밍 gzip 세대로 합치고, 압축 해제 SHA256를 확인한 뒤 데이터 세대와 manifest를 게시한다. 원본은 작업이 참조하는 동안 보존한다. 복구 worker는 활성 manifest의 압축 세대도 읽을 수 있다. Coverage planner·자동 GC·다중 compactor 충돌·보존 만료 전체 기능을 구현한 시험은 아니다.

## 측정과 판정

수집+조인 조건과 수집+조인+Backfill+Compaction 조건을 두 언어에서 각 3회 실행했다. 두 번째 반복은 언어 순서를 뒤집었다. 매 반복 전 20초 운영 baseline을 측정했다. 전용 호스트 점유나 OS cache flush는 하지 않았다. 실제 시험 중 호스트의 다른 작업을 모두 통제하지 못했으므로 차이를 언어 고유의 성능이나 인과관계로 일반화하지 않는다.

운영 지연 최종값은 완전히 회수한 타임스탬프 원자료를 각 실행의 시작·종료 시각으로 다시 집계했다. measurements-reconciled.json이 최종 판정이며 measurements.json의 중간 IPC 스냅샷과 구분한다. CPU는 관측한 process handle의 Windows user+kernel 시간 합계이고, RSS는 20ms 간격의 동시 process working set 합계 최대다. OS·Docker DB·운영 생성기·Python 감독기 비용은 이 CPU/RSS 합계에서 제외한다. 짧게 끝난 process peak와 공유 페이지 중복 계산의 한계가 있다.

기존 사양의 p99 기준 max(baseline×1.10, baseline+5ms)을 그대로 적용해 단기 결과를 판정한다. 별도 p95 20ms·p99 50ms는 진단용 기준이며 기존 기준을 완화한 합격 조건이 아니다. 이번 20초 baseline·짧은 workload는 기존 사양의 30분 교차 시험을 대신하지 않는다. Governor는 최근 1초의 운영 p95가 20ms를 넘거나 telemetry가 오래되면 새 읽기와 Compaction export를 중지하고 2초 정상 후 재개한다. 이미 진행 중인 요청을 되돌리거나 원격 SQL 취소를 확정하는 구현은 아니다.

예비 실행에서 64MB로 후속 정렬까지 강제한 C# worker는 실제 OOM으로 종료했다. 이후 연산 단계별 예산을 분리했다. 예비 계측의 IPC 지연 문제와 Go mutex thread 소유권 구현 오류가 있는 실행은 최종 언어 비교에서 제외했다. 최종 소스와 최종 실행의 원자료를 첨부했다.

## 성능 및 운영 응답 결과

각 지표는 3회 중앙값이다. 운영 p99 열은 각 반복에서 두 원천 중 큰 p99를 택한 값의 중앙값이다. 전체 완료 시간은 수집 시작부터 해당 조건의 모든 작업 종료까지이며, 동시 조건에는 추가 400만 행 Backfill·두 원본 Compaction도 포함된다. 조인만의 실행 시간과 전체 완료 시간을 혼동하지 않는다.

| 조건 | 구현 | 전체 완료 초 | CPU 초 | 최대 합산 RSS MiB | 운영 p99 ms | 기존 p99 기준 단기 통과 |
| --- | --- | --- | --- | --- | --- | --- |
| 수집·조인 | C# | 19.37 | 21.45 | 214.7 | 20.76 | 1/3 |
| 수집·조인 | Go | 17.66 | 20.53 | 186.7 | 21.01 | 1/3 |
| Backfill·Compaction 동시 | C# | 36.03 | 31.73 | 326.3 | 33.74 | 0/3 |
| Backfill·Compaction 동시 | Go | 33.87 | 31.53 | 228.8 | 62.42 | 0/3 |

운영 baseline p99는 원천·반복에 따라 약 9.80~22.21ms였다. 동시 조건에서 C#의 운영 p99 중앙값은 33.74ms, Go는 62.42ms였고, 각 언어의 반복 중 가장 큰 원천 p99는 42.14ms와 107.66ms였다. 기존 기준은 동시 조건에서 두 언어 모두 0/3회 통과했다. 진단용 p95 20ms·p99 50ms 기준은 C# 3/3회, Go 0/3회 통과했다. 느슨한 진단 기준의 통과를 기존 운영 보호 계약의 통과로 바꾸지 않는다. 12회에서 요청 오류는 0건이었으나 오류 없음이 지연 보장을 뜻하지 않는다.

Go의 동시 조건 최대 합산 RSS 중앙값은 C#보다 약 30% 낮았다. CPU 시간은 31.73초와 31.53초로 거의 같았고, 이 짧은 반복과 통제되지 않은 호스트 부하로 0.2초 차이의 유의미한 우위를 판정하지 않는다. 조인 wrapper 자체의 export·엔진·결과 확정 완료 시간 중앙값은 C# 11.85초, Go 14.10초였다. Go 동시 실행 전체 시간에는 75.82초 관측값이 포함된다. Governor가 읽기를 멈춘 시간과 DB·드라이버·native 호출·호스트 경합이 섞인 결과이므로 언어 단독의 조인 성능 순위로 일반화하지 않는다.

Compaction도 각 생태계의 실제 구현을 사용했다. C# GZipStream Fastest와 Go gzip BestSpeed는 입력과 논리 SHA256 계약은 같지만 압축 바이트가 동일하지 않다. 원본 약 30.46MB당 C# 압축 파일은 약 18.8~19.0MB, Go는 약 11.7~12.3MB였다. 개별 Compaction 완료 시간 중앙값은 약 1.17초와 1.77초였고 일부 작업은 Governor 대기를 포함한다. 압축 구현·압축률에 따른 I/O 차이도 전체 동시 실행 비교에 포함된다.

## Spill과 동시 실행 증거

12회 모두 HASH_JOIN과 ORDER_BY 연산을 실제 실행했고, 조인 단계 프로파일의 peak temp는 55.94~61.13MiB, 정렬 단계는 292.38~311.75MiB였다. OS 파일 관측에서도 약 300MiB 수준 spill을 확인했다. 단순히 memory_limit을 설정한 것으로 spill 성공을 간주하지 않았다. 한편 프로파일의 peak buffer에는 약 244.38MiB까지 보고된 값이 있다. 이 값과 설정값·OS RSS의 계측 범위를 동일시하지 않으며, 엔진 설정을 전체 process memory hard cap으로 주장하지 않는다.

동시 조건 6회 모두 조인 worker 실행 구간 중 Backfill 배치가 실제 관측됐다. 그 수는 16~520개였다. Compaction manifest는 6회 중 5회에서 조인 worker 실행 중 두 개 모두 게시됐고, 한 실행에서는 감속 지시 때문에 조인 종료 뒤 게시됐다. 항상 모든 작업을 강제로 동시에 진행한 시험이 아니라, 승인된 실행을 중단·재개할 수 있는 시험이다.

Governor의 PAUSED 구간에서 0.5초의 이미 허가된 배치 여유를 제외하고 새 원천 배치 읽기 시작은 0건이었다. 그러나 감속 전의 지연 급증과 공유 자원 경합까지 제거하지 못했다. 이번 계측만으로 그 원인이 DB CPU·호스트 scheduling·공유 저장 I/O 중 어느 항목인지 분리하지 못했다. 같은 호스트의 생산 응답 보호는 두 언어 모두 승인할 수 없다.

## 데이터 정합성과 장애 주입

모든 정상 실행에서 두 원천 각각 200만 행과 cursor 2,000,000을 검증했다. 동시 조건에서는 별도 Backfill 원본 각각 200만 행도 같은 방식으로 확인했다. 12개 조인 결과의 ID 범위·중복·행수·계산값·문자열 값을 독립 스트리밍 검증했고, 200만 행 전체 SHA256가 모두 7d9f388e5c508412bb9f84a6a4036fe2ae0e43684c7b98dd469e3e7dc522abd1로 일치했다.

| 장애 | C# | Go | 확인한 경계 |
| --- | --- | --- | --- |
| spill 파일 생성 중 worker 강제 종료 | 통과 | 통과 | DuckDB 자식도 종료, 결과 manifest 미게시 |
| 별도 128MiB 한도 memory hog | 통과 | 통과 | hog exit 2, 실행 중 조인은 생존 |
| Compaction pause 후 재개 | 통과 | 통과 | pause 중 manifest 미게시, 재개 후 완료 |
| Compaction manifest 교체 직전 kill | 통과 | 통과 | 이전 manifest 유지 |
| 원천 2개 정지·원본 SQLite 숨긴 replay | 통과 | 통과 | 활성 gzip 세대만 읽고 동일 결과 재생성 |
| spill quota 1MB | 통과 | 통과 | 제한 오류로 작업 실패, 결과 미게시·운영 요청 오류 0건 |

오프라인 replay는 두 PostgreSQL 컨테이너를 실제 정지하고 원본 SQLite 파일 경로도 rename해 사용할 수 없게 만든 뒤 수행했다. worker에는 DB 접속 환경변수를 주지 않았다. 두 입력 모두 압축 세대에서 읽은 이벤트를 확인했고 전체 결과 SHA256가 정상 실행과 일치했다. 소스 재조회 없는 전체 조인 재실행은 C# 7.83초, Go 9.52초였다. 각 1회 관측값이며 복구 SLA가 아니다. 엔진 내부 연산 중단점부터 이어간 것이 아니라 확보된 원본에서 조인을 다시 실행한 결과다.

이 장애 시험은 프로세스 kill·메모리 할당 실패·엔진 spill quota 거부를 검증했다. 실제 디스크 전체 ENOSPC, VM·물리 전원 차단, OS 커널 장애, 100회 무작위 kill, 여러 compactor의 동시 세대 교체는 포함하지 않는다. 기존 F01~F24·L01~L08의 전체 합격으로 표시하지 않는다.

## 운영 전략에 반영할 결정

1. 프로세스 격리와 생산 응답 보호를 별도 합격 항목으로 관리한다. 작업이 실패해도 서비스가 살아 있는 것과 운영 응답 p99가 유지되는 것은 같은 계약이 아니다. 같은 호스트 구성은 승인된 현장 프로파일을 통과하기 전에는 생산용으로 승인하지 않는다. 기존 기본안인 외부 게이트웨이 수집과 별도 연산 호스트 배치를 유지한다. 별도 호스트 배치 자체도 원천 쿼리 부하 시험을 통과해야 한다.

2. source resource_group에 Live와 Backfill의 통합 예산을 적용한다. 이번 5,000행 고속 프로파일을 운영 기본값으로 승격하지 않으며 기존 100행/1MiB·200ms 보수 시작값을 유지한다. 원천별 SQL 1개 제한 외에, 출시 구현은 배치 바이트·실행 시간·락·서버 취소 확인과 저장 예약을 함께 관리해야 한다. 운영 지연 감지는 2차 방어이며 쿼리·실행 예산의 사전 승인이 1차 방어다. 실제 운영 telemetry가 없거나 오래되면 새 읽기 허가는 중지한다.

3. 대량 조인·정렬은 단계별 최저 메모리와 scratch 요구량을 승인한다. spill 지원만으로 모든 쿼리가 작은 메모리에서 완료된다고 가정하지 않는다. 필요한 경우 manifest 기준 분할 조인과 단계별 중간 결과 확정을 적용한다. 실패 시 재계산할 수 있는 원본을 보존하고, 엔진 재시작은 원천 재조회와 분리한다. [DuckDB OOM 설명](https://duckdb.org/docs/lts/guides/troubleshooting/oom_errors)과 [memory_limit의 범위](https://duckdb.org/docs/current/operations_manual/limits)를 따른다.

4. scratch 예산에는 spill quota뿐 아니라 CSV export, 중간 DuckDB 파일, 결과 staging, Compaction의 이전·새 세대 동시 보존을 포함한다. 경로를 나누는 것으로 I/O 격리를 주장하지 않는다. 독립 볼륨의 공간 제한과 물리 저장소·연산 호스트의 간섭 분리를 구분한다. Windows 10 1607 이상에서 [SetIoRateControlInformationJobObject는 지원되지 않으므로](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-setioratecontrolinformationjobobject), Job Object CPU·메모리 제한에 I/O hard cap까지 있다고 간주하지 않는다.

5. Backfill과 Compaction의 동시 실행은 측정으로 승인한 몫에서만 허용한다. 해당 조합이 운영 기준을 넘으면 유지관리 시간을 나누거나 연산·저장 경로를 분리한다. 최대 동시성이나 처리량을 언어 선택으로 해결하지 않는다. 원본 pin과 검증된 generation manifest가 확보되기 전에는 GC하지 않는다.

6. 원천 재조회 없는 복구의 시작점은 원본·커서의 영속 확정이다. 이번 압축 세대 복구는 그 경계를 검증했으며, 아직 확보하지 않은 과거 범위를 원천 없이 생성하는 계약은 아니다. 전원 차단·소스 변경·보존 만료·다중 세대 GC·이종 DB 타입 및 실제 현장 SLA는 별도 출시 시험을 유지한다.

Go의 수집·실행 계층 자원 절약 여부는 최종 표의 범위에서 평가한다. 동일 DuckDB의 spill 능력이나 원천 운영 보호 능력이 언어에 따라 자동으로 달라지는 것은 아니다. 언어 확정 보류 상태를 유지하고, 기능·드라이버·유지보수와 운영 합격 프로파일을 함께 판단한다.

[Eidos 다중 DB spill 조인 소스와 실측 증거](library-file:fde1_bGliZmlsZV9FYTRJd2lDeVF3LVJJRWpiRldqNmZB_FileDrive_a92998b5e718819185b35a25e2d63b30)

# 원천 부하와 공유 자원 분리 실측

2026년 10월 17일. Docker Desktop에서 원천 DB, 수집·원본 저장, 조인·Compaction 역할을 서로 다른 컨테이너로 실행했다. 같은 Windows PC와 WSL VM을 공유하며, CPU는 VM의 cpuset으로 나누고 대량 원본·작업 데이터 경로는 서로 다른 물리 NVMe인 C 드라이브와 D 드라이브로 비교했다. 원천 DB native volume과 모든 컨테이너 이미지·root filesystem·Docker 로그는 여전히 C의 같은 Docker VHD를 공유한다. 전체 저장 계층을 물리적으로 분리한 시험은 아니다. 이 결과는 물리 호스트 세 대의 장애·성능 인증이 아니다.

원천 조회를 완전히 제거한 비교와, 조회만 수행하는 비교를 함께 두었다. 원천마다 운영 요청 200TPS를 목표로 발송하고, DB 감사 통계로 오프라인 연산 중 수집 SQL이 0회임을 확인했다. CPU quota throttling, PostgreSQL 실행 시간·대기·WAL sync, VM CPU, 물리 디스크 카운터, Linux와 Windows 클라이언트의 왕복·발송 대기를 각각 기록했다.

## 시험 조건과 판정

원천은 PostgreSQL 16 두 인스턴스이며 각 현재 데이터 400만 행·과거 데이터 200만 행·운영 갱신 대상 10만 행이다. DB마다 CPU quota 1·RAM 768MiB, VM cpuset 0과 1을 배정했다. 수집은 cpuset 2와 3, 부하 생성은 6과 7, 분리 연산은 4와 5를 사용한다. cpuset은 VM의 실행 CPU 집합이며 별도 물리 코어·호스트 예약을 의미하지 않는다. [Docker의 CPU·메모리 제한](https://docs.docker.com/engine/containers/resource_constraints/)에 맞춰 quota와 affinity를 구분한다.

수집·원본 저장은 Linux self-contained .NET 10·Npgsql 10.0.0·SQLite 3.40.1이며 연산 엔진은 DuckDB 1.5.6이다. 이번 시험은 언어를 고정한 배치 원인 비교이고 C#과 Go의 재비교가 아니다. 이전 Windows 시험과 OS·SQLite·입력 범위·pacing이 달라 성능 수치를 직접 언어 순위로 연결하지 않는다.

운영 목표는 원천당 Linux 4연결×45TPS와 별도 Windows 20TPS의 합 200TPS다. Linux 요청 10회 중 1회는 EXPLAIN ANALYZE로 실행 시간을 계측했다. EXPLAIN의 Execution Time은 커밋/WAL 동기화와 클라이언트 왕복 전체가 아니다. WAL 시간과 wait_event의 범위는 [PostgreSQL 통계 문서](https://www.postgresql.org/docs/16/monitoring-stats.html)를 따른다.

기본 8조건을 3회씩 시도하고 반복마다 순서를 정방향·역방향·회전했다. 23회는 전체 계측을 완료했고 대량 수집 동시 조건 1회는 정렬 OOM으로 감독기가 중단됐다. 이 실패를 숨기거나 성공 반복으로 바꾸지 않는다. 이후 보완 배치 프로파일을 별도 3회 실행했다. 각 조건 직전 baseline 15초, 부하 최소 45초로 측정했으며 작업이 길면 완료까지 기다렸다. 양 원천과 양 클라이언트에서 각각 p99 ≤ max(직전 baseline×1.10, baseline+5ms), 요청 오류 0건을 모두 충족해야 그 반복이 통과한다. 원인 비교에서는 자동 감속 없이 고정 배치·주기를 사용했으므로 운영 Governor의 폐루프 보호를 검증한 시험은 아니다. 완료 시각 기준 원자료를 다시 집계한 measurements-reconciled.json을 최종 판정으로 사용한다. 초기 VM 시계 보정의 불확실성은 약 0.171초이며 재개 세션은 별도로 보정했다. 연속 WAL 타임라인의 앞부분은 재개 계측 오류로 유실돼 분석에서 제외했다. 조건별 pg_stat_wal 차이와 응답·CPU·디스크 원자료는 보존했다.

연산 비교는 고정된 영속 원본 각 200만 행을 export하고 각 100만 행 범위를 조인·정렬해 100만 결과를 만든다. 조인 32MB·정렬 64MB·threads 2·temp quota 2GB이며 두 원본 Compaction도 함께 시작한다. 보완 프로파일은 역할 컨테이너를 baseline 전에 기동해 두고 정렬 예산만 128MB로 늘렸으며 작업은 컨테이너 안에서 새 프로세스로 실행했다. 이 조합을 초기 컨테이너 기동 포함 프로파일과 분리해 평가한다. 세 연산 프로세스와 DuckDB 자식은 하나의 2CPU·1536MiB 컨테이너 집합 예산을 공유한다. 개별 작업마다 별도 cgroup을 적용한 시험으로 표현하지 않는다. 모든 compute 컨테이너는 network none·원본 read-only·원천 자격증명 없음이다.

동시 수집은 새 Live·Backfill 원본에 기록하고, 연산은 이미 확정된 고정 입력을 읽는다. 새 배치를 바로 조인하는 시간 가변 파이프라인 대신 동일 입력을 유지해 배치 간섭을 비교한 것이다. 호스트 간 지속 네트워크 전달 부하는 이번 동시 성능 시험에 포함하지 않았다.

각 수치는 반복별 두 원천 중 큰 p99의 중앙값이다. 전체 반복 통과는 양 원천·양 클라이언트의 개별 baseline 기준을 모두 만족한 경우다. 대량 수집 동시 조건의 수치는 완료된 2회 중앙값이고, 3번째 OOM은 별도 실패로 보존했다.

| 조건 | 원천 수집 | Linux p99 ms | Windows p99 ms | 기존 왕복 지연 기준 |
| --- | --- | --- | --- | --- |
| 조회만 수행 | 5,000행·100ms | 29.43 | 42.88 | 0/3 |
| 조회와 원본 저장 C | 5,000행·100ms | 30.62 | 47.97 | 1/3 |
| 오프라인 연산 CPU·데이터 C 공유 | 없음 | 12.86 | 14.93 | 2/3 |
| 오프라인 연산 CPU만 분리 | 없음 | 16.30 | 18.51 | 0/3 |
| 오프라인 연산 데이터 D만 분리 | 없음 | 19.63 | 22.04 | 1/3 |
| 오프라인 연산 CPU·데이터 D 분리 | 없음 | 8.95 | 10.98 | 3/3 |
| 분리 배치와 대량 수집 | 5,000행·100ms | 43.53 | 50.85 | 0/2·추가 OOM 1회 |
| 분리 배치와 제한 수집 | 100행·200ms | 12.32 | 13.40 | 2/3 |
| 상주 역할과 정렬 128MB 보완 | 100행·200ms | 13.25 | 13.03 | 2/3 |

오프라인 CPU·데이터 분리 3회는 발송 대기 포함 p99의 같은 baseline 비교도 통과했다. 그러나 이 값은 업무 절대 SLA의 승인과 다르다. 제한 수집의 실패 반복은 Windows p99 56.39ms, 보완 프로파일의 실패 반복은 68.21ms였다. 중앙값이 좋아도 이 실패를 지우지 않는다.

정상 완료한 연산 20회 모두 같은 100만 행 결과 SHA256와 실제 spill을 확인했다. 조인 peak temp는 37.47~42.66MiB, 정렬은 100.91~166.13MiB였다. 제한 수집·보완 조건 6회 모두 worker 실행 구간에 Backfill 배치가 진행됐고, 두 원본 Compaction도 완료됐다. 각 배치 payload·커서·건수·SQLite integrity_check를 검증했다. OOM 조건도 별도로 확인해 수집·Backfill 영속 원본의 정합성이 유지됐다.

## 원인 해석

원천 조회가 유일한 원인은 아니다. 수집 SQL을 0회로 만든 오프라인 연산에서도 지연 초과가 재현됐다. CPU만 분리하고 데이터 C를 공유한 한 반복에서는 Windows p99가 207.97ms였고, Linux 완료 TPS는 원천당 목표 180보다 낮은 약 152까지 내려갔다. 이 반복의 발송 대기 포함 Windows p99는 약 993ms였다.

반대로 조인·Compaction과 원본 저장을 제거한 5,000행 조회 경로만으로도 0/3회 통과했다. 따라서 연산을 옮기는 것만으로 원천 수집 예산을 없앨 수 없다. 이 조건의 수집 SQL 실행 시간 평균은 약 3.50~5.07ms/회, 운영 UPDATE의 EXPLAIN 실행 p99는 0.265~0.456ms였지만 Windows 왕복 p99는 23.42~76.94ms였다. 서버 SQL 실행 시간만으로 전체 지연을 설명할 수 없다.

source CPU quota throttling은 전체 완료 조건에서 0회였고 WALWrite·WALSync 대기가 관측됐다. 극단적인 CPU만 분리 반복에서 평균 WAL sync는 약 5.34ms, CPU·데이터 분리 반복에서는 약 2.66~2.92ms였다. 다만 C 장치의 1초 집계 전송 지연 p95가 짧아도 개별 fsync tail이나 VM scheduling을 배제할 수 없고, WAL 통계에도 descheduling 시간이 섞일 수 있다. 이 결과로 물리 SSD 포화나 CPU 단독 병목을 확정하지 않는다.

CPU 또는 디스크 경로를 하나만 분리한 효과는 반복별로 일정하지 않았고, 둘을 함께 분리한 오프라인 구성만 세 번 모두 통과했다. 원천 조회 경로와 공유 실행 환경 간섭이 각각 존재한다는 것은 확인했으나 CPU·물리 디스크·WSL 파일 공유·host scheduling의 기여율을 수치로 분해한 것은 아니다. 캐시 flush·호스트 독점·별도 물리 VM kernel이 통제되지 않았다.

조회만과 원본 저장 조건의 실제 조회 횟수는 비슷했지만 baseline과 호스트 상태가 달라 원본 커밋만의 지연 비용을 인과 수치로 확정하지 않는다. 특히 첫 원본 저장 조건은 직전 baseline 자체가 높아 상대 기준을 통과했다. 운영 승인에는 건강한 baseline 고정과 절대 SLA가 필요하다.

제한 수집의 SQL 실행 평균은 약 0.072~0.225ms/회로 줄었지만 한 반복에서 운영 지연이 여전히 실패했다. 상주 역할·128MB 정렬 보완도 2/3회였다. 현재 Docker Desktop에서 대량 수집·원본 저장·조인·Compaction을 함께 운영하는 프로파일은 미승인으로 유지한다. 이 환경의 개선 실측을 물리 호스트 분리 후 운영 보장으로 확장하지 않는다.

## 원본 전달과 장애 복구

완료된 이전 원본 각 200만 행의 sealed SQLite snapshot을 C 게이트웨이 spool에서 D 수신 Store로 넘겼다. 첫 파일 staging 1MiB 뒤 전달 프로세스를 강제 종료했을 때 manifest·ACK는 없었다. 원천 DB 두 개를 실제 정지한 뒤 spool에서 재전달해 checksum·cursor·건수 검증과 FULL receipt 확정 후 ACK했다. 같은 snapshot 재전달은 추가 receipt 0건이었다. C→D 파일 릴레이 시험이며 TCP 단절이나 네트워크 전송 성능 시험은 아니다.

수신 원본만 읽는 network none 컨테이너에서 200만 결과 행의 전체 조인을 실행했다. 실제 spill 2.375MiB가 생긴 뒤 컨테이너를 kill했고 결과 manifest는 게시되지 않았다. 새 attempt가 57.57초에 전체 결과를 재계산했으며 SHA256는 7d9f388e5c508412bb9f84a6a4036fe2ae0e43684c7b98dd469e3e7dc522abd1로 이전 독립 검증 결과와 같았다. 이전 attempt의 결과 게시 CAS는 0건, 현재 attempt는 1건이었다. 실행 내부 중단점부터 재개한 것이 아니라 영속 원본에서 재실행한 결과이며 1회 복구 시간은 SLA가 아니다.

별도 대량 수집 동시 조건에서는 64MB 정렬 한도에서 OOM이 1회 발생했다. 두 Compaction과 양 원천 수집은 정상 종료했고, Live·Backfill 원본의 checksum·커서 정합성과 결과 manifest 미게시를 확인했다. spill 지원이 임의의 작은 메모리에서 모든 쿼리 완료를 보장하지 않는다는 실패 증거로 보존한다. 정렬 128MB 보완은 3회 완료했지만 운영 p99까지 3/3회 통과한 것은 아니다.

## 적용할 배치 프로파일

생산 원천 호스트에는 수집 SQL 이외의 조인·spill·Compaction을 두지 않는다. 로컬 파일·COM 전용 소스 때문에 bridge가 필요한 경우에도 작은 읽기와 영속 전달만 수행한다. 원격 접근 가능한 DB·파일은 게이트웨이 어댑터가 같은 resource_group 예산을 받아 읽는다. 파일 서버 역시 읽기 대역·요청률·운영 파일 지연을 원천 예산에 포함한다.

게이트웨이는 원본·커서의 단일 writer와 수집용 CPU·메모리·공간 예약을 갖는다. 연산 호스트로는 확정된 불변 세그먼트와 manifest를 전달한다. 수신 checksum·길이·Coverage를 검증하고 receipt를 영속 확정한 뒤 ACK하며, ACK 유실은 같은 snapshot/batch 정체성으로 재전송한다. 게이트웨이는 수신 ACK와 보존 정책을 모두 충족하기 전 원본을 회수하지 않는다. 원천 cursor, 수신 receipt, 변환 job 상태를 각각 독립 ledger로 유지한다. 연산은 수신 Store 확정 입력만 사용한다. LOCAL_DURABLE과 별도 장치·호스트에 수신된 REPLICATED를 구분하며, 게이트웨이 장치 손실까지 원천 재조회 없이 견뎌야 하는 프로파일은 REPLICATED 이전 입력을 해당 보장 범위로 표시하지 않는다.

활성 SQLite WAL을 네트워크 공유 디렉터리로 두지 않는다. 로컬 writer가 닫고 checkpoint한 snapshot 또는 SQLite 지원 백업 경로로 확정 세그먼트를 만든다. [SQLite WAL의 같은 호스트 전제](https://www.sqlite.org/wal.html)를 따른다. immutable 접근은 이처럼 변경되지 않는 입력에만 적용한다.

연산 호스트는 작업별 프로세스·cgroup 또는 Job Object와 합계 자원 예약을 모두 적용한다. 원천 네트워크·계정을 주지 않고 입력 manifest를 pin한다. scratch에는 spill뿐 아니라 export·중간 DB·결과 staging·이전/새 압축 세대·실패 attempt 잔여물을 포함한다. Compaction은 기본 동시성 1로 연산 호스트에서 수행하고 원천 cursor를 변경하지 않는다. 결과와 새 압축 generation은 Store가 checksum·현재 lease/attempt를 확인한 뒤 게시한다.

원천별 시작 예산은 Live·Backfill 합계 SQL 1개, 100행 또는 1MiB, 읽기 시작 간 최소 200ms다. 정상 상태의 4:1 배분은 이론상 Live 400행/초·Backfill 100행/초다. 200만 행 Backfill에는 중단 없는 상한 속도에서도 약 5.56시간이 걸린다. 유입량이 Live 몫보다 크거나 과거 회수 예상이 원천 보존 만료를 넘으면 승인된 replica·CDC·백업 export 또는 유지관리 시간대가 필요하다. 운영 telemetry 이상 시 Backfill을 먼저 회수하고 신규 읽기를 멈추며, 나빠진 baseline으로 허용 지연을 늘리지 않는다.

Docker 시험에서는 원본 저장과 연산을 D의 같은 장치에 두었다. 이는 생산 디스크와의 간섭을 줄인 프로파일이며 Capture Store와 scratch 간 I/O hard isolation 증거는 아니다. 실제 배치는 게이트웨이 원본 장치와 연산 scratch 장치를 분리하거나 적용을 검증한 storage QoS를 사용하고 ACK 지연을 부하 시험에 포함한다. 현재 Docker 커널은 blkio bps/iops 제한을 지원하지 않아 제한을 적용했다고 주장하지 않는다.

현재 C/D 실측에는 Windows bind mount와 WSL 파일 공유 비용이 포함된다. 일반 Linux 배치는 로컬 ext4/xfs 또는 검증된 Docker local volume을 사용하고 물리 장치 매핑을 별도로 확인한다. [Docker WSL 지침](https://docs.docker.com/desktop/features/wsl/best-practices/)의 Linux 파일시스템 권장과 이번 NTFS 장치 비교를 구분한다.

## 출시 통과 조건

원천 재조회 없는 복구는 통과했지만 현재 Docker 동시 운영 프로파일은 미승인이다. CPU·데이터 경로를 분리한 오프라인 연산의 3회 단기 통과만 확인했다. 이 환경에서 같은 PC에 생산 원천과 전체 동시 파이프라인을 배치하는 기본안을 채택하지 않는다. 출시에는 건강한 baseline과 업무 절대 SLA를 고정한 30분 교차 시험·동일 완료 TPS·발송 대기 포함 응답·원본 ACK 지연·실제 호스트 배치를 검증한다. 원천 query audit와 checksum은 독립 판정으로 유지한다. 전원 차단·장치 손실·100회 무작위 kill·보존 만료·네트워크 중단의 전체 사양은 기존 F01부터 F24까지의 조건을 유지한다.

호스트 간 전달 시험은 staging 중 kill 시 ACK 없음, 재전송 시 동일 원본·중복 receipt 0건, receiver 영속 ACK 이후 원천 부재 replay 성공, 이전 attempt 결과 게시 거부를 추가 통과 조건으로 삼는다. 파일 릴레이에서 검증한 상태 전이를 TCP 네트워크 단절·호스트 전원 장애까지 검증한 것으로 바꾸지 않는다.

## 재현 자료

[Eidos 역할 분리 소스와 실측 증거](library-file:fde1_bGliZmlsZV9iZHJ4alB2TmlqZzNHY08wYVQwNTl3_FileDrive_a92998b5e718819185b35a25e2d63b30)

[Eidos Linux 운영 응답 원자료 1](library-file:fde1_bGliZmlsZV9HYTV6QUh4WFpxdFl3LUdCQy1QQ0h3_FileDrive_a92998b5e718819185b35a25e2d63b30)

[Eidos Linux 운영 응답 원자료 2](library-file:fde1_bGliZmlsZV9LWHVpUUdhY1VZWVd0MTJyaElySXRB_FileDrive_a92998b5e718819185b35a25e2d63b30)

[Eidos Linux 운영 응답 원자료 3](library-file:fde1_bGliZmlsZV9uc1hzamszcFhHUUU0NjZRNzVub1RB_FileDrive_a92998b5e718819185b35a25e2d63b30)

[Eidos 운영 응답과 자원 원자료](library-file:fde1_bGliZmlsZV9ESVJPU3FnV2hvWmJ4aFAxTzNwUEpR_FileDrive_a92998b5e718819185b35a25e2d63b30)

Linux 원자료 ZIP의 part 파일은 번호순으로 바이트 연결해 원래 JSONL을 복원한다. 소스 묶음에는 전체 판정 JSON·실패 기록·복구 기록·프로파일·Docker 모델·실행 방법을 포함한다. ZIP 무결성과 각 파일의 10MiB 이하 크기를 확인했다.

# 제한 수집 실패 원인과 실제 Governor 검증

2026년 10월 17일. 수집 배치 허가와 연산 프로세스 제어를 실제로 구현해 시험했다. Governor off는 전체 운영 기준 1/3회, on은 2/3회 통과했다. 감속·중단 기능은 작동했고 변환 결과도 유지됐지만 현재 Docker Desktop 구성의 생산 배치 승인은 보류한다.

## 실패 원인을 좁힌 결과

기존 제한 수집의 정상 반복은 원본 커밋 p95 약 8~14ms, 실패 반복은 약 62~66ms였다. 다만 실패 반복의 지연 초과 요청 상당수는 원본 커밋과 겹치지 않았다. 실패한 두 반복의 수집 SQL 서버 실행 시간 합계는 원천당 약 32~52ms였는데, 수집기에서 관측한 한 번의 읽기는 최대 227~279ms였다. 지연을 수집 SQL executor 실행이나 원본 커밋 하나로만 설명할 수 없다. 서버 계획·대기·전송·클라이언트 실행 시간은 executor 시간과 구분한다.

이전 제한 수집 실패 두 건은 운영 부하 생성기 재시작 약 23초·26초 뒤 시작된 첫 작업이었다. 정상 반복은 재시작 약 109~607초 뒤였다. 시작 직후의 영향이 가능한 교란 요인이므로 이번에는 장시간 예열과 역순 대조를 사용했다. 충분히 예열된 동시 실행에서도 실패가 재현돼 시작 직후 영향만을 원인으로 보지 않는다.

새 대조는 조회만, DB 조회 없이 동일 원본 쓰기만, 수집·원본 저장, 조인·Compaction 동시 실행을 분리했다. C와 D는 다른 물리 NVMe다. Windows 바인드의 C와 D 및 Linux native volume을 비교했으며 native volume과 원천 PostgreSQL은 C의 같은 Docker VHD를 공유한다. 드라이브 또는 컨테이너가 다르다는 사실을 전체 저장 경계 분리로 표현하지 않는다.

| 조건 | 원천 데이터 조회 | 원본 저장 경로 | 왕복 지연 기준 통과 | 발송 대기·완료 TPS 포함 통과 |
| --- | --- | --- | --- | --- |
| 원천-only 운영 | 없음 | 없음 | 2/2 | 2/2 |
| 100행 조회만 | 있음 | 없음 | 1/2 | 1/2 |
| 동일 payload 합성 저장 | 없음 | D Windows 바인드 | 2/2 | 2/2 |
| 동일 payload 합성 저장 | 없음 | C Windows 바인드 | 2/2 | 2/2 |
| 동일 payload 합성 저장 | 없음 | C native volume | 1/2 | 1/2 |
| 100행 수집과 저장 | 있음 | D Windows 바인드 | 2/2 | 2/2 |
| 100행 수집과 저장 | 있음 | C native volume | 2/2 | 1/2 |
| 수집·조인·Compaction 동시 | 있음 | D Windows 바인드 | 1/2 | 1/2 |

대조는 각 약 40초씩 정방향·역방향 두 번 실행했다. 100행 조회만의 첫 실패는 한 Windows 원천 p99가 기준을 약 0.11ms 넘은 경계값이었다. 이를 큰 조회 병목의 단독 증거로 확대하지 않는다. D 수집·저장 단독은 두 번 통과했지만 동시 연산은 한 번 Windows p99 80.94ms로 실패했다. 다른 native volume 조건에서도 실패가 있어 Windows 바인드 또는 SQLite 저장 알고리즘 하나를 유일한 원인으로 확정하지 않는다.

재현된 동시 실행 실패에서 Linux 타이머 p99는 약 0.42ms인 반면 Windows 운영 프로브 내부 타이머 p99는 약 79ms였다. 이는 Windows 측 실행 경로의 지연이 섞였다는 증거이나, 같은 프로브 프로세스의 runtime 영향과 호스트 전체 scheduling을 구별하기 위해 별도 Windows 프로세스 타이머도 추가했다. 그 독립 타이머는 후속 비교에만 존재하며 앞선 실패의 호스트 전체 정지를 증명한 것으로 사용하지 않는다.

직접 쿼리 executor·SQLite 다중 writer 충돌보다는 원천 커밋 경로와 공유 실행 환경의 간섭이 더 강하게 지지된다. 활성 수집 DB에는 단일 writer만 있고 Compaction·조인은 별도의 sealed 입력을 읽는다. 원본·커서 정합성 오류도 없었다. 다만 Windows·WSL 저장 동기화, 원천 DB 자체의 주기 작업, 발행된 I/O의 잔여 영향과 외부 호스트 부하의 기여를 완전히 분해한 것은 아니다.

## 구현한 Governor

C# 수집기는 배치마다 Python Governor의 실제 허가를 받는다. DB별 활성 슬롯 1개를 Live와 Backfill이 공유한다. UUID token·실행 ID·epoch·유효시간·행수·주기를 전달하고, 원본과 커서의 FULL WAL COMMIT 뒤 완료 ACK로 슬롯을 돌려준다. 잘못된 token은 거부하고 완료 재전송은 멱등 처리한다. 오류 또는 완료 미확인 슬롯은 자동 재사용하지 않는다. 이 Python 구현은 시험용 실행 구성이고 제품 코어의 C#·Go 언어 선정은 변경하지 않는다.

| 상태 | 수집 허가 | 연산 실행 |
| --- | --- | --- |
| NORMAL | 최대 100행·200ms, Live 4 대 Backfill 1 | 조인과 Compaction 허용 |
| DEGRADED | Live만 최대 25행·1초 | Compaction 정지, 조인 약 25% 시간 배분 |
| PAUSED | 새 수집 허가 금지 | 연산 프로세스 그룹 SIGSTOP |
| RECOVERING | Live만 최대 50행·500ms | Compaction 정지, 조인 약 50% 시간 배분 |

운영 샘플은 약 100ms마다 전달하고 최근 1초 지연을 평가한다. 고정된 p99 한도 초과, 단일 지연의 한도 2배 초과, telemetry 500ms 만료, 커밋 75ms 초과, 완료 미확인이 중단 조건이다. p95 경고 또는 커밋 25ms 초과는 감속 조건이다. 정상 복구는 2초 후 DEGRADED, 4초 후 RECOVERING, 6초 후 NORMAL로 진행한다. 이 값은 이번 실측 프로파일이며 기존 출시 시험의 긴 안정 관찰을 대신하지 않는다. 짧은 창의 특히 Windows p99는 표본이 적으므로 단일 큰 지연과 저장 지연을 함께 사용했다.

조인과 두 Compaction은 별도 프로세스 그룹으로 시작 전 정지 상태를 확인하고 실행한다. .NET 조인 wrapper와 DuckDB 자식을 함께 제어한다. 제어 파일의 owner·monotonic expiry가 맞지 않거나 오래되면 정지한다. CPU 2개·메모리 1536MiB의 전체 OS 제한도 유지한다. SIGSTOP은 실행을 멈추는 수단이며 이미 발행된 저장 요청을 취소하거나 메모리를 회수하는 수단으로 표현하지 않는다. [Linux signal 문서](https://man7.org/linux/man-pages/man7/signal.7.html)와 [Docker 자원 제한](https://docs.docker.com/engine/containers/resource_constraints/)의 실행 경계를 따른다.

이 시험은 작은 정수 행과 인덱스 keyset 수집이다. payload 1MiB 검사는 있지만 큰 행의 스트리밍 메모리 상한을 검증한 것은 아니다. SQL timeout은 1초이며, PAUSED가 진행 중 원격 SQL의 즉시 취소 완료를 뜻하지 않는다. 제어 서비스 재시작 후 소유권 재조정·원격 취소 확인·실제 Win7 bridge의 전체 계약은 출시 시험으로 남는다.

## 고정 기준에서의 on off 비교

원천당 Linux 180TPS와 Windows 20TPS의 합 200TPS를 목표로 유지했다. 최초 원천-only 60초 baseline에서 원천·클라이언트별 max(baseline×1.10, baseline+5ms)를 계산하고 이후 상향하지 않았다. 왕복 p99 한도는 Linux 약 23.80~24.03ms, Windows 약 25.64~26.80ms다. 발송 대기 포함 p99도 별도로 동결하고 완료 TPS가 목표의 95% 이상인지 검사했다. 이전 시험과 baseline·계측이 달라 이전 절대 한도를 충족했다고 연결하지 않는다.

같은 이미지·source fixture·원본·SQL·OS 한도에서 90초 수집을 세 쌍 비교했다. 두 번째 쌍은 on/off 순서를 반대로 했다. 측정은 시작·종료 여유를 포함해 약 93초이며, 연산이 끝난 뒤의 지연도 포함한다. 마지막 쌍은 양 조건 모두 telemetry 입력을 2초 버렸다. off는 감속하지 않고 on은 실제 freshness 판정으로 중단한다.

| 조건 | 반복 1 Windows p99 ms | 반복 2 | 반복 3 | 전체 운영 기준 |
| --- | --- | --- | --- | --- |
| Governor off | 12.90 | 51.24 | 62.23 | 1/3 |
| Governor on | 12.01 | 24.71 | 44.76 | 2/3 |

표의 p99는 각 실행에서 두 원천 중 큰 값이다. 합격은 각 원천과 클라이언트의 개별 한도·요청 오류·발송 대기·완료 TPS를 모두 검사한다. Governor on의 조인 실행 구간만 보면 왕복 지연은 3/3회 통과하지만 발송 대기 포함 지연은 2/3회였다. 그 구간만 골라 전체 실행의 실패를 합격으로 바꾸지 않는다.

off/on의 조인·Compaction 작업은 각각 3/3회 완료됐고 결과 100만 행의 SHA256가 기존 독립 검증값과 일치했다. 모든 수집 원본의 payload·건수·cursor·integrity_check도 일치했다. 두 대조 실행에서는 probe_done 이후 Docker CLI가 기한 안에 종료되지 않아 해당 수집 컨테이너를 종료한 기록이 있다. 이를 모든 역할의 정상 종료로 표시하지 않으며 원자료에 보존했다.

수집 처리량은 실행 전체 구간 기준 원천당 off 약 471~476행/초, on 약 169~296행/초였다. 각 쌍의 감소는 약 38~64%다. 감속·중단 비용을 제외한 성능으로 표현하지 않는다. Live와 Backfill은 모두 진전했지만 실제 유입량의 신선도 SLA는 이 정적 fixture에서 검증하지 않았다. 현장 유입량과 Backfill 보존 만료를 실측된 최소 처리량에 맞춰 승인해야 한다.

## 중단 기능과 운영 보호를 구분한 판정

세 Governor 실행 모두 PAUSED 진입 0.5초 뒤의 새 수집 시작은 클라이언트 로그에서 0회였다. 마지막 실행은 PostgreSQL pg_stat_activity의 쿼리 시작 시각을 별도 관측해 수집 SQL 443회 전부를 감사했고 같은 위반이 0회였다. 앞선 두 Governor 실행에는 이 서버 시각 감사가 없으므로 같은 범위로 확대하지 않는다.

정지 상태가 연속으로 관측된 연산 구간 86개에서 CPU 시간 증가의 관측 최대는 0초였다. 부모만 멈추고 DuckDB가 계속 실행한 문제는 관측되지 않았다. 잘못된 token·중복 완료·stale telemetry·미확인 슬롯 봉쇄 사전 시험도 통과했다. 실제 원격 SQL 취소·제어 서비스 재부팅을 검증한 결과로 대체하지 않는다.

마지막 실패의 59~65초에는 PAUSED 상태이며 서버 수집 SQL 0회·클라이언트 새 읽기 0회·배치 커밋 완료 0회였다. 조인·Compaction은 이미 55.8초에 끝났다. 그런데 이 구간의 원천 평균 WAL sync는 약 7.65~7.74ms였고, 이후 66~71초 정상 구간은 약 2.66~3.10ms였다. WALWrite·WALSync 대기도 함께 늘었다. 이는 수집기가 새 쿼리를 계속 실행해서 생긴 중단 실패와 구별된다. [PostgreSQL 통계 문서](https://www.postgresql.org/docs/16/monitoring-stats.html)의 WAL 대기·누적 시간 범위를 따른다.

이때 물리 C 장치의 1초 집계 전송 지연 p95는 약 0.15ms이고 D는 0이었다. 이를 물리 SSD 포화의 증거로 사용하지 않는다. 원천 vCPU의 순간 포화도 일부 있었고, 자체 ANALYZE·checkpoint를 정지하지 않은 환경이다. 저장 동기화·실행 대기·주기 작업과 공유 호스트의 영향을 더 낮은 계층으로 분해하지 못했다.

별도 데이터 작업 없는 대조에서는 동일 기준으로 디스크 기반 제어 heartbeat와 tmpfs 기반 제어 heartbeat가 각각 통과했다. Windows p99는 약 11.45ms와 13.40ms였다. heartbeat 저장만으로 실패를 재현하지 못했으므로, tmpfs로 바꾸면 전체 파이프라인이 해결된다고 주장하지 않는다.

![Governor 실패 구간: 중단과 운영 지연](library-file:fde1_bGliZmlsZV9UWnd3cFpaNDVYR3pYYzR6czA1ejBn_FileDrive_a92998b5e718819185b35a25e2d63b30)

회색은 PAUSED, 노란 구간은 59~65초다. 초별 p99는 원인 진단용이며 합격 판정은 전체 약 93초 구간으로 유지한다.

## 사양에 반영할 운영 결정

1. PAUSED는 새 작업 허가가 중단됐다는 상태다. 생산 SLO가 회복됐다는 뜻으로 표시하지 않는다. 제어 상태와 관측된 운영 HEALTHY·VIOLATED·UNKNOWN을 따로 관리한다. 새 수집·연산이 없는데 위반이 지속되면 공유 환경 또는 원천 커밋 경로의 이상으로 분류하고 자동 증속하지 않는다.

2. 같은 Docker Desktop의 CPU·메모리 제한과 프로세스 정지는 유지하되 생산 응답의 I/O 격리 보장으로 승격하지 않는다. 생산 원천, 게이트웨이 원본 저장, 연산 scratch를 실제로 분리하고 원천 DB 자체의 유지관리 부하에서도 건강한 baseline·절대 업무 SLA를 확인한다. 이번 결과는 물리 호스트 분리 시험이 아니다.

3. 수집 시작·종료, SQLite checkpoint·flush, 파일 세대 교체·GC도 자원 예산에 넣는다. 배치 허가만 제한하고 lifecycle I/O를 제외하지 않는다. 상주 Capture Store와 검증된 유지관리 허가를 사용하며, 작업 결과·배치 커밋 이후의 지연을 시험에서 제외하지 않는다.

4. 제어 heartbeat·허가는 작은 IPC 또는 메모리 경로를 우선하고 raw·scratch와 분리한다. 다만 이번 tmpfs 대조는 단독 제어 비용 시험이며 전체 동시 프로파일의 합격 근거가 아니다. bulk 연산의 시작부터 마지막 저장 동기화와 잔여 영향까지 검증한다.

5. Backfill·Compaction은 감속 시 먼저 양보한다. 이번 on의 실측 처리량을 기본 성능 약속으로 사용하지 않고 유입량·보존 만료·최악 중단을 포함해 승인한다. 부족하면 승인된 replica·CDC·백업 export·유지관리 시간대로 옮기며 원천 예산을 임의 증대하지 않는다.

6. 출시에는 기존 30분 교차 시험·실제 source driver·OS·물리 배치와 업무 SLA를 유지한다. 이번의 기능 통과와 2/3회 운영 통과를 생산 보장이나 F01~F24 전체 합격으로 바꾸지 않는다. 코어 언어 선정 보류와 확장 어댑터 구조도 유지한다.

## 재현 코드와 측정 원본

[eidos-governor-source-results.zip](library-file:fde1_bGliZmlsZV9BM2llR2o5b3hxMDlkQWhiR0c2SjNR_FileDrive_a92998b5e718819185b35a25e2d63b30)

[eidos-governor-other-traces.zip](library-file:fde1_bGliZmlsZV9YcjdyX0VsT0pLU1VSVWVVOTNHNTFn_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-101701-linux-01.zip](library-file:fde1_bGliZmlsZV9lQmZKVEJNSjl0a2NhLVhqcGRSQ0tR_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-101701-linux-02.zip](library-file:fde1_bGliZmlsZV9QVHkyZVg1M19XMXFoNlctUmhBNTFn_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-101701-linux-03.zip](library-file:fde1_bGliZmlsZV9IN0hJX0d0QnVXYU9pdHNtY3JSU0Vn_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-110128-linux-01.zip](library-file:fde1_bGliZmlsZV9uWTFmMDV6bzQ2TlhySldEN2E4OTdR_FileDrive_a92998b5e718819185b35a25e2d63b30)

Linux JSONL part는 실행 ID별 번호순으로 연결한다. 모든 ZIP 무결성과 10MiB 이하 크기를 확인했다. 소스 묶음의 README는 fixture·기존 이미지 의존성, 경로와 계측 커버리지를 명시한다.

# WAL 지연 원인 분리와 Governor 재검증

2026년 10월 17일. 유지관리 대조 10회, 저장 경로 대조 4회, 기존·수정 Governor 교차 6회를 실행했다. 수정 구성은 동결된 운영 기준을 3/3회 통과했다. 같은 시점의 기존 구성도 3/3회 통과했으므로, 이전 WAL 지연의 원인이 이번 변경으로 해결됐다고 판정하지 않는다. 생산 배치 승인은 계속 보류한다.

## 세 가설의 판정

| 가설 | 관측과 대조 | 판정 |
| --- | --- | --- |
| 원천 checkpoint·자동 유지관리 | 강제 CHECKPOINT 2/2 통과. VACUUM 조건은 실패했으나 큰 지연은 약 34초의 VACUUM보다 먼저 발생. 유지관리 억제·수집 없는 native 연산에서도 실패 | 이번 실패의 필수 원인 또는 단독 원인이라는 근거 부족 |
| Docker Desktop·공유 호스트 경로 | 같은 C 장치에서 Windows 바인드 연산 2/2, 원천과 Docker VHD를 공유한 native 연산 1/2 통과. native 실패의 늦은 구간에서 독립 Windows 타이머도 지연 | 공유 실행 경로의 간섭이 포함된다는 증거. Docker 자체 결함·guest filesystem·host scheduling의 기여율은 미확정 |
| 작업 종료 후 잔여 I/O | native 계산은 9.1초에 끝났지만 62~64초에도 요청 지연. 해당 시기 C 물리 전송 지연은 낮고 컨테이너별 I/O 대기열 미노출 | 종료 후 지연은 재현. 이를 해당 작업의 미완료 I/O로 귀속할 직접 증거는 없음 |

이전의 늦은 7.7ms WAL sync 현상을 동일한 원인으로 다시 만들었다고 주장하지 않는다. 이번에는 유지관리 없는 초기 실패에서 평균 WAL sync 약 5.3~5.9ms가 관측됐지만, 측정 가능한 늦은 실패 구간의 WAL sync는 약 2.3~3.0ms였다. 운영 지연·WAL 지연·Windows 실행 지연을 같은 현상으로 합치지 않는다.

## 유지관리 대조

원천당 Linux 180TPS와 Windows 20TPS, 합 200TPS를 유지했다. 기존 20261017-101701 baseline에서 동결한 Linux p99 약 23.80~24.03ms, Windows 약 25.64~26.80ms와 개별 발송 대기·완료 TPS·오류 기준을 그대로 사용했다. 새 baseline으로 한도를 높이지 않았다.

각 조건은 90초, 수집은 처음 30초만 실행해 이후 구간을 관측했다. 정방향·역방향 두 번씩 실행했다. 억제 조건은 autovacuum off, checkpoint_timeout 1시간, max_wal_size 8GiB이며 각 조건 전에 CHECKPOINT를 완료하고 예열했다. 이는 원인 분리용 설정이다. fsync·synchronous_commit·full_page_writes를 끄지 않았고, 종료 후 원래 유지관리 설정을 복원했다.

| 조건 | 왕복 지연 통과 | 발송 대기·TPS·오류까지 포함 |
| --- | --- | --- |
| 원천-only, 유지관리 억제 | 2/2 | 2/2 |
| 수집·조인·Compaction, 자동 유지관리 정상 | 2/2 | 1/2 |
| 같은 작업, 유지관리 억제 | 2/2 | 2/2 |
| 같은 작업, 약 34초에 CHECKPOINT 강제 실행 | 2/2 | 2/2 |
| 같은 작업, 약 34초에 VACUUM ANALYZE 강제 실행 | 1/2 | 0/2 |

CHECKPOINT는 통계의 완료 증가와 약 145~182ms의 실행 기록으로 확인했다. VACUUM은 약 71~120ms 실행됐다. 두 번째 VACUUM 조건은 시작 0~19초부터 크게 느렸고, 당시 checkpoint·자동 유지관리 관측은 0회, WAL sync 평균은 두 원천 약 5.86·5.31ms였다. 아직 발행하지 않은 VACUUM이 이 초기 지연을 만들었다고 해석할 수 없다. 전체 조건별 통과율만 보면 VACUUM 탓으로 잘못 결론 내릴 수 있으므로 실행 시각을 함께 판정한다.

늦은 55~65초 구간의 WAL sync는 첫 VACUUM 반복 약 2.91·2.97ms, 두 번째 약 2.34·2.69ms였다. 원천-only 정상 반복 같은 구간은 약 2.61·2.66ms였다. 늦은 운영 지연을 이전 7.7ms WAL 현상의 재현으로 표시하지 않는다.

## 저장 경로와 잔여 영향

수집을 실행하지 않고 유지관리를 억제한 뒤, 같은 C 물리 장치에서 연산 scratch만 Windows 바인드와 Linux native volume으로 바꿨다. CPU 2개·메모리 1536MiB·같은 입력·조인·Compaction을 유지하고 역순 반복했다. 결과를 보관해 실험 중 scratch 삭제를 피했다. 바인드와 native는 같은 물리 장치지만 파일시스템·가상화 경로가 다르므로 이 대조는 전체 경로 효과이며 한 내부 모듈만의 효과가 아니다.

Windows 바인드의 계산 완료는 약 24.8~25.5초, native는 약 9.1~10.9초였다. native가 더 빨랐지만 첫 native 반복은 Windows 운영 p99 약 40.64ms로 실패했다. 두 번째 native는 통과했다. 원천 전후 통계에서 두 native 반복 모두 수집 데이터 쿼리·checkpoint·자동 유지관리 증가 0회를 확인했다.

첫 native의 55~65초 독립 Windows 타이머 p99는 24.96ms, 최대 31.36ms였다. 같은 구간의 정상 native 반복은 p99 15.75ms, 최대 16.53ms였다. 계산은 이미 9.1초에 끝났으므로 실행 중 연산 CPU만으로 설명되지 않으며, DB를 조회하지 않는 별도 프로세스에도 지연이 나타났다. C 물리 장치의 1초 집계 전송 지연 p95는 약 0.119ms, 순간 queue 최대 1이었다. 물리 SSD 포화라고 확정하지 않는다.

다만 Windows 파일 공유·Docker VHD·guest와 host의 저장 동기화·host scheduling·외부 활동을 완전히 분리하지 못했다. 계측 가능한 늦은 D 쓰기는 작은 양이고 지속 queue도 없었지만, 계층별 요청 소유권을 추적하지 못했으므로 잔여 I/O가 없었다고도 선언하지 않는다. 커널·드라이버 단계의 원인까지 확보하지 못한 상태다.

[Docker WSL 문서](https://docs.docker.com/desktop/features/wsl/best-practices/)는 Linux 파일 경로의 성능 이점을 설명하지만, 빠른 경로가 원천과의 자원 격리를 보장한다는 뜻은 아니다. 이번 결과에서는 native volume을 원천과 같은 Docker VHD에 모으는 배치를 보호 전략으로 채택하지 않는다.

## 구현한 보호 후보

원천은 C의 기존 PostgreSQL volume, 수집 원본과 무거운 연산은 D 바인드에 둔다. 공통 제어 파일은 native disk에서 shared memory IPC로 옮겼다. Linux에서는 broker의 shareable IPC namespace와 /dev/shm/eidos를 공유하고, worker는 원천 자격증명과 네트워크 없이 실행한다. raw·cursor·결과의 영속 저장과 제어 heartbeat의 휘발성 경로를 구분한다. IPC 만료와 실행 ID 검사는 유지한다.

| 변경 | 이번 구현 |
| --- | --- |
| 원천 상태 피드백 | WAL write·sync 누적 시간을 약 1초 창으로 계산, source health 2초 만료 시 새 허가 중단 |
| WAL 압력 | durable 경계 평균 4.5ms 초과는 감속, 7ms 초과는 중단 |
| 유지관리 판단 | 원시 유지관리 관측을 보존. 유지관리와 WAL 3.5ms 초과가 함께 있을 때 보호 경보 전달. 존재만으로 멈추지 않음 |
| 연산 중첩 | Compaction 1→Compaction 2→조인 순서, 한 번에 한 그룹. NORMAL에서 Compaction 약 50%, 조인 약 75% 시간 배분 |
| 완료 경계 | 기존 Flush(true) 유지, 결과 부모 디렉터리 fsync 후 worker 완료 게시 |
| 종료 후 drain | 실제 worker 완료를 Supervisor 역할의 하네스가 감지해 15초 허가 중단. 이후 기존 2·4·6초 회복 단계 적용 |
| GC·삭제 | 모든 운영 측정 구간과 반복 사이에서 scratch 삭제를 미룸. 제품에서는 예약 공간과 별도 유지관리 예산으로 실행해야 함 |

WAL 지표는 write와 sync 시간을 함께 사용한다. 동기화 방법에 따라 시간의 집계 위치가 달라지므로 이름만 보고 wal_sync_time 하나를 비교하지 않는다. 이번 원천은 fdatasync를 유지했다. [PostgreSQL 통계 정의](https://www.postgresql.org/docs/16/monitoring-stats.html)를 따른다. 유지관리 억제를 생산 설정으로 채택하지 않으며, checkpoint 주기·복구 시간·WAL 공간의 trade-off는 [PostgreSQL WAL 설정](https://www.postgresql.org/docs/16/runtime-config-wal.html)에 맞춰 별도 DBA 정책으로 관리한다.

이 값은 이번 PoC 프로파일이다. 원천 health DTO의 maintenance는 보호 경보이며 maintenance_observed는 원시 관측이다. 이번에는 agent가 WAL 압력과 결합해 경보를 만들고 Governor가 감속을 수행한다. 제품 정책 소유자는 Governor다. 파일·다른 DB·장치 어댑터에는 capability별 지표를 사용하고 PostgreSQL WAL 지표를 필수로 강제하지 않는다. 실제 driver별 metric 권한·UNKNOWN 처리도 계약에 명시한다.

15초 drain은 잔여 I/O의 실측 상한을 확정한 값이 아니다. 고정된 예방 후보이며 실측 용량 비용과 함께 검증했다. source ops가 여전히 나쁘면 시간 경과만으로 NORMAL로 승격하지 않는다. 작업 시작·마지막 flush·종료·삭제까지 자원 예산에 넣되, 이번 PoC는 삭제를 운영 구간에서 분리했으며 제품 GC의 대역폭 제한 구현을 검증한 것은 아니다.

## 동일 기준 교차 검증

같은 90초 수집·같은 원본 입력·같은 OS 한도에서 기존과 수정 Governor를 세 쌍 비교했다. 두 번째 쌍은 순서를 바꿨다. 양 구성 모두 C 원천·D bulk·memory IPC·정상 자동 유지관리·측정 중 scratch 보관을 공통으로 사용했다. 따라서 이 비교는 추가 WAL 피드백·연산 직렬화·duty 제어·drain의 효과이며, 공통 배치 변경 각각의 효과를 분해한 시험이 아니다.

첫 93초는 이전과 동일한 판정 창이다. 전체 123초와 마지막 30초도 별도로 검사했다. 모두 개별 원천·클라이언트의 왕복 p99·발송 대기 포함 p99·목표 TPS 95%·오류 0건을 적용했다.

| 구성 | 첫 93초 | 전체 123초 | 마지막 30초 | 첫 93초 Windows 최대 p99 |
| --- | --- | --- | --- | --- |
| 기존 Governor | 3/3 | 3/3 | 3/3 | 8.17 / 8.49 / 8.60ms |
| 수정 Governor | 3/3 | 3/3 | 3/3 | 8.39 / 8.46 / 8.68ms |

두 구성 모두 이 짧은 시험의 SLA를 지켰다. 수정본의 지연 우위나 이전 실패 해결 효과는 식별되지 않았다. 이번 시작 시점의 운영 지연도 이전 baseline보다 낮았으므로, 이전 실행 대비 통과율 향상을 수정 효과로 연결하지 않는다.

기존 수집량은 원천당 44,200 / 44,200 / 39,875행, 수정본은 두 원천 평균 34,200 / 26,425 / 29,950행이었다. 감소는 약 23~40%다. 계산 완료는 기존 약 26~32초, 수정 약 37~42초였다. 모든 6세트와 각 역할이 정상 종료했고, 원본·커서 검증과 100만 행 결과 SHA256 일치도 확인했다. 앞선 대조까지 합쳐 18개 계산 세트의 논리 결과가 일치했다.

PAUSED 진입 0.5초 후 새 수집 시작은 클라이언트 로그에서 모든 쌍 0회였다. 같은 VM의 수집·Governor 시각을 동일 기준으로 비교해 전이 끝 경계의 clock offset 오분류를 제거했다. 수정본의 동시에 두 연산 그룹이 실행된 관측은 0회다. 실행 중 연속 정지 상태가 확인된 수정 반복의 5개 샘플 간격에서 CPU 증가 0초를 확인했다. 다른 drain은 계산이 이미 끝난 뒤라 정지 CPU 샘플이 없으며, 이를 실행 중 정지 검증으로 세지 않는다.

synthetic RPC 사전 시험은 health 결측, 높은 WAL, 유지관리 압력, 실제 drain 허가 차단과 기존 정책 분리를 확인했다. 실측 운영의 power loss·제어 서비스 소유권 복구·원격 SQL 취소·F01~F24 전체 통과를 대신하지 않는다. 기존의 원천 재조회 없는 Replay 검증도 이번에 새로 반복한 것으로 세지 않는다.

![WAL 원인 분리와 Governor 검증](library-file:fde1_bGliZmlsZV9SajVPWnNJN0JXUmVqZ2JNSUdDc0l3_FileDrive_a92998b5e718819185b35a25e2d63b30)

초별 곡선은 두 원천을 합친 진단용 p99다. 합격은 원천별 전체 판정으로 유지하며, 독립 타이머의 수집 전 구간과 native 실패의 WAL 시계열 결측을 보간하지 않았다.

## 운영 정책과 증거의 한계

현재 권고는 원천·bulk 저장 경로 분리, 작은 제어 IPC의 disk I/O 제거, 전체 작업 합계 OS 제한, 원천별 통합 허가와 압력 기반 보호를 유지하는 것이다. native volume이라는 이유로 생산 원천의 VHD에 조인·Compaction을 모으지 않는다. 자동 유지관리는 정상화한다. 실제 생산 배치는 별도 원천 호스트·게이트웨이·연산 저장 경계를 사용하고 업무 SLA와 유지관리 시간을 포함해 승인한다.

추가 직렬화·고정 drain은 보수적 후보로 남긴다. 처리량 손실이 확인됐고 지연 개선은 식별되지 않았으므로 제품 기본값으로 무조건 승격하지 않는다. 현장 유입량·Backfill 보존 만료를 만족하는 용량과 장기 운영 시험에서의 실익을 함께 확인해야 한다. 공유 호스트가 원천-only에서도 기준을 못 지키는 상황을 Eidos가 자체적으로 복구한다고 약속하지 않는다.

계측 결측도 보존했다. 첫 유지관리 대조의 독립 타이머에는 실행 인자 누락이 있었고, 경로 대조의 연속 WAL 관측기는 Docker 컨테이너 준비 전 시작 경합으로 실행되지 않았다. 경로 대조의 원천 전후 WAL·유지관리·수집 SQL 통계는 존재하지만 늦은 시점의 WAL 시계열을 만들거나 0으로 채우지 않는다. 독립 타이머는 첫 native 중간부터 수집돼 위 55~65초 비교에는 두 native 모두 200개 샘플이 있다. 마지막 교차 시험은 모든 수정 반복 전에 관측기를 복구했고 source health와 독립 타이머가 수집됐다.

재현 하네스에는 컨테이너 준비 확인·관측 오류 보존을 보완했다. 실제 측정에서 수동 재개한 관측 파일과 결측 범위는 원자료에 남겼다. cgroup v1 환경에 blkio queue·PSI가 노출되지 않아 컨테이너별 잔여 I/O 소유권을 추적하지 못했다. 앞선 일부 대조 중 수행된 분석·스크립트 준비를 포함해 공유 PC의 외부 활동도 완전히 차단하지 못했다. 운영 UPDATE를 계속하므로 캐시·HOT update·dead tuple 상태를 매회 snapshot으로 원복하지 않았다. 역순 반복으로 일부 순서 영향을 완화했지만 원천·공유 PC의 상태가 전 기간 동일했다고 가정하지 않는다. 이 제한 때문에 Docker 내부의 단일 원인과 수정의 예방 효과를 확정하지 않는다.

## 코드·판정·원자료

[eidos-wal-causal-source-results.zip](library-file:fde1_bGliZmlsZV9qR1lCLXQyZk9tbEJ0Mk16WE5PUGZB_FileDrive_a92998b5e718819185b35a25e2d63b30)

[WAL 대조 원자료 ZIP SHA256 manifest](library-file:fde1_bGliZmlsZV9xVjQ4ZzN3M3NzbEhnUzdjd0dKTjN3_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-112444-causal-observer-rest-01.zip](library-file:fde1_bGliZmlsZV9aaWcteUczM2RqV2Z2ellLU250ZzNR_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-112444-causal-observer-rest-02.zip](library-file:fde1_bGliZmlsZV9PdzVxajJTZG1qU3I4TjlRbTBMdGtn_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-112444-linux-ops-01.zip](library-file:fde1_bGliZmlsZV9IN0ZQX25oX05KdVNfMm5CZHVfd29R_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-112444-linux-ops-02.zip](library-file:fde1_bGliZmlsZV9vb1lsUFVXUUFJWGNLUzNDaklxZUNn_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-115521-linux-ops-01.zip](library-file:fde1_bGliZmlsZV9jZWtRb2JsVEZsUnZ4ZUU2WWJfQ0Vn_FileDrive_a92998b5e718819185b35a25e2d63b30)

[20261017-115521-linux-ops-02.zip](library-file:fde1_bGliZmlsZV8yaV9TMVlVMDdmYTJtSEZUS096MUln_FileDrive_a92998b5e718819185b35a25e2d63b30)

[eidos-wal-causal-other-traces-01.zip](library-file:fde1_bGliZmlsZV9CVDdKb1BLdllJVGk0WU9QN1IwX2xR_FileDrive_a92998b5e718819185b35a25e2d63b30)

[eidos-wal-causal-other-traces-02.zip](library-file:fde1_bGliZmlsZV9pWk9uMGlwMzBGMnZHVElaTjZVSVJ3_FileDrive_a92998b5e718819185b35a25e2d63b30)

[eidos-wal-causal-other-traces-03.zip](library-file:fde1_bGliZmlsZV9TekdsUzlzRkNYR2htR1Npa01FeXRn_FileDrive_a92998b5e718819185b35a25e2d63b30)

[eidos-wal-causal-other-traces-04.zip](library-file:fde1_bGliZmlsZV83YVRwSC0xR2laR1d2aTdPQXJvMDl3_FileDrive_a92998b5e718819185b35a25e2d63b30)

[eidos-wal-causal-other-traces-05.zip](library-file:fde1_bGliZmlsZV9BOEdwM2FUNEdLdjlIaGFQaHVzTl9B_FileDrive_a92998b5e718819185b35a25e2d63b30)

각 JSONL의 partNN은 해당 실행·파일별 번호순으로 바이트 연결한다. 다른 trace ZIP은 원래 파일 경로를 보존한다. 모든 ZIP CRC와 10MiB 이하 크기를 확인했으며 manifest에 SHA256를 기록했다.

# Rust Go C# 수집과 원본 저장 GC 실측

기준일 2026년 10월 18일. Rust에도 파일·PostgreSQL 수집과 동일 SQLite FULL WAL 원본·커서 트랜잭션을 구현했다. 낮은 메모리 사용량은 확인됐지만 GC 부재가 처리 시간·CPU의 일관된 우위로 이어지지 않았다. 코어 언어 선정은 보류한다.

## 동일 조건의 성능 비교

200만 행·배치 1,000 및 10,000행, 동일 DLL·원본 해시·커서 원자성을 사용했다. 모든 child는 ready gate 전에 affinity 16·17과 Job private commit 512MiB 상한을 적용했다. 원천은 같은 PC Docker PostgreSQL 16의 CPU 1개·768MiB, 원본은 native D다. 파일은 UTF-8 LF CSV 약 30.46MB다. Rust 1.92.0/postgres 0.19.14, Go 1.26.4/pgx 5.7.6, .NET 10.0.13/Npgsql 10.0.0이며 드라이버 내부 구현은 다르다. 매회 새 프로세스의 ready 이후 첫 배치·JIT·해시·로그를 포함했다. 종료 checkpoint·trace flush까지의 시간은 따로 보존했다.

다음은 상세 계측을 끄고 공통 배치 로그로 맞춘 조건별 3회, 총 36회의 처리 시간 중앙값이다.

| 소스 | 행/배치 | Rust | Go | C# |
| --- | --- | --- | --- | --- |
| file | 1000 | 3.719s | 3.676s | 3.834s |
| file | 10000 | 1.296s | 1.071s | 1.124s |
| db | 1000 | 11.746s | 8.473s | 9.361s |
| db | 10000 | 4.764s | 3.024s | 5.524s |

네 조건의 peak RSS 중앙값은 Rust 8.63–10.18MiB, Go 17.56–20.56MiB, C# 52.71–62.97MiB였다. private commit 중앙값은 Rust 3.60–4.70MiB, Go 52.64–53.64MiB, C# 27.91–31.51MiB였다. RSS는 20ms 표본 최대이며 일부 Go 실행에서 약 60MiB도 관측됐다. 공유 DLL 페이지가 포함된 RSS를 실제 물리 메모리로 단순 합산하지 않는다.

비교 전후 30초 전체 CPU 평균은 각각 22.15%·20.98%였고 Explorer·dllhost·Docker 부하가 남았다. 관측된 전후 스냅샷에서는 다른 compiler CPU 증가가 없었으나 단명 프로세스·OS 간섭을 완전히 배제하는 시험은 아니다. affinity는 전용 코어 예약이 아니며 모든 정상 반복을 포함했다. 완전 유휴 머신의 정밀 지연 우위나 생산 SLO를 입증한 결과로 승격하지 않는다.

## GC 정지와 배치 지연

기본 상세 계측 60회와 Go 시계 bracket 보완 12회를 실행했다. Go STW·mark assist와 C# suspend/resume·GC 시작/종료를 배치 QPC에 연결했다. Go는 선형 보간 가정에서 bracket 기반 최대 ±13.55µs였으며 경계가 모호한 배치를 분리했다. C#은 concurrent GC를 강제로 끄지 않는 BASIC_GC flag를 사용했다. 계측이 할당·GC 횟수에 영향을 주므로 성능 순위는 계측 없는 대조로 판단한다.

| 소스 | 행/배치 | Go 정지 합계 중앙값 | C# 정지 합계 중앙값 |
| --- | --- | --- | --- |
| file | 1000 | 13.005ms | 19.981ms |
| file | 10000 | 14.055ms | 83.831ms |
| db | 1000 | 26.279ms | 19.221ms |
| db | 10000 | 30.391ms | 126.939ms |

최대 단일 정지는 이 상세 기록에서 Go 0.822ms, C# 8.169ms였다. 읽기·커밋·기타 구간의 GC 겹침, 비겹침과 모호한 경계를 원자료에 보존했다. GC와 native commit이 동시에 진행할 수 있어 정지를 커밋에서 그대로 빼서 순수 I/O 지연을 구하지 않는다.

Go 마킹 CPU는 런타임 추정치이며 OS CPU 시간과 직접 비교할 수 없다. pause CPU는 GOMAXPROCS × 정지 시간의 용량 값이다. C#은 동일 스레드·하나의 STW 안에서 관측한 GC 핵심 구간의 실제 CPU 주기를 기록하고 배치 구간에 완전히 포함된 것만 귀속했다. GC 준비·협조·동시 background GC 전체를 완전히 분리한 GC CPU ms는 아니다. 주기를 고정 GHz로 환산하지 않는다. 실제 프로세스 CPU 시간과 읽기·커밋 CPU 주기는 세 언어에 공통 기록했다. [Go 지표 정의](https://pkg.go.dev/runtime/metrics)와 [Windows CPU 주기 정의](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-querythreadcycletime)를 따른다.

## GC 비활성 대조와 복구

파일 100만 행의 두 배치 크기에서 정상/비활성을 언어별 5쌍, 총 40회 비교했다. C# 160MiB NoGCRegion과 Go GOGC off는 작업 중 GC 정지 0을 확인했지만 처리 시간·CPU의 일관된 개선은 없었고 메모리가 증가했다. C# 256MiB 예약 실패도 진단으로 보존했다. 이 대조는 heap·page fault·캐시·관측 비용도 바꾸므로 정확한 GC 단독 CPU 비용이나 생산 설정 근거로 사용하지 않는다.

정상 완료 159회 모두 source fixture 해시·배치 해시·행수·커서·SQLite integrity 검사를 통과했다. 의도적 강제 종료 6회와 재개 6회의 파일·DB 및 세 언어 조합에서 COMMIT 직전 20번째 배치가 롤백되고 19,000행 확정 커서부터 281,000행을 추가 수집해 300,000행으로 완료했다. 미확정 배치는 다시 읽었다. 원천 접속 없는 변환 worker 전체 복구나 전원 차단 시험은 아니다.

## 언어와 운영 판단

Rust는 작게 유지할 수집·원본 저장 프로세스의 후보로 유지하되 GC 부재만으로 코어 필수 언어로 확정하지 않는다. 성능에는 각 드라이버·문자열·FFI·로그 구현이 포함되며 언어 자체의 기여를 따로 증명한 것이 아니다. 언어와 관계없이 Governor·OS 실행 경계·원본과 커서의 영속 확정 계약을 유지한다. UTF-8 버퍼 재사용·chunking은 최적화 후보이며 개선폭은 미측정이다.

Rust의 다중 DB 조인·spill·Backfill·Compaction 동시 SLA, 구형 Windows·벤더 driver, 72시간 상주·전원 차단은 이번 범위 밖이다. 과거 WAL sync 원인을 GC로 확정하지 않으며 기존 생산 배치 승인 보류와 출시 검증 조건을 유지한다.

## 측정 원본과 재현 소스

- [report.html](library-file:fde1_bGliZmlsZV8wcDJsQ1V3QmhqdXhPWFNDc3pneHhB_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [summary.json](library-file:fde1_bGliZmlsZV9Dc1FFSjk4bTZSbHZkcXQ0ZlFzeHdB_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [eidos-runtime-sources.zip](library-file:fde1_bGliZmlsZV9aeU8zQnRtVWJoOGVZYVJTbXdINERB_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [manifest.json](library-file:fde1_bGliZmlsZV9MX1A3MHZFNWlYVTVHODFEVkRIUl9n_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [eidos-runtime-evidence-01.zip](library-file:fde1_bGliZmlsZV9kbHl1eXhleUl2N19hQ2ZHSUR1ajl3_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [eidos-runtime-evidence-02.zip](library-file:fde1_bGliZmlsZV92VzkwV0hFQU1oMGpzR2tnOXBuc3RB_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [eidos-runtime-evidence-03.zip](library-file:fde1_bGliZmlsZV9BazIxNGtvbXk3NXRFSDJUUkxJQzJ3_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [eidos-runtime-evidence-04.zip](library-file:fde1_bGliZmlsZV80YTdjb3ZEZXJPZEh4ektIYlRlTGdn_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [eidos-runtime-evidence-05.zip](library-file:fde1_bGliZmlsZV9mV3lqTTU3RWJsUTNGanp5blFRc2F3_FileDrive_a92998b5e718819185b35a25e2d63b30)

- [eidos-runtime-evidence-06.zip](library-file:fde1_bGliZmlsZV9vWXBZbWw3dzc0dEV5OGxraXBzMHl3_FileDrive_a92998b5e718819185b35a25e2d63b30)

소스와 원자료 ZIP의 CRC·SHA-256 및 각 10MiB 이하 크기를 확인했다. 원본 SQLite와 CSV fixture는 로컬 D 드라이브에 유지하며 첨부 README에 재현 경로와 실행 구분을 기록했다.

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

## 실측 자료 보관

보고서는 로컬 `D:\Eidos-Multiprocess-20261018\report\report.html`에 보관한다. 같은 폴더의 summary.json·server-sql-audit.json·manifest.json과 소스·바이너리·원자료 ZIP에 재현 조건과 모든 정상·장애 반복을 남겼다. ZIP CRC·SHA-256과 각 10MiB 이하 크기를 확인했다. 실제 원본 SQLite·압축 세대·fixture와 준비 단계의 별도 진단 기록도 D 드라이브에 유지한다. 이번 파일 묶음은 이 Page의 Files에 첨부하지 않았다.

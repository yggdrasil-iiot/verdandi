Eidos 다중 DB spill 조인 비교 재현 안내

최종 판정은 evidence/measurements-reconciled.json 및 REPORT.txt를 참조하십시오.
measurements.json은 실행 중 IPC 스냅샷입니다. 최종 latency는 reconcile.py가 완전한 원자료로 재집계합니다.
최종 실행의 소스·설정·프로파일·이벤트·운영 지연 원자료를 포함했습니다.
원본 SQLite·CSV·DuckDB 중간 파일과 결과 CSV는 용량 때문에 제외했습니다. fixture와 쿼리로 재생성할 수 있습니다.

폴더
large/cs, large/go: 수집·원본 저장·조인 wrapper·Compaction·메모리 fault 구현
large/harness.py: 공통 Windows Job Object 실행·프로세스 제어
large/large_harness.py: 독립 운영 부하·공통 Governor·동시 실행·측정
large/reconcile.py: 전체 운영 표본으로 재집계·기존 사양 기준 판정
large/fault_tests.py: spill 중 kill, memory hog, compaction pause/kill, 오프라인 압축 원본 replay, spill quota failure
large/sqlite3.dll: 실제 공통 엔진 3.53.1
evidence: 최종 반복 측정, 운영 원자료, 각 실행 이벤트·DuckDB JSON 프로파일·query.sql, 장애 결과
toolchain.txt: runtime/driver/DB image 및 binary SHA256
SDK·Go·DuckDB EXE·프로토타입 빌드 산출물은 제외했습니다.

필요 환경
Windows x64, .NET SDK 10.0.402, Go 1.26.4, Python + psutil + psycopg, Docker postgres:16-alpine.
C#은 Npgsql 10.0.0, Go는 pgx/v5 5.7.6을 프로젝트에서 고정합니다.
DuckDB CLI는 https://github.com/duckdb/duckdb/releases/download/v1.5.6/duckdb_cli-windows-amd64.zip 을 받아
이 ZIP을 푼 디렉터리의 duckdb-cli/duckdb.exe 위치에 둡니다.
이번 시험은 설치된 Python 환경을 사용했습니다. 최신 Python dependency로 자동 변경해 같은 실측이라고 부르지 마십시오.
확인된 Python dependency 버전은 toolchain.txt에 기록했습니다.

전용 disposable DB 준비
docker run --name eidos-join-a-20261017 --cpus 1 --memory 768m -e POSTGRES_PASSWORD=eidos-bench-only -e POSTGRES_DB=eidosbench -p 127.0.0.1:55440:5432 -d postgres:16-alpine
docker run --name eidos-join-b-20261017 --cpus 1 --memory 768m -e POSTGRES_PASSWORD=eidos-bench-only -e POSTGRES_DB=eidosbench -p 127.0.0.1:55441:5432 -d postgres:16-alpine
같은 이름의 이 시험 컨테이너가 이미 있으면 새로 만들지 말고 docker start로 재사용할 수 있습니다.
다른 용도의 컨테이너에 이 이름을 사용하지 마십시오.
fixture 초기화는 eidosbench의 source_records, historical_records, operational을 DROP/CREATE합니다.
fault_tests.py는 두 컨테이너를 실제 stop/start합니다. 운영 DB에 실행하지 마십시오.
암호는 localhost 시험 전용이며 production 계정이 아닙니다.

빌드와 fixture 생성 (PowerShell, 이 ZIP을 푼 디렉터리에서)
dotnet publish .\large\cs\eidos.csproj -c Release -r win-x64 --self-contained true -o .\large\bin-cs
Push-Location .\large\go
go mod download
go build -trimpath -o ..\bin-go\eidos-go.exe .
Pop-Location
Copy-Item .\large\sqlite3.dll .\large\bin-cs\sqlite3.dll
Copy-Item .\large\sqlite3.dll .\large\bin-go\sqlite3.dll
Push-Location .\large
python -c "import large_harness as l;l.init()"
python .\large_harness.py
Pop-Location

최종 출력된 runs 경로를 EIDOS_SUCCESS_RUN 환경변수에 넣습니다.
$env:EIDOS_SUCCESS_RUN='여기에 새 실행의 절대 runs 경로'
python .\large\reconcile.py $env:EIDOS_SUCCESS_RUN
python .\large\fault_tests.py

fault_tests.py는 새 시험 경로에서 한 번 실행합니다. 다시 시험하려면 새 main 실행 경로를 사용하십시오.
시험 종료 후 본인 시험 컨테이너만 docker stop 할 수 있습니다.
실제 디스크에 수 GB 이상의 원본·중간·결과가 생성되며 runs는 자동 삭제하지 않습니다.
동일 호스트의 백그라운드 작업·DB checkpoint·캐시·스토리지에 따라 성능과 운영 지연은 달라집니다.
기존 사양의 30분 교차 부하 시험·100회 장애 주입·물리 전원 차단·이종 DB 호환성을 대신하지 않습니다.


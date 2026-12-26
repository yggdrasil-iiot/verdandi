Eidos 최소 프로토타입 재현 안내

내용
cs/Program.cs, eidos.csproj: C# collector/worker/hog/spin
go/main.go, go.mod, go.sum: Go 동등 구현
harness-executed.py 및 supplement-executed.py: 이번 실측에 실제 실행한 원본 감독기
harness.py: 같은 로직에 실행별 runs 디렉터리 생성을 추가한 재실행용 감독기
measurements.json: 모든 반복별 실측값과 장애 시험 결과
REPORT.txt: 조건, 결과와 범위
sqlite3.dll: 양쪽에 사용한 동일 SQLite 3.53.1 바이너리

필요 환경
Windows x64, Python+psutil, .NET SDK 10.0.402, Go 1.26.4, Docker PostgreSQL 16.
DLL 출처는 외부 도구에 번들된 Python의 DLLs/sqlite3.dll이며 SHA256은 measurements.json에 기록.
인터넷 없이 실행하려면 빌드 의존성과 SDK, Docker image를 사전 준비.
아래는 전용 시험용 컨테이너만 사용한다. harness는 eidosbench.source_records를 DROP/CREATE한다.
운영 데이터베이스 또는 다른 사용자 컨테이너를 이 이름으로 지정하지 말 것.
harness가 시험 중 해당 컨테이너를 stop/start한다. 끝나면 수동 삭제할 수 있다.
암호 eidos-bench-only는 localhost 전용 disposable fixture용이다.

PowerShell 명령 (압축을 푼 디렉터리에서)
docker run --name eidos-language-bench-20261017 -e POSTGRES_PASSWORD=eidos-bench-only -e POSTGRES_DB=eidosbench -p 127.0.0.1:55439:5432 -d postgres:16-alpine
docker exec eidos-language-bench-20261017 pg_isready -U postgres
dotnet publish .cseidos.csproj -c Release -r win-x64 --self-contained true -o .in-cs
Push-Location .go
go mod download
go build -trimpath -o ..in-goeidos-go.exe .
Pop-Location
Copy-Item .sqlite3.dll .in-cssqlite3.dll
Copy-Item .sqlite3.dll .in-gosqlite3.dll
python .harness.py

harness.py는 12회 성능, 4회 수집/worker 장애 복구, 2개 언어 자원 격리를 실행한다.
파일을 제거한 추가 전체 replay 시험은 supplement-executed.py에 실제 실행 코드가 있다.
원본 executed harness는 고정 파일명이므로 재실행하지 말고 새 runs 디렉터리를 쓰는 harness.py를 사용한다.
이번 측정의 output SQLite 파일 자체는 크기 때문에 첨부하지 않았다. 새 실행으로 재생성한다.
SDK와 빌드 산출물은 첨부하지 않았다. 소스로 재빌드한다.
공통 Python 감독기와 SQLite DLL은 비교의 통제 조건이며 Go 단일 정적 EXE 배포를 입증하지 않는다.

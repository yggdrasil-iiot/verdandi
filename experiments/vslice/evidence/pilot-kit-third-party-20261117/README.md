# pilot-kit-third-party-20261117
- 이 근거 폴더는 키트 `verdandi-0.1.0-pilot.9d30a11-windows-amd64`(리허설 9 키트)에서 추출하여 대장의 `I-34`를 위해 작성된 `docs/PILOT-KIT-THIRD-PARTY-20261117.md`의 바탕 인벤토리를 보관하며, 어떤 코드도 변경되지 않았다. [관측]
- `inventory.json`(`scripts/inventory.py`)은 jar마다 Maven 좌표, 로컬 Maven 저장소의 부모 pom을 추적하여 선언된 pom 라이선스, `Bundle-License`, jar 내부의 라이선스 및 고지 파일을 기록하고, 두 `exe` 파일에 연결된 Go 모듈별로 Go 모듈 캐시의 라이선스 파일 첫 줄들을 담고 있으며, 네트워크 없이 읽었다. [관측]
- `inventory.tsv`(`scripts/table.py`)는 구성 요소(jar 169개, Go 모듈 29개 기록, `duckdb.exe`, `sqlite3.dll`)마다 SPDX 양식의 식별자를 부여하여 한 행씩 나열하며, 해당 매핑은 선언된 이름의 명칭만 변경한다. [관측]
- `observations/embedded-licenses.txt`(`scripts/embedded.py`)는 4개의 Oracle JDBC jar 및 MySQL Connector/J 내부에 포함된 라이선스 파일들의 크기와 SHA-256을 기록하며, 라이선스 본문 자체는 복사하지 않았다. [관측]
- `observations/sources.txt`는 2026-11-17에 읽은 업스트림 페이지(DuckDB LICENSE, SQLite copyright, Universal FOSS Exception)와 각각에서 가져온 내용을 기록하였다. [관측]
- `MANIFEST.json`(`scripts/manifest.py`, 확인용 `--verify`)은 앞서 언급된 파일들과 기술된 문서 및 빌드 입력 파일들(`docs/PILOT-KIT-THIRD-PARTY-20261117.md`, `docs/PILOT-KIT-GUIDE.md`, `tools/package.ps1`, `src/intake-pg/pom.xml`, `config/native-dependencies.json`)의 크기 및 SHA-256을 기록한다. [관측]

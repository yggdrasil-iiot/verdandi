# mssql-schema-approve-20261117
- 대상은 `docs/SQLSERVER-SCHEMA-APPROVE-20261117.md`의 리허설 7이다(대장 I-38 SQL Server 승인, 동일한 키트를 거친 Oracle, I-39). [관측]
- `runs/r7-sqlserver` 및 `runs/r7-oracle`에는 `pilot.json`, `collector.properties`, `procedure.log`(출력값, 종료 코드, 시각을 포함한 모든 실행 스크립트 명령), `secrets.redacted.json`(실험실 fixture 비밀번호를 `<lab-fixture>`로 표기), `state/logs`(하위 폴더: 마지막 `start` 이전의 실행), `state/run/intake.properties`, `state/control`이 포함되어 있다. [관측]
- `runs/r7-oracle-badhost`는 수정된 실행 스크립트 메시지를 보여주고자 키트 `0252943`과 인증서에 일치하지 않는 Oracle 수집기 주소를 적용하여 구성되었다. [관측]
- `observations/`에는 양쪽 카탈로그의 기록된 승인 내역인 `r7-approvals.txt`, SQL Server 카탈로그 복사본에서 거부된 승인을 담은 `r7-refusal.txt`, 두 키트에 대한 `package.log` 및 `package2.log`가 저장되어 있다. [관측]
- `scripts/`에는 환경 구성 및 싱크 데이터베이스를 위한 `setup.py`, 단일 실행 스크립트 명령용 구동기인 `step.ps1`, `refusal.ps1`, 비밀번호를 치환하여 스테이징하는 `collect.py`, `MANIFEST.json`을 작성하고 확인하는 `manifest.py`가 포함된다. [관측]
- 복사되지 않은 대상은 `catalog.sqlite`, `dbz-state`, 비밀 정보 파일들, 신뢰 저장소이며 로컬 경로는 `<rehearsal7>`, `<rehearsal4>`, `<dist>`, `<repo>`, `<home>`으로 대체되었다. [관측]
- `observations/r7-recheck.txt` 및 `scripts/recheck.ps1`은 `nvarchar(max)` 변경이 포함된 PR #89의 1차 외부 검토 후 승인 내역과 키트 지문 간의 비교를 담고 있다. [관측]

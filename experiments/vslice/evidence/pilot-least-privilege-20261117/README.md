# pilot-least-privilege-20261117
- `runs/r8-pg` 및 `runs/r8-sqlserver` 디렉터리에 각 엔진별 `pilot.json`, `collector.properties`, `procedure.log`, `secrets.redacted.json`(실험실 비밀번호는 `<lab-fixture>`로 마스킹 처리), `state/logs`, `state/run/intake.properties`, `state/control`을 보관하였다. [관측]
- `observations/` 디렉터리에 `docker exec`를 통해 직접 실행한 psql 질의문과 결과를 명시한 `pg-privileges.txt`, `pg-withdrawal.txt` 및 키트 빌드 이력인 `package.log`를 수록하였다. [관측]
- `observations/` 디렉터리에 SQL Server 인증서의 개인 키 제거 상태를 실증한 `mssql-cert.txt`(`scripts/mssql_cert.py` 실행 결과)를 저장하였다. [관측]
- `observations/` 디렉터리에 대장 I-35에 따른 승인 계정 비교 결과를 정리한 `i35-approve.txt`(`scripts/i35.py` 실행 결과)를 보관하였다. [관측]
- `scripts/` 디렉터리에 환경 설정 스크립트 `setup.py`, 구동기 `step.ps1`, 민감정보를 치환하여 파일을 배치하는 `collect.py`, 확인용 `mssql_cert.py`와 `i35.py`, 그리고 `MANIFEST.json`을 기록하고 확인하는 `manifest.py`를 수록하였다. [관측]
- 보안 유지 및 불필요한 용량 방지를 위해 `catalog.sqlite`, `dbz-state`, 비밀정보 원본 파일, 트러스트스토어는 수집 대상에서 제외하였다. [결정]
- 파일 내에 포함된 로컬 환경 경로는 `<rehearsal8>`, `<rehearsal7>`, `<rehearsal4>`, `<dist>`, `<repo>`, `<home>` 식별자로 일괄 치환하였다. [관측]
- `observations/pg-withdrawal-guarded.txt`는 실험실 프라이머리에서 `BEGIN … ROLLBACK`으로 실행한 조건부 철회 기록이다. [관측]

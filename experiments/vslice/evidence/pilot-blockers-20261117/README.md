# pilot-blockers-20261117
- 대상: `docs/PILOT-KIT-REHEARSAL-20261117.md` 7절부터 9절까지의 리허설 4~6(대장 I-30 파일 형태의 연결 문자열, I-31 제어기 주소)를 다룬다. [관측]
- `runs/pg`, `runs/mysql`: `pilot.json`, `procedure.log`(모든 실행 스크립트 명령과 해당 출력, 종료 코드 및 시간), `secrets.redacted.json`(실험실 픽스처 비밀번호를 `<lab-fixture>`로 대체함), `state/logs`(하위 폴더: 첫 번째 시작), 수집기 설정 파일 `state/run/intake.properties`, `state/control`을 포함하며, `runs/conflict`에는 세 번째 구성 및 거부된 `check`가 포함된다. [관측]
- `observations/`: `summary.txt`(`scripts/summary.py`로 작성됨), `cmdlines.txt`(구성요소들의 명령줄 및 비밀번호 확인 내역), `acl.txt`(각 단계별 비밀 파일 및 DSN 폴더의 `icacls`), `reconcile.txt`, `phase1.console.txt`부터 `phase3.console.txt`까지, `package.log`, `kit-MANIFEST.json`을 포함한다. [관측]
- `scripts/`: `r4.ps1`(3단계 드라이버), `step.ps1`, `summary.py`, `manifest.py`(`MANIFEST.json`을 작성하고 확인함)를 포함한다. [관측]
- 복사되지 않은 항목: `catalog.sqlite`, `tasks.sqlite`, `dbz-state`, 비밀 파일이며, 로컬 경로는 `<repo>`, `<rehearsal4>`, `<dist>`, `<home>`으로 대체되었고 호스트 및 계정은 `<host>\<operator>`로 대체되었다. [관측]
- `runs/r5-pg`, `runs/r5-pgx`, `runs/r5-badaddr`, `observations/r5-steps.txt`, `observations/r5-console.txt`, `scripts/r5.ps1`: 리허설 5(리허설 기록 8절)의 상태 폴더 잠금, 미기록 프로세스, 주소 확인이다. [관측]
- `runs/r6-pg`, `observations/r6-steps.txt`, `observations/r6-console.txt`, `scripts/r6.ps1`: 리허설 6(리허설 기록 9절)이다. [관측]
- `scripts/java/SecretsCheck.java`를 포함한 `observations/java-dsn-errors.txt`: 수집기 참조 및 임의로 구성된 연결 문자열에 대한 연결 문자열(DSN) 해석 오류(실험실 암호 제외)이다. [관측]

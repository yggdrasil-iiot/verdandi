# pilot-kit-20261117

- 대상: `docs/PILOT-KIT-REHEARSAL-20261117.md`의 리허설이다. [관측]
- `runs/pg`, `runs/mysql`: 각 실행 스크립트 명령 및 출력과 종료 코드가 포함된 `procedure.log`, `pilot.json`, 실험실 픽스처 비밀번호가 `<lab-fixture>`로 대체된 `secrets.redacted.json`, `sink-1.txt`, `sink-2.txt`, `inventory-running.txt`, `inventory-stopped.txt`, 구성요소 로그가 포함된 `state/logs`(하위 폴더는 첫 기동), `state/run/intake.properties`, 제어기 파일이 포함된 `state/control`이다. [관측]
- `scripts/step.ps1`은 리허설 구동기이며, `scripts/summary.py`는 `observations/summary.txt`를 작성하고, `scripts/manifest.py`는 `MANIFEST.json`을 작성 및 확인한다. [관측]
- `observations/package.log`(빌드 출력) 및 `observations/kit-MANIFEST.json`(키트 자체 매니페스트)이다. [관측]
- `catalog.sqlite`, `tasks.sqlite`, `dbz-state`(바이너리 상태)는 복사되지 않았으며, 로컬 경로는 `<repo>`, `<rehearsal>`, `<dist>`, `<home>`으로 대체되었다. [관측]
- `runs/r3-pg`, `runs/r3-pgfail` 및 `observations/r3-package.log`, `r3-console.txt`, `oracle-accounts-run.txt`는 1차 외부 검토 후의 재확인(리허설 기록 6절)이다. [관측]

# pilot-kit-mysql-driver-20261117

- 대상은 MySQL Connector/J를 제외하고 커밋 `6ce0fb6`에서 빌드된 키트의 리허설 10이다(대장 `I-34`, `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 10절). [관측]
- `runs/mysql`은 모든 실행 스크립트 명령과 그 출력 및 종료 코드(네 가지 `check` 사례, 이후 `approve`, `start`, `status`, `stop`)가 포함된 `procedure.log`, `pilot.json`, 실험실 픽스처 비밀번호가 `<lab-fixture>`로 가림 처리된 `secrets.redacted.json`, `sink-marker.txt`(표식 `R10DRV`의 싱크 행들), `state/logs`의 구성 요소 로그를 보관하고, `runs/pg`는 빌드된 드라이버가 여전히 `collector\drivers`에 남아 있던 첫 번째 실행과 첫 외부 검토 후 드라이버가 없었던 두 번째 실행(`observations/pg-no-driver.txt`)의 두 `check` 실행을 보관한다. [관측]
- `observations/`에는 `package.log`(빌드 출력), `kit-MANIFEST.json`, `kit-THIRD-PARTY.txt`, `kit-site-drivers.json`, `kit-drivers-README.txt`(키트 사본), `classpath.txt`(실행 중인 수집기의 `-cp`), `driver-files.txt`(사용된 두 드라이버 파일의 SHA-256, SHA-1 및 Maven 출처)가 보관되어 있다. [관측]
- `scripts/cases.ps1`은 순서대로 실행된 명령을 보관하고, `scripts/step.ps1`은 리허설 구동기이며, `scripts/collect.py`는 경로를 치환하여 결과물을 이곳으로 복사했고, `scripts/manifest.py`는 `MANIFEST.json`을 작성하고 확인한다. [관측]
- 표식 행은 `stop` 이후 실험실 MySQL에서 삭제되었으나(첫 번째 삭제는 셸 따옴표 처리 문제로 실패함) 리허설 10의 싱크에는 여전히 남아 있으며, 로컬 경로는 `<rehearsal10>`, `<rehearsal4>`, `<dist>`, `<home>`, `<repo>`로 치환되었다. [관측]

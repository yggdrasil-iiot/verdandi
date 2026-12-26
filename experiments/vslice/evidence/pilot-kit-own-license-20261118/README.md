# pilot-kit-own-license-20261118

- 대상: 커밋 `2fe3643`에서 Verdandi 자체 파일럿 이용 허락 조건을 `LICENSE.txt`로 포함하여 빌드된 키트이다(대장 `I-34`, `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 12절). [관측]
- `observations/license-check.txt`에는 키트 내부 `LICENSE.txt` 및 `pilot/LICENSE-PILOT.txt`의 SHA-256과 크기, 키트 최상위 목록이 기록되어 있고, `observations/package.log`(빌드 출력물)와 `observations/kit-MANIFEST.json`(키트 사본)이 포함된다. [관측]
- `runs/pg`에는 PostgreSQL 설정에 대해 `LICENSE.txt`가 있을 때와 없을 때 실행한 두 차례의 `check` 기록인 `procedure.log`, 그리고 `pilot.json`이 들어 있으며, 실행 명령은 `scripts/cases.ps1`에 있고 `scripts/step.ps1`은 리허설 구동기이다. [관측]
- `scripts/collect.py`는 로컬 경로를 `<work>`, `<dist>`, `<rehearsal10>`으로 치환하여 산출물을 이곳으로 복사하였으며, `scripts/manifest.py`는 `MANIFEST.json`을 작성하고 확인한다. [관측]

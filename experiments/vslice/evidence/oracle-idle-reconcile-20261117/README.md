# oracle-idle-reconcile-20261117
- 본 근거 폴더(`experiments/vslice/evidence/oracle-idle-reconcile-20261117/`)는 대장 `I-39`에 대응하여 유휴 Oracle 원천 환경의 대사기 대기 한도 완화 및 16개 청크 묶음 처리를 검증한 리허설 9 실행 기록과 분석 결과물을 보존한다. [관측]
- `runs/r9-oracle` 디렉터리에는 실행 설정인 `pilot.json`, `collector.properties`, 구동 절차를 기록한 `procedure.log`, 실험실 비밀번호를 `<lab-fixture>`로 마스킹 처리한 `secrets.redacted.json`, 실패한 2회의 초기 기동 로그를 타임스탬프 하위 폴더에 보존한 `state/logs`, 그리고 `state/run/intake.properties` 및 제어기 상태 디렉터리인 `state/control`을 수록했다. [관측]
- `observations/` 디렉터리에는 대기 시간 통계를 산출한 `observations/r9-waits.txt`(`scripts/analyze.py` 생성), 원천과 싱크 간 데이터 정합성을 확인한 `observations/r9-equality.txt`(`scripts/equality.py` 생성), 그리고 키트 생성 기록을 담은 `observations/package.log`가 포함된다. [관측]
- `scripts/` 디렉터리에는 환경 설정용 `setup.py`, 구동기 `step.ps1`, 2회의 순회 완료를 대기하는 `watch.py`, 대기 분석 스크립트 `analyze.py`, 정합성 확인 스크립트 `equality.py`, 비밀번호를 마스킹하여 수집을 수행하는 `collect.py`, 매니페스트 생성용 `manifest.py`를 보관한다. [관측]
- 런타임 상태 파일인 `catalog.sqlite`, `dbz-state`, 원본 비밀정보 파일 및 신뢰 저장소는 보존 대상에서 제외하였으며, 로컬 파일 경로는 `<rehearsal9>`, `<rehearsal7>`, `<rehearsal4>`, `<dist>`, `<repo>`, `<home>`으로 일괄 치환했다. [관측]
- 실행 중에는 배타적 측정을 위해 `D:/vs/measure.lock` 잠금을 유지한 후 종료 시 해제하였으며 계측 집계 완료 후 싱크 데이터베이스인 `verdandipilot9_oracle`은 정상적으로 삭제 처리되었다. [관측]

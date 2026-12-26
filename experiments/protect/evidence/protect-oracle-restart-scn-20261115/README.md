# protect Oracle 아카이브 정리: 재시작 SCN 반영 증거 묶음 (2026-11-15)

문서: `docs/PROTECT-ORACLE-RESTART-SCN-20261115.md`

- `scripts/mock-cleanup.py`: `protect_oracle.py archive_cleanup()`를 도커 스텁으로 실행하는 모의 점검. 현재 코드와 81fa1a7(변경 전) 코드를 같은 8가지 경우로 실행한다. 재현: `python experiments/protect/evidence/protect-oracle-restart-scn-20261115/scripts/mock-cleanup.py`
- `observations/mock-cleanup.txt`: 위 스크립트 출력(`MOCK CHECK OK`, 종료 코드 0).
- `observations/live-query-shape.txt`: `kept_position()`의 두 쿼리를 실제 싱크 `verdandi-cdc-sink`/`verdandivs_oracle`(슬롯 `vs_reconcile`)에서 읽기 전용으로 실행한 출력. `verdandi-prot-sink`는 이 시점 호스트에 없었다(`host-containers.txt`).
- `observations/host-containers.txt`: 이 시점 `prot`·`sink` 이름의 컨테이너 목록과 `docker inspect verdandi-prot-sink` 결과(rc=1, `No such object`).
- `scripts/bundle.py`: 줄바꿈 LF 정규화, 로컬 경로를 `<repo>`, `<home>`으로, 호스트·사용자·SID를 `<host>/<user>`, `<sid>`로 치환, `MANIFEST.json` 작성.

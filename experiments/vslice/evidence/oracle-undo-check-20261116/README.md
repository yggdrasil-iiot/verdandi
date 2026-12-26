# Oracle 스냅샷 전 undo 보존 확인 근거 (2026-11-16)

## 구성
- `runs/oracle-undo-2/` 및 `runs/oracle-undo-2.out`: 최종 코드를 적용한 하네스 실행 결과로 `result.json` 및 `U1`, `U2`, `U3` 하위 디렉터리(`collector.jsonl`, `collector.err`, `intake.properties`, `intake-base.properties`, `control/`)를 포함한다. [관측]
- `runs/oracle-undo-1/` 및 `runs/oracle-undo-1.out`: 1차 코드를 적용한 하네스 실행 결과로 `result.json` 및 각 사례별 세부 산출물을 포함한다. [관측]
- `observations/undo-probe/result.json`: 무응답 지체 및 연결 거부 모의 2건과 7건의 판정 로직을 포함한 단위 프로브 9개 사례의 실행 결과 기록이다. [관측]
- `scripts/manifest.py`: 근거 자료 전체의 파일 목록 및 해시값을 산출하는 검증 스크립트이다. [결정]
- `MANIFEST.json`: 근거 폴더 내 파일들의 SHA-256 체크섬을 기록한 메타데이터 파일이며 로컬 경로는 `<repo>`, `<runs>`, `<bin>`, `<home>`으로 대체 표기되었다. [관측]

## 실행 순서
1. `src/intake-pg` 디렉터리에서 `mvn -o -DskipTests package` 명령을 실행하여 수집기 아카이브를 빌드한다.
2. 저장소 루트 디렉터리에서 `python experiments/vslice/probe_undo_verdict.py <out-dir>` 명령을 실행하여 단위 프로브 시험을 수행한다.
3. `experiments/vslice/mes_env_oracle.py`를 통해 Oracle Free 컨테이너를 구동하고, `<bin-dir>`에 `verdandi-fanout` 바이너리와 `frozen-limits.json`, `duckdb.exe`, `sqlite3.dll`을 준비한다.
4. `experiments/vslice` 디렉터리에서 `python v1_undo_check_oracle.py <out-dir> <bin-dir> --fit-rate 20000 --over-rate 500` 명령을 실행하여 통합 하네스를 구동한다.
5. 생성된 실행 결과 디렉터리를 근거 폴더로 복사한 후 `scripts/manifest.py`를 실행하여 파일 목록과 무결성 해시를 갱신한다.

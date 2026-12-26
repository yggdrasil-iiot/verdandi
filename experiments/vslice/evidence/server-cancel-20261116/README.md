# server-cancel-20261116

이 폴더는 드라이버 취소 후 또는 대사기 프로세스가 강제 종료된 후 Oracle과 SQL Server가 대사기 문장을 어떻게 처리하는지에 대한 `docs/SERVER-CANCEL-LIVE-20261116.md`의 관측 내용을 담고 있다.

## 파일 구성

- `scripts/run.sh`: 단일 실행을 수행한다. 4개 DSN 파일을 저장소 외부에 작성하고, 측정 잠금을 획득하며, `observations/procedure-<label>.log`에 파일 해시를 기록하고, 사전 빌드된 점검 바이너리로부터 `TestCancelServerLive`를 실행한 뒤, DSN 파일을 삭제한다.
- `scripts/oracle-observer.sql`: sysdba 권한으로 로컬 관측자 계정 `VERDANDI_CANCEL_OBS`를 1회 생성한다.
- `scripts/manifest.py`: `MANIFEST.json`을 작성하고 검증한다.
- `observations/`: 모든 실행의 절차 로그와 `go test` 출력을 보관한다. 결과는 `run10`과 `run11`이다. `run1`-`run3`, `run6`, `run7`은 실패했다. `run4`, `run5`와 `run8`, `run9`는 점검의 이전 버전으로 통과했으나 사용되지 않는다(해당 문서 §4 참조).

## 결과 라인 읽는 방법

각 사례는 하나의 `CANCEL_LIVE {json}` 라인이며, 다음 필드를 포함한다: `engine`, `statement`, `client`, `executing_at_action`, `executing_after_ms`, `session_gone_after_ms`(관측되지 않은 경우 `-1`, 끊기 사례는 실행이 끝나면 중단됨), `ended_by_observer`, `end_error`, `client_error`. `run4` 및 `run5` 라인에는 `executing_at_action`과 `end_error`가 없다.

## 재현 방법

`mes_env_oracle.py`와 `mes_env_mssql.py`의 로컬 엔진이 실행 중인 상태에서, `src/cdc`에서 `go test -c`로 점검 바이너리를 빌드한 후 `scripts/run.sh <label> <runs dir> <test binary>`를 실행한다. `run.sh`의 비밀번호는 로컬 픽스처 값일 뿐이다.

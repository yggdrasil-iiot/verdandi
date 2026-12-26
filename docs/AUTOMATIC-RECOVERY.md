# Local worker 자동 복구 계약

구현 경로: `POST /submit` → `taskService` → Windows Local Executor. 사용자는 최초 한 번만 제출합니다. `GET /tasks?id=<id>`에서 `ACCEPTED`, `RUNNING`, `RETRY_WAIT`, `SUCCEEDED`, `FAILED`를 조회합니다. `GET /status`의 예약은 자동 재시도 대기 중에도 유지됩니다.

## 입력과 시도

제출 시 작업 JSON과 자원 요청을 복사하고 fingerprint를 계산합니다. caller가 이후 work 파일을 수정해도 실행 중인 작업의 SQL·입력·결과 경로는 바뀌지 않습니다. 현재 관리형 실행은 로컬 `ref` 입력 1~2개를 지원합니다. 수집 어댑터·원천 DB·HTTP blob 다운로드는 재시도 경로에서 호출하지 않습니다.

D:의 불변 CSV는 경로·SHA256·크기로 식별합니다. 최초 실행부터 최종 종료까지 Windows 파일 핸들을 `FILE_SHARE_READ`로 유지하여 쓰기·삭제·교체를 막습니다. 각 시도 시작 전, worker 내부, 결과 검증 전에 SHA256을 확인합니다. 파일 유실·해시 불일치는 원천 재조회 없이 `FAILED`로 끝납니다. 파일 핸들은 재시도 대기 중에도 유지하고 최종 종료 시 해제합니다.

worker의 비정상 종료 또는 시도 제한 시간 초과를 supervisor가 감지합니다. 먼저 해당 Job의 모든 하위 프로세스를 종료하고 종료를 확인합니다. 확인하지 못하면 자원 예약을 반환하지 않습니다. 다음 worker는 이전 Job이 종료된 뒤 시작합니다. 각 시도의 spill 디렉터리도 종료 확인 후 정리해, 이전 시도의 잔여 파일이 다음 시도의 디스크 예약에 누적되지 않게 합니다. 정리 경로가 시도 디렉터리를 벗어나거나 정리가 실패하면 추가 재시도와 자원 예약 반환을 보류합니다.

최대 3회 시도하며 재시도 간격은 0.5초, 1초입니다. 재시도는 공통 Governor가 NORMAL이고 startup credit을 부여한 경우에만 실행합니다. startup 간격은 공통 정책의 750ms를 따릅니다. 기존 메모리·CPU·spill·slot 예약을 그대로 사용하며 새 자원을 중복 예약하지 않습니다. 시도 실행 제한은 90초, 논리 작업의 재시도·대기 예산은 180초입니다. 횟수/시간 제한을 넘으면 실패로 종료하고, 프로세스 정리 확인 후 예약을 반환합니다.

## 결과 게시

각 시도는 `executions/<SHA256(task-id)>/attempt-N/` 아래에서만 임시 결과를 씁니다. worker는 결과를 fsync하고 completion manifest를 기록한 뒤 종료합니다. worker는 최종 게시 경로를 소유하지 않습니다. 종료 코드가 성공이어도 controller가 CSV를 읽어 실제 행수·SHA256·크기를 확인해야 게시합니다.

controller는 동일 볼륨의 hard link로 최종 파일 이름을 원자적으로 생성합니다. 이미 존재하는 최종 경로는 덮어쓰지 않습니다. 이후 `tasks.sqlite`의 FULL synchronous/WAL 트랜잭션에서 `task_publications`와 성공 상태를 함께 기록합니다. `task_id PRIMARY KEY`와 `path UNIQUE`가 중복 게시를 막습니다. 트랜잭션이 완료된 후 성공한 staging 링크를 제거합니다. 실패 시도의 임시 출력은 이전 Job이 정리된 후 버립니다.

**게시의 기준은 `task_publications`의 커밋된 행과 `/tasks`의 SUCCEEDED입니다.** 파일 이름만 감시하여 결과를 소비하지 않습니다. 파일 설치와 SQLite 트랜잭션 사이에 controller가 종료되면 영속 게시 intent로 식별하여 다음 기동 때 조정합니다. 상세한 순서는 controller 복구 계약을 따릅니다.

완료 이후 같은 ID·같은 명세를 다시 전달하면 `IDEMPOTENT` 응답만 반환하며 새 worker나 결과를 만들지 않습니다. 같은 ID에 다른 명세를 전달하면 409를 반환합니다. 재시도 횟수를 다 쓴 작업도 같은 ID로 다시 실행하지 않습니다. 작업 상태·명세·게시 metadata는 `tasks.sqlite`, 실행 상태 이벤트는 JSON stdout에 기록합니다.

## 검증

```powershell
.\tools\build.ps1
.\tools\test.ps1
python .\tools\prepare_inputs.py --from-archive
python .\tools\run_experiment.py automatic_recovery
python .\tools\run_experiment.py functional_guard
```

`automatic_recovery`는 실제 worker 강제 종료, DuckDB 강제 종료, fsync 후 게시 직전 종료, 3회 반복 장애, 원본 유실을 주입합니다. 원천 PostgreSQL 두 개는 실행 전후 중지 상태여야 합니다. 복구 목적으로 재제출하지 않으며, 성공 뒤 중복 전달을 의도적으로 반복하여 새 실행·게시가 없는지 검사합니다. Governor가 중단한 동안 재시도가 시작되지 않는지, 원본 쓰기 제한과 caller 명세 변경 차단, 자원 예약 반환도 확인합니다.

운영 지표는 합성값이며 실제 worker·파일·SQLite·OS Job을 사용하는 기능 시험입니다. 운영 부하·처리 용량 인증은 별도입니다. 현재 관리형 Local controller 재기동은 [controller 복구 계약](CONTROLLER-RECOVERY.md)에 따라 지원합니다. Kubernetes와 외부 sink의 중복 방지는 별도입니다.

최종 실제 실행 결과는 [2026-10-20 검증 기록](AUTOMATIC-RECOVERY-VALIDATION-20261020.md)을 참조하세요.

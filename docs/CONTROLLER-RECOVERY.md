# Local controller 재시작 복구 계약

대상은 `control-only <동일 실행 폴더>`와 관리형 `/submit` 변환 작업입니다. controller 프로세스가 강제 종료된 뒤 같은 폴더로 다시 기동되면, 사용자 재제출 없이 저장된 작업 명세와 결과 게시 기록을 재조정합니다. 재기동은 서비스 관리자 또는 호출자가 담당하며, 이번 구현은 재기동된 controller의 상태 복구를 담당합니다.

## 영속 기록

| 기록 | 역할 |
|---|---|
| `controller.lock` | Windows 독점 파일 핸들. 같은 실행 폴더의 동시 controller 기동 차단 |
| `controller-owner.json` | 정규화된 실행 경로에 묶인 named Windows Job 식별 |
| `tasks.sqlite/task_runs` | 고정된 작업·입력 명세, 자원 요청, 상태, 누적 시도 번호, 생성 시각·기한, 실행 epoch |
| `task_publications` | task ID PK·최종 경로 UNIQUE인 커밋된 게시 기록 |
| `publication_intents` | 파일 설치 전 저장한 stage·final 경로와 기대 SHA256·크기·행수 |
| `controller_meta` | 재기동마다 증가하는 epoch |
| `admission.jsonl` | 순번 있는 Admission·예약 반환·재조정 snapshot 감사 기록 |

작업 수용은 Admission 예약과 SQLite 명세 영속 저장 후 응답합니다. 명세 저장 전에 종료되어 ACK되지 않은 예약은 재시작 시 고아 예약으로 회수할 수 있습니다. SQLite에 저장된 작업은 응답 직전 종료됐더라도 자동 복구합니다. 복구 중에는 원래 caller의 `work.json`을 다시 읽지 않습니다.

## 시작 시 재조정 순서

1. 실행 폴더를 독점하고 이전 named Job의 전체 실행 트리를 종료 확인합니다. PID만으로 이전 실행을 식별하거나 임의의 다른 프로세스를 종료하지 않습니다.
2. journal을 순서대로 읽습니다. 마지막 newline 없는 불완전 쓰기만 별도 `.torn-*` 파일로 보존하고 잘라냅니다. 중간 기록 손상이나 순번 불일치는 복구를 거부합니다. 이 단계에서는 자원을 빈 것으로 보거나 신규 실행을 허용하지 않습니다.
3. SQLite WAL 복구와 integrity_check 후 epoch를 증가시키고 고정된 작업 명세를 읽습니다. 명세 fingerprint·작업 상태·게시 소유권을 대조합니다.
4. 커밋된 게시 파일의 SHA256·크기·CSV 행수를 확인합니다. 게시 레코드가 정상이라면 성공 상태를 복원하고 재실행하지 않습니다. 커밋된 파일 유실·변조는 자동 덮어쓰기하지 않고 기동을 거부합니다.
5. 미완료 게시 intent에 일치하는 final 또는 stage가 있으면 새 worker 없이 게시 트랜잭션을 완료합니다. intent 작성 전이라도 완료 manifest와 stage가 모두 검증되면 해당 시도의 결과를 게시합니다. intent 소유의 불일치 final은 `recovery-orphans/`에 격리하며, 복구할 출력이 없으면 같은 불변 입력에서 다음 시도를 준비합니다. 소유 intent 없이 존재하는 final은 임의로 채택하지 않습니다.
6. 이전 시도의 spill과 폐기 대상 staging을 정리합니다. 미완료 작업만 고정 자원 요청대로 한 번씩 예약을 재구성합니다. 이미 완료된 작업·ACK 전 고아 예약은 제거되며 변경 내역을 journal snapshot으로 기록합니다. 복원량이 현재 예산보다 크거나 정리가 확인되지 않으면 기동을 거부합니다.
7. 새 운영 지표와 정상 회복 대기를 요구한 뒤 미완료 작업을 자동 실행합니다. 이전 프로세스의 Governor sample·startup permit은 재사용하지 않습니다. D: 입력을 다시 pin하고 SHA256을 확인하며, 원천 DB·수집 어댑터는 재호출하지 않습니다.

누적 최대 3회 시도와 원래 생성 시각 기준 180초 예산은 재시작으로 초기화하지 않습니다. 실행 디렉터리에도 epoch가 들어가므로 이전 시도와 경로를 공유하지 않습니다. 단계별 실행 제한과 Governor·startup credit·자원 예약 규칙은 [worker 복구 계약](AUTOMATIC-RECOVERY.md)을 따릅니다.

## 게시 중 종료

순서는 **검증된 stage → intent와 PUBLISHING 상태의 SQLite 커밋 → final 파일 설치 → 게시 행·SUCCEEDED·intent 삭제의 SQLite 커밋 → 자원 반환**입니다. 파일과 SQLite를 하나의 OS 트랜잭션으로 취급하지 않습니다. 중단 구간을 intent로 식별하고 재시작 때 마무리합니다. 결과의 소비 기준은 커밋된 `task_publications`와 `/tasks`의 SUCCEEDED입니다.

같은 task ID·같은 명세를 다시 전달해도 재시작 전후 새 실행을 만들지 않습니다. 이미 커밋된 결과를 재계산하거나 INSERT를 반복하지 않습니다. task ID 또는 최종 경로가 충돌하면 거부합니다.

## 재현

```powershell
.\tools\build.ps1
.\tools\test.ps1
python .\tools\prepare_inputs.py --from-archive
python .\tools\run_experiment.py controller_recovery
```

시험은 controller만 강제 종료하고 외부 시험 Job 핸들은 유지한 채 같은 폴더를 다시 기동합니다. 실행 중·수용 전후·게시 intent 전후·파일 설치 후·커밋 전후의 장애, caller 파일 유실, journal 불완전 꼬리, 중복 owner, 재시작을 통한 시도 횟수 초기화 시도를 검사합니다. 두 원천 PostgreSQL은 중지 상태로 유지하며, 출력 600,000행과 게시 수·예약 반환을 확인합니다.

정밀 중단점 API는 `VERDANDI_TEST_FAULTS=1`에서만 활성화됩니다. 시험이 이 API에서 controller를 멈춘 뒤 OS를 통해 실제 프로세스를 강제 종료합니다. 정상 실행에서는 비활성입니다.

## 범위와 전제

이전 unnamed-Job 프로토타입의 비어 있지 않은 실행 폴더는 이전 프로세스를 안전하게 식별할 수 없으므로 자동 인수하지 않습니다. 보관된 실험 자료를 그대로 운영 실행 폴더로 쓰지 않습니다. 새 버전의 managed Local 실행 폴더에서 재기동 복구를 지원합니다. `combo`의 파일·DB 수집·Backfill·Compaction 재기동은 [확장 계약](COMBO-RECOVERY.md)을 따릅니다. Kubernetes, 물리 디스크 유실과 외부 sink의 exactly-once 처리는 별도입니다. 불변 원본이나 커밋된 게시 데이터가 손상된 경우 원천 재조회로 숨기지 않고 실패/거부합니다. 운영 부하 SLO와 처리 용량 인증도 별도입니다.

named Job의 수명·KILL_ON_JOB_CLOSE와 하위 트리 종료 동작은 [Microsoft Job Objects 문서](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)에 근거합니다. 불변 파일의 논리 참조는 작업 명세에 남고, controller가 살아 있을 때는 Windows 읽기 공유 핸들이 쓰기·삭제를 차단합니다. controller가 없는 동안 파일을 외부에서 지우는 것을 OS 핸들이 막아 주지는 않으므로 보관소 GC는 영속 미완료 작업의 입력 참조를 존중해야 합니다.

최종 실제 실행 결과: [2026-10-20 controller 재기동 검증](CONTROLLER-RECOVERY-VALIDATION-20261020.md).

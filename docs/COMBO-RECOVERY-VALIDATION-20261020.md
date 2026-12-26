# Combo controller 재기동 장애 주입 검증 — 2026-10-20

최종 두 Go 모듈 빌드와 단위 테스트 **16개**, 실제 controller 강제 종료·재시작 **9개 시나리오**가 통과했다. controller **18세대**를 실행했으며 외부 시험 Job 핸들은 재시작 동안 열어 두었다. 이전 actor·worker·engine의 PID와 생성 시각을 대조해 Eidos 자신의 Job fencing으로 종료됨을 확인했다.

| 장애 지점 | 결과 |
|---|---|
| 파일 청크·byte cursor 커밋 직후 | 저장된 prefix 재읽기 없이 suffix부터 계속 수집 |
| DB 배치 spool 동기화 후 raw 커밋 전 | spool에서 raw+cursor 채택, 해당 source range 재조회 0 |
| DB raw+cursor 커밋 후 ACK 전 | 기존 배치 보존, 커서부터 재개 |
| Backfill 과거 범위 커밋 후 | 독립 historical cursor 재개, 이미 저장한 범위 재조회 0 |
| Compaction intent 저장 후 rename 전 | 동기화된 gzip staging 채택, generation 게시 1건 |
| Compaction 파일 rename 후 게시 전 | 최종 파일 검증 후 게시 완료 |
| Compaction 게시 커밋 후 | 기존 generation 유지, 중복 게시 없음 |
| DAG AB 파일 설치 후 게시 전 | 기존 task publication intent 채택, AB 재실행 없음 |
| 전체 background 완료 후 | 두 DB 중지·원본 B 파일 이름 변경 상태에서 완료 결과 자동 복구 |

각 시나리오는 실제 PostgreSQL 수집 **800행(Backfill 160행 포함)**, 파일 **6,462,258바이트/60,000행**, gzip generation **2개**, AB·BC·A1·A2·M 결과 **5개 × 60,000행**을 확인했다. 모든 raw 키·값·SHA·행수·cursor 연속성과 DAG 결과의 기대 산술 값 및 키 중복을 행별 검증했다. 전체 시험에서 DAG 게시 45건과 generation 게시 18건이 유지됐다. 이미 영속 저장된 DB range·파일 prefix의 재조회는 0건이며, 이미 게시된 DAG 노드의 worker 재실행도 없었다. 미수집 suffix를 읽는 정상 source query와 구분한 결과다.

마지막 재기동에서는 두 원천 PostgreSQL을 정지하고 시험 전용 원본 B 파일을 다른 이름으로 옮겼다. DB source query·파일 source read·DAG worker 신규 실행 없이 기존 불변 사본과 커서·게시 기록으로 완료 상태가 복구됐다. 공유 원본 fixture는 변경하지 않았다.

독립 감사 도구로 각 Admission journal을 처음부터 재계산했다. **수용 63건 = 정상 반환 53건 + 재조정 회수 10건**이고, 각 시험의 최종 CPU·메모리·spill·slot 예약은 모두 0이었다. 최대 동시 예약은 **576MiB / 800mCPU / spill 2,048MiB / 1 slot**로 공통 예산 안이었다. 모든 감사 순번과 재조정 snapshot이 일치했고, 두 SQLite 저장소의 integrity_check, 게시 파일 크기·SHA, 남은 intent 0건, gzip 실파일과 게시 목록의 일치도 확인했다. 종료 후 시험 실행 경로의 프로세스는 없었고 두 DB 컨테이너는 작업 전의 중지 상태로 복원했다.

코드·재현 설정·검증 요약은 Git에 보존하고 원본·DB·바이너리·이벤트 로그는 D:에 둔다.

- [이식 가능한 결과 요약](../reports/Eidos-Combo-20261020/summary.json)
- [독립 journal 감사와 코드·바이너리 SHA](../reports/Eidos-Combo-20261020/audit.json)
- [D: 상세 결과](<D:/Eidos-Reference-Archive/working/runtime/combo-recovery-20261020-114705/summary.json>) — 같은 폴더에 18세대 이벤트·stderr, background log, SQLite와 게시 출력 보존
- [구현 계약과 보장 경계](COMBO-RECOVERY.md)

재현:

```powershell
.\tools\build.ps1
.\tools\test.ps1
python .\tools\run_experiment.py combo_recovery
python .\tools\verify_combo_recovery.py D:\Eidos-Reference-Archive\working\runtime\combo-recovery-<실행태그>
```

검증 범위는 기존 Windows Local combo의 프로세스 강제 종료와 정상 보존 저장소에서의 복구다. 운영 지표는 합성값이며, 실제 DB를 수집했어도 운영 지연 SLO·수용 용량을 인증한 시험은 아니다. 영속 저장 전 유실된 읽기는 재시도할 수 있다. Backfill은 기존 과거 키 범위 수집이고 Compaction은 gzip generation 경로다. 범용 raw replay planner, 원본 삭제 GC, 전원·디스크 손실, 외부 sink exactly-once는 별도다.

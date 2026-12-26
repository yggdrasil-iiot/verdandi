# 저장 위치와 정리 정책

C: 프로젝트에는 코드·사양서·보고서 사본과 최소 재현 입력만 유지합니다. `reports/`는 Git에 포함되며, 약 200MiB인 `artifacts/replay/`의 600,000행·60,000행 CSV 입력 6개는 Git에서 제외합니다. 입력의 기대 SHA256·행수·크기는 `config/minimal-inputs.json`에 기록했습니다.

## D: 참조 보관소

기본 위치는 `D:/Eidos-Reference-Archive`입니다. `config/archive-location.json` 또는 환경 변수 `VERDANDI_ARCHIVE_DIR`로 변경할 수 있습니다.

- `labs/`, `legacy-temp/`: 과거 보고서 원본·측정 로그·결과 manifest·검증용 SQLite·고유 CSV·실험 소스.
- `runtime/`: 프로젝트 통합 직후 수행한 기능 검증 기록. 재빌드 가능한 실행 파일은 제거했습니다.
- `dependencies/`: 해시로 검증한 DuckDB CLI·SQLite DLL 각 한 벌. 폐쇄망 재현을 위한 외부 의존성이며 Git에는 포함하지 않습니다.
- `migration/`: 최초 이동 전 파일 목록과 해시 검증 결과.
- `cleanup/`: 이번 이동 로그, 삭제 목록, 중복 CSV 참조 색인과 사후 검증.
- `working/`: 앞으로 생성하는 빌드·실험 출력. C:에 대규모 결과가 누적되지 않도록 작업 영역도 D:로 지정했습니다.

## 보존과 삭제

측정 JSON·JSONL·로그·결과 manifest와 커서/원본 저장 검증용 SQLite는 보존했습니다. 고유한 CSV는 D:에 남겼습니다. 해시와 크기가 모두 동일한 CSV만 한 벌을 남기고 나머지를 `*.csv.ref.json`으로 바꿨습니다. 참조 파일과 `cleanup/csv-index.json`에 실제 CSV의 보관 위치와 SHA256이 있습니다. `tools/layout.py`의 `archived()`가 이 참조를 해석합니다.

재생성 가능한 실행 파일·DLL 복사본·빌드 디렉터리·임시 DuckDB·부분 출력·다운로드/패키징 ZIP·로컬 .NET SDK·생성된 SQLite 원천 fixture는 정리했습니다. 정확한 파일 경로·크기·사유와 확보된 삭제 전 SHA256은 `cleanup/deleted-files.jsonl`에 있습니다. 검증용 SQLite 저장소를 통째로 삭제하지 않았습니다. 재빌드 가능한 SDK·빌드 파일 중 일부는 불필요한 재읽기를 피하기 위해 삭제 전 해시를 생략했으며, 당시 측정한 바이너리 해시 기록은 보존했습니다.

이전 전체 이동 검증은 정리 전 상태의 기록입니다. 의도적인 삭제 후에는 다음 명령으로 보존 파일과 중복 참조, 최소 입력을 확인합니다.

```powershell
python .\tools\verify_archive.py
python .\tools\prepare_inputs.py --from-archive
```

과거 manifest에 든 절대경로는 당시 실행 사실을 보존하기 위해 그대로 두었습니다. 코드에서 과거 입력을 열 때는 원래 경로를 `archived()`에 전달하세요. 삭제된 중복 CSV를 특정 원래 경로로 다시 만들어야 한다면 해당 `*.csv.ref.json`의 canonical 파일을 복사하면 됩니다.

최신 사양서와 보고서 사본의 탐색 링크는 현재 C:/D: 배치에 맞췄습니다. 파일 이동과 정리는 실험 성능을 재인증한 것이 아닙니다. 이번 작업에서 원천 DB 부하 실험은 수행하지 않았습니다.

## 정리 결과 — 2026-10-20

- C: 프로젝트: 약 211.9MiB. 이전 약 67.1GiB에서 축소했습니다.
- D: 참조 보관소: 약 27.52GiB.
- 재생성 산출물 9,417개 정리: 10.49GiB.
- 동일한 CSV 427개 중복 제거: 28.93GiB.
- 두 작업으로 삭제한 파일 내용 합계: 39.42GiB.
- C: 여유 공간: 측정 시 약 99.3GiB. 다른 프로그램의 활동으로 변할 수 있습니다.

사후 검증은 통과했습니다. 최초 목록의 16,256개 파일 중 6,417개 보존·9,412개 명시적 정리·427개 중복 참조를 대조했고, 소스 SHA256 534개·공유 canonical CSV 44개·최소 입력 6개를 검증했습니다. 정리 개수 9,417개에는 최초 통합 뒤 생성된 파일 5개도 포함됩니다. 상세 수치와 검증 결과는 D:의 `cleanup/storage-summary.json`, `cleanup/verification.json`에 있습니다.

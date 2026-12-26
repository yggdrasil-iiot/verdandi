# pilot-kit-notice-gaps-20261118
- 대상: PR #96의 두 고지 공백을 보완하는 커밋 `9ccf005`로부터 빌드된 키트이다(대장 `I-34`, `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 14절). [관측]
- `observations/`: `fetch.tsv`(URL, 크기, SHA-256을 포함하여 내려받은 두 파일), `zstd-jni-native.txt`, `check-first.txt` 및 `check.txt`(패턴 수정 전후의 14개 점검), `components-case.txt`(사례 G 및 H), `kit-compare-3f920dd.txt`(키트 `3f920dd`와의 차이점), `package.log`(빌드 출력), 키트 `fb3b509`의 `THIRD-PARTY.txt` 사본을 포함한다. [관측]
- `scripts/`: `components.py`(`pilot-kit-notices-20261118`의 스크립트 사본으로 직접 검토한 두 기록을 추가하며 데이터 파일은 이제 이 사본을 지정한다), `check.py`(2개의 추가 점검), `components_case.py`, `zstd_symbols.py`, `manifest.py`(`MANIFEST.json` 작성 및 검증)를 포함한다. [관측]
- 로컬 경로는 `<dist>`(키트 출력 폴더) 및 `<sources>`(내려받은 파일 폴더)로 대체된다. [관측]
- 이번 PR의 읽기 전용 외부 검토는 1차 NOT YET, 2차 MERGE OK(P3 네 건)이다. 이를 반영한 뒤 다시 빌드한 키트 `fb3b509`도 14개 점검을 통과하였다(`observations/rebuild-fb3b509.txt`). [관측]
- 1차 읽기 전용 외부 검토(NOT YET)에서는 Zstandard 라이브러리가 내부에 컴파일되어 있다는 주장이 바이트 문자열 개수에만 근거하고 있었고(P2), 본 README가 어떠한 파일도 담겨 있지 않은 상태에서 검토 기록 폴더를 지목하고 있었다는 점(P3)을 확인하였다. 현재 `scripts/zstd_symbols.py`는 DLL의 PE 가져오기 표와 내보내기 표, 그리고 COFF 기호 표도 함께 읽으며, `components.json`의 설명과 14절도 이에 맞추어 변경되었고, 키트를 다시 빌드하여 재차 점검하였다(`observations/rebuild-9bfd18f.txt`). [관측]

# 무부하 범위 8.33 % 재검토 (2026-11-16)

## 0. 문서 정보
- 날짜: 2026-11-16; 관련 문서: docs/CALIBRATED-R3-REPEAT-20261115.md (PR #68, band origin), docs/HOST-RUN-SAMPLER-20261115.md (PR #69), docs/HOST-RUN-LOADED-20261115.md (PR #70), docs/HOST-RUN-ATTRIBUTION-20261115.md (PR #71), docs/HOST-RUN-ATTRIBUTION-QUIET-20261115.md (PR #72), docs/HOST-RUN-INTERLEAVED-20261115.md (PR #73); 증거: experiments/vslice/evidence/quiet-band-review-20261116/ (scripts/analyze.py, scripts/manifest.py, MANIFEST.json); 결과: experiments/vslice/results/v1-quiet-band-review.json. [관측]

## 1. 요약
- PR #68은 결과를 확인한 후 임시 Oracle R2+R3 quiet 범위를 선택함: 8개 빠른 run의 run 전체 호스트 % Processor Time 평균 7.07-8.33 %; experiments/vslice/hostrun.py는 QUIET_MAX_PCT = 8.33으로 설정하고 하네스는 이 값 이하에서 quiet=true로 표시함. [관측]
- PR #68은 15개 run을 790 s 기준으로 빠른 그룹(8개 run, R3 740.7-777.6 s, 호스트 평균 7.07-8.33 %)과 느린 그룹(7개 run, R3 797.6-849.8 s, 호스트 평균 9.23-11.88 %)으로 나누었으며, 777.6 s와 797.6 s 사이에는 run이 없었음. [관측]
- 유도 부하가 없는 PR #72·#73의 3개 run(attr-2, -4, -6)은 모두 quiet=false(8.36-9.12 %)를 받았으며, PR #73은 해당 범위의 재검토를 별도 작업으로 남겨둠. 본 문서는 그 재검토에 해당함. [관측]

## 2. 방법
- 신규 run은 없음. analyze.py는 커밋된 결과 파일만 읽음: v1-calibrated-r3-repeat.json (PR #68, 유도 부하 없는 15개 Oracle run 및 유도 부하 있는 2개 run, 외부 host.csv run 전체 평균), v1-host-run-sampler.json (PR #69, 1개 run), v1-host-run-loaded.json (PR #70, 1개 유도 부하 run), v1-host-run-attribution.json (PR #71-#73 run 1-6; 1, 3, 5는 유도 부하). PR #68 이후의 8개 run(유도 부하 없음 4개, 있음 4개)은 하네스 host_run 평균을 사용함. [관측]
- PR #68의 run들은 in-sample(해당 run들로부터 범위가 선택됨)이며, 이후 기록된 8개 run(유도 부하 없음 4개, 유도 부하 있음 4개)은 out-of-sample임. [관측]
- quiet는 hostrun.quiet()로 계산됨; "fast"는 R3가 777.6 s 이하(PR #68의 빠른 그룹 상한)임을 의미함; 동일한 개수 집계가 PR #68의 자체 경계인 790 s 기준으로도 계산됨. [결정]
- 유도 부하가 없는 19개 run 및 전체 25개 run에 대해 최소제곱 직선 R3 = a + b × host mean과 Pearson r을 피팅함. [관측]
- 두 평균이 모두 존재하는 경우, 하네스 평균을 PR #68 스타일의 더 넓은 host.csv 윈도우 평균과 비교함. [관측]

## 3. 결과
- Table A (유도 부하가 없는 19개 run, host mean 기준 정렬; 컬럼: run, sample, host mean %, R3 s, quiet): [관측]

| run | sample | host mean % | R3 s | quiet |
| :--- | :--- | :--- | :--- | :--- |
| oracle-hostcal-prE2-5 | in | 7.07 | 777.6 | true |
| oracle-calrep-diag-prE2-6 | in | 7.16 | 758.6 | true |
| oracle-calrep-diag-prE2-2 | in | 7.33 | 740.7 | true |
| oracle-calrep-diag-prE2-3 | in | 7.37 | 743.6 | true |
| oracle-calrep-prE2-2 | in | 7.47 | 749.6 | true |
| oracle-calrep-diag-prE2-1 | in | 7.49 | 759.6 | true |
| oracle-hostcal-prE2-6 | in | 7.52 | 764.6 | true |
| oracle-hostrun-prE2-1 | out | 7.97 | 776.7 | true |
| oracle-hostcal-prE2-4 | in | 8.33 | 767.7 | true |
| oracle-hostrun-attr-prE2-6 | out | 8.36 | 781.5 | false |
| oracle-hostrun-attr-prE2-2 | out | 8.65 | 795.6 | false |
| oracle-hostrun-attr-prE2-4 | out | 9.12 | 798.7 | false |
| oracle-sinkrestart-prE2-1 | in | 9.23 | 797.6 | false |
| oracle-preflight-prE2-5 | in | 9.4 | 816.6 | false |
| oracle-sinkrestart-prE2-2 | in | 9.47 | 801.7 | false |
| oracle-preflight-prE2-4 | in | 9.94 | 805.7 | false |
| oracle-calrep-prE2-1 | in | 10.01 | 828.9 | false |
| oracle-preflight-prE2-6 | in | 11.41 | 842.9 | false |
| oracle-calrep-prE2-3 | in | 11.88 | 849.8 | false |

- 유도 부하 run: host mean 13.85-16.71 %, R3 878.0-990.4 s, 모두 quiet=false. [관측]
- Table B, cut 777.6 s: in-sample 15개 run, quiet&fast 8, not quiet&not fast 7, disagreements 0 (설계상 해당 run들로부터 범위가 선택됨); 유도 부하가 없는 out-of-sample 4개 run: quiet&fast 1 (oracle-hostrun-prE2-1), not quiet&not fast 3, disagreements 0; 전체 8개 out-of-sample run: disagreements 0. [관측]
- Table B, cut 790 s: in-sample disagreements 0; 유도 부하가 없는 out-of-sample 1개 disagreement: oracle-hostrun-attr-prE2-6 (8.36 %, 781.5 s)은 quiet=false이나 790 s 미만임. [관측]

| cut | sample | runs | quiet & fast | not quiet & not fast | disagreements |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 777.6 s | in-sample | 15 | 8 | 7 | 0 |
| 777.6 s | out-of-sample (유도 부하 없음) | 4 | 1 | 3 | 0 |
| 777.6 s | out-of-sample (전체) | 8 | 1 | 7 | 0 |
| 790 s | in-sample | 15 | 8 | 7 | 0 |
| 790 s | out-of-sample (유도 부하 없음) | 4 | 1 | 2 | 1 |
| 790 s | out-of-sample (전체) | 8 | 1 | 6 | 1 |

- PR #68의 빈 간격인 777.6-797.6 s 사이에 2개의 out-of-sample run이 위치함: oracle-hostrun-attr-prE2-6 (8.36 %, 781.5 s) 및 oracle-hostrun-attr-prE2-2 (8.65 %, 795.6 s). [관측]
- 유도 부하가 없는 19개 run에 대한 피팅: 기울기 21.45 s / %p, 절편 600.8 s, Pearson r 0.943, 잔차 RMS 10.5 s, 최대 25.2 s; 8.33 %에서의 피팅된 R3 = 779.4 s, 피팅 직선이 777.6 s를 지나는 호스트 평균 = 8.24 %. 전체 25개 run 대상 피팅: 기울기 25.53, r 0.98, 잔차 RMS 16.4 s, 최대 41.7 s; 8.33 %에서의 피팅된 R3 = 778.8 s, 777.6 s를 지나는 호스트 평균 = 8.28 %. [관측]
- 8.33 %에 가장 가까운 run: oracle-hostcal-prE2-4 8.33 % / 767.7 s (quiet), oracle-hostrun-attr-prE2-6 8.36 % / 781.5 s (not quiet). [관측]
- 윈도우 차이(하네스 평균에서 더 넓은 host.csv 평균을 뺀 값): oracle-hostrun-prE2-1 7.97 대 8.06 (-0.09); oracle-hostrun-load-prE2-1 15.45 대 15.42 (+0.03). [관측]

## 4. 해석
- out-of-sample에서도 해당 범위는 유도 부하가 없는 4개 run 중 4개(유도 부하 run을 포함하면 8개 중 8개)에서 777.6 s 기준으로 R3를 여전히 분리하였으며, 느린 quiet run은 없었음. [관측]
- 간격이 채워진 현재(781.5 s, 795.6 s), PR #68의 빈 간격을 근거로 한 두 그룹 분리는 더 이상 이 표본으로 뒷받침되지 않음; 관측은 R3가 호스트 평균에 따라 대략 하나의 선(1 포인트당 약 21 s)을 따라 상승한다는 해석과 부합하며, 이 경우 quiet는 해당 추세상의 절단선(cut)으로 읽음. 두 체제(regime)가 있을 가능성은 경쟁 모형을 비교하지 않았으므로 배제하지 못함. [추론]
- 8.33 %는 피팅된 선이 빠른 그룹의 상한 777.6 s를 지나는 지점(8.24 %) 가까이에 있으며(8.33 %에서 피팅 R3 779.4 s), 이는 정확한 절단값의 검증이 아니라 근접성을 보여 줌; 이를 이동하더라도 추세가 사라지는 것은 아니며, run이 조사가 필요해지기 전까지 얼마나 벗어날 수 있는지만 달라질 뿐임. [추론]
- 8.33 %에서 약 0.1 포인트 이내의 run은 경계선(borderline)으로 보는 것이 실용적임(두 run의 윈도우 차이 -0.09 / +0.03에서 정한 경험칙이며 일반적인 불확도 한계가 아님): 한 지점(oracle-hostrun-attr-prE2-6, 8.36 %, 781.5 s)은 빠른 그룹 상한보다 3.9 s 위에 있음. [추론]
- PR #72·#73의 quiet=false인 3개 run은 PR #69보다 실행 외 호스트 프로세스(other minus busy)가 19-27 포인트 높았음(PR #73 문서); quiet=false는 이 높은 배경 및 높은 전체 호스트 평균과 함께 나타났으며, 배경이 원인일 수 있으나 배경이 R3를 늦췄다는 것은 입증되지 않음. [추론]

## 5. 한계
- 유도 부하가 없는 out-of-sample run이 4개에 불과하며, 그중 3개는 호스트 배경이 상승한 같은 날(2026-11-15)에 수행됨; 단일 랩톱; Oracle R2+R3 한정; PR #68의 run들은 하네스보다 더 넓은 윈도우를 사용함. [관측]
- 호스트 CPU를 증가시키는 코드 퇴행(regression)이 quiet=false 뒤에 숨을 수 있는지 여부는 테스트되지 않음. [근거 필요]

## 6. 결정
- QUIET_MAX_PCT = 8.33을 변경 없이 유지함; 코드 변경 없음; 해당 범위는 임시(provisional) 및 Oracle 전용으로 유지됨. [결정]
- PR #68의 분리된 두 그룹 및 790 s 경계를 더 이상 판정 근거로 쓰지 않음; R3를 비교하기 전에 quiet=false를 퇴행(regression)이 아닌 PR #68 §6에서 이미 결정한 바와 같이 "호스트 부하를 먼저 조사한 후 코드를 조사"로 처리함. [결정]
- 8.33 %의 0.1 포인트 이내인 run은 경험칙에 따라 경계선(borderline)으로 취급하고 호스트 평균을 병기하여 R3를 보고함. [결정]

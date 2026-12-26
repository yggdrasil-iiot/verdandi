from pathlib import Path
import json,statistics,hashlib,html,zipfile,shutil,platform
D=Path(r'D:\Eidos-Fanout-20261019');R=Path(__file__).parent
runs=json.loads((D/'results.json').read_text());assert len(runs)==10
normal=[x for x in runs if not x['fault']];fault=[x for x in runs if x['fault']];assert len(normal)==6 and len(fault)==4
stats={}
for mode in ['copy','ref']:
 a=[x for x in normal if x['mode']==mode];stats[mode]={}
 for key in ['wall_s','cpu_s','peak_commit_mib','peak_sum_rss_mib','payload_http_bytes','control_json_bytes','logical_read_bytes','logical_write_bytes','host_cpu_median_percent']:
  values=[x[key] for x in a];stats[mode][key]={'median':statistics.median(values),'min':min(values),'max':max(values)}
 stats[mode]['task_seconds']={n:statistics.median(x['tasks'][n]['seconds'] for x in a) for n in ['AB','BC','A1','A2','M']}
faults=[]
for r in fault:
 events=[json.loads(x) for x in (Path(r['path'])/'events.jsonl').read_text().splitlines()];target=r['fault'];published=[x for x in events if x['type']=='published'];assert len(published)==5 and len({x['name'] for x in published})==5
 assert r['tasks'][target]['attempts']==2
 assert all(x['attempts']==1 for n,x in r['tasks'].items() if n!=target)
 t=next(x['utc']/1e9 for x in published if x['name']==target);delta=t-r['injection']['at'];assert delta>=0
 faults.append({'mode':r['mode'],'fault':target,'recovery_to_publish_s':delta,'attempts':r['tasks'][target]['attempts'],'unaffected_tasks_attempts':1,'source_requeries':0,'rows_each_output':600000,'unique_publications':5,'failed_staging_files':len(list((Path(r['path'])/target/'1').glob('output.part.csv'))),'all_results_pass':True})
for r in runs:
 assert r['cpu_rate_applied']==1000 and r['job_memory_bytes_applied']==1073741824 and r['source_files_remained_offline']
 assert all(v['rows']==600000 and v['each_key_once'] and v['sha_verified'] for v in r['validation'].values())
 assert max(p['peak_spill'] or 0 for p in r['engine_profiles'])>0
raw=json.loads((D/'raw'/'capture.json').read_text());assert sum(x['Rows'] for x in raw.values())==1800000
import sqlite3
conn=sqlite3.connect(D/'raw'/'catalog.sqlite');catalog=conn.execute('SELECT name,n,cursor FROM captured ORDER BY name').fetchall();conn.close();assert all(n==c==600000 for _,n,c in catalog)
summary={'normal':stats,'faults':faults,'all_final_runs_pass':True,'runs':10,'raw_bytes':sum(x['Bytes'] for x in raw.values()),'raw_cursor_catalog':catalog,'scope':'single-host Windows; SQLite+CSV; copied worker-local durable spool vs immutable CSV references; not mmap zero-copy'}
(D/'analysis.json').write_text(json.dumps(summary,indent=2))
# Development snapshots are approximate, not proof that no transient task ran.
before=json.loads((D/'host-before.json').read_text());after=json.loads((D/'host-after.json').read_text());b={x['pid']:x for x in before};delta=[]
for x in after:
 if x['pid'] in b and x['name']==b[x['pid']]['name']:
  c=x['cpu_s']-b[x['pid']]['cpu_s']
  if c>0:delta.append({'name':x['name'],'pid':x['pid'],'cpu_delta_s':c})
summary['background_process_cpu_delta']=sorted(delta,key=lambda x:x['cpu_delta_s'],reverse=True)[:20]
(D/'analysis.json').write_text(json.dumps(summary,indent=2))
def table(headers,rows):return '<table><thead><tr>'+''.join('<th>'+html.escape(str(x))+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table>'
rows=[]
for key,label in [('wall_s','전체 DAG 완료 시간 (초)'),('cpu_s','합산 CPU (CPU초)'),('peak_commit_mib','Job private commit 피크 (MiB)'),('peak_sum_rss_mib','동시 RSS 합산 피크 (MiB)'),('payload_http_bytes','본문 HTTP 전달량 (bytes)'),('control_json_bytes','제어 JSON 크기 (bytes)')]:
 row=[label]
 for mode in ['copy','ref']:
  d=stats[mode][key];row.append(f"{d['median']:,.2f} [{d['min']:,.2f}–{d['max']:,.2f}]")
 rows.append(row)
body='''<h1>Eidos · 분기와 재결합 실측</h1><p>2026-10-19 · Go 1.26.4 / DuckDB CLI 1.5.6 / Windows · 정상 6회 + 장애 4회</p><p class="lead">불변 원본 참조는 본문 복제와 재전달을 없앴다. 조인 메모리는 공유되지 않았으며, 이 실험에서는 참조 방식의 메모리 피크가 더 높았다.</p><h2>실제로 실행한 DAG</h2><pre>A (CSV) ─┬─ AB = join(A,B) ─┐\n         ├─ A1              ├─ M = join(AB,BC) + transform\n         └─ A2              │\nB (DB) ──┬─ AB              │\n         └─ BC = join(B,C) ─┘\nC (DB) ───── BC</pre><p>A·B·C 각 60만 행, 총 180만 행. 고유 키 id, 정수 값 v, 96자 payload. B·C는 실제 SQLite DB에서 Go의 SQLite DLL 어댑터로 2만 행씩 읽었다. A는 Go 파일 어댑터로 스트리밍 수집했다. 원본 파일을 sync·rename한 뒤 원본 해시·길이·행 수와 커서를 SQLite WAL/FULL 트랜잭션으로 저장했다.</p><p>변환 전 원천 A.csv·B.sqlite·C.sqlite를 모두 이름 변경해 오프라인으로 유지했다. 정상 실행부터 장애 복구까지 원천을 사용할 수 없었다. 수집 시 SELECT는 두 DB 합계 62회, 파일 open은 1회였다. 변환 중에는 캡처 원본과 게시된 중간 결과만 읽었다.</p><h2>같은 자원 예산과 전달 방식</h2><p>모든 Go·DuckDB 자손을 포함하는 Windows Job 하나: CPU hard rate 10%, private commit 합계 1GiB. affinity 16·17, 동시에 최대 4개 변환. Go 프로세스별 GOMAXPROCS=2 / GOMEMLIMIT=128MiB, DuckDB별 thread=1 / memory_limit=32MB / scratch 제한 2GB / CSV buffer 1MiB. 두 모드에 같은 SQL·입력·출력·재시도 정책을 적용했다. API로 적용된 Job CPU flags=5, rate=1000, memory=1GiB를 확인했다.</p><p>복제는 HTTP loopback으로 본문을 스트리밍해 worker 전용 CSV에 기록하고 sync한 후 같은 SQL을 실행한다. 참조는 경로·SHA256·길이·행 수를 JSON으로 전달하고 공유 불변 CSV를 직접 읽는다. 모든 결과는 staging→sync→해시 검증→rename→SQLite 게시를 거친다. 이는 ‘worker 로컬 spool 복제’와 ‘로컬 파일 참조’ 비교이다. 스트리밍 전용 전송이나 실제 원격 네트워크, mmap/Arrow zero-copy의 비교는 아니다.</p><h2>정상 3회씩: 중앙값 [최소–최대]</h2>'''+table(['항목','본문 복제','불변 참조'],rows)
body+='<p>CPU는 종료된 자손까지 Job 누적값으로 집계했다. RSS는 50ms 표본의 동시 합계이며 공유 페이지를 중복 계산할 수 있다. Job commit은 private commit 상한으로 OS 파일 캐시 전체를 포함하지 않는다. HTTP 본문 bytes는 서버가 성공적으로 기록한 응답 본문 길이이며 헤더·물리 NIC 트래픽은 포함하지 않는다. 제어 JSON은 작업 파일과 stdout 레코드 길이로 별도 계측했다. I/O counters는 파일·파이프·소켓을 포함하는 논리 I/O이며 물리 디스크 전송량으로 해석하면 안 된다.</p>'
body+='<h2>단계별 완료 지연 중앙값 (초)</h2>'+table(['단계','복제','참조'],[[n,f"{stats['copy']['task_seconds'][n]:.3f}",f"{stats['ref']['task_seconds'][n]:.3f}"] for n in ['AB','BC','A1','A2','M']])
body+='<p>각 단계의 지연은 전달 준비부터 SQL·sync·검증·게시까지다. M은 AB와 BC가 게시된 후 시작한다. 전체 DAG 지연에는 선행 단계 대기까지 포함한다. 수집은 두 방식에 공통인 선행 작업이므로 CPU·지연 비교 구간에서 제외했다. 처리 완료 후 독립 Python 정답 검증도 측정 구간 밖에서 수행했다.</p><h2>장애 주입 결과</h2>'+table(['전달','장애 지점','재게시까지 초','해당 재시도','다른 작업 시도','원천 재조회','결과'],[[x['mode'],x['fault'],f"{x['recovery_to_publish_s']:.3f}",x['attempts'],1,0,'통과'] for x in faults])
body+='''<p>AB 시험은 engine_started 후 350ms에 Go worker와 DuckDB 자손을 종료했다. M 시험은 결과 파일 sync 후 게시 전 대기 지점에서 같은 작업 단위를 종료했다. 외부 계측기가 subtree를 종료했고 Go 관리자는 실패를 감지해 해당 작업만 재시도했다. worker 단독 사망 시 고아 자손 정리를 운영체제가 자동 보장하는 구조까지 구현한 것은 아니다. 운영판에서는 worker별 Job/cgroup 수명 관리를 추가해야 한다.</p><p>10회 모두 각 출력 60만 행의 키 범위·중복·행별 수식·96자 payload·SHA256를 독립 검증했다. AB=2x+1, BC=3x+4, A1=7x, A2=x², M=9x+7 (x=id mod 10000). 게시 catalog에는 정확히 다섯 결과만 남았다. 중단된 staging은 입력 manifest에 게시하지 않았으며 감사용으로 보존했다. 전체 작업 동안 원천 파일·DB가 오프라인이고 캡처 커서는 세 소스 모두 600000으로 유지되었다.</p><h2>실제 spill과 메모리 해석</h2>'''
profiles=[]
for mode in ['copy','ref']:
 for n in ['AB','BC','M']:
  ps=[p for r in normal if r['mode']==mode for p in r['engine_profiles'] if Path(p['path']).parent.parent.name==n]
  profiles.append([mode,n,f"{statistics.median(p['peak_buffer'] for p in ps)/2**20:.2f}",f"{statistics.median(p['peak_spill'] for p in ps)/2**20:.2f}"])
body+=table(['방식','조인','DuckDB 보고 buffer 피크 MiB','temp 피크 MiB'],profiles)
body+='''<p>AB·BC·M에서 실제 spill을 확인했다. 엔진 프로파일의 buffer 피크가 설정값 32MB를 초과하는 경우도 있다. 엔진 설정을 전체 프로세스의 물리 메모리 보장으로 간주하지 않고 OS 상한을 유지해야 한다. 참조 공유는 데이터 복제 비용을 줄이지만 각 조인의 해시 상태·파싱·출력은 별도다. 작업 시작 시점과 겹침이 달라지므로 메모리가 자동 감소한다고 결론내리지 않는다.</p><h2>기존 도구로 처리할 범위</h2>'''
body+=table(['도구','이미 제공하는 기능','Eidos에 남는 검토/통합'],[
 ['DuckDB · 이번 실제 사용','CSV 읽기, SQL 조인, 후속 조인, out-of-core spill','Go에서 격리 프로세스로 실행; OS 전체 상한·게시·수명 관리'],
 ['Apache NiFi','불변 Content Repository, 참조 전달, copy-on-write, WAL·재생','기존 어댑터/흐름 재사용 후보. processor별 OS 격리는 별도'],
 ['Apache Beam / Go SDK','CoGroupByKey 다중 입력 조인, 분기·후속 변환, runner 실행','분산 실행기가 필요하면 기존 runner 우선 평가. runner별 기능·배포·자원 격리 확인'],
 ['Ray Data / Core','Dataset.join, 프로세스 실행, object store; 같은 노드 NumPy 공유','Python/Windows 배포 조건, owner 장애와 원본 영속성 별도. Windows는 beta']])
body+='''<p>분기·재결합 자체는 Eidos만의 새로운 문제가 아니다. 이 프로토타입의 작은 스케줄러를 범용 분산 엔진으로 확대하기 전에 Beam 등의 runner를 검토해야 한다. Eidos가 담당할 가치는 원천별 수집 허용량과 운영 피드백, durable 원본·커서, 보존 pin, OS 자원 정책, 안전한 결과 게시 및 어댑터 통합이다.</p><h2>이 결과에 따른 배치 전략</h2><p>같은 호스트에서는 원본과 중간 결과를 불변 객체로 한 번 게시하고 작업에는 참조를 전달한다. DAG 간선을 데이터 복제 명령으로 만들지 않는다. 조인별 예상 메모리·scratch 사용량을 예약하여 동시 실행을 제한한다. 서로 다른 호스트에서는 호스트별 객체 캐시에 한 번 가져온 뒤 그 호스트의 worker들이 공유하는 방식이 후속 후보이다. 원격 캐시와 실제 네트워크는 이번에 검증하지 않았다.</p><p>Backfill은 동일 캡처 catalog에 신규 범위를 넣고, Compaction은 새 물리 generation을 만든 뒤 기존 읽기 pin이 해제될 때만 이전 generation을 회수하는 정책이 필요하다. 이번에는 모든 원본과 중간 결과를 보존해 복구 안전성을 확보했으며 Compaction·GC·동시 Backfill 자체는 재시험하지 않았다. 보존 한도 초과 시 재조회 없는 복구 보장은 해당 보존 범위 밖으로 확장할 수 없다.</p><h2>한계와 남은 검증</h2><p>실제 SQLite DB와 합성 파일을 사용한 단일 호스트 bounded batch 시험이다. PostgreSQL·산업용 드라이버·연속 스트림·교차 DB 일관성·skew와 다대다 폭증·manager 또는 호스트 장애·디스크 손상·전원 장애는 검증하지 않았다. 원천 오프라인 시험은 캡처 뒤의 변환·worker 복구를 검증하며 생산 운영 지연 SLO를 인증하지 않는다. source/worker 권한 경계나 악성 UDF 보안 sandbox도 아니다.</p><p>정상 순서는 copy/ref, ref/copy, copy/ref였다. 캐시는 강제로 비우지 않았다. 호스트 CPU 중앙값은 약 28%로 배경 부하가 있었으며 3회 반복만으로 통계적 우월성이나 다른 머신의 성능을 보장할 수 없다. 예비 실행은 별도 디렉터리에 보존했다: 64MB 초기 기본 CSV 버퍼에서 OOM, 계측 종료 경합 수정, 이후 CSV 1MiB / preserve_insertion_order=false 적용, 64MB와 32MB 예비 정상 검증. 본 시험 조건은 그 후 고정했다.</p><h2>근거 문서</h2><ul>'''
urls=[('DuckDB memory management','https://duckdb.org/2024/07/09/memory-management'),('NiFi immutable content','https://nifi.apache.org/nifi-docs/nifi-in-depth.html'),('Beam Go CoGroupByKey','https://beam.apache.org/documentation/programming-guide/#cogroupbykey'),('Beam runners','https://beam.apache.org/documentation/runners/capability-matrix/'),('Ray Data joins','https://docs.ray.io/en/latest/data/joining-data.html'),('Ray object sharing','https://docs.ray.io/en/latest/ray-core/objects/serialization.html'),('Ray object fault tolerance','https://docs.ray.io/en/latest/ray-core/fault_tolerance/objects.html'),('Ray Windows support','https://docs.ray.io/en/latest/ray-overview/installation.html')]
body+=''.join(f'<li><a href="{u}">{t}</a></li>' for t,u in urls)+'</ul><p>로컬 증거: configuration.json, analysis.json, results.json, 각 trial의 result/events/resources/profile, raw/catalog.sqlite, source-audit.json, source.zip.</p>'
css='body{font:16px/1.65 system-ui,"Malgun Gothic",sans-serif;max-width:1100px;margin:48px auto;padding:0 28px;color:#182538;background:#f6f8fc}h1{font-size:36px;line-height:1.2}h2{margin-top:38px}table{width:100%;border-collapse:collapse;background:white;margin:18px 0;font-size:14px}th,td{text-align:left;padding:11px;border:1px solid #dbe3ef}th{background:#e8eef8}pre{padding:20px;background:#15263d;color:#d8edff;border-radius:8px;overflow:auto}.lead{background:#e8f3ec;border-left:5px solid #238658;padding:18px}a{color:#1668b0}p{max-width:1000px}'
(D/'report.html').write_text('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Eidos fan-out benchmark</title><style>'+css+'</style><body>'+body+'</body></html>',encoding='utf8')
source=D/'source-code';source.mkdir(exist_ok=True)
for name in ['main.go','native.go','go.mod','bench.py','winjob.py','report.py']:shutil.copy2(R/name,source/name)
readme='''Eidos Go fan-out prototype — 2026-10-19

Start with report.html, analysis.json and configuration.json. Every final trial is preserved; pilot folders have non-positive rep numbers or debug-ref.

Runtime: Go 1.26.4 Windows/amd64; DuckDB CLI 1.5.6; sqlite3.dll 3.53.1; Python with psutil. External processes and DLLs are not in source.zip. The provided prototype runtime folder is <legacy-temp>\\eidos-fanout-20261019. SHA256 of code/binaries actually tested is in configuration.json. native.go and winjob.py reuse the previous comparison's SQLite FFI and Windows Job harness.

Reproduce with a fresh data directory: copy the source to a new folder, place duckdb.exe and sqlite3.dll beside the executable, edit bench.py D to a NEW dedicated directory, create that directory, then run:
  go build -o eidos-fanout.exe .
  python bench.py fixture
  python bench.py main
Do not run fixture or main against existing evidence folders: creation is deliberately exclusive. fixture creates 600k rows per source, captures them with Go and renames source files offline. main runs 3 trials per delivery mode and 4 subtree fault trials; independent validation runs after each job's measured interval. A full campaign retains several GB including private copies, failed staging and five immutable results per trial.

Direct entrypoints:
  eidos-fanout.exe capture RAW_DIRECTORY SOURCE_DIRECTORY
  eidos-fanout.exe run TRIAL_DIRECTORY RAW_DIRECTORY copy|ref FAULT
  FAULT is empty, AB or M. AB/M enables a 3-second pre-publication interception window for that task's first attempt. The harness kills AB during engine execution and M at staging_ready. All modes run the identical DAG.

This is a bounded five-task prototype, not a production scheduler or a security sandbox. Go owns capture, reference delivery, subprocess lifecycle/retry and catalog publication; DuckDB owns joins/spill. Input retention is conservative: nothing is reclaimed. No physical network test, cold-cache claim, PostgreSQL operating SLO, concurrent Compaction/Backfill or complete OS crash durability is certified by this campaign.
'''
(source/'README.txt').write_text(readme,encoding='utf8');shutil.copy2(D/'configuration.json',source/'configuration.json');shutil.copy2(D/'oss-research.txt',source/'oss-research.txt')
with zipfile.ZipFile(D/'source.zip','w',zipfile.ZIP_DEFLATED) as z:
 for f in source.iterdir():z.write(f,f.name)
with zipfile.ZipFile(D/'source.zip') as z:assert z.testzip() is None
print(json.dumps(summary,indent=2))

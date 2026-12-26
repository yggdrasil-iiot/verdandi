# coding: utf-8
from pathlib import Path
import json,statistics as S,hashlib,csv,html,base64,shutil
R=Path(__file__).parent;D=Path(r'D:\Eidos-Runtime-Compare-20261018');O=D/'report';O.mkdir(exist_ok=True)
A=json.loads((R/'results.json').read_text());M={p.parent.name:json.loads(p.read_text()) for p in (R/'runs').glob('*/meta.json')}
N={'rust':'Rust','go':'Go','cs':'C#'}
def med(xs,k):return S.median(x[k] for x in xs)
def table(h,rows):return '<div class="scroll"><table><tr>'+''.join('<th>'+html.escape(str(x))+'</th>' for x in h)+'</tr>'+''.join('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in row)+'</tr>' for row in rows)+'</table></div>'
def md(h,rows):return '| '+' | '.join(h)+' |\n| '+' | '.join('---' for _ in h)+' |\n'+'\n'.join('| '+' | '.join(map(str,x))+' |' for x in rows)
perf=[];rows=[]
for mode in ['file','db']:
 for size in [1000,10000]:
  for lang in N:
   xs=[x for x in A if x['mode']==mode and x['batch_size']==size and x['lang']==lang and x['n']==2000000 and not x['track']];assert len(xs)==3
   v={'mode':mode,'batch_size':size,'lang':lang}
   for k in ['elapsed_ms','cpu_ms','peak_rss_mib','peak_private_mib','read_p99_ms','commit_p99_ms']:
    v[k]=med(xs,k);v[k+'_min']=min(x[k] for x in xs);v[k+'_max']=max(x[k] for x in xs)
   perf.append(v);rows.append([mode,size,N[lang],f'{v["elapsed_ms"]/1000:.3f}',f'{v["cpu_ms"]/1000:.3f}',f'{v["peak_rss_mib"]:.2f}',f'{v["peak_private_mib"]:.2f}',f'{v["read_p99_ms"]:.3f}',f'{v["commit_p99_ms"]:.3f}'])
gc=[];gr=[];phr=[];cr=[]
for mode in ['file','db']:
 for size in [1000,10000]:
  for lang in ['go','cs']:
   xs=[x for x in A if x['mode']==mode and x['batch_size']==size and x['lang']==lang and x['n']==2000000 and x['track'] and x['variant']==('clock' if lang=='go' else 'default')]
   v={'mode':mode,'batch_size':size,'lang':lang,'trials':len(xs),'pause_ms':med(xs,'gc_pause_ms'),'runtime_pause_ms':med(xs,'runtime_gc_pause_ms'),'max_pause_ms':max(x['gc_pause_max_ms'] for x in xs),'read_pause_ms':med(xs,'read_gc_pause_ms'),'commit_pause_ms':med(xs,'commit_gc_pause_ms'),'core_cycles_m':med(xs,'gc_stw_core_cycles')/1e6,'core_share_percent':S.median(x['gc_stw_core_cycles']/x['cycles']*100 for x in xs),'clock_uncertainty_us':max(x.get('go_clock_uncertainty_us') or 0 for x in xs)}
   if lang=='go':v['mark_cpu_estimate_ms']=med(xs,'gc_mark_cpu_estimate_ms')
   gc.append(v);gr.append([mode,size,N[lang],len(xs),f'{v["pause_ms"]:.3f}',f'{v["runtime_pause_ms"]:.3f}',f'{v["max_pause_ms"]:.3f}',f'{v["read_pause_ms"]:.3f}',f'{v["commit_pause_ms"]:.3f}'])
   cr.append([mode,size,N[lang],f'{v["mark_cpu_estimate_ms"]:.3f} ms estimated' if lang=='go' else f'{v["core_cycles_m"]:.3f} M cycles', '런타임 마킹 추정치, idle 포함' if lang=='go' else f'GC 핵심 구간 / 프로세스 주기 {v["core_share_percent"]:.2f}%'])
   for phase in ['read','commit']:
    hit=[];miss=[];amb=0;worst=[]
    for x in xs:
     bs=[json.loads(z) for z in (R/'runs'/x['label']/'aligned-batches.jsonl').read_text().splitlines()]
     for b in bs:
      if b[phase+'_gc_hit_certain']:hit.append(b[phase+'_ms'])
      elif b[phase+'_gc_hit_possible']:amb+=1
      else:miss.append(b[phase+'_ms'])
     w=max(bs,key=lambda x:x[phase+'_ms']);worst.append((w[phase+'_ms'],w[phase+'_gc_pause_ms']))
    w=max(worst);phr.append([mode,size,N[lang],phase,len(hit),amb,f'{S.median(hit):.3f}' if hit else '—',f'{S.median(miss):.3f}' if miss else '—',f'{w[0]:.3f}',f'{w[1]:.3f}'])
controls=[];nr=[]
for size in [1000,10000]:
 for lang in ['cs','go']:
  by={(x['rep'],x['variant']):x for x in A if x['n']==1000000 and x['batch_size']==size and x['lang']==lang and 1<=x['rep']<=5}
  pairs=[(by[i,'default'],by[i,'no-gc']) for i in range(1,6)];assert all(n['gc_pause_count']==0 for _,n in pairs)
  v={'batch_size':size,'lang':lang,'wall_change_percent':S.median((n['elapsed_ms']/d['elapsed_ms']-1)*100 for d,n in pairs),'cpu_change_percent':S.median((n['cpu_ms']/d['cpu_ms']-1)*100 for d,n in pairs),'cycles_change_percent':S.median((n['cycles']/d['cycles']-1)*100 for d,n in pairs),'full_cpu_change_percent':S.median((M[n['label']]['full_cpu_ms']/M[d['label']]['full_cpu_ms']-1)*100 for d,n in pairs),'default_rss_mib':S.median(d['peak_rss_mib'] for d,n in pairs),'no_gc_rss_mib':S.median(n['peak_rss_mib'] for d,n in pairs)}
  controls.append(v);nr.append([size,N[lang]]+[f'{v[k]:+.2f}%' for k in ['wall_change_percent','cpu_change_percent','cycles_change_percent','full_cpu_change_percent']]+[f'{v["default_rss_mib"]:.1f} → {v["no_gc_rss_mib"]:.1f}'])
fh={n:hashlib.sha256((D/f'source-{n}.csv').read_bytes()).hexdigest() for n in [300000,1000000,2000000]}
for m in M.values():
 if m['done']:assert m['validation']['payload_sha256']==fh[m['n']],m['label']
comp=[]
for m in M.values():
 for p in m['external']:
  if p['name'].lower() in ['go.exe','rustc.exe','cargo.exe','dotnet.exe','msbuild.exe','cl.exe','ninja.exe']:comp.append({'run':m['label'],**p})
audit={'main_metadata_runs':len(M),'completed_and_source_hash_valid':sum(bool(m['done']) for m in M.values()),'intentional_kills':sum(not m['done'] for m in M.values()),'source_sha256':fh,'external_compiler_cpu_deltas':comp,'trace_primary_trials':60,'common_telemetry_trials':36,'no_gc_trials':40,'clock_trials':12,'preflight_trials':5,'crash_resume_pairs':6}
assert audit['completed_and_source_hash_valid']==159 and audit['intentional_kills']==6
recovery=json.loads((R/'recovery-results.json').read_text());assert len(recovery)==6
out={'performance':perf,'gc':gc,'no_gc_controls':controls,'audit':audit,'recovery':recovery};(O/'summary.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
for name,data in [('performance.csv',perf),('gc-summary.csv',gc),('no-gc-controls.csv',controls)]:
 with (O/name).open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for x in data for k in x)));w.writeheader();w.writerows(data)
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
fig,axes=plt.subplots(2,2,figsize=(12,7),layout='constrained');colors={'rust':'#d57928','go':'#168dad','cs':'#8058b8'}
for ax,(key,title,scale) in zip(axes.flat,[('elapsed_ms','Capture time (s)',1000),('cpu_ms','Process CPU time (s)',1000),('peak_rss_mib','Sampled peak RSS (MiB)',1),('peak_private_mib','Sampled peak private commit (MiB)',1)]):
 for i,(mode,size) in enumerate([('file',1000),('file',10000),('db',1000),('db',10000)]):
  for j,lang in enumerate(N):
   ys=[x[key]/scale for x in A if x['mode']==mode and x['batch_size']==size and x['lang']==lang and x['n']==2000000 and not x['track']];xp=i+(j-1)*.2;ax.scatter([xp-.025,xp,xp+.025],ys,color=colors[lang],s=25,alpha=.75);ax.plot([xp-.07,xp+.07],[S.median(ys)]*2,color=colors[lang],lw=2)
 ax.set_xticks(range(4),['File 1k','File 10k','DB 1k','DB 10k']);ax.set_title(title);ax.grid(axis='y',alpha=.2);ax.set_ylim(bottom=0)
fig.legend([plt.Line2D([0],[0],marker='o',color=colors[l],lw=0) for l in N],list(N.values()),loc='outside upper right',ncols=3);fig.suptitle('Capture + durable raw store · 2M rows · GC trace disabled',fontsize=15);fig.supxlabel('All 3 trials and medians. CPU affinity 16/17; 512 MiB private commit cap; shared background load remains.',fontsize=9);fig.savefig(O/'comparison.png',dpi=150);plt.close(fig)
b64=base64.b64encode((O/'comparison.png').read_bytes()).decode()
intro='''<h1>Eidos 수집과 원본 저장의 Rust Go C# 실측</h1><p>2026년 10월 18일</p><p><b>Rust의 낮은 메모리 사용량은 확인됐다. GC가 없다는 이유로 처리 시간·CPU의 일관된 우위가 나타나지는 않았다.</b> 코어 언어 확정은 보류한다.</p>
<h2>같은 조건과 남은 외부 부하</h2><p>Windows 11 26200, Core Ultra 5 125H, 논리 CPU 18개, RAM 약 32GiB. 모든 수집 child는 ready gate 전에 affinity 16·17과 Job Object의 private commit 512MiB 제한을 적용했다. affinity는 전용 코어 예약이 아니다. 수집과 원본 저장은 같은 child이며 별도 Adapter–Store IPC나 변환 worker 폭주 격리를 비교한 시험은 아니다.</p><p>비교 전후 30초 CPU 평균은 각각 22.15%·20.98%, Explorer는 약 1.88개 CPU 상당의 시간을 사용했다. dllhost·Docker VM 등의 부하도 남았다. 관측된 전후 스냅샷에서는 다른 compiler CPU 증가가 없었지만 단명 프로세스를 완전히 배제하는 kernel trace는 아니다. 다른 서비스를 중지하지 않았고 모든 정상 반복을 포함했다. 따라서 완전 유휴 머신의 정밀 지연 우위나 생산 SLO를 입증한 시험은 아니다.</p><p>파일은 UTF-8 ASCII LF CSV 200만 행, 30,460,707바이트. PostgreSQL 16의 기존 400만 행 중 id ≤ 200만을 동일 prepared keyset query로 읽었다. source는 Docker Desktop CPU 1개·768MiB, 원본은 native D 드라이브이며 모두 같은 물리 PC다. 동일 SQLite DLL, WAL, synchronous=FULL, wal_autocheckpoint=0, 배치와 커서의 단일 트랜잭션 및 SHA-256을 사용했다.</p><p>Rust 1.92.0/postgres 0.19.14, Go 1.26.4/pgx 5.7.6, .NET 10.0.13/Npgsql 10.0.0. 드라이버 내부 구현은 동일하지 않다. 매번 새 프로세스이며 ready 이전 연결·스키마 초기화는 제외하고 첫 배치·JIT·해시·로그는 포함했다. close/checkpoint·trace flush는 capture 시간 밖이며 전체 종료 시간은 metadata에 따로 남겼다.</p>
<h2>계측 없는 공통 로그 성능</h2><p>총 36회, 조건별 3회 중앙값. p99는 실행별 배치 p99의 중앙값이다. CPU는 OS user+kernel 시간이며 읽기·커밋 CPU 주기도 함께 기록했다. 인코딩·해시·로그는 전체 시간에 포함되며 두 구간 합과 전체 시간은 다르다.</p>'''
body=intro+table(['소스','행/배치','언어','전체 s','CPU s','RSS MiB','Private MiB','읽기 p99 ms','커밋 p99 ms'],rows)+f'<img alt="All uninstrumented trials" src="data:image/png;base64,{b64}">'
body+='''<p>RSS는 20ms 작업 집합 표본의 최대값이며 OS의 완전한 peak counter가 아니다. private는 표본 private committed bytes다. Go는 RSS 중앙값이 작지만 private commit은 약 53MiB로 C#의 약 28–32MiB보다 컸다. 일부 Go 실행의 RSS는 약 60MiB였다. 공유 DLL 페이지가 포함된 RSS를 실제 물리 메모리로 단순 합산하지 않는다. Rust의 이점은 이 프로토타입에서 두 지표가 모두 낮았다는 것이다.</p>
<h2>GC 정지와 읽기 커밋 지연</h2><p>기본 상세 계측 60회 외에 Go 시계 bracket 12회를 추가했다. 아래 표는 C# 조건별 5회, Go bracket 조건별 3회다. Go STW·mark assist와 C# suspend/resume·GC 시작/종료를 배치 QPC에 연결했다. Go는 두 marker의 선형 보간 가정에서 bracket 기반 최대 ±13.55µs이며 모호한 배치를 분리했다. C#은 concurrent GC를 강제로 끄지 않는 BASIC_GC flag를 사용했다. GC 사유 1·준비 7을 포함하고 debugger 6은 제외했다. 실제 suspend 사유는 모두 1이었다.</p><p>추적 정지는 C# suspend 시작→resume 완료, 런타임 정지는 GC.GetTotalPauseDuration 또는 Go pause 용량/GOMAXPROCS=2다. 서로 경계가 다르다. 합계는 실행별 중앙값, 최대 단일 정지는 모든 해당 반복의 최댓값이다. 계측이 할당과 GC 횟수를 바꾸므로 성능 순위는 공통 로그 대조로 판단한다.</p>'''+table(['소스','행/배치','언어','반복','추적 정지 합계 ms','런타임 정지 합계 ms','최대 단일 ms','읽기 중 ms','커밋 중 ms'],gr)
body+='''<p>다음 표는 해당 상세 기록의 배치를 합친 관측 분포다. 무작위 인과 실험이 아니며 겹침 시간만큼 지연이 증가했다고 해석하지 않는다. GC 정지와 native SQLite commit은 동시에 진행할 수 있어 정지를 커밋에서 그대로 빼서 순수 I/O 지연을 구하지 않는다. 해시·로그 등 다른 구간의 이벤트도 원자료에 보존했다.</p>'''+table(['소스','배치','언어','구간','확실한 겹침','모호','겹침 p50 ms','비겹침 p50 ms','최악 ms','그 최악의 GC ms'],phr)
body+='''<h2>GC CPU 비용의 측정 범위</h2><p>Go GC CPU 카운터는 런타임 추정치이며 OS CPU 시간과 직접 비교 가능한 실제 실행 시간이 아니다. pause CPU는 GOMAXPROCS × 정지 시간의 용량 값이며 실제 CPU 사용량으로 표시하지 않았다. C#은 같은 OS 스레드에서 시작·종료하고 하나의 STW 안에 든 GC 핵심 구간에 한해 QueryThreadCycleTime 차이를 기록했다. 완전히 포함된 배치 구간에만 귀속하고 경계 교차는 따로 센다. 모든 관측된 C# capture GC 쌍은 같은 스레드였지만 일반 GC 계약으로 보장하지 않는다.</p><p>C#의 GC 준비·협조·동시 background GC 전체를 완전히 분리한 CPU ms는 아니다. 짧은 GC의 GetThreadTimes 값은 이 환경에서 해상도 때문에 0이 많아 CPU 주기를 우선했다. 주기를 고정 GHz로 나누어 ms로 바꾸지 않는다. 양 언어의 GC 전체 CPU를 동일 정밀도로 완전히 분리했다고 주장하지 않는다.</p>'''+table(['소스','배치','언어','GC CPU 관련 중앙값','측정 범위'],cr)
body+='''<h2>GC 비활성 대조 40회</h2><p>파일 100만 행, 두 배치 크기별 정상/비활성 5쌍을 C#·Go로 실행하고 순서를 교대했다. C# 160MiB NoGCRegion과 EndNoGCRegion이 성공했고 Go는 GOGC=off를 사용했다. 작업 구간의 GC 정지 0을 확인했다. 같은 512MiB 제한에서 C# 256MiB 예약 시도는 확보에 실패해 기록을 보존했다. 반환만으로 내부 실패 원인을 단정하지 않는다.</p><p>변화율은 각 쌍의 비활성/정상 변화 5개의 중앙값이며 양수는 비용 증가다. 전체 프로세스 CPU에는 준비·종료를 포함한다. heap·page fault·캐시·trace 이벤트 수까지 바뀌므로 차이를 정확한 GC 단독 CPU 비용으로 간주하지 않는다.</p>'''+table(['행/배치','언어','작업 시간','작업 CPU','작업 CPU 주기','전체 프로세스 CPU','RSS MiB 정상 → 비활성'],nr)
body+='''<p>GC를 없애도 시간·CPU의 일관된 개선은 나오지 않았고 메모리는 크게 늘었다. GC 비활성을 운영 전략으로 채택하지 않는다.</p>
<h2>무결성과 강제 종료 복구</h2><p>정상 완료 159회는 integrity_check, 배치 해시, 행수, 커서 및 소스 fixture 전체 해시와의 일치를 통과했다. 의도적 종료 6회와 재개 6회는 파일·DB × 세 언어 조합이다. 20번째 배치 INSERT와 커서 UPDATE 뒤 COMMIT 전에 죽이면 19개 배치·19,000행만 남았다. 확정 커서에서 281,000행을 추가 수집해 300,000행으로 일치했다. 미확정 배치는 다시 읽었다. 원천 접속 없는 변환 worker 전체 복구나 전원 차단 시험은 아니다.</p>
<h2>사양서에 반영할 판단</h2><p>Rust는 작은 수집·원본 저장 프로세스의 후보로 유지한다. GC 부재만으로 코어 필수 언어·운영 지연 보장을 확정하지 않는다. 성능에는 드라이버·문자열·FFI·로그 구현이 포함되며 언어 자체의 기여를 따로 증명한 것이 아니다. C# 10,000행 배치의 큰 임시 문자열·byte[]는 LOH 할당과 Gen2 GC가 늘어날 수 있는 구조다. UTF-8 버퍼 재사용·chunking·ArrayPool은 후속 최적화 후보이며 개선폭은 미측정이다.</p><p>언어와 관계없이 Governor, OS 실행 경계와 원본·커서 영속 확정 계약을 유지한다. Rust 다중 DB 조인·spill·Backfill·Compaction 동시 SLA, 구형 Windows·벤더 driver, 72시간 상주·전원 차단은 이번 범위 밖이다. 과거 WAL sync 원인을 GC로 확정하지 않으며 기존 생산 배치 승인 보류와 출시 검증을 유지한다.</p>
<h2>근거</h2><p><a href="https://pkg.go.dev/runtime/metrics">Go runtime metrics</a> · <a href="https://learn.microsoft.com/en-us/dotnet/framework/unmanaged-api/profiling/cor-prf-high-monitor-enumeration">.NET BASIC_GC</a> · <a href="https://learn.microsoft.com/en-us/dotnet/framework/unmanaged-api/profiling/icorprofilercallback2-garbagecollectionstarted-method">GC callback thread contract</a> · <a href="https://learn.microsoft.com/en-us/dotnet/framework/unmanaged-api/profiling/cor-prf-suspend-reason-enumeration">Suspend reason</a> · <a href="https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-querythreadcycletime">CPU cycle definition</a> · <a href="https://learn.microsoft.com/en-us/dotnet/standard/garbage-collection/large-object-heap">LOH</a></p><p>summary.json·CSV·trial-results.json·환경·복구·idle 로그를 같은 폴더에 보존한다. 소스와 trace·stdout·metadata·aligned batches는 evidence ZIP에 보존하며 SQLite 원본과 fixture는 D:\\Eidos-Runtime-Compare-20261018에 남긴다.</p>'''
head='<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Eidos Rust Go C# 수집 원본 저장 비교</title><style>body{font:16px/1.65 "Malgun Gothic",sans-serif;color:#172330;background:#f6f8fa;margin:0}main{max-width:1180px;margin:auto;padding:36px 24px;background:white}h2{margin-top:40px}p{max-width:1000px}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:9px;border-bottom:1px solid #dce2e8;text-align:left;vertical-align:top}th{background:#eef3f7}img{width:100%}a{color:#0066a0}</style><main>'
(O/'report.html').write_text(head+body+'</main></html>',encoding='utf-8')
pr=[]
for mode in ['file','db']:
 for size in [1000,10000]:pr.append([mode,str(size)]+[f'{next(x for x in perf if x["mode"]==mode and x["batch_size"]==size and x["lang"]==l)["elapsed_ms"]/1000:.3f}s' for l in N])
page='''# Rust Go C# 수집과 원본 저장 GC 실측

기준일 2026년 10월 18일. Rust에도 파일·PostgreSQL 수집과 동일 SQLite FULL WAL 원본·커서 트랜잭션을 구현했다. 낮은 메모리 사용량은 확인됐지만 GC 부재가 처리 시간·CPU의 일관된 우위로 이어지지 않았다. 코어 언어 선정은 보류한다.

## 동일 조건의 성능 비교

200만 행·배치 1,000 및 10,000행, 동일 DLL·원본 해시·커서 원자성을 사용했다. 모든 child는 ready gate 전에 affinity 16·17과 Job private commit 512MiB 상한을 적용했다. 원천은 같은 PC Docker PostgreSQL 16의 CPU 1개·768MiB, 원본은 native D다. 파일은 UTF-8 LF CSV 약 30.46MB다. Rust 1.92.0/postgres 0.19.14, Go 1.26.4/pgx 5.7.6, .NET 10.0.13/Npgsql 10.0.0이며 드라이버 내부 구현은 다르다. 매회 새 프로세스의 ready 이후 첫 배치·JIT·해시·로그를 포함했다. 종료 checkpoint·trace flush까지의 시간은 따로 보존했다.

다음은 상세 계측을 끄고 공통 배치 로그로 맞춘 조건별 3회, 총 36회의 처리 시간 중앙값이다.

'''+md(['소스','행/배치','Rust','Go','C#'],pr)+'''

네 조건의 peak RSS 중앙값은 Rust 8.63–10.18MiB, Go 17.56–20.56MiB, C# 52.71–62.97MiB였다. private commit 중앙값은 Rust 3.60–4.70MiB, Go 52.64–53.64MiB, C# 27.91–31.51MiB였다. RSS는 20ms 표본 최대이며 일부 Go 실행에서 약 60MiB도 관측됐다. 공유 DLL 페이지가 포함된 RSS를 실제 물리 메모리로 단순 합산하지 않는다.

비교 전후 30초 전체 CPU 평균은 각각 22.15%·20.98%였고 Explorer·dllhost·Docker 부하가 남았다. 관측된 전후 스냅샷에서는 다른 compiler CPU 증가가 없었으나 단명 프로세스·OS 간섭을 완전히 배제하는 시험은 아니다. affinity는 전용 코어 예약이 아니며 모든 정상 반복을 포함했다. 완전 유휴 머신의 정밀 지연 우위나 생산 SLO를 입증한 결과로 승격하지 않는다.

## GC 정지와 배치 지연

기본 상세 계측 60회와 Go 시계 bracket 보완 12회를 실행했다. Go STW·mark assist와 C# suspend/resume·GC 시작/종료를 배치 QPC에 연결했다. Go는 선형 보간 가정에서 bracket 기반 최대 ±13.55µs였으며 경계가 모호한 배치를 분리했다. C#은 concurrent GC를 강제로 끄지 않는 BASIC_GC flag를 사용했다. 계측이 할당·GC 횟수에 영향을 주므로 성능 순위는 계측 없는 대조로 판단한다.

'''+md(['소스','행/배치','Go 정지 합계 중앙값','C# 정지 합계 중앙값'],[[mode,str(size)]+[f'{next(x for x in gc if x["mode"]==mode and x["batch_size"]==size and x["lang"]==l)["pause_ms"]:.3f}ms' for l in ['go','cs']] for mode in ['file','db'] for size in [1000,10000]])+'''

최대 단일 정지는 이 상세 기록에서 Go 0.822ms, C# 8.169ms였다. 읽기·커밋·기타 구간의 GC 겹침, 비겹침과 모호한 경계를 원자료에 보존했다. GC와 native commit이 동시에 진행할 수 있어 정지를 커밋에서 그대로 빼서 순수 I/O 지연을 구하지 않는다.

Go 마킹 CPU는 런타임 추정치이며 OS CPU 시간과 직접 비교할 수 없다. pause CPU는 GOMAXPROCS × 정지 시간의 용량 값이다. C#은 동일 스레드·하나의 STW 안에서 관측한 GC 핵심 구간의 실제 CPU 주기를 기록하고 배치 구간에 완전히 포함된 것만 귀속했다. GC 준비·협조·동시 background GC 전체를 완전히 분리한 GC CPU ms는 아니다. 주기를 고정 GHz로 환산하지 않는다. 실제 프로세스 CPU 시간과 읽기·커밋 CPU 주기는 세 언어에 공통 기록했다. [Go 지표 정의](https://pkg.go.dev/runtime/metrics)와 [Windows CPU 주기 정의](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-querythreadcycletime)를 따른다.

## GC 비활성 대조와 복구

파일 100만 행의 두 배치 크기에서 정상/비활성을 언어별 5쌍, 총 40회 비교했다. C# 160MiB NoGCRegion과 Go GOGC off는 작업 중 GC 정지 0을 확인했지만 처리 시간·CPU의 일관된 개선은 없었고 메모리가 증가했다. C# 256MiB 예약 실패도 진단으로 보존했다. 이 대조는 heap·page fault·캐시·관측 비용도 바꾸므로 정확한 GC 단독 CPU 비용이나 생산 설정 근거로 사용하지 않는다.

정상 완료 159회 모두 source fixture 해시·배치 해시·행수·커서·SQLite integrity 검사를 통과했다. 의도적 강제 종료 6회와 재개 6회의 파일·DB 및 세 언어 조합에서 COMMIT 직전 20번째 배치가 롤백되고 19,000행 확정 커서부터 281,000행을 추가 수집해 300,000행으로 완료했다. 미확정 배치는 다시 읽었다. 원천 접속 없는 변환 worker 전체 복구나 전원 차단 시험은 아니다.

## 언어와 운영 판단

Rust는 작게 유지할 수집·원본 저장 프로세스의 후보로 유지하되 GC 부재만으로 코어 필수 언어로 확정하지 않는다. 성능에는 각 드라이버·문자열·FFI·로그 구현이 포함되며 언어 자체의 기여를 따로 증명한 것이 아니다. 언어와 관계없이 Governor·OS 실행 경계·원본과 커서의 영속 확정 계약을 유지한다. UTF-8 버퍼 재사용·chunking은 최적화 후보이며 개선폭은 미측정이다.

Rust의 다중 DB 조인·spill·Backfill·Compaction 동시 SLA, 구형 Windows·벤더 driver, 72시간 상주·전원 차단은 이번 범위 밖이다. 과거 WAL sync 원인을 GC로 확정하지 않으며 기존 생산 배치 승인 보류와 출시 검증 조건을 유지한다.
'''
(O/'page-append.txt').write_text(page,encoding='utf-8')
readme='''Eidos runtime comparison 2026-10-18
Read report.html first. summary.json and CSVs contain aggregates; trial-results.json retains every analysed run.
Original code root: <legacy-temp>\\eidos-runtime-compare-20261018
Raw SQLite stores and immutable fixtures: D:\\Eidos-Runtime-Compare-20261018
The harness uses this host's absolute SDK/executable paths; adjust R/D and executable paths before relocating.
Primary source: rust/src/main.rs, go/main.go, cs/Program.cs.
go-control/cs-control only normalize uninstrumented batch telemetry. go-clock adds QPC brackets outside capture. cs-nogc uses a successful 160MiB optional NoGCRegion instead of 256MiB; both paired arms use this binary.
Build release: cargo build --release --locked; go build; dotnet publish -c Release -r win-x64 --self-contained true. Copy the same sqlite3.dll beside every executable. Versions and hashes are in environment.json.
PostgreSQL16: localhost58080, db eidosbench, postgres, local test password eidos-bench-only. source_records(id bigint primary key,station_id integer,raw_value integer), generated id1..4000000, station=id%97, raw=id%10000; query limits id<=2000000. CPU1,768MiB. Existing volume reused in own new container when Windows reserved port55440. Only eidos-runtime-source-20261018 was stopped afterwards; other service containers were not stopped.
bench.py suite/db/off/nogc, recovery.py, clock-runs.py were executed in stages. Run labels are create-only. Use fresh output/store roots for reruns. analyse.py derives phase alignment from raw traces. report.py regenerates the report.
Profiler is experimental x64 raw COM ABI implemented in Rust. BASIC_GC high16, SUSPENDS low65536. Buffered native events flush only at shutdown. Never infer CPU from GC wall time or convert cycles using GHz. Go runtime CPU metrics are estimates. Old unbracketed Go traces remain evidence but the clock variant supplies precise phase claims.
6 fault runs have done=null and intentionally truncated traces; their store invariants were checked on resume. This is cursor-based collection recovery, not a source-offline transform worker test. SQLite stores are retained locally, not zipped.
Shared OS/Docker background load remained. No physical host separation, production SLO, legacy-driver qualification, Rust spill or power-cut claim is made.
'''
(O/'README.txt').write_text(readme,encoding='utf-8')
for name in ['results.json','environment.json','recovery-results.json','idle-baseline-before.json','idle-baseline-after.json']:
 if (R/name).exists():shutil.copy2(R/name,O/('trial-results.json' if name=='results.json' else name))
print(json.dumps({'audit':audit,'controls':controls},indent=2))

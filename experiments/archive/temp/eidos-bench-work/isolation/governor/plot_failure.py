import pathlib,json,sys,math
import matplotlib;matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
run=pathlib.Path(sys.argv[1]);m=json.loads((run/'measurements-reconciled.json').read_text());r=next(x for x in m['runs'] if x['label']=='governed-2');off=m['clock']['offset'];start=r['start'];end=r['end'];duration=end-start
font=FontProperties(fname='C:/Windows/Fonts/malgun.ttf')
plt.rcParams['font.family']=font.get_name();plt.rcParams['axes.unicode_minus']=False
timeline=json.loads((run/'failure-timeline.json').read_text());bins=next(x['bins'] for x in timeline if x['label']=='governed-2')
broker=[json.loads(x) for x in (run/'broker.jsonl').open()];trans=sorted([x for x in broker if x.get('type')=='transition'],key=lambda x:x['utc'])
paused=[]
for i,t in enumerate(trans):
 lo=max(start+off,t['utc']);hi=min(end+off,trans[i+1]['utc'] if i+1<len(trans) else end+off)
 if lo<hi and t['mode']=='PAUSED':paused.append((lo-start-off,hi-start-off))
queries=[]
for line in (run/'server-sql-audit.jsonl').open(encoding='utf-8-sig'):
 try:v=json.loads(line)
 except ValueError:continue
 if v.get('type')=='server_query_start':queries.append(v['query_start_utc']-off-start)
commits=[]
for f in pathlib.Path(r['path']).glob('capture*/events.log'):
 for line in f.open():
  x=json.loads(line)
  if x.get('type')=='probe_batch':commits.append(x['completed_us']/1e6-off-start)
def count(a):return [sum(i<=t<i+1 for t in a) for i in range(math.ceil(duration))]
def pct(a):return sorted(a)[int((len(a)-1)*.99)] if a else float('nan')
ticks={}
for cohort,file in [('Linux','linux-ops.jsonl'),('Windows 프로브','windows-probe.jsonl')]:
 vals=[]
 for line in (run/file).open():
  if '"type": "heartbeat_tick"' not in line:continue
  x=json.loads(line);delta=off if cohort=='Linux' else 0
  vals.extend((s[0]-delta-start,s[1]) for s in x['samples'] if start+delta<=s[0]<end+delta)
 ticks[cohort]=[pct([v for t,v in vals if i<=t<i+1]) for i in range(math.ceil(duration))]
a=[json.loads(x) for x in (run/'independent-host.jsonl').open()];vals=[(p[0]-start,p[1]) for x in a for p in x['ticks'] if start<=p[0]<end]
ticks['별도 Windows 프로세스']=[pct([v for t,v in vals if i<=t<i+1]) for i in range(math.ceil(duration))]
act=[json.loads(x) for x in (pathlib.Path(r['path'])/'compute/actuator.jsonl').open()];cpu=[];last={}
for x in act:
 if x.get('type')!='process_metrics':continue
 delta=0
 for g in x['groups']:
  p=last.get(g['kind'])
  if p:delta+=max(0,g['cpu_s']-p[1])/max(.01,x['utc']-p[0])
  last[g['kind']]=(x['utc'],g['cpu_s'])
 cpu.append((x['utc']-off-start,delta))
fig,axes=plt.subplots(4,1,figsize=(12,9),sharex=True,gridspec_kw={'height_ratios':[2.1,1.2,1.2,1.4]})
for ax in axes:
 for lo,hi in paused:ax.axvspan(lo,hi,color='#e1e6ed',alpha=.65,zorder=0)
 ax.axvspan(59,65,color='#ffe0a3',alpha=.65,zorder=0);ax.grid(alpha=.18);ax.set_xlim(0,duration)
t=[x['second']+.5 for x in bins]
axes[0].plot(t,[x['linux_p99'] for x in bins],color='#2463a7',label='Linux 운영 요청')
axes[0].plot(t,[x['windows_p99'] for x in bins],color='#c15b15',label='Windows 운영 요청')
for c,color in [('linux','#2463a7'),('windows','#c15b15')]:
 lim=[v['hard'] for k,v in m['limits'].items() if k.startswith(c)];axes[0].axhspan(min(lim),max(lim),color=color,alpha=.2);axes[0].axhline(max(lim),color=color,ls='--',lw=.8)
axes[0].set_ylabel('1초 구간 p99 (ms)');axes[0].legend(loc='upper center',ncol=2,frameon=False);axes[0].set_ylim(0,150)
x=list(range(math.ceil(duration)));axes[1].bar(x,count(queries),width=.85,color='#278464',label='서버에서 관측한 수집 SQL')
axes[1].plot([i+.5 for i in x],count(commits),color='#8e4ba5',label='원본 배치 커밋 완료',lw=1);axes[1].set_ylabel('초당 횟수');axes[1].legend(loc='upper center',ncol=2,frameon=False)
axes[2].plot([v[0] for v in cpu],[v[1] for v in cpu],color='#30445c',label='연산 프로세스 CPU 증가 관측값')
done=r['worker']['ended_utc']-off-start
for ax in axes:ax.axvline(done,color='#2b8061',ls=':',lw=1)
axes[2].set_ylabel('CPU 초 / 관측 초');axes[2].legend(loc='upper left',frameon=False)
for name,color in [('Linux','#2463a7'),('Windows 프로브','#c15b15'),('별도 Windows 프로세스','#7254a5')]:axes[3].plot([i+.5 for i in x],ticks[name],label=name,color=color,lw=1)
axes[3].set_ylabel('독립 타이머 p99 (ms)');axes[3].set_xlabel('실행 시작 후 초');axes[3].legend(loc='upper center',ncol=3,frameon=False)
fig.suptitle('Governor가 중단한 뒤에도 남은 운영 지연',fontsize=17,x=.06,ha='left')
fig.text(.06,.925,'회색: PAUSED  |  점선: 연산 종료 55.8초  |  노랑: 59–65초 수집 SQL·배치 커밋 0회',fontsize=10)
fig.text(.06,.018,'1초 p99는 시간대 설명용이며 합격 판정은 전체 실행 구간으로 계산했다. CPU 관측값은 종료된 자식의 누적 시간을 완전히 포함하지 않는다.',fontsize=8)
fig.subplots_adjust(top=.89,bottom=.08,hspace=.25,left=.09,right=.98)
fig.savefig(run/'governor-failure-timeline.png',dpi=170);plt.close(fig)
print(str(run/'governor-failure-timeline.png'))


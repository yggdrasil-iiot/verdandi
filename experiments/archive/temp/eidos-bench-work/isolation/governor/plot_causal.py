from pathlib import Path
import json,collections,math
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
g=Path(__file__).parent
font_manager.fontManager.addfont(r'C:\Windows\Fonts\malgun.ttf')
plt.rcParams.update({'font.family':'Malgun Gothic','axes.unicode_minus':False,'font.size':11})
def series(rid,label):
 root=g/'runs'/rid;m=json.loads((root/'measurements.json').read_text());r=next(x for x in m['runs'] if x['label']==label);bins=collections.defaultdict(lambda:collections.defaultdict(list))
 for name,cohort,typ,li in [('linux-ops.jsonl','linux','samples',3),('windows-probe.jsonl','windows','host_samples',2)]:
  for line in (root/name).open():
   v=json.loads(line)
   if v.get('type')!=typ:continue
   for x in v['samples']:
    t=x[0]-(r['clock_offset'] if cohort=='linux' else 0)-r['start']
    if 0<=t<90:bins[int(t)][cohort].append(x[li])
 def pct(x):return sorted(x)[int((len(x)-1)*.99)] if x else float('nan')
 data={c:[pct(bins[s][c]) for s in range(90)] for c in ['linux','windows']}
 # Pooled two-source per-second p99 is diagnostic, acceptance stays per source.
 ticks=collections.defaultdict(list)
 p=root/'independent-host.jsonl'
 if p.exists():
  for line in p.open():
   try:v=json.loads(line)
   except Exception:continue
   for t,ms in v.get('ticks',[]):
    s=int(t-r['start'])
    if 0<=s<90:ticks[s].append(ms)
 return r,data,[pct(ticks[s]) for s in range(90)]
fig,axes=plt.subplots(2,2,figsize=(15,10),dpi=140)
blue='#2b579a';orange='#d17622';gray='#ccd3df'
r,d,t=series('20261017-112444','full_vacuum-1');ax=axes[0,0]
ax.plot(range(90),d['windows'],color=orange,label='Windows 요청 p99')
ax.plot(range(90),d['linux'],color=blue,label='Linux 요청 p99')
ax.axvline(34.2,color='#ad3246',ls='--',label='VACUUM 약 34.2초')
ax.axvline(47.7,color='#6d7788',ls=':',label='계산 종료 47.7초')
ax.axvspan(0,19,color='#ffe1d2',alpha=.45)
ax.set(title='유지관리 시작 전부터 실패',xlabel='시작 후 초',ylabel='진단용 초별 p99 (ms)',ylim=(0,max(max(d['windows']),max(d['linux']))*1.08));ax.legend(fontsize=9)
r,d,t=series('20261017-114627','compute_native_compute-0');ax=axes[0,1]
ax.plot(range(90),d['windows'],color=blue,label='Windows 요청 p99')
ax.plot(range(90),t,color=orange,label='독립 타이머 p99 (수집 범위만)')
ax.axvline(9.05,color='#6d7788',ls=':',label='계산 종료 9.1초')
ax.axvspan(55,65,color='#fff0ca',alpha=.7)
ax.set(title='수집·유지관리 없이 종료 뒤에도 지연',xlabel='시작 후 초',ylabel='진단용 초별 p99 (ms)',ylim=(0,max(max(d['windows']),max(d['linux']))*1.08));ax.legend(fontsize=9)
j=json.loads((g/'causal-final-audit.json').read_text());old=[next(x for x in j['paired'] if x['label']=='old-'+str(i)) for i in range(3)];new=[next(x for x in j['paired'] if x['label']=='revised-'+str(i)) for i in range(3)]
x=[0,1,2];ax=axes[1,0]
ax.bar([v-.18 for v in x],[r['windows93_p99'] for r in old],width=.36,color=blue,label='기존 Governor')
ax.bar([v+.18 for v in x],[r['windows93_p99'] for r in new],width=.36,color=orange,label='수정 Governor')
ax.axhline(25.6361,color='#ad3246',ls='--',label='Windows 개별 한도 25.64~26.80ms')
ax.set(title='같은 첫 93초: 두 구성 모두 3/3 통과',ylabel='두 원천 중 큰 Windows p99 (ms)',ylim=(0,30));ax.set_xticks(x,['반복 1','반복 2','반복 3']);ax.legend(fontsize=9)
ax=axes[1,1]
a=[sum(r['rows'])/2/1000 for r in old];b=[sum(r['rows'])/2/1000 for r in new]
ba=ax.bar([v-.18 for v in x],a,width=.36,color=blue,label='기존 Governor');bb=ax.bar([v+.18 for v in x],b,width=.36,color=orange,label='수정 Governor')
ax.bar_label(ba,fmt='%.1f',fontsize=9);ax.bar_label(bb,fmt='%.1f',fontsize=9)
ax.set(title='보호 제어 비용: 수집량 약 23~40% 감소',ylabel='원천당 평균 수집량 (천 행 / 90초)',ylim=(0,52));ax.set_xticks(x,['반복 1','반복 2','반복 3']);ax.legend(fontsize=9)
for ax in axes.flat:ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
fig.suptitle('Eidos 원인 분리와 Governor 재검증',fontsize=19,fontweight='bold',y=.99)
fig.text(.5,.012,'위: 초별 곡선은 원인 진단용 · 아래: 원천별 동결 기준으로 판정 · native 실패의 WAL 시계열은 결측',ha='center',fontsize=10,color='#586174')
fig.tight_layout(rect=(0,.035,1,.96))
fig.savefig(g/'causal-governor-validation.png')
print(str(g/'causal-governor-validation.png'))



from pathlib import Path
import json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
D=Path(r'D:\Eidos-Admission-20261019');rs=json.loads((D/'cause'/'results.json').read_text());fig,axes=plt.subplots(2,1,figsize=(11,6.8),sharex=True,sharey=True)
for ax,mode in zip(axes,['copy','ref']):
 r=next(x for x in rs if x['policy']=='natural' and x['mode']==mode);p=Path(r['path']);es=[json.loads(x) for x in (p/'events.jsonl').read_text().splitlines()];eng={e['engine_pid']:e['name'] for e in es if e['type']=='engine_started'};workers={e['worker_pid']:e['name'] for e in es if e['type']=='task_started'};ss=json.loads((p/'resources.json').read_text());data=[[],[],[],[],[]]
 for row in ss:
  vals=[0]*5
  for proc in row['processes']:
   pid=proc['pid'];task=eng.get(pid);i=(4 if task=='M' else (2 if task in ['AB','BC'] else 3)) if task else (1 if pid in workers else 0);vals[i]+=proc['private_mib']
  for i in range(5):data[i].append(vals[i])
 ax.stackplot([x['t'] for x in ss],*data,labels=['Go manager','Go workers','AB / BC engines','A1 / A2 engines','M engine'],colors=['#344d74','#80a8cf','#ed9b46','#7cc7ad','#b095cc'],step='post');ax.set_title('Payload copy + local spool' if mode=='copy' else 'Immutable file references',loc='left');ax.set_ylabel('Private commit (MiB)');ax.grid(axis='y',alpha=.2);ax.set_ylim(0,370);ax.set_xlim(0,18)
axes[-1].set_xlabel('Seconds since launch');axes[0].legend(loc='upper right',ncol=3,fontsize=8);fig.suptitle('Peak memory depends on overlapping worker and engine lifetimes',fontsize=13);fig.tight_layout();fig.savefig(D/'memory-overlap.png',dpi=160);plt.close(fig);print('memory overlap plot saved')

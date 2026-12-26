from pathlib import Path
import py_compile
g=Path(__file__).parent
s=(g/'causal_bench.py').read_text(encoding='utf-8-sig')
old="""src=src.replace("'capture','D',True","'capture','D',True")"""
new="""src=src.replace("f'type=bind,source={d},target=/out','--mount',f'type=bind,source={CODE}", "(f'type=volume,source=eidos-causal-compute-'+STAMP+'-'+label+',target=/out' if storage=='native_compute' else f'type=bind,source={d},target=/out'),'--mount',f'type=bind,source={CODE}")
src=src.replace("time.sleep(.5);after=snapshot()", "if compute and storage=='native_compute':\\n  (base/'compute/job').mkdir(exist_ok=True)\\n  for ff in ['worker-result.json','job/result.json','job/join-profile.json','job/sort-profile.json','join.log','compact1.log','compact2.log']:\\n   subprocess.run(['docker','cp',names[-1]+':/out/'+ff,str(base/'compute'/ff)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\\n time.sleep(.5);after=snapshot()")
src=src.replace("actual=hashlib.file_digest(open(base/'compute/job/output.csv','rb'),'sha256').hexdigest()", "actual=(call(['docker','exec',names[-1],'sha256sum','/out/job/output.csv']).split()[0] if storage=='native_compute' else hashlib.file_digest(open(base/'compute/job/output.csv','rb'),'sha256').hexdigest())")
src=src.replace("if compute:cleanup(base/'compute')","pass # retain measured scratch; defer deletion")
"""
assert old in s;s=s.replace(old,new)
a=s.index(" cases=[('idle_quiet'");z=s.index("\nfinally:",a)
s=s[:a]+""" configure('quiet')
 for rep in range(2):
  for storage in (['C','native_compute'] if rep==0 else ['native_compute','C']):
   r=phase('compute_'+storage+'-'+str(rep),None,storage,True,False,90,limits)
   r['maintenance']='quiet';r['capture_seconds']=0
   if r.get('worker'):
    done=r['worker']['ended_utc']-OFFSET
    r['tail']=stats(max(done,r['start']+45),r['end']);r['tail_gate']=gate(r['tail'],limits)
   (RUN/'measurements.json').write_text(json.dumps(results,indent=2))
""" +s[z:]
(g/'path_bench.py').write_text(s);py_compile.compile(str(g/'path_bench.py'),doraise=True)
# Apply same native scratch support to paired validation; common native placement on both arms.
pair=(g/'paired_bench.py').read_text()
insert=new
anchor="src=src.replace(\"str(seconds),'100','200'\""
idx=pair.index(anchor);pair=pair[:idx]+insert+pair[idx:]
pair=pair.replace("r=phase(profile+'-'+str(rep),'capture','D',True,True,123,limits)","r=phase(profile+'-'+str(rep),'capture','native_compute',True,True,123,limits)")
(g/'paired_bench.py').write_text(pair);py_compile.compile(str(g/'paired_bench.py'),doraise=True)
print('path controls and native paired harness syntax OK')


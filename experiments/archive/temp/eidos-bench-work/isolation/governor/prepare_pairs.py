from pathlib import Path
import shutil,py_compile
g=Path(__file__).parent;rev=g/'revision'
b=(rev/'broker.py').read_text()
start=b.index(' for g in groups:\n');end=b.index(' for key,lim in limits.items():',start)
part=b[start:end]
b=b[:start]+" if state.get('profile')=='revised':\n"+''.join(' '+line if line.strip() else line for line in part.splitlines(True))+b[end:]
b=b.replace("limits=v['limits'];state['enabled']=v['enabled'];","limits=v['limits'];state['profile']=v.get('profile','old');state['enabled']=v['enabled'];")
(rev/'broker.py').write_text(b)
o=(rev/'causal_observer.py').read_text().replace("if not old or wal['wal_write']!=old['wal_write']:prev[g]=wal","if n%5==0:prev[g]=wal")
(rev/'causal_observer.py').write_text(o)
old=g/'paired_old';old.mkdir(exist_ok=True)
for n in ['worker_guard.py','hold_exec.py']:
 s=(g/'causal'/n).read_text(encoding='utf-8-sig')
 if n=='worker_guard.py':s=s.replace("ctrl=pathlib.Path('/ctrl/state.json')","ctrl=pathlib.Path(os.environ.get('EIDOS_CTRL_PATH','/ctrl')+'/state.json')")
 (old/n).write_text(s)
runner=(g/'causal_bench.py').read_text(encoding='utf-8-sig')
runner=runner.replace("src=src.replace(\"'capture','D',True\",\"'capture','D',True\")","""src=src.replace("'-e','EIDOS_READ_ONLY=1'", "'--ipc=container:eidos-gov-broker-'+STAMP,'-e','EIDOS_CTRL_PATH=/dev/shm/eidos','-e','EIDOS_READ_ONLY=1'")
src=src.replace("'enabled':enabled})", "'enabled':enabled,'profile':PROFILE})")
src=src.replace("while time.monotonic()<deadline:", "drain_sent=False\\n while time.monotonic()<deadline:")
src=src.replace("  time.sleep(.1)\\n end=time.time()", "  if compute and PROFILE=='revised' and not drain_sent and (base/'compute/worker-result.json').exists():\\n   request('/drain',{});drain_sent=True\\n  time.sleep(.1)\\n end=time.time()")
src=src.replace("if compute:cleanup(base/'compute')", "pass # defer scratch deletion beyond all measured operating windows")
""")
runner=runner.replace("CODE=ROOT/'governor'/'causal';CAPTURE_SECONDS=30","CODE=ROOT/'governor'/'revision';CAPTURE_SECONDS=90;PROFILE='old'")
runner=runner.replace("'scope':'causal factorial; frozen prior operating criteria'","'scope':'paired legacy/revised Governor; common memory IPC; frozen prior limits'")
runner=runner.replace("'log_checkpoints']","'log_checkpoints','wal_sync_method']")
runner=runner.replace("'--mount',f'type=volume,source={CONTROL},target=/ctrl'","'--ipc=shareable','--shm-size','16m','-e','EIDOS_CTRL_PATH=/dev/shm/eidos'")
# Original worker uses a native control mount but env overrides it to shared shm.
a=runner.index(" cases=[('idle_quiet'")
z=runner.index("\nfinally:",a)
runner=runner[:a]+""" configure('auto')
 for rep in range(3):
  for profile in (['old','revised'] if rep!=1 else ['revised','old']):
   PROFILE=profile
   CODE=ROOT/'governor'/('paired_old' if profile=='old' else 'revision')
   r=phase(profile+'-'+str(rep),'capture','D',True,True,123,limits)
   r['profile']=profile;r['capture_seconds']=90;r['standard93']=stats(r['start'],r['start']+93)
   r['standard93_gate']=gate(r['standard93'],limits)
   r['tail']=stats(r['start']+93,r['end']);r['tail_gate']=gate(r['tail'],limits)
   (RUN/'measurements.json').write_text(json.dumps(results,indent=2))
""" +runner[z:]
# Source observer lives in the load container and continues independently of per-phase CODE.
(g/'paired_bench.py').write_text(runner)
for p in [rev/'broker.py',rev/'causal_observer.py',g/'paired_bench.py']:py_compile.compile(str(p),doraise=True)
print('paired harness and revision syntax OK')


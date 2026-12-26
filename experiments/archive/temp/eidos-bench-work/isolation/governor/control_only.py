import pathlib,json,sys,time,subprocess
# Reuse exactly the same request, source audit, quantile and operational gate code.
prefix=pathlib.Path(__file__).with_name('bench.py').read_text().split("results={'run':RID")[0]
exec(compile(prefix,'bench_prefix','exec'))
old=json.loads((CODE/'runs/20261017-101701/measurements.json').read_text())
OFFSET=old['clock']['offset'];limits=old['limits']
results={'run':RID,'scope':'No collectors or compute; persistent VHD vs tmpfs control state','baseline_reference_run':old['run'],'limits':limits,'clock':old['clock'],'runs':[]}
ops=host=broker=metrics=wal=None
brokername='eidos-gov-broker-'+STAMP
def startbroker(fs):
 global broker
 argv=['docker','run','--name',brokername,'--network',NET,'--network-alias','control','--cpuset-cpus','8','--cpus','.5','--memory','192m','--memory-swap','192m','-p','127.0.0.1:55449:8090','--mount',f'type=bind,source={CODE},target=/code,readonly','-e','EIDOS_RUN_ID='+RID]
 if fs=='tmpfs':argv+=['--tmpfs','/ctrl:rw,size=16m']
 else:call(['docker','volume','create',CONTROL]);argv+=['--mount',f'type=volume,source={CONTROL},target=/ctrl']
 broker=Stream(argv+[IMAGE,'/usr/bin/python3','/code/broker.py'],RUN/('broker-'+fs+'.jsonl'))
 for _ in range(100):
  try:request('/state');return
  except OSError:time.sleep(.1)
 raise RuntimeError('broker startup')
try:
 startbroker('native')
 ops=Stream(['docker','run','--name','eidos-gov-load-'+STAMP,'--network',NET,'--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={CODE},target=/code,readonly',IMAGE,'/usr/bin/python3','/code/ops.py'],RUN/'linux-ops.jsonl')
 host=Stream([sys.executable,str(CODE/'host_probe.py')],RUN/'windows-probe.jsonl')
 metrics=Stream(['pwsh','-NoProfile','-File',str(ROOT/'host_metrics.ps1')],RUN/'host-metrics.jsonl')
 wal=Stream([sys.executable,str(ROOT/'wal_sampler.py'),str(RUN)],RUN/'wal-sampler-stdout.jsonl')
 time.sleep(30);print(json.dumps({'stage':'control_only','root':str(RUN)}),flush=True)
 r=phase('control_native_only',None,'D',False,True,60,limits);r['control_storage']='native_volume_C'
 subprocess.run(['docker','stop',brokername],stdout=subprocess.DEVNULL);broker.p.wait(timeout=20);broker.close();subprocess.run(['docker','rm',brokername],stdout=subprocess.DEVNULL);broker=None
 startbroker('tmpfs');time.sleep(15)
 r=phase('control_tmpfs_only',None,'D',False,True,60,limits);r['control_storage']='tmpfs'
finally:
 for s in [host,metrics,wal]:
  if s:s.p.kill();s.p.wait(timeout=20);s.close()
 for name,s in [('eidos-gov-load-'+STAMP,ops),(brokername,broker)]:
  if s:
   subprocess.run(['docker','stop',name],stdout=subprocess.DEVNULL);s.p.wait(timeout=20);s.close()
 (RUN/'measurements.json').write_text(json.dumps(results,indent=2));print(str(RUN),flush=True)


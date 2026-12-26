import pathlib,zipfile,shutil,json
root=pathlib.Path(__file__).parent;run=pathlib.Path(r'<legacy-temp>\eidos-bench-work\large\runs\20261017-083610');pack=root/'deliverable'
for sub in ['large/cs','large/go','evidence']:(pack/sub).mkdir(parents=True,exist_ok=True)
for f in ['Program.cs','eidos.csproj']:shutil.copy2(root/'cs'/f,pack/'large/cs'/f)
for f in ['main.go','go.mod','go.sum']:shutil.copy2(root/'go'/f,pack/'large/go'/f)
for f in ['harness.py','large_harness.py','fault_tests.py','reconcile.py','sqlite3.dll']:shutil.copy2(root/f,pack/'large'/f)
for f in ['REPORT.txt','README.txt']:shutil.copy2(root/f,pack/f)
shutil.copy2(root/'toolchain-final.txt',pack/'toolchain.txt')
for f in run.rglob('*'):
 if f.is_file() and f.suffix in ['.json','.sql']:
  dest=pack/'evidence'/f.relative_to(run);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(f,dest)
meta={'file_count':sum(1 for f in pack.rglob('*') if f.is_file()),'excluded':['raw SQLite','DuckDB intermediate','source CSV','output CSV','SDK','built binaries'],'source_run':str(run)}
(pack/'package-manifest.json').write_text(json.dumps(meta,indent=2))
with zipfile.ZipFile(root/'eidos-multidb-spill-source-results.zip','w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for f in pack.rglob('*'):
  if f.is_file():z.write(f,f.relative_to(pack))
with zipfile.ZipFile(root/'eidos-multidb-spill-source-results.zip') as z:assert z.testzip() is None
print(json.dumps({'zip_bytes':(root/'eidos-multidb-spill-source-results.zip').stat().st_size,'files':meta['file_count']}))


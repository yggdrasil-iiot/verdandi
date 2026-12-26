import pathlib,sys,zipfile,json,hashlib
root=pathlib.Path(__file__).parent;run=pathlib.Path(sys.argv[1]);out=root/'deliverables';out.mkdir(exist_ok=True);packages=[]
def package(name,items):
 p=out/name
 with zipfile.ZipFile(p,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=8) as z:
  for source,arc in items:
   if isinstance(source,bytes):z.writestr(arc,source)
   else:z.write(source,arc)
 assert p.stat().st_size<10*1024**2,(p,p.stat().st_size)
 packages.append({'file':str(p),'bytes':p.stat().st_size,'sha256':hashlib.file_digest(p.open('rb'),'sha256').hexdigest()})
source=[]
for pattern in ['*.py','*.txt','*.sql','*.yaml','Dockerfile','cs/Program.cs','cs/eidos.csproj']:
 for f in root.glob(pattern):source.append((f,'source/'+str(f.relative_to(root)).replace('\\','/')))
for f in run.rglob('*'):
 if f.is_file() and f.suffix in ['.json','.log','.txt'] and f.name not in ['container.log']:
  source.append((f,'evidence/'+str(f.relative_to(run)).replace('\\','/')))
other=pathlib.Path('D:/Eidos-Isolation-Bench-20261017/runs')/run.name
for f in other.rglob('*'):
 if f.is_file() and f.suffix in ['.json','.log']:source.append((f,'evidence/D/'+str(f.relative_to(other)).replace('\\','/')))
h=pathlib.Path('D:/Eidos-Isolation-Bench-20261017/handoff')/run.name
for f in h.rglob('*'):
 if f.is_file() and f.suffix in ['.json','.log']:source.append((f,'recovery/'+str(f.relative_to(h)).replace('\\','/')))
package('eidos-isolation-source-results.zip',source)
linux=run/'linux-ops.jsonl';chunks=[];buf=bytearray()
with linux.open('rb') as f:
 for line in f:
  if len(buf)+len(line)>24*1024**2:
   chunks.append(bytes(buf));buf.clear()
  buf.extend(line)
 if buf:chunks.append(bytes(buf))
for i,b in enumerate(chunks,1):package(f'eidos-isolation-linux-traces-{i}.zip',[(b,f'linux-ops.jsonl.part{i:03d}')])
package('eidos-isolation-other-traces.zip',[(f,f.name) for f in run.glob('*.jsonl') if f.name!='linux-ops.jsonl'])
(out/'packages.json').write_text(json.dumps(packages,indent=2))
print(json.dumps(packages,indent=2))


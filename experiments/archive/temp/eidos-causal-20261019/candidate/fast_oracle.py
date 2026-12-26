import json,hashlib,sqlite3
from pathlib import Path
N=600000
TRUSTED=json.loads(Path(r'D:\Eidos-Causal-20261019\trusted-output-oracle.json').read_text())
SCALE={'A':(1,0),'B':(1,1),'C':(1,2),'AB':(2,1),'BC':(3,4),'A1':(7,0),'M':(9,7)}
def validate(path):
 objs=json.loads((path/'outputs.json').read_text());ans={}
 for name,obj in objs.items():
  if obj['SHA'] in TRUSTED.get(name,{}):
   with open(obj['Path'],'rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
   assert h==obj['SHA'];ans[name]={**TRUSTED[name][h],'verification':'byte-identical to previously independently row-verified artifact'};continue
  seen=bytearray(N+1);n=total=0;h=hashlib.sha256()
  with open(obj['Path'],'rb') as f:
   for line in f:
    h.update(line);a,b,p=line.rstrip(b'\r\n').split(b',');i=int(a);v=int(b);x=i%10000
    expected=x*x if name=='A2' else SCALE[name][0]*x+SCALE[name][1]
    assert 1<=i<=N and not seen[i] and v==expected and p==f'{i:012d}'.encode()*8,(name,i,v,expected)
    seen[i]=1;n+=1;total+=v
  assert n==N and sum(seen)==N and h.hexdigest()==obj['SHA'];ans[name]={'rows':n,'sum_v':total,'sha_verified':True,'each_key_once':True,'verification':'independent per-key arithmetic and pad oracle'}
 c=sqlite3.connect(path/'catalog.sqlite');assert c.execute('select count(*) from published').fetchone()[0]==5;c.close();return ans

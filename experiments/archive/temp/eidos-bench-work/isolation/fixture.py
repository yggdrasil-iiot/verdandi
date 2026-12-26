"""Prepare deterministic offline inputs. Source DB initialization is separate; never run on production."""
import pathlib,sqlite3,hashlib,sys,time
root=pathlib.Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True)
for source in [1,2]:
 p=root/f'source{source}.sqlite'
 if p.exists():raise SystemExit(f'Refusing to overwrite {p}')
 db=sqlite3.connect(p);db.executescript('PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; CREATE TABLE cursor(id INTEGER PRIMARY KEY CHECK(id=1),position INTEGER NOT NULL); INSERT INTO cursor VALUES(1,0); CREATE TABLE batches(id INTEGER PRIMARY KEY,position INTEGER NOT NULL,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,observed_us INTEGER NOT NULL,committed_us INTEGER NOT NULL); CREATE TABLE results(batch_id INTEGER PRIMARY KEY,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,done_us INTEGER NOT NULL);')
 overall=hashlib.sha256()
 for batch,start in enumerate(range(1,2000001,5000),1):
  end=min(start+5000,2000001);payload=''.join(f'{i},{i%97},{(i+source-1)%10000}\n' for i in range(start,end)).encode();overall.update(payload);now=time.time_ns()//1000
  with db:
   db.execute('INSERT INTO batches VALUES(?,?,?,?,?,?,?)',(batch,end-1,end-start,payload,hashlib.sha256(payload).hexdigest(),now,now));db.execute('UPDATE cursor SET position=?',(end-1,))
 db.execute('PRAGMA wal_checkpoint(TRUNCATE)');db.close()
 print(source,overall.hexdigest())


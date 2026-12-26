package main
import(
 "bufio";"context";"crypto/sha256";"encoding/hex";"encoding/json";"fmt";"io";"os";"path/filepath";"runtime";"strconv";"strings";"syscall";"time";"unsafe"
 "github.com/jackc/pgx/v5"
)
var dll *syscall.DLL
var open,closeDB,errmsg,busy,prepare,step,finalize,bindInt,bindText,bindBlob,colInt,colBlob,colBytes *syscall.Proc
func loadSQLite(){exe,e:=os.Executable();must(e);dll,e=syscall.LoadDLL(filepath.Join(filepath.Dir(exe),"sqlite3.dll"));must(e);initProc:=dll.MustFindProc("sqlite3_initialize");rc,_,_:=initProc.Call();if rc!=0{panic("sqlite init")};open=dll.MustFindProc("sqlite3_open_v2");closeDB=dll.MustFindProc("sqlite3_close");errmsg=dll.MustFindProc("sqlite3_errmsg");busy=dll.MustFindProc("sqlite3_busy_timeout");prepare=dll.MustFindProc("sqlite3_prepare_v2");step=dll.MustFindProc("sqlite3_step");finalize=dll.MustFindProc("sqlite3_finalize");bindInt=dll.MustFindProc("sqlite3_bind_int64");bindText=dll.MustFindProc("sqlite3_bind_text");bindBlob=dll.MustFindProc("sqlite3_bind_blob");colInt=dll.MustFindProc("sqlite3_column_int64");colBlob=dll.MustFindProc("sqlite3_column_blob");colBytes=dll.MustFindProc("sqlite3_column_bytes")}
func must(e error){if e!=nil{panic(e)}}
func z(s string)*byte{b,e:=syscall.BytePtrFromString(s);must(e);return b}
type DB struct{p uintptr}
func (d *DB)check(rc uintptr){if rc!=0{p,_,_:=errmsg.Call(d.p);b:=unsafe.Slice((*byte)(unsafe.Pointer(p)),4096);n:=0;for n<len(b)&&b[n]!=0{n++};panic(fmt.Sprintf("sqlite %d %s",rc,string(b[:n])))}}
func newDB(path string,init bool)*DB{d:=&DB{};p:=z(path);rc,_,_:=open.Call(uintptr(unsafe.Pointer(p)),uintptr(unsafe.Pointer(&d.p)),2|4|65536,0);runtime.KeepAlive(p);d.check(rc);rc,_,_=busy.Call(d.p,10000);d.check(rc);d.exec("PRAGMA synchronous=FULL");d.exec("PRAGMA wal_autocheckpoint=0");if init{d.exec("PRAGMA journal_mode=WAL");d.exec("CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1),position INTEGER NOT NULL)");d.exec("INSERT INTO cursor VALUES(1,0) ON CONFLICT DO NOTHING");d.exec("CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY,position INTEGER NOT NULL,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,observed_us INTEGER NOT NULL,committed_us INTEGER NOT NULL)");d.exec("CREATE TABLE IF NOT EXISTS results(batch_id INTEGER PRIMARY KEY,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,done_us INTEGER NOT NULL)")};return d}
func(d *DB)close(){closeDB.Call(d.p)}
func(d *DB)stmt(sql string)uintptr{var s uintptr;p:=z(sql);rc,_,_:=prepare.Call(d.p,uintptr(unsafe.Pointer(p)),^uintptr(0),uintptr(unsafe.Pointer(&s)),0);runtime.KeepAlive(p);d.check(rc);return s}
func(d *DB)exec(sql string,args ...any){s:=d.stmt(sql);defer finalize.Call(s);for i,v:=range args{var rc uintptr;switch t:=v.(type){case int:rc,_,_=bindInt.Call(s,uintptr(i+1),uintptr(t));case int64:rc,_,_=bindInt.Call(s,uintptr(i+1),uintptr(t));case string:b:=[]byte(t);rc,_,_=bindText.Call(s,uintptr(i+1),uintptr(unsafe.Pointer(&b[0])),uintptr(len(b)),^uintptr(0));runtime.KeepAlive(b);case []byte:rc,_,_=bindBlob.Call(s,uintptr(i+1),uintptr(unsafe.Pointer(&t[0])),uintptr(len(t)),^uintptr(0));runtime.KeepAlive(t);default:panic("bind type")};d.check(rc)};for{rc,_,_:=step.Call(s);if rc==100{continue};if rc!=101{d.check(rc)};break}}
func(d *DB)scalar(sql string)int64{s:=d.stmt(sql);defer finalize.Call(s);rc,_,_:=step.Call(s);if rc!=100{d.check(rc)};v,_,_:=colInt.Call(s,0);return int64(v)}
type Batch struct{id,n int64;payload []byte}
func(d *DB)next()*Batch{s:=d.stmt("SELECT b.id,b.n,b.payload FROM batches b LEFT JOIN results r ON r.batch_id=b.id WHERE r.batch_id IS NULL ORDER BY b.id LIMIT 1");defer finalize.Call(s);rc,_,_:=step.Call(s);if rc==101{return nil};if rc!=100{d.check(rc)};id,_,_:=colInt.Call(s,0);n,_,_:=colInt.Call(s,1);length,_,_:=colBytes.Call(s,2);p,_,_:=colBlob.Call(s,2);data:=append([]byte(nil),unsafe.Slice((*byte)(unsafe.Pointer(p)),int(length))...);return &Batch{int64(id),int64(n),data}}
func hash(b []byte)string{h:=sha256.Sum256(b);return hex.EncodeToString(h[:])}
func emit(v any){b,e:=json.Marshal(v);must(e);fmt.Println(string(b))}
func collect(a []string){
 mode,input,path:=a[1],a[2],a[3];size,e:=strconv.Atoi(a[4]);must(e);max,e:=strconv.ParseInt(a[5],10,64);must(e)
 init:=newDB(path,true);init.close();d:=newDB(path,false);defer d.close();pos:=d.scalar("SELECT position FROM cursor WHERE id=1");batchid:=d.scalar("SELECT COALESCE(MAX(id),0) FROM batches")
 var conn *pgx.Conn;var reader *bufio.Reader;var f *os.File
 if mode=="db"{conn,e=pgx.Connect(context.Background(),os.Getenv("EIDOS_PG"));must(e);defer conn.Close(context.Background())}else{f,e=os.Open(input);must(e);defer f.Close();_,e=f.Seek(pos,io.SeekStart);must(e);reader=bufio.NewReaderSize(f,65536)}
 emit(map[string]any{"type":"ready","lang":"go","position":pos,"pid":os.Getpid()});start:=time.Now();total:=0
 for{
  observed:=time.Now().UnixMicro();readStart:=time.Now();var sb strings.Builder;n:=0;after:=pos
  if mode=="file"{for n<size{line,err:=reader.ReadString('\n');if err==io.EOF&&len(line)==0{break};must(err);sb.WriteString(line);after+=int64(len(line));n++}}else{
   rows,err:=conn.Query(context.Background(),"SELECT id,station_id,raw_value FROM source_records WHERE id > $1 AND id <= $2 ORDER BY id LIMIT $3",pos,max,size);must(err)
   for rows.Next(){var id int64;var station,raw int32;must(rows.Scan(&id,&station,&raw));after=id;sb.WriteString(strconv.FormatInt(id,10));sb.WriteByte(',');sb.WriteString(strconv.FormatInt(int64(station),10));sb.WriteByte(',');sb.WriteString(strconv.FormatInt(int64(raw),10));sb.WriteByte('\n');n++};must(rows.Err());rows.Close()
  }
  readMs:=float64(time.Since(readStart).Nanoseconds())/1e6;if n==0{break};payload:=[]byte(sb.String());sha:=hash(payload);commit:=time.Now();d.exec("BEGIN IMMEDIATE");batchid++
  d.exec("INSERT INTO batches VALUES(?,?,?,?,?,?,?)",batchid,after,n,payload,sha,observed,time.Now().UnixMicro());d.exec("UPDATE cursor SET position=? WHERE id=1",after);if os.Getenv("EIDOS_FAULT_BATCH")==strconv.FormatInt(batchid,10){emit(map[string]any{"type":"fault_window","batch":batchid});time.Sleep(30*time.Second)};d.exec("COMMIT")
  pos=after;total+=n;emit(map[string]any{"type":"commit","batch":batchid,"position":pos,"n":n,"read_ms":readMs,"commit_ms":float64(time.Since(commit).Nanoseconds())/1e6})
 }
 emit(map[string]any{"type":"done","rows":total,"elapsed_ms":float64(time.Since(start).Nanoseconds())/1e6,"position":pos})
}
func worker(a []string){d:=newDB(a[1],false);defer d.close();emit(map[string]any{"type":"worker_ready","pid":os.Getpid()});processed:=0;for{b:=d.next();if b==nil{if _,e:=os.Stat(a[1]+".stop");e==nil{break};time.Sleep(5*time.Millisecond);continue};var sb strings.Builder
 for _,line:=range strings.Split(string(b.payload),"\n"){if line==""{continue};p:=strings.Split(line,",");raw,e:=strconv.ParseInt(p[2],10,64);must(e);calibrated:=raw*10-25;sb.WriteString(p[0]);sb.WriteByte(',');sb.WriteString(p[1]);sb.WriteByte(',');sb.WriteString(strconv.FormatInt(calibrated,10));sb.WriteByte('\n')}
 bytes:=[]byte(sb.String());d.exec("BEGIN IMMEDIATE");d.exec("INSERT OR IGNORE INTO results VALUES(?,?,?,?,?)",b.id,b.n,bytes,hash(bytes),time.Now().UnixMicro());d.exec("COMMIT");processed++;emit(map[string]any{"type":"worker_commit","batch":b.id,"done_us":time.Now().UnixMicro()})
 };emit(map[string]any{"type":"worker_done","batches":processed})}
func main(){defer func(){if r:=recover();r!=nil{fmt.Fprintln(os.Stderr,r);os.Exit(2)}}();a:=os.Args[1:];loadSQLite();switch a[0]{case "collect":collect(a);case "worker":worker(a);case "hog":var blocks [][]byte;for{b:=make([]byte,4*1024*1024);for i:=0;i<len(b);i+=4096{b[i]=1};blocks=append(blocks,b);runtime.KeepAlive(blocks)};case "spin":for{}}}


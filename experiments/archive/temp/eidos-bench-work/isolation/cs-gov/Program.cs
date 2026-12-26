using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using Npgsql;

class NativeDb : IDisposable {
 const string Lib="sqlite3"; IntPtr db;
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_initialize();
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_open_v2(byte[] path,out IntPtr p,int flags,IntPtr vfs);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_close(IntPtr p);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern IntPtr sqlite3_errmsg(IntPtr p);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_busy_timeout(IntPtr p,int ms);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_prepare_v2(IntPtr p,byte[] sql,int n,out IntPtr s,IntPtr tail);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_step(IntPtr s);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_finalize(IntPtr s);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_bind_int64(IntPtr s,int i,long v);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_bind_text(IntPtr s,int i,byte[] v,int n,IntPtr destructor);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_bind_blob(IntPtr s,int i,byte[] v,int n,IntPtr destructor);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern long sqlite3_column_int64(IntPtr s,int i);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern IntPtr sqlite3_column_blob(IntPtr s,int i);
 [DllImport(Lib,CallingConvention=CallingConvention.Cdecl)] static extern int sqlite3_column_bytes(IntPtr s,int i);
 static byte[] Z(string s)=>Encoding.UTF8.GetBytes(s+"\0");
 public NativeDb(string path,bool init=false) {
  if(Environment.GetEnvironmentVariable("EIDOS_READ_ONLY")=="1")path="file:"+path+"?immutable=1";
  Check(sqlite3_initialize()); Check(sqlite3_open_v2(Z(path),out db,(Environment.GetEnvironmentVariable("EIDOS_READ_ONLY")=="1"?1|64:2|4)|65536,IntPtr.Zero)); Check(sqlite3_busy_timeout(db,10000));
  Exec("PRAGMA synchronous=FULL"); Exec("PRAGMA wal_autocheckpoint=0");
  if(init) {Exec("PRAGMA journal_mode=WAL");Exec("CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1),position INTEGER NOT NULL)");Exec("INSERT INTO cursor VALUES(1,0) ON CONFLICT DO NOTHING");Exec("CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY,position INTEGER NOT NULL,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,observed_us INTEGER NOT NULL,committed_us INTEGER NOT NULL)");Exec("CREATE TABLE IF NOT EXISTS results(batch_id INTEGER PRIMARY KEY,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,done_us INTEGER NOT NULL)");}
 }
 void Check(int rc){if(rc!=0)throw new Exception("sqlite "+rc+" "+Marshal.PtrToStringUTF8(sqlite3_errmsg(db)));}
 IntPtr Prepare(string sql){Check(sqlite3_prepare_v2(db,Z(sql),-1,out var s,IntPtr.Zero));return s;}
 // Exactly one SQL statement per call.
 public void Exec(string sql,params object[] args){var s=Prepare(sql);try{for(int i=0;i<args.Length;i++){int rc=args[i] switch {long v=>sqlite3_bind_int64(s,i+1,v),int v=>sqlite3_bind_int64(s,i+1,v),byte[] b=>sqlite3_bind_blob(s,i+1,b,b.Length,new IntPtr(-1)),string t=>BindText(s,i+1,t),_=>throw new Exception("type")};Check(rc);}int r;while((r=sqlite3_step(s))==100){}if(r!=101)throw new Exception("step "+r+" "+Marshal.PtrToStringUTF8(sqlite3_errmsg(db)));}finally{sqlite3_finalize(s);}}
 int BindText(IntPtr s,int i,string t){var b=Encoding.UTF8.GetBytes(t);return sqlite3_bind_text(s,i,b,b.Length,new IntPtr(-1));}
 public long Scalar(string sql){var s=Prepare(sql);try{int rc=sqlite3_step(s);if(rc!=100)throw new Exception("scalar "+rc);return sqlite3_column_int64(s,0);}finally{sqlite3_finalize(s);}}
 public (long id,long n,byte[] payload)? Next(){var s=Prepare("SELECT b.id,b.n,b.payload FROM batches b LEFT JOIN results r ON r.batch_id=b.id WHERE r.batch_id IS NULL ORDER BY b.id LIMIT 1");try{int rc=sqlite3_step(s);if(rc==101)return null;if(rc!=100)throw new Exception("next "+rc);var b=new byte[sqlite3_column_bytes(s,2)];Marshal.Copy(sqlite3_column_blob(s,2),b,0,b.Length);return(sqlite3_column_int64(s,0),sqlite3_column_int64(s,1),b);}finally{sqlite3_finalize(s);}}
 public (long rows,string sha) Export(Stream target){var s=Prepare("SELECT payload,n FROM batches ORDER BY id");long rows=0;using var hash=IncrementalHash.CreateHash(HashAlgorithmName.SHA256);try{int rc;while((rc=sqlite3_step(s))==100){while(File.Exists(Environment.GetEnvironmentVariable("EIDOS_PAUSE_FILE")??""))Thread.Sleep(20);var b=new byte[sqlite3_column_bytes(s,0)];Marshal.Copy(sqlite3_column_blob(s,0),b,0,b.Length);target.Write(b);hash.AppendData(b);rows+=sqlite3_column_int64(s,1);}if(rc!=101)throw new Exception("export sqlite "+rc);}finally{sqlite3_finalize(s);}return(rows,Convert.ToHexString(hash.GetHashAndReset()).ToLowerInvariant());}
 public void Dispose()=>sqlite3_close(db);
}
class Program {
 static long Us()=>DateTime.UtcNow.Ticks/10-62135596800000000L;
 static string Hash(byte[] b)=>Convert.ToHexString(SHA256.HashData(b)).ToLowerInvariant();
 static void Emit(object x)=>Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(x));
 static int Main(string[] a){try{if(a[0]=="probe")Probe(a);else if(a[0]=="join")Join(a);else if(a[0]=="compact")Compact(a);else if(a[0]=="collect")Collect(a);else if(a[0]=="worker")Worker(a);else if(a[0]=="hog"){var blocks=new System.Collections.Generic.List<byte[]>();while(true){var b=new byte[4*1024*1024];for(int i=0;i<b.Length;i+=4096)b[i]=1;blocks.Add(b);}}else if(a[0]=="spin"){while(true){}}return 0;}catch(Exception e){Console.Error.WriteLine(e);return 2;}}
 static void Collect(string[] a) {
  string mode=a[1],input=a[2],path=a[3];int size=int.Parse(a[4]);long max=long.Parse(a[5]);
  using(var init=new NativeDb(path,true)){}
  using var db=new NativeDb(path);
  long pos=db.Scalar("SELECT position FROM cursor WHERE id=1");
  long batchid=db.Scalar("SELECT COALESCE(MAX(id),0) FROM batches");
  NpgsqlConnection conn=null;StreamReader file=null;
  if(mode=="db"){conn=new NpgsqlConnection(Environment.GetEnvironmentVariable("EIDOS_PG"));conn.Open();}
  else {var f=new FileStream(input,FileMode.Open,FileAccess.Read,FileShare.ReadWrite);f.Seek(pos,SeekOrigin.Begin);file=new StreamReader(f,new UTF8Encoding(false),false,65536);}
  Emit(new {type="ready",lang="cs",position=pos,pid=Environment.ProcessId});
  var elapsed=Stopwatch.StartNew();long total=0;
  while(true){
   while(File.Exists(Environment.GetEnvironmentVariable("EIDOS_PAUSE_FILE")??""))Thread.Sleep(20);int.TryParse(Environment.GetEnvironmentVariable("EIDOS_READ_DELAY_MS"),out int delay);if(delay>0)Thread.Sleep(delay);
   long observed=Us();var read=Stopwatch.StartNew();var sb=new StringBuilder();int n=0;long after=pos;
   if(mode=="file"){string line;while(n<size && (line=file.ReadLine())!=null){sb.Append(line).Append('\n');after+=Encoding.UTF8.GetByteCount(line)+1;n++;}}
   else {using var sourceMutex=new Mutex(false,Environment.GetEnvironmentVariable("EIDOS_SOURCE_MUTEX")??("Local\\Eidos-"+Environment.ProcessId));sourceMutex.WaitOne();try{while(File.Exists(Environment.GetEnvironmentVariable("EIDOS_PAUSE_FILE")??"")){sourceMutex.ReleaseMutex();Thread.Sleep(20);sourceMutex.WaitOne();}using var cmd=new NpgsqlCommand("SELECT id,station_id,raw_value FROM "+(Environment.GetEnvironmentVariable("EIDOS_HISTORICAL")=="1"?"historical_records":"source_records")+" WHERE id > @p AND id <= @m ORDER BY id LIMIT @n",conn);cmd.Parameters.AddWithValue("p",pos);cmd.Parameters.AddWithValue("m",max);cmd.Parameters.AddWithValue("n",size);using var r=cmd.ExecuteReader();while(r.Read()){after=r.GetInt64(0);sb.Append(after).Append(',').Append(r.GetInt32(1)).Append(',').Append(r.GetInt32(2)).Append('\n');n++;}}finally{sourceMutex.ReleaseMutex();}}
   read.Stop();if(n==0)break;
   byte[] payload=Encoding.UTF8.GetBytes(sb.ToString());string sha=Hash(payload);
   var commit=Stopwatch.StartNew();db.Exec("BEGIN IMMEDIATE");
   try{db.Exec("INSERT INTO batches VALUES(?,?,?,?,?,?,?)",++batchid,after,n,payload,sha,observed,Us());db.Exec("UPDATE cursor SET position=? WHERE id=1",after);if(Environment.GetEnvironmentVariable("EIDOS_FAULT_BATCH")==batchid.ToString()){Emit(new{type="fault_window",batch=batchid});Thread.Sleep(30000);}db.Exec("COMMIT");}catch{db.Exec("ROLLBACK");throw;}
   commit.Stop();pos=after;total+=n;Emit(new {type="commit",batch=batchid,position=pos,n,read_ms=read.Elapsed.TotalMilliseconds,commit_ms=commit.Elapsed.TotalMilliseconds});
  }
  file?.Dispose();conn?.Dispose();
  Emit(new {type="done",rows=total,elapsed_ms=elapsed.Elapsed.TotalMilliseconds,position=pos});
 }
 static void Worker(string[] a){
  using var db=new NativeDb(a[1]);int spins=int.Parse(a[2]);int processed=0;
  Emit(new{type="worker_ready",pid=Environment.ProcessId});
  while(true){var row=db.Next();if(row==null){if(File.Exists(a[1]+".stop"))break;Thread.Sleep(5);continue;}
   var v=row.Value;var sb=new StringBuilder();
   foreach(var line in Encoding.UTF8.GetString(v.payload).Split('\n',StringSplitOptions.RemoveEmptyEntries)){var p=line.Split(',');long raw=long.Parse(p[2]);long calibrated=raw*10-25;sb.Append(p[0]).Append(',').Append(p[1]).Append(',').Append(calibrated).Append('\n');}
   var bytes=Encoding.UTF8.GetBytes(sb.ToString());var hash=Hash(bytes);
   db.Exec("BEGIN IMMEDIATE");try{db.Exec("INSERT OR IGNORE INTO results VALUES(?,?,?,?,?)",v.id,v.n,bytes,hash,Us());db.Exec("COMMIT");}catch{db.Exec("ROLLBACK");throw;}processed++;Emit(new{type="worker_commit",batch=v.id,done_us=Us()});
  }
  Emit(new{type="worker_done",batches=processed});
 }

 static void FlushMove(string part,string final){using(var f=new FileStream(part,FileMode.Open,FileAccess.ReadWrite,FileShare.Read)){f.Flush(true);}File.Move(part,final,true);}
 static void Compact(string[] a){
  var sw=Stopwatch.StartNew();string part=a[2]+".part";(long rows,string sha) result;
  using(var db=new NativeDb(a[1]))using(var f=new FileStream(part,FileMode.Create,FileAccess.Write,FileShare.Read))using(var gz=new System.IO.Compression.GZipStream(f,System.IO.Compression.CompressionLevel.Fastest)){result=db.Export(gz);}
  using(var f=File.OpenRead(part))using(var gz=new System.IO.Compression.GZipStream(f,System.IO.Compression.CompressionMode.Decompress)){var hash=Convert.ToHexString(SHA256.HashData(gz)).ToLowerInvariant();if(hash!=result.sha)throw new Exception("compaction checksum");}
  string generation=a[2]+"."+result.sha+".gz";FlushMove(part,generation);if(Environment.GetEnvironmentVariable("EIDOS_COMPACT_FAULT")=="1"){Emit(new{type="compaction_fault"});Thread.Sleep(30000);}string manifest=a[2]+".json";File.WriteAllText(manifest+".part",System.Text.Json.JsonSerializer.Serialize(new{rows=result.rows,sha=result.sha,file=Path.GetFileName(generation),retained_original=true}));FlushMove(manifest+".part",manifest);
  Emit(new{type="compact_done",rows=result.rows,sha=result.sha,elapsed_ms=sw.Elapsed.TotalMilliseconds});
 }
 static void Join(string[] a){
  var sw=Stopwatch.StartNew();string dir=a[3];Directory.CreateDirectory(dir);
  for(int i=1;i<=2;i++){
   string manifest=Path.ChangeExtension(a[i],".gz")+".json";
   using var f=File.Create(Path.Combine(dir,"source"+i+".csv"));
   if(File.Exists(manifest)){using var inputMeta=System.Text.Json.JsonDocument.Parse(File.ReadAllText(manifest));var root=inputMeta.RootElement;string file=Path.Combine(Path.GetDirectoryName(manifest),root.GetProperty("file").GetString());using var raw=File.OpenRead(file);using var gz=new System.IO.Compression.GZipStream(raw,System.IO.Compression.CompressionMode.Decompress);using var hash=IncrementalHash.CreateHash(HashAlgorithmName.SHA256);var buffer=new byte[65536];int n;while((n=gz.Read(buffer,0,buffer.Length))>0){f.Write(buffer,0,n);hash.AppendData(buffer,0,n);}string inputSha=Convert.ToHexString(hash.GetHashAndReset()).ToLowerInvariant();if(inputSha!=root.GetProperty("sha").GetString())throw new Exception("compacted input checksum");f.Flush(true);Emit(new{type="export_done",source=i,rows=root.GetProperty("rows").GetInt64(),sha=inputSha,format="compacted"});}
   else{using var db=new NativeDb(a[i]);var x=db.Export(f);f.Flush(true);Emit(new{type="export_done",source=i,rows=x.rows,sha=x.sha,format="raw"});}
  }
  var psi=new ProcessStartInfo(a[4]);psi.ArgumentList.Add(":memory:");psi.RedirectStandardInput=true;psi.RedirectStandardOutput=true;psi.RedirectStandardError=true;psi.UseShellExecute=false;
  using var p=Process.Start(psi);Emit(new{type="engine_started",pid=p.Id});var so=p.StandardOutput.ReadToEndAsync();var se=p.StandardError.ReadToEndAsync();p.StandardInput.Write(File.ReadAllText(Path.Combine(dir,"query.sql")));p.StandardInput.Close();p.WaitForExit();so.GetAwaiter().GetResult();string err=se.GetAwaiter().GetResult();if(p.ExitCode!=0)throw new Exception("duckdb "+p.ExitCode+" "+err);
  string part=Path.Combine(dir,"output.csv.part"),output=Path.Combine(dir,"output.csv");FlushMove(part,output);using var f2=File.OpenRead(output);string sha=Convert.ToHexString(SHA256.HashData(f2)).ToLowerInvariant();string meta=Path.Combine(dir,"result.json");File.WriteAllText(meta+".part",System.Text.Json.JsonSerializer.Serialize(new{sha,bytes=f2.Length}));FlushMove(meta+".part",meta);
  Emit(new{type="join_done",sha,elapsed_ms=sw.Elapsed.TotalMilliseconds});
 }


 static void Probe(string[] a){
  string mode=a[1],dir=a[2];int duration=int.Parse(a[3]),batch=int.Parse(a[4]),cooldown=int.Parse(a[5]);Directory.CreateDirectory(dir);
  string control=Environment.GetEnvironmentVariable("EIDOS_CONTROL_URL"),group=Environment.GetEnvironmentVariable("EIDOS_GROUP")??"db-a",run=Environment.GetEnvironmentVariable("EIDOS_RUN_ID");
  using var http=new System.Net.Http.HttpClient(){Timeout=TimeSpan.FromMilliseconds(500)};
  using var conn=mode=="synthetic"?null:new NpgsqlConnection(Environment.GetEnvironmentVariable("EIDOS_PG"));conn?.Open();
  var stores=new NativeDb[2];long[] pos=new long[2],ids=new long[2],rows=new long[2];
  if(mode!="query")for(int i=0;i<2;i++){string path=Path.Combine(dir,i==0?"live.sqlite":"backfill.sqlite");using(var init=new NativeDb(path,true)){}stores[i]=new NativeDb(path);pos[i]=stores[i].Scalar("SELECT position FROM cursor WHERE id=1");ids[i]=stores[i].Scalar("SELECT COALESCE(MAX(id),0) FROM batches");}
  var wall=Stopwatch.StartNew();int turn=0;long queries=0,denied=0;Emit(new{type="probe_ready",mode,group,run});
  while(wall.Elapsed.TotalSeconds<duration){
   int which=(turn%5)==4?1:0,limit=batch,period=cooldown;string token=null;long epoch=0,expires=long.MaxValue;
   if(!string.IsNullOrEmpty(control)){
    try{
     using var doc=System.Text.Json.JsonDocument.Parse(http.GetStringAsync(control+"/permit?group="+group+"&lane="+which).GetAwaiter().GetResult());var v=doc.RootElement;
     if(v.GetProperty("run").GetString()!=run||!v.GetProperty("allow").GetBoolean()){denied++;turn++;Thread.Sleep(50);continue;}
     token=v.GetProperty("token").GetString();epoch=v.GetProperty("epoch").GetInt64();expires=v.GetProperty("expires_ms").GetInt64();limit=v.GetProperty("batch").GetInt32();period=v.GetProperty("period_ms").GetInt32();
    }catch(Exception){denied++;Thread.Sleep(50);continue;}
   }
   if(Us()/1000>expires){denied++;throw new Exception("expired permit after transport");}
   turn++;long observed=Us();var step=Stopwatch.StartNew();var sb=new StringBuilder();long next=pos[which];int n=0;string table=which==0?"source_records":"historical_records";
   Emit(new{type="read_begin",which,observed_us=observed,token,epoch,limit,mode});
   try{
    if(mode=="synthetic"){int seed=group=="db-b"?1:0;for(int j=0;j<limit;j++){next++;sb.Append(next).Append(',').Append(next%97).Append(',').Append((next+seed)%10000).Append('\n');n++;}}
    else{using var cmd=new NpgsqlCommand("SELECT id,station_id,raw_value FROM "+table+" WHERE id>@p ORDER BY id LIMIT @n",conn);cmd.CommandTimeout=1;cmd.Parameters.AddWithValue("p",pos[which]);cmd.Parameters.AddWithValue("n",limit);using var rr=cmd.ExecuteReader();while(rr.Read()){next=rr.GetInt64(0);sb.Append(next).Append(',').Append(rr.GetInt32(1)).Append(',').Append(rr.GetInt32(2)).Append('\n');n++;}queries++;}
    double readMs=step.Elapsed.TotalMilliseconds;
    var bytes=Encoding.UTF8.GetBytes(sb.ToString());if(bytes.Length>1048576)throw new Exception("byte budget exceeded");string sha=Hash(bytes);double commitMs=0;
    if(mode!="query"&&n>0){var commit=Stopwatch.StartNew();var db=stores[which];db.Exec("BEGIN IMMEDIATE");try{db.Exec("INSERT INTO batches VALUES(?,?,?,?,?,?,?)",++ids[which],next,n,bytes,sha,observed,Us());db.Exec("UPDATE cursor SET position=? WHERE id=1",next);db.Exec("COMMIT");}catch{db.Exec("ROLLBACK");throw;}commitMs=commit.Elapsed.TotalMilliseconds;}
    pos[which]=next;rows[which]+=n;long completed=Us();Emit(new{type="probe_batch",which,position=next,n,observed_us=observed,completed_us=completed,read_ms=readMs,commit_ms=commitMs,token,epoch,mode});
    if(token!=null){string body=System.Text.Json.JsonSerializer.Serialize(new{group,token,epoch,run,read_ms=readMs,commit_ms=commitMs,n,error=false});bool ack=false;for(int retry=0;retry<3&&!ack;retry++){try{using var res=http.PostAsync(control+"/complete",new System.Net.Http.StringContent(body,Encoding.UTF8,"application/json")).GetAwaiter().GetResult();ack=res.IsSuccessStatusCode;}catch{}if(!ack)Thread.Sleep(50);}if(!ack)throw new Exception("completion ACK unconfirmed; refusing more reads");}
    if(n==0)break;
    int wait=period-(int)step.ElapsedMilliseconds;if(wait>0)Thread.Sleep(wait);
   }catch(Exception e){Emit(new{type="source_error",error=e.ToString(),token,epoch,observed_us=Us()});if(token!=null){try{string body=System.Text.Json.JsonSerializer.Serialize(new{group,token,epoch,run,error=true});http.PostAsync(control+"/complete",new System.Net.Http.StringContent(body,Encoding.UTF8,"application/json")).GetAwaiter().GetResult();}catch{}}throw;}
  }
  for(int i=0;i<2;i++)stores[i]?.Dispose();
  Emit(new{type="probe_done",mode,elapsed_ms=wall.Elapsed.TotalMilliseconds,queries,denied,live_rows=rows[0],backfill_rows=rows[1],positions=pos});
 }


}

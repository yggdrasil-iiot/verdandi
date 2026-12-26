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
  Check(sqlite3_initialize()); Check(sqlite3_open_v2(Z(path),out db,2|4|65536,IntPtr.Zero)); Check(sqlite3_busy_timeout(db,10000));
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
 public void Dispose()=>sqlite3_close(db);
}
class Program {
 static long Us()=>DateTime.UtcNow.Ticks/10-62135596800000000L;
 static string Hash(byte[] b)=>Convert.ToHexString(SHA256.HashData(b)).ToLowerInvariant();
 static void Emit(object x)=>Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(x));
 static int Main(string[] a){try{if(a[0]=="collect")Collect(a);else if(a[0]=="worker")Worker(a);else if(a[0]=="hog"){var blocks=new System.Collections.Generic.List<byte[]>();while(true){var b=new byte[4*1024*1024];for(int i=0;i<b.Length;i+=4096)b[i]=1;blocks.Add(b);}}else if(a[0]=="spin"){while(true){}}return 0;}catch(Exception e){Console.Error.WriteLine(e);return 2;}}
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
   long observed=Us();var read=Stopwatch.StartNew();var sb=new StringBuilder();int n=0;long after=pos;
   if(mode=="file"){string line;while(n<size && (line=file.ReadLine())!=null){sb.Append(line).Append('\n');after+=Encoding.UTF8.GetByteCount(line)+1;n++;}}
   else {using var cmd=new NpgsqlCommand("SELECT id,station_id,raw_value FROM source_records WHERE id > @p AND id <= @m ORDER BY id LIMIT @n",conn);cmd.Parameters.AddWithValue("p",pos);cmd.Parameters.AddWithValue("m",max);cmd.Parameters.AddWithValue("n",size);using var r=cmd.ExecuteReader();while(r.Read()){after=r.GetInt64(0);sb.Append(after).Append(',').Append(r.GetInt32(1)).Append(',').Append(r.GetInt32(2)).Append('\n');n++;}}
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
}


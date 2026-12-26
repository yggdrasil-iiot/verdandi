use std::{ffi::{c_void,CStr,CString},fs::File,io::{BufRead,BufReader,Seek,SeekFrom},path::Path,time::{Instant,SystemTime,UNIX_EPOCH},fmt::Write as FmtWrite};
use libloading::Library;
use sha2::{Sha256,Digest};
use serde_json::json;
use postgres::{Client,NoTls,fallible_iterator::FallibleIterator};
type Handle=*mut c_void;
#[link(name="kernel32")] extern "system" {
 fn QueryPerformanceCounter(v:*mut i64)->i32;
 fn QueryPerformanceFrequency(v:*mut i64)->i32;
 fn GetCurrentProcess()->Handle;
 fn QueryProcessCycleTime(p:Handle,v:*mut u64)->i32;
 fn GetProcessTimes(p:Handle,a:*mut u64,b:*mut u64,k:*mut u64,u:*mut u64)->i32;
}
fn qpc()->i64{unsafe{let mut v=0;QueryPerformanceCounter(&mut v);v}}
fn cycles()->u64{unsafe{let mut v=0;QueryProcessCycleTime(GetCurrentProcess(),&mut v);v}}
fn cpu100()->u64{unsafe{let(mut a,mut b,mut k,mut u)=(0,0,0,0);GetProcessTimes(GetCurrentProcess(),&mut a,&mut b,&mut k,&mut u);k+u}}
fn us()->u128{SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_micros()}
fn emit(v:serde_json::Value){println!("{}",v)}
struct Db{lib:Library,p:Handle,syms:std::collections::HashMap<Vec<u8>,*mut c_void>}
impl Db {
 unsafe fn open(path:&str)->Self {
  let exe=std::env::current_exe().unwrap();let lib=Library::new(exe.parent().unwrap().join("sqlite3.dll")).unwrap();let mut p=std::ptr::null_mut();
  let init:libloading::Symbol<unsafe extern "C" fn()->i32>=lib.get(b"sqlite3_initialize").unwrap();assert_eq!(init(),0);
  let open:libloading::Symbol<unsafe extern "C" fn(*const i8,*mut Handle,i32,Handle)->i32>=lib.get(b"sqlite3_open_v2").unwrap();let c=CString::new(path).unwrap();assert_eq!(open(c.as_ptr(),&mut p,2|4|65536,std::ptr::null_mut()),0);
  let syms=["sqlite3_busy_timeout","sqlite3_errmsg","sqlite3_prepare_v2","sqlite3_finalize","sqlite3_step","sqlite3_bind_int64","sqlite3_bind_blob","sqlite3_bind_text","sqlite3_column_int64","sqlite3_close"].into_iter().map(|n|(n.as_bytes().to_vec(),*lib.get::<*mut c_void>(n.as_bytes()).unwrap())).collect();let d=Self{lib,p,syms};let busy:unsafe extern "C" fn(Handle,i32)->i32=d.get(b"sqlite3_busy_timeout");d.check(busy(p,10000));
  d.exec("PRAGMA synchronous=FULL",&[]);d.exec("PRAGMA wal_autocheckpoint=0",&[]);d
 }
 unsafe fn get<T:Copy>(&self,n:&[u8])->T{std::mem::transmute_copy(self.syms.get(n).unwrap())}
 unsafe fn check(&self,rc:i32){if rc!=0{let err:unsafe extern "C" fn(Handle)->*const i8=self.get(b"sqlite3_errmsg");panic!("sqlite {} {}",rc,CStr::from_ptr(err(self.p)).to_string_lossy());}}
 unsafe fn stmt(&self,sql:&str)->Handle{let f:unsafe extern "C" fn(Handle,*const i8,i32,*mut Handle,Handle)->i32=self.get(b"sqlite3_prepare_v2");let c=CString::new(sql).unwrap();let mut s=std::ptr::null_mut();self.check(f(self.p,c.as_ptr(),-1,&mut s,std::ptr::null_mut()));s}
 unsafe fn finish(&self,s:Handle){let f:unsafe extern "C" fn(Handle)->i32=self.get(b"sqlite3_finalize");self.check(f(s));}
 unsafe fn step(&self,s:Handle)->i32{let f:unsafe extern "C" fn(Handle)->i32=self.get(b"sqlite3_step");f(s)}
 unsafe fn exec(&self,sql:&str,args:&[Arg]){
  let s=self.stmt(sql);
  for (i,a) in args.iter().enumerate(){
   let transient=std::mem::transmute::<isize,Option<unsafe extern "C" fn(Handle)>>(-1);
   let rc=match a {
    Arg::Int(v)=>{let f:unsafe extern "C" fn(Handle,i32,i64)->i32=self.get(b"sqlite3_bind_int64");f(s,(i+1) as i32,*v)}
    Arg::Blob(v)=>{let f:unsafe extern "C" fn(Handle,i32,*const u8,i32,Option<unsafe extern "C" fn(Handle)>)->i32=self.get(b"sqlite3_bind_blob");f(s,(i+1) as i32,v.as_ptr(),v.len() as i32,transient)}
    Arg::Text(v)=>{let f:unsafe extern "C" fn(Handle,i32,*const u8,i32,Option<unsafe extern "C" fn(Handle)>)->i32=self.get(b"sqlite3_bind_text");f(s,(i+1) as i32,v.as_ptr(),v.len() as i32,transient)}
   };self.check(rc);
  }
  loop{let rc=self.step(s);if rc==100{continue}if rc!=101{self.check(rc)}break}self.finish(s)
 }
 unsafe fn scalar(&self,sql:&str)->i64{let s=self.stmt(sql);assert_eq!(self.step(s),100);let f:unsafe extern "C" fn(Handle,i32)->i64=self.get(b"sqlite3_column_int64");let v=f(s,0);self.finish(s);v}
}
impl Drop for Db{fn drop(&mut self){unsafe{let f:unsafe extern "C" fn(Handle)->i32=self.get(b"sqlite3_close");assert_eq!(f(self.p),0);}}}
enum Arg<'a>{Int(i64),Blob(&'a[u8]),Text(&'a str)}
fn main(){
 let a:Vec<String>=std::env::args().collect();let mode=&a[1];let input=&a[2];let path=&a[3];let size:usize=a[4].parse().unwrap();let max:i64=a[5].parse().unwrap();
 let db=unsafe{Db::open(path)};
 unsafe{
  db.exec("PRAGMA journal_mode=WAL",&[]);
  db.exec("CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1),position INTEGER NOT NULL)",&[]);
  db.exec("INSERT INTO cursor VALUES(1,0) ON CONFLICT DO NOTHING",&[]);
  db.exec("CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY,position INTEGER NOT NULL,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,observed_us INTEGER NOT NULL,committed_us INTEGER NOT NULL)",&[]);
  db.exec("CREATE TABLE IF NOT EXISTS results(batch_id INTEGER PRIMARY KEY,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,done_us INTEGER NOT NULL)",&[]);
 }
 let mut pos=unsafe{db.scalar("SELECT position FROM cursor WHERE id=1")};let mut batch=unsafe{db.scalar("SELECT COALESCE(MAX(id),0) FROM batches")};
 let mut client=if mode=="db"{Some(Client::connect(&std::env::var("EIDOS_PG").unwrap(),NoTls).unwrap())}else{None};
 let statement=client.as_mut().map(|c|c.prepare("SELECT id,station_id,raw_value FROM source_records WHERE id > $1 AND id <= $2 ORDER BY id LIMIT $3").unwrap());
 let mut reader=if mode=="file"{let mut f=File::open(input).unwrap();f.seek(SeekFrom::Start(pos as u64)).unwrap();Some(BufReader::with_capacity(65536,f))}else{None};
 let gate=std::env::var("EIDOS_GATE").unwrap_or_default();let mut frequency=0;unsafe{QueryPerformanceFrequency(&mut frequency);}
 emit(json!({"type":"ready","lang":"rust","position":pos,"pid":std::process::id(),"qpc_frequency":frequency}));
 while !gate.is_empty()&&!Path::new(&gate).exists(){std::thread::sleep(std::time::Duration::from_millis(2));}
 let start=Instant::now();let cpu0=cpu100();let cyc0=cycles();let mut total=0;
 loop{
  let observed=us();let rb=qpc();let rc=cycles();let mut text=String::new();let mut n=0;let mut after=pos;
  if let Some(ref mut f)=reader {
   while n<size {let mut line=String::new();let len=f.read_line(&mut line).unwrap();if len==0{break}after+=len as i64;text.push_str(&line);n+=1;}
  }else{
   let psize=size as i64;
   let mut rows=client.as_mut().unwrap().query_raw(statement.as_ref().unwrap(),[&pos as &(dyn postgres::types::ToSql+Sync),&max,&psize]).unwrap();
   while let Some(row)=rows.next().unwrap(){after=row.get::<_,i64>(0);let station:i32=row.get(1);let raw:i32=row.get(2);writeln!(&mut text,"{},{},{}",after,station,raw).unwrap();n+=1;}
  }
  let re=qpc();let rcycles=cycles()-rc;if n==0{break}
  let payload=text.into_bytes();let sha=format!("{:x}",Sha256::digest(&payload));let cb=qpc();let cc=cycles();
  unsafe{
   db.exec("BEGIN IMMEDIATE",&[]);batch+=1;
   db.exec("INSERT INTO batches VALUES(?,?,?,?,?,?,?)",&[Arg::Int(batch),Arg::Int(after),Arg::Int(n as i64),Arg::Blob(&payload),Arg::Text(&sha),Arg::Int(observed as i64),Arg::Int(us() as i64)]);
   db.exec("UPDATE cursor SET position=? WHERE id=1",&[Arg::Int(after)]);
   if std::env::var("EIDOS_FAULT_BATCH").ok()==Some(batch.to_string()){emit(json!({"type":"fault_window","batch":batch}));std::thread::sleep(std::time::Duration::from_secs(30));}
   db.exec("COMMIT",&[]);
  }
  let ce=qpc();let ccycles=cycles()-cc;pos=after;total+=n;
  emit(json!({"type":"batch","batch":batch,"position":pos,"n":n,"read_begin":rb,"read_end":re,"commit_begin":cb,"commit_end":ce,"read_cycles":rcycles,"commit_cycles":ccycles,"read_ms":(re-rb) as f64*1000.0/frequency as f64,"commit_ms":(ce-cb) as f64*1000.0/frequency as f64}));
 }
 emit(json!({"type":"done","rows":total,"position":pos,"elapsed_ms":start.elapsed().as_secs_f64()*1000.0,"qpc":qpc(),"cpu_100ns":cpu100()-cpu0,"cycles":cycles()-cyc0}));
}


from pathlib import Path
import re,json
g=Path(r'<legacy-temp>\eidos-runtime-compare-20261018')
mod=Path(r'<home>\.cargo\registry\src\index.crates.io-1949cf8c6b5b557f\windows-0.61.3\src\Windows\Win32\System\Diagnostics\ClrProfiling\mod.rs').read_text()
def fields(name):
 if name=='IUnknown':return ['QueryInterface','AddRef','Release']
 s=mod.index('pub struct '+name+'_Vtbl {');e=mod.index('\n}',s);txt=mod[s:e]
 names=list(dict.fromkeys(re.findall(r'pub (\w+):',txt)))
 parent=re.search(r'pub base__: (?:\w+::)*(\w+)_Vtbl',txt)
 return (fields(parent.group(1)) if parent else [])+[n for n in names if n!='base__']
callbacks=fields('ICorProfilerCallback2');info=fields('ICorProfilerInfo5')
ids={}
for n in ['ICorProfilerCallback','ICorProfilerCallback2','ICorProfilerInfo5']:
 ids[n]=re.search(r'define_interface!\('+n+r', \w+, (0x[0-9a-f_]+)\)',mod).group(1)
flag=int(re.search(r'COR_PRF_MONITOR_SUSPENDS: \w+ = \w+\((\d+)i32\)',mod).group(1))
meta={'callback_slots':{n:callbacks.index(n) for n in ['Initialize','Shutdown','GarbageCollectionStarted','GarbageCollectionFinished','RuntimeSuspendStarted','RuntimeSuspendFinished','RuntimeResumeStarted','RuntimeResumeFinished','RuntimeSuspendAborted']},'set_mask2_slot':info.index('SetEventMask2'),'iids':ids,'suspends_flag':flag,'callbacks_count':len(callbacks)}
(g/'profiler/abi.json').write_text(json.dumps(meta,indent=2))
src=r'''
#![allow(non_snake_case)]
use std::{ffi::c_void,sync::{Mutex,OnceLock},fs::File,io::Write};
type P=*mut c_void;
#[repr(C)]#[derive(Copy,Clone,PartialEq,Eq)]struct Guid{a:u32,b:u16,c:u16,d:[u8;8]}
impl Guid{const fn from(v:u128)->Self{Self{a:(v>>96)as u32,b:(v>>80)as u16,c:(v>>64)as u16,d:(v as u64).to_be_bytes()}}}
#[repr(C)]struct Obj{v:*const usize}
#[link(name="kernel32")]extern "system"{
 fn QueryPerformanceCounter(v:*mut i64)->i32;fn QueryPerformanceFrequency(v:*mut i64)->i32;
 fn GetCurrentThreadId()->u32;fn GetCurrentThread()->P;fn GetCurrentProcess()->P;
 fn GetThreadTimes(p:P,a:*mut u64,b:*mut u64,k:*mut u64,u:*mut u64)->i32;
 fn GetProcessTimes(p:P,a:*mut u64,b:*mut u64,k:*mut u64,u:*mut u64)->i32;
 fn QueryThreadCycleTime(p:P,v:*mut u64)->i32;fn QueryProcessCycleTime(p:P,v:*mut u64)->i32;
}
const IID_UNKNOWN:Guid=Guid::from(0x0000000000000000c000000000000046);
const IID_FACTORY:Guid=Guid::from(0x0000000100000000c000000000000046);
const CLSID:Guid=Guid::from(0x345f8f5d0b5144b4ab10d1d0276167f4);
const IID_CB:Guid=Guid::from(__CB__);
const IID_CB2:Guid=Guid::from(__CB2__);
const IID_INFO5:Guid=Guid::from(__INFO5__);
#[derive(Copy,Clone)]struct Event{kind:&'static str,qpc:i64,tid:u32,thread_cpu:u64,process_cpu:u64,thread_cycles:u64,process_cycles:u64,arg:i32}
static EVENTS:OnceLock<Mutex<Vec<Event>>>=OnceLock::new();
unsafe fn event(kind:&'static str,arg:i32){
 let mut q=0;QueryPerformanceCounter(&mut q);let tid=GetCurrentThreadId();let(mut a,mut b,mut k,mut u)=(0,0,0,0);
 GetThreadTimes(GetCurrentThread(),&mut a,&mut b,&mut k,&mut u);let tc=k+u;
 GetProcessTimes(GetCurrentProcess(),&mut a,&mut b,&mut k,&mut u);let pc=k+u;
 let(mut tcy,mut pcy)=(0,0);QueryThreadCycleTime(GetCurrentThread(),&mut tcy);QueryProcessCycleTime(GetCurrentProcess(),&mut pcy);
 if let Some(v)=EVENTS.get(){v.lock().unwrap().push(Event{kind,qpc:q,tid,thread_cpu:tc,process_cpu:pc,thread_cycles:tcy,process_cycles:pcy,arg});}
}
unsafe extern "system" fn stub(_:P)->i32{0}
unsafe extern "system" fn add(_:P)->u32{2}
unsafe extern "system" fn release(_:P)->u32{1}
unsafe extern "system" fn qi(this:P,iid:*const Guid,out:*mut P)->i32{
 if out.is_null(){return 0x80004003u32 as i32}*out=std::ptr::null_mut();
 if *iid==IID_UNKNOWN||*iid==IID_CB||*iid==IID_CB2{*out=this;0}else{0x80004002u32 as i32}
}
unsafe extern "system" fn init(_:P,unknown:P)->i32{
 EVENTS.set(Mutex::new(Vec::with_capacity(16384))).ok();
 let vt=*(unknown as *mut *mut usize);
 let query:unsafe extern "system" fn(P,*const Guid,*mut P)->i32=std::mem::transmute(*vt.add(0));
 let mut info:P=std::ptr::null_mut();let hr=query(unknown,&IID_INFO5,&mut info);if hr<0{return hr}
 let ivt=*(info as *mut *mut usize);
 let set:unsafe extern "system" fn(P,u32,u32)->i32=std::mem::transmute(*ivt.add(__SETMASK__));
 let result=set(info,__SUSPENDS__,16);
 let rel:unsafe extern "system" fn(P)->u32=std::mem::transmute(*ivt.add(2));rel(info);
 event("initialize",result);result
}
unsafe extern "system" fn shutdown(_:P)->i32{
 if let Ok(path)=std::env::var("EIDOS_GC_EVENTS"){if let Ok(mut f)=File::create(path){
 let mut frequency=0;QueryPerformanceFrequency(&mut frequency);
 writeln!(f,"{{\"type\":\"profiler_meta\",\"qpc_frequency\":{},\"low_mask\":{},\"high_mask\":16,\"concurrent_gc_disabled\":false}}",frequency,__SUSPENDS__).ok();
 if let Some(v)=EVENTS.get(){for e in v.lock().unwrap().iter(){
 writeln!(f,"{{\"type\":\"gc_native\",\"kind\":\"{}\",\"qpc\":{},\"tid\":{},\"thread_cpu_100ns\":{},\"process_cpu_100ns\":{},\"thread_cycles\":{},\"process_cycles\":{},\"arg\":{}}}",e.kind,e.qpc,e.tid,e.thread_cpu,e.process_cpu,e.thread_cycles,e.process_cycles,e.arg).ok();
 }}f.sync_all().ok();
 }}0
}
unsafe extern "system" fn gc_start(_:P,n:i32,collected:*const i32,reason:i32)->i32{let mut mask=0;for i in 0..n.min(8){if *collected.offset(i as isize)!=0{mask|=1<<i}}event("gc_start",mask|(reason<<16));0}
unsafe extern "system" fn gc_end(_:P)->i32{event("gc_end",0);0}
unsafe extern "system" fn suspend(_:P,reason:i32)->i32{event("suspend_begin",reason);0}
unsafe extern "system" fn suspended(_:P)->i32{event("suspended",0);0}
unsafe extern "system" fn resume(_:P)->i32{event("resume_begin",0);0}
unsafe extern "system" fn resumed(_:P)->i32{event("resume_end",0);0}
unsafe extern "system" fn aborted(_:P)->i32{event("suspend_aborted",0);0}
unsafe fn profiler()->P{
 let mut v=vec![stub as usize;__COUNT__];v[0]=qi as usize;v[1]=add as usize;v[2]=release as usize;
 __ASSIGN__
 let raw=Box::leak(v.into_boxed_slice()).as_ptr();
 Box::into_raw(Box::new(Obj{v:raw})) as P
}
unsafe extern "system" fn factory_qi(this:P,iid:*const Guid,out:*mut P)->i32{*out=std::ptr::null_mut();if *iid==IID_UNKNOWN||*iid==IID_FACTORY{*out=this;0}else{0x80004002u32 as i32}}
unsafe extern "system" fn create(_:P,outer:P,iid:*const Guid,out:*mut P)->i32{if !outer.is_null(){return 0x80040110u32 as i32}qi(profiler(),iid,out)}
unsafe extern "system" fn lock(_:P,_:i32)->i32{0}
#[no_mangle]unsafe extern "system" fn DllGetClassObject(clsid:*const Guid,iid:*const Guid,out:*mut P)->i32{
 if *clsid!=CLSID{return 0x80040111u32 as i32}
 let v=Box::leak(Box::new([factory_qi as usize,add as usize,release as usize,create as usize,lock as usize]));
 let f=Box::into_raw(Box::new(Obj{v:v.as_ptr()})) as P;factory_qi(f,iid,out)
}
#[no_mangle]unsafe extern "system" fn DllCanUnloadNow()->i32{1}
'''
mapping={'Initialize':'init','Shutdown':'shutdown','GarbageCollectionStarted':'gc_start','GarbageCollectionFinished':'gc_end','RuntimeSuspendStarted':'suspend','RuntimeSuspendFinished':'suspended','RuntimeResumeStarted':'resume','RuntimeResumeFinished':'resumed','RuntimeSuspendAborted':'aborted'}
src=src.replace('__CB__',ids['ICorProfilerCallback']).replace('__CB2__',ids['ICorProfilerCallback2']).replace('__INFO5__',ids['ICorProfilerInfo5']).replace('__SETMASK__',str(meta['set_mask2_slot'])).replace('__SUSPENDS__',str(flag)).replace('__COUNT__',str(len(callbacks))).replace('__ASSIGN__','\n'.join(f'v[{callbacks.index(k)}]={v} as usize;' for k,v in mapping.items()))
(g/'profiler/profiler.rs').write_text(src)
print(json.dumps(meta,indent=2))


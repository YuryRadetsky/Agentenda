"""Bounded local system telemetry. No process lists, sudo, drivers or cloud calls."""
from __future__ import annotations
import ctypes as C
import re
import subprocess
import sys
import threading
import time
from datetime import datetime,timezone

INTERVAL=2.0
MEMORY_INTERVAL=5.0
STALE_SECONDS=15
THERMAL={0:'nominal',1:'fair',2:'serious',3:'critical'}


def command(args):
    try:
        r=subprocess.run(args,capture_output=True,text=True,timeout=2,env={'LC_ALL':'C','PATH':'/usr/bin:/bin:/usr/sbin'})
        return r.stdout if r.returncode==0 and len(r.stdout)<=32000 else ''
    except (OSError,subprocess.TimeoutExpired):return ''


def mac_memory(total,vm_text,pressure_text,swap_text=""):
    """Approximate resident used memory, excluding file-backed cache; not Activity Monitor exact."""
    m=re.search(r'page size of (\d+) bytes',vm_text)
    pages={key:int(value) for key,value in re.findall(r'^([^:\n]+):\s+(\d+)\.\s*$',vm_text,re.M)}
    keys=('Anonymous pages','Pages wired down','Pages occupied by compressor')
    used=int(m[1])*sum(pages[k] for k in keys) if m and all(k in pages for k in keys) else None
    if type(total) is not int or total<=0:total=None
    if used is not None and (total is None or not 0<=used<=total):used=None
    pressure=re.search(r'System-wide memory free percentage:\s*(\d+)%',pressure_text)
    available=int(pressure[1]) if pressure and 0<=int(pressure[1])<=100 else None
    page=int(m[1]) if m else None
    breakdown={name:pages[k]*page if page and k in pages else None for name,k in [('wired_bytes','Pages wired down'),('compressed_bytes','Pages occupied by compressor'),('anonymous_bytes','Anonymous pages'),('file_backed_bytes','File-backed pages')]}
    return {'total_bytes':total,'used_bytes':used,'used_percent':round(100*used/total,1) if used is not None and total else None,'memory_available_percent':available,'memory_method':'macos_resident_estimate',**breakdown,'swap_used_bytes':parse_swap(swap_text)}


def parse_swap(value):
    m=re.search(r'\bused\s*=\s*(\d+(?:\.\d+)?)\s*([KMGT])',value,re.I)
    if not m:return None
    return round(float(m[1])*1024**('KMGT'.index(m[2].upper())+1))


def cpu_breakdown(previous,current,modulus=2**32):
    if previous is None or current is None or len(previous)!=4 or len(current)!=4:return None
    delta=[(b-a)%modulus for a,b in zip(previous,current)]
    total=sum(delta)
    if not 0<total<10_000_000:return None
    user=round(100*(delta[0]+delta[3])/total,2);system=round(100*delta[1]/total,2);idle=round(100*delta[2]/total,2)
    return {'user_percent':user,'system_percent':system,'idle_percent':idle,'cpu_percent':round(100*(total-delta[2])/total,1)}

def linux_memory(mem_text):
    values={k:int(v)*1024 for k,v in re.findall(r'^(MemTotal|MemAvailable):\s*(\d+)\s+kB',mem_text,re.M)}
    total=values.get('MemTotal');available=values.get('MemAvailable')
    used=total-available if total is not None and available is not None and 0<=available<=total else None
    return {'total_bytes':total,'used_bytes':used,'used_percent':round(100*used/total,1) if used is not None and total else None,'memory_available_percent':round(100*available/total,1) if used is not None and total else None,'memory_method':'linux_available'}


def cpu_delta(previous,current,modulus=None):
    if previous is None or current is None:return None
    if len(previous)!=len(current) or len(current)!=2:return None
    total=current[0]-previous[0];idle=current[1]-previous[1]
    if modulus:total%=modulus;idle%=modulus
    if not 0<total<10_000_000 or not 0<=idle<=total:return None
    return round(100*(total-idle)/total,1)


class MacProbe:
    def __init__(self):
        self.lib=None;self.host=None;self.thermal_fn=None;self.total=None
        try:
            self.lib=C.CDLL('/usr/lib/libSystem.B.dylib');self.lib.mach_host_self.restype=C.c_uint
            self.lib.host_statistics.argtypes=(C.c_uint,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_uint));self.lib.host_statistics.restype=C.c_int
            self.host=self.lib.mach_host_self()
        except (OSError,AttributeError):self.lib=None
        try:self.total=int(command(['/usr/sbin/sysctl','-n','hw.memsize']).strip())
        except ValueError:pass
        try:
            self.foundation=C.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation');self.objc=C.CDLL('/usr/lib/libobjc.A.dylib')
            self.objc.objc_getClass.argtypes=(C.c_char_p,);self.objc.objc_getClass.restype=C.c_void_p
            self.objc.sel_registerName.argtypes=(C.c_char_p,);self.objc.sel_registerName.restype=C.c_void_p
            ptr=C.CFUNCTYPE(C.c_void_p,C.c_void_p,C.c_void_p)(('objc_msgSend',self.objc));get=C.CFUNCTYPE(C.c_long,C.c_void_p,C.c_void_p)(('objc_msgSend',self.objc))
            cls=self.objc.objc_getClass(b'NSProcessInfo');info=ptr(cls,self.objc.sel_registerName(b'processInfo')) if cls else None
            selector=self.objc.sel_registerName(b'thermalState')
            responds=C.CFUNCTYPE(C.c_bool,C.c_void_p,C.c_void_p,C.c_void_p)(('objc_msgSend',self.objc))
            if info and selector and responds(info,self.objc.sel_registerName(b'respondsToSelector:'),selector):self.thermal_fn=lambda:get(info,selector)
        except (OSError,AttributeError,TypeError):self.thermal_fn=None

    def cpu_parts(self):
        if self.lib is None or self.host is None:return None
        values=(C.c_uint*4)();count=C.c_uint(4)
        if self.lib.host_statistics(self.host,3,C.cast(values,C.POINTER(C.c_int)),C.byref(count))!=0 or count.value!=4:return None
        return tuple(values)

    def cpu(self):
        parts=self.cpu_parts();return (sum(parts)%(2**32),parts[2]) if parts else None

    def memory(self):return mac_memory(self.total,command(['/usr/bin/vm_stat']),command(['/usr/bin/memory_pressure','-Q']),command(['/usr/sbin/sysctl','-n','vm.swapusage']))
    def thermal(self):
        try:return THERMAL.get(self.thermal_fn(),'unknown') if self.thermal_fn else 'unknown'
        except (OSError,ValueError,TypeError):return 'unknown'


class LinuxProbe:
    def cpu(self):
        try:
            with open('/proc/stat',encoding='ascii') as f:line=f.readline(2048)
            v=[int(x) for x in line.split()[1:9]]
            return (sum(v),v[3]+v[4]) if line.startswith('cpu ') and len(v)>=5 else None
        except (OSError,ValueError):return None
    def memory(self):
        try:
            with open('/proc/meminfo',encoding='ascii') as f:return linux_memory(f.read(16000))
        except OSError:return linux_memory('')
    def thermal(self):return 'unknown'


class UnknownProbe:
    def cpu(self):return None
    def memory(self):return {'total_bytes':None,'used_bytes':None,'used_percent':None,'memory_available_percent':None,'memory_method':'unavailable'}
    def thermal(self):return 'unknown'


def timestamp():return datetime.now(timezone.utc).isoformat(timespec='seconds')


class SystemMonitor:
    def __init__(self,probe=None,clock=time.monotonic,enabled=True):
        self.probe=probe;self.clock=clock;self.previous=None;self.previous_at=None;self.last_memory_at=None;self.last_memory=None;self.last_thermal="unknown";self.last=None;self.last_at=None;self.lock=threading.Lock();self.enabled=bool(enabled);self.generation=0;self.sample_generation=None;self.wake=threading.Event();self.stop_event=threading.Event();self.thread=threading.Thread(target=self.worker,name='agentdesk-system-stats',daemon=True)
    def set_enabled(self,enabled):
        if type(enabled) is not bool:raise ValueError('Invalid monitor setting')
        with self.lock:
            if self.enabled!=enabled:
                self.enabled=enabled;self.generation+=1;self.last=None;self.last_at=None
        self.wake.set()
    def sample(self):
        with self.lock:
            if not self.enabled:return {'enabled':False}
            generation=self.generation
        if self.sample_generation!=generation:
            self.previous=None;self.previous_at=None;self.last_memory_at=None;self.last_memory=None;self.last_thermal='unknown';self.sample_generation=generation
        if self.probe is None:self.probe=MacProbe() if sys.platform=='darwin' else LinuxProbe() if sys.platform.startswith('linux') else UnknownProbe()
        now=self.clock();parts=getattr(self.probe,'cpu_parts',None);current=parts() if parts else self.probe.cpu();cpu_checked_at=timestamp()
        elapsed=now-self.previous_at if self.previous_at is not None else None
        detail=None;cpu=None
        if elapsed is not None and 0<elapsed<=STALE_SECONDS:
            if parts:
                detail=cpu_breakdown(self.previous,current)
                if detail:cpu=detail['cpu_percent']
            else:cpu=cpu_delta(self.previous,current)
        self.previous=current;self.previous_at=now
        if self.last_memory_at is None or now-self.last_memory_at>=MEMORY_INTERVAL:
            self.last_memory=self.probe.memory();self.last_thermal=self.probe.thermal();self.last_memory_at=now;self.memory_checked_at=timestamp()
        snapshot={'enabled':True,'checked_at':cpu_checked_at,'cpu_percent':cpu,'cpu_sample_seconds':round(elapsed,1) if cpu is not None and elapsed is not None else None,
                  'cpu_detail':{k:v for k,v in detail.items() if k!='cpu_percent'} if detail else None,
                  **self.last_memory,'memory_checked_at':self.memory_checked_at,'thermal_state':self.last_thermal,'cpu_temperature_c':None,'temperature_method':'unavailable','platform':sys.platform,'stale':False}
        with self.lock:
            if not self.enabled or self.generation!=generation:return {'enabled':False}
            self.last=snapshot;self.last_at=self.clock()
        return snapshot
    def snapshot(self):
        with self.lock:
            if not self.enabled:return {'enabled':False}
            if self.last is None:return {'enabled':True,'checked_at':None,'cpu_percent':None,**UnknownProbe().memory(),'thermal_state':'unknown','cpu_temperature_c':None,'temperature_method':'unavailable','platform':sys.platform,'stale':True}
            return {**self.last,'stale':self.clock()-self.last_at>STALE_SECONDS}
    def start(self):self.thread.start()
    def stop(self):
        self.stop_event.set();self.wake.set()
        if self.thread.is_alive():self.thread.join(timeout=3)
    def worker(self):
        while not self.stop_event.is_set():
            self.wake.clear()
            if self.stop_event.is_set():break
            with self.lock:enabled=self.enabled
            if enabled:
                try:self.sample()
                except Exception:pass
            self.wake.wait(INTERVAL if enabled else None)

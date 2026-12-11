"""Research phase picking. No event association or public alerts."""
import math, time, threading
from collections import deque
import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi

DEFAULTS = dict(sta_s=.5,lta_s=10.,on=3.5,off=1.5,persistence_s=.08,
                holdoff_s=8.,low_hz=1.,high_hz=12.,max_age_s=15.,min_rate=20.)

class Continuous:
    """Accept only new samples on a single time grid. Reset on gaps/rate changes."""
    def __init__(self): self.end=None;self.rate=None
    def accept(self,start,rate,a):
        reset=self.end is None or self.rate!=rate
        if not reset:
            delta=(start-self.end)*rate
            if abs(delta-round(delta))>.25 or delta>.5:reset=True
            elif delta<-.5:
                skip=max(0,int(round(-delta)))
                if skip>=len(a):return None
                a=a[skip:];start+=skip/rate
            if not reset:start=self.end
        self.end=start+len(a)/rate;self.rate=rate
        return start,a,reset

class STALTA:
    def __init__(self,cfg):
        self.cfg=cfg;self.grid=Continuous();self.ratio=0.;self.state='warming';self.resets=0
    def process(self,start,rate,a):
        c=self.cfg
        if rate<c['min_rate']:self.state='unsupported rate';self.grid=Continuous();return []
        accepted=self.grid.accept(start,rate,a)
        if accepted is None:return []
        start,a,reset=accepted
        if reset:
            self.resets+=1;self.ns=max(1,round(c['sta_s']*rate));self.nl=max(self.ns+1,round(c['lta_s']*rate))
            self.sos=butter(2,[c['low_hz'],min(c['high_hz'],rate*.45)],btype='bandpass',fs=rate,output='sos')
            self.zi=sosfilt_zi(self.sos)*a[0];self.short=deque();self.long=deque();self.ss=self.ll=0.;self.active=False;self.pending=None;self.last=-math.inf;self.ratio=0.;self.state='warming'
        y,self.zi=sosfilt(self.sos,a,zi=self.zi);picks=[]
        for i,v in enumerate(y*y):
            self.short.append(v);self.ss+=v;self.long.append(v);self.ll+=v
            if len(self.short)>self.ns:self.ss-=self.short.popleft()
            if len(self.long)>self.nl:self.ll-=self.long.popleft()
            if len(self.long)<self.nl:continue
            t=start+i/rate;self.ratio=max(0.,self.ss/self.ns)/max(self.ll/self.nl,1e-20);self.state='triggered' if self.active else 'ready'
            if self.active:
                if self.ratio<=c['off']:self.active=False;self.state='ready'
                continue
            if self.ratio>=c['on'] and t-self.last>=c['holdoff_s']:
                if self.pending is None:self.pending=t
                if t-self.pending+1/rate>=c['persistence_s']:
                    picks.append((self.pending,self.ratio));self.last=t;self.active=True;self.pending=None;self.state='triggered'
            else:self.pending=None
        return picks

class Raw:
    def __init__(self):self.grid=Continuous();self.data=np.empty(0);self.start=0.
    def add(self,start,rate,a):
        v=self.grid.accept(start,rate,a)
        if v is None:return
        start,a,reset=v
        self.data=a.copy() if reset else np.concatenate((self.data,a));self.data=self.data[-int(60*rate):];self.start=self.grid.end-len(self.data)/rate

class Engine:
    def __init__(self,config=None,phase=False):
        self.cfg={**DEFAULTS,**(config or {})};self.phase=phase;self.detectors={};self.raw={};self.picks=deque(maxlen=2000);self.total={'STA/LTA':0,'PhaseNet':0};self.phase_state='waiting for model' if phase else 'disabled';self.phase_message='Optional three-component research comparison';self.last_windows={};self.cursor=0;self.lock=threading.RLock()
        c=self.cfg
        if not (0<c['sta_s']<c['lta_s'] and 0<c['off']<c['on'] and 0<c['low_hz']<min(c['high_hz'],c['min_rate']*.45) and c['max_age_s']>0 and c['persistence_s']>0 and c['holdoff_s']>=0):raise ValueError('Invalid STA/LTA configuration')
    def add(self,provider,net,sta,loc,chan,start,rate,a,now):
        if len(chan)!=3 or chan[-1] not in 'ZNE12':return
        key=f'{provider}|{net}.{sta}.{loc}.{chan}';end=start+(len(a)-1)/rate
        with self.lock:
            if not -2<=now-end<=self.cfg['max_age_s']:
                # Ignore delayed or clock-invalid data, and force a clean warm-up on return.
                self.detectors.pop(key,None);self.raw.pop(key,None);return
            if self.phase and rate>=self.cfg['min_rate']:
                self.raw.setdefault(key,Raw()).add(start,rate,a)
            if chan.endswith('Z'):
                d=self.detectors.setdefault(key,STALTA(self.cfg))
                for t,ratio in d.process(start,rate,a):
                    if -2<=now-t<=self.cfg['max_age_s']:self.record('STA/LTA',key,t,now,ratio,'unclassified onset')
    def record(self,method,key,t,now,score,phase):
        with self.lock:
            # Sliding windows may rediscover a pick; deduplicate per stream and phase.
            if method=='PhaseNet' and any(p['method']==method and p['stream']==key and p['phase']==phase and abs(p['time']-t)<2 for p in self.picks):return
            self.picks.append(dict(method=method,stream=key,station='.'.join(key.split('|',1)[1].split('.')[:2]),time=float(t),reported=float(now),delay=float(now-t),score=float(score),phase=phase));self.total[method]+=1
    def windows(self,now,limit=8):
        with self.lock:
            groups={}
            for k,b in self.raw.items():groups.setdefault(k[:-1],{})[k[-1]]=b
            eligible=[]
            for prefix,g in sorted(groups.items()):
                components='ZNE' if all(c in g for c in 'ZNE') else 'Z12'
                if not all(c in g for c in components):continue
                bs=[g[c] for c in components];rate=bs[0].grid.rate
                if any(b.grid.rate!=rate for b in bs):continue
                end=min(b.grid.end for b in bs);start=end-35
                if now-end>self.cfg['max_age_s'] or end>now+2 or end-self.last_windows.get(prefix,-math.inf)<5:continue
                n=round(35*rate);arr=[]
                for b in bs:
                    idx=round((start-b.start)*rate)
                    if idx<0 or idx+n>len(b.data) or abs((start-b.start)*rate-idx)>.25:break
                    arr.append(b.data[idx:idx+n].copy())
                if len(arr)==3:eligible.append((prefix,components,start,rate,arr,end))
            if not eligible:return []
            offset=self.cursor%len(eligible);ordered=eligible[offset:]+eligible[:offset];out=ordered[:limit];self.cursor+=len(out)
            for prefix,_,_,_,_,end in out:self.last_windows[prefix]=end
            return out
    def snapshot(self,now):
        with self.lock:
            picks=list(self.picks);matches=[];used=set()
            # Match only the same provider / instrument (network.station.location.channel family).
            for p in reversed(picks):
                if p['method']!='PhaseNet' or p['phase']!='P' or now-p['time']>600:continue
                candidates=[(abs(q['time']-p['time']),i,q) for i,q in enumerate(picks) if i not in used and q['method']=='STA/LTA' and q['stream'][:-1]==p['stream'][:-1] and abs(q['time']-p['time'])<=2]
                if candidates:
                    _,i,q=min(candidates,key=lambda x:x[0]);used.add(i);matches.append(dict(station=p['station'],stream=p['stream'],time=p['time'],offset=q['time']-p['time'],sta_delay=q['delay'],phase_delay=p['delay']))
            return dict(config=self.cfg,phase_state=self.phase_state,phase_message=self.phase_message,totals=dict(self.total),picks=picks[-100:][::-1],match_count=len(matches),matches=matches[:50],ratios={k:dict(ratio=d.ratio,state=d.state if d.grid.end is not None and -2<=now-d.grid.end<=self.cfg['max_age_s'] else 'stale',resets=d.resets) for k,d in self.detectors.items()})

def phase_worker(engine,stop,model_name='geofon'):
    def status(s,m):
        with engine.lock:engine.phase_state=s;engine.phase_message=m
    try:
        import seisbench.models as sbm
        from obspy import Stream,Trace,UTCDateTime
        status('loading',f'Loading {model_name} pretrained weights');model=sbm.PhaseNet.from_pretrained(model_name)
        model.eval()
    except Exception as e:status('error',f'{type(e).__name__}: {e}');return
    status('waiting','Waiting for contiguous 35 s three-component windows')
    while not stop.is_set():
        jobs=engine.windows(time.time())
        if not jobs:stop.wait(1);continue
        for prefix,components,start,rate,arrays,end in jobs:
            if stop.is_set():return
            try:
                provider,seed=prefix.split('|',1);net,sta,loc,band=seed.split('.')
                stream=Stream([Trace(np.asarray(a,dtype=np.float32),header=dict(network=net,station=sta,location=loc,channel=band+c,starttime=UTCDateTime(start),sampling_rate=rate)) for c,a in zip(components,arrays)])
                result=model.classify(stream,strict=True,P_threshold=.3,S_threshold=.3)
                now=time.time()
                for p in result.picks:
                    if p.phase not in ('P','S') or p.peak_time is None or p.peak_value is None:continue
                    t=float(p.peak_time.timestamp)
                    # Avoid edges, and keep only reasonably recent outputs. Delayed comparison picks never become alerts.
                    if start+2<=t<=end-2 and -2<=now-t<=60 and math.isfinite(float(p.peak_value)):
                        engine.record('PhaseNet',prefix+'Z',t,now,p.peak_value,p.phase)
                status('running',f'{model_name}; latest processed {net}.{sta} · {len(jobs)} window(s) in batch')
            except Exception as e:status('error',f'{type(e).__name__}: {e}');stop.wait(5)
        stop.wait(1)

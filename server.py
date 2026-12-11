"""RapidAlert v0.2 — experimental acquisition only, not an alert service."""
import argparse, asyncio, csv, json, math, threading, time, os
import xml.etree.ElementTree as ET
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import FileResponse
import uvicorn
from detectors import Engine, phase_worker

ROOT = Path(__file__).resolve().parent
WINDOW = 60.0
STALE = 30.0
class Store:
    def __init__(self, stations, providers, demo=False, detector_config=None, phase=False):
        self.stations = stations
        self.providers = {p['name']: {'host':('private feed' if p['name']=='NSMC internal' else p['host']), 'state':'not started','message':'','last_packet':None} for p in providers}
        self.engine=Engine(detector_config,phase); self.streams = {}; self.lock = threading.RLock(); self.demo = demo
    def provider(self, name, state, message=''):
        with self.lock: self.providers[name].update(state=state,message=message)
    def ingest(self, provider, net, sta, loc, chan, start, rate, data, now=None):
        now = time.time() if now is None else now
        if (net,sta) not in self.stations: return
        a=np.asarray(data,dtype=float); n=len(a)
        if n==0 or not math.isfinite(rate) or rate<=0 or not math.isfinite(start) or not np.isfinite(a).all(): return
        self.engine.add(provider,net,sta,loc,chan,start,rate,a,now)
        if not chan.endswith('Z'): return
        end=start+n/rate; latest=end-1/rate
        key=f'{provider}|{net}.{sta}.{loc}.{chan}'
        with self.lock:
            s=self.streams.setdefault(key, {'provider':provider,'net':net,'sta':sta,'loc':loc,'chan':chan,'latest':None,'received':None,'latency':None,'packets':0,'gap_count':0,'gap_seconds':0.,'duplicates':0,'intervals':deque(maxlen=10000),'points':deque(maxlen=24000),'delays':deque(maxlen=200),'rate':rate})
            self.providers[provider].update(state='receiving',message='',last_packet=now)
            s['packets']+=1
            old=s['latest']; previous_end=None if old is None else old+1/s['rate']
            if previous_end is not None and end<=previous_end+0.25/rate:
                s['duplicates']+=1
            else:
                if previous_end is not None and start-previous_end>1.5/rate:
                    s['gap_count']+=1;s['gap_seconds']+=start-previous_end
                s.update(latest=latest,received=now,latency=now-latest,rate=rate)
                s['delays'].append(now-latest)
            # Coverage uses exact packet intervals; plotting is decimated only.
            if end>=now-WINDOW-5 and start<=now+5:
                s['intervals'].append((start,end))
                step=max(1, math.ceil(n/600))
                for i in range(0,n,step): s['points'].append((start+i/rate,float(a[i])))
            while s['intervals'] and s['intervals'][0][1]<now-WINDOW-5:s['intervals'].popleft()
            while s['points'] and s['points'][0][0]<now-WINDOW-5:s['points'].popleft()
    @staticmethod
    def coverage(intervals,now):
        spans=sorted((max(now-WINDOW,a),min(now,b)) for a,b in intervals if b>now-WINDOW and a<now)
        total=0.;last=now-WINDOW
        for a,b in spans:
            if b>max(a,last):total+=b-max(a,last)
            last=max(last,b)
        return min(100.,100*total/WINDOW)
    def snapshot(self, selected='', now=None):
        now=time.time() if now is None else now
        with self.lock:
            rows=[]
            for key,s in self.streams.items():
                age=now-s['latest']; rxage=now-s['received']; status='clock anomaly' if age < -2 else ('fresh' if age<=STALE and rxage<=STALE else 'stale')
                row={k:s[k] for k in ('provider','net','sta','loc','chan','latest','received','latency','packets','gap_count','gap_seconds','duplicates','rate')}
                row.update(key=key,age=age,receive_age=rxage,status=status,coverage=self.coverage(s['intervals'],now),p95_latency=float(np.percentile(s['delays'],95)))
                rows.append(row)
            rows.sort(key=lambda r:(r['status']!='fresh',r['net'],r['sta'],r['key']))
            if selected not in self.streams: selected=rows[0]['key'] if rows else ''
            # Preserve missing intervals in plot; timestamps, not fabricated regular series.
            points=[];rate=None
            if selected:
                s=self.streams[selected];rate=s['rate']
                points=sorted({t:v for t,v in s['points'] if now-WINDOW<=t<=now+2}.items())
            provider_rows={k:dict(v) for k,v in self.providers.items()}
            return {'mode':'demo' if self.demo else 'live acquisition','now':now,'stations':list(self.stations.values()),'providers':provider_rows,'streams':rows,'selected':selected,'points':points,'plot_rate':rate,'fresh_stations':len({(r['net'],r['sta']) for r in rows if r['status']=='fresh'}),'window':WINDOW,'detection':self.engine.snapshot(now)}

def load():
    with (ROOT/'stations.csv').open(encoding='utf-8-sig',newline='') as f:
        stations={(r['network'],r['station']):{'net':r['network'],'sta':r['station'],'country':r['catalogue_country'],'lat':float(r['latitude']),'lon':float(r['longitude'])} for r in csv.DictReader(f) if r['within_300km'].lower()=='true'}
    cfg=json.loads((ROOT/'config.json').read_text())
    internal=os.environ.get('NSMC_SEEDLINK','').strip()
    if internal:
        for p in cfg['providers']:
            if p['name']=='NSMC internal':p.update(host=internal,enabled=True)
    return stations,cfg

def worker(store,p,stop):
    name=p['name']; selected=[(n,s) for n,s in store.stations if n in p.get('networks',[]) or '*' in p.get('networks',[])]
    if not selected:store.provider(name,'disabled','No matching stations');return
    try: from obspy.clients.seedlink.easyseedlink import EasySeedLinkClient
    except ImportError:store.provider(name,'error','ObsPy not installed. Run pip install -r requirements.txt');return
    backoff=5
    while not stop.is_set():
        client=None
        try:
            store.provider(name,'connecting',f'{len(selected)} candidate stations')
            def on_data(tr):
                st=tr.stats
                store.ingest(name,st.network,st.station,st.location,st.channel,float(st.starttime.timestamp),float(st.sampling_rate),tr.data)
            # ObsPy 1.5.x may compare a numeric network timeout with None
            # during connect(). Configure the connection before opening it.
            client=EasySeedLinkClient(p['host'], autoconnect=False)
            client.conn.timeout=60.0
            client.conn.set_net_timeout(60)
            client.on_data=on_data
            client.connect()
            # Prefer the upstream's advertised station list when standard v3 XML is available.
            # An unrecognized response is not interpreted as an empty inventory.
            wanted=selected
            try:
                root=ET.fromstring(client.get_info('STATIONS'))
                offered={(e.get('network'),e.get('name')) for e in root.iter() if e.tag.split('}')[-1].lower()=='station' and e.get('network') and e.get('name')}
                if offered: wanted=[pair for pair in selected if pair in offered]
            except ET.ParseError:
                # Nonstandard XML: fall back to the explicit candidate list.
                pass
            if not wanted:
                store.provider(name,'no matching stations','No candidate in advertised station inventory')
                stop.wait(60)
                continue
            for net,sta in wanted:client.select_stream(net,sta,p.get('phase_selector','???') if store.engine.phase else p.get('selector','??Z'))
            store.provider(name,'subscribed','Awaiting waveform packets; subscriptions are not proof of availability')
            client.run()
            if not stop.is_set():store.provider(name,'retrying','Stream ended')
        except Exception as e:store.provider(name,'retrying',type(e).__name__ if name=='NSMC internal' else f'{type(e).__name__}: {e}')
        finally:
            if client is not None:
                try:client.close()
                except Exception:pass
        stop.wait(backoff);backoff=min(60,backoff*2)

def demo_worker(store,stop):
    subset=list(store.stations)[:8]; rate=50.;rng=np.random.default_rng(42);base=math.floor(time.time())-2;step=0
    while not stop.is_set():
        now=time.time();start=base+step;t=np.arange(50)/rate+step
        for i,(net,sta) in enumerate(subset):
            onset=20+i*1.5; age=(t-onset)%55; env=np.where(age<5,np.exp(-age/2),0); env=np.where(t>=onset,env,0)
            for j,c in enumerate('ZNE' if store.engine.phase else 'Z'):
                data=rng.normal(0,30,len(t))+env*450*np.sin(2*np.pi*(4+j)*t)
                store.ingest('SYNTHETIC',net,sta,'00','BH'+c,start,rate,data,now)
        step+=1;stop.wait(max(0,base+step+2-time.time()))

def create_app(demo=False,start_workers=True,phase=False):
    stations,cfg=load();providers=[{'name':'SYNTHETIC','host':'local generated samples'}] if demo else [p for p in cfg['providers'] if p.get('enabled',True)]
    store=Store(stations,providers,demo,cfg.get('detector'),phase);stop=threading.Event()
    @asynccontextmanager
    async def lifespan(app):
        if start_workers:
            if phase:threading.Thread(target=phase_worker,args=(store.engine,stop,cfg.get('phasenet_model','geofon')),daemon=True).start()
            if demo:threading.Thread(target=demo_worker,args=(store,stop),daemon=True).start()
            else:
                for p in providers:threading.Thread(target=worker,args=(store,p,stop),daemon=True).start()
        yield
        stop.set()
    app=FastAPI(title='RapidAlert cloud research monitoring',lifespan=lifespan);app.state.store=store
    origins={x.strip().rstrip('/') for x in os.environ.get('ALLOWED_ORIGINS','').split(',') if x.strip()}
    active=0
    @app.get('/healthz')
    def health():return {'ok':True,'mode':'demo' if demo else 'live','note':'Process health only, not upstream availability'}
    @app.get('/config.js')
    def config_js():return FileResponse(ROOT/'config.js',media_type='application/javascript')
    @app.get('/')
    def index():return FileResponse(ROOT/'index.html')
    @app.get('/simulation.html')
    @app.get('/simulation')
    def simulation():return FileResponse(ROOT/'simulation.html')
    @app.get('/api/status')
    def status():
        data=store.snapshot();data.pop('points');return data
    @app.get('/api/picks.csv')
    def picks_csv():
        import io
        from fastapi.responses import Response
        f=io.StringIO();fields=['method','stream','station','time','reported','delay','score','phase'];w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        with store.engine.lock:w.writerows(store.engine.picks)
        return Response(f.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="rapidalert_picks.csv"'})
    @app.websocket('/ws')
    async def ws(websocket:WebSocket):
        nonlocal active
        origin=websocket.headers.get('origin')
        host=websocket.headers.get('host','')
        # Cross-origin browser sessions must match the configured Netlify origin.
        if origin and origin not in origins and origin not in {'https://'+host,'http://'+host}:
            await websocket.close(code=1008);return
        if active>=20:
            await websocket.close(code=1013);return
        await websocket.accept();active+=1
        selected=websocket.query_params.get('stream','')
        try:
            while True:
                data=await asyncio.to_thread(store.snapshot,selected)
                # Bound per-viewer bandwidth; raw detection and coverage are unaffected.
                pts=data['points']
                if len(pts)>3000:
                    step=math.ceil(len(pts)/3000);data['points']=pts[::step]
                    if data['plot_rate']:data['plot_rate']/=step
                await asyncio.wait_for(websocket.send_json(data),timeout=10)
                await asyncio.sleep(1)
        except (WebSocketDisconnect,RuntimeError,asyncio.TimeoutError):pass
        finally:active-=1
    return app

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--demo',action='store_true',help='Synthetic waveforms only; no external connections');parser.add_argument('--phasenet',action='store_true',default=os.environ.get('PHASENET','0')=='1',help='Experimental three-component PhaseNet comparison');parser.add_argument('--port',type=int,default=int(os.environ.get('PORT','8000')));parser.add_argument('--host',default=os.environ.get('HOST','0.0.0.0' if os.environ.get('PORT') else '127.0.0.1'));args=parser.parse_args()
    uvicorn.run(create_app(args.demo,phase=args.phasenet),host=args.host,port=args.port)

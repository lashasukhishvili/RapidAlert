import os,sys,types,threading,time,unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from server import create_app,worker,Store,load
class CloudTests(unittest.TestCase):
    def test_cross_origin(self):
        with patch.dict(os.environ,{'ALLOWED_ORIGINS':'https://rapidalert-example.netlify.app'}):
            app=create_app(start_workers=False)
        with TestClient(app) as c:
            self.assertEqual(c.get('/healthz').json()['mode'],'live')
            self.assertEqual(c.get('/config.js').status_code,200)
            with c.websocket_connect('/ws',headers={'Origin':'https://rapidalert-example.netlify.app'}) as ws:
                s=ws.receive_json();self.assertEqual(s['mode'],'live acquisition');self.assertEqual(s['fresh_stations'],0);self.assertEqual(s['points'],[])
            with self.assertRaises(WebSocketDisconnect):
                with c.websocket_connect('/ws',headers={'Origin':'https://not-allowed.example'}):pass
    def test_mock_seedlink(self):
        stations,_=load();net,sta=next(iter(stations));provider={'name':'mock','host':'mock:18000','networks':[net],'selector':'??Z'};store=Store(stations,[provider]);stop=threading.Event();subscriptions=[]
        class MockClient:
            def __init__(self,host,autoconnect=True):
                if autoconnect:raise AssertionError('must configure before connecting')
                self.conn=types.SimpleNamespace(timeout=None,set_net_timeout=lambda n:setattr(self.conn,'netto',n))
                self.connected=False
            def connect(self):
                if self.conn.timeout!=60.0 or self.conn.netto!=60:raise AssertionError('numeric timeout required')
                self.connected=True
            def get_info(self,_):
                assert self.connected
                return f'<seedlink><station network="{net}" name="{sta}"/></seedlink>'
            def select_stream(self,*args):subscriptions.append(args)
            def run(self):
                self.on_data(types.SimpleNamespace(stats=types.SimpleNamespace(network=net,station=sta,location='00',channel='BHZ',starttime=types.SimpleNamespace(timestamp=time.time()-2),sampling_rate=50),data=[1,2,3]*16));stop.set()
            def close(self):pass
        mod=types.ModuleType('obspy.clients.seedlink.easyseedlink');mod.EasySeedLinkClient=MockClient
        with patch.dict(sys.modules,{'obspy.clients.seedlink.easyseedlink':mod}):worker(store,provider,stop)
        self.assertEqual(subscriptions,[(net,sta,'??Z')]);self.assertEqual(store.snapshot()['fresh_stations'],1)
    def test_internal_host_redaction(self):
        with patch.dict(os.environ,{'NSMC_SEEDLINK':'internal.example:18000'}):
            stations,cfg=load();p=next(p for p in cfg['providers'] if p['name']=='NSMC internal');self.assertTrue(p['enabled']);self.assertEqual(Store(stations,[p]).snapshot()['providers'][p['name']]['host'],'private feed')
if __name__=='__main__':unittest.main()

import unittest
from fastapi.testclient import TestClient
from server import create_app,Store,load
class Tests(unittest.TestCase):
    def setUp(self):
        self.stations,_=load();self.net,self.sta=next(iter(self.stations));self.s=Store(self.stations,[{'name':'test','host':'mock'},{'name':'second','host':'mock'}])
    def add(self,start,now,provider='test'):
        self.s.ingest(provider,self.net,self.sta,'00','BHZ',start,10,[1]*10,now)
    def test_health(self):
        self.add(90,100);self.add(91,100);self.add(94,100);self.add(94,100);self.add(94,100,'second')
        snap=self.s.snapshot(now=100);r=next(x for x in snap['streams'] if x['provider']=='test')
        self.assertEqual(snap['fresh_stations'],1);self.assertEqual(r['gap_count'],1);self.assertEqual(r['duplicates'],1);self.assertAlmostEqual(r['coverage'],5.0);self.assertAlmostEqual(r['age'],5.1);self.assertEqual(self.s.snapshot(now=140)['fresh_stations'],0)
    def test_clock(self):
        self.add(110,100);self.assertEqual(self.s.snapshot(now=100)['streams'][0]['status'],'clock anomaly')
    def test_api_ws(self):
        app=create_app(demo=True,start_workers=False)
        app.state.store.ingest('SYNTHETIC',self.net,self.sta,'00','BHZ',__import__('time').time()-2,10,[1,2,3])
        with TestClient(app) as c:
            self.assertEqual(c.get('/').status_code,200);self.assertEqual(c.get('/simulation').status_code,200);self.assertEqual(c.get('/api/status').json()['fresh_stations'],1)
            with c.websocket_connect('/ws') as ws:
                data=ws.receive_json();self.assertEqual(data['mode'],'demo');self.assertEqual(len(data['points']),3)
if __name__=='__main__':unittest.main()

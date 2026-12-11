import unittest, numpy as np
from detectors import Engine, STALTA, DEFAULTS, Raw
from server import create_app
from fastapi.testclient import TestClient
class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.rate=50;self.rng=np.random.default_rng(13);self.e=Engine();self.t=1000
    def push(self,e,start,data,channel='BHZ',now=None):
        e.add('test','GO','AAA','00',channel,start,self.rate,data,start+(len(data)-1)/self.rate+1 if now is None else now)
    def signal(self):
        t=np.arange(25*self.rate)/self.rate;return self.rng.normal(0,1,len(t))+np.where(t>=15,25*np.sin(2*np.pi*5*t)*np.exp(-np.maximum(t-15,0)/2),0)
    def test_trigger_packet_invariance(self):
        a=self.signal();d=STALTA(DEFAULTS);allp=d.process(self.t,self.rate,a);d2=STALTA(DEFAULTS);p=[]
        for i in range(0,len(a),37):p+=d2.process(self.t+i/self.rate,self.rate,a[i:i+37])
        self.assertEqual(len(allp),1);self.assertEqual(len(p),1);self.assertAlmostEqual(p[0][0],allp[0][0],places=5);self.assertLess(abs(p[0][0]-1015),.3)
    def test_noise_gap_duplicate(self):
        a=self.signal();d=STALTA(DEFAULTS)
        self.assertFalse(d.process(1000,50,a[:700]));self.assertFalse(d.process(1000,50,a[:700]));self.assertFalse(d.process(1030,50,a[700:]));self.assertEqual(d.resets,2)
        d=STALTA(DEFAULTS);noise=self.rng.normal(0,1,3000);self.assertFalse(d.process(0,50,noise))
    def test_stale_and_future(self):
        a=self.signal();self.push(self.e,1000,a,now=2000);self.push(self.e,1000,a,now=900);self.assertEqual(len(self.e.picks),0);self.assertFalse(self.e.detectors)
    def test_overlap(self):
        a=self.signal();d=STALTA(DEFAULTS);p=d.process(1000,50,a[:750]);p+=d.process(1014,50,a[700:]);self.assertEqual(len(p),1);self.assertEqual(d.resets,1)
    def test_3c_window(self):
        e=Engine(phase=True);a=self.rng.normal(0,1,50)
        for i in range(40):
            for c in 'ZN':self.push(e,1000+i,a,'BH'+c)
        self.assertFalse(e.windows(1041))
        for i in range(40):self.push(e,1000+i,a,'BHE')
        jobs=e.windows(1041);self.assertEqual(len(jobs),1);self.assertEqual(len(jobs[0][4]),3);self.assertEqual(len(jobs[0][4][0]),1750);self.assertFalse(e.windows(1041))
    def test_comparison(self):
        k='test|GO.AAA.00.BHZ';self.e.record('STA/LTA',k,100,101,4,'unclassified onset');self.e.record('PhaseNet',k,100.2,105,.9,'P');self.e.record('PhaseNet',k,100.3,106,.9,'P');self.e.record('PhaseNet',k,101,106,.8,'S');s=self.e.snapshot(110);self.assertEqual(s['totals']['PhaseNet'],2);self.assertEqual(len(s['matches']),1);self.assertAlmostEqual(s['matches'][0]['offset'],-.2)
    def test_csv_and_ws(self):
        app=create_app(demo=True,start_workers=False);app.state.store.engine.record('STA/LTA','SYNTHETIC|GO.AAA.00.BHZ',100,101,4,'unclassified onset')
        with TestClient(app) as c:
            self.assertIn('unclassified onset',c.get('/api/picks.csv').text)
            with c.websocket_connect('/ws') as w:self.assertEqual(w.receive_json()['detection']['totals']['STA/LTA'],1)
if __name__=='__main__':unittest.main()

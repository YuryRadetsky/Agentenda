import unittest
from agentdesk.system_stats import mac_memory,linux_memory,cpu_delta,cpu_breakdown,parse_swap,SystemMonitor,UnknownProbe

VM='''Mach Virtual Memory Statistics: (page size of 16384 bytes)\nAnonymous pages: 600000.\nPages wired down: 340000.\nPages occupied by compressor: 180000.\n'''

class SystemStatsTests(unittest.TestCase):
    def test_mac_memory_resident_estimate_and_unavailable(self):
        r=mac_memory(24*1024**3,VM,'System-wide memory free percentage: 64%');self.assertEqual(r['used_bytes'],1120000*16384);self.assertEqual(r['memory_available_percent'],64);self.assertEqual(r['memory_method'],'macos_resident_estimate')
        missing=mac_memory(24*1024**3,'','');self.assertIsNone(missing['used_bytes']);self.assertIsNone(missing['memory_available_percent'])
        self.assertIsNone(mac_memory(1,VM,'')['used_bytes'])
    def test_linux_memory_and_unknown(self):
        r=linux_memory('MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\n');self.assertEqual(r['used_percent'],25);self.assertEqual(r['memory_available_percent'],75);self.assertIsNone(linux_memory('MemTotal: 10 kB')['used_bytes'])
    def test_cpu_uses_interval_not_lifetime_and_wrap(self):
        self.assertIsNone(cpu_delta(None,(100,60)));self.assertEqual(cpu_delta((100,60),(200,140)),20);self.assertEqual(cpu_delta((2**32-10,2**32-5),(10,5),2**32),50);self.assertIsNone(cpu_delta((200,100),(200,100)));self.assertIsNone(cpu_delta((100,60),(200,180)))
    def test_snapshot_stale_and_temperature_unavailable(self):
        class Probe(UnknownProbe):
            def __init__(self):self.n=0
            def cpu(self):self.n+=100;return self.n,self.n//2
            def thermal(self):return 'fair'
        t=[0];m=SystemMonitor(Probe(),clock=lambda:t[0]);self.assertTrue(m.snapshot()['stale']);m.sample();t[0]=5;r=m.sample();self.assertEqual(r['cpu_percent'],50);self.assertEqual(r['thermal_state'],'fair');self.assertIsNone(r['cpu_temperature_c']);t[0]=25;self.assertTrue(m.snapshot()['stale'])

    def test_cpu_breakdown_and_swap(self):
        r=cpu_breakdown((100,100,100,0),(172,128,100,0));self.assertEqual(r,{'user_percent':72.0,'system_percent':28.0,'idle_percent':0.0,'cpu_percent':100.0})
        r=cpu_breakdown((2**32-10,100,200,0),(10,110,210,0));self.assertEqual(r['cpu_percent'],75.0)
        self.assertEqual(parse_swap('total = 12288.00M used = 10813.62M free = 1474.38M'),round(10813.62*1024**2));self.assertIsNone(parse_swap('missing'))

    def test_disabled_does_not_collect_or_expose_metrics(self):
        class Probe(UnknownProbe):
            def __init__(self):self.calls=0
            def cpu(self):self.calls+=1;return self.calls*100,self.calls*50
        p=Probe();m=SystemMonitor(p,enabled=False)
        self.assertEqual(m.sample(),{'enabled':False});self.assertEqual(p.calls,0);self.assertEqual(m.snapshot(),{'enabled':False})
        m.set_enabled(True);m.sample();self.assertEqual(p.calls,1);self.assertTrue(m.snapshot()['enabled']);m.set_enabled(False);self.assertEqual(m.snapshot(),{'enabled':False});m.sample();self.assertEqual(p.calls,1)
    def test_disabled_worker_can_stop(self):
        m=SystemMonitor(UnknownProbe(),enabled=False);m.start();m.stop();self.assertFalse(m.thread.is_alive())

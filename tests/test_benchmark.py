import unittest
from agentdesk.benchmark import grade, OPTIMUM


class PairedBenchmark(unittest.TestCase):
    def test_exact_results(self):
        self.assertEqual(OPTIMUM,19)
        for key,text in [('assignment','{"jobs":[3,1,2,6,4,5],"cost":19}'),
                         ('events','{"ok":2,"tokens":160,"failed":2}'),
                         ('buttons','Retry\nCancel\nOpen Report')]:
            self.assertEqual(grade(key,text),[True]*4)

    def test_infeasible_at_optimal_cost(self):
        self.assertEqual(grade('assignment','{"jobs":[1,3,2,6,4,5],"cost":19}'),[True,False,True,False])
        self.assertEqual(grade('assignment','{"jobs":[1,1]}'),[False]*4)
        self.assertEqual(grade('events','{"ok":0,"ok":2,"tokens":160,"failed":2}'),[False]*4)
        self.assertEqual(grade('events','{"ok":2,"tokens":140,"failed":2}'),[True,True,False,True])

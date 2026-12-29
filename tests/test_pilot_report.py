from io import StringIO
from unittest import TestCase
from scripts.pilot_report import HEADER, report


class PilotTests(TestCase):
    def read(self, rows):
        return report(StringIO(','.join(HEADER)+'\n'+rows))

    def test_equal_weight_and_failure(self):
        r=self.read('a,1,10,5,1,none\na,2,10,5,1,none\nb,1,10,12,1,approval\nc,1,10,1,0,quality')
        self.assertEqual(r['median_developer_saving_pct'],15)
        self.assertEqual(r['minutes_saved_accepted'],8)
        self.assertEqual(r['failed'],1)
        self.assertEqual(r['participants'],3)

    def test_empty_and_invalid(self):
        self.assertIsNone(self.read('')['median_developer_saving_pct'])
        for rows in ('a,1,10,5,1,none\n'*2,'a,1,0,5,1,none','a,1,nan,5,1,none'):
            self.assertRaises(ValueError,self.read,rows)

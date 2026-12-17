import sys, unittest, sqlite3, tempfile, json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
from ipo_integrity import *

class IntegrityTests(unittest.TestCase):
    def test_changed_schema_never_price_as_gmp(self):
        self.assertIsNone(gmp_table_quote([['IPO NAME','PRICE BAND','DATE'],['Appl Containers','₹819','17 Dec']], 'Appl Containers',819))
    def test_explicit_headers(self):
        self.assertEqual(gmp_table_quote([['IPO Name','Status','Issue Price (₹)','GMP (₹)','GMP %'],['Carlsberg India','Open','425','+90','21.18%']],'Carlsberg India',425),(90,21.18))
    def test_missing_and_zero_distinct(self):
        h=['IPO Name','Issue Price','GMP']
        self.assertIsNone(gmp_table_quote([h,['A','100','—']],'A',100))
        self.assertEqual(gmp_table_quote([h,['A','100','0']],'A',100),(0,0))
    def test_wrong_price_and_ambiguous(self):
        h=['IPO Name','Issue Price','GMP']
        self.assertIsNone(gmp_table_quote([h,['A','99','10']],'A',100))
        self.assertIsNone(gmp_table_quote([h,['A','100','10'],['A','100','20']],'A',100))
    def test_live_suppression(self):
        r=suppress_live_gmp({'gmp_value':819,'gmp_gain_pct':100,'gmp_trends':[{'gain':'100%'}]})
        self.assertIsNone(r['gmp_gain_pct']); self.assertEqual(r['gmp_trends'],[])
    def test_public_export(self):
        result=public_export({'records':[{'name':'A','gmp_gain_pct':100,'recommendation':{'action':'STRONG SUBSCRIBE'},'total_x':3,'raw':{'greyMarketPremium':{}}}]})
        self.assertEqual(result,{'records':[{'name':'A','total_x':3}]})
    def test_mainboard(self):
        self.assertEqual(application_from_lot('MAINBOARD',425,35,'2026-12-17')['application_amount'],14875)
    def test_sme(self):
        self.assertEqual(application_from_lot('SME',120,1200,'2026-12-17')['application_shares'],2400)
        self.assertIsNone(application_from_lot('SME',120,100,'2026-12-17'))
        self.assertIsNone(application_from_lot('SME',120,1200,'2025-07-02'))
    def test_unknown(self):
        self.assertIsNone(application_from_lot('REIT',100,10,'2026-12-17'))
        self.assertIsNone(application_from_lot('SME',100,1200,None))
    def test_demand_freshness(self):
        r={'total_x':12,'subscription_validation':{'complete':True,'age_minutes':10}}
        self.assertEqual(live_demand(r),'10x+ TOTAL DEMAND')
        r['subscription_validation']['age_minutes']=60
        self.assertEqual(live_demand(r),'DATA PENDING')
    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'test.db'
            with sqlite3.connect(p) as c:
                c.execute('CREATE TABLE snapshots(symbol,name,ipo_type,start_date,listing_date,price_high,raw_json,fetched_at_utc)')
                c.execute('INSERT INTO snapshots VALUES(?,?,?,?,?,?,?,?)',('FIBE','Social Worth Technologies','MAINBOARD','2026-12-10','2026-12-17',179,json.dumps({'lotSize':'83 Shares'}),'2026-12-10'))
            r={'symbol':'FIBE','name':'Social Worth Technologies','ipo_type':'MAINBOARD','listing_date':'2026-12-17','issue_price':179}
            self.assertEqual(snapshot_application(r,[p])['application_amount'],14857)
            r['listing_date']='2026-12-18'; self.assertIsNone(snapshot_application(r,[p]))
    def test_detail_identity_and_amount(self):
        html='<h1>Carlsberg India IPO Details</h1><table><tr><td>Price Band</td><td>₹404 - ₹425</td></tr><tr><td>Listing Date</td><td>24 Dec 2026</td></tr></table><table><tr><th>Application</th><th>Lots</th><th>Shares</th><th>Amount</th></tr><tr><td>Individual investors (Retail) (Min)</td><td>1</td><td>35</td><td>₹14,875</td></tr></table>'
        r={'name':'Carlsberg India','listing_date':'2026-12-24','issue_price':425}
        self.assertEqual(application_from_detail(html,r)['application_shares'],35)
        r['name']='Different'; self.assertIsNone(application_from_detail(html,r))

if __name__=='__main__': unittest.main()

"""Verify independent semantic review, reproducibility and the delivered dataset contract."""
import hashlib,json,sys,tempfile,unittest,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from biz.csv_import import read_archive
from biz.prepare_data import prepare
from biz.data_quality import review,index,metric_value
from cmn.dates import billable_days,intended_local_to_utc
from cmn.paths import RAW_DATA,PREPARED_CSV,DEFAULT_DB
from cmn.accounts import migrate
from dal.database import connect
from biz.knowledge.base import export_bundle

def zip_members(path):
 """Member names and uncompressed bytes; compressed bytes vary with the zlib build."""
 with zipfile.ZipFile(path) as z:return {i.filename:(i.date_time,z.read(i)) for i in z.infolist()}

class PreparedDatasetTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.raw,_=read_archive(RAW_DATA/'RetailMesh_CSV_Files.zip');cls.prepared,_=read_archive(PREPARED_CSV)
  # The delivered database is generated on first start (quickstart / src/main.py); rebuild it here the same way.
  from biz.reviewed_database import build_reviewed_database
  cls.tmp=tempfile.TemporaryDirectory();cls.db=Path(cls.tmp.name)/'retail_mesh.db';build_reviewed_database(cls.db)
 @classmethod
 def tearDownClass(cls):cls.tmp.cleanup()
 def test_raw_findings_remain_visible_and_prepared_semantics_pass(self):
  raw=review(self.raw);after=review(self.prepared)
  self.assertEqual(raw['source_rows'],559);self.assertEqual(raw['counts']['error'],23);self.assertEqual(after['source_rows'],574);self.assertEqual(after['issues'],[])
 def test_archive_is_reproducible_and_raw_is_unchanged(self):
  original=RAW_DATA/'RetailMesh_CSV_Files.zip';before=hashlib.sha256(original.read_bytes()).hexdigest()
  with tempfile.TemporaryDirectory() as temp:
   output=Path(temp)/'reviewed.zip';rows,log=prepare(original,output)
   self.assertEqual(rows,self.prepared);self.assertEqual(zip_members(output),zip_members(PREPARED_CSV));self.assertEqual(len(log['changes']),277)
  self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),before)
 def test_all_measurements_reconcile_owning_completed_activities(self):
  d=index(self.prepared);self.assertEqual(len(self.prepared['PerformanceMeasurement']),105)
  from decimal import Decimal
  for measurement in self.prepared['PerformanceMeasurement']:
   self.assertEqual(Decimal(measurement['MeasuredValue']),metric_value(d,measurement),measurement['Id'])
 def test_declined_identity_evidence_is_not_forged_verified(self):
  outcomes={r['Id']:r['Result'] for r in self.prepared['EventEvaluation']};self.assertEqual(outcomes,{'1':'Qualified','2':'Qualified','3':'Qualified','4':'Rejected','5':'Rejected'})
  for row in self.prepared['EventEvaluationIdentity']:self.assertEqual(row['VerificationOutcomeUsed'],'Verified')
 def test_extracted_csv_folder_matches_reviewed_archive(self):
  folder=ROOT/'data/preprocessed/csv'
  with zipfile.ZipFile(PREPARED_CSV) as z:members={Path(i.filename).name:z.read(i) for i in z.infolist() if i.filename.endswith('.csv')}
  self.assertEqual(sorted(members),sorted(p.name for p in folder.glob('*.csv')))
  for name,payload in members.items():self.assertEqual((folder/name).read_bytes(),payload,name)
 def test_bc_permanent_utc_minus_7_from_november_2026(self):
  # Pinned tzdata 2026.x: British Columbia stays on UTC-7 after 2026-11-01 (no return to PST).
  from cmn.dates import BUSINESS_ZONE
  import tzdata;self.assertTrue(tzdata.__version__.startswith('2026'),tzdata.__version__)
  self.assertEqual(intended_local_to_utc('2026-11-01T09:00:00Z'),'2026-11-01T16:00:00Z')
  self.assertEqual(intended_local_to_utc('2026-12-15T09:00:00Z'),'2026-12-15T16:00:00Z')
  activity=next(r for r in self.prepared['VehicleActivity'] if r['OfficialActivityReference']=='IFR-REN-2026-011')
  self.assertEqual(activity['StartedAt'],'2026-11-01T16:00:00Z')
 def test_ceiling_days_and_vancouver_dst_are_explicit(self):
  self.assertEqual(billable_days('2026-07-01T12:00:00Z','2026-07-02T12:00:01Z'),2)
  self.assertEqual(intended_local_to_utc('2026-07-01T09:00:00Z'),'2026-07-01T16:00:00Z')
  self.assertEqual(intended_local_to_utc('2026-01-01T09:00:00Z'),'2026-01-01T17:00:00Z')
 def test_delivered_database_is_clean_and_foreign_keys_hold(self):
  c=connect(self.db)
  try:
   self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[]);self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')
   self.assertEqual(c.execute('SELECT COUNT(*) FROM ImportedRecord').fetchone()[0],574);self.assertEqual(c.execute('SELECT COUNT(*) FROM AppUser').fetchone()[0],0)
   self.assertEqual(c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0],56)
  finally:c.close()
 def test_company_exports_are_valid_without_engine_runs(self):
  c=connect(self.db)
  try:
   self.assertEqual(c.execute('SELECT COUNT(*) FROM IncentiveRun').fetchone()[0],0)
   import io
   for cid in (1,2):
    with zipfile.ZipFile(io.BytesIO(export_bundle(c,cid,{'Role':'CompanyAdmin','ProviderId':None}))) as archive:
     self.assertIn('manifest.json',archive.namelist());self.assertIn('records.jsonld',archive.namelist())
  finally:c.close()
 def test_required_submission_directories_and_entrypoint_exist(self):
  for name in ('data/raw','data/preprocessed','src/libs','src/cmn','src/ui','src/biz','src/dal/models/er','src/dal/models/relational/sql','src/dal/models/semantic','doc','src/main.py','README.md','requirements.txt','CITATION.cff','LICENSE'):self.assertTrue((ROOT/name).exists(),name)

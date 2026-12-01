"""Build a new clean demo DB. Refuse to overwrite any existing database."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from cmn.paths import DEFAULT_DB
from biz.reviewed_database import build_reviewed_database
p=argparse.ArgumentParser();p.add_argument('--output',default=str(DEFAULT_DB));p.add_argument('--no-exports',action='store_true',help='do not regenerate the OKF exports and import report');a=p.parse_args()
print(json.dumps(build_reviewed_database(a.output,write_exports=not a.no_exports),indent=2))

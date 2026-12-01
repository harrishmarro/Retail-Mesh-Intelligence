"""Build the reviewed demonstration database from the reviewed CSV archive."""
from pathlib import Path

from cmn.paths import PREPARED_CSV, PREPROCESSED_DATA


def build_reviewed_database(output, write_exports=False):
    """Create a NEW database at ``output`` holding the 574 reviewed records.

    Refuses to overwrite an existing file. With ``write_exports`` the company
    OKF snapshots and import report under data/preprocessed are regenerated too.
    """
    import json
    from biz.csv_import import ingest, read_archive
    from biz.data_quality import review
    from biz.incentives import migrate
    from cmn.accounts import migrate as migrate_accounts
    from dal.database import connect, initialize
    records, _ = read_archive(PREPARED_CSV)
    if review(records)['counts'].get('error'):
        raise ValueError('Resolve semantic errors before building the reviewed database')
    initialize(output, seed=False)
    c = connect(output)
    try:
        migrate(c)
        migrate_accounts(c)
        result = ingest(c, PREPARED_CSV)
        if c.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Foreign key check failed')
        if write_exports:
            from biz.knowledge.base import export_bundle
            folder = PREPROCESSED_DATA / 'knowledge_exports'
            folder.mkdir(exist_ok=True)
            for company in c.execute('SELECT Id FROM ParentCompany ORDER BY Id').fetchall():
                (folder / f"company-{company['Id']}-okf.zip").write_bytes(
                    export_bundle(c, company['Id'], {'Role': 'CompanyAdmin', 'ProviderId': None}))
            (PREPROCESSED_DATA / 'quality' / 'import-result.json').write_text(json.dumps(result, indent=2) + '\n')
        return {
            'database': str(output),
            'companies': c.execute('SELECT COUNT(*) FROM ParentCompany').fetchone()[0],
            'imported_records': sum(result['counts'].values()),
            'tables': c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0],
            'users': c.execute('SELECT COUNT(*) FROM AppUser').fetchone()[0],
        }
    finally:
        c.close()

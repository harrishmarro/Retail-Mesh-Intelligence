"""Exit 0 if the database holds the reviewed dataset, 1 if it is an old fixture database."""
import sqlite3,sys
c=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)
try:n=c.execute('SELECT COUNT(*) FROM ImportedRecord').fetchone()[0]
except sqlite3.Error:n=0
finally:c.close()
sys.exit(0 if n==574 else 1)

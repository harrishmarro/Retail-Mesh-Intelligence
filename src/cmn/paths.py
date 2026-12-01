"""Canonical project locations shared by entry points and layers."""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
RAW_DATA = ROOT / 'data/raw'
PREPROCESSED_DATA = ROOT / 'data/preprocessed'
DEFAULT_DB = PREPROCESSED_DATA / 'retail_mesh.db'
PREPARED_CSV = PREPROCESSED_DATA / 'RetailMesh_Reviewed_CSV_Data.zip'
SQL = ROOT / 'src/dal/models/relational/sql'
SEMANTIC = ROOT / 'src/dal/models/semantic'
ONTOLOGY = SEMANTIC / 'ontology/retail-mesh.ttl'
KG_MAPPING = SEMANTIC / 'mapping/csv-to-rdf.json'
KG_SHAPES = SEMANTIC / 'shapes/knowledge-graph-shapes.ttl'
KG_RULES = SEMANTIC / 'rules'
KG_QUERIES = SEMANTIC / 'queries'
KNOWLEDGE_GRAPH = ROOT / 'data/knowledge_graph'
KG_ASSERTED = KNOWLEDGE_GRAPH / 'retail-mesh-kg.ttl'
KG_INFERRED = KNOWLEDGE_GRAPH / 'retail-mesh-kg-inferred.ttl'
KG_MANIFEST = KNOWLEDGE_GRAPH / 'manifest.json'

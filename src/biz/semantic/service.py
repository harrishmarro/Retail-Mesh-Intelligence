"""Business services over the Retail-Mesh knowledge graph.

The service only talks to a ``TripleStoreDriver`` (dal/semantic), so the same
code runs against the in-process store or an external SPARQL endpoint. It has
no dependency on the relational (SQLite) layer.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

from cmn.paths import KG_ASSERTED, KG_INFERRED, KG_MANIFEST, KNOWLEDGE_GRAPH, ONTOLOGY
from dal.semantic.driver import GRAPH_BASE, LocalTripleStore, TripleStoreDriver
from dal.semantic.repository import QueryRepository

NAMED_GRAPHS = {'ontology': ONTOLOGY, 'asserted': KG_ASSERTED, 'inferred': KG_INFERRED}
PREFIX = 'PREFIX rm: <https://example.org/retail-mesh/vocab#>\n'


def jsonable(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat().replace('+00:00', 'Z')
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


class KnowledgeGraphService:
    def __init__(self, driver: TripleStoreDriver):
        self.driver = driver
        self.queries = QueryRepository(driver)

    # -- lifecycle -----------------------------------------------------
    @classmethod
    def open_local(cls, folder: Path = KNOWLEDGE_GRAPH, include_inferred: bool = True) -> 'KnowledgeGraphService':
        """Load ontology + asserted (+ inferred) Turtle files into named graphs."""
        folder = Path(folder)
        files = {'ontology': ONTOLOGY, 'asserted': folder / KG_ASSERTED.name}
        if include_inferred:
            files['inferred'] = folder / KG_INFERRED.name
        missing = [str(p) for p in files.values() if not p.exists()]
        if missing:
            raise FileNotFoundError('Knowledge graph not built yet; run: python3 src/semantic_main.py build  (missing: '
                                    + ', '.join(missing) + ')')
        store = LocalTripleStore()
        for name, path in files.items():
            store.load(path, name)
        return cls(store)

    @staticmethod
    def push_to(remote: TripleStoreDriver, folder: Path = KNOWLEDGE_GRAPH) -> dict:
        """Upload the built files to another store (e.g. Fuseki) as named graphs."""
        folder = Path(folder)
        files = {'ontology': ONTOLOGY, 'asserted': folder / KG_ASSERTED.name, 'inferred': folder / KG_INFERRED.name}
        return {name: remote.load(path, name) for name, path in files.items()}

    # -- generic -------------------------------------------------------
    def catalogue(self) -> list[dict]:
        return [q.as_dict() for q in self.queries.queries.values()]

    def run(self, name: str, params: dict | None = None):
        result = self.queries.run(name, params)
        return jsonable(result) if not hasattr(result, 'serialize') else result

    def stats(self) -> dict:
        per_graph = self.driver.select(
            'SELECT ?g (COUNT(*) AS ?triples) WHERE { GRAPH ?g { ?s ?p ?o } } GROUP BY ?g ORDER BY ?g')
        classes = self.driver.select(PREFIX + '''SELECT ?class (COUNT(DISTINCT ?s) AS ?instances)
            WHERE { ?s a ?class . FILTER (STRSTARTS(STR(?class), STR(rm:))) } GROUP BY ?class ORDER BY ?class''')
        manifest = json.loads(KG_MANIFEST.read_text()) if KG_MANIFEST.exists() else None
        return jsonable({
            'graphs': {r['g'].removeprefix(GRAPH_BASE): r['triples'] for r in per_graph},
            'classes': {r['class'].split('#')[-1]: r['instances'] for r in classes},
            'manifest': manifest and {k: manifest[k] for k in ('ontology', 'source', 'validation')},
        })

    # -- business questions ---------------------------------------------
    def provider_network(self, company: str | None = None):
        return self.run('provider-network', {'company': company})

    def vehicle_history(self, vin: str):
        return self.run('vehicle-history', {'vin': vin})

    def cross_provider_customers(self):
        return self.run('cross-provider-customers')

    def replacement_journeys(self):
        return self.run('replacement-journeys')

    def explain_awards(self, award: str | None = None):
        return self.run('award-explanation', {'award': award})

    def evaluation_evidence(self, evaluation: str | None = None):
        return self.run('evaluation-evidence', {'evaluation': evaluation})

    def provider_performance(self):
        return self.run('provider-performance')

    def journey_overview(self):
        return self.run('journey-overview')

    def provider_subgraph(self, provider: str):
        return self.queries.run('provider-subgraph', {'provider': provider})

    def describe(self, iri: str):
        return self.queries.run('describe-resource', {'iri': iri})

    def integrity_checks(self) -> list[dict]:
        checks = []
        for q in self.queries.queries.values():
            if q.form == 'ask' and q.expect is not None:
                actual = self.driver.ask(q.text)
                checks.append({'name': q.name, 'title': q.title, 'expected': q.expect, 'actual': actual,
                               'passed': actual == q.expect})
        return checks

    def reasoning_effect(self) -> list[dict]:
        """How many statements per fact type exist only because of reasoning."""
        facts = [
            ('Provider performing each activity', 'rm:performedBy'),
            ('Provider partner of parent company', 'rm:partnerOf'),
            ('Outlet offers capability', 'rm:offersCapability'),
            ('Same customer across providers', 'rm:sameCustomerAs'),
            ('Event award beneficiary', 'rm:beneficiary'),
            ('Evaluation used evidence (prov:used)', '<http://www.w3.org/ns/prov#used>'),
        ]
        rows = []
        for label, predicate in facts:
            counts = {r['g'].removeprefix(GRAPH_BASE): r['n'] for r in self.driver.select(
                PREFIX + f'SELECT ?g (COUNT(*) AS ?n) WHERE {{ GRAPH ?g {{ ?s {predicate} ?o }} }} GROUP BY ?g')}
            rows.append({'fact': label, 'property': predicate, 'asserted': counts.get('asserted', 0),
                         'inferred': counts.get('inferred', 0)})
        types = self.driver.select(PREFIX + '''SELECT (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s a rm:ReplacementRental } }''')
        rows.append({'fact': 'Rental classified as ReplacementRental (defined class)', 'property': 'rdf:type rm:ReplacementRental',
                     'asserted': 0, 'inferred': types[0]['n']})
        return jsonable(rows)

    # -- reproducible demonstration -------------------------------------
    def demonstrate(self) -> dict:
        """Every demo answer, as deterministic JSON (used by `demo` and `demo --check`)."""
        return jsonable({
            'statistics': {k: v for k, v in self.stats().items() if k != 'manifest'},
            'reasoning_effect': self.reasoning_effect(),
            'integrity_checks': self.integrity_checks(),
            'provider_network': self.provider_network(),
            'vehicle_history_SYN00000000000006': self.vehicle_history('SYN00000000000006'),
            'cross_provider_customers': self.cross_provider_customers(),
            'replacement_journeys': self.replacement_journeys(),
            'award_explanations': self.explain_awards(),
            'provider_performance': self.provider_performance(),
            'provider_subgraph_triples_Harbourview': len(self.provider_subgraph('Harbourview Auto Sales Ltd.')),
        })

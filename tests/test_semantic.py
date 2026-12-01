"""Semantic web layer: ontology, knowledge graph build, reasoning, SHACL, queries, driver and endpoint."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from rdflib import OWL, RDF, Graph, Literal, Namespace, URIRef  # noqa: E402

from biz.semantic import builder  # noqa: E402
from biz.semantic.service import KnowledgeGraphService, jsonable  # noqa: E402
from cmn.paths import KG_ASSERTED, KG_INFERRED, KG_MANIFEST, ONTOLOGY  # noqa: E402
from dal.semantic.driver import LocalTripleStore, RemoteSparqlStore, bind_values, query_form  # noqa: E402

RM = Namespace('https://example.org/retail-mesh/vocab#')
ID = Namespace('https://example.org/retail-mesh/id/')


class KnowledgeGraphBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.manifest = builder.build(out_dir=Path(cls.tmp.name))
        cls.asserted = cls.manifest['_graphs']['asserted']
        cls.inferred = cls.manifest['_graphs']['inferred']
        cls.ontology = cls.manifest['_graphs']['ontology']

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_build_is_reproducible_and_matches_committed_graph(self):
        out = Path(self.tmp.name)
        self.assertEqual((out / KG_ASSERTED.name).read_bytes(), KG_ASSERTED.read_bytes())
        self.assertEqual((out / KG_INFERRED.name).read_bytes(), KG_INFERRED.read_bytes())
        committed = json.loads(KG_MANIFEST.read_text())
        self.assertEqual(committed['graphs']['asserted']['sha256'], self.manifest['graphs']['asserted']['sha256'])
        self.assertEqual(committed['graphs']['inferred']['sha256'], self.manifest['graphs']['inferred']['sha256'])

    def test_every_source_row_is_mapped(self):
        self.assertEqual(self.manifest['source']['rows'], 574)
        counts = self.manifest['instances']
        expected = {'Provider': 7, 'ParentCompany': 2, 'VehicleActivity': 35, 'Sale': 10, 'Rental': 11, 'Service': 14,
                    'Vehicle': 21, 'CustomerAccount': 31, 'EventAward': 3, 'PeriodAward': 6, 'PerformanceMeasurement': 105}
        for cls, n in expected.items():
            self.assertEqual(counts[cls], n, cls)

    def test_ontology_is_owl_and_declares_every_term_used(self):
        self.assertIn((URIRef(str(RM)), RDF.type, OWL.Ontology), self.ontology)
        declared = set(self.ontology.subjects(RDF.type, OWL.Class)) | set(self.ontology.subjects(RDF.type, OWL.ObjectProperty)) \
            | set(self.ontology.subjects(RDF.type, OWL.DatatypeProperty))
        used = set()
        for g in (self.asserted, self.inferred):
            used |= {p for p in g.predicates() if str(p).startswith(str(RM))}
            used |= {o for o in g.objects(None, RDF.type) if str(o).startswith(str(RM))}
        self.assertEqual(used - declared, set())

    def test_no_personal_contact_data_is_published(self):
        text = KG_ASSERTED.read_text()
        self.assertNotIn('@', text.replace('@prefix', ''))
        self.assertNotIn('+1-250', text)

    def test_shacl_conforms(self):
        self.assertTrue(self.manifest['validation']['conforms'], self.manifest['_report'][:2000])

    def test_shacl_rejects_broken_records(self):
        cases = {
            'missing legal name': lambda g: g.remove((ID['provider/1'], RM.legalName, None)),
            'duplicate VIN': lambda g: g.set((ID['vehicle/2'], RM.vin, Literal('SYN00000000000001'))),
            'kind disagrees with subtype': lambda g: g.set((ID['activity/1'], RM.activityKind, Literal('Rental'))),
            'points with a currency': lambda g: g.add((next(g.subjects(RM.rewardType, Literal('Points'))), RM.currency, Literal('CAD'))),
            'award from rejected evaluation': lambda g: g.set((ID['event-evaluation/1'], RM.result, Literal('Rejected'))),
        }
        for name, damage in cases.items():
            with self.subTest(name):
                data = Graph()
                for t in self.asserted:
                    data.add(t)
                damage(data)
                rules = builder.apply_rules(data)
                inferred = builder.materialise(self.ontology, data, rules, builder.load_mapping())
                self.assertFalse(builder.validate(data, inferred, self.ontology)['conforms'])

    def test_reasoning_adds_property_chains_and_defined_classes(self):
        g = self.inferred
        self.assertIn((ID['activity/1'], RM.performedBy, ID['provider/1']), g)  # outlet -> operator chain
        self.assertEqual(len(set(g.subjects(RDF.type, RM.ReplacementRental))), 10)
        for award in (ID['event-award/1'], ID['event-award/2'], ID['event-award/3']):
            self.assertEqual(len(set(g.objects(award, RM.beneficiary))), 1)  # chain via the awarded activity

    def test_identity_rule_uses_only_verified_unrevoked_links(self):
        same = set(self.inferred.subject_objects(RM.sameCustomerAs))
        links = {r['Id']: r for r in builder.read_tables()['CustomerIdentityLink']}
        for row in links.values():
            pair = (ID['customer-account/' + row['AccountAId']], ID['customer-account/' + row['AccountBId']])
            direct = row['VerificationStatus'] == 'Verified' and not row['RevokedAt']
            if direct:
                self.assertIn(pair, same)
                self.assertIn(pair[::-1], same)  # symmetric
        # transitivity: closure is consistent
        for a, b in same:
            for c in self.inferred.objects(b, RM.sameCustomerAs):
                if c != a:
                    self.assertIn((a, c), same)


class QueryServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kg = KnowledgeGraphService.open_local()

    def test_journey_overview_reproduces_relational_report(self):
        # Same source as the knowledge graph and the relational database: the reviewed ZIP archive.
        expected = sorted(tuple(r.values()) for r in builder.read_tables()['JourneyOverview'])
        rows = self.kg.journey_overview()
        actual = sorted(tuple('' if v is None else str(v) for v in r.values()) for r in rows)
        self.assertEqual(actual, expected)

    def test_integrity_checks_pass(self):
        checks = self.kg.integrity_checks()
        self.assertEqual(len(checks), 3)
        self.assertTrue(all(c['passed'] for c in checks), checks)

    def test_demo_reproduces_committed_reference(self):
        reference = json.loads((ROOT / 'doc/semantic-web/demo-results.json').read_text())
        self.assertEqual(self.kg.demonstrate(), reference)

    def test_every_named_query_runs(self):
        examples = {'vin': 'SYN00000000000006', 'provider': 'Harbourview Auto Sales Ltd.',
                    'iri': str(ID['event-award/1'])}
        for q in self.kg.queries.queries.values():
            with self.subTest(q.name):
                params = {p.name: examples[p.name] for p in q.params if p.required}
                result = self.kg.queries.run(q.name, params)
                self.assertTrue(len(result) > 0 if not isinstance(result, bool) else True)

    def test_parameters_are_data_not_query_text(self):
        hostile = 'x" } ?s ?p ?o . { "'
        self.assertEqual(self.kg.vehicle_history(hostile), [])
        with self.assertRaises(ValueError):
            self.kg.describe('https://x> } INSERT DATA { <a> <b> <c')
        with self.assertRaises(ValueError):
            self.kg.queries.run('vehicle-history', {})
        with self.assertRaises(ValueError):
            self.kg.queries.run('vehicle-history', {'vin': 'x', 'other': 'y'})

    def test_query_form_rejects_updates(self):
        self.assertEqual(query_form('ASK { ?s ?p ?o }'), 'ask')
        with self.assertRaises(ValueError):
            query_form('INSERT DATA { <a:b> <a:c> <a:d> }')
        self.assertIn('VALUES (?vin)', bind_values('SELECT * WHERE { ?s ?p ?vin }', {'vin': 'a'}))

    def test_semantic_layer_does_not_use_the_relational_layer(self):
        code = ('import sys;sys.path.insert(0,"src");from biz.semantic.service import KnowledgeGraphService;'
                'from biz.semantic import builder;from ui import semantic_api;'
                'KnowledgeGraphService.open_local().stats();'
                'print(sorted(m for m in sys.modules if m in ("sqlite3","dal.database") or m.startswith("biz.knowledge")))')
        out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), '[]')


class EndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.semantic_api import SemanticHandler
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), SemanticHandler)
        cls.server.service = KnowledgeGraphService.open_local()
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.base + path) as r:
            return r.status, r.headers.get('Content-Type'), r.read()

    def test_pages_and_api(self):
        status, kind, body = self.get('/')
        self.assertEqual(status, 200)
        self.assertIn(b'Retail-Mesh Knowledge Graph', body)
        stats = json.loads(self.get('/api/stats')[2])
        self.assertEqual(stats['graphs']['asserted'], 4341)
        result = json.loads(self.get('/api/query/vehicle-history?vin=SYN00000000000006')[2])
        self.assertEqual([r['kind'] for r in result['rows']], ['Sale', 'Service', 'Service'])
        self.assertTrue(self.get('/ontology.ttl')[1].startswith('text/turtle'))

    def test_bad_requests_are_400_not_500(self):
        for path in ('/api/query/nope', '/api/query/vehicle-history', '/sparql?query=SELEC'):
            with self.subTest(path), self.assertRaises(urllib.error.HTTPError) as cm:
                self.get(path)
            self.assertEqual(cm.exception.code, 400)

    def test_sparql_endpoint_is_read_only(self):
        data = b'update=' + urllib.parse.quote('INSERT DATA { <a:b> <a:c> <a:d> }').encode()
        request = urllib.request.Request(self.base + '/sparql', data=data, method='POST',
                                         headers={'Content-Type': 'application/x-www-form-urlencoded'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(request)
        self.assertEqual(cm.exception.code, 403)
        request = urllib.request.Request(self.base + '/sparql', data=b'INSERT DATA { <a:b> <a:c> <a:d> }', method='POST',
                                         headers={'Content-Type': 'application/sparql-query'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(request)
        self.assertEqual(cm.exception.code, 400)

    def test_remote_driver_matches_local_driver(self):
        remote = KnowledgeGraphService(RemoteSparqlStore(self.base + '/sparql'))
        local = self.server.service
        self.assertEqual(jsonable(remote.vehicle_history('SYN00000000000006')), local.vehicle_history('SYN00000000000006'))
        self.assertEqual(remote.integrity_checks(), local.integrity_checks())
        self.assertEqual(len(remote.provider_subgraph('Harbourview Auto Sales Ltd.')),
                         len(local.provider_subgraph('Harbourview Auto Sales Ltd.')))
        with self.assertRaises(ValueError):
            remote.driver.update('INSERT DATA { <a:b> <a:c> <a:d> }')


class LocalStoreTests(unittest.TestCase):
    def test_named_graphs_and_update(self):
        store = LocalTripleStore()
        store.load(ONTOLOGY, 'ontology')
        g = Graph()
        g.add((ID['x'], RDF.type, RM.Rental))
        g.add((ID['x'], RM.replacementFor, ID['y']))
        g.add((ID['y'], RDF.type, RM.Service))
        store.add_graph(g, 'asserted')
        self.assertEqual(store.triple_count('asserted'), 3)
        store.update('PREFIX rm: <https://example.org/retail-mesh/vocab#> INSERT { ?r a rm:ReplacementRental } '
                     'WHERE { ?r rm:replacementFor ?s . ?s a rm:Service }', graph='inferred')
        self.assertEqual(store.triple_count('inferred'), 1)
        self.assertTrue(store.ask('PREFIX rm: <https://example.org/retail-mesh/vocab#> ASK { ?r a rm:ReplacementRental }'))


if __name__ == '__main__':
    unittest.main()

"""HTTP presentation layer for the knowledge graph (read-only, loopback only).

Routes
  GET  /                         Knowledge-graph explorer page (semantic.html)
  GET  /api/stats                Triples per named graph, instances per class
  GET  /api/reasoning            What OWL RL reasoning adds
  GET  /api/integrity            ASK integrity checks with expected answers
  GET  /api/queries              Named query catalogue
  GET  /api/query/<name>?k=v     Run a named query with parameters
  GET  /api/resource?iri=...     All statements about a resource
  GET|POST /sparql               SPARQL 1.1 Protocol query endpoint (no updates)
  GET  /ontology.ttl, /kg/asserted.ttl, /kg/inferred.ttl   Downloads
"""
from __future__ import annotations

import json
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from biz.semantic.service import KnowledgeGraphService, jsonable
from cmn.paths import KG_ASSERTED, KG_INFERRED, ONTOLOGY
from dal.semantic.driver import query_form

PAGE = Path(__file__).with_name('semantic.html')
MAX_QUERY = 20_000
DOWNLOADS = {'/ontology.ttl': ONTOLOGY, '/kg/asserted.ttl': KG_ASSERTED, '/kg/inferred.ttl': KG_INFERRED}


def graph_payload(graph) -> dict:
    turtle = graph.serialize(format='turtle')
    rows = sorted(({'subject': str(s), 'predicate': str(p), 'object': str(o)} for s, p, o in graph),
                  key=lambda r: (r['subject'], r['predicate'], r['object']))
    return {'form': 'construct', 'triples': len(graph), 'rows': rows, 'turtle': turtle}


class SemanticHandler(BaseHTTPRequestHandler):
    server_version = 'RetailMeshKG/1.0'
    service: KnowledgeGraphService  # set on the server by semantic_main.serve

    def log_message(self, fmt, *args):  # keep the demo console readable
        pass

    @property
    def kg(self) -> KnowledgeGraphService:
        return self.server.service

    def send(self, status: int, body: bytes, content_type: str):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def reply(self, payload, status: int = 200):
        self.send(status, json.dumps(jsonable(payload), indent=1).encode(), 'application/json; charset=utf-8')

    def fail(self, status: int, message: str):
        self.reply({'error': message}, status)

    # -- routing -------------------------------------------------------
    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        params = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            if url.path == '/':
                self.send(200, PAGE.read_bytes(), 'text/html; charset=utf-8')
            elif url.path in DOWNLOADS:
                self.send(200, DOWNLOADS[url.path].read_bytes(), 'text/turtle; charset=utf-8')
            elif url.path == '/api/stats':
                self.reply(self.kg.stats())
            elif url.path == '/api/reasoning':
                self.reply(self.kg.reasoning_effect())
            elif url.path == '/api/integrity':
                self.reply(self.kg.integrity_checks())
            elif url.path == '/api/queries':
                self.reply(self.kg.catalogue())
            elif url.path.startswith('/api/query/'):
                self.run_named(url.path.removeprefix('/api/query/'), params)
            elif url.path == '/api/resource':
                self.reply(graph_payload(self.kg.describe(params.get('iri', ''))))
            elif url.path == '/sparql':
                self.sparql(params.get('query', ''))
            else:
                self.fail(404, 'Not found')
        except (KeyError, ValueError) as exc:
            self.fail(400, str(exc).strip('"\''))

    def do_POST(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path != '/sparql':
            return self.fail(405, 'Only /sparql accepts POST; the knowledge graph is read-only over HTTP')
        length = int(self.headers.get('Content-Length') or 0)
        if length > MAX_QUERY * 4:
            return self.fail(413, 'Query too large')
        body = self.rfile.read(length).decode('utf-8')
        kind = (self.headers.get('Content-Type') or '').split(';')[0].strip()
        if kind == 'application/sparql-query':
            query = body
        elif kind == 'application/x-www-form-urlencoded':
            form = urllib.parse.parse_qs(body)
            if 'update' in form:
                return self.fail(403, 'SPARQL Update is not allowed on this endpoint')
            query = form.get('query', [''])[-1]
        else:
            return self.fail(415, 'Use application/sparql-query or application/x-www-form-urlencoded')
        try:
            self.sparql(query)
        except ValueError as exc:
            self.fail(400, str(exc))

    # -- handlers ------------------------------------------------------
    def run_named(self, name: str, params: dict):
        query = self.kg.queries.get(name)
        result = self.kg.queries.run(name, params)
        if query.form == 'select':
            self.reply({'form': 'select', 'columns': _columns(query.text, result), 'rows': result})
        elif query.form == 'ask':
            self.reply({'form': 'ask', 'boolean': result, 'expected': query.expect})
        else:
            self.reply(graph_payload(result))

    def sparql(self, query: str):
        """SPARQL 1.1 Protocol: JSON results for SELECT/ASK, Turtle for CONSTRUCT/DESCRIBE."""
        if not query.strip():
            raise ValueError('Missing query parameter')
        if len(query) > MAX_QUERY:
            raise ValueError('Query too long')
        form = query_form(query)  # rejects updates and syntax errors
        driver = self.kg.driver
        if form in ('construct', 'describe'):
            graph = driver.construct(query)
            return self.send(200, graph.serialize(format='turtle').encode(), 'text/turtle; charset=utf-8')
        if form == 'ask':
            body = {'head': {}, 'boolean': driver.ask(query)}
        else:
            result = driver.dataset.query(query) if hasattr(driver, 'dataset') else None
            if result is None:
                raise ValueError('Endpoint passthrough requires the local store')
            body = json.loads(result.serialize(format='json'))
        self.send(200, json.dumps(body).encode(), 'application/sparql-results+json')


def _columns(text: str, rows: list[dict]) -> list[str]:
    """Projected variables in SELECT order (also when there are no rows)."""
    from rdflib.plugins.sparql import prepareQuery
    return [str(v) for v in prepareQuery(text).algebra['PV']]

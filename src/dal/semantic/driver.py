"""Triple-store drivers for the Retail-Mesh knowledge graph.

Both drivers expose the same interface, so the business layer never knows
which store it talks to:

* ``LocalTripleStore``  - in-process rdflib Dataset. Each loaded file becomes
  a named graph; queries run over their union. Used by default and in tests.
* ``RemoteSparqlStore`` - any SPARQL 1.1 Protocol endpoint (Apache Jena
  Fuseki, GraphDB, Oxigraph server, or this project's own read-only
  ``/sparql`` endpoint). Uses only the standard library.

Select results are returned as lists of ``{variable: python value}`` dicts
(IRIs as ``str``, typed literals converted to int/Decimal/bool/date/datetime),
identical for both drivers.
"""
from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path

from rdflib import BNode, Dataset, Graph, Literal, URIRef
from rdflib.plugins.sparql import prepareQuery

GRAPH_BASE = 'https://example.org/retail-mesh/graph/'
READ_FORMS = {'SelectQuery': 'select', 'AskQuery': 'ask', 'ConstructQuery': 'construct', 'DescribeQuery': 'describe'}


def query_form(query: str) -> str:
    """Parse a SPARQL query and return select/ask/construct/describe.

    Raises ValueError for syntax errors and for SPARQL Update requests, which
    makes this the read-only guard used by the HTTP endpoint.
    """
    try:
        parsed = prepareQuery(query)
    except Exception as exc:  # pyparsing raises several exception types
        raise ValueError(f'Invalid or non-read SPARQL query: {exc}') from None
    return READ_FORMS[parsed.algebra.name]


def to_python(term):
    if term is None:
        return None
    if isinstance(term, (URIRef, BNode)):
        return str(term)
    if isinstance(term, Literal):
        value = term.toPython()
        return value if not isinstance(value, Literal) else str(value)
    return term


def bind_values(query: str, bindings: dict | None) -> str:
    """Append a trailing SPARQL 1.1 VALUES clause binding query parameters.

    Values are serialised with rdflib's N3 escaping, so user input is always
    data and can never alter the query structure.
    """
    if not bindings:
        return query
    names, terms = [], []
    for name, value in bindings.items():
        if not name.isidentifier():
            raise ValueError(f'Invalid parameter name: {name!r}')
        if not isinstance(value, (URIRef, Literal)):
            value = Literal(value)
        names.append('?' + name)
        terms.append(value.n3())
    return f"{query.rstrip()}\nVALUES ({' '.join(names)}) {{ ({' '.join(terms)}) }}\n"


class TripleStoreDriver(ABC):
    """Common interface implemented by every store."""

    @abstractmethod
    def select(self, query: str, bindings: dict | None = None) -> list[dict]: ...

    @abstractmethod
    def ask(self, query: str, bindings: dict | None = None) -> bool: ...

    @abstractmethod
    def construct(self, query: str, bindings: dict | None = None) -> Graph:
        """Run CONSTRUCT or DESCRIBE and return the resulting graph."""

    @abstractmethod
    def update(self, update: str) -> None: ...

    @abstractmethod
    def load(self, path: str | Path, graph: str) -> int:
        """Load an RDF file into the named graph ``graph``; return triples added."""

    @abstractmethod
    def triple_count(self, graph: str | None = None) -> int: ...

    def query(self, query: str, bindings: dict | None = None):
        """Dispatch on the query form; returns rows, bool or Graph."""
        form = query_form(bind_values(query, bindings))
        if form == 'select':
            return self.select(query, bindings)
        if form == 'ask':
            return self.ask(query, bindings)
        return self.construct(query, bindings)

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class LocalTripleStore(TripleStoreDriver):
    """In-process store: rdflib Dataset with one named graph per loaded file."""

    def __init__(self):
        self.dataset = Dataset(default_union=True)
        self._lock = threading.RLock()

    def graph_iri(self, name: str) -> URIRef:
        return URIRef(name if ':' in name else GRAPH_BASE + name)

    def _run(self, query, bindings):
        with self._lock:
            return self.dataset.query(bind_values(query, bindings))

    def select(self, query, bindings=None):
        result = self._run(query, bindings)
        names = [str(v) for v in result.vars]
        return [{n: to_python(row[i]) for i, n in enumerate(names)} for row in result]

    def ask(self, query, bindings=None):
        return bool(self._run(query, bindings).askAnswer)

    def construct(self, query, bindings=None):
        graph = Graph()
        for prefix, ns in self.dataset.namespaces():
            graph.bind(prefix, ns, override=False)
        for triple in self._run(query, bindings):
            graph.add(triple)
        return graph

    def update(self, update, graph: str = 'inferred'):
        """Run SPARQL Update. INSERTs without GRAPH go to the given named graph."""
        with self._lock:
            target = self.dataset.graph(self.graph_iri(graph))
            # Evaluate the WHERE part over the union, write the result into target.
            union = self.dataset
            from rdflib.plugins.sparql.processor import prepareUpdate
            prepared = prepareUpdate(update)
            before = len(union)
            scratch = Graph()
            for triple in union.triples((None, None, None)):
                scratch.add(triple)
            scratch.update(prepared)
            for triple in scratch:
                if triple not in union:
                    target.add(triple)
            return len(union) - before

    def load(self, path, graph):
        with self._lock:
            target = self.dataset.graph(self.graph_iri(graph))
            before = len(target)
            target.parse(str(path))
            for prefix, ns in target.namespaces():
                self.dataset.bind(prefix, ns, override=False)
            return len(target) - before

    def add_graph(self, source: Graph, graph: str) -> int:
        with self._lock:
            target = self.dataset.graph(self.graph_iri(graph))
            before = len(target)
            for triple in source:
                target.add(triple)
            for prefix, ns in source.namespaces():
                self.dataset.bind(prefix, ns, override=False)
            return len(target) - before

    def union_graph(self) -> Graph:
        graph = Graph()
        for prefix, ns in self.dataset.namespaces():
            graph.bind(prefix, ns, override=False)
        for triple in self.dataset.triples((None, None, None)):
            graph.add(triple)
        return graph

    def triple_count(self, graph=None):
        with self._lock:
            if graph is None:
                return len(set(self.dataset.triples((None, None, None))))
            return len(self.dataset.graph(self.graph_iri(graph)))

    def graphs(self) -> dict[str, int]:
        with self._lock:
            return {str(g.identifier): len(g) for g in self.dataset.graphs() if len(g)}


class RemoteSparqlStore(TripleStoreDriver):
    """SPARQL 1.1 Protocol client for an external triple store."""

    def __init__(self, endpoint: str, update_endpoint: str | None = None, timeout: float = 30):
        if urllib.parse.urlparse(endpoint).scheme not in ('http', 'https'):
            raise ValueError('Remote SPARQL endpoint must be an http(s) URL')
        self.endpoint = endpoint
        self.update_endpoint = update_endpoint
        self.timeout = timeout

    def _post(self, url, field, text, accept):
        data = urllib.parse.urlencode({field: text}).encode()
        request = urllib.request.Request(url, data=data, method='POST', headers={
            'Accept': accept, 'Content-Type': 'application/x-www-form-urlencoded'})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return response.read()

    @staticmethod
    def _term(binding):
        kind, value = binding['type'], binding['value']
        if kind == 'uri':
            return value
        if kind == 'bnode':
            return '_:' + value
        datatype = binding.get('datatype')
        return to_python(Literal(value, lang=binding.get('xml:lang'), datatype=URIRef(datatype) if datatype else None))

    def select(self, query, bindings=None):
        body = json.loads(self._post(self.endpoint, 'query', bind_values(query, bindings), 'application/sparql-results+json'))
        names = body['head'].get('vars', [])
        return [{n: self._term(row[n]) if n in row else None for n in names} for row in body['results']['bindings']]

    def ask(self, query, bindings=None):
        return bool(json.loads(self._post(self.endpoint, 'query', bind_values(query, bindings), 'application/sparql-results+json'))['boolean'])

    def construct(self, query, bindings=None):
        graph = Graph()
        graph.parse(data=self._post(self.endpoint, 'query', bind_values(query, bindings), 'text/turtle').decode(), format='turtle')
        return graph

    def update(self, update):
        if not self.update_endpoint:
            raise ValueError('This remote store was opened read-only (no update endpoint)')
        self._post(self.update_endpoint, 'update', update, '*/*')

    def load(self, path, graph, batch: int = 2000):
        """Upload a file with SPARQL Update INSERT DATA, in batches."""
        source = Graph()
        source.parse(str(path))
        iri = URIRef(graph if ':' in graph else GRAPH_BASE + graph)
        triples = list(source)
        for start in range(0, len(triples), batch):
            lines = ' '.join(f'{s.n3()} {p.n3()} {o.n3()} .' for s, p, o in triples[start:start + batch])
            self.update(f'INSERT DATA {{ GRAPH {iri.n3()} {{ {lines} }} }}')
        return len(triples)

    def triple_count(self, graph=None):
        if graph is None:
            rows = self.select('SELECT (COUNT(*) AS ?n) WHERE { { ?s ?p ?o } UNION { GRAPH ?g { ?s ?p ?o } } }')
        else:
            iri = URIRef(graph if ':' in graph else GRAPH_BASE + graph)
            rows = self.select(f'SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH {iri.n3()} {{ ?s ?p ?o }} }}')
        return int(rows[0]['n'])


def open_store(location: str | None = None, update_endpoint: str | None = None) -> TripleStoreDriver:
    """Return a remote driver for an http(s) URL, otherwise an empty local store."""
    if location and location.startswith(('http://', 'https://')):
        return RemoteSparqlStore(location, update_endpoint)
    return LocalTripleStore()

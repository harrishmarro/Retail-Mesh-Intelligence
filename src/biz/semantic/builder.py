"""Build the Retail-Mesh knowledge graph from the reviewed CSV dataset.

Pipeline (each step is deterministic, so rebuilding gives byte-identical files):

1. read the reviewed CSVs (ZIP archive or folder) - no relational database needed;
2. map every row to RDF with ``mapping/csv-to-rdf.json`` (asserted graph);
3. apply SPARQL Update rules from ``rules/`` (e.g. verified identity links);
4. materialise OWL 2 RL entailments of the ontology (inferred graph);
5. validate asserted + inferred data against the SHACL shapes;
6. write Turtle files plus a manifest with counts and SHA-256 hashes.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, PROV

from cmn.paths import (KG_ASSERTED, KG_INFERRED, KG_MANIFEST, KG_MAPPING, KG_RULES, KG_SHAPES,
                       KNOWLEDGE_GRAPH, ONTOLOGY, PREPARED_CSV, ROOT)

SCHEMA = Namespace('https://schema.org/')
DATATYPES = {'string': None, 'date': XSD.date, 'dateTime': XSD.dateTime, 'decimal': XSD.decimal, 'integer': XSD.integer}


def read_tables(source: Path = PREPARED_CSV) -> dict[str, list[dict]]:
    """Read every CSV of the reviewed dataset from a ZIP archive or a folder."""
    source = Path(source)
    tables = {}
    if source.is_dir():
        items = [(p.stem, p.read_bytes()) for p in sorted(source.glob('*.csv'))]
    else:
        with zipfile.ZipFile(source) as archive:
            items = [(Path(e.filename).stem, archive.read(e)) for e in archive.infolist() if e.filename.endswith('.csv')]
    for name, payload in items:
        tables[name] = list(csv.DictReader(io.StringIO(payload.decode('utf-8-sig'))))
    return tables


def load_mapping(path: Path = KG_MAPPING) -> dict:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def new_graph(mapping: dict) -> Graph:
    graph = Graph()
    graph.bind('rm', Namespace(mapping['vocab']))
    graph.bind('id', Namespace(mapping['base']))
    graph.bind('prov', PROV)
    graph.bind('schema', SCHEMA)
    graph.bind('owl', OWL)
    return graph


def _literal(value: str, datatype: str) -> Literal:
    kind = DATATYPES[datatype]
    if kind is None:
        return Literal(value)
    if kind == XSD.decimal:
        # Normalise "175" and "175.0" to the same canonical decimal lexical form.
        from decimal import Decimal
        return Literal(Decimal(value), datatype=XSD.decimal)
    literal = Literal(value, datatype=kind, normalize=False)  # keep the source lexical form (e.g. ...Z)
    if Literal(value, datatype=kind).ill_typed:
        raise ValueError(f'{value!r} is not a valid xsd:{datatype}')
    return literal


def map_tables(tables: dict[str, list[dict]], mapping: dict) -> Graph:
    """Apply the declarative mapping and return the asserted graph."""
    base, vocab = mapping['base'], Namespace(mapping['vocab'])
    graph = new_graph(mapping)
    index = {name: {row['Id']: row for row in rows} for name, rows in tables.items() if rows and 'Id' in rows[0]}
    unmapped = set(tables) - set(mapping['tables']) - set(mapping.get('omitted', {}))
    if unmapped:
        raise ValueError(f'CSV tables without a mapping: {", ".join(sorted(unmapped))}')

    def iri(template: str, row: dict) -> URIRef:
        return URIRef(base + template.format(**row))

    for table, spec in mapping['tables'].items():
        if table not in tables:
            raise ValueError(f'Mapped table {table} is missing from the dataset')
        known = set(spec.get('columns', {})) | set(spec.get('links', {})) | {'Id'}
        known |= set(re.findall(r'\{(\w+)\}', spec['subject']))
        known |= {k.split('.', 1)[1] for k in mapping.get('omitted', {}) if k.startswith(table + '.')}
        for row in tables[table]:
            extra = set(row) - known
            if extra:
                raise ValueError(f'{table}: unmapped column(s) {", ".join(sorted(extra))}')
            subject = iri(spec['subject'], row)
            for cls in spec['class']:
                graph.add((subject, RDF.type, vocab[cls]))
            if 'label' in spec:
                graph.add((subject, RDFS.label, Literal(spec['label'].format(**row))))
            if spec['subject'].count('{') == 1 and spec['subject'].endswith('{Id}'):
                graph.add((subject, vocab.sourceTable, Literal(table)))
                graph.add((subject, vocab.sourceRowId, Literal(int(row['Id']))))
            for column, target in spec.get('columns', {}).items():
                value = row.get(column, '')
                if value.strip() == '':
                    continue  # blank CSV cell = no statement (open world), never an empty literal
                prop, datatype = target.split(':')
                try:
                    graph.add((subject, vocab[prop], _literal(value.strip(), datatype)))
                except ValueError as exc:
                    raise ValueError(f'{table} row {row.get("Id")} column {column}: {exc}') from None
            for column, link in spec.get('links', {}).items():
                value = row.get(column, '').strip()
                if not value:
                    continue
                if 'via' in link:
                    referenced = index[link['via']].get(value)
                    if referenced is None:
                        raise ValueError(f'{table} row {row["Id"]}: {column}={value} not found in {link["via"]}')
                    obj = iri(link['to'], referenced)
                else:
                    obj = URIRef(base + link['to'].replace('{}', value))
                triple = (obj, vocab[link['p']], subject) if link.get('inverse') else (subject, vocab[link['p']], obj)
                graph.add(triple)
    return graph


def load_ontology(path: Path = ONTOLOGY) -> Graph:
    graph = Graph()
    graph.parse(str(path))
    return graph


def apply_rules(data: Graph, rules_folder: Path = KG_RULES) -> Graph:
    """Run each SPARQL Update rule over ``data``; return only the new triples."""
    working = Graph()
    for triple in data:
        working.add(triple)
    before = set(working)
    for rule in sorted(Path(rules_folder).glob('*.ru')):
        working.update(rule.read_text(encoding='utf-8'))
    derived = Graph()
    for triple in set(working) - before:
        derived.add(triple)
    return derived


def materialise(ontology: Graph, asserted: Graph, rule_output: Graph, mapping: dict) -> Graph:
    """OWL 2 RL closure. Returns the inferred instance-level triples only.

    Schema-level and trivial entailments (owl:Thing, reflexive sameAs,
    rdfs:Resource, ...) are dropped so the inferred graph stays readable.
    """
    import owlrl
    closure = Graph()
    for g in (ontology, asserted, rule_output):
        for triple in g:
            closure.add(triple)
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics, rdfs_closure=False, axiomatic_triples=False,
                           datatype_axioms=False).expand(closure)
    base, vocab = mapping['base'], mapping['vocab']
    keep_namespaces = (vocab, str(PROV), str(SCHEMA))
    inferred = new_graph(mapping)
    for triple in rule_output:
        inferred.add(triple)
    for s, p, o in closure:
        if not str(s).startswith(base) or (s, p, o) in asserted:
            continue
        if p == RDF.type:
            if isinstance(o, URIRef) and str(o).startswith(keep_namespaces):
                inferred.add((s, p, o))
        elif str(p).startswith(keep_namespaces) and not (p == URIRef(vocab + 'sameCustomerAs') and s == o):
            inferred.add((s, p, o))
    return inferred


def validate(asserted: Graph, inferred: Graph, ontology: Graph, shapes: Path = KG_SHAPES) -> dict:
    from pyshacl import validate as shacl_validate
    data = Graph()
    for g in (asserted, inferred):
        for triple in g:
            data.add(triple)
    conforms, _, text = shacl_validate(data, shacl_graph=str(shapes), ont_graph=ontology, inference='none',
                                       advanced=True, meta_shacl=False, allow_warnings=True)
    return {'conforms': bool(conforms), 'report': text}


def _canonical_bytes(graph: Graph) -> bytes:
    """Turtle output; rdflib's serializer sorts subjects, predicates and objects."""
    return graph.serialize(format='turtle').encode('utf-8')


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(source: Path = PREPARED_CSV, out_dir: Path = KNOWLEDGE_GRAPH, write: bool = True) -> dict:
    """Run the full pipeline. Returns the manifest (and the graphs under '_graphs')."""
    mapping = load_mapping()
    tables = read_tables(source)
    ontology = load_ontology()
    asserted = map_tables(tables, mapping)
    rule_output = apply_rules(asserted)
    inferred = materialise(ontology, asserted, rule_output, mapping)
    validation = validate(asserted, inferred, ontology)
    asserted_bytes, inferred_bytes = _canonical_bytes(asserted), _canonical_bytes(inferred)
    vocab = Namespace(mapping['vocab'])
    counts = {}
    for cls in sorted({c for spec in mapping['tables'].values() for c in spec['class']} | {'ReplacementRental', 'QualifiedEvaluation'}):
        counts[cls] = len(set(asserted.subjects(RDF.type, vocab[cls])) | set(inferred.subjects(RDF.type, vocab[cls])))
    out_dir = Path(out_dir)
    asserted_path, inferred_path = out_dir / KG_ASSERTED.name, out_dir / KG_INFERRED.name
    manifest = {
        'name': 'Retail-Mesh knowledge graph',
        'ontology': {'path': str(ONTOLOGY.relative_to(ROOT)), 'version': str(ontology.value(URIRef(mapping['vocab']), OWL.versionInfo)),
                     'sha256': _sha256(ONTOLOGY.read_bytes()), 'triples': len(ontology)},
        'source': {'path': str(Path(source).resolve().relative_to(ROOT)) if Path(source).resolve().is_relative_to(ROOT) else str(source),
                   'sha256': _sha256(Path(source).read_bytes()) if Path(source).is_file() else None,
                   'tables': len(tables), 'rows': sum(len(rows) for name, rows in tables.items() if name in mapping['tables'])},
        'mapping': {'path': str(KG_MAPPING.relative_to(ROOT)), 'version': mapping['version'], 'sha256': _sha256(KG_MAPPING.read_bytes())},
        'graphs': {
            'asserted': {'path': str(asserted_path.relative_to(ROOT)) if asserted_path.resolve().is_relative_to(ROOT) else str(asserted_path),
                         'triples': len(asserted), 'sha256': _sha256(asserted_bytes)},
            'inferred': {'path': str(inferred_path.relative_to(ROOT)) if inferred_path.resolve().is_relative_to(ROOT) else str(inferred_path),
                         'triples': len(inferred), 'sha256': _sha256(inferred_bytes),
                         'from_rules': len(rule_output), 'reasoner': 'owlrl OWL 2 RL'},
        },
        'instances': counts,
        'validation': {'shapes': str(KG_SHAPES.relative_to(ROOT)), 'conforms': validation['conforms']},
    }
    if write:
        out_dir.mkdir(parents=True, exist_ok=True)
        asserted_path.write_bytes(asserted_bytes)
        inferred_path.write_bytes(inferred_bytes)
        (out_dir / 'validation-report.txt').write_text(validation['report'])
        (out_dir / KG_MANIFEST.name).write_text(json.dumps(manifest, indent=2) + '\n')
    manifest['_graphs'] = {'asserted': asserted, 'inferred': inferred, 'ontology': ontology}
    manifest['_report'] = validation['report']
    return manifest

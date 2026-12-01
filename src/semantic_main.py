"""Retail-Mesh knowledge graph - command-line entry point.

    python3 src/semantic_main.py build            # CSV -> RDF, rules, OWL RL reasoning, SHACL
    python3 src/semantic_main.py validate         # re-validate the stored graph
    python3 src/semantic_main.py stats            # triples per graph, instances per class
    python3 src/semantic_main.py queries          # list named queries
    python3 src/semantic_main.py query vehicle-history --param vin=SYN00000000000006
    python3 src/semantic_main.py sparql "SELECT ..."      (or @file.rq)
    python3 src/semantic_main.py demo [--check]   # reproducible demonstration
    python3 src/semantic_main.py serve --port 8001
    python3 src/semantic_main.py push --endpoint http://localhost:3030/rm/sparql --update-endpoint http://localhost:3030/rm/update

Layers: ui (this file, ui/semantic_api.py) -> biz/semantic (builder, service)
-> dal/semantic (driver, repository) -> data/knowledge_graph + models/semantic.
The relational SQLite layer is not used.
"""
from __future__ import annotations

import argparse
import json
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cmn.paths import KNOWLEDGE_GRAPH, PREPARED_CSV, ROOT  # noqa: E402

DEMO_RESULTS = ROOT / 'doc/semantic-web/demo-results.json'


def open_service(args):
    from biz.semantic.service import KnowledgeGraphService
    from dal.semantic.driver import RemoteSparqlStore
    if getattr(args, 'store', None):
        return KnowledgeGraphService(RemoteSparqlStore(args.store))
    return KnowledgeGraphService.open_local(Path(args.kg))


def print_table(rows: list[dict], limit: int = 60):
    if not rows:
        print('  (no results)')
        return
    cols = list(rows[0])
    text = [[('' if r[c] is None else str(r[c])) for c in cols] for r in rows[:limit]]
    widths = [min(48, max(len(c), *(len(t[i]) for t in text))) for i, c in enumerate(cols)]
    clip = lambda s, w: s if len(s) <= w else s[:w - 1] + '…'
    print('  ' + '  '.join(c.ljust(w) for c, w in zip(cols, widths)))
    print('  ' + '  '.join('-' * w for w in widths))
    for t in text:
        print('  ' + '  '.join(clip(v, w).ljust(w) for v, w in zip(t, widths)))
    if len(rows) > limit:
        print(f'  ... {len(rows) - limit} more rows')


def show(result, as_json=False):
    from biz.semantic.service import jsonable
    if hasattr(result, 'serialize'):
        print(result.serialize(format='turtle'))
    elif as_json:
        print(json.dumps(jsonable(result), indent=2))
    elif isinstance(result, bool):
        print(f'  ASK -> {str(result).lower()}')
    else:
        print_table(jsonable(result))


def cmd_build(args):
    from biz.semantic.builder import build
    manifest = build(Path(args.source), Path(args.kg))
    graphs = manifest['graphs']
    print(f"Ontology   {manifest['ontology']['path']} v{manifest['ontology']['version']} ({manifest['ontology']['triples']} triples)")
    print(f"Source     {manifest['source']['path']} ({manifest['source']['rows']} rows, {manifest['source']['tables']} CSV tables)")
    print(f"Asserted   {graphs['asserted']['path']} ({graphs['asserted']['triples']} triples)")
    print(f"Inferred   {graphs['inferred']['path']} ({graphs['inferred']['triples']} triples, "
          f"{graphs['inferred']['from_rules']} from SPARQL rules, rest from OWL RL)")
    print(f"SHACL      {'conforms' if manifest['validation']['conforms'] else 'DOES NOT CONFORM'} "
          f"({manifest['validation']['shapes']})")
    if not manifest['validation']['conforms']:
        print(manifest['_report'])
        return 1
    return 0


def cmd_validate(args):
    from biz.semantic.builder import load_ontology, validate
    from rdflib import Graph
    folder = Path(args.kg)
    asserted = Graph().parse(folder / 'retail-mesh-kg.ttl')
    inferred = Graph().parse(folder / 'retail-mesh-kg-inferred.ttl')
    result = validate(asserted, inferred, load_ontology())
    print(result['report'] if not result['conforms'] or args.verbose else 'SHACL validation: conforms')
    return 0 if result['conforms'] else 1


def cmd_stats(args):
    stats = open_service(args).stats()
    print('Named graphs:')
    for graph, n in stats['graphs'].items():
        print(f'  {graph:<10} {n:>6} triples')
    print('Instances per class (asserted + inferred):')
    for cls, n in stats['classes'].items():
        print(f'  {cls:<26} {n:>5}')
    return 0


def cmd_queries(args):
    from dal.semantic.repository import QueryRepository
    from dal.semantic.driver import LocalTripleStore
    for q in QueryRepository(LocalTripleStore()).queries.values():
        params = ', '.join(f"{p.name}{'' if p.required else '?'}" for p in q.params)
        print(f'{q.name:<46} {q.form.upper():<10} {params}')
        print(f'    {q.description}')
    return 0


def cmd_query(args):
    params = dict(p.split('=', 1) for p in args.param)
    show(open_service(args).queries.run(args.name, params), args.json)
    return 0


def cmd_sparql(args):
    text = Path(args.query[1:]).read_text() if args.query.startswith('@') else args.query
    show(open_service(args).driver.query(text), args.json)
    return 0


def cmd_demo(args):
    from biz.semantic.service import jsonable
    service = open_service(args)
    results = service.demonstrate()
    if args.check:
        expected = json.loads(DEMO_RESULTS.read_text())
        if expected != results:
            diff = [k for k in expected if expected.get(k) != results.get(k)] + [k for k in results if k not in expected]
            print('Demo results differ from the committed reference in: ' + ', '.join(diff))
            return 1
        print(f'Demo reproduced exactly: every answer matches {DEMO_RESULTS.relative_to(ROOT)}')
        return 0
    if args.write:
        DEMO_RESULTS.parent.mkdir(parents=True, exist_ok=True)
        DEMO_RESULTS.write_text(json.dumps(results, indent=2) + '\n')
    sections = [
        ('1. Knowledge graph size (named graphs)', lambda: print_table([{'graph': g, 'triples': n} for g, n in results['statistics']['graphs'].items()])),
        ('2. What OWL RL reasoning adds (asserted vs inferred statements)', lambda: print_table(results['reasoning_effect'])),
        ('3. Integrity checks (SPARQL ASK, expected false)', lambda: print_table(results['integrity_checks'])),
        ('4. Provider network per parent company (inferred rm:partnerOf, rm:offersCapability)', lambda: print_table(results['provider_network'])),
        ('5. Life of vehicle SYN00000000000006 across providers', lambda: print_table(results['vehicle_history_SYN00000000000006'])),
        ('6. Same customer at several providers (rule + symmetric/transitive closure)', lambda: print_table(results['cross_provider_customers'], 12)),
        ('7. Replacement rentals (defined class rm:ReplacementRental)', lambda: print_table(results['replacement_journeys'])),
        ('8. Why each award was issued (beneficiary inferred by property chain)', lambda: print_table(results['award_explanations'])),
        ('9. Provider performance', lambda: print_table(results['provider_performance'])),
    ]
    for title, render in sections:
        print('\n' + title)
        render()
    print(f"\n10. CONSTRUCT provider subgraph for Harbourview Auto Sales Ltd.: {results['provider_subgraph_triples_Harbourview']} triples")
    print('\nExplore interactively: python3 src/semantic_main.py serve   ->  http://127.0.0.1:8001')
    return 0


def cmd_serve(args):
    from ui.semantic_api import SemanticHandler
    service = open_service(args)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), SemanticHandler)
    server.service = service
    print(f'Retail-Mesh knowledge graph: http://127.0.0.1:{args.port}  (SPARQL endpoint: /sparql)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_push(args):
    from biz.semantic.service import KnowledgeGraphService
    from dal.semantic.driver import RemoteSparqlStore
    remote = RemoteSparqlStore(args.endpoint, args.update_endpoint)
    loaded = KnowledgeGraphService.push_to(remote, Path(args.kg))
    for graph, n in loaded.items():
        print(f'  {graph:<10} {n:>6} triples uploaded')
    print(f'Remote store now holds {remote.triple_count()} triples. Query it with --store {args.endpoint}')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog='semantic_main.py', description='Retail-Mesh knowledge graph (semantic web layer)')
    parser.add_argument('--kg', default=str(KNOWLEDGE_GRAPH), help='knowledge graph folder (default: data/knowledge_graph)')
    parser.add_argument('--store', help='query a remote SPARQL endpoint instead of the local files')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('build', help='build the knowledge graph from the reviewed CSVs')
    p.add_argument('--source', default=str(PREPARED_CSV), help='reviewed CSV ZIP or folder')
    p.set_defaults(func=cmd_build)
    p = sub.add_parser('validate', help='SHACL-validate the stored knowledge graph')
    p.add_argument('-v', '--verbose', action='store_true')
    p.set_defaults(func=cmd_validate)
    sub.add_parser('stats', help='graph statistics').set_defaults(func=cmd_stats)
    sub.add_parser('queries', help='list named queries').set_defaults(func=cmd_queries)
    p = sub.add_parser('query', help='run a named query')
    p.add_argument('name')
    p.add_argument('--param', action='append', default=[], metavar='NAME=VALUE')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_query)
    p = sub.add_parser('sparql', help='run an ad-hoc read-only SPARQL query')
    p.add_argument('query', help='query text, or @path/to/file.rq')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_sparql)
    p = sub.add_parser('demo', help='run the reproducible demonstration')
    p.add_argument('--check', action='store_true', help='fail unless results equal doc/semantic-web/demo-results.json')
    p.add_argument('--write', action='store_true', help='(re)write doc/semantic-web/demo-results.json')
    p.set_defaults(func=cmd_demo)
    p = sub.add_parser('serve', help='start the read-only explorer and SPARQL endpoint')
    p.add_argument('--port', type=int, default=8001)
    p.set_defaults(func=cmd_serve)
    p = sub.add_parser('push', help='upload the graph to an external triple store (e.g. Apache Jena Fuseki)')
    p.add_argument('--endpoint', required=True)
    p.add_argument('--update-endpoint', required=True)
    p.set_defaults(func=cmd_push)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, KeyError, ValueError) as exc:
        print(f'error: {str(exc).strip(chr(39))}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())

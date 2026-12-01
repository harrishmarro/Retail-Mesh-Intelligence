# Semantic models

Everything that defines the Retail-Mesh knowledge graph. The guide is [doc/semantic-web/README.md](../../../../doc/semantic-web/README.md).

| Path | What it is |
| --- | --- |
| [`ontology/retail-mesh.ttl`](ontology/retail-mesh.ttl) | **The ontology** (OWL 2 RL, v1.0.0): 45 classes, 61 object properties, 93 datatype properties. Aligned with PROV-O and schema.org. Property chains, inverse, symmetric/transitive properties and defined classes drive the reasoning. |
| [`mapping/csv-to-rdf.json`](mapping/csv-to-rdf.json) | Declarative mapping from each reviewed CSV table and column to classes, properties and IRI templates. It also lists omitted columns (personal contact data, redundant keys) with the reason for each. |
| [`rules/verified-identity.ru`](rules/verified-identity.ru) | SPARQL Update rule: only *Verified, non-revoked* identity links produce `rm:sameCustomerAs`. |
| [`shapes/knowledge-graph-shapes.ttl`](shapes/knowledge-graph-shapes.ttl) | SHACL shapes (core + SPARQL constraints) that the built graph must satisfy. |
| [`queries/`](queries) | 13 named SPARQL queries (SELECT, ASK and CONSTRUCT) used by the CLI, the explorer and the tests. Each `.rq` file has a `# title/description/params/expect` header. |
| [`fleet-engine/`](fleet-engine) | SHACL shapes and SPARQL queries for the per-run RDF evidence snapshots of the fleet incentive engine (`src/biz/knowledge/graph.py`). Their terms are declared in section 8 of the ontology. |
| [`okf/`](okf) | Open Knowledge Format export contract for the portal's company-scoped JSON-LD export (`src/biz/knowledge/base.py`). |

The built knowledge graph (instance data) is in [`data/knowledge_graph/`](../../../../data/knowledge_graph).

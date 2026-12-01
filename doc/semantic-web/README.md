# Retail-Mesh semantic web layer

The semantic web milestone adds an OWL ontology, an RDF knowledge graph built from the reviewed dataset, OWL 2 RL reasoning, SHACL validation, a triple-store driver, named SPARQL queries, a read-only SPARQL endpoint with a browser explorer, and a reproducible demonstration.

**Quick start:** `./quickstart.sh` (or `./quickstart.sh --semantic-only`), then open <http://127.0.0.1:8001>.

## 1. Architecture

![Semantic web architecture](architecture.png)

([SVG](architecture.svg) · [PDF](architecture.pdf))

The semantic stack reads **only** the reviewed CSV archive. It does not use the relational SQLite layer or `src/dal/database.py`; `tests/test_semantic.py` checks this by asserting that neither `sqlite3` nor the relational modules are imported. The web portal (`src/main.py`) ingests the same archive into SQLite separately. Both are views of the same reviewed source data.

| Layer | Module | Responsibility |
| --- | --- | --- |
| Presentation | [`src/semantic_main.py`](../../src/semantic_main.py) | CLI: `build`, `validate`, `stats`, `queries`, `query`, `sparql`, `demo`, `serve`, `push` |
| | [`src/ui/semantic_api.py`](../../src/ui/semantic_api.py), [`semantic.html`](../../src/ui/semantic.html) | Explorer page, JSON API, SPARQL 1.1 Protocol endpoint `/sparql` (queries only) |
| Business | [`src/biz/semantic/builder.py`](../../src/biz/semantic/builder.py) | CSV → RDF mapping, SPARQL Update rules, OWL 2 RL materialisation (owlrl), SHACL validation (pySHACL), deterministic output and manifest |
| | [`src/biz/semantic/service.py`](../../src/biz/semantic/service.py) | Business questions, integrity checks, reasoning report, reproducible demo |
| Data access | [`src/dal/semantic/driver.py`](../../src/dal/semantic/driver.py) | `TripleStoreDriver` interface. `LocalTripleStore` is an rdflib Dataset with named graphs. `RemoteSparqlStore` talks to any SPARQL 1.1 endpoint (Apache Jena Fuseki, GraphDB, Oxigraph, …) |
| | [`src/dal/semantic/repository.py`](../../src/dal/semantic/repository.py) | Loads the `.rq` named queries and binds parameters safely with a trailing `VALUES` clause |
| Models | [`src/dal/models/semantic/`](../../src/dal/models/semantic) | Ontology, mapping, rules, shapes, queries ([index](../../src/dal/models/semantic/README.md)) |
| Data | [`data/knowledge_graph/`](../../data/knowledge_graph) | Generated knowledge graph: asserted and inferred Turtle, manifest, SHACL report |

## 2. Ontology

[`ontology/retail-mesh.ttl`](../../src/dal/models/semantic/ontology/retail-mesh.ttl): namespace `https://example.org/retail-mesh/vocab#` (prefix `rm:`), version 1.0.0. It has 45 classes, 61 object properties and 93 datatype properties. Axioms stay inside the **OWL 2 RL** profile so that every entailment can be materialised.

* **Modules:** organisations and network (ParentCompany, Provider, Outlet, Capability, authorizations), customers and identity, vehicles and activities (Sale ⊑ VehicleActivity, Rental, Service, pairwise disjoint), programs, rules and metrics, evaluations, evidence citations and awards.
* **Alignment:** `rm:Organization ⊑ schema:Organization ⊓ prov:Agent`, `rm:VehicleActivity ⊑ prov:Activity`, `rm:Award ⊑ prov:Entity`, `rm:RuleVersion ⊑ prov:Plan`, `rm:vin ⊑ schema:vehicleIdentificationNumber`, `rm:acceptedEvaluation ⊑ prov:wasGeneratedBy`, …
* **Axioms the reasoner uses:**

| Axiom | Example | Inferred |
| --- | --- | --- |
| Property chain | `rm:performedBy ≡ rm:issuingOutlet ∘ rm:operatedBy` | Provider of all 35 activities |
| Property chain | `rm:partnerOf ≡ rm:hasProviderAuthorization ∘ rm:authorizingCompany` | 7 provider–company partnerships |
| Property chain | `rm:offersCapability`, `rm:enrolledIn`, `rm:usesMetric`, `rm:derivedFromActivity` | Shortcut relations |
| Chain + sub-property | `rm:usedActivityEvidence ≡ rm:hasEvidenceCitation ∘ rm:citesActivity`, `⊑ prov:used` | 87 evidence links; 134 `prov:used` links in total (with vehicles and rule versions) |
| Chain over a chain | `rm:beneficiary ≡ rm:awardedForActivity ∘ rm:performedBy` | Beneficiary of every event award |
| Inverse | `rm:operatesOutlet ≡ rm:operatedBy⁻`, `rm:hasActivity ≡ rm:involvesVehicle⁻` | Navigation in both directions |
| Symmetric + transitive | `rm:sameCustomerAs` | 66 cross-provider customer links |
| Defined class (∃) | `rm:ReplacementRental ≡ ∃ rm:replacementFor.rm:Service` | 10 replacement rentals |
| Defined class (value) | `rm:QualifiedEvaluation ≡ ∃ rm:result.{"Qualified"}` | 9 qualified evaluations, used by SHACL |
| Domain / range, subclass | `rm:Sale ⊑ rm:VehicleActivity ⊑ prov:Activity` | Superclass types |

`owl:hasKey` is deliberately not used. owlrl evaluates it incorrectly and merges distinct individuals (all providers sharing the jurisdiction `CA-BC`). Uniqueness of the VIN and of (jurisdiction, registration number) is enforced with SHACL instead.

## 3. Knowledge graph

`python3 src/semantic_main.py build` runs the pipeline in [`builder.py`](../../src/biz/semantic/builder.py):

1. Read the 35 reviewed CSV tables from the ZIP archive (574 rows).
2. Map each row with [`mapping/csv-to-rdf.json`](../../src/dal/models/semantic/mapping/csv-to-rdf.json). Every column must be mapped or explicitly omitted, or the build fails. Subtype rows (Sale, Rental, Service) merge onto their activity node, and blank cells produce no triple. Customer email and phone numbers are never published. `JourneyOverview` is a derived report, so it is reproduced by a query instead of being loaded.
3. Run the SPARQL Update rules ([`rules/verified-identity.ru`](../../src/dal/models/semantic/rules/verified-identity.ru)).
4. Materialise the OWL 2 RL closure and keep the instance-level entailments: 1,211 inferred triples (31 from the rule).
5. Validate asserted + inferred data with the [SHACL shapes](../../src/dal/models/semantic/shapes/knowledge-graph-shapes.ttl): cardinalities, datatypes, value lists, VIN pattern, `startedAt ≤ endedAt`, exactly one subtype per activity, and SPARQL constraints. The SPARQL constraints cover unique keys, kind/subtype agreement, a capability authorization's outlet belonging to its provider, a replacement rental using a different vehicle for the same customer, every award coming from a Qualified evaluation, and cash vs points units.
6. Write the [generated files](../../data/knowledge_graph) with SHA-256 hashes. A rebuild is byte-identical (checked by tests).

At query time the driver loads three **named graphs**: `…/graph/ontology` (829 triples), `…/graph/asserted` (4,341) and `…/graph/inferred` (1,211). Queries see their union, and `GRAPH ?g { … }` shows where each fact came from.

## 4. Queries

| Query | Form | Shows |
| --- | --- | --- |
| `provider-network` | SELECT | Partner providers, outlets and capabilities per company (inferred chains) |
| `vehicle-history` (`vin`) | SELECT | One vehicle's sale, rentals and services across providers |
| `cross-provider-customers` | SELECT | Same customer at different providers (rule + symmetric/transitive closure) |
| `replacement-journeys` | SELECT | Inferred `rm:ReplacementRental`s with the service they covered |
| `award-explanation` (`award`) | SELECT | Beneficiary, rule, version, accepted evaluation and components of each award |
| `evaluation-evidence` (`evaluation`) | SELECT | Evidence used by each evaluation via inferred `prov:used` shortcuts |
| `provider-performance` | SELECT | Activities and sales revenue per provider (aggregation) |
| `journey-overview` | SELECT | Reproduces the relational `JourneyOverview` report exactly (tested) |
| `integrity-*` (3) | ASK | Awards without a qualified evaluation, unverified identity merges, activities at unauthorized outlets. All must be `false` |
| `provider-subgraph` (`provider`) | CONSTRUCT | Self-contained RDF export for one provider |
| `describe-resource` (`iri`) | CONSTRUCT | Every statement about a resource |

```zsh
python3 src/semantic_main.py query vehicle-history --param vin=SYN00000000000006
python3 src/semantic_main.py query provider-subgraph --param "provider=Harbourview Auto Sales Ltd." > harbourview.ttl
python3 src/semantic_main.py sparql @src/dal/models/semantic/queries/award-explanation.rq --json
python3 src/semantic_main.py sparql 'PREFIX rm: <https://example.org/retail-mesh/vocab#> SELECT ?g (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s rm:performedBy ?p } } GROUP BY ?g'
```

## 5. Reproducible demonstration

`./quickstart.sh` sets everything up and runs the demonstration:

1. creates `.venv` and installs the pinned requirements;
2. builds the reviewed SQLite database for the portal if it is missing, and warns if an old fixture database is present;
3. SHACL-validates the knowledge graph (`--rebuild-kg` rebuilds it from the CSVs first);
4. runs `semantic_main.py demo`, which prints ten sections: graph size, what reasoning adds, integrity checks, provider network, a vehicle's life across providers, cross-provider customers, replacement rentals, award explanations, provider performance and a CONSTRUCT export;
5. runs `demo --check`, which fails unless every answer equals the committed reference [`demo-results.json`](demo-results.json);
6. starts the explorer and SPARQL endpoint on <http://127.0.0.1:8001> and the portal on <http://127.0.0.1:8000>.

Suggested live walkthrough in the explorer:

1. **Overview** tab: three named graphs, the asserted vs inferred table, and three passing integrity checks.
2. **Named queries** → *Vehicle history* with `SYN00000000000006`: a sale at Westshore, then services at two other providers.
3. *Cross-provider customers*: Daniel Ross holds accounts at four providers, linked only through verified identity links. Pending and revoked links are excluded.
4. *Award explanation* → click an award IRI to open the **Resource** tab and follow the links.
5. **SPARQL** tab: run the preloaded query, or your own.

## 6. Using an external triple store

The business layer depends only on the `TripleStoreDriver` interface, so the same queries run against a server. For example, with Apache Jena Fuseki running a dataset `rm`:

```zsh
python3 src/semantic_main.py push --endpoint http://localhost:3030/rm/sparql --update-endpoint http://localhost:3030/rm/update
python3 src/semantic_main.py --store http://localhost:3030/rm/sparql demo
python3 src/semantic_main.py --store http://localhost:3030/rm/sparql serve
```

The remote store must expose the union of named graphs as its default graph (Fuseki: `tdb2:unionDefaultGraph true`). The automated tests run `RemoteSparqlStore` against this project's own `/sparql` endpoint and compare its answers with the local driver. A live Fuseki server was not part of the test environment.

## 7. Tests

`python3 -m unittest tests.test_semantic -v` (20 tests, about 40 s) covers:

* build reproducibility and equality with the committed files;
* mapping completeness and ontology coverage of every term used;
* no personal data in the graph;
* SHACL conformance, plus five deliberately broken graphs that must fail;
* property-chain, defined-class and identity-rule inferences;
* the JourneyOverview equivalence and the integrity ASKs;
* demo reproducibility and every named query;
* injection-safe parameters and rejection of SPARQL Update;
* the HTTP API and endpoint, and remote-vs-local driver equivalence;
* independence from the relational layer.

## 8. Limitations

* `https://example.org/` IRIs are stable project identifiers, not dereferenceable URLs.
* OWL 2 RL is a deliberate trade-off. It gives complete, scalable materialisation, but no full OWL DL reasoning (for example, no reasoning by cases over unions).
* Validity intervals (`validFrom`/`validTo`) are data. The property chains do not filter by date; all authorizations and enrollments in the reviewed data are active and open-ended.
* The data is synthetic coursework data and does not describe real customers or payments.

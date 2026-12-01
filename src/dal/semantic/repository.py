"""Named SPARQL query repository.

Queries live as plain ``.rq`` files in ``src/dal/models/semantic/queries`` so
they can be read, reviewed and run in any SPARQL tool. A small comment header
describes each one::

    # title: Vehicle history
    # description: ...
    # params: vin (required) - 17-character VIN
    # expect: false            (ASK integrity checks only)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from cmn.paths import KG_QUERIES
from dal.semantic.driver import TripleStoreDriver, query_form

IRI_PARAMS = {'iri', 'award', 'evaluation'}
_IRI = re.compile(r'^https?://[^\s<>"{}|\\^`]{1,500}$')
_HEADER = re.compile(r'^#\s*(title|description|params|expect):\s*(.*)$')


@dataclass(frozen=True)
class Param:
    name: str
    required: bool
    help: str


@dataclass(frozen=True)
class NamedQuery:
    name: str
    title: str
    description: str
    text: str
    form: str
    params: tuple[Param, ...] = field(default_factory=tuple)
    expect: bool | None = None

    def as_dict(self) -> dict:
        return {'name': self.name, 'title': self.title, 'description': self.description, 'form': self.form,
                'params': [p.__dict__ for p in self.params], 'expect': self.expect, 'sparql': self.text}


def _parse(path: Path) -> NamedQuery:
    text = path.read_text(encoding='utf-8')
    meta: dict[str, list[str]] = {}
    for line in text.splitlines():
        match = _HEADER.match(line)
        if match:
            meta.setdefault(match.group(1), []).append(match.group(2).strip())
    params = []
    for spec in meta.get('params', []):
        match = re.match(r'(\w+)\s*\((required|optional)\)\s*-?\s*(.*)', spec)
        if not match:
            raise ValueError(f'{path.name}: malformed params header {spec!r}')
        params.append(Param(match.group(1), match.group(2) == 'required', match.group(3)))
    expect = meta.get('expect', [None])[0]
    return NamedQuery(
        name=path.stem,
        title=meta.get('title', [path.stem])[0],
        description=' '.join(meta.get('description', [])),
        text=text,
        form=query_form(text),
        params=tuple(params),
        expect=None if expect is None else expect.lower() == 'true',
    )


class QueryRepository:
    """Loads named queries and executes them through any TripleStoreDriver."""

    def __init__(self, driver: TripleStoreDriver, folder: Path = KG_QUERIES):
        self.driver = driver
        self.queries = {q.name: q for q in sorted((_parse(p) for p in folder.glob('*.rq')), key=lambda q: q.name)}

    def get(self, name: str) -> NamedQuery:
        try:
            return self.queries[name]
        except KeyError:
            raise KeyError(f'Unknown query {name!r}. Available: {", ".join(self.queries)}') from None

    def bindings_for(self, query: NamedQuery, params: dict | None) -> dict:
        params = {k: v for k, v in (params or {}).items() if v not in (None, '')}
        allowed = {p.name for p in query.params}
        unknown = set(params) - allowed
        if unknown:
            raise ValueError(f'{query.name} does not accept parameter(s): {", ".join(sorted(unknown))}')
        missing = [p.name for p in query.params if p.required and p.name not in params]
        if missing:
            raise ValueError(f'{query.name} requires parameter(s): {", ".join(missing)}')
        from rdflib import URIRef
        bound = {}
        for k, v in params.items():
            if k in IRI_PARAMS:
                # Resource identifiers must be absolute http(s) IRIs without characters that
                # are illegal in SPARQL IRIREFs; anything else is rejected, never escaped.
                if not isinstance(v, str) or not _IRI.match(v):
                    raise ValueError(f'Parameter {k} must be an absolute http(s) IRI')
                bound[k] = URIRef(v)
            else:
                if not isinstance(v, str) or len(v) > 500:
                    raise ValueError(f'Parameter {k} must be text of at most 500 characters')
                bound[k] = v
        return bound

    def run(self, name: str, params: dict | None = None):
        query = self.get(name)
        bindings = self.bindings_for(query, params)
        if query.form == 'select':
            return self.driver.select(query.text, bindings)
        if query.form == 'ask':
            return self.driver.ask(query.text, bindings)
        return self.driver.construct(query.text, bindings)

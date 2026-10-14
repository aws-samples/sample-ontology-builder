"""Content-addressed RDF modules; blank-node components are never split between inserts."""

import hashlib
from collections import Counter, defaultdict
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from rdflib import BNode, Graph, URIRef
from rdflib.compare import to_canonical_graph

from application.artifacts import ArtifactStore


class GraphModule(BaseModel):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    key: str
    triples: int = Field(ge=0)


class GraphManifest(BaseModel):
    format: Literal[1] = 1
    project_id: str
    version: int
    graphs: dict[Literal["ontology", "mapping"], list[GraphModule]]

    @model_validator(mode="after")
    def complete(self):
        if set(self.graphs) != {"ontology", "mapping"}:
            raise ValueError("A graph manifest needs both ontology and mapping")
        if any(
            len({module.digest for module in modules}) != len(modules)
            for modules in self.graphs.values()
        ):
            raise ValueError("A graph manifest repeats a module")
        return self


def module_bodies(graph: Graph) -> list[str]:
    parents = {}

    def root(node):
        parents.setdefault(node, node)
        if parents[node] != node:
            parents[node] = root(parents[node])
        return parents[node]

    for subject, _, obj in graph:
        root(subject)
        if isinstance(obj, BNode):
            parents[root(obj)] = root(subject)
    groups = defaultdict(list)
    for subject, predicate, obj in graph:
        groups[root(subject)].append((subject, predicate, obj))
    # Serialize ordinary triples once, without allocating and canonicalizing a Graph
    # for each named subject. N-Triples keeps literal newlines escaped.
    owners = {subject.n3(): root(subject) for subject in graph.subjects(unique=True)}
    raw = defaultdict(list)
    for line in graph.serialize(format="nt").splitlines():
        if line:
            raw[owners[line.partition(" ")[0]]].append(line)
    components = []
    for owner, triples in groups.items():
        blanks = {
            node for triple in triples for node in (triple[0], triple[2]) if isinstance(node, BNode)
        }
        if blanks:
            part = Graph(bind_namespaces="none")
            for triple in triples:
                part.add(triple)
            canonical = to_canonical_graph(part)
            lines = sorted(line for line in canonical.serialize(format="nt").splitlines() if line)
            blank_tokens = {
                node.n3()
                for triple in canonical
                for node in (triple[0], triple[2])
                if isinstance(node, BNode)
            }
        else:
            lines = sorted(raw[owner])
            blank_tokens = set()
        digest = hashlib.sha256(("\n".join(lines) + "\n").encode()).hexdigest()
        named = [str(subject) for subject, _, _ in triples if isinstance(subject, URIRef)]
        components.append((digest, min(named) if named else digest, lines, blank_tokens))
    buckets = defaultdict(list)
    seen: Counter[str] = Counter()
    for digest, anchor, lines, blank_tokens in sorted(
        components, key=lambda item: (item[0], item[1])
    ):
        copy = seen[digest]
        seen[digest] += 1
        bucket = int(hashlib.sha256(anchor.encode()).hexdigest()[:2], 16) % 32
        renamed = {token: f"_:{digest}_{copy}_{token[2:]}" for token in blank_tokens}
        for line in lines:
            # Only subject/object tokens can be blank nodes. Literal text containing
            # the same spelling must never be rewritten.
            subject, space, rest = line.partition(" ")
            line = renamed.get(subject, subject) + space + rest
            head, space, dot = line.rpartition(" ")
            prefix, separator, obj = head.rpartition(" ")
            if obj in renamed:
                line = prefix + separator + renamed[obj] + space + dot
            buckets[bucket].append(line)
    return ["\n".join(sorted(lines)) + "\n" for _, lines in sorted(buckets.items())]


def save_modules(
    artifacts: ArtifactStore,
    project: str,
    version: int,
    graphs: dict[str, Graph],
    previous: GraphManifest | None = None,
) -> GraphManifest:
    if previous is not None and previous.project_id != project:
        raise ValueError("Previous graph modules belong to another project")
    known = (
        {module.digest for modules in previous.graphs.values() for module in modules}
        if previous
        else set()
    )
    grouped = {}
    for kind, graph in graphs.items():
        modules = []
        for body in module_bodies(graph):
            if len(body.encode()) > 30 * 1024**2:
                raise ValueError("An RDF module exceeds the atomic graph publication limit")
            digest = hashlib.sha256(body.encode()).hexdigest()
            key = f"projects/{project}/knowledge/graph-modules/{digest}.nt"
            if digest not in known:
                artifacts.put_json(key, body)
            modules.append(GraphModule(digest=digest, key=key, triples=len(body.splitlines())))
        grouped[kind] = modules
    return GraphManifest(project_id=project, version=version, graphs=grouped)

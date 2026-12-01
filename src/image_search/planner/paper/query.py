"""Typed query IR and MATCH/WHERE/RETURN construction, refinement and validation."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field

from image_search.graph.offline.semantic import identifier


@dataclass
class Node:
    id: str
    label: str
    mentions: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class Condition:
    node: str
    property: str
    operator: str
    value: object


def node_pattern(var, label, schema, params):
    """Node segment and optional WHERE clause; corrected types match by node id."""
    overlay = schema.get("overlay", {}).get(label)
    if not overlay:
        return f"({var}:{identifier(label)} {{generation:$generation}})", None
    index = len([k for k in params if k.startswith("in")])
    params[f"in{index}"], params[f"out{index}"] = overlay["in"], overlay["out"]
    clause = (
        f"(({var}:{identifier(label)} AND NOT {var}.id IN $out{index}) OR {var}.id IN $in{index})"
    )
    return f"({var}:OfflineEntity {{generation:$generation}})", clause


def condition_sql(operator, field, parameter):
    if operator == "member":
        return f"${parameter} IN {field}"
    if operator == "prefix":
        # Class literal: the exact name or any name continuing it ("cổng" → "cổng chào").
        return f"any(k IN {field} WHERE k = ${parameter} OR k STARTS WITH (${parameter} + ' '))"
    if operator == "contains":
        # Regex-captured codes/numbers inside names ("549", "a1"), on word boundaries.
        return f"any(k IN {field} WHERE (' ' + k + ' ') CONTAINS (' ' + ${parameter} + ' '))"
    if operator in {"=", "<>", ">", ">=", "<", "<=", "CONTAINS", "STARTS WITH"}:
        return f"{field} {operator} ${parameter}"
    raise ValueError("Unsupported comparison")


NAME_OPERATORS = {"member", "prefix", "contains"}


class NameIndex:
    """In-memory name_keys of one generation: candidate node ids for name conditions.

    A candidate set equals the nodes the Cypher name predicate would accept, so adding
    `id IN $candidates` keeps results identical while Neo4j seeks the (generation, id)
    index instead of reading every node of the generation.
    """

    def __init__(self, rows):
        owners = defaultdict(set)
        for row in rows:
            for key in row["name_keys"] or []:
                owners[key].add(row["id"])
        self.owners = owners
        self.keys = sorted(owners)

    def _ids(self, keys):
        return sorted({i for k in keys for i in self.owners[k]})

    def candidates(self, operator, value):
        if not isinstance(value, str):
            return None
        if operator == "member":
            return self._ids([value] if value in self.owners else [])
        if operator == "prefix":
            start = value + " "
            keys = self.keys[
                bisect_left(self.keys, start) : bisect_right(self.keys, start + "\uffff")
            ]
            return self._ids(([value] if value in self.owners else []) + keys)
        if operator == "contains":
            needle = " " + value + " "
            return self._ids([k for k in self.keys if needle in " " + k + " "])
        return None


def candidate_clause(names, condition, field_owner, params):
    if (
        names is None
        or condition.property != "name_keys"
        or condition.operator not in NAME_OPERATORS
    ):
        return None
    ids = names.candidates(condition.operator, condition.value)
    if ids is None:
        return None
    parameter = f"c{len([k for k in params if k.startswith('c')])}"
    params[parameter] = ids
    return f"{field_owner}.id IN ${parameter}"


@dataclass
class Query:
    nodes: dict[str, Node]
    edges: list[tuple[str, str, str]]
    conditions: list[Condition]
    returns: list[tuple[str, str | None]]
    intent: str = "list"
    descending: bool | None = None
    order: tuple[str, str] | None = None

    def compile(self, schema, generation, required_mentions, names=None):
        if self.intent not in {"list", "count", "boolean", "sum", "avg", "min", "max"}:
            raise ValueError("Unknown question classification")
        covered = set().union(*(n.mentions for n in self.nodes.values()))
        if covered != set(required_mentions) or not self.returns:
            raise ValueError("Query Invalid or Incomplete: entity coverage")
        for node in self.nodes.values():
            if node.label not in schema["types"]:
                raise ValueError("Unknown node type")
        signatures = set(map(tuple, schema["signatures"]))
        relations = {}
        for a, r, b in self.edges:
            # "A|B" is a merged relation alternative; "~" allows either direction.
            undirected = r.startswith("~")
            la, lb = self.nodes[a].label, self.nodes[b].label
            valid = [
                x
                for x in r.lstrip("~").split("|")
                if (la, x, lb) in signatures or (undirected and (lb, x, la) in signatures)
            ]
            if not valid:
                raise ValueError("Unknown schema edge")
            arrow = "]-" if undirected else "]->"
            relations[a, r, b] = ("-[:", "|".join(map(identifier, valid)), arrow)
        # Connected pattern, including implicit property-owner nodes.
        reached = {next(iter(self.nodes))}
        for _ in self.nodes:
            for a, _, b in self.edges:
                if {a, b} & reached:
                    reached.update((a, b))
        if reached != set(self.nodes):
            raise ValueError("Query Invalid or Incomplete: disconnected pattern")
        variables = {key: f"n{i}" for i, key in enumerate(self.nodes)}

        def prop(key, name):
            if key not in self.nodes or name not in schema["types"][self.nodes[key].label]:
                raise ValueError("Property does not belong to node")
            return variables[key] + "." + identifier(name)

        params = {"generation": generation}
        patterns, clauses = {}, {}
        for k, n in self.nodes.items():
            patterns[k], label_clause = node_pattern(variables[k], n.label, schema, params)
            clauses[k] = [label_clause] if label_clause else []
        conditions = {}
        for condition in self.conditions:
            if repr(condition) not in conditions:
                parameter = f"v{len(params)}"
                params[parameter] = condition.value
                field = prop(condition.node, condition.property)
                conditions[repr(condition)] = condition_sql(condition.operator, field, parameter)
                candidate = candidate_clause(names, condition, variables[condition.node], params)
                if candidate:
                    clauses[condition.node].insert(0, candidate)
                clauses[condition.node].append(conditions[repr(condition)])
        # §5.2.9: one MATCH-WHERE segment per triple, plus one per constrained lone node.
        segments = []
        for a, r, b in self.edges:
            segments.append(
                (
                    f"MATCH {patterns[a]}{''.join(relations[a, r, b])}{patterns[b]}",
                    [*clauses[a], *clauses[b]],
                )
            )
        in_edges = {x for a, _, b in self.edges for x in (a, b)}
        for k in self.nodes:
            if k not in in_edges:
                segments.append((f"MATCH {patterns[k]}", list(clauses[k])))
        segments = self.refine(segments)
        result = []
        for key, name in self.returns:
            if key not in variables:
                raise ValueError("RETURN node missing from MATCH")
            if name is None and "name" in schema["types"][self.nodes[key].label]:
                name = "name"  # §5.2.9: the default returned property is name
            expression = prop(key, name) if name else variables[key]
            if expression not in result:
                result.append(expression)
        query = " ".join(m + (" WHERE " + " AND ".join(w) if w else "") for m, w in segments)
        if self.intent == "boolean":
            query += " RETURN count(*) > 0 AS answer"
        elif self.intent == "count":
            query += " RETURN count(DISTINCT " + result[0] + ") AS answer"
        elif self.intent in {"sum", "avg", "min", "max"}:
            if len(result) != 1 or self.returns[0][1] is None:
                raise ValueError("Aggregation needs one property")
            query += f" RETURN {self.intent}({result[0]}) AS answer"
        else:
            order = None
            if self.order:
                expression = prop(*self.order)
                if expression not in result:
                    result.append(expression)
                order = result.index(expression)
            query += " RETURN DISTINCT " + ", ".join(
                f"{r} AS answer{i}" for i, r in enumerate(result)
            )
            if order is not None:
                direction = "DESC" if self.descending else "ASC"
                query += f" ORDER BY answer{order} {direction} LIMIT 1"
        return query, params

    def refine(self, segments):
        """§5.2.10: drop a MATCH repeated elsewhere and WHERE conditions already applied."""
        merged = {}
        for match, where in segments:
            merged.setdefault(match, []).extend(where)
        applied, refined, removed_where = set(), [], 0
        for match, where in merged.items():
            kept = []
            for condition in where:
                if condition in applied:
                    removed_where += 1
                    continue
                applied.add(condition)
                kept.append(condition)
            refined.append((match, kept))
        self.refinement = {
            "segments": len(segments),
            "removed_match": len(segments) - len(merged),
            "removed_where": removed_where,
        }
        return refined

    def scope_queries(self, schema, generation, names=None):
        """Record-level relaxation: one query per constrained node, returning its scopes.

        Instances are duplicated per record, so an exact edge may be missing even though
        all constrained things appear in the same record. Callers intersect the scopes.
        """
        queries = []
        for key, node in self.nodes.items():
            conditions = [c for c in self.conditions if c.node == key]
            if not node.mentions or not conditions:
                continue
            params = {"generation": generation}
            segment, clause = node_pattern("n", node.label, schema, params)
            where = [clause] if clause else []
            for i, condition in enumerate(dict.fromkeys(conditions)):
                if condition.property not in schema["types"][node.label]:
                    raise ValueError("Property does not belong to node")
                params[f"v{i}"] = condition.value
                field = "n." + identifier(condition.property)
                candidate = candidate_clause(names, condition, "n", params)
                if candidate:
                    where.insert(0, candidate)
                where.append(condition_sql(condition.operator, field, f"v{i}"))
            queries.append(
                (
                    f"MATCH {segment} WHERE "
                    + " AND ".join(where)
                    + " RETURN DISTINCT n.`source_scopes` AS answer0",
                    params,
                )
            )
        return queries

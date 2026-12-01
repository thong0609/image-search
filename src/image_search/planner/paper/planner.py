"""Algorithm 2 orchestration with Vietnamese image-search adaptations; no LLM fallback.

Adaptations to the paper, each recorded in the trace:
- entities are matched on parser tokens; leading request words and the image word
  ("Tìm ảnh ...") are not entities, the image word anchors the RETURN target;
- relation evidence (§5.2.8) comes from verbs and case markers on the dependency path,
  and attribute values (Color, Material, ...) relate to their owner implicitly;
- pairs that cannot be validated are dropped instead of rejecting the whole query; the
  query keeps the validated component containing the target (partial compilation).
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import asdict

from rapidfuzz import fuzz, process
from rapidfuzz.distance import DamerauLevenshtein

from image_search.adapters.qdrant.metadata import name_key
from image_search.planner.paper.annotations import (
    ATTRIBUTE_TYPES,
    DEPENDENCY_PRIORITY,
    IMAGE_WORDS,
    REQUEST_WORDS,
    SUPERLATIVES,
    WH_DETERMINERS,
)
from image_search.planner.paper.dependency import DependencyGraph, MemoryDependencyGraph
from image_search.planner.paper.mapping import resolve, validate_pair
from image_search.planner.paper.query import Condition, Node, Query
from image_search.planner.paper.relations import group
from image_search.planner.paper.resources import normalize

INTENT_MARKERS = [
    ("bao nhiêu", "count"),
    ("có phải", "boolean"),
    ("tổng", "sum"),
    ("trung bình", "avg"),
]
# §5.2.4 regular expressions: codes and multi-digit numbers inside names ("549", "a1",
# "300k"); single digits are too common ("2 ảnh") to identify an entity.
CODE = re.compile(r"\d{3,}[a-z]*|[a-z]+\d+[a-z0-9]*|\d+[a-z]+")
MATCH_OPERATORS = {"prefix": "prefix", "contains": "contains"}
LOGICAL_WORDS = {"hoặc", "trừ", "ngoại trừ"}
CONTENT_POS = {"NOUN", "PROPN", "ADJ", "NUM", "VERB"}
COMPARISON = re.compile(r"(ít nhất|nhiều nhất|lớn hơn|nhỏ hơn|bằng)?\s*(\d+(?:[.,]\d+)?)\b")
NUMERIC = re.compile(r"\d+|\b[ivxlcdm]+\b")


def depth(by_id, word_id):
    n, seen = 0, set()
    while word_id and word_id not in seen:
        seen.add(word_id)
        word_id = by_id[word_id]["head"]
        n += 1
    return n


def fold(text):
    """Diacritics removal (paper Alg.2 step 1) for queries typed without diacritics."""
    stripped = "".join(
        c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)
    )
    return stripped.replace("đ", "d")


def span_head(by_id, ids):
    """Paper §5.2.4 unified entity phrase: the token whose head lies outside the span."""
    roots = [i for i in ids if by_id[i]["head"] not in ids]
    return min(roots, key=lambda i: (depth(by_id, i), i)) if roots else None


class PaperPlanner:
    def __init__(
        self, resources, schema, nlp, dependency=DependencyGraph, image_search=False, places=None
    ):
        self.resources, self.schema, self.nlp = resources, schema, nlp
        # places: Gazetteer; place names constrain record scopes, not graph patterns.
        self.places = places
        # image_search: every request returns image provenance scopes, not answers.
        self.dependency, self.image_search = dependency, image_search
        self.signatures = [tuple(s) for s in schema["signatures"]]
        self.literals = defaultdict(list)
        for entry in resources.load_dictionary():
            if entry["literal"]:
                self.literals[tuple(entry["literal"].split())].append(entry)
        self.longest = max(map(len, self.literals), default=1)
        self.folded = defaultdict(list)
        for key, entries in self.literals.items():
            self.folded[tuple(fold(" ".join(key)).split())].extend(entries)
        self.literal_text = [" ".join(k) for k in self.literals]
        self._paths = {}
        # Spelling vocabulary: dictionary and place syllables; known multi-word phrases.
        place_keys = [tuple(k.split()) for k in (places.keys if places else ())]
        self.phrases = {k for k in [*self.literals, *place_keys] if len(k) > 1}
        self.vocab = sorted({x for k in [*self.literals, *place_keys] for x in k})
        self.vocab_set = set(self.vocab)
        self.codes = defaultdict(set)
        for key, entries in self.literals.items():
            for syllable in key:
                if CODE.fullmatch(syllable):
                    self.codes[syllable].update(e["owner"] for e in entries if e["kind"] == "value")

    def path_search(self, source, target):
        # Schema paths depend only on the published schema, not on the user query.
        search = getattr(self.resources, "paths", None)
        if search is None:
            return None
        if (source, target) not in self._paths:
            self._paths[source, target] = search(source, target)
        return self._paths[source, target]

    def parse(self, text):
        words, offset = [], 0
        # Separate final punctuation: the tokenizer otherwise splits "cổng." into "cổn" "g.".
        text = re.sub(r"(?<=\w)([.,;:!?])(?=\s|$)", r" \1", text)
        for sentence in self.nlp(text).sentences:
            for w in sentence.words:
                words.append(
                    dict(
                        id=offset + w.id,
                        text=w.text,
                        norm=normalize(w.text),
                        head=offset + w.head if w.head else 0,
                        deprel=w.deprel,
                        upos=w.upos,
                    )
                )
            offset += len(sentence.words)
        self.corrections = self.correct(words)
        return words

    def correct(self, words):
        """§5.2.1 spelling correction: one edit (incl. transposition) per unknown syllable,
        accepted only when it completes a known phrase and the choice is unique."""
        if all(fold(w["norm"]) == w["norm"] for w in words):
            return []  # diacritic-less queries are matched in folded form instead
        flat = [(i, s) for i, w in enumerate(words) for s in w["norm"].split()]
        syllables = [s for _, s in flat]
        fixes = []
        for i, syllable in enumerate(syllables):
            if syllable in self.vocab_set or len(syllable) < 3 or not syllable.isalpha():
                continue
            options = process.extract(
                syllable,
                self.vocab,
                scorer=DamerauLevenshtein.distance,
                score_cutoff=1,
                limit=None,
            )
            valid = []
            for option, _score, _index in options:
                trial = [*syllables[:i], option, *syllables[i + 1 :]]
                if any(
                    tuple(trial[a:b]) in self.phrases
                    for a in range(max(0, i - 3), i + 1)
                    for b in range(max(i + 1, a + 2), min(len(trial), a + 6) + 1)
                ):
                    valid.append(option)
            if len(valid) == 1:
                fixes.append((syllable, valid[0]))
                syllables[i] = valid[0]
        if fixes:
            rebuilt = defaultdict(list)
            for (word, _), syllable in zip(flat, syllables, strict=True):
                rebuilt[word].append(syllable)
            for index, parts in rebuilt.items():
                words[index]["norm"] = " ".join(parts)
        return fixes

    @staticmethod
    def request_frame(words):
        """Leading request words, the image anchor and a final yes/no particle."""
        folded = all(fold(w["norm"]) == w["norm"] for w in words)

        def form(values):
            return values | {fold(v) for v in values} if folded else values

        request, image = form(REQUEST_WORDS), form(IMAGE_WORDS)
        content = [w for w in words if w["norm"]]
        yes_no = (
            len(content) > 2
            and content[-1]["norm"] in form({"không"})
            and any(w["norm"] in form({"có"}) for w in content[:-1])
        )
        excluded, anchor = set(), None
        for index, w in enumerate(content):
            if w["norm"] in request or (yes_no and index == 0 and w["norm"] in form({"có"})):
                excluded.add(w["id"])
                continue
            if w["norm"] in image:
                anchor = w["id"]
            break
        # Image words elsewhere ("có ảnh toàn cảnh") describe the photo, not an entity.
        excluded.update(w["id"] for w in content if w["norm"] in image)
        if yes_no:
            excluded.add(content[-1]["id"])
        return excluded, anchor, yes_no

    def extract(self, words, excluded):
        """Paper §5.2.4 on parser tokens: exact literals, longest span wins, then fuzzy."""
        by_id = {w["id"]: w for w in words}
        # Without any diacritics in the query, match on folded literals instead.
        folded = all(fold(w["norm"]) == w["norm"] for w in words)
        literals = self.folded if folded else self.literals
        units = [(w["id"], s) for w in words for s in w["norm"].split()]
        spans = []
        for i in range(len(units)):
            if i and units[i - 1][0] == units[i][0]:
                continue  # literals start at a token boundary
            for j in range(i + 1, min(len(units), i + self.longest) + 1):
                if j < len(units) and units[j][0] == units[j - 1][0]:
                    continue  # ... and end at one
                key = tuple(s for _, s in units[i:j])
                ids = {wid for wid, _ in units[i:j]}
                if key in literals and not ids & excluded:
                    spans.append((i, j, key, ids))
        hits, taken = [], set()
        for i, j, key, ids in sorted(spans, key=lambda s: (s[0] - s[1], s[0])):
            if taken & set(range(i, j)):
                continue
            taken.update(range(i, j))
            hits.append(
                dict(
                    text=" ".join(key),
                    start=i,
                    tokens=sorted(ids),
                    head=span_head(by_id, ids),
                    candidates=literals[key],
                    match="exact",
                )
            )
        covered = {t for h in hits for t in h["tokens"]}
        start_of = {}
        for index, (wid, _) in enumerate(units):
            start_of.setdefault(wid, index)
        # Fuzzy correction keeps numeric identity and never overrides exact spans.
        for w in words:
            if w["id"] in covered | excluded or w["upos"] not in {"NOUN", "PROPN"}:
                continue
            if len(w["norm"]) < 4:
                continue
            options = process.extract(
                w["norm"], self.literal_text, scorer=fuzz.ratio, score_cutoff=95, limit=2
            )
            if not options or (len(options) > 1 and options[0][1] == options[1][1]):
                continue
            candidate = options[0][0]
            if NUMERIC.findall(w["norm"]) != NUMERIC.findall(candidate):
                continue
            hits.append(
                dict(
                    text=candidate,
                    start=start_of[w["id"]],
                    tokens=[w["id"]],
                    head=w["id"],
                    candidates=self.literals[tuple(candidate.split())],
                    match="fuzzy",
                )
            )
        covered = {t for h in hits for t in h["tokens"]}
        for w in words:
            if w["id"] in covered | excluded or not CODE.fullmatch(w["norm"]):
                continue
            owners = self.codes.get(w["norm"], set())
            if owners:
                hits.append(
                    dict(
                        text=w["norm"],
                        start=start_of[w["id"]],
                        tokens=[w["id"]],
                        head=w["id"],
                        candidates=[
                            dict(
                                literal=w["norm"],
                                kind="value",
                                owner=owner,
                                property="name_keys",
                                value=name_key(w["norm"]),
                                match="contains",
                            )
                            for owner in sorted(owners)
                        ],
                        match="regex",
                    )
                )
        return sorted(hits, key=lambda h: h["start"])

    @staticmethod
    def targets(mentions, words, anchor, conjunctions):
        by_id = {w["id"]: w for w in words}
        if anchor:
            # Image request: the noun phrase attached to the image word is the target.
            # Attribute values (Color, Material, ...) describe the target, they are not it.
            nouns = [
                m for m in mentions if not {c["owner"] for c in m["candidates"]} <= ATTRIBUTE_TYPES
            ] or mentions
            near = [m for m in nouns if anchor in {m["head"], by_id[m["head"]]["head"]}]
            if not near:
                graph = MemoryDependencyGraph(None, words, {})
                distance = {}
                for m in nouns:
                    found = graph.path(anchor, m["head"])
                    if found:
                        distance[m["id"]] = len(found[0])
                if distance:
                    near = [m for m in nouns if distance.get(m["id"]) == min(distance.values())]
            ids = [min(near, key=lambda m: m["start"])["id"]] if near else []
        else:
            # Alg.1 pronouns are mentions typed by their schema node ("ai" → Person);
            # determiners ("nào", "gì") mark the noun they attach to.
            ids = [
                m["id"] for m in mentions if any(c["kind"] == "pronoun" for c in m["candidates"])
            ]
            marked = {w["head"] for w in words if w["norm"] in WH_DETERMINERS}
            ids += [m["id"] for m in mentions if m["head"] in marked and m["id"] not in ids]
            if not ids:
                ids = [
                    m["id"]
                    for m in mentions
                    if by_id[m["head"]]["deprel"].split(":")[0] in {"obj", "nsubj", "root"}
                ]
        # Conjoined targets expand the RETURN group (paper §5.2.6 consolidation).
        changed = True
        while changed:
            changed = False
            heads = {mentions[i]["head"] for i in ids}
            for c in conjunctions:
                if {c["source"], c["target"]} & heads:
                    for m in mentions:
                        if m["head"] in {c["source"], c["target"]} and m["id"] not in ids:
                            ids.append(m["id"])
                            changed = True
        return ids

    def plan(self, text):
        trace = {"mode": "unresolved", "stages": {}, "errors": [], "dropped": []}
        key = normalize(text)
        trace["stages"]["preprocessing"] = key
        words = self.parse(text)
        by_id = {w["id"]: w for w in words}
        trace["stages"]["syntax"] = words
        trace["stages"]["spelling"] = self.corrections
        excluded, anchor, yes_no = self.request_frame(words)
        trace["stages"]["request"] = {
            "excluded": sorted(excluded),
            "image_anchor": anchor,
            "yes_no": yes_no,
        }
        locations = self.places.mentions(words, excluded) if self.places else []
        trace["stages"]["locations"] = locations
        excluded |= {t for location in locations for t in location["tokens"]}
        hits = self.extract(words, excluded)
        mentions, relations = [], []
        for hit in hits:
            entity = [c for c in hit["candidates"] if c["kind"] != "relation"]
            relation = [c for c in hit["candidates"] if c["kind"] == "relation"]
            if entity:
                mentions.append({**hit, "id": len(mentions), "candidates": entity})
            if relation:
                relations.append({**hit, "candidates": relation})
        trace["stages"]["extraction"] = {"entities": mentions, "relations": relations}

        intent = next((v for marker, v in INTENT_MARKERS if marker in key), "list")
        if yes_no and intent == "list":
            intent = "boolean"
        if anchor or self.image_search:
            intent = "image"
        trace["stages"]["question_classification"] = intent
        if not mentions:
            trace["errors"].append("no_entity")
            return None, trace
        folded = all(fold(w["norm"]) == w["norm"] for w in words)
        logical = LOGICAL_WORDS | {"không"}
        logical |= {fold(x) for x in logical} if folded else set()
        negation = [w["norm"] for w in words if w["norm"] in logical and w["id"] not in excluded]
        if negation:
            # Dropping a negated constraint would turn it into a positive one.
            trace["errors"].append("logical_operator_requires_explicit_scope:" + negation[0])
            return None, trace

        with self.dependency(self.resources, words, DEPENDENCY_PRIORITY) as dependency:
            pairs = dependency.pairs([dict(id=m["id"], head=m["head"]) for m in mentions])
            conjunctions = dependency.conjunctions()
        trace["stages"]["dependency_pairs"] = pairs
        trace["stages"]["conjunctions"] = conjunctions
        target_ids = self.targets(mentions, words, anchor, conjunctions)
        trace["stages"]["targets"] = list(target_ids)

        mappings = []
        for pair in pairs:
            path = set(pair["path"])
            # §5.2.8 adapted: relation literals on the path or attached to it as case markers.
            explicit = {
                c["owner"]
                for hit in relations
                if path & set(hit["tokens"]) or by_id[hit["head"]]["head"] in path
                for c in hit["candidates"]
            }
            for a in pair["source"]:
                for b in pair["target"]:
                    if a == b:
                        continue
                    allowed = explicit | self.implicit_relations(mentions[a], mentions[b], pair)
                    options = validate_pair(
                        self.schema,
                        mentions[a]["candidates"],
                        mentions[b]["candidates"],
                        allowed,
                        self.path_search if hasattr(self.resources, "paths") else None,
                    )
                    choice = resolve(options, explicit)
                    if choice is None:
                        reason = "ambiguous_pair" if options else "unvalidated_pair"
                        trace["dropped"].append(
                            f"{reason}:{mentions[a]['text']}:{mentions[b]['text']}"
                        )
                        continue
                    mappings.append((a, b, choice, len(pair["path"])))
        trace["stages"]["schema_validation"] = mappings

        # Pairs touching the target and syntactically closer pairs are committed first.
        targets = set(target_ids)
        mappings.sort(key=lambda m: (not {m[0], m[1]} & targets, m[3]))
        chosen, selected, seen_pairs = {}, [], set()
        for a, b, (left, right, path), _ in mappings:
            pairkey = tuple(sorted((a, b)))
            if pairkey in seen_pairs:
                continue
            if chosen.get(a, left) != left or chosen.get(b, right) != right:
                trace["dropped"].append(f"conflicting_type:{mentions[a]['text']}")
                continue
            seen_pairs.add(pairkey)
            chosen[a], chosen[b] = left, right
            selected.append((a, b, left, right, path))
        for mid in list(target_ids):
            if mid not in chosen:
                if len(mentions[mid]["candidates"]) == 1:
                    chosen[mid] = mentions[mid]["candidates"][0]
                else:
                    trace["dropped"].append("ambiguous_target:" + mentions[mid]["text"])
                    target_ids.remove(mid)
        if not target_ids:
            trace["errors"].append("unresolved_return_target")
            return None, trace

        # Keep the validated component that contains the (first) target.
        component, frontier = {target_ids[0]}, [target_ids[0]]
        while frontier:
            current = frontier.pop()
            for a, b, *_ in selected:
                if current in (a, b):
                    other = b if current == a else a
                    if other not in component:
                        component.add(other)
                        frontier.append(other)
        selected = [s for s in selected if s[0] in component]
        chosen = {mid: c for mid, c in chosen.items() if mid in component}
        target_ids = [mid for mid in target_ids if mid in component]
        for m in mentions:
            if m["id"] not in component:
                trace["dropped"].append("mention:" + m["text"])

        query = Query({}, [], [], [], "list" if intent == "image" else intent)
        equivalents = {}

        def variable(mid):
            while mid in equivalents:
                mid = equivalents[mid]
            return f"m{mid}"

        for a, b, _left, _right, path in selected:
            if not path:
                # Consolidated property groups share one owning node before construction.
                root_a, root_b = variable(a), variable(b)
                if root_a != root_b:
                    equivalents[int(root_b[1:])] = int(root_a[1:])
        for mid, candidate in chosen.items():
            var = variable(mid)
            query.nodes.setdefault(var, Node(var, candidate["owner"])).mentions.add(mid)
        for a, b, _left, _right, path in selected:
            current, vb = variable(a), variable(b)
            for index, (source, relation, target, reverse) in enumerate(path):
                end = vb if index == len(path) - 1 else f"x{len(query.nodes)}"
                query.nodes.setdefault(end, Node(end, source if reverse else target))
                edge = (end, relation, current) if reverse else (current, relation, end)
                query.edges.append(edge)
                current = end
        for mid, entry in chosen.items():
            if entry["kind"] == "value":
                query.conditions.append(
                    Condition(
                        variable(mid),
                        entry["property"],
                        MATCH_OPERATORS.get(entry.get("match"), "member"),
                        entry["value"],
                    )
                )
        for mid in target_ids:
            entry = chosen[mid]
            if intent == "image":
                # Image retrieval needs the provenance scope, not an answer property.
                query.returns.append((variable(mid), "source_scopes"))
            else:
                prop = entry["property"] if entry["kind"] == "property" else None
                query.returns.append((variable(mid), prop))
        for mention in mentions:
            entry = chosen.get(mention["id"])
            if not entry or entry["kind"] != "property":
                continue
            tail = " ".join(w["norm"] for w in words if w["id"] > max(mention["tokens"]))
            match = COMPARISON.match(tail)
            if match:
                operator = {"ít nhất": ">=", "nhiều nhất": "<=", "lớn hơn": ">", "nhỏ hơn": "<"}
                query.conditions.append(
                    Condition(
                        variable(mention["id"]),
                        entry["property"],
                        operator.get(match[1], "="),
                        float(match[2].replace(",", ".")),
                    )
                )
        # §5.2.9 ranking: "X có Y lớn nhất" orders X by property Y (not followed by a number).
        superlative = next(
            (d for m, d in SUPERLATIVES.items() if re.search(re.escape(m) + r"(?!\s*\d)", key)),
            None,
        )
        ranked = [
            (variable(m["id"]), chosen[m["id"]]["property"])
            for m in mentions
            if chosen.get(m["id"], {}).get("kind") == "property"
        ]
        if superlative is not None and intent != "image":
            if not ranked:
                trace["dropped"].append("superlative_without_property")
            elif query.returns == [ranked[0]]:
                query.intent = "max" if superlative else "min"
            else:
                query.order, query.descending = ranked[0], superlative
        trace["stages"]["selected_pairs"] = [
            dict(
                source=mentions[a]["text"],
                target=mentions[b]["text"],
                relations=[edge[1] for edge in path],
                groups=sorted(
                    {group(r) or r for edge in path for r in edge[1].lstrip("~").split("|")}
                ),
            )
            for a, b, _left, _right, path in selected
        ]
        covered = {t for h in hits for t in h["tokens"]} | excluded
        wh = WH_DETERMINERS | {
            normalize(p) for values in self.schema.get("pronouns", {}).values() for p in values
        }
        trace["stages"]["residual"] = [
            w["text"]
            for w in words
            if w["id"] not in covered and w["upos"] in CONTENT_POS and w["norm"] not in wh
        ]
        trace["stages"]["triples"] = asdict(query)
        for node in trace["stages"]["triples"]["nodes"].values():
            node["mentions"] = sorted(node["mentions"])
        trace["stages"]["coverage"] = {"mentions": len(mentions), "kept": len(component)}
        try:
            # §5.2.11 against the kept component; dropped mentions are listed in the trace.
            names = getattr(self.resources, "name_index", None)
            cypher, params = query.compile(
                self.schema, self.resources.generation, component, names=names
            )
        except ValueError as error:
            trace["errors"].append(str(error))
            return None, trace
        trace["stages"]["query_refinement"] = {
            "cypher": cypher,
            "parameters": params,
            **query.refinement,
        }
        trace["stages"]["relaxed"] = query.scope_queries(
            self.schema,
            self.resources.generation,
            names=getattr(self.resources, "name_index", None),
        )
        trace["stages"]["query_validation"] = "valid"
        trace["mode"] = "compiled" if len(component) == len(mentions) else "partial"
        return (cypher, params), trace

    def implicit_relations(self, left, right, pair):
        """Attribute values modify their owner directly ("cổng trắng"): no relation word."""
        attributes = [
            m for m in (left, right) if {c["owner"] for c in m["candidates"]} <= ATTRIBUTE_TYPES
        ]
        if len(attributes) != 1 or len(pair["path"]) > 3:
            return set()
        owners = {c["owner"] for c in attributes[0]["candidates"]}
        return {r for a, r, b in self.signatures if b in owners or a in owners}

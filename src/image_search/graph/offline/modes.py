"""Extraction modes for the offline graph pipeline.

- ``llm``: the original free-form LLM extraction (kept for existing runs/jobs).
- ``rules``: rule-based Vietnamese extraction only; no network call.
- ``hybrid``: rule facts plus closed-schema LLM additions grounded in the record text.

Rules and hybrid both emit the existing triples contract (relations are the closed
groups of `planner/paper/relations.py`) plus per-record entity types, so the registry,
normalization, staging and publish steps stay unchanged.
"""

import inspect
import json
import re
from threading import Lock

from image_search.graph.offline import hybrid, rules
from image_search.graph.offline.models import Extraction, digest, name_key
from image_search.planner.paper import relations as relation_groups
from image_search.planner.paper import types as type_rules

MODES = ("llm", "rules", "hybrid")
CLOSED_RELATIONS = set(hybrid.RELATIONS)
RULES_VERSION = digest([inspect.getsource(m) for m in (rules, type_rules, relation_groups)])


def graph_mode(root):
    """Extraction mode chosen for an import job; jobs created before modes keep "llm"."""
    mode = root.get("payload", {}).get("graph", {}).get("mode", "llm")
    if mode not in MODES:
        raise ValueError("Chế độ trích xuất không hợp lệ")
    return mode


class RuleExtractor:
    """Stanza pipeline shared by workers (the parser itself is not thread-safe)."""

    def __init__(self, nlp=None, stanza_dir=None):
        self._nlp, self.stanza_dir, self.lock = nlp, stanza_dir, Lock()

    def nlp(self):
        if self._nlp is None:
            import stanza

            from image_search.planner.paper.service import PaperSettings

            self._nlp = stanza.Pipeline(
                "vi",
                dir=self.stanza_dir or PaperSettings().stanza_dir,
                package="default_fast",
                processors="tokenize,pos,lemma,depparse",
                lemma_use_identity=True,
                use_gpu=False,
                download_method=None,
                verbose=False,
            )
        return self._nlp

    def parse(self, text):
        words, offset = [], 0
        with self.lock:
            document = self.nlp()(rules.tidy(text)) if text.strip() else None
        for sentence in document.sentences if document else []:
            for w in sentence.words:
                words.append(
                    dict(
                        id=offset + w.id,
                        text=w.text,
                        head=offset + w.head if w.head else 0,
                        deprel=w.deprel,
                        upos=w.upos,
                    )
                )
            offset += len(sentence.words)
        return words

    def record(self, record):
        """(triples, {name_key: type}) for one record, in the triples contract."""
        extraction = rules.extract(self.parse(record.get("caption") or ""))
        display = {key: name for key, (name, _kind) in extraction.entities.items()}
        types = {name_key(name): kind for name, kind in extraction.entities.values()}
        triples = [[display[f.source], f.relation, display[f.target]] for f in extraction.facts]
        return clean(triples), types


def clean(triples):
    """Drop self-loops and duplicates (by name key), as the contract requires."""
    seen, result = set(), []
    for a, relation, b in triples:
        if not a.strip() or not b.strip() or not re.fullmatch(r"[A-Z][A-Z0-9_]*", relation):
            continue
        key = (name_key(a), relation, name_key(b))
        if key[0] != key[2] and key not in seen:
            seen.add(key)
            result.append([a, relation, b])
    return result


def rule_output(group, extractor):
    """Extraction output + types for a group, rules only."""
    records, types = [], {}
    for record in group["records"]:
        triples, record_types = extractor.record(record)
        records.append({"record_id": record["record_id"], "triples": triples})
        types[record["record_id"]] = record_types
    Extraction.model_validate({"records": records}).check_input(group)
    return {"records": records}, types


def hybrid_request(group, extractor):
    """Prompt input (records with their rule facts) and the rule results to merge with."""
    base, types = rule_output(group, extractor)
    facts = {r["record_id"]: r["triples"] for r in base["records"]}
    prompt_input = {
        "entity_id": group["entity_id"],
        "records": [
            dict(
                record_id=r["record_id"],
                entity_name=r.get("entity_name", ""),
                caption=r.get("caption", ""),
                rule_facts=facts[r["record_id"]],
            )
            for r in group["records"]
        ],
    }
    return prompt_input, base, types


def hybrid_output(content, group, base, types):
    """Merge closed-schema LLM additions into the rule output.

    Unknown record ids are ignored and missing records keep their rule facts, so a
    partially wrong answer never discards rule facts. Ungrounded facts are dropped.
    """
    answer = json.loads(content)
    records = {r["record_id"]: r for r in group["records"]}
    merged = {r["record_id"]: list(r["triples"]) for r in base["records"]}
    types = {k: dict(v) for k, v in types.items()}
    dropped = 0
    for item in answer.get("records", []):
        record = records.get(item.get("record_id"))
        if record is None:
            continue
        text = dict(entity_name=record.get("entity_name", ""), caption=record.get("caption", ""))
        for fact in item.get("facts", []):
            if fact.get("relation") not in CLOSED_RELATIONS or not hybrid.grounded(fact, text):
                dropped += 1
                continue
            merged[record["record_id"]].append([fact["source"], fact["relation"], fact["target"]])
            record_types = types.setdefault(record["record_id"], {})
            for end in ("source", "target"):
                if record_types.get(name_key(fact[end]), "Object") == "Object":
                    record_types[name_key(fact[end])] = fact[end + "_type"]
    output = {"records": [{"record_id": rid, "triples": clean(merged[rid])} for rid in records]}
    Extraction.model_validate(output).check_input(group)
    return output, types, dropped

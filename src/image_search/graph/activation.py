"""Combine approved fact provenance into a complete serving generation."""

from image_search.graph.offline.models import digest


def combine(old, incoming, records):
    sources = {r["record_id"]: r for r in records}
    entities, relations, facts = {}, {}, {}
    # A replacement extraction owns every record present in its input, including empty triples.
    replaced = {r["record_id"] for r in incoming["sources"]} if incoming else set()
    for artifact, replace in ((old, True), (incoming, False)):
        if not artifact:
            continue
        for entity in artifact["entities"]:
            refs = set(entity["record_ids"]) & sources.keys()
            if replace:
                refs -= replaced
            if not refs:
                continue
            current = entities.setdefault(entity["id"], {**entity, "record_ids": [], "aliases": []})
            current["record_ids"] = sorted(set(current["record_ids"]) | refs)
            current["aliases"] = sorted(
                set(current["aliases"])
                | set(entity["aliases"])
                | {entity["name"]} - {current["name"]}
            )
        for relation in artifact["relations"]:
            relations[relation["id"]] = relation
        for fact in artifact["facts"]:
            refs = set(fact["record_ids"]) & sources.keys()
            if replace:
                refs -= replaced
            if not refs or fact["source"] not in entities or fact["target"] not in entities:
                continue
            current = facts.setdefault(fact["id"], {**fact, "record_ids": []})
            current["record_ids"] = sorted(set(current["record_ids"]) | refs)
    used = {f["relation"] for f in facts.values()}
    artifact = {
        "entities": sorted(entities.values(), key=lambda r: r["id"]),
        "relations": sorted((r for k, r in relations.items() if k in used), key=lambda r: r["id"]),
        "facts": sorted(facts.values(), key=lambda r: r["id"]),
        "sources": [
            {**r, "caption": r.get("mo_ta", r.get("caption", ""))}
            for r in sorted(sources.values(), key=lambda r: r["record_id"])
        ],
        "extraction_sha256": digest([old, incoming]),
        "decisions": {},
    }
    return {**artifact, "generation": digest(artifact)}

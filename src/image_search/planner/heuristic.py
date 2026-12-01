"""Local request parser with conservative catalog linking and explicit target boundaries."""

import re
from collections import defaultdict
from dataclasses import dataclass

from rapidfuzz import fuzz, process

from image_search.adapters.qdrant.metadata import name_key
from image_search.planner.draft import QueryDraft, compile_plan
from image_search.planner.local_text import (
    COORDINATION,
    NEGATION,
    RELATION,
    clean,
    folded,
    strip_request,
)
from image_search.planner.schemas import QueryPlan

VERSION = "heuristic-v2"
VIEWS = (
    r"ben trong|phia trong|ben ngoai|mat tien|toan canh|can canh|"
    r"ban ngay|ban dem|phoi canh|thi cong"
)
# Whitelist visual words; arbitrary remaining text must never disappear from the plan.
VISUAL = set(
    "anh hinh chup goc nhin tu tren cao xuong ben trong ngoai phia mat tien toan canh "
    "can cong chinh khu vuc trung bay khong gian nhan hieu thuong thoi trang "
    "co nhin thay xe co cay xanh tuong be boi ho nuoc thuyen may bay duong ray san ga "
    "ban tho qua chuong dong cong trinh toa nha san bong van dong mai che do mau trang "
    "dem ngay den trang tri cao tang chi tiet kien truc thi cong dang con giai doan "
    "vao luc hoang hon chieu muon cac can biet thu phong cho ghe quay ve hang hoa "
    "duoc san do khung canh dam dong ghe thuyen song ban ve phoi canh mat bang "
    "thap tang nha pho kinh cua so do den vang nhat duong chay khuon vien".split()
)
CONNECTORS = {"o", "tai", "cua", "thuoc", "trong", "cho"}


def word_char(char):
    return char.isalnum() or char == "_"


def whole_word(text, part):
    """First occurrence of part not touching word characters, like (?<!\\w)part(?!\\w).

    Plain substring search: compiling one regex per catalog name exceeds the re cache.
    """
    start = text.find(part)
    while start != -1:
        end = start + len(part)
        if (start == 0 or not word_char(text[start - 1])) and (
            end == len(text) or not word_char(text[end])
        ):
            return start, end
        start = text.find(part, start + 1)
    return None


@dataclass(frozen=True)
class Decision:
    plan: QueryPlan | None
    reason: str
    version: str = VERSION

    def metadata(self):
        return {
            "route": "heuristic" if self.plan else "whole_query",
            "reason": self.reason,
            "version": self.version,
        }


class HeuristicPlanner:
    def __init__(self, entities=()):
        owners = defaultdict(set)
        self.canonical = {}
        for entity in entities:
            eid = entity["entity_id"]
            self.canonical[eid] = entity["name"]
            for alias in (entity["name"], *entity.get("aliases", [])):
                owners[name_key(alias)].add(eid)
        self.owners = owners
        self.names = {key: next(iter(ids)) for key, ids in owners.items() if len(ids) == 1 and key}
        self.keys = sorted(self.names, key=len, reverse=True)

    def named(self, text):
        return name_key(text) in self.names

    @staticmethod
    def visual(text):
        words = text.split()
        return bool(words) and all(w in VISUAL | CONNECTORS for w in words)

    def link(self, key):
        """Whole name, then one embedded name with understood residual visual text."""
        if key in self.owners:
            eid = self.names.get(key)
            return (eid, "", "exact_name") if eid else None
        candidates = []
        for alias in self.keys:
            span = whole_word(key, alias)
            if span is None:
                continue
            before, after = key[: span[0]].strip(), key[span[1] :].strip()
            # A location after a linked name is not silently converted to an image attribute.
            if after and (after.split()[0] in {"o", "tai", "thuoc"} or not self.visual(after)):
                continue
            if before and not self.visual(before):
                continue
            if before and not re.search(r"\b(o|tai|cua|thuoc|trong|xuong)\s*$", before):
                if not re.fullmatch(rf"(?:{VIEWS}|cong)(?: cua)?", before):
                    continue
            candidates.append((self.names[alias], (before + " " + after).strip(), "embedded_name"))
        if len({c[0] for c in candidates}) == 1:
            return candidates[0]
        if candidates:
            return None
        # Fuzzy only a whole name/scope, never a partial or token-set match.
        variants = [(key, "")]
        for match in re.finditer(r"\b(?:o|tai|cua|trong)\s+", key):
            prefix = key[: match.end()].strip()
            if self.visual(prefix):
                variants.append((key[match.end() :], prefix))
        for candidate, residual in variants:
            if (
                len(candidate) < 10
                or NEGATION.search(candidate)
                or RELATION.search(candidate)
                or COORDINATION.search(candidate)
            ):
                continue
            matches = process.extract(
                candidate, self.owners.keys(), scorer=fuzz.ratio, limit=None, score_cutoff=82
            )
            scores = {}
            for alias, score, _ in matches:
                for eid in self.owners[alias]:
                    scores[eid] = max(scores.get(eid, 0), score)
            ranked = sorted(scores.items(), key=lambda item: -item[1])
            if (
                not ranked
                or ranked[0][1] <= 90
                or (len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 8)
            ):
                continue
            eid = ranked[0][0]
            best = next(a for a, _, _ in matches if eid in self.owners[a])
            if re.findall(r"\d+", candidate) != re.findall(r"\d+", best):
                continue
            # Do not swallow an extra qualifier (including locations) as a spelling error.
            if len(candidate.split()) != len(best.split()):
                continue
            return eid, residual, "fuzzy_name"
        return None

    def target(self, text):
        text, count = strip_request(text)
        key = name_key(text)
        linked = self.link(key)
        if not linked and key.startswith("cua "):
            linked = self.link(key[4:])
        if linked:
            eid, residual, reason = linked
            # Negation or relation outside the linked proper name is never discarded.
            if (
                NEGATION.search(residual.replace("khong gian", ""))
                or RELATION.search(residual.replace("thuoc", ""))
                or re.search(r"\b(?:ben trong|ben ngoai|trong) .+ co\b", residual)
            ):
                return None
            name = self.canonical[eid]
        else:
            if (
                key in self.owners
                or NEGATION.search(key.replace("khong gian", ""))
                or RELATION.search(key)
                or COORDINATION.search(folded(text))
            ):
                return None
            if not self.visual(key) or any(w in key.split() for w in ["o", "tai", "cua", "thuoc"]):
                return None
            # Unnamed containers with an identifying description need graph reasoning.
            if re.search(r"\b(ben trong|ben ngoai|trong) .+ co\b", key):
                return None
            name, reason = None, "visual_description"
        return {
            "image_subject": text,
            "image_text": text,
            "entities": []
            if name is None
            else [
                {
                    "id": "e1",
                    "mention": name,
                    "proper_name": name,
                    "kind": None,
                    "category": None,
                    "relation_groups": [],
                }
            ],
            "conditions": [],
            "count": count,
        }, reason

    def decide(self, query):
        text, count = strip_request(query)
        if not text:
            return Decision(None, "empty_query")
        one = self.target(query)
        if one:
            targets, reason = [one[0]], one[1]
        else:
            # Scope-first views: commas inside the place name remain untouched.
            match = re.fullmatch(r"voi (.+), (?:tim|lay|cho xem) (.+)", folded(text))
            scope = None
            body = text
            if match:
                scope = text[match.start(1) : match.end(1)]
                body = text[match.start(2) : match.end(2)]
            list_body = clean(query)
            list_match = re.fullmatch(
                r"(?:(?:minh can lam slide, )?(?:lay|tim)(?: giup)? )?"
                r"([1-9]\d?|mot|hai|ba) (?:anh|hinh) cho moi (?:noi|muc)(?::|, gom) (.+)",
                folded(list_body),
            )
            if list_match:
                word = list_match[1]
                count = {"mot": 1, "hai": 2, "ba": 3}.get(word) or int(word)
                body = list_body[list_match.start(2) :]
            # Try every boundary, so a conjunction inside a known name stays in that name.
            targets = self.split_targets(body, scope)
            if not targets:
                key = name_key(text)
                reason = (
                    "negation"
                    if NEGATION.search(key)
                    else "relation_or_reference"
                    if RELATION.search(key)
                    else "unsupported_grammar_or_unknown_name"
                )
                return Decision(None, reason)
            reason = "explicit_targets"
            if scope or list_match:
                for target in targets:
                    if target["count"] is None:
                        target["count"] = count
        if count is not None:
            targets[0]["count"] = count
        draft = QueryDraft.model_validate({"targets": targets, "clarification_question": None})
        return Decision(compile_plan(draft, query), reason)

    def split_targets(self, text, scope=None, depth=0):
        if depth >= 4:
            return None
        for boundary in re.finditer(r"\s+va\s+|;\s*", folded(text)):
            left, right = text[: boundary.start()], text[boundary.end() :]
            if scope:
                left += " ở " + scope
            a = self.target(left)
            if not scope:
                # Shared name follows the second explicit view.
                view = re.fullmatch(rf"(?:{VIEWS})", name_key(strip_request(left)[0]))
                shared = re.fullmatch(
                    rf"(?:{VIEWS}) (?:cua |o |tai )?(.+)", name_key(strip_request(right)[0])
                )
                if not scope and view and shared and self.named(shared[1]):
                    a = self.target(left + " ở " + self.canonical[self.names[shared[1]]])
            if a is None:
                continue
            b = self.target(right + (" ở " + scope if scope else ""))
            if b:
                # A bare attribute joined by “and” is not a second requested image.
                if not scope and not a[0]["entities"] and not b[0]["entities"]:
                    if not re.search(r"\b(?:anh|hinh)\b", folded(right)):
                        continue
                return [a[0], b[0]]
            rest = self.split_targets(right, scope, depth + 1)
            if rest:
                return [a[0], *rest]
        return None

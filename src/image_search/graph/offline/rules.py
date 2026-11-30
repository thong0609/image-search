"""Rule-based Vietnamese fact extraction from trusted captions (no LLM).

Same parser as the query planner (Stanza). Noun phrases become entities; attribute
adjectives and material/colour compounds become attribute entities; case markers and
verbs between phrases map to the closed relation groups of `planner/paper/relations.py`.
Only what the caption states is extracted. Experimental: see
docs/plans/rule-based-graph-extraction.md.
"""

import re
from dataclasses import dataclass, field

from image_search.planner.paper.relations import GROUPS
from image_search.planner.paper.resources import normalize
from image_search.planner.paper.types import corrected_type

# Attribute vocabulary (reviewed resource) → attribute type.
ATTRIBUTES = {
    "Color": [
        "đỏ",
        "xanh",
        "trắng",
        "vàng",
        "đen",
        "xám",
        "hồng",
        "tím",
        "cam",
        "nâu",
        "be",
        "bạc",
        "xanh lá",
        "xanh dương",
        "xanh lam",
        "xanh mướt",
        "xanh biếc",
        "xanh rêu",
        "vàng nhạt",
        "đỏ tươi",
        "trắng sáng",
        "nhiều màu",
        "sặc sỡ",
        "đen trắng",
    ],
    "Material": [
        "gỗ",
        "đá",
        "gạch",
        "sắt",
        "kính",
        "thép",
        "bê tông",
        "tre",
        "nứa",
        "tre nứa",
        "đồng",
        "ngói",
        "kim loại",
        "nhựa",
        "vải",
        "đất",
        "inox",
        "nhôm",
        "đá vôi",
        "lá",
    ],
    "Shape": ["tròn", "vuông", "vòm", "cong", "tam giác", "uốn lượn", "chữ nhật", "lục giác"],
}
ATTRIBUTE_RELATION = {
    "Color": "HAS_COLOR",
    "Material": "MADE_OF",
    "Shape": "HAS_SHAPE",
    "Dimension": "HAS_SIZE",
    "Style": "HAS_STYLE",
    "State": "HAS_STATE",
    "Time": "HAS_TIME",
}
# Head nouns → entity type, longest match first (extends types.HEADS for common heads).
# Quantifiers and collective/frame nouns: the type comes from the noun that follows.
WRAPPERS = [
    "một",
    "hai",
    "ba",
    "bốn",
    "năm",
    "các",
    "những",
    "nhiều",
    "vài",
    "mấy",
    "chiếc",
    "cái",
    "con",
    "bức",
    "tấm",
    "khối",
    "hệ thống",
    "nhóm",
    "đoàn",
    "dòng",
    "hàng loạt",
    "loạt",
    "khu vực",
    "toàn bộ",
    "phần",
    "góc",
    "khung",
]
EXTRA_HEADS = {
    "Place": [
        "đô thị",
        "nhà",
        "tòa",
        "tòa tháp",
        "công trình",
        "dãy nhà",
        "dãy phố",
        "dãy",
        "căn",
        "phân khu",
        "cánh đồng",
        "di tích",
        "quần thể",
        "bãi",
        "bãi biển",
        "bờ biển",
        "khu phố",
        "nhà hàng",
        "quán",
        "trạm",
        "nhà chờ",
        "nhà xe",
        "lăng mộ",
        "nghĩa trang liệt sĩ",
        "khu dân cư",
        "khu vui chơi",
        "trường học",
        "công viên nước",
        "đảo",
    ],
    "PlacePart": [
        "không gian",
        "lối",
        "mặt",
        "mặt cỏ",
        "cột",
        "hàng cột",
        "trụ",
        "bậc",
        "bậc thang",
        "tầng",
        "phòng",
        "tiện ích",
        "tuyến đường",
        "tuyến",
        "lòng đường",
        "đường đi",
        "đường đua",
        "khán đài",
        "mái vòm",
        "mái nhà",
        "sân khấu",
        "vòm",
        "hiên",
        "lan can",
    ],
    "Object": [
        "biển hiệu",
        "biển",
        "biển tên",
        "biển báo",
        "xe",
        "xe cộ",
        "xe máy",
        "xe khách",
        "xe buýt",
        "ô tô",
        "máy bay",
        "thuyền",
        "tàu",
        "ghe",
        "đèn",
        "đèn lồng",
        "ghế",
        "hàng ghế",
        "ghế ngồi",
        "bàn",
        "bàn thờ",
        "cờ",
        "băng rôn",
        "tượng",
        "logo",
        "quần áo",
        "áo",
        "trang phục",
        "túi xách",
        "phụ kiện",
        "kệ",
        "giá",
        "giá treo",
        "thiết bị",
        "phương tiện",
        "bản vẽ",
        "bản đồ",
        "mô hình",
        "sản phẩm",
        "đồ",
        "vé",
        "bảng",
        "màn hình",
        "mannequin",
        "hàng hóa",
        "giày dép",
        "chuông",
        "lư hương",
        "bia",
    ],
    "Concept": [
        "dự án",
        "thiết kế",
        "cảnh quan",
        "khung cảnh",
        "quá trình",
        "giai đoạn",
        "thời trang",
        "chi tiết",
        "vị trí",
        "quy hoạch",
        "thương hiệu",
        "thương mại",
        "chức năng",
        "phong cách",
        "nghệ thuật",
        "kiến trúc",
        "tổng thể",
        "tông màu",
        "bố cục",
        "thông tin",
        "điền kinh",
    ],
    "Person": ["đám đông", "người dân", "cư dân", "khách hàng", "thanh niên", "bộ đội"],
    "Event": ["lễ hội", "trận", "trận đấu", "lễ", "chiến dịch", "sự kiện", "buổi lễ"],
    "SceneElement": ["ánh", "nắng", "trời", "mây", "nước", "khói", "không khí", "bóng"],
    "Plant": ["lúa", "thảm", "thảm hoa", "rừng thông", "hàng thông"],
    "Text": ["tên", "dòng chữ", "khẩu hiệu"],
    "GeographicArea": ["phường", "quận", "huyện"],
}
HEADS = {
    "Place": [
        "ga",
        "nhà ga",
        "sân vận động",
        "svđ",
        "sân",
        "chợ",
        "chùa",
        "đền",
        "đình",
        "nhà thờ",
        "công viên",
        "hồ",
        "sông",
        "cầu",
        "đường",
        "phố",
        "khu đô thị",
        "khu",
        "bến xe",
        "bến",
        "bến thuyền",
        "bến đò",
        "sân bay",
        "cửa khẩu",
        "cửa hàng",
        "trường",
        "biệt thự",
        "nhà phố",
        "tòa nhà",
        "quảng trường",
        "lăng",
        "nghĩa trang",
        "thác",
        "núi",
        "đồi",
        "làng",
        "thành phố",
        "căn hộ",
        "siêu thị",
        "trung tâm",
        "bảo tàng",
        "khách sạn",
        "trường đua",
        "thành",
        "lũy",
        "cứ điểm",
        "đồn",
        "căn cứ",
        "đường phố",
        "sở thú",
    ],
    "PlacePart": [
        "mặt tiền",
        "cổng",
        "mái",
        "mái che",
        "khán đài",
        "mặt sân",
        "sảnh",
        "quầy",
        "tường",
        "cửa",
        "cửa sổ",
        "ban công",
        "hành lang",
        "cầu thang",
        "sân ga",
        "đường ray",
        "lối đi",
        "khuôn viên",
        "tháp",
        "tháp chuông",
        "tháp canh",
        "hàng rào",
        "sàn",
        "trần",
        "lối vào",
        "bãi đỗ",
        "đường băng",
        "sân đỗ",
        "phòng chờ",
        "gian hàng",
        "sạp",
        "mặt hồ",
        "bờ hồ",
        "bờ sông",
        "mặt đường",
        "vỉa hè",
        "hồ bơi",
        "đường chạy",
        "khu vực",
        "nền",
    ],
    "Person": [
        "người",
        "du khách",
        "khách",
        "nhân viên",
        "hành khách",
        "cổ động viên",
        "trẻ em",
        "học sinh",
        "cầu thủ",
        "trọng tài",
        "công nhân",
        "người dân",
        "tiểu thương",
        "khán giả",
        "người bán",
        "bộ đội",
        "thiếu nữ",
        "cô gái",
        "nghệ nhân",
        "đám đông",
        "dòng người",
    ],
    "Plant": ["cây", "hoa", "cỏ", "hàng cây", "thảm cỏ", "rừng", "cây xanh", "hoa sen"],
    "Animal": ["hươu", "chim", "cá", "ngựa", "chó", "mèo", "bò", "voi", "thiên nga"],
    "Text": ["dòng chữ", "chữ", "hàng chữ", "khẩu hiệu"],
    "SceneElement": ["bầu trời", "ánh đèn", "ánh sáng", "mặt nước", "ánh nắng", "dòng nước"],
    "Time": ["ban đêm", "ban ngày", "đêm", "hoàng hôn", "buổi sáng", "buổi chiều"],
}
PHRASE_DEPRELS = {"compound", "flat", "flat:name", "nummod", "det"}
ATTRIBUTE_DEPRELS = {"compound", "amod", "advmod", "nmod", "flat"}
NOUNS = {"NOUN", "PROPN"}
DESCRIPTORS = {
    "hình ảnh",
    "ảnh",
    "toàn cảnh",
    "cảnh",
    "góc nhìn",
    "phối cảnh",
    "cận cảnh",
    "phía",
    "bên",
    "lòng",
    "giữa",
    "góc",
}


def tidy(text):
    """Separate sentence punctuation from the last word (the tokenizer splits 'cổng.')."""
    return re.sub(r"(?<=\w)([.,;:!?])(?=\s|$)", r" \1", text)


def index(table):
    return {normalize(w): t for t, words in table.items() for w in words}


ATTRIBUTE_INDEX = index(ATTRIBUTES)
HEAD_INDEX = index(EXTRA_HEADS) | index(HEADS)  # the original table wins on overlaps
WRAPPER_INDEX = {normalize(w) for w in WRAPPERS}
# Literal → first relation group listing it (GROUPS are ordered specific → generic).
LITERAL_GROUP = {}
for name, _pattern, literals in GROUPS:
    for literal in literals:
        LITERAL_GROUP.setdefault(normalize(literal), name)


def attribute_type(text):
    key = normalize(text)
    if key in ATTRIBUTE_INDEX:
        return ATTRIBUTE_INDEX[key]
    found = corrected_type(text)
    return found[0] if found and found[0] in ATTRIBUTE_RELATION else None


def entity_type(name):
    """Longest reviewed head; wrappers ("hệ thống", "hai", "dòng") defer to what follows."""
    words = normalize(name).split()
    while words:
        for k in range(min(4, len(words)), 0, -1):
            head = " ".join(words[:k])
            if head in HEAD_INDEX:
                return HEAD_INDEX[head]
        wrapper = next(
            (k for k in (2, 1) if len(words) > k and " ".join(words[:k]) in WRAPPER_INDEX), None
        )
        if wrapper is None:
            break
        words = words[wrapper:]
    found = corrected_type(name)
    return found[0] if found else "Object"


@dataclass
class Fact:
    source: str
    relation: str
    target: str
    evidence: str = ""


@dataclass
class Extraction:
    entities: dict = field(default_factory=dict)  # normalized name -> (display name, type)
    facts: list = field(default_factory=list)

    def entity(self, name, kind=None):
        key = normalize(name)
        if key and key not in self.entities:
            self.entities[key] = (name, kind or entity_type(name))
        return key

    def add(self, source, relation, target, evidence):
        if not source or not target or source == target:
            return
        if self.entities[source][1] in ATTRIBUTE_RELATION:
            return  # attribute values do not own other things
        if all((f.source, f.relation, f.target) != (source, relation, target) for f in self.facts):
            self.facts.append(Fact(source, relation, target, evidence))


def extract(words):
    """Facts from one parsed caption. words: dicts with id, text, head, deprel, upos."""
    by_id = {w["id"]: w for w in words}
    children = {}
    for w in words:
        children.setdefault(w["head"], []).append(w)
    out = Extraction()
    phrase_of = {}

    def phrase(head):
        """Head noun with compound/flat modifiers; material/colour compounds split off."""
        parts = [head]
        attrs = []
        for child in children.get(head["id"], []):
            base = child["deprel"].split(":")[0]
            kind = attribute_type(child["text"]) if child["upos"] in NOUNS | {"ADJ"} else None
            if base in PHRASE_DEPRELS and kind:
                attrs.append((child, kind))
            elif (
                base in PHRASE_DEPRELS
                and base not in {"nummod", "det"}
                and (child["upos"] in NOUNS or child["upos"] == "NUM" and child["id"] > head["id"])
            ):  # numbers before the head are counts or house numbers, not part of the name
                parts.append(child)
        # Only the contiguous run around the head: joined distant words are not a name.
        parts.sort(key=lambda w: w["id"])
        index = parts.index(head)
        start, end = index, index
        while start > 0 and parts[start - 1]["id"] == parts[start]["id"] - 1:
            start -= 1
        while end < len(parts) - 1 and parts[end + 1]["id"] == parts[end]["id"] + 1:
            end += 1
        words = [w["text"] for w in parts[start : end + 1]]
        while len(words) > 1 and normalize(words[0]) in WRAPPER_INDEX:
            words = words[1:]  # "Một xe khách" → "xe khách"
        return " ".join(words), attrs

    for w in words:
        if (
            w["upos"] not in NOUNS
            or not normalize(w["text"])
            or normalize(w["text"]) in DESCRIPTORS
        ):
            continue
        if normalize(w["text"]) in LITERAL_GROUP:
            continue  # relational noun such as "phía trên", "bên trong"
        kind = attribute_type(w["text"])
        if kind:
            # Attribute noun as an argument ("xây bằng gạch"): an attribute entity.
            phrase_of[w["id"]] = out.entity(w["text"], kind)
            continue
        if (
            w["deprel"].split(":")[0] in PHRASE_DEPRELS
            and by_id.get(w["head"], {}).get("upos") in NOUNS
        ):
            continue  # part of its head's phrase
        name, attrs = phrase(w)
        if not normalize(name) or normalize(name) in LITERAL_GROUP:
            continue  # empty, or a relational phrase such as "phía trên"
        key = out.entity(name)
        phrase_of[w["id"]] = key
        for child, kind in attrs:
            out.add(key, ATTRIBUTE_RELATION[kind], out.entity(child["text"], kind), child["text"])
        for child in children.get(w["id"], []):
            kind = attribute_type(child["text"])
            has_case = any(c["deprel"] == "case" for c in children.get(child["id"], []))
            if child["deprel"].split(":")[0] in ATTRIBUTE_DEPRELS and kind and not has_case:
                out.add(
                    key, ATTRIBUTE_RELATION[kind], out.entity(child["text"], kind), child["text"]
                )

    def governor(w):
        """Phrase that a dependent attaches to; conjuncts share their first conjunct's head."""
        while w["deprel"].startswith("conj") and w["head"] in by_id:
            w = by_id[w["head"]]
        head, verb = by_id.get(w["head"]), None
        while head is not None and head["id"] not in phrase_of:
            if head["upos"] == "VERB":
                verb = verb or head  # the nearest verb names the relation
                subject = next(
                    (c for c in children.get(head["id"], []) if c["deprel"].startswith("nsubj")),
                    None,
                )
                if subject is not None and subject["id"] in phrase_of:
                    return phrase_of[subject["id"]], verb
            head = by_id.get(head["head"])
        return (phrase_of[head["id"]], verb) if head is not None else (None, None)

    for w in words:
        if w["id"] not in phrase_of:
            continue
        target = phrase_of[w["id"]]
        base = w["deprel"].split(":")[0]
        case = " ".join(
            normalize(c["text"])
            for c in sorted(children.get(w["id"], []), key=lambda c: c["id"])
            if c["deprel"] == "case"
        )
        source, verb = governor(w)
        if source is None:
            continue
        target_kind = out.entities[target][1]
        if target_kind in ATTRIBUTE_RELATION:
            if source in out.entities and out.entities[source][1] not in ATTRIBUTE_RELATION:
                out.add(source, ATTRIBUTE_RELATION[target_kind], target, case or base)
        elif case in LITERAL_GROUP:
            out.add(source, LITERAL_GROUP[case], target, case)
        elif verb is not None and base in {"obj", "obl", "conj"}:
            group = LITERAL_GROUP.get(normalize(verb["text"]))
            if group:
                out.add(source, group, target, verb["text"])
        elif base in {"nmod"} and not case:
            out.add(target, "HAS_PART", source, "nmod")  # "khán đài sân Mỹ Đình"
    # Verbs modifying a noun (acl) with an object: noun -verb-> object.
    for w in words:
        if w["upos"] == "VERB" and w["deprel"].startswith("acl") and w["head"] in phrase_of:
            group = LITERAL_GROUP.get(normalize(w["text"]))
            for child in children.get(w["id"], []):
                if group and child["deprel"].startswith("obj") and child["id"] in phrase_of:
                    out.add(phrase_of[w["head"]], group, phrase_of[child["id"]], w["text"])
    return out

"""Place-name linking: query place mentions → record scopes located there.

Place names appear inside instance names ("Cửa khẩu quốc tế Hữu Nghị (Lạng Sơn)",
"Canifa ... (Cầu Giấy, Hà Nội)"), not as shared graph nodes. A scope is located in a
province when its trusted record metadata (entity name, page title) or one of its
GeographicArea/Address nodes names that province or one of its cities. Districts are
read from the data's own "(District, Province)" pattern. Nothing is inferred beyond
what the names state.
"""

import re
import unicodedata
from collections import defaultdict

# Provinces before the 2025 merger (the data uses these names) with common aliases.
PROVINCES = {
    "An Giang": ["An Giang", "Châu Đốc", "Long Xuyên"],
    "Bà Rịa - Vũng Tàu": ["Bà Rịa - Vũng Tàu", "Bà Rịa Vũng Tàu", "Vũng Tàu", "Bà Rịa"],
    "Bắc Giang": ["Bắc Giang"],
    "Bắc Kạn": ["Bắc Kạn", "Bắc Cạn"],
    "Bạc Liêu": ["Bạc Liêu"],
    "Bắc Ninh": ["Bắc Ninh"],
    "Bến Tre": ["Bến Tre"],
    "Bình Định": ["Bình Định", "Quy Nhơn"],
    "Bình Dương": ["Bình Dương", "Thủ Dầu Một"],
    "Bình Phước": ["Bình Phước"],
    "Bình Thuận": ["Bình Thuận", "Phan Thiết", "Mũi Né"],
    "Cà Mau": ["Cà Mau"],
    "Cần Thơ": ["Cần Thơ"],
    "Cao Bằng": ["Cao Bằng"],
    "Đà Nẵng": ["Đà Nẵng"],
    "Đắk Lắk": ["Đắk Lắk", "Đắc Lắc", "Buôn Ma Thuột", "Buôn Mê Thuột"],
    "Đắk Nông": ["Đắk Nông"],
    "Điện Biên": ["Điện Biên", "Điện Biên Phủ"],
    "Đồng Nai": ["Đồng Nai", "Biên Hòa", "Nhơn Trạch"],
    "Đồng Tháp": ["Đồng Tháp", "Sa Đéc", "Cao Lãnh"],
    "Gia Lai": ["Gia Lai", "Pleiku"],
    "Hà Giang": ["Hà Giang"],
    "Hà Nam": ["Hà Nam"],
    "Hà Nội": ["Hà Nội", "Hanoi"],
    "Hà Tĩnh": ["Hà Tĩnh"],
    "Hải Dương": ["Hải Dương"],
    "Hải Phòng": ["Hải Phòng"],
    "Hậu Giang": ["Hậu Giang"],
    "Hòa Bình": ["Hòa Bình"],
    "Hưng Yên": ["Hưng Yên"],
    "Khánh Hòa": ["Khánh Hòa", "Nha Trang", "Cam Ranh"],
    "Kiên Giang": ["Kiên Giang", "Phú Quốc", "Rạch Giá"],
    "Kon Tum": ["Kon Tum"],
    "Lai Châu": ["Lai Châu"],
    "Lâm Đồng": ["Lâm Đồng", "Đà Lạt"],
    "Lạng Sơn": ["Lạng Sơn"],
    "Lào Cai": ["Lào Cai", "Sa Pa", "Sapa"],
    "Long An": ["Long An"],
    "Nam Định": ["Nam Định"],
    "Nghệ An": ["Nghệ An", "Vinh"],
    "Ninh Bình": ["Ninh Bình", "Tràng An"],
    "Ninh Thuận": ["Ninh Thuận", "Phan Rang"],
    "Phú Thọ": ["Phú Thọ", "Việt Trì"],
    "Phú Yên": ["Phú Yên", "Tuy Hòa"],
    "Quảng Bình": ["Quảng Bình", "Đồng Hới"],
    "Quảng Nam": ["Quảng Nam", "Hội An"],
    "Quảng Ngãi": ["Quảng Ngãi"],
    "Quảng Ninh": ["Quảng Ninh", "Hạ Long"],
    "Quảng Trị": ["Quảng Trị", "Khe Sanh"],
    "Sóc Trăng": ["Sóc Trăng"],
    "Sơn La": ["Sơn La"],
    "Tây Ninh": ["Tây Ninh"],
    "Thái Bình": ["Thái Bình"],
    "Thái Nguyên": ["Thái Nguyên"],
    "Thanh Hóa": ["Thanh Hóa"],
    "Thừa Thiên Huế": ["Thừa Thiên Huế", "Huế"],
    "Tiền Giang": ["Tiền Giang", "Mỹ Tho"],
    "TP.HCM": ["TP.HCM", "TP HCM", "TPHCM", "HCM", "Hồ Chí Minh", "Sài Gòn", "Saigon"],
    "Trà Vinh": ["Trà Vinh"],
    "Tuyên Quang": ["Tuyên Quang"],
    "Vĩnh Long": ["Vĩnh Long"],
    "Vĩnh Phúc": ["Vĩnh Phúc"],
    "Yên Bái": ["Yên Bái"],
}
DISTRICT_PREFIXES = ("quận ", "huyện ", "thị xã ", "q ")


def normalized(text):
    from image_search.planner.paper.resources import normalize

    return normalize(text)


def fold(text):
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).replace("đ", "d")


def contains(text, phrase):
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text) is not None


class Gazetteer:
    def __init__(self, scope_texts):
        """scope_texts: {scope id: [trusted names/titles of that scope]}."""
        self.aliases = {}
        for province, names in PROVINCES.items():
            for name in names:
                self.aliases[normalized(name)] = province
        districts = defaultdict(set)
        texts = {s: [normalized(t) for t in values if t] for s, values in scope_texts.items()}
        raw = {s: [t for t in values if t] for s, values in scope_texts.items()}
        # "(District, Province)": the piece before a known province is a district.
        for values in raw.values():
            for value in values:
                for group in re.findall(r"\(([^()]*)\)", value):
                    pieces = [normalized(p) for p in group.split(",")]
                    for a, b in zip(pieces, pieces[1:], strict=False):
                        if b in self.aliases and a and a not in self.aliases:
                            districts[a].add(self.aliases[b])
                    for piece in pieces:
                        if piece.startswith(DISTRICT_PREFIXES):
                            districts[piece].add("")
        self.districts = dict(districts)
        self.keys = set(self.aliases) | set(self.districts)
        self.located = defaultdict(set)
        for scope, values in texts.items():
            for key in self.keys:
                if any(contains(v, key) for v in values):
                    self.located[self.aliases.get(key, key)].add(scope)
        self.folded = {fold(k): k for k in self.keys}

    def mentions(self, words, excluded=()):
        """Longest place keys on token boundaries; folded form for diacritic-less queries."""
        folded = all(fold(w["norm"]) == w["norm"] for w in words)
        units = [(w["id"], s) for w in words for s in w["norm"].split()]
        found, taken = [], set()
        spans = []
        for i in range(len(units)):
            if i and units[i - 1][0] == units[i][0]:
                continue
            for j in range(i + 1, min(len(units), i + 6) + 1):
                if j < len(units) and units[j][0] == units[j - 1][0]:
                    continue
                phrase = " ".join(s for _, s in units[i:j])
                if folded:
                    key = self.folded.get(phrase)
                else:
                    key = phrase if phrase in self.keys else None
                ids = {w for w, _ in units[i:j]}
                if key and not ids & set(excluded):
                    spans.append((i, j, phrase, key, ids))
        for i, j, phrase, key, ids in sorted(spans, key=lambda x: (x[0] - x[1], x[0])):
            if taken & set(range(i, j)):
                continue
            taken.update(range(i, j))
            target = self.aliases.get(key, key)
            found.append(
                dict(
                    text=phrase,
                    key=target,
                    tokens=sorted(ids),
                    scopes=sorted(self.located.get(target, ())),
                )
            )
        return found

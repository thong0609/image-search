"""Normalize request wrappers without discarding visual conditions or place punctuation."""

import re
import unicodedata


def folded(text):
    text = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(c for c in text if not unicodedata.combining(c))


def clean(text):
    text = " ".join(unicodedata.normalize("NFC", text).split()).strip()
    return re.sub(r"\s*,\s*", ", ", text).rstrip(".!? ")


def strip_request(text):
    """Use matching offsets in an accent-folded copy, retain the original spelling."""
    text = clean(text)
    key = folded(text)
    # Question particles are removable only in request/question constructions.
    if re.match(r"^(co (?:anh|hinh)|ban tim|minh dang tim)", key):
        suffix = re.search(
            r"(?:,? co anh nao trong kho khong|(?: trong kho)? khong"
            r"(?:, gui minh xem voi)?| duoc khong)$",
            key,
        )
        if suffix:
            text = text[: suffix.start()].rstrip()
    for pattern in (
        r"(?: nhe| nhe a)$",
        r" trong nhu the nao qua anh$",
    ):
        match = re.search(pattern, folded(text))
        if match:
            text = text[: match.start()]
    prefix = re.match(
        r"^(?:(?:ban |hay |minh |toi )?"
        r"(?:dang tim tu lieu ve|muon xem|can anh minh hoa cho bai viet ve)\s+|"
        r"(?:(?:ban\s+)?(?:hay\s+)?(?:tim|cho|lay|gui|can)"
        r"(?:\s+(?:giup|rieng))?(?:\s+(?:cho\s+)?(?:toi|minh))?(?:\s+xem)?\s+)?"
        r"(?:(?P<count>[1-9]\d?|mot|hai|ba)\s+)?(?:hinh anh|goc anh|anh|hinh)"
        r"(?:\s+(?:nao chup|nao thuoc|nao|ve dia diem|ve|thuoc))?\s+|"
        r"co (?:anh|hinh)(?: nao)?(?: thuoc| chup)?\s+)",
        folded(text),
    )
    count = None
    if prefix:
        word = prefix.groupdict().get("count")
        if word:
            count = {"mot": 1, "hai": 2, "ba": 3}.get(word)
            if count is None:
                count = int(word)
        text = text[prefix.end() :]
        if text.lower().startswith("của "):
            text = text[4:]
    return clean(text), count


NEGATION = re.compile(r"\b(khong|chua|vang|dung|ngoai tru|tru|thay vi|thay cho)\b")
RELATION = re.compile(
    r"\b(con trai cua|vo cua|chong cua|nha cua|que|noi sinh|sinh ra|noi quay|"
    r"boi canh phim|noi dien ra|tac gia|nguoi xay|xay boi|thiet ke boi|"
    r"thuoc so huu|do ai|kien truc su|gan|cach|cung|nam|thuoc|"
    r"vua roi|truoc do|thu hai|giong|nhat|noi co|ma|noi ma)\b"
)
COORDINATION = re.compile(r"\b(va|hoac|hay|voi|cung)\b|[;,]")

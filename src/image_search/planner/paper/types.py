"""Reviewed type corrections: overlay on the provisional Neo4j labels, never written back.

The provisional labels were assigned from a name head with short prefixes first, so
"Cửa hàng" became PlacePart via "Cửa"; 677 nodes have no type. Here the longest head
wins. Exact attribute words take precedence over heads. A node changes type only when a
rule fires and disagrees with the stored label; every change is listed for review.
"""

import re
import unicodedata

from image_search.planner.paper.places import PROVINCES

QUANTIFIERS = {"các", "những", "một", "hai", "ba", "bốn", "nhiều", "vài", "mấy", "chiếc", "cái"}

# Whole-name attribute values (adjectives), checked before heads.
VALUES = {
    "Dimension": [
        "lớn",
        "nhỏ",
        "cao",
        "thấp",
        "rộng",
        "hẹp",
        "dài",
        "ngắn",
        "rộng lớn",
        "rộng rãi",
        "cao vút",
        "nhỏ gọn",
        "khổng lồ",
        "đồ sộ",
        "cao tầng",
        "thấp tầng",
        "chiều sâu",
    ],
    "State": [
        "rực rỡ",
        "ngăn nắp",
        "gọn gàng",
        "sạch sẽ",
        "phẳng lặng",
        "trống vắng",
        "sầm uất",
        "chật kín",
        "chen chúc",
        "xuống cấp",
        "lung linh",
        "đông đúc",
        "vắng vẻ",
        "hoang sơ",
        "đóng cửa",
        "tu sửa",
        "cải tạo",
        "nâng cấp",
        "đại tu",
        "san lấp",
        "mở rộng",
        "ngay ngắn",
        "rực sáng",
        "bong tróc",
        "nằm im",
        "trụi lá",
        "rõ ràng",
        "khai trương",
        "đồng bộ",
        "sáng",
        "đang thi công",
    ],
    "Style": [
        "cổ kính",
        "hiện đại",
        "tinh tế",
        "tinh xảo",
        "cổ điển",
        "uy nghiêm",
        "trang nghiêm",
        "hùng vĩ",
        "đặc trưng",
    ],
    "Color": ["đen trắng", "vàng son", "trắng sáng", "sặc sỡ", "màu sắc", "nhiều màu sắc"],
    "Time": ["đêm", "ban đêm", "ban ngày", "buổi sáng", "buổi chiều", "hoàng hôn"],
}

# Name heads, longest match wins. Only heads that the provisional overlay got wrong or
# left Unknown need an entry; others keep their stored label.
HEADS = {
    "Place": [
        "cửa hàng",
        "cửa khẩu",
        "sân bay",
        "sân vận động",
        "svđ",
        "nhà thờ",
        "nhà nguyện",
        "nhà ga",
        "bến xe",
        "chợ",
        "công viên",
        "quán",
        "quán cà phê",
        "quán ăn",
        "đại lý",
        "trang trại",
        "khu nghỉ dưỡng",
        "thung lũng",
        "dòng sông",
        "sông",
        "dãy núi",
        "thác nước",
        "thác suối",
        "đỉnh đồi",
        "đồi",
        "kênh rạch",
        "kênh",
        "dòng kênh",
        "vách đá",
        "vách núi",
        "hang động",
        "vùng quê",
        "vùng đồng",
        "cánh rừng",
        "đầm sen",
        "đảo",
        "khu đất",
        "gò đất",
        "đình chùa",
        "đình",
        "lô cốt",
        "cụm cứ điểm",
        "căn hộ",
        "nhà ở",
        "nhà liền kề",
        "nhà thấp tầng",
        "dãy shophouse",
        "shophouse",
        "khu garden",
        "khu văn hóa",
        "trung tâm",
        "siêu thị",
        "lotte mart",
        "mm mega",
        "go nha trang",
        "fpt shop",
        "khách sạn",
        "thành phố",
        "dãy biệt thự",
        "vườn nhật",
        "khu vườn",
        "tuyến phố",
        "phố đi bộ",
    ],
    "PlacePart": [
        "rào",
        "hàng rào",
        "rào cây",
        "rào sắt",
        "rào gạch",
        "rào đá",
        "rào lưới",
        "đường nội khu",
        "đường nội bộ",
        "trần vòm",
        "trần nhà",
        "trần gỗ",
        "vỉa hè",
        "nền",
        "nền đá",
        "nền gạch",
        "nền đất",
        "nền móng",
        "sàn",
        "sàn gạch",
        "tháp canh",
        "khu mộ",
        "phần mộ",
        "mộ",
        "mặt đường",
        "trục đường",
        "đường vòng",
        "khúc cua",
        "đường pit",
        "hào nước",
        "hào giao thông",
        "lỗ bắn",
        "hiên",
        "nóc nhà",
        "góc phố",
        "mặt kính",
        "ô thoáng",
        "hố cát",
        "hố golf",
        "kho bãi",
        "chuồng",
        "chuồng trại",
        "khu ẩm thực",
        "góc bán",
        "clubhouse",
        "ticket office",
        "bờ",
        "bờ nước",
        "đầu đao",
        "tiểu cảnh",
        "đài phun",
        "nhà xe",
        "nhà chính",
        "tuyến metro",
        "đường dạo",
        "hạng mục",
        "khu chức năng",
    ],
    "Person": [
        "khán giả",
        "cổ động viên",
        "nghệ nhân",
        "trọng tài",
        "học sinh",
        "cô gái",
        "giáo dân",
        "thiếu nữ",
        "cặp đôi",
        "khách",
        "khách du lịch",
        "nhóm nhân viên",
        "nhóm du khách",
        "nhóm học sinh",
        "đoàn thanh niên",
        "đội tuyển",
        "dân công",
        "pháo binh",
        "đức mẹ",
        "john henry",
    ],
    "Object": [
        "phương tiện",
        "toa tàu",
        "máy xúc",
        "máy đào",
        "máy cắt",
        "máy lạnh",
        "trái cây",
        "hành lý",
        "quả chuông",
        "thực phẩm",
        "xe tăng",
        "xe khách",
        "trực thăng",
        "vali",
        "ngọn nến",
        "nến",
        "ruy băng",
        "rèm",
        "động cơ",
        "tua bin",
        "kiệu",
        "pho tượng",
        "sofa",
        "kem",
        "mứt",
        "nem",
        "bún chả",
        "bánh canh",
        "món nướng",
        "hải sản",
        "đặc sản",
        "loại mắm",
        "quà quê",
        "xoài",
        "chuối",
        "dưa hấu",
        "mãng cầu",
        "thanh long",
        "dừa xanh",
        "poster",
        "promotional posters",
        "logo",
        "sơ đồ",
        "mẫu nhà",
        "mẫu váy",
        "sơ mi",
        "kính đen",
        "thuyền nhỏ",
        "vòng quay",
        "trò chơi",
        "rác thải",
        "tảng đá",
        "phiến đá",
        "các tảng đá",
        "chân dung",
        "tác phẩm",
    ],
    "Plant": ["thảm hoa", "cành hoa", "tán hoa", "vòm hoa", "lá xanh", "cọ", "mảng xanh"],
    "Animal": ["thiên nga", "đàn bò"],
    "Shape": ["hoa văn", "họa tiết", "đường viền"],
    "Event": [
        "thánh lễ",
        "múa lân",
        "trận đánh",
        "trận chung kết",
        "diễn tập",
        "màn trình diễn",
        "tiết mục",
        "cảnh diễu binh",
        "pháo hoa",
        "chào mừng",
        "chúc mừng",
        "trận đấu",
    ],
    "SceneElement": ["mưa", "ánh nắng", "nền trời", "dòng nước", "nước sông", "ánh hoàng hôn"],
    "Material": ["gạch đá"],
}

PLACE_NAMES = {alias for aliases in PROVINCES.values() for alias in aliases}


def normalized(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold()))


VALUE_INDEX = {normalized(v): t for t, values in VALUES.items() for v in values}
HEAD_INDEX = {normalized(h): t for t, heads in HEADS.items() for h in heads}
PLACE_INDEX = {normalized(p) for p in PLACE_NAMES}


def corrected_type(name):
    """(type, rule) from the reviewed tables, or None when no rule fires."""
    words = normalized(name).split()
    whole = " ".join(words)
    if whole in VALUE_INDEX:
        return VALUE_INDEX[whole], "value:" + whole
    if whole in PLACE_INDEX:
        return "GeographicArea", "place:" + whole
    while len(words) > 1 and words[0] in QUANTIFIERS:
        words = words[1:]
    for k in range(min(4, len(words)), 0, -1):
        head = " ".join(words[:k])
        if head in HEAD_INDEX:
            return HEAD_INDEX[head], "head:" + head
    return None


def type_overlay(nodes):
    """nodes: [{id, name, type}] → {id: (old, new, rule)} for disagreeing rules only."""
    changes = {}
    for node in nodes:
        found = corrected_type(node["name"] or "")
        if found and found[0] != node["type"]:
            changes[node["id"]] = (node["type"], *found)
    return changes

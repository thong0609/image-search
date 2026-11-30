"""Relation groups: reviewable overlay mapping raw predicates to Vietnamese literals.

Paper Alg.1 step 4 annotates every relationship type with user literals. The published
graph has hundreds of free-form predicates, so literals are assigned per group: the first
matching rule wins, rules are ordered from specific to generic. Raw predicates are never
renamed; Cypher still matches the stored types. Direction comes from the schema edge,
so a literal only says which relation is meant, not which way it points.
Unmatched predicates get no literal (they remain usable through implicit attributes).
Export the full table for review with scripts/export_relation_groups.py.
"""

import re

GROUPS = [
    ("HAS_COLOR", r".*COLOU?RS?(_.*)?|HAS_COLOR.*", ["màu", "có màu", "sơn", "sơn màu"]),
    (
        "MADE_OF",
        r"MADE_OF|.*MATERIAL.*|PAVED_WITH|FORMED_(FROM|BY)|REINFORCED_WITH|COVERED_WITH"
        r"|HAS_ROOFING|HAS_FLOORING|HAS_SURFACE.*|HAS_PATH_SURFACE|REINFORCE",
        ["bằng", "làm bằng", "xây bằng", "lát", "lợp", "chất liệu"],
    ),
    (
        "HAS_STYLE",
        r".*STYLE.*|HAS_DESIGN|HAS_ARCHITECTURE|HAS_MODERNITY|HAS_AGE_DESCRIPTION",
        ["phong cách", "kiến trúc", "kiểu", "theo phong cách", "mang phong cách"],
    ),
    (
        "HAS_SHAPE",
        r".*SHAPE.*|HAS_LAYOUT.*|HAS_ROOF_TYPE|HAS_PATTERN|HAS_ARRANGEMENT|HAS_FORMING",
        ["hình", "dạng", "có hình", "hình dạng"],
    ),
    (
        "HAS_SIZE",
        r"HAS_SIZE|HAS_HEIGHT.*|HAS_WIDTH|HAS_LENGTH.*|HAS_DEPTH|HAS_FLOOR_COUNT"
        r"|HAS_NUMBER_OF_FLOORS|HAS_FLOORS|HAS_FRONTAGE_WIDTH|HAS_SPACIOUSNESS|HAS_QUANTITY",
        ["cao", "rộng", "dài", "tầng", "kích thước"],
    ),
    (
        "HAS_STATE",
        r"HAS_CONDITION|HAS_STATE|HAS_STATUS|HAS_CONSTRUCTION_STATUS|UNDER_CONSTRUCTION.*"
        r"|UNDERGO.*|HAS_OCCUPANCY.*|IN_.*_(PHASE|CONDITION)|WAS_(RENOVATED|UPGRADED)"
        r"|BEING_PREPARED_FOR|PREPARED?_FOR|HAS_TRAFFIC.*|HAS_WEATHER_CONDITION"
        r"|HAS_BUSINESS_ACTIVITY_LEVEL|RESUMED_OPERATION|HAS_CLARITY|HAS_ATMOSPHERE",
        ["đang", "đang thi công", "đang xây dựng", "sửa chữa", "đông", "vắng"],
    ),
    (
        "HAS_TIME",
        r"HAS_TIME_OF_DAY|.*_DURING|.*_AT_NIGHT|CAPTURED_.*|DEPICTED_AT_TIME|BLOOMS?_AT",
        ["vào", "lúc", "buổi", "trong lúc"],
    ),
    (
        "ILLUMINATED_BY",
        r"ILLUMINAT.*|HAS_.*LIGHTING.*|HAS_ILLUMINATION|LIT_BY|EMITS_LIGHT_AT|EMITTED_BY"
        r"|IS_LIT_DURING|SHINES_THROUGH",
        ["chiếu sáng", "sáng đèn", "thắp sáng", "rực sáng", "lên đèn"],
    ),
    (
        "DISPLAYS",
        r"DISPLAY.*|HAS_SIGNAGE.*|HAS_.*SIGNS?|HAS_SIGN_TEXT|HAS_TEXT|HAS_.*INSCRIPTION"
        r"|BEARS_INSCRIPTION|HAS_LOGO|LOGO_OF|HAS_SYMBOL|SHOWS|SHOWCASES|HAS_ADVERTISING.*"
        r"|HAS_BANNERS|HAS_FLAG|HAS_PORTRAIT.*|HAS_MARKINGS?|HAS_DISPLAY.*|ADVERTISES.*"
        r"|IDENTIFIES|MARKS|FEATURES_IMAGE_OF|HAS_.*TEXT",
        ["ghi", "có chữ", "hiển thị", "treo", "trưng bày", "in", "gắn", "khắc chữ"],
    ),
    (
        "DECORATED_WITH",
        r"DECORAT.*|HAS_DECORATI.*|HAS_CARVINGS?|HAS_.*CARVING.*|USED_FOR_DECORATION"
        r"|FEATURED_DECORATION|PLANTED_(WITH|ALONG)|HAS_FLOWERS",
        ["trang trí", "chạm khắc", "điêu khắc", "chạm", "kết", "trồng"],
    ),
    ("REFLECTS", r"REFLECT.*", ["phản chiếu", "in bóng", "soi bóng"]),
    (
        "DEPICTS",
        r"DEPICT.*|MAP_OF|SHOWS_LOCATION_OF|SYMBOLIZES|COMMEMORATES|HONORS",
        ["vẽ", "mô tả", "minh họa", "thể hiện", "tưởng niệm", "thờ"],
    ),
    (
        "SELLS",
        r"SELL.*|TRADE.*|HAS_STALLS?(_SELLING)?|HAS_STALL_SELLING|OFFERS.*|BUY.*|PURCHASE"
        r"|SHOP_.*|LIVESTREAM_SELLING|CONDUCT_TRADE_AT|SELECTS?(_FOR_PURCHASE)?"
        r"|HAS_CUSTOMERS?.*|HAS_OFFERING|SERVES?",
        ["bán", "buôn bán", "mua", "bày bán", "mua sắm"],
    ),
    ("WEARS", r"WEARS?", ["mặc", "đội", "đeo"]),
    (
        "HELD_AT",
        r"HELD_.*|TAKES?_PLACE_.*|TOOK_PLACE_AT|OCCURS?_.*|OCCURRED_.*|HOSTS|HOSTED"
        r"|PERFORM.*|CELEBRATE_ON|HAS_ACTIVITY|FEATURED_ACTIVITY|HAS_EVENT_ATMOSPHERE",
        ["diễn ra", "tổ chức", "biểu diễn", "lễ", "trình diễn"],
    ),
    (
        "PARKED_AT",
        r"PARKED_.*|MOORED_.*|DOCK.*|ANCHORED_.*|STOPPED_AT|STOP_AT|RESTS?_(IN|ON|AT)"
        r"|RESTING_AT|LANDED_ON|LANDING_ON|IS_CHARGED_AT|SERVICED_AT|BEING_SERVICED_AT"
        r"|HAS_PARKED_VEHICLES",
        ["đỗ", "đậu", "neo", "cập", "cập bến", "neo đậu", "hạ cánh"],
    ),
    (
        "MOVES_ON",
        r"TRAVEL.*|MOVE.*|MOVING_.*|DRIVE.*|DRIVING_.*|DRIVES|PASS.*|WALK.*|RIDES?"
        r"|SAIL_ON|ROWS?|CROSS.*|ENTER.*|EXIT_THROUGH|PADDLES|RACING_ON|MARCH.*|PARADE.*"
        r"|FL(Y|IES)_.*|FLOWS?_.*|OPERATES?_.*|OPERATING_AT|TAKES_OFF_FROM|ASCENDING"
        r"|IS_FLYING|HAS_(VEHICLES|PEDESTRIANS)_PASSING_BY|HAS_PEDESTRIANS?.*",
        ["đi", "chạy", "di chuyển", "đi qua", "qua lại", "chèo", "bay", "chảy", "lưu thông"],
    ),
    (
        "PARTICIPATES_IN",
        r"PARTICIPAT.*|ATTEND.*|VISITS?|GATHER.*|WAIT.*|QUEUE.*|ENJOY|WATCH.*|VIEWS?"
        r"|TAKES?_PHOTO.*|PHOTOGRAPHS?|ENGAGE_IN.*|PRESENT_(AT|IN|DURING)|SIT(S|TING)?_.*|STANDS?_.*"
        r"|EXERCISES?_.*|PLAY.*|PRACTICE_ON|COMPETE_ON|CHEER_AT|SWIM_IN|POSES_FOR"
        r"|HAS_VISITORS?.*|LYING_ON|WORKS?_.*|WORKING_.*|FISHES_AT|EATS|FEEDS|READS"
        r"|LISTEN_TO|INSPECT.*|REPAIR|MAINTAIN|CARES_FOR|RECEIVES?_CARE|BOARD.*"
        r"|AWAIT.*|INTERACTS?_.*|HAS_OCCUPANTS?|OCCUP(Y|IES|IED_BY)|CROWD.*|FILL"
        r"|RECEIVING_.*|FIGHT.*|ATTACKS|ADVANCE_.*|WAVES?|RAISE|THROW|HOLDS?|USED?"
        r"|USED_FOR.*|PLANTS_FLAG_ON|ATTRACTS|WELCOMES|READY_TO_WELCOME|WELCOMED_WITH",
        [
            "tham gia",
            "tham quan",
            "chờ",
            "đợi",
            "xếp hàng",
            "ngắm",
            "chụp ảnh",
            "tụ tập",
            "ngồi",
            "đứng",
            "vui chơi",
            "làm việc",
        ],
    ),
    (
        "CARRIES",
        r"CARR.*|TRANSPORTS?|TOWED_ON|PICK.*UP.*|PICKING_UP|AIRCRAFT_OF|OPERATED_BY",
        ["chở", "kéo", "đẩy", "đưa đón", "vận chuyển"],
    ),
    ("LEADS_TO", r"LEADS?_.*|CONNECTS_TO|ENTRANCE_TO", ["dẫn", "dẫn vào", "dẫn tới", "nối"]),
    (
        "OVERLOOKS",
        r"OVERLOOKS|HAS_VIEW_OF|VISIBLE_.*|VIEWED_(FROM|AT)",
        ["nhìn ra", "hướng ra", "nhìn từ", "nhìn xuống"],
    ),
    (
        "IN_FRONT_OF",
        r".*IN_FRONT_OF|FACES|LOCATED_BEFORE",
        ["trước", "phía trước", "trước mặt", "đối diện"],
    ),
    (
        "BEHIND",
        r".*BEHIND|BACKED_BY|HAS_RAIL_TRACKS_BEHIND",
        ["sau", "phía sau", "đằng sau", "sau lưng"],
    ),
    (
        "UNDER",
        r"UNDER|.*_UNDER|.*BENEATH|LOCATED_BELOW|DISPLAYED_BELOW|LOCATED_AT_FOOT_OF",
        ["dưới", "bên dưới", "phía dưới", "dưới chân"],
    ),
    (
        "ABOVE",
        r".*ABOVE|LOCATED_OVER|RISES_FROM|LOCATED_ON_SUMMIT_OF|SPANS|COVERS",
        ["trên", "phía trên", "bên trên", "trên cao", "trên đỉnh"],
    ),
    (
        "ALONG",
        r".*ALONG|EXTENDS?_ACROSS|RUN_PARALLEL_TO|LOCATED_ON_BANK_OF",
        ["dọc", "dọc theo", "ven", "bên bờ"],
    ),
    (
        "NEAR",
        r"NEAR|IS_NEAR|.*_NEAR|.*BESIDE|.*ADJACENT_TO|.*NEXT_TO|FLANK.*|BORDER.*"
        r"|LOCATED_BY|HAS_NEARBY|HAS_ADJACENT_FEATURE|ARRANGED_CLOSE_TO",
        ["cạnh", "bên cạnh", "gần", "kế bên", "sát", "kề", "bên"],
    ),
    (
        "SURROUNDS",
        r"SURROUND.*|ENCIRCLES|ENCLOSES|.*AMONG|.*AMID.*|LOCATED_BETWEEN|HAS_SURROUNDINGS",
        ["quanh", "xung quanh", "bao quanh", "giữa", "bao bọc", "giữa những", "bao phủ"],
    ),
    (
        "ON",
        r"ON|.*_ON|LOCATED_ON|IS_LOCATED_ON|ATTACHED_TO|POSITIONED_AGAINST|DISPLAYED_AGAINST"
        r"|INSTALLED_AT|BEING_INSTALLED_AT|PLUGGED_INTO|ON_LINE",
        ["trên", "ở trên", "gắn trên", "đặt trên", "nằm trên"],
    ),
    (
        "LOCATED_IN",
        r"LOCATED_(IN|AT|WITHIN|INSIDE|OUTSIDE)|.*_IN|.*_AT|.*_INSIDE|.*_WITHIN"
        r"|HAS_LOCATION|HAS_ADDRESS|HAS_HOUSE_NUMBER|HAS_SETTING|ARRANGED_IN|APPEARS_IN"
        r"|PLANNED_(WITHIN|FOR)|SUSPENDED_INSIDE|HAS_GROWTH_LOCATION",
        ["ở", "tại", "trong", "bên trong", "nằm ở", "nằm trong", "thuộc", "của"],
    ),
    (
        "HAS_PART",
        r"HAS_.*|INCLUDES|FEATURES?|FEATURED(_ON)?|CONTAINS.*|BELONGS_TO|PART_OF|IS_A|IS_TYPE_OF"
        r"|HAS_ROLE|ASSOCIATED_WITH|SUPPORTS?|CREATES|PROVIDES|IRRIGATES|HAS_TYPE",
        ["có", "gồm", "bao gồm", "với", "của", "thuộc", "chứa", "cùng"],
    ),
]
COMPILED = [(name, re.compile(pattern), literals) for name, pattern, literals in GROUPS]


def group(predicate):
    """Canonical group name of a raw predicate, or None when no rule applies."""
    return next((name for name, rx, _ in COMPILED if rx.fullmatch(predicate)), None)


def relation_literals(predicate):
    return next((literals for _, rx, literals in COMPILED if rx.fullmatch(predicate)), [])

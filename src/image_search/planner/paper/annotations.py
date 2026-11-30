"""Vietnamese lexical annotations; reviewable domain resource, not query templates."""

LITERALS = {
    "Place": ["địa điểm", "nơi"],
    "Person": ["người", "ai"],
    "Object": ["vật thể"],
    "Color": ["màu", "màu sắc"],
    "Material": ["vật liệu", "chất liệu"],
    "Style": ["phong cách"],
    "name": ["tên"],
    "phone": ["số điện thoại", "điện thoại"],
}

# Grammar rules for Vietnamese image requests (paper Alg.1 "GrammarRules"; adaptation).
# Leading request words are not entities; the image word anchors the RETURN target.
REQUEST_WORDS = {"tìm", "kiếm", "cho", "tôi", "mình", "muốn", "xem", "giúp", "hãy", "bức", "tấm"}
IMAGE_WORDS = {"ảnh", "hình", "hình ảnh", "ảnh chụp", "bức ảnh", "tấm ảnh", "cảnh", "khung cảnh"}
# Attribute value types relate to their owner without a lexical relation ("cổng trắng").
ATTRIBUTE_TYPES = {"Color", "Material", "Shape", "Style", "State", "Dimension"}
# Storage/provenance keys are not user vocabulary.
TECHNICAL_PROPERTIES = {
    "aliases",
    "generation",
    "id",
    "kind",
    "name_keys",
    "record_ids",
    "scope",
    "semantic_type",
    "source_entity_id",
    "source_scopes",
    "type_evidence",
    "type_status",
    "type_version",
}
# Paper §5.2.6 gives only obj > obl; the remaining order is an empirical Vietnamese choice.
DEPENDENCY_PRIORITY = {
    "obj": 0,
    "nsubj": 1,
    "iobj": 2,
    "nmod": 3,
    "compound": 4,
    "amod": 5,
    "obl": 6,
    "acl": 7,
    "appos": 8,
    "conj": 9,
}

# Alg.1: interrogative pronouns stored on schema nodes ("who" → Person). Determiners
# such as "nào"/"gì" attach to a noun and mark it as the question target instead.
PRONOUNS = {
    "Person": ["ai", "người nào"],
    "Place": ["đâu", "ở đâu", "nơi nào", "chỗ nào"],
    "Time": ["khi nào", "lúc nào", "bao giờ"],
    "Object": ["cái gì", "vật gì"],
    "Color": ["màu gì", "màu nào"],
}
WH_DETERMINERS = {"nào", "gì", "bao nhiêu"}
# §5.2.9 ranking questions: ORDER BY the property, descending for "most".
SUPERLATIVES = {
    "nhiều nhất": True,
    "lớn nhất": True,
    "cao nhất": True,
    "dài nhất": True,
    "ít nhất": False,
    "nhỏ nhất": False,
    "thấp nhất": False,
    "ngắn nhất": False,
}

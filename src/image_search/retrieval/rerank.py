"""Cross-encoder rerank of the first results: (query, entity name + caption) pairs on CPU."""

from threading import Lock


class CrossEncoderReranker:
    def __init__(self, model, threads=4, max_length=96, quantize=True):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch, self.threads, self.max_length = torch, threads, max_length
        self.tokenizer = AutoTokenizer.from_pretrained(model)
        network = AutoModelForSequenceClassification.from_pretrained(model).eval()
        if quantize:
            network = torch.quantization.quantize_dynamic(
                network, {torch.nn.Linear}, dtype=torch.qint8
            )
        self.model = network
        self.lock = Lock()
        self.scores("ảnh", ["ảnh"])  # warm-up

    def scores(self, query, texts):
        return self.score_pairs([(query, t) for t in texts])

    def score_pairs(self, pairs):
        torch = self.torch
        with self.lock, torch.inference_mode():
            previous = torch.get_num_threads()
            torch.set_num_threads(self.threads)
            try:
                encoded = self.tokenizer(
                    [q for q, _ in pairs],
                    [t for _, t in pairs],
                    truncation=True,
                    max_length=self.max_length,
                    padding=True,
                    return_tensors="pt",
                )
                return self.model(**encoded).logits.squeeze(-1).tolist()
            finally:
                torch.set_num_threads(previous)


def document(records):
    record = records[0]
    return f"{record['entity_name']}. {record.get('mo_ta') or ''}"


def rerank_groups(reranker, catalog, result, text, top):
    """Reorder the head of each group by cross-encoder score; tail unchanged.

    `top` is a budget of pairs for the whole query, split across groups and scored in one
    model call, so multi-target queries cost about the same as single ones.
    """
    groups = [g for g in result["groups"] if len(g["results"]) >= 2]
    if not groups:
        return result
    share = max(2, top // len(groups))
    heads, pairs = [], []
    for group in groups:
        head = [r for r in group["results"][:share] if catalog.records.get(r["image_id"])]
        query = group.get("search_text") or text
        heads.append(head)
        pairs += [(query, document(catalog.records[r["image_id"]])) for r in head]
    if not pairs:
        return result
    scores = reranker.score_pairs(pairs)
    start = 0
    for group, head in zip(groups, heads, strict=True):
        part, start = scores[start : start + len(head)], start + len(head)
        if len(head) < 2:
            continue
        ranked = [head[i] for i in sorted(range(len(head)), key=lambda i: -part[i])]
        kept = {r["image_id"] for r in ranked}
        group["results"] = ranked + [r for r in group["results"] if r["image_id"] not in kept]
    return result

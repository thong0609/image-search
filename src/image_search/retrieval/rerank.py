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
        torch = self.torch
        with self.lock, torch.inference_mode():
            previous = torch.get_num_threads()
            torch.set_num_threads(self.threads)
            try:
                encoded = self.tokenizer(
                    [query] * len(texts),
                    texts,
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
    """Reorder the first `top` results of each group by cross-encoder score; tail unchanged."""
    for group in result["groups"]:
        rows = group["results"]
        head = [r for r in rows[:top] if catalog.records.get(r["image_id"])]
        if len(head) < 2:
            continue
        query = group.get("search_text") or text
        scores = reranker.scores(query, [document(catalog.records[r["image_id"]]) for r in head])
        order = sorted(range(len(head)), key=lambda i: -scores[i])
        ranked = [head[i] for i in order]
        kept = {r["image_id"] for r in ranked}
        group["results"] = ranked + [r for r in rows if r["image_id"] not in kept]
    return result

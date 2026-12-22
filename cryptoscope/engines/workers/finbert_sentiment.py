"""finBERT sentiment of news headlines (runs in work/environments/chronos, which already holds torch + transformers).

model: ProsusAI/finbert (Apache-2.0, Hugging Face): BERT further trained on financial text, three classes
positive / negative / neutral. Headlines are scored in batches on CPU; nothing is fitted here.

in.json : {"texts": [str, ...], "model": "ProsusAI/finbert", "batch": 16}
out.json: {"status": "OK", "model": ..., "scores": [{"positive": p, "negative": p, "neutral": p,
          "label": "positive|negative|neutral", "score": p_pos - p_neg}, ...]}  (same order as texts)
"""
import json
import sys


def progress(text):
    print("PROGRESS " + text, flush=True)


def main(inp, outp):
    with open(inp, encoding="utf-8") as f:
        req = json.load(f)
    texts = [str(t)[:512] for t in req.get("texts") or []]
    model_id = req.get("model") or "ProsusAI/finbert"
    batch = max(1, min(int(req.get("batch") or 16), 64))
    if not texts:
        out = {"status": "OK", "model": model_id, "scores": []}
    else:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        progress("loading " + model_id)
        tok = AutoTokenizer.from_pretrained(model_id)
        model = AutoModelForSequenceClassification.from_pretrained(model_id)
        model.eval()
        labels = {i: str(n).lower() for i, n in model.config.id2label.items()}
        scores = []
        with torch.no_grad():
            for i in range(0, len(texts), batch):
                enc = tok(texts[i:i + batch], padding=True, truncation=True, max_length=96, return_tensors="pt")
                probs = torch.softmax(model(**enc).logits, dim=-1).tolist()
                for row in probs:
                    p = {labels[j]: float(v) for j, v in enumerate(row)}
                    label = max(p, key=p.get)
                    scores.append({"positive": p.get("positive", 0.0), "negative": p.get("negative", 0.0),
                                   "neutral": p.get("neutral", 0.0), "label": label,
                                   "score": p.get("positive", 0.0) - p.get("negative", 0.0)})
                progress(f"{min(i + batch, len(texts))}/{len(texts)} headlines")
        out = {"status": "OK", "model": model_id, "scores": scores}
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(out, f)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

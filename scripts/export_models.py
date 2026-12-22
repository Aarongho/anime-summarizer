"""Convert the trained checkpoints to int8 for backend/pipeline.py and check that the converted models agree with PyTorch.

    python scripts/export_models.py --absa roberta_lr3e-05_bs32_ep5_best.pt --bertsum bertsum_best.pt --bart bart_ft/

Needs torch, transformers, onnx, onnxruntime and ctranslate2 (not needed by the app itself). Output: models/ (~700 MB).
Publish them with scripts/pack_models.py.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / "thesis")]
from absa_lib import ABSAClassifier                     # noqa: E402  same model classes as the experiments
from summ_lib import BertSumExt, bertsum_scores, generate, load_bart    # noqa: E402


def attention(a, v):
    """nn.MultiheadAttention self-attention with plain ops (the fused kernel has no ONNX export)."""
    b, n, d = v.shape; h = a.num_heads
    q, k, w = nn.functional.linear(v, a.in_proj_weight, a.in_proj_bias).chunk(3, -1)
    q, k, w = (t.view(b, -1, h, d // h).transpose(1, 2) for t in (q, k, w))
    p = torch.softmax(q @ k.transpose(-1, -2) / (d // h) ** 0.5, -1)
    return a.out_proj((p @ w).transpose(1, 2).reshape(b, -1, d))


class BertSumOnnx(nn.Module):
    """One bucket at a time, so no padding masks are needed."""

    def __init__(self, m):
        super().__init__(); self.m = m

    def forward(self, ids, seg, cls):
        top = self.m.bert(input_ids=ids, token_type_ids=seg, attention_mask=torch.ones_like(ids)).last_hidden_state
        v = top.gather(1, cls.unsqueeze(-1).expand(-1, -1, top.size(-1)))
        v = v + self.m.pos(torch.arange(cls.size(1)))[None]
        for layer in self.m.inter.layers:               # post-norm encoder layer, written out for ONNX
            v = layer.norm1(v + attention(layer.self_attn, v))
            v = layer.norm2(v + layer.linear2(torch.relu(layer.linear1(v))))
        return self.m.out(v).squeeze(-1)


class MiniLM(nn.Module):
    def __init__(self, m):
        super().__init__(); self.m = m

    def forward(self, input_ids, attention_mask):
        return self.m(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state


def to_onnx(model, args, names, axes, out, small=True):
    """Embeddings to int8; linear layers to 8 bits per block of 32 weights with float32 arithmetic (accuracy_level=1).
    Plain dynamic int8 was rejected: on a CPU without VNNI it changed the top-3 sentences of BERTSum in 20 of 20 buckets."""
    import onnx
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from onnxruntime.quantization.matmul_nbits_quantizer import DefaultWeightOnlyQuantConfig, MatMulNBitsQuantizer
    tmp = out.with_suffix(".tmp.onnx")
    with torch.no_grad():
        torch.onnx.export(model, args, str(tmp), input_names=names, output_names=["out"], dynamic_axes=axes, opset_version=17)
    if not small:
        tmp.replace(out); return
    quantize_dynamic(str(tmp), str(tmp), weight_type=QuantType.QInt8, per_channel=True, op_types_to_quantize=["Gather"])
    q = MatMulNBitsQuantizer(onnx.load(str(tmp)), algo_config=DefaultWeightOnlyQuantConfig(
        block_size=32, is_symmetric=True, accuracy_level=1, bits=8))
    q.process(); q.model.save_model_to_file(str(out)); tmp.unlink()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--absa", required=True); p.add_argument("--bertsum", required=True); p.add_argument("--bart", required=True)
    p.add_argument("--out", default=str(ROOT / "models"))
    a = p.parse_args(); out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    from transformers import AutoModel, AutoTokenizer

    def state(f):
        return torch.load(f, map_location="cpu", weights_only=True)
    dyn = {0: "b", 1: "t"}; x = torch.randint(5, 900, (2, 24))
    absa = ABSAClassifier("roberta-base"); absa.load_state_dict(state(a.absa)); absa.eval()
    to_onnx(absa, (x, torch.ones_like(x)), ["input_ids", "attention_mask"], {"input_ids": dyn, "attention_mask": dyn}, out / "absa.onnx")
    ext = BertSumExt(); ext.load_state_dict(state(a.bertsum)); ext.eval()
    to_onnx(BertSumOnnx(ext), (x[:1], torch.zeros_like(x[:1]), torch.tensor([[0, 8, 16]])), ["ids", "seg", "cls"],
            {"ids": {1: "t"}, "seg": {1: "t"}, "cls": {1: "s"}}, out / "bertsum.onnx")
    emb = "sentence-transformers/all-MiniLM-L6-v2"
    to_onnx(MiniLM(AutoModel.from_pretrained(emb).eval()), (x, torch.ones_like(x)), ["input_ids", "attention_mask"],
            {"input_ids": dyn, "attention_mask": dyn}, out / "minilm.onnx", small=False)          # 90 MB, kept in float32
    for name, repo in [("absa", "roberta-base"), ("bertsum", "bert-base-uncased"), ("minilm", emb), ("bart", a.bart)]:
        AutoTokenizer.from_pretrained(repo).backend_tokenizer.save(str(out / f"{name}_tokenizer.json"))
    shutil.rmtree(out / "bart", ignore_errors=True)
    # separate processes: torch and ctranslate2 ship different OpenMP runtimes and may crash when used together
    subprocess.run([sys.executable, "-c", "import sys, torch; from ctranslate2.converters import TransformersConverter as C; "
                    "C(sys.argv[1]).convert(sys.argv[2], quantization='int8')", a.bart, str(out / "bart")], check=True)

    # agreement check on real sentences from the test set; the converted models run without torch, as in the app
    from backend import pipeline as P
    anime = json.loads((ROOT / "data" / "anime.json").read_text())
    sents = [s for d in anime[:25] for q in d["aspects"].values() for b in q.values() for s in b["sources"]][:200]
    groups = [sents[i:i + 10] for i in range(0, 200, 10)]; src = [" ".join(sents[i:i + 5]) for i in range(0, 50, 5)]
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from backend import pipeline as P; "
            "P.MODEL_DIR = Path(sys.argv[2]); p = P.Pipeline(); d = json.load(sys.stdin); "
            "json.dump([p.sentence_probs(d[0]).tolist(), [p.importance(g).tolist() for g in d[1]], p.rewrite(d[2])], sys.stdout)")
    run = subprocess.run([sys.executable, "-c", code, str(ROOT), str(out)], input=json.dumps([sents, groups, src]),
                         capture_output=True, text=True, check=True)
    got, imp, summ = json.loads(run.stdout); got = np.array(got)
    tok = AutoTokenizer.from_pretrained("roberta-base")
    with torch.no_grad():
        ref = np.array([torch.sigmoid(absa(**tok(s, truncation=True, max_length=128, return_tensors="pt")))[0].numpy() for s in sents])
    same = ((ref >= P.THRESHOLD) == (got >= P.THRESHOLD)).mean()
    print(f"ABSA    : label decisions equal {same:.2%}, mean |dp| {np.abs(ref - got).mean():.4f}")
    ref = [bertsum_scores(ext, AutoTokenizer.from_pretrained("bert-base-uncased"), [g])[0] for g in groups]
    top = sum(set(np.argsort(-r)[:3]) == set(np.argsort(-np.array(g))[:3]) for r, g in zip(ref, imp))
    print(f"BERTSum : same top-3 {top}/{len(imp)}, mean |dp| {np.mean([np.abs(r - g).mean() for r, g in zip(ref, imp)]):.4f}")
    b, bt = load_bart(a.bart); h = generate(b, bt, src, P.MAX_NEW, P.MIN_NEW, P.BEAMS, P.LENGTH_PENALTY)
    print(f"BART    : identical summaries {sum(m == n for m, n in zip(h, summ))}/{len(h)}")
    for m, n in zip(h[:4], summ[:4]):
        print("  torch:", m, "\n  int8 :", n)
    print(f"size    : {sum(f.stat().st_size for f in out.rglob('*') if f.is_file()) / 1e6:.0f} MB in {out}")


if __name__ == "__main__":
    main()

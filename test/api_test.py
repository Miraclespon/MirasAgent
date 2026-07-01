"""快速验证远程 Embedding + Rerank API。"""
import sys, io, json
from urllib.request import Request, urlopen
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from config import (EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, EMBED_API_FORMAT,
                    RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME)

print("=" * 50)
# Embedding
print(f"[Embedding] {EMBED_MODEL_NAME}  ({EMBED_API_FORMAT})")

if EMBED_API_FORMAT == "dashscope":
    payload = json.dumps({"model": EMBED_MODEL_NAME, "input": {"texts": ["你好世界"]}})
else:
    payload = json.dumps({"model": EMBED_MODEL_NAME, "input": ["你好世界"]})
payload = payload.encode("utf-8")

req = Request(EMBED_API_URL, data=payload, headers={"Content-Type":"application/json","Authorization":f"Bearer {EMBED_API_KEY}"})
try:
    with urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    if "data" in data:
        dim = len(data["data"][0]["embedding"])
    elif "output" in data:
        out = data["output"]
        dim = len(out["embeddings"][0]["embedding"])
    print(f"  [OK] 维度={dim}")
except Exception as e:
    print(f"  [FAIL] {e}")

# Rerank
print(f"[Rerank] {RERANK_MODEL_NAME}")
payload = json.dumps({"model": RERANK_MODEL_NAME, "query": "安全审查", "documents": ["代码bug检查", "SQL注入漏洞扫描"], "top_n": 2}).encode("utf-8")
req = Request(RERANK_API_URL, data=payload, headers={"Content-Type":"application/json","Authorization":f"Bearer {RERANK_API_KEY}"})
try:
    with urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    for item in data["results"]:
        print(f"  doc[{item['index']}] score={item['relevance_score']:.4f}")
    print(f"  [OK]")
except Exception as e:
    print(f"  [FAIL] {e}")
print("=" * 50)

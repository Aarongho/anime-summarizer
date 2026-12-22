"""Split models/ into parts below GitHub's file size limit and write manifest.json (name -> parts with SHA-256).

    python scripts/pack_models.py OUT_DIR

Push OUT_DIR as the "models" branch; backend/pipeline.py downloads the parts from there.
"""
import hashlib
import json
import sys
from pathlib import Path

PART = 45 * 1024 * 1024
src, out = Path(__file__).resolve().parents[1] / "models", Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
manifest = {}
for f in sorted(x for x in src.rglob("*") if x.is_file()):
    name = f.relative_to(src).as_posix(); manifest[name] = []
    with open(f, "rb") as h:
        for i, data in enumerate(iter(lambda: h.read(PART), b"")):
            part = f"{name.replace('/', '__')}.{i:02d}"
            (out / part).write_bytes(data)
            manifest[name].append({"file": part, "sha256": hashlib.sha256(data).hexdigest()})
(out / "manifest.json").write_text(json.dumps(manifest, indent=1))
print(len(manifest), "files,", sum(map(len, manifest.values())), "parts")

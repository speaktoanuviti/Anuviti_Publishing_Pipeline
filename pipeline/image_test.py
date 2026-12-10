"""Same prompt, same size, both models, for the 8 Dec shoelace Tip row."""
import csv
import io
import os

import run

rows = list(csv.DictReader(io.StringIO(run.http.get(run.env("PIN_QUEUE_CSV_URL"), timeout=60).content.decode("utf-8-sig"))))
tips = [r for r in rows if run.is_tip(r) and "sneaker" in run.col(r, "image_prompt", "prompt")][-1:]
os.makedirs("image-test", exist_ok=True)
report = []
for n, row in enumerate(tips, 1):
    for size in ("4b", "9b"):
        run.CF_MODEL = f"@cf/black-forest-labs/flux-2-klein-{size}"
        try:
            img = run.cf_background(run.col(row, "image_prompt", "prompt"), style=run.ILLUSTRATION_STYLE, size=(1024, 768))
            img.convert("RGB").save(f"image-test/shoe{n}-{size}.jpg", quality=92)
            report.append(f"shoe{n} {size}: ok {img.size} {run.col(row, 'product')}")
        except Exception as e:
            report.append(f"shoe{n} {size}: FAILED {str(e)[:300]}")
print("\n".join(report))
open("image-test/report.txt", "w").write("\n".join(report) + "\n")

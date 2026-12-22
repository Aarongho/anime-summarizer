"""Render file HTML diagram/screenshot menjadi PNG (2x) dengan Playwright.  python docs/render.py in.html out.png [w h]"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
src, out = Path(sys.argv[1]).resolve(), sys.argv[2]
w, h = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (1620, 980)
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
    pg.goto(src.as_uri()); pg.wait_for_timeout(300)
    pg.screenshot(path=out, full_page=False)
    b.close()
print("ok", out)

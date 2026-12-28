"""Capture actual browser output and inspect NiiVue's active image at known times."""

import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

origin = "http://127.0.0.1:8094"
out = Path("results")
out.mkdir(exist_ok=True)
with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--enable-unsafe-swiftshader"])
    page = browser.new_page(viewport={"width": 1200, "height": 1350}, color_scheme="light")
    page.set_default_timeout(12000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    traces = page.locator("lb-overview")
    volumes = page.locator("lb-volumes")
    for sub in ["EEG", "Physio", "Full", "Clip", "MNI"]:
        page.goto(f"{origin}/html/dataset/1/subject/sub-{sub}")
        volumes.wait_for(state="attached")
        if sub != "MNI":
            traces.locator("output").wait_for()
            if sub == "EEG":
                assert "8 EDF+ annotations" in traces.locator(".legend").inner_text()
                for t, label in [(0, "T0"), (4.2, "T2"), (12.5, "T1"), (29.1, "T2")]:
                    traces.locator("input").fill(str(t))
                    assert traces.locator(".active").inner_text() == label
                traces.locator("input").fill("12.5")
            traces.screenshot(path=out / f"{sub}.png")
        if sub in ["EEG", "Physio", "Full"]:
            continue
        page.locator("button[data-open]").first.click()
        canvas = page.locator("canvas[data-loaded]").first
        canvas.wait_for()
        if sub == "MNI":
            page.locator("[data-layer]").select_option(index=1)
            page.get_by_text("1 labels", exact=False).wait_for()
            page.locator("[data-opacity]").fill("80")
        for t in [0, 1.999, 2, 16.754, 29.99] if sub == "Clip" else [0]:
            if sub == "Clip":
                traces.locator("input").fill(str(t))
            page.wait_for_timeout(300)
            info = volumes.evaluate("""el=>{
                const nv=[...el.views.values()][0], img=nv.volumes[0];
                return {frame:img.frame4D, crosshair:Array.from(nv.scene.crosshairPos),
                mm:Array.from(nv.frac2mm([0.5,0.5,0.5])),size:img.dimsRAS,
                slices:nv.screenSlices.map(s=>s.leftTopWidthHeight),
                left:Array.from(nv.canvasPos2frac([nv.canvas.width*0.45,nv.canvas.height*0.5])),
                right:Array.from(nv.canvasPos2frac([nv.canvas.width*0.55,nv.canvas.height*0.5]))}
                }""")
            if sub == "Clip":
                info["active"] = traces.locator(".active").inner_text()
                assert info["frame"] == int(t // 2)
                assert info["active"].split(" · ")[0] == f"Volume {int(t // 2) + 1}"
            print(sub, t, info, flush=True)
            (out / f"{sub}-{t}.json").write_text(json.dumps(info))
            canvas.screenshot(path=out / f"{sub}-{t}.png")

    if os.getenv("REACT_URL"):
        page.goto(os.environ["REACT_URL"])
        page.locator("select[aria-label=Dataset]").select_option("1")
        page.get_by_role("button", name="sub-EEG", exact=True).click()
        traces.locator("input").fill("12.5")
        assert traces.locator(".active").inner_text() == "T1"
        assert "8 EDF+ annotations" in traces.locator(".legend").inner_text()
        traces.screenshot(path=out / "React.png")
    browser.close()
    assert not errors, errors

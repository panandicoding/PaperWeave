"""Exercise packaged MV3 UI and one-use handoff in an isolated Chromium profile."""
import argparse
import logging
import os
from pathlib import Path
import tempfile
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]


def test_ui(ctx, port, screenshot):
    worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=12000)
    extension_id = worker.url.split("/")[2]
    page = ctx.new_page()
    page.set_viewport_size({"width": 410, "height": 600})
    page.goto(f"chrome-extension://{extension_id}/popup.html")
    page.set_default_timeout(6000)
    page.locator("#title").fill("低资源场景下的模型评测")
    en = "We evaluated three models on 1,200 samples. Two reviewers independently checked each response."
    zh = "我们在 1,200 个样本上评估了三种模型。两位评审者独立核查了每份回答。"
    page.locator("#en").fill(en)
    page.locator("#zh").fill("120 例")
    expect(page.locator("#numbers")).to_be_visible()
    page.locator("#zh").fill(zh)
    expect(page.locator("#numbers")).to_be_hidden()
    page.reload()
    expect(page.locator("#en")).to_have_value(en)
    assert page.evaluate("document.body.scrollHeight <= 600")
    if screenshot:
        page.locator("body").screenshot(path=ROOT / "docs/screenshots/extension.png")
    page.locator("#port").fill(str(port))
    with ctx.expect_page() as opened:
        page.locator("#send").click()
    work = opened.value
    work.wait_for_url("**/#/paper/*", timeout=12000)
    assert en not in work.url and zh not in work.url
    expect(work.locator(".kind-paragraph .cell-en textarea").first).to_have_value(en)
    expect(work.locator(".kind-paragraph .cell-zh textarea").first).to_have_value(zh)
    assert worker.evaluate("async () => Object.keys(await chrome.storage.session.get(null))") == ["draft"]
    page.locator("#clear").click()
    page.locator("#clear").click()
    page.reload()
    expect(page.locator("#en")).to_have_value("")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--screenshots", action="store_true")
    args.add_argument("--channel", default="chromium")
    args.add_argument("--extension", type=Path, default=ROOT / "extension")
    opts = args.parse_args()
    path = opts.extension.resolve()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="pw_ext_") as folder, sync_playwright() as pw:
        for key in list(os.environ):
            if key.endswith("_API_KEY") or key.startswith("PAPERWEAVE_"):
                del os.environ[key]
        os.environ.update(PAPERWEAVE_DATA=folder, PAPERWEAVE_NO_SEED="1")
        import app
        server = make_server("127.0.0.1", 0, app.app, threaded=True)
        Thread(target=server.serve_forever, daemon=True).start()
        ctx = pw.chromium.launch_persistent_context(
            str(Path(folder) / "profile"), channel=opts.channel, headless=True, device_scale_factor=2,
            args=[f"--disable-extensions-except={path}", f"--load-extension={path}"])
        try:
            test_ui(ctx, server.server_port, opts.screenshots)
        finally:
            ctx.close()
            server.shutdown()
            server.server_close()
    print("MV3 checks passed.")


if __name__ == "__main__":
    main()

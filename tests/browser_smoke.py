"""Optional UI smoke test. Run python -m tests.browser_smoke --channel msedge.

Only the built-in example and a local test model are used. Pass --screenshots
to update the README images after a UI change.
"""
import argparse
import logging
import os
from pathlib import Path
import tempfile
import zipfile
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from tests import mock_llm


def run(url, channel, screenshots, mock_base):
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel, headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(6000)
        get = page.locator

        def capture(name):
            if screenshots:
                page.mouse.move(1, 1)
                expect(get(".toast")).to_have_count(0, timeout=6500)
                page.wait_for_timeout(600)
                path = Path(__file__).resolve().parents[1] / "docs" / "screenshots" / (name + ".png")
                page.screenshot(path=path)

        def modal_fit():
            for width in (320, 390, 768, 1440):
                page.set_viewport_size({"width": width, "height": 850})
                page.wait_for_timeout(180)
                for selector in (".modal", ".modal-head", ".modal-body", ".modal-foot"):
                    assert get(selector).evaluate("el => el.scrollWidth <= el.clientWidth + 1"), (selector, width)
            page.set_viewport_size({"width": 1440, "height": 900})

        def fit():
            for selector in [".lib-page", ".ws-topbar", ".editor-scroll", ".assist-scroll"]:
                for el in get(selector).all():
                    assert el.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), selector

        page.goto(url)
        expect(get(".paper-card")).to_have_count(1)
        capture("library")
        get(".star-btn").click()
        get('[data-filter="starred"]').click()
        get('button[data-layout="list"]').click()
        page.reload()
        expect(get(".star-btn")).to_have_attribute("aria-pressed", "true")
        expect(get("#papers-grid")).to_have_attribute("data-layout", "list")
        page.keyboard.press("/")
        expect(get("#lib-search")).to_be_focused()
        get("#lib-search").fill("unknown-search-test")
        expect(get(".no-results")).to_be_visible()
        get("[data-clear-filter]").click()
        get('button[data-layout="grid"]').click()
        for width in [320, 390, 768, 1024, 1440]:
            page.set_viewport_size({"width": width, "height": 900})
            fit()
        page.evaluate("""() => {
            const dt = new DataTransfer();
            dt.items.add(new File(['# Draft'], 'Draft.md'));
            document.querySelector('.lib-page').dispatchEvent(new DragEvent('drop', {dataTransfer: dt}));
        }""")
        expect(get("#dz-file")).to_contain_text("Draft.md")
        page.keyboard.press("Escape")
        get(".card-title a").click()
        expect(get(".kind-paragraph").first).to_be_visible()
        page.wait_for_timeout(800)
        capture("workspace")
        get('[data-tab="check"]').click()
        expect(get(".qa-stat").first).to_be_visible()
        capture("qa")
        get('[data-check-sub="style"]').click()
        expect(get(".score-ring").first).to_be_visible()
        capture("style")
        get('[data-tab="polish"]').click()
        get("#btn-export").click()
        expect(get("#btn-do-export")).to_be_visible()
        capture("export")
        page.keyboard.press("Escape")
        page.keyboard.press("F8")
        expect(get(".outline-pane")).to_be_hidden()
        page.keyboard.press("Escape")
        expect(get(".outline-pane")).to_be_visible()
        get("#btn-more").click()
        get('[data-size="1"]').click()
        expect(get("#text-scale")).to_have_text("110%")
        get("#text-scale").click()
        page.keyboard.press("Escape")

        # Notes must also arrive and be editable in a second open tab.
        second = ctx.new_page()
        second.on("pageerror", lambda e: errors.append(str(e)))
        second.goto(page.url)
        second.wait_for_selector("#note-count")
        get(".active-actions [data-edit-note]").click()
        note = "核对摘要和方法章节中的样本量。"
        get("#note-draft").fill(note)
        get('[data-note="save"]').click()
        expect(second.locator(".row-note")).to_contain_text(note)
        get("#btn-export").click()
        get("#show-notes").click()
        expect(get(".note-item")).to_contain_text(note)
        capture("notes")
        second.locator(".row-note").click()
        second.locator('[data-note="resolve"]').click()
        expect(get("#note-count")).to_have_text("0")
        expect(get(".note-item.resolved")).to_be_visible()
        second.close()
        get(".row-note").click()
        get('[data-note="remove"]').click()
        get('[data-note="delete"]').click()
        expect(get(".row-note")).to_have_count(0)

        # The test server is local. Pause sync to inspect the exact accepted text.
        assert ctx.request.post(url + "api/settings", data={
            "provider": "custom", "base_url": mock_base, "model": "local-test",
            "auto_sync": False, "api_key": "dummy-local-only",
        }).ok
        page.reload()
        text = get(".seg-row.is-active .cell-zh textarea")
        before = text.input_value()
        get('[data-tab="history"]').click()
        get('[data-open-snapshots]').click()
        get('#snapshot-name').fill('导师一审前')
        get('#snapshot-save').click()
        expect(get('.snapshot-item')).to_have_count(1)
        baseline = get('.snapshot-item').get_attribute('data-id')
        modal_fit()
        capture("snapshots")
        page.keyboard.press("Escape")
        get('[data-tab="polish"]').click()
        get("#btn-humanize").click()
        expect(get("#review-accept")).to_be_enabled()
        get('[data-select="none"]').click()
        expect(get('#review-accept')).to_be_disabled()
        get('[data-select="all"]').click()
        modal_fit()
        capture("review")
        get('[data-mode="pair"]').click()
        expect(get(".review-copy section")).to_have_count(2)
        get('[data-mode="clean"]').click()
        after = get(".review-copy section").inner_text()
        assert before != after
        get(".review-modal .modal-foot [data-close]").click()
        expect(text).to_have_value(before)
        get("#btn-humanize").click()
        get('[data-select="none"]').click()
        get('[data-sentence]').first.check()
        get('button[data-mode="clean"]').click()
        partial = get(".review-copy section").inner_text()
        assert partial != before and partial != after
        get("#review-accept").click()
        expect(text).to_have_value(partial)
        get("#btn-export").click()
        get("#word-track").check()
        get("#word-baseline").select_option(baseline)
        get('[data-format="pdf"]').click()
        expect(get("#word-options")).to_be_hidden()
        get('[data-format="docx"]').click()
        modal_fit()
        capture("tracked")
        with page.expect_download() as download:
            get("#btn-do-export").click()
        assert "修订" in download.value.suggested_filename
        with zipfile.ZipFile(download.value.path()) as doc:
            xml = doc.read("word/document.xml")
            assert b"<w:ins " in xml and b"<w:del " in xml
        second = ctx.new_page()
        second.goto(page.url)
        second_text = second.locator(".seg-row.is-active .cell-zh textarea")
        expect(second_text).to_have_value(partial)
        get("#btn-more").click()
        get('[data-top-action="snapshots"]').click()
        get('[data-snap="restore"]').click()
        get('[data-confirm="restore"]').click()
        expect(text).to_have_value(before)
        expect(second_text).to_have_value(before)
        second.close()
        get("#btn-more").click()
        get('[data-top-action="snapshots"]').click()
        expect(get('.snapshot-item')).to_have_count(2)
        get('[data-snap="restore"]').first.click()
        get('[data-confirm="restore"]').click()
        expect(text).to_have_value(partial)
        get("#btn-humanize").click()
        get("#review-accept").click()
        expect(text).to_have_value(after)
        get('[data-polish="concise"]').click()
        expect(get("#review-accept")).to_be_enabled()
        page.keyboard.press("Escape")
        expect(text).to_have_value(after)
        for width in [320, 390, 768, 1024, 1280, 1440]:
            page.set_viewport_size({"width": width, "height": 844})
            page.wait_for_timeout(220)
            fit()
            if width < 901:
                get("#btn-outline").click()
                expect(get("#doc-search-input")).to_be_visible()
                get(".outline-backdrop").click()
                expect(get(".outline-pane")).to_be_hidden()
        page.keyboard.press("Control+k")
        expect(get("#doc-search-input")).to_be_focused()
        get("#doc-search-input").fill("evidence")
        get(".outline-result").last.click()
        selected = get(".seg-row.is-active").get_attribute("data-id")
        page.reload()
        expect(get(".seg-row.is-active")).to_have_attribute("data-id", selected)
        # On a phone, the confirmation stays in view and deletion is reversible
        # up to the explicit confirmation click.
        page.set_viewport_size({"width": 390, "height": 844})
        get("#btn-more").click()
        get('[data-top-action="snapshots"]').click()
        expect(get(".snapshot-item")).to_have_count(3)
        get('[data-snap="delete"]').first.click()
        get('[data-cancel]').click()
        expect(get(".snapshot-item")).to_have_count(3)
        get('[data-snap="delete"]').first.click()
        get('[data-confirm="delete"]').click()
        expect(get(".snapshot-item")).to_have_count(2)
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 1440, "height": 900})
        # A final bilingual review uses a fresh baseline and no remote model.
        endpoint = url + "api/papers/" + page.url.rsplit("/", 1)[-1]
        paper = ctx.request.get(endpoint).json()
        initial = [s for s in paper["segments"] if s["kind"] == "paragraph"]
        sample = next(s for s in initial if "1,200" in s["en"])
        other = next(s for s in initial if s["id"] != sample["id"])
        snap = ctx.request.post(endpoint + "/snapshots", data={"name": "提交合作者前"}).json()["snapshot"]["id"]
        edit_url = url + "api/segments/" + sample["id"]
        for side in ("en", "zh"):
            assert ctx.request.patch(edit_url, data={"side": side, "value": sample[side].replace("1,200", "1,250")}).ok
        assert ctx.request.patch(url + "api/segments/" + other["id"],
                                 data={"side": "en", "value": other["en"] + " See Appendix A."}).ok
        assert ctx.request.put(edit_url + "/note", data={"text": "待查原始记录", "version": sample["meta"].get("note_version", 0)}).ok
        assert ctx.request.post(endpoint + "/glossary", data={"en": "peer review", "zh": "同行评审"}).ok
        page.reload()
        get("#btn-more").click()
        get('[data-top-action="snapshots"]').click()
        get('[data-snap="compare"]').first.click()
        expect(get('.cmp-item[data-action="edited"]')).to_have_count(2)
        expect(get('.cmp-list ins').first).to_have_text("1,250")
        expect(get('.cmp-list del').first).to_have_text("1,200")
        expect(get('#cmp-restore')).to_be_disabled()
        get('.cmp-title input').first.check()
        modal_fit()
        get('.comparison-modal .modal-body').evaluate('el => el.scrollTop = 0')
        capture("comparison")
        get('[data-view="pair"]').click()
        expect(get('.cmp-pair').first).to_be_visible()
        get('.cmp-tabs [data-filter="numbers"]').click()
        expect(get('.cmp-item')).to_have_count(1)
        expect(get('#cmp-restore')).to_be_disabled()
        with page.expect_download() as changes:
            get('#cmp-download').click()
        summary = changes.value.path().read_text(encoding="utf-8-sig")
        assert "1,250" in summary and "1,200" in summary and "待查原始记录" not in summary
        get('#cmp-to').select_option(baseline)
        expect(get('#cmp-restore')).to_be_hidden()
        expect(get('.cmp-title input')).to_have_count(0)
        get('#cmp-to').select_option('')
        get('.cmp-tabs [data-filter="numbers"]').click()
        get('.cmp-title input').check()
        get('#cmp-restore').click()
        get('[data-cancel-restore]').click()
        get('#cmp-restore').click()
        with page.expect_navigation():
            get('[data-do-restore]').click()
        expect(get('.toast').first).to_contain_text('已恢复所选段落')
        updated = ctx.request.get(endpoint).json()
        blocks = {s["id"]: s for s in updated["segments"]}
        assert blocks[sample["id"]]["en"] == sample["en"]
        assert blocks[sample["id"]]["meta"]["review_note"]["text"] == "待查原始记录"
        assert blocks[other["id"]]["en"].endswith(" See Appendix A.")
        history = ctx.request.get(endpoint + '/snapshots').json()["snapshots"]
        assert history[0]["automatic"] and history[1]["id"] == snap
        assert not errors, errors
        browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", help="e.g. msedge or chrome. Defaults to bundled Chromium.")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="paperweave_ui_") as data:
        for key in list(os.environ):
            if key.endswith("_API_KEY") or key.startswith("PAPERWEAVE_"):
                del os.environ[key]
        os.environ["PAPERWEAVE_DATA"] = data
        import app
        server = make_server("127.0.0.1", 0, app.app, threaded=True)
        Thread(target=server.serve_forever, daemon=True).start()
        # An illustrative edit on the bundled abstract gives the diff viewer
        # insertions and deletions instead of only a mock response suffix.
        original = mock_llm._extract_rewrite_source

        def example_edit(user, system):
            answer = original(user, system)
            if answer and "文献综述、审稿回复" in answer:
                return (answer.split("（标准人工化）")[0]
                        .replace("大模型已经开始撰写", "大模型已被用于撰写")
                        .replace("但引用读起来流畅，并不意味着它忠实", "但行文流畅并不保证引用忠实")
                        .replace("只检查是否附了引用", "只看有无引用")
                        .replace("而不判断", "却未判断"))
            return answer

        mock_llm._extract_rewrite_source = example_edit
        original_reply = mock_llm.build_reply

        def example_reply(body):
            code, reply = original_reply(body)
            if code == 200 and isinstance(reply, dict) and reply.get("choices"):
                message = reply["choices"][0].get("message", {})
                if "文献综述、审稿回复" in message.get("content", ""):
                    message["content"] = message["content"].removesuffix("（测试）")
            return code, reply

        mock_llm.build_reply = example_reply
        mock = mock_llm.start_background(port=0)
        try:
            run(f"http://127.0.0.1:{server.server_port}/", args.channel, args.screenshots,
                f"http://127.0.0.1:{mock.server_address[1]}/v1")
        finally:
            server.shutdown()
            server.server_close()
            mock.shutdown()
            mock.server_close()
    print("PaperWeave browser checks passed.")


if __name__ == "__main__":
    main()

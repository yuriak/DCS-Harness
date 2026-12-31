"""Opt-in A16 UI layout checks. Isolated Chromium, routed fixture and a local resident with simulated RPC."""

import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "tools/src/py/dcs_harness_runtime/web"
fixture = json.loads((ROOT / "tests/fixtures/panel.json").read_text())


def check(browser, width, height):
    page = browser.new_page(
        viewport={"width": width, "height": height}, service_workers="block"
    )
    submitted = []
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    offline = False

    def respond(route):
        path = urlsplit(route.request.url).path
        if path == "/ui/state":
            if offline:
                return route.abort()
            return route.fulfill(json=fixture)
        if path == "/ui/action":
            submitted.append(route.request.post_data_json)
            return route.fulfill(json={"ok": True, "data": {"mode": "takeover"}})
        assets = {
            "/ui/": "index.html",
            "/ui/panel.js": "panel.js",
            "/ui/panel.css": "panel.css",
        }
        if path in assets:
            return route.fulfill(path=WEB / assets[path])
        return route.abort()

    page.route("**/*", respond)
    page.goto("http://127.0.0.1:17777/ui/")
    expect(page.locator("#mission")).to_have_text("Training sample")
    expect(page.locator("#addons img")).to_have_count(0)
    for selector, text in (
        ("agent", "muted"),
        ("addons", "demo.shared"),
        ("diff", "temperature"),
        ("diagnostics", "cleanup_failed"),
    ):
        expect(page.locator("#" + selector)).to_contain_text(text)
    assert page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
    screenshot(page, "fixture", width)
    page.locator("#reload").scroll_into_view_if_needed()
    expect(page.locator("#takeover")).to_be_in_viewport()
    offline = True
    page.locator("#reload").click()
    expect(page.locator("#clock")).to_contain_text("Stale")
    expect(page.locator("#takeover")).to_be_disabled()
    expect(page.locator("#resume")).to_be_disabled()
    expect(page.locator("#addons button").first).to_be_disabled()
    offline = False
    page.locator("#reload").click()
    expect(page.locator("#resume")).to_be_enabled()
    page.locator("#takeover").click()
    expect(page.locator("#notice")).to_contain_text("takeover · takeover")
    assert submitted == [{"action": "takeover"}] and not errors
    page.close()


def screenshot(page, source, width):
    if directory := os.getenv("PANEL_EVIDENCE"):
        page.screenshot(
            path=str(Path(directory) / f"{source}-{width}.png"), full_page=True
        )


def resident(browser):
    sys.path.insert(0, str(ROOT / "tools/src/py"))
    from dcs_harness_runtime.server import CapabilityServer

    with tempfile.TemporaryDirectory() as folder:
        server = CapabilityServer(Path(folder), port=0, autostart_plugins=())
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        rt = server.httpd.runtime
        ctl = rt.control
        ctl.identify = lambda: "42"
        ctl.rpc = lambda service, method, **kw: {
            "GetTime": {"time": 1},
            "GetMissionName": {"name": "Local flight"},
            "GetPaused": {"paused": False},
        }.get(method, {})
        pages = []
        errors = []
        try:
            ctl.command("resume", ctl.observe({}, attach=True))
            url = rt.ui.command("start")["url"]
            for width, height in ((1440, 900), (390, 844)):
                tab = browser.new_page(viewport={"width": width, "height": height})
                tab.on("pageerror", lambda err: errors.append(str(err)))
                tab.on("dialog", lambda dialog: dialog.accept())
                pages.append(tab)
                tab.goto(url)
                expect(tab.locator("#summary")).to_contain_text("active")
                expect(tab.locator("#resume")).to_be_disabled()
            a, b = pages
            a.locator("#pause").click()
            for tab in pages:
                expect(tab.locator("#resume")).to_be_enabled()
                expect(tab.locator("#summary")).to_contain_text("RUNNING")
                assert tab.evaluate(
                    "document.documentElement.scrollWidth<=window.innerWidth"
                )
                screenshot(tab, "resident", tab.viewport_size["width"])
            stale = ctl.snapshot()
            b.locator("#resume").click()
            expect(a.locator("#summary")).to_contain_text("active")
            assert rt.dispatch("control", "status").data["mode"] == "active"
            a.locator("#pause").click()
            expect(b.locator("#resume")).to_be_enabled()

            def old():
                return b.evaluate(
                    """async s=>{const r=await fetch('/ui/action',{method:'POST',headers:{'Content-Type':'application/json','X-Panel':document.querySelector('meta[name=panel]').content},body:JSON.stringify(s)});return r.ok?(await r.json()).ok:r.status}""",
                    dict(
                        action="resume",
                        **{
                            k: stale[k]
                            for k in (
                                "generation",
                                "session_epoch",
                                "workspace_id",
                                "resident_instance_id",
                            )
                        },
                    ),
                )

            assert old() is False and ctl.mode == "paused"
            a.locator("#takeover").click()
            expect(b.locator("#summary")).to_contain_text("takeover")
            expect(b.locator("#resume")).to_be_disabled()
            rt.ui.command("start")
            assert old() == 403
            expect(b.locator("#takeover")).to_be_disabled()
            b.reload()
            expect(b.locator("#stop")).to_be_enabled()
            rt.ui.until = 0
            expect(b.locator("#stop")).to_be_disabled()
            assert old() == 403
            rt.ui.command("start")
            b.reload()
            expect(b.locator("#stop")).to_be_enabled()
            a.close()
            assert ctl.mode == "takeover"
            b.locator("#stop").click()
            expect(b.locator("#summary")).to_contain_text("stopped")
            assert ctl.mode == "stopped" and not errors
            print(
                "resident 1440x900 + 390x844, stale denial, two tabs, pause/resume, takeover, stop OK"
            )
        finally:
            for tab in pages:
                if not tab.is_closed():
                    tab.close()
            server.shutdown()
            thread.join(3)
            assert not thread.is_alive()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for size in ((390, 844), (1440, 900)):
                check(browser, *size)
            resident(browser)
        finally:
            browser.close()

"""Opt-in A16 UI layout checks. Isolated Chromium, no live resident or DCS."""

import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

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
    page.locator("#reload").scroll_into_view_if_needed()
    expect(page.locator("#takeover")).to_be_in_viewport()
    offline = True
    page.locator("#reload").click()
    expect(page.locator("#clock")).to_contain_text("Stale")
    expect(page.locator("#resume")).to_be_disabled()
    expect(page.locator("#addons button").first).to_be_disabled()
    offline = False
    page.locator("#reload").click()
    expect(page.locator("#resume")).to_be_enabled()
    page.locator("#takeover").click()
    expect(page.locator("#notice")).to_contain_text("takeover · takeover")
    assert submitted == [{"action": "takeover"}] and not errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for size in ((390, 844), (1440, 900)):
                check(browser, *size)
        finally:
            browser.close()

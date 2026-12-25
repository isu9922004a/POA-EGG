"""Run with python tests/smoke.py after installing Playwright and Chromium."""
import csv
import io
import json
import shutil
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
KEY = "shooting_tracker_v2"
NOTE = '測試, "現場核對"'
TARGET = dict(sent=5, expected=5, recv=0, unfired=0, misfires=0, deformed=0)
# Old waves must retain their targets even after changing defaults for new waves.
BACKUP = dict(version=2, globalReceived=40, targetCount=1, expectedShots=[6],
              waves=[dict(id=7, targets=[dict(TARGET, recv=5), TARGET])],
              activeWaveIndex=0, activeTargetIndex=1, view="operate")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def download(page, selector):
    with page.expect_download() as event:
        page.locator(selector).tap()
    return event.value.path().read_text(encoding="utf-8-sig")


def check_setup(page, url):
    page.goto(url)
    page.locator('[data-add="100"]').tap()
    page.fill("#expected-0", "8")
    page.locator("#applyAll").tap()
    expect(page.locator("#expected-1")).to_have_value("8")
    page.locator("#startWave").tap()
    expect(page.locator("#remainingShots")).to_have_text("84")
    assert page.evaluate("document.activeElement.tagName !== 'INPUT'")
    page.locator("#mainActionBtn").tap()
    expect(page.locator("#recvInput")).to_have_value("8")
    page.locator("#mainActionBtn").tap()
    page.locator('[data-counter="unfired:1"]').tap()
    page.locator("[data-copy-sent]").tap()
    expect(page.locator("#recvInput")).to_have_value("7")
    expect(page.locator("#remainingShots")).to_have_text("85")
    page.fill("#unfiredInput", "9")
    expect(page.locator("#remainingShots")).to_have_text("92")
    page.locator('[data-view="records"]').tap()
    page.locator('[data-filter="pending"]').tap()
    expect(page.locator("[data-open-target]")).to_have_count(1)
    page.locator('[data-open-target="0:1"]').tap()
    expect(page.locator("#unfiredInput")).to_have_value("9")
    page.close()


def check_legacy(page, url):
    old = dict(globalReceived=20, targetCount=1, expectedShots=[5, 5],
               waves=[dict(id=1, targets=[dict(sent=5, recv="", unfired="", misfires="", deformed="")])])
    page.goto(url + "manifest.json")
    page.evaluate("old => localStorage.shooting_tracker_promax_v1=JSON.stringify(old)", old)
    page.goto(url)
    expect(page.locator("#remainingShots")).to_have_text("15")
    page.wait_for_function("key => !!localStorage.getItem(key)", arg=KEY)
    migrated = page.evaluate("key => JSON.parse(localStorage.getItem(key))", KEY)
    assert migrated["expectedShots"] == [5] and migrated["waves"][0]["targets"][0]["recv"] == 0

    page.locator("#settingsBtn").tap()
    page.evaluate("() => { Storage.prototype.setItem = () => { throw new Error('quota') } }")
    page.set_input_files("#importFile", {"name": "backup.json", "mimeType": "application/json",
                                         "buffer": json.dumps(BACKUP).encode()})
    page.locator("#alertOk").tap()
    expect(page.locator("#globalReceivedInput")).to_have_value("20")
    expect(page.locator("#settingsSheet")).to_be_visible()
    assert page.evaluate("key => JSON.parse(localStorage.getItem(key))", KEY) == migrated
    page.close()


def check(page, url):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)
    page.goto(url + "manifest.json")
    page.evaluate("([key, data]) => localStorage.setItem(key, JSON.stringify(data))", [KEY, BACKUP])
    page.goto(url)
    expect(page.locator("#sentInput")).to_have_value("5")
    expect(page.locator("#recvInput")).to_have_value("0")
    page.fill("#recvInput", "4")
    page.locator('[data-counter="missingCases:1"]').tap()
    page.fill("#caseNote", NOTE)
    page.wait_for_function(
        "([key, note]) => JSON.parse(localStorage.getItem(key)).waves[0].targets[1].caseNote === note",
        arg=[KEY, NOTE],
    )
    page.wait_for_function("() => !!navigator.serviceWorker.controller")
    page.context.set_offline(True)
    page.reload()
    expect(page.locator("#recvInput")).to_have_value("4")
    expect(page.locator("#caseNote")).to_have_value(NOTE)
    page.context.set_offline(False)

    page.locator('.seg-btn[data-view="stats"]').tap()
    data = json.loads(download(page, "[data-export-json]"))
    assert data["expectedShots"] == [6]
    first, second = data["waves"][0]["targets"]
    assert first["recv"] == 5 and first["missingCases"] == 0
    assert second["recv"] == 4 and second["missingCases"] == 1 and second["caseNote"] == NOTE
    rows = list(csv.DictReader(io.StringIO(download(page, "[data-export-csv]"))))
    assert len(rows) == 2 and rows[1]["彈殼短少備註"] == NOTE
    assert rows[1]["彈殼短少"] == "1" and rows[1]["未歸類差異"] == "0"

    page.locator('.seg-btn[data-view="records"]').tap()
    page.locator('[data-delete-wave="0"]').tap()
    page.locator("#alertOk").tap()
    assert page.evaluate("key => JSON.parse(localStorage.getItem(key)).waves", KEY) == []
    page.locator(".toast button").tap()
    assert page.evaluate("key => JSON.parse(localStorage.getItem(key)).waves", KEY) == data["waves"]
    assert not errors, errors


if __name__ == "__main__":
    handler = partial(QuietHandler, directory=str(ROOT))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        try:
            for test in (check_setup, check_legacy, check):
                mobile = browser.new_page(viewport={"width": 360, "height": 740},
                                          has_touch=True, is_mobile=True)
                test(mobile, f"http://127.0.0.1:{server.server_port}/")
            print("Mobile smoke test passed")
        finally:
            browser.close()
            server.shutdown()

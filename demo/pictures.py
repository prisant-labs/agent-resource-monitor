"""Takes the pictures for the README and the website, and checks the demo and the website in a browser.

    python demo/pictures.py            take the pictures in docs/images again
    python demo/pictures.py --check    click through the demo and the website, and take no pictures

It opens nothing but the built demo and the website, so no picture can show a real PC. It needs
`python -m pip install playwright` and `python -m playwright install --only-shell chromium`.
"""

import argparse
import contextlib
import datetime
import functools
import hashlib
import http.server
import json
import re
import tempfile
import threading
import urllib.parse
from pathlib import Path

import build
from agent_resource_monitor import places

IMAGES = build.ROOT / "docs" / "images"
NOTE = IMAGES / "made-from.json"
WIDTH = 1180
SIDE = 212  # the navigation, which the pictures leave out
# A fixed clock, time zone and language, so that a picture changes only when the page does.
CLOCK = datetime.datetime(2026, 12, 16, 14, 40, 20, tzinfo=datetime.timezone(datetime.timedelta(hours=-5)))
SAME = {"timezone_id": "America/New_York", "locale": "en-US", "reduced_motion": "reduce"}
NAMES = ("overview", "session", "question", "history")


def fingerprint():
    """Tells one built demo from another, whatever the line endings of this checkout are."""
    return hashlib.sha256(build._text(build.PAGE).encode("utf-8")).hexdigest()


def made_from():
    """The fingerprint of the demo that the pictures show, or None."""
    here = NOTE.exists() and all((IMAGES / ("%s-%s.png" % (n, mode))).exists() for n in NAMES for mode in ("light", "dark"))
    return json.loads(NOTE.read_text(encoding="utf-8"))["demo_sha256"] if here else None


# ---------- the pictures ----------

def _part(page, first, last, below=16):
    """The part of the page from the top of one element to the end of another, with some space around it."""
    a, b = page.locator(first).bounding_box(), page.locator(last).bounding_box()
    top = a["y"] + page.evaluate("scrollY")  # a box is measured from the edge of the screen
    end = b["y"] + b["height"] + page.evaluate("scrollY")
    left = page.locator("main").bounding_box()["x"]
    return {"x": left, "y": max(0, top - 20), "width": WIDTH, "height": end - max(0, top - 20) + below}


def take(browser):
    IMAGES.mkdir(parents=True, exist_ok=True)
    for mode in ("light", "dark"):
        page = browser.new_page(viewport={"width": WIDTH + SIDE, "height": 900}, color_scheme=mode, device_scale_factor=1.5, **SAME)

        def shot(name, **of):
            page.mouse.move(0, 0)
            page.screenshot(path=str(IMAGES / ("%s-%s.png" % (name, mode))), full_page=True, **of)
        page.clock.set_fixed_time(CLOCK)
        page.goto(build.PAGE.as_uri())
        page.wait_for_selector("#lanes .lane")
        page.add_style_tag(content=".demo { display: none !important; } .top { position: static !important; } :focus-visible { outline: none !important; } #ask::backdrop { background: var(--surface); }")
        shot("overview", clip=_part(page, ".top", "#lanes"))

        page.click("#tab-processes")
        page.wait_for_selector(".owners")
        page.locator(".owners .pick").filter(has_text="Fix the checkout flow").click()
        page.wait_for_selector("#details .small-chart")
        rows = page.locator(".procs tbody tr")
        shot("session", clip=_part(page, "#listPart", "#details"))

        rows.nth(1).locator("[data-pid]").click()
        page.wait_for_selector("#ask[open]")
        page.locator("#ask").screenshot(path=str(IMAGES / ("question-%s.png" % mode)))
        page.click("#askCancel")

        page.click("#tab-history")
        page.click("#periods button:last-child")
        page.wait_for_function("document.querySelectorAll('#commitChart svg, #cpuChart svg').length === 2 && !document.querySelector('.waiting')")
        shot("history", clip=_part(page, "#history", "#cpuChart", 4))
        page.close()
    NOTE.write_text(json.dumps({"demo_sha256": fingerprint()}) + "\n", encoding="utf-8", newline="\n")


# ---------- the checks ----------

class Watch:
    """A page that must not fail, log an error, or ask any other place for anything."""

    def __init__(self, browser, home, **more):
        self.page = browser.new_page(viewport={"width": WIDTH, "height": 900}, **SAME, **more)
        self.bad = []
        self.page.on("pageerror", lambda e: self.bad.append("script error: %s" % e))
        self.page.on("console", lambda m: self.bad.append("console: " + m.text) if m.type == "error" else None)
        self.page.on("request", lambda r: None if r.url.startswith((home, "data:")) else self.bad.append("asked for " + r.url))
        self.page.on("response", lambda r: self.bad.append("%d for %s" % (r.status, r.url)) if r.status >= 400 else None)


def need(what, found, wanted):
    if found != wanted:
        raise SystemExit("%s: found %r, expected %r." % (what, found, wanted))


def pick(p, title):
    p.locator(".owners .pick").filter(has_text=title).first.click()
    p.wait_for_selector("#details .procs")


def check_pointer(p):
    """A process above the pointer ends. The button under the pointer has to stay that of the same process."""
    pick(p, "Speed up the search page")
    before, under = p.viewport_size, "([x, y]) => (document.elementFromPoint(x, y).closest('[data-pid]') || { dataset: {} }).dataset.pid"
    ends = """async () => {
      const page = api.page;
      api.page = async (fresh) => {
        const next = await page(fresh), row = next.rows.find((r) => r.label === "Speed up the search page");
        row.tree = row.tree.filter((q, i) => i !== 2);
        return next;
      };
      await load(true);
      api.page = page;
    }"""
    for height in (700, 1500):  # in a tall window the details cannot scroll to make up for it
        p.set_viewport_size({"width": before["width"] + 400, "height": height})
        p.evaluate("() => { scrollTo(0, 0); return load(true); }")
        button = p.locator("#details [data-pid]").nth(4)
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        p.mouse.move(x, y)
        was = p.evaluate(under, [x, y])
        count = p.locator("#details .procs tbody tr").count()
        p.evaluate(ends)
        need("The process under the pointer, before and after a refresh, in a window of %d" % height,
             (bool(was), p.evaluate(under, [x, y]), p.locator("#details .procs tbody tr").count()), (True, was, count - 1))
        p.mouse.move(0, 0)
    p.set_viewport_size(before)
    p.keyboard.press("Escape")
    # A row of the list goes that stands above the pointer.
    row = p.locator(".owners > tbody > tr").nth(20)
    row.scroll_into_view_if_needed()
    p.evaluate("scrollBy(0, 300)")
    box = row.bounding_box()
    p.mouse.move(box["x"] + 60, box["y"] + box["height"] / 2)
    at = "() => { const r = document.querySelector('.owners tr[data-hold]:hover'); return [r.dataset.hold, r.getBoundingClientRect().top]; }"
    was, top = p.evaluate(at)
    p.evaluate("""async () => {
      const page = api.page, first = document.querySelector(".owners tr[data-hold]").dataset.hold;
      api.page = async (fresh) => {
        const next = await page(fresh);
        next.rows = next.rows.filter((r) => list.id(r) !== first);
        return next;
      };
      await load(true);
      api.page = page;
    }""")
    now, moved = p.evaluate(at)
    # The page scrolls by whole pixels, and rows can end at half a pixel.
    need("The row under the pointer stayed when one above it went", (now, abs(moved - top) < 1), (was, True))
    p.mouse.move(0, 0)
    p.evaluate("() => { scrollTo(0, 0); return load(true); }")


def check_slips(p):
    """What moves under a resting pointer either comes back, or cannot be clicked until the pointer moves."""
    size = p.viewport_size
    p.set_viewport_size({"width": 1500, "height": 900})
    p.evaluate("() => { scrollTo(0, 0); return load(true); }")
    change = """async (how) => {
      const page = api.page;
      api.page = async (fresh) => {
        const next = await page(fresh), codex = next.rows.find((r) => r.label === "Codex" && r.tree.length > 20);
        if (how.fail) throw new Error("not now");
        if (how.row) next.rows = next.rows.filter((r) => list.id(r) !== how.row);
        if (how.pid) codex.tree = codex.tree.filter((q) => q.pid !== how.pid);
        if (how.ends) {
          codex.tree.pop();
          codex.tree.splice(1, 0, { ...codex.tree[1], pid: 999990 }, { ...codex.tree[1], pid: 999991 });
        }
        return next;
      };
      await load(true);
      api.page = page;
    }"""

    def rest(button):
        """Leave the pointer on a button. Gives how to click there without moving it, and to say what would be stopped."""
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        p.mouse.move(x, y)

        def press():
            p.mouse.down()
            p.mouse.up()
            p.wait_for_timeout(150)
            said = p.text_content("#askWhat") if p.is_visible("#ask") else None
            if said:
                p.keyboard.press("Escape")
                p.wait_for_selector("#ask", state="hidden")
            return said
        return press, (x, y)

    for how in ({"fail": True}, {"row": "browser|msedge.exe"}):  # the row below it has a Stop button too
        row = p.locator(".owners > tbody > tr[data-hold='browser|msedge.exe'] [data-stop]")
        press, at = rest(row)
        p.evaluate(change, how)
        need("What a click meets after %s" % how, press() in (None, "Microsoft Edge"), True)
        p.mouse.move(at[0] + 3, at[1])
        need("Stop works again once the pointer has moved", press() is not None, True)
        p.mouse.move(0, 0)
        p.evaluate("() => load(true)")
    pick(p, "Codex")
    parts = p.locator("#details [data-pid]")
    pid = int(parts.nth(6).get_attribute("data-pid"))
    press, _ = rest(parts.nth(6))
    p.evaluate(change, {"pid": pid})
    need("What a click meets when the process under it has ended", press(), None)
    p.mouse.move(0, 0)
    p.evaluate("() => load(true)")
    p.evaluate("() => { const d = document.getElementById('details'); d.scrollTop = d.scrollHeight; }")
    last = parts.nth(parts.count() - 4)
    pid = last.get_attribute("data-pid")
    press, at = rest(last)
    p.evaluate("() => { const d = document.getElementById('details'); d.scrollTop = d.scrollHeight; }")
    box = p.locator("#details [data-pid='%s']" % pid).bounding_box()
    p.mouse.move(box["x"] + 20, box["y"] + 10)
    p.evaluate(change, {"ends": True})
    need("At the end of the details, the process stays under the pointer", abs(p.locator("#details [data-pid='%s']" % pid).bounding_box()["y"] - box["y"]) < 2, True)
    p.mouse.move(0, 0)
    close = p.locator("#details .close").bounding_box() if p.evaluate("() => { document.getElementById('details').scrollTop = 0; return true; }") else None
    p.mouse.dblclick(close["x"] + 16, close["y"] + 16)
    p.wait_for_timeout(100)
    need("A double click on the close button asks nothing", (p.is_visible("#details"), p.is_visible("#ask")), (False, False))
    p.locator(".owners [data-stop]").nth(2).hover()
    p.mouse.down(click_count=2)  # as the second half of a double click, whose first half brought the button there
    p.mouse.up(click_count=2)
    need("The second half of a double click on a Stop button asks nothing", p.is_visible("#ask"), False)
    p.evaluate("() => getSelection().selectAllChildren(document.getElementById('listNote'))")
    p.locator(".owners .pick").first.click()
    need("Selected text elsewhere does not keep a row shut", p.is_visible("#details"), True)
    p.keyboard.press("Escape")
    p.set_viewport_size(size)
    p.evaluate("() => { getSelection().removeAllRanges(); scrollTo(0, 0); return load(true); }")


def check_aim(p):
    """A click of the mouse stops only what the mouse moved onto, whatever brought another Stop button under it."""
    size = p.viewport_size
    p.set_viewport_size({"width": 1500, "height": 900})
    under = "([x, y]) => document.elementFromPoint(x, y)?.closest('[data-stop]')?.dataset.focus || ''"

    def fresh(tab):
        p.mouse.move(0, 0)
        p.click("#tab-" + tab)
        p.mouse.move(0, 0)
        p.evaluate("() => { document.activeElement.blur(); scrollTo(0, 0); return load(true); }")

    def rest(button):
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        at = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
        p.mouse.move(*at)
        return at, p.evaluate(under, at)

    def ignored(what, at, was):
        """Another Stop button lies there now. A click on it asks nothing and leaves the focus alone, until the mouse moves."""
        now = p.evaluate(under, at)
        need("Another Stop button came there after " + what, bool(now) and now != was, True)
        p.wait_for_timeout(50)
        p.mouse.down()
        p.mouse.up()
        p.wait_for_timeout(100)
        need("A click after " + what, (p.is_visible("#ask"), p.evaluate("document.activeElement.hasAttribute('data-stop')")), (False, False))
        need("The page says why nothing happened", "Move the mouse" in p.text_content("#hint"), True)
        p.mouse.move(at[0] + 1, at[1])
        p.mouse.down()
        p.mouse.up()
        p.wait_for_selector("#ask[open]")
        p.keyboard.press("Escape")
        p.wait_for_selector("#ask", state="hidden")

    fresh("processes")
    # A row whose place the next one takes, with a Stop button of its own.
    pair = p.evaluate("""() => {
      const rows = [...document.querySelectorAll(".owners > tbody > tr[data-hold]")], fits = (r) => r && r.querySelector("[data-stop]");
      return rows.findIndex((r, i) => fits(r) && fits(rows[i + 1]) && Math.abs(r.offsetHeight - rows[i + 1].offsetHeight) < 3);
    }""")
    at, was = rest(p.locator(".owners > tbody > tr[data-hold]").nth(pair).locator("[data-stop]"))
    p.evaluate("(id) => { document.activeElement.blur(); page.rows = page.rows.filter((r) => 'stop' + list.id(r) !== id); drawList(); }", was)
    ignored("a drawing without its row", at, was)
    fresh("overview")
    at, was = rest(p.locator("#lanes .lane").nth(1).locator("[data-stop]").nth(1))
    p.evaluate("(id) => { document.activeElement.blur(); page.rows = page.rows.filter((r) => 'stoplane' + list.id(r) !== id); sortLanes(); }", was)
    ignored("a drawing of the columns without its row", at, was)
    apart = """(part) => { const [a, b] = [...document.querySelectorAll(part + " [data-stop]")].slice(2, 4).map((n) => n.getBoundingClientRect().top); return b - a; }"""
    fresh("processes")
    at, was = rest(p.locator(".owners [data-stop]").nth(2))
    p.evaluate("(by) => { document.activeElement.blur(); scrollBy(0, by); }", p.evaluate(apart, ".owners"))
    p.wait_for_timeout(200)
    ignored("a scroll that nobody asked for", at, was)
    # The wheel moves the page and not the mouse.
    fresh("processes")
    at, was = rest(p.locator(".owners [data-stop]").nth(2))
    p.mouse.wheel(0, p.evaluate(apart, ".owners"))
    p.wait_for_timeout(400)
    ignored("a turn of the wheel", at, was)
    # The question closes, and a Stop button of the page lies where its own button was.
    fresh("processes")
    p.locator(".owners [data-stop]").first.click()
    p.wait_for_selector("#ask[open]")
    box = p.locator("#askCancel").bounding_box()
    at = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
    p.evaluate("""([x, y]) => { const b = document.querySelectorAll(".owners [data-stop]")[4]; b.id = "there"; b.style.cssText = "position: fixed; left: " + (x - 25) + "px; top: " + (y - 12) + "px"; }""", at)
    p.mouse.move(*at)
    p.mouse.down()
    p.mouse.up()
    p.wait_for_selector("#ask", state="hidden")
    p.evaluate("() => document.activeElement.blur()")
    ignored("the question closed", at, "")
    # Two drawings in one go, before the browser has noticed what the pointer rests on.
    fresh("processes")
    row = p.locator(".owners > tbody > tr").nth(20)
    row.scroll_into_view_if_needed()
    p.evaluate("scrollBy(0, 300)")
    box = row.bounding_box()
    p.mouse.move(box["x"] + 60, box["y"] + box["height"] / 2)
    got = p.evaluate("""() => {
      const held = underPointer().closest("[data-hold]").dataset.hold, out = [];
      for (let i = 0; i < 3; i++) {
        const first = document.querySelector(".owners tr[data-hold]").dataset.hold;
        page.rows = page.rows.filter((r) => list.id(r) !== first);
        steady(() => drawList(true));
        out.push(underPointer().closest("[data-hold]").dataset.hold === held);
      }
      return out;
    }""")
    need("The row under the pointer through three drawings at once", got, [True] * 3)
    fresh("processes")
    p.set_viewport_size(size)


def check_details(p):
    """The details with the mouse and with the keyboard alone, over the list in a small window, and after the row has ended."""
    title = "document.querySelector('#details h2')?.textContent"
    focus = "document.activeElement.id || document.activeElement.dataset.row"
    red = "(b) => getComputedStyle(b).color === getComputedStyle(document.querySelector('#details .main')).color"
    size = p.viewport_size
    p.set_viewport_size({"width": 1500, "height": 900})
    pick(p, "Speed up the search page")
    p.mouse.move(0, 0)
    stops = p.locator(".owners [data-stop]")
    need("Red in the list, only where the choice is", sum(b.evaluate(red) for b in stops.all()), 1)
    stops.nth(8).hover()
    need("Red under the pointer", stops.nth(8).evaluate(red), True)
    p.mouse.move(0, 0)
    first = p.evaluate(title)
    p.keyboard.press("ArrowDown")
    second = p.evaluate(title)
    need("The details follow the arrow keys", (second != first, second in p.evaluate("document.activeElement.textContent")), (True, True))
    p.keyboard.press("Enter")
    need("Enter goes into the details", p.evaluate(focus), "details")
    p.evaluate("() => load(true)")
    need("The focus after a refresh", p.evaluate(focus), "details")
    p.keyboard.press("Escape")
    need("Escape closes them and goes back to the row", (p.is_visible("#details"), second in p.evaluate("document.activeElement.textContent")), (False, True))
    p.keyboard.press("Enter")
    p.locator("#details .main").click()
    p.wait_for_selector("#ask[open]")
    p.keyboard.press("Escape")
    p.wait_for_selector("#ask", state="hidden")
    need("Escape in the question leaves the details open", p.is_visible("#details"), True)
    p.click("#details .close")
    for by, texts in (("active", ("Now", "ago")), ("started", ("AM", "PM"))):  # one click, and then the other direction
        for _ in range(2):
            p.click("[data-focus=sort-%s]" % by)
        cells = p.locator(".owners > tbody > tr > td:nth-child(%d)" % (5 if by == "active" else 4)).all_text_contents()
        need("Every kind of time in the column " + by, [any(t in c for c in cells) for t in texts], [True, True])
    p.click("[data-focus=sort-commit]")
    pick(p, "Fix the checkout flow")
    for width in (390, 800, 1199, 1200, 1360, 1400, 1600, 1700, 1859, 1860, 2560):
        p.set_viewport_size({"width": width, "height": 800})
        need("The details fit a window of %d, and nothing in them is cut off" % width, p.evaluate("""() => {
          const d = document.getElementById("details"), r = d.getBoundingClientRect(), list = document.getElementById("list").getBoundingClientRect();
          return [document.documentElement.scrollWidth <= innerWidth, d.scrollWidth <= d.clientWidth, r.right <= innerWidth && r.left >= 0, r.left >= list.right];
        }"""), [True, True, True, width >= 1200])
        if width >= 1200:
            need("No Stop button lies over a figure in a window of %d" % width, p.evaluate("() => { const l = document.getElementById('list'); return l.scrollWidth <= l.clientWidth; }"), True)
    p.set_viewport_size(size)
    p.evaluate("""async () => {
      const page = api.page;
      api.page = async (fresh) => {
        const next = await page(fresh);
        next.rows = next.rows.filter((r) => r.label !== "Fix the checkout flow");
        return next;
      };
      await load(true);
      api.page = page;
    }""")
    need("Details of a row that has ended", ("not running any more" in p.text_content("#details"), p.locator("#details [data-stop]").count()), (True, 0))
    p.click("#details .close")
    p.evaluate("() => load(true)")


def check_opening(p):
    """The button that opens a folder: where it is, what it sends, one window for a double click, and why nothing opened."""
    size = p.viewport_size
    p.set_viewport_size({"width": 1500, "height": 900})
    p.evaluate("""() => {
      window.realOpen = api.open;
      window.sent = [];
      api.open = async (what) => { sent.push({ ...what, newest: what.page === page.id }); await new Promise((done) => setTimeout(done, 60)); if (window.refusing) throw new Error(window.refusing); return {}; };
    }""")
    folder, told = p.locator("#details [data-focus^=folder]"), p.locator("#details .told")
    pick(p, "slack.exe")
    need("A row without a folder has no button for it", folder.count(), 0)
    pick(p, "Fix the checkout flow")
    need("The button and its name", (folder.count(), folder.get_attribute("aria-label")), (1, "Open folder of Fix the checkout flow in File Explorer"))

    def sent():
        p.wait_for_timeout(200)
        return p.evaluate("sent.splice(0)")
    wanted = p.evaluate("() => { const r = page.rows.find((r) => r.label === 'Fix the checkout flow'); return { what: 'folder', page: page.id, kind: r.kind, key: r.key, newest: true }; }")
    folder.dblclick()
    need("A double click opens one window, and names no path", sent(), [wanted])
    need("The page says where to look", "File Explorer shows it" in p.text_content("#hint"), True)
    p.wait_for_timeout(1100)
    folder.focus()
    for _ in range(12):  # a key that is held down
        p.keyboard.down("Enter")
        p.wait_for_timeout(110)
    p.keyboard.up("Enter")
    need("With the keyboard, and once for a key held down", (len(sent()), p.evaluate("document.activeElement.dataset.focus.startsWith('folder')")), (1, True))
    p.wait_for_timeout(1100)
    p.evaluate("() => { window.refusing = 'It is on another computer or on a network drive.'; }")
    p.keyboard.press("Enter")
    told.wait_for()
    need("Why nothing opened", (told.text_content(), len(sent()), told.get_attribute("role")), ("Not opened. It is on another computer or on a network drive.", 1, "alert"))
    p.evaluate("() => load(true)")
    need("The reason stays after a refresh, is not read out again, and the focus stays",
         (told.count(), told.get_attribute("role"), p.evaluate("document.activeElement.dataset.focus.startsWith('folder')")), (1, None, True))
    pick(p, "Write the release notes")
    need("The reason belongs to its row", told.count(), 0)

    # An answer that comes while a question is open waits, because closing gives the focus back to the button that opened it.
    p.evaluate("() => { sent.length = 0; api.open = (what) => new Promise((_, no) => { window.refuse = () => no(new Error('It is not there any more.')); }); }")
    folder.click()
    p.locator("#details [data-stop]").first.focus()
    at = p.evaluate("document.activeElement.dataset.focus")
    p.keyboard.press("Enter")
    p.wait_for_selector("#ask[open]")
    p.evaluate("() => refuse()")
    p.wait_for_timeout(100)
    need("The details hold still under a question", told.count(), 0)
    p.keyboard.press("Escape")
    told.wait_for()
    need("The reason follows, and the focus is back", (told.text_content(), p.evaluate("document.activeElement.dataset.focus")), ("Not opened. It is not there any more.", at))

    # The folder comes from a file that another program wrote. It must not look like another one than the button opens.
    odd = "C:\\work\\two  spaces\\\u202egnp.a\u0301\u0301\u0301"
    got = p.evaluate("""([label, folder]) => {
      const row = page.rows.find((r) => r.label === label), was = row.folder, box = document.createElement("div");
      row.folder = folder;
      box.append(drawFolder(row));
      document.getElementById("details").append(box);
      const got = [box.querySelector(".where").innerText, where(row), row.folder === folder];
      box.remove();
      row.folder = was;
      return got;
    }""", ["Write the release notes", odd])
    need("A folder with characters that mislead", got, [*2 * ["C:\\work\\two  spaces\\\ufffdgnp.a\u0301\u0301\ufffd"], True])

    # When a newer page cannot be drawn, the button names the page that the list shows.
    p.wait_for_timeout(1100)
    was = p.evaluate("""async () => {
      const real = { page: api.page, drawRow }, was = page.id;
      api.open = async (what) => { sent.push(what); return {}; };
      api.page = async (fresh) => ({ ...await real.page(fresh), id: "newer" });
      drawRow = () => { throw new TypeError("a row that cannot be drawn"); };
      await load(true);
      const said = [was, page.id];
      document.querySelector("#details [data-focus^=folder]").click();
      drawRow = real.drawRow; api.page = real.page;
      return [...said, sent[0].page];
    }""")
    need("The page that the button names", was, ["demo", "newer", "demo"])
    p.evaluate("() => load(true)")
    p.wait_for_timeout(1100)
    p.evaluate("() => { api.open = window.realOpen; }")
    folder.click()
    told.wait_for()
    need("The demo opens nothing and says so", "nothing opens here" in told.text_content(), True)
    p.click("#details .close")
    p.mouse.move(0, 0)
    p.set_viewport_size(size)


def check_programs(p):
    """What the programs of a row are: each once, with its name, where its file is, and what the file says, shown as plain text."""
    size = p.viewport_size
    p.set_viewport_size({"width": 1500, "height": 900})
    items = p.locator("#details .programs li")
    lines = """() => [...document.querySelectorAll("#details .programs li")].map((li) => ({ name: li.querySelector(".title").firstChild.textContent,
      says: li.querySelector(".says").textContent, path: li.querySelector(".path").textContent, button: li.querySelector("button")?.getAttribute("aria-label") || null, text: li.textContent }))"""
    usual = "Usually Windows Defender, the virus protection of Windows"
    p.click("#tab-processes")
    need("What a program of Windows usually is, in the list", p.evaluate("""() => [...document.querySelectorAll("#list .owners tr")].find((r) => r.textContent.includes("msmpeng.exe")).textContent""").count(usual), 1)
    pick(p, "msmpeng.exe")
    items.first.wait_for()
    need("The same in the details, for a file that cannot be read", [(o["name"], o["says"], o["path"][:32], o["button"]) for o in p.evaluate(lines)],
         [("msmpeng.exe", usual + ".", "Where its file is, is not known.", None)])
    pick(p, "Fix the checkout flow")
    items.nth(1).wait_for()
    got, of = p.evaluate(lines), p.evaluate("() => page.rows.find((r) => r.label === 'Fix the checkout flow').tree.map((t) => t.name)")
    need("Each program of a row once", sorted(o["name"] for o in got), sorted(set(of)))
    node = next(o for o in got if o["name"] == "node.exe")
    need("Name, what the file says, where it is, and how many", (node["says"], node["path"], "%d processes" % of.count("node.exe") in node["text"], node["button"]),
         ("Node.js JavaScript Runtime", "C:\\Program Files\\nodejs\\node.exe", True, "Show file of node.exe in File Explorer"))
    pick(p, "everything.exe")
    items.filter(has_text="everything.exe").first.wait_for()
    far = p.evaluate(lines)[0]
    need("A file on a network drive is neither read nor opened, and the page says why", (far["says"][:27], "It is on another computer or on a network drive." in far["text"], far["button"]),
         ("What it is, is not known. I", True, None))

    # Any program can say anything about itself.
    odd = places.plain('<img src=x onerror="window.ran = 1"><b>Windows Update</b>\r\nIt is safe \u202eexe.txt ' + "very " * 60, places.MAX_TEXT)
    p.evaluate("""(odd) => {
      window.realDescribe = api.describe; window.realOpen = api.open; window.sent = [];
      api.open = async (what) => { sent.push(what); return {}; };
      api.describe = async (at, r) => ({ programs: [{ name: "odd.exe", path: "C:\\\\Odd <i>folder</i>\\\\" + "long".repeat(50) + "\\\\odd.exe", text: odd, usual: null, why: null, pids: [r.tree[0].pid] }] });
    }""", odd)
    pick(p, "slack.exe")
    items.filter(has_text="odd.exe").first.wait_for()
    shown = p.evaluate(lines)[0]
    need("What a file says is text and nothing else, beside its real name", (shown["name"], shown["says"], p.locator("#details .programs :is(img, b, i)").count(), p.evaluate("window.ran === undefined")),
         ("odd.exe", odd, 0, True))
    need("It is short, on one line, and nothing turns its direction", (len(odd) <= 120, "\n" in odd, "\u202e" in odd), (True, False, False))
    need("The page says who says it", "This is what each file says about itself. Any program can say anything." in p.text_content("#details"), True)
    need("A long path does not make the details wider", p.evaluate("(() => { const d = document.querySelector('#details'); return d.scrollWidth <= d.clientWidth; })()"), True)
    button = items.first.locator("button")
    button.focus()
    p.keyboard.press("Enter")
    p.wait_for_timeout(100)
    need("Show file names the process and the page, and no path", p.evaluate("sent"),
         p.evaluate("[{ what: 'program', page: page.id, pid: page.rows.find((r) => r.label === 'slack.exe').tree[0].pid }]"))

    # The same answer for a newer page: the buttons that are drawn already name that one, because the server forgets old pages.
    p.evaluate("""async () => {
      const real = api.page;
      sent.length = 0;
      api.page = async (fresh) => ({ ...await real(fresh), id: "newer" });
      window.before = document.querySelector("#details .programs button");
      await load(true);
      api.page = real;
    }""")
    p.wait_for_timeout(1100)
    items.first.locator("button").click()
    p.wait_for_timeout(100)
    need("Show file after a new reading", p.evaluate("[sent.map((what) => what.page), page.id]"), [["newer"], "newer"])
    p.evaluate("() => load(true)")

    # Only one request at a time, and none for ever. An answer that comes late is for a row that is not open any more.
    p.evaluate("""() => {
      window.asked = [];
      const name = (r) => ({ programs: [{ name: r.label + " itself", path: null, text: null, usual: null, why: null, pids: [1] }] });
      api.describe = (at, r, until) => new Promise((done, no) => asked.push({ until, answer: () => done(name(r)) }) && until.addEventListener("abort", () => window.strict && no(new Error("It took too long."))));
    }""")
    pick(p, "obsidian.exe")
    pick(p, "spotify.exe")
    need("The request before is ended", p.evaluate("asked.map((one) => one.until.aborted)"), [True, False])
    p.evaluate("() => { asked[1].answer(); }")
    items.filter(has_text="spotify.exe itself").wait_for()
    p.evaluate("() => { asked[0].answer(); }")
    p.wait_for_timeout(100)
    need("A late answer for another row", p.locator("#details .programs .title").all_text_contents(), ["spotify.exe itself"])
    p.evaluate("() => { window.strict = true; window.realTimer = window.setTimeout; window.setTimeout = (work, ms) => realTimer(work, ms === LATE_MS ? 60 : ms); }")
    pick(p, "obsidian.exe")
    p.evaluate("() => { window.setTimeout = window.realTimer; }")
    p.locator("#details", has_text="This could not be read. It took too long.").wait_for()
    need("A request without an answer is given up", p.evaluate("asked[2].until.aborted"), True)
    p.evaluate("() => { api.describe = async () => { throw new Error('The reading is too old.'); }; }")
    pick(p, "spotify.exe")
    p.locator("#details", has_text="This could not be read. The reading is too old.").wait_for()

    # An answer that comes while a question is open waits, because closing gives the focus back to the button that opened it.
    p.evaluate("""() => { api.describe = async (at, r) => { await new Promise((done) => { window.answer = done; }); return window.realDescribe(at, r); }; }""")
    pick(p, "slack.exe")
    p.locator("#details [data-stop]").first.focus()
    at = p.evaluate("document.activeElement.dataset.focus")
    p.keyboard.press("Enter")
    p.wait_for_selector("#ask[open]")
    p.evaluate("() => { window.answer(); }")
    p.wait_for_timeout(100)
    need("The details hold still under a question", items.count(), 0)
    p.keyboard.press("Escape")
    items.first.wait_for()
    need("They follow when it closes, and the focus is back", p.evaluate("document.activeElement.dataset.focus"), at)
    p.evaluate("() => { api.describe = window.realDescribe; api.open = window.realOpen; }")
    p.click("#details .close")
    p.mouse.move(0, 0)
    p.set_viewport_size(size)


def check_files(p):
    """The files of the tool on the Settings page: their paths, copying them, and the button that opens their folder."""
    said, rows = p.locator("#settingsSaid"), p.locator("#files li")

    def says(text):
        said.filter(has_text=text).wait_for()

    p.click("#tab-settings")
    rows.first.wait_for()
    paths = p.locator("#files .path").all_text_contents()
    need("The folder, the database and the log", (rows.locator(".sub").all_text_contents(), [Path(path).name for path in paths], all(path.startswith(paths[0]) for path in paths)),
         (["Folder", "Database", "Log"], [".agent-resource-monitor", "monitor.db", "collector.log"], True))
    copy = rows.nth(1).locator("button")
    need("The button says what it copies", copy.get_attribute("aria-label"), "Copy the path of the database")
    p.evaluate("""() => { window.kept = []; window.may = true;
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (text) => { if (!window.may) throw new Error("not allowed"); kept.push(text); } } }); }""")
    copy.focus()
    p.keyboard.press("Enter")
    says("The path of the database is copied.")
    need("What was copied, and how it looks", (p.evaluate("kept"), said.get_attribute("class")), ([paths[1]], "good"))
    p.evaluate("() => { window.may = false; }")
    p.keyboard.press("Enter")
    says("did not let this page copy")
    need("If copying is not possible, the page says so and selects the path", (p.evaluate("getSelection().toString()"), said.get_attribute("class")), (paths[1], "bad"))
    p.evaluate("() => { delete navigator.clipboard; getSelection().removeAllRanges(); document.addEventListener('copy', () => { window.byKey = getSelection().toString(); }, { once: true }); }")
    p.evaluate("""() => Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined })""")
    rows.nth(2).locator("button").click()
    says("The path of the log is selected now")
    p.keyboard.press("Control+c")
    need("The same in a browser that has nothing for it, and then Ctrl+C copies it", p.evaluate("window.byKey"), paths[2])
    p.evaluate("""() => { delete navigator.clipboard; getSelection().removeAllRanges();
      window.realOpen = api.open; window.sent = []; api.open = async (what) => { sent.push(what); await new Promise((done) => setTimeout(done, 60)); return {}; }; }""")
    p.locator("#openData").dblclick()
    says("File Explorer shows it")
    p.wait_for_timeout(100)
    need("A double click opens the folder once, and names no path", p.evaluate("sent"), [{"what": "data"}])
    p.evaluate("() => { api.open = window.realOpen; }")
    p.wait_for_timeout(1100)
    p.click("#openData")
    says("nothing opens here")
    need("A refusal is not green", said.get_attribute("class"), "bad")


# What stays after a stop, for each kind of target. A session has three sentences, by what started it.
STAYS = {
    ("session", "claude-desktop"): "The conversation is kept. It stays in the list of the Claude app, and a new message there starts it again.",
    ("session", "cli"): "Claude Code normally keeps the conversation, but the Claude app did not start this session. Whatever started it may fail, or start it again.",
    ("session", None): "Nothing says what started this session, or whether its conversation can be continued.",
    ("leftover", None): "The program that started it has exited. If another one still needs it, that one may fail, or start it again.",
    ("codex", None): "Whatever still needs Codex may fail, or start it again.",
    ("browser", None): "You can start it again as usual.",
    ("scripted-browser", None): "The script that runs it may fail, or start it again.",
    ("claude-desktop", None): "You can start it again as usual.",
    ("program", None): "You can start it again as usual, and some programs start again by themselves.",
    ("process", None): "What it started in the same row is stopped with it. The rest of its row is left alone. Whatever started it may fail, or start it again.",
}
GOES_ON = " What was started from it and has its own row is not stopped with it. It may close by itself, or be left running."


def check_words(p):
    """What the question and the result say for each kind of target and each outcome, and one word for each figure of memory."""
    p.click("#tab-processes")
    p.evaluate("""() => {
      window.realStop = api.stop;
      // Asks about a target of this kind, answers in place of the server, and gives what stood in the question and in the result.
      window.tried = async (kind, started_by, others, answer) => {
        const row = page.rows.find((r) => r.kind === kind) || page.rows.find((r) => r.kind === "session" && r.tree.length > 1);
        ask({ ...row, kind, started_by, others, problems: [], risks: [], cautions: [] }, page.id);
        const at = (id) => document.getElementById(id), question = at("askAfter").textContent;
        api.stop = async () => answer;
        asking.at = -1e6;  // not the second half of a double click
        at("askGo").click();
        for (let i = 0; at("askCancel").textContent !== "Close"; i++) {
          if (i > 1000) throw new Error("no result");
          await new Promise((done) => setTimeout(done, 5));
        }
        const lines = [...document.querySelectorAll("#askResult p")], got = [question, lines.map((l) => l.textContent), lines[0].className, at("askAfter").hidden];
        const closed = new Promise((done) => at("ask").addEventListener("close", done, { once: true }));
        at("ask").close();
        await closed;
        return got;
      };
    }""")

    def tried(kind, started=None, others=(), **answer):
        return p.evaluate("([kind, started, others, answer]) => tried(kind, started, others, answer)", [kind, started, list(others), {"problems": [], "still_there": 0, **answer}])
    left = "The next reading shows what is left of it."
    late, unread = "node.exe has not exited yet", "This PC could not be read afterwards, so anything it started at the last moment was not checked."
    need("The page has the same kinds", p.evaluate("Object.keys(TARGET).sort()"), sorted({kind for kind, _ in STAYS}))
    for (kind, started), stays in STAYS.items():
        whole = tried(kind, started, outcome="stopped", ended=8, commit_mb=2048)
        first = "" if kind == "session" else "This cannot be undone. "
        need("Stopped: %s %s" % (kind, started), whole, [first + stays, ["Stopped. This ended 8 processes, which held 2.0 GB of committed memory.", stays], "good", True])
        need("With something that goes on: " + kind, tried(kind, started, ["Codex"], outcome="stopped", ended=1, commit_mb=2048),
             [first + stays + GOES_ON, ["Stopped. This ended 1 process, which held 2.0 GB of committed memory.", stays + GOES_ON], "good", True])
        need("It ended before: " + kind, tried(kind, started, outcome="stopped", ended=0, commit_mb=0)[1:3], [["It ended by itself just before it could be stopped.", stays], "good"])
        need("Refused: " + kind, tried(kind, started, outcome="refused", problems=["Its status changed just now."])[1:3], [["Nothing was stopped.", "Its status changed just now."], "bad"])
        need("Partly stopped: " + kind, tried(kind, started, outcome="partly stopped", ended=3, commit_mb=2048, problems=[late])[1:3],
             [["Only part of it was stopped. This ended 2 processes.", late, left], "bad"])
        need("Told to end, and still there: " + kind, tried(kind, started, outcome="partly stopped", ended=1, commit_mb=2048, problems=[late])[1:3],
             [["It was told to end, and has not ended yet.", late, left], "bad"])
        need("Windows refused it: " + kind, tried(kind, started, outcome="partly stopped", ended=0, commit_mb=0, problems=["node.exe: Access is denied."])[1:3],
             [["This stop ended nothing.", "node.exe: Access is denied.", left], "bad"])
    need("Nobody promises a list that could not be read", tried("program", still_there=None, outcome="partly stopped", ended=0, problems=[late])[1], ["It was told to end, and has not ended yet.", late, unread])
    need("A process with nothing below it", p.evaluate("afterText({ kind: 'process', tree: [{}], others: [] })"), "The rest of its row is left alone. Whatever started it may fail, or start it again.")
    need("What may still run", [tried("program", still_there=n, outcome="stopped", ended=1, commit_mb=2048)[1][2:] for n in (0, 2, None)],
         [[], ["2 processes started at the last moment and may still be running."], [unread]])
    p.evaluate("() => { api.stop = window.realStop; return load(true); }")

    # One word for each figure, wherever it stands.
    pick(p, "Fix the checkout flow")
    facts = "(id) => Object.fromEntries([...document.querySelectorAll(id + ' dt')].map((dt) => [dt.textContent, dt.nextElementSibling.textContent]))"
    details = p.evaluate(facts, "#details .facts")
    p.locator("#details .main").click()
    p.wait_for_selector("#ask[open]")
    asked = p.evaluate(facts, "#askFacts")
    p.click("#askCancel")
    row = p.locator(".owners .pick").filter(has_text="Fix the checkout flow").locator("xpath=ancestor::tr")
    heads = [text.strip(" ↓↑") for text in p.locator(".owners > thead th").all_text_contents()]
    need("The words of the list, the details and the question", ({"Committed", "Would free"} <= set(heads), {"Committed", "Would free", "Working sets"} <= set(details), {"Committed", "Would free"} <= set(asked)), (True, True, True))
    cells = row.locator("td, th").all_text_contents()
    need("The same figures under the same words", [(asked[word], cells[heads.index(word)]) for word in ("Committed", "Would free")], [(details[word], details[word]) for word in ("Committed", "Would free")])
    need("No figure is called RAM", [text for text in [*heads, *details, *details.values(), *asked, *asked.values()] if "RAM" in text], [])
    need("What each word means", [word in p.text_content("#details") for word in ("Committed is the memory that was promised", "Would free is about how much RAM a stop gives back", "Working sets count shared pages")], [True] * 3)
    p.click("#details .close")
    p.mouse.move(0, 0)


def check_lanes(p):
    """The columns of the start page: what they show, how they lead to a row, and that they hold still."""
    size = p.viewport_size
    p.set_viewport_size({"width": 1600, "height": 900})
    p.mouse.move(0, 0)
    p.click("#tab-overview")
    p.evaluate("() => { scrollTo(0, 0); return load(true); }")
    figures = """() => [...document.querySelectorAll("#lanes .lane")].map((l) => [l.querySelector("h3").firstChild.textContent, l.querySelectorAll("li").length, l.querySelectorAll("[data-stop]").length])"""
    for by in ("cpu", "commit"):
        p.click("#rank [data-rank=%s]" % by)
        got = p.evaluate(figures)
        need("The columns by " + by, [name for name, _, _ in got], ["Low risk", "Work can be lost", "Cannot be stopped"])
        need("Every column has rows, and all but the last have a Stop button on each", [n > 0 and stops == (0 if i == 2 else n) for i, (_, n, stops) in enumerate(got)], [True] * 3)
        need("The rows are in the column that the server decided", p.evaluate("""() => page.rows.every((r) => {
          const at = document.querySelector("#lanes li[data-hold='" + CSS.escape(list.id(r)) + "']"), lane = [...document.querySelectorAll("#lanes .lane")].indexOf(at && at.closest(".lane"));
          return !at || lane === (r.problems.length ? 2 : r.risks.length ? 1 : 0);
        })"""), True)
        need("Each unknown figure is named", "whose use is not known" in p.text_content("#lanesNote") or p.evaluate("page.rows.every((r) => r.cpu !== null)") or by == "commit", True)
    more = p.locator("[data-focus=moreone]")
    before = p.locator("#lanes .lane").first.locator("li").count()
    more.focus()
    p.keyboard.press("Enter")
    after = p.locator("#lanes .lane").first.locator("li").count()
    need("The rest of a column, opened with a key", (after > before, more.get_attribute("aria-expanded"), p.evaluate("document.activeElement.dataset.focus")), (True, "true", "moreone"))
    p.keyboard.press("Enter")
    need("Leftovers explain themselves", p.locator("#lanes .leftover").count(), 1)
    need("No tick boxes", p.locator("#lanes input").count(), 0)

    # A refresh changes sizes, adds a row and takes one away. What the pointer rests on stays.
    stop = p.locator("#lanes .lane").first.locator("[data-stop]").nth(2)
    stop.scroll_into_view_if_needed()
    box = stop.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    p.mouse.move(x, y)
    under = "([x, y]) => document.elementFromPoint(x, y).closest('[data-stop]')?.dataset.focus"
    was = p.evaluate(under, [x, y])
    change = """async (how) => {
      const real = api.page, rows = [...document.querySelectorAll("#lanes .lane:first-child li")].map((li) => li.dataset.hold);
      api.page = async (fresh) => {
        const next = await real(fresh), find = (id) => next.rows.find((r) => list.id(r) === id);
        if (how === "sizes") {
          find(rows[0]).commit = 1;
          find(rows[rows.length - 1]).commit = 90000;
          next.rows.push({ ...find(rows[1]), key: "new-one", commit: 80000 });
        }
        if (how === "gone") next.rows = next.rows.filter((r) => list.id(r) !== rows[2]);
        if (how === "moves") find(rows[2]).risks = [{ code: "working", text: "It is working." }];
        return next;
      };
      await load(true);
      api.page = real;
    }"""
    p.evaluate(change, "sizes")
    need("The Stop button under the pointer after a refresh", (bool(was), p.evaluate(under, [x, y])), (True, was))
    need("The new row waits", (p.locator("#lanes li[data-hold$='|new-one']").count(), p.is_visible("#lanesResort")), (0, True))
    p.click("#lanesResort")
    need("Sorted again, it is there", p.locator("#lanes li[data-hold$='|new-one']").count(), 1)
    for how in ("gone", "moves"):
        p.mouse.move(0, 0)
        p.evaluate("() => { document.activeElement.blur(); scrollTo(0, 0); return load(true); }")
        p.mouse.move(x, y + 1)
        stop = p.locator("#lanes .lane").first.locator("[data-stop]").nth(2)
        stop.scroll_into_view_if_needed()
        box = stop.bounding_box()
        p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        p.evaluate(change, how)
        p.mouse.down()
        p.mouse.up()
        p.wait_for_timeout(150)
        need("What a click meets when the row under it is %s" % how, p.is_visible("#ask"), False)

    p.mouse.move(0, 0)
    p.evaluate("() => { document.activeElement.blur(); scrollTo(0, 0); return load(true); }")
    # Something above goes, and brings a Stop button under a pointer that rests on no row.
    head = p.locator("#lanes .lane header").first.bounding_box()
    button = p.locator("#lanes .lane").first.locator("[data-stop]").first.bounding_box()
    spot = (button["x"] + button["width"] / 2, head["y"] + 4)
    p.mouse.move(*spot)
    p.evaluate("""(far) => { document.getElementById("lanes").style.marginTop = -far + "px"; }""", button["y"] + button["height"] / 2 - spot[1])
    need("A Stop button came under the pointer", bool(p.evaluate(under, list(spot))), True)
    p.mouse.down()
    p.mouse.up()
    p.wait_for_timeout(100)
    need("It does nothing until the pointer moves", p.is_visible("#ask"), False)
    p.mouse.move(spot[0] + 2, spot[1])
    p.mouse.down()
    p.mouse.up()
    p.wait_for_selector("#ask[open]")
    p.keyboard.press("Escape")
    p.wait_for_selector("#ask", state="hidden")
    p.evaluate("() => { document.getElementById('lanes').style.marginTop = ''; }")

    # A message appears above, at the top of the page, where the browser itself does not make up for it.
    p.set_viewport_size({"width": 1600, "height": 1100})
    p.mouse.move(0, 0)
    p.evaluate("() => { document.activeElement.blur(); scrollTo(0, 0); return load(true); }")
    box = p.locator("#lanes .lane").first.locator("[data-stop]").first.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    p.mouse.move(x, y)
    was = p.evaluate(under, [x, y])
    p.evaluate("(said) => notice(said)", "Something happened. " * 30)
    need("The Stop button under the pointer when a message appears above it", (bool(was), p.evaluate(under, [x, y])), (True, was))
    p.evaluate("() => notice('')")

    p.mouse.move(0, 0)
    title = p.locator("#lanes .pick").first
    name = title.text_content()
    title.focus()
    p.keyboard.press("Enter")
    need("A name leads to its details", (p.is_visible("#processes"), p.evaluate("document.querySelector('#details h2').textContent").endswith(name)), (True, True))
    p.keyboard.press("Escape")
    if p.is_visible("#slowRecord"):
        p.click("#slowRecord")
        need("The message leads to the recording and starts nothing", (p.evaluate("document.activeElement.id"), p.is_visible("#recordCancel")), ("recordStart", False))
    for unknown in (True, False):
        p.evaluate("""(unknown) => { window.realPage = window.realPage || api.page; const real = window.realPage;
          api.page = !unknown ? real : async (fresh) => { const next = await real(fresh); next.cpu = null; next.rows.forEach((r) => { r.cpu = null; }); return next; };
          document.querySelector("#rank [data-rank=" + (unknown ? "cpu" : "commit") + "]").click();
          return load(true); }""", unknown)
        need("The columns while processor use is not known", p.locator("#lanes .empty", has_text="Not known.").count(), 3 if unknown else 0)
    p.click("#tab-processes")
    p.set_viewport_size(size)
    p.evaluate("() => { scrollTo(0, 0); return load(true); }")


def set_number(p, key, value):
    was = p.locator("#tabs [aria-selected=true]").get_attribute("id")
    p.click("#tab-settings")
    p.fill("#set-" + key, str(value))
    p.locator("form.setting").filter(has=p.locator("#set-" + key)).locator("button[type=submit]").click()
    p.wait_for_function("document.getElementById('settingsSaid').textContent.includes('saved')")
    p.click("#" + was)


# The names of the figures that do not stand below or beside their name, or that are cut off.
ASTRAY = """() => {
  const edge = document.getElementById("combinedPart").getBoundingClientRect().right + 1;
  return [...document.querySelectorAll("#combinedFacts dt")].filter((dt) => {
    const a = dt.getBoundingClientRect(), b = dt.nextElementSibling.getBoundingClientRect();
    const below = Math.abs(a.left - b.left) < 2 && b.top >= a.bottom - 1, beside = b.left >= a.right - 1 && b.top < a.bottom && a.top < b.bottom;
    return !(below || beside) || Math.max(a.right, b.right) > edge;
  }).map((dt) => dt.textContent);
}"""


def check_combined(p):
    """ChatGPT and Codex together: it leads to a row of the list, keeps the focus, and stops nothing."""
    p.click("#tab-overview")
    need("The summary is closed at first, and says how much it is", (p.is_visible("#combinedFacts"), "GB" in p.text_content("#combinedSum")), (False, True))
    p.click("#combinedMore > summary")
    before = p.viewport_size
    for width in (390, 640, 800, 1000, 1180):
        p.set_viewport_size({"width": width, "height": 800})
        need("Figures of the summary away from their names at %d" % width, p.evaluate(ASTRAY), [])
    p.set_viewport_size(before)
    for broken in ("null", "{ procs: 1 }"):  # the list has to follow the newest page all the same
        got = p.evaluate("""() => {
          const whole = page.combined, label = page.rows[0].label;
          page.combined = %s; page.rows[0].label = "Changed meanwhile";
          redraw();
          const out = [document.getElementById("combinedNote").textContent.startsWith("This could not"), document.getElementById("list").textContent.includes("Changed meanwhile")];
          page.combined = whole; page.rows[0].label = label;
          redraw();
          return [...out, document.querySelectorAll("#combinedFacts dt").length];
        }""" % broken)
        need("A broken summary leaves the list alone", got, [True, True, 6])
    need("Buttons to stop something in the summary", p.locator("#combinedPart [data-stop], #combinedPart [data-pid]").count(), 0)
    arrow = p.locator("[data-focus='originclaude']")
    arrow.focus()
    p.keyboard.press("Enter")
    need("The part that was opened with a key", (arrow.get_attribute("aria-expanded"), p.locator("#origin-claude tbody tr").count()), ("true", 1))
    p.evaluate("() => load(true)")
    p.wait_for_function("!document.getElementById('fresh').textContent.startsWith('Reading')")
    need("The focus after a refresh", p.evaluate("document.activeElement.dataset.focus"), "originclaude")
    need("Only a part of the row counts", "The row also holds 1 other process" in p.text_content("#origin-claude"), True)
    p.locator("#origin-claude button").click()
    need("Where the row leads", p.evaluate("document.activeElement.closest('tr').textContent.includes('Ask Codex for a second opinion')"), True)
    need("The page it leads to", p.is_visible("#processes"), True)
    p.keyboard.press("Escape")
    need("The details after Escape", p.is_visible("#details"), False)
    p.click("#tab-overview")
    arrow.click()
    p.locator("[data-focus='originunknown']").click()
    need("Jobs before the setting is on", ("A setting turns that on" in p.text_content("#origin-unknown"), "Write the release notes" in p.text_content("#origin-unknown")), (True, False))
    set_number(p, "codex_jobs", 1)
    p.wait_for_selector("#origin-unknown table >> text=Write the release notes")
    need("A session that has ended, and one that nobody knows", ("Resize the product photos" in p.text_content("#origin-unknown"),
         "does not know" in p.text_content("#origin-unknown")), (True, True))
    set_number(p, "codex_jobs", 0)
    p.wait_for_function("!document.getElementById('origin-unknown').textContent.includes('Write the release notes')")
    p.locator("[data-focus='originunknown']").click()
    p.click("#repeatedName")
    first = p.locator("#repeated tbody tr").first.text_content()
    need("The tool with the most copies", ("@playwright/mcp" in first, "for a browser it drives" in first), (True, True))
    p.click("#repeatedName")
    p.click("#tab-processes")


def check_frame(p):
    """The pages with the keyboard alone, the narrow navigation, and every page in windows of many widths."""
    p.click("#tab-about")
    links = [(a.get_attribute("href"), a.get_attribute("rel")) for a in p.locator("#aboutLinks a").all()]
    need("The links of About", (len(links), all(h.startswith(build.REPOSITORY) and r == "noopener noreferrer" for h, r in links)), (5, True))
    need("The version", build.__version__ in p.text_content("#aboutFacts"), True)
    seen = []
    p.keyboard.press("Home")
    for _ in range(6):
        seen.append(p.evaluate("document.activeElement.id.slice(4)"))
        need("One page is open", p.locator("main > [role=tabpanel]:visible").count(), 1)
        p.keyboard.press("ArrowDown")
    need("The pages, one after the other", seen, ["overview", "processes", "history", "activity", "settings", "about"])
    before = p.viewport_size
    for width in (390, 800, 901, 1200, 1600, 2560):
        p.set_viewport_size({"width": width, "height": 800})
        for tab in seen:
            p.click("#tab-" + tab)
            need("The page %s fits a window of %d" % (tab, width), p.evaluate("document.documentElement.scrollWidth <= innerWidth"), True)
    p.set_viewport_size(before)
    wide = p.locator("main").bounding_box()["width"]
    p.click("#fold")
    need("More room beside the icons", (p.locator("main").bounding_box()["width"] - wide, p.locator("#tab-history").get_attribute("title")), (151, "History"))
    p.click("#fold")


def check_touch(browser, address):
    """A finger rests nowhere. A tap on a Stop button asks, everywhere on the page."""
    watch = Watch(browser, address, has_touch=True)
    p = watch.page
    p.goto(address)
    p.wait_for_selector("#lanes [data-stop]")

    def tap(where):
        p.locator(where).first.tap()
        p.wait_for_selector("#ask[open]")
        p.locator("#askCancel").tap()
        p.wait_for_selector("#ask", state="hidden")
    tap("#lanes [data-stop]")
    p.locator("#tab-processes").tap()
    tap(".owners [data-stop]")
    p.locator(".owners .pick").first.tap()
    tap("#details .main")
    tap("#details [data-pid]")
    need("What went wrong with a finger", watch.bad, [])
    p.close()


def check_theme(browser, address):
    """A chosen theme wins over that of Windows, and "As Windows" gives it back."""
    for windows, other in (("light", "dark"), ("dark", "light")):
        watch = Watch(browser, address, color_scheme=windows)
        p = watch.page
        p.goto(address)
        p.wait_for_selector("#theme")
        paper = "getComputedStyle(document.body).backgroundColor"
        first = p.evaluate(paper)
        p.select_option("#theme", other)
        need("Another theme than that of Windows changes the page", p.evaluate(paper) != first, True)
        for same in (windows, "windows"):
            p.select_option("#theme", same)
            need("The page with the theme " + same, p.evaluate(paper), first)
        need("What went wrong with the themes", watch.bad, [])
        p.close()


def check_recording(browser, address):
    """The short recording: start it with a key, cancel it, and read a finished one. On a page of its own, whose clock can jump."""
    watch = Watch(browser, address)
    p = watch.page
    p.clock.install()
    p.goto(address)
    p.wait_for_selector("#recordPart:visible")
    p.locator("#recordStart").focus()
    p.keyboard.press("Enter")
    p.wait_for_function("document.getElementById('recordSaid').textContent.startsWith('Recording, ')")
    p.click("#recordCancel")
    p.wait_for_function("document.getElementById('recordSaid').textContent.startsWith('Cancelled')")
    need("After a cancel", (p.locator("#recorded").is_visible(), p.evaluate("document.activeElement.id")), (False, "recordStart"))
    p.click("#recordStart")
    p.wait_for_function("document.getElementById('recordSaid').textContent.startsWith('Recording, ')")
    p.clock.fast_forward(40_000)
    p.wait_for_selector("#recorded table")
    text = p.text_content("#recorded")
    need("It names no cause, shows a gap, and has its charts", ("not what caused it" in text, "Not known" in p.text_content("#recorded .scroll"), p.locator("#recorded .small-chart").count()), (True, True, 4))
    need("Nothing to stop in it", p.locator("#recorded [data-stop], #recorded [data-pid]").count(), 0)
    need("What went wrong in a recording", watch.bad, [])


def check_listed(p):
    """When a newer page cannot be drawn, the old list stays. Its Stop buttons have to name the page that they show."""
    got = p.evaluate("""async () => {
      const real = { page: api.page, ask: api.ask, cancel: api.cancel, drawRow, drawDetails, laneRow }, out = [];
      const row = page.rows.find((r) => r.label === "Speed up the search page"), key = list.id(row);
      const button = (part) => [...document.querySelectorAll("#list [data-stop], #details [data-stop]")].find((b) =>
        part ? b.dataset.focus.startsWith("stop" + key + "|") : b.dataset.focus === "stop" + key);
      const closed = () => new Promise((done) => {
        document.getElementById("ask").addEventListener("close", done, { once: true });
        document.getElementById("ask").close();
      });
      let asked = null;
      api.ask = async (id, pid) => { asked = id; return { ...await real.ask(id, pid), page: "question of " + id }; };
      api.cancel = async () => {};
      const look = async () => {
        const said = [page.id];
        button(false).click();
        said.push(asking.page);
        await closed();
        document.querySelector("#details .main").click();
        said.push(asking.page);
        await closed();
        const place = document.querySelector("#lanes li[data-hold='" + CSS.escape(key) + "']");
        place.querySelector("[data-stop]").click();
        said.push(asking.page, place.querySelector(".pick").textContent);  // the reading that it names, and the one that it shows
        await closed();
        button(true).click();
        for (let i = 0; !asking; i++) {
          if (i > 1000) throw new Error("no question about the process");
          await new Promise((done) => setTimeout(done, 5));
        }
        said.push(asked, asking.page);
        await closed();
        out.push(said);
      };
      const read = async (id) => {
        api.page = async (fresh) => {
          const next = { ...await real.page(fresh), id };
          next.rows = next.rows.map((r) => (list.id(r) === key ? { ...r, label: id } : r));
          return next;
        };
        await load(false);
      };
      await read("first");
      select(row);
      await look();
      for (const part of ["row", "details", "column"]) {
        if (part === "row") drawRow = () => { throw new TypeError("a row that cannot be drawn"); };
        else if (part === "details") drawDetails = () => { throw new TypeError("details that cannot be drawn"); };
        else laneRow = () => { throw new TypeError("a column that cannot be drawn"); };
        await read("second");
        out.push(document.getElementById("notice").textContent.startsWith("This page could not be updated"));
        await look();
        drawRow = real.drawRow;
        drawDetails = real.drawDetails;
        laneRow = real.laneRow;
      }
      await read("third");
      await look();
      unselect();
      api.page = real.page; api.ask = real.ask; api.cancel = real.cancel;
      await load(false);
      return out;
    }""")
    need("The newest page, and the page that each Stop button names", got,
         [["first", "first", "first", "first", "first", "first", "question of first"], *3 * [True, ["second", "first", "first", "first", "first", "first", "question of first"]],
          ["third", "third", "third", "third", "third", "third", "question of third"]])


def check_escape(p):
    """Escape does not close the question during a stop, and the result appears even if something else closes it."""
    p.evaluate("""() => {
      window.stopNow = api.stop;
      api.stop = () => new Promise((done) => { window.answer = done; });
    }""")
    p.fill("#search", "three print")
    p.locator(".owners [data-stop]").first.click()
    p.wait_for_selector("#ask[open]")
    p.wait_for_timeout(720)
    p.click("#askGo")
    for _ in range(4):
        p.keyboard.press("Escape")
    need("The question during a stop, after Escape", p.is_visible("#ask"), True)
    p.evaluate("""() => {  // the answer comes before the browser has told the page that the question is closed
      document.getElementById("ask").close();
      window.answer({ outcome: "partly stopped", problems: ["node.exe has not exited yet"], still_there: 2 });
    }""")
    p.wait_for_function("() => document.getElementById('notice').textContent.includes('node.exe has not exited yet')")
    need("The result names what it was about", "Compare three print layouts" in p.text_content("#notice"), True)
    p.evaluate("() => { api.stop = window.stopNow; }")
    p.click("#refresh")
    p.wait_for_function("() => document.getElementById('notice').hidden")
    p.click("#clear")


def check_demo(browser, address):
    watch = Watch(browser, address)
    p = watch.page
    p.goto(address)
    p.click("#tab-processes")
    p.wait_for_selector(".owners")

    def state():
        held = int(re.search(r"protects (\d+) of", p.text_content("#wordsNow")).group(1))
        shown = p.text_content("#shown")
        gb = float(re.match(r"[\d.]+", p.text_content("#headline")).group(0))
        return gb, int(re.search(r"(?:of|all) (\d+)", shown).group(1)), held

    def stop(button, risky):
        button.click()
        p.wait_for_selector("#ask[open]")
        need("The box for work that can be lost", p.is_visible("#askSure"), risky)
        need("The button before the box is ticked", p.is_disabled("#askGo"), risky)
        if risky:
            p.check("#askSure")
        p.wait_for_timeout(720)  # the page takes a faster second click for a double click
        p.click("#askGo")
        p.wait_for_selector("#askResult .good")
        p.click("#askCancel")
        p.wait_for_selector("#ask", state="hidden")
        p.wait_for_timeout(200)  # the page reads again once the question is closed
        p.wait_for_function("!document.getElementById('fresh').textContent.startsWith('Reading')")

    gb, rows, held = state()
    p.fill("#search", "playwright")
    need("Rows say which of their processes was found", "playwright" in p.input_value("#search") and p.locator(".owners mark").count() > 1, True)
    p.locator(".owners .pick").first.click()
    need("Only what was found, and how to see the rest", (p.locator("#details mark").count() > 0, p.locator("#details button", has_text="Show all").count()), (True, 1))
    p.locator("#details button", has_text="Show all").click()
    need("All of it", (p.locator("#details button", has_text="Show all").count(), p.locator("#details .procs mark").count() > 0), (0, True))
    p.keyboard.press("Escape")
    p.fill("#search", "dark mode")
    need("Rows that match a title", p.locator(".owners > tbody > tr:not(.inside)").count(), 1)
    stop(p.locator(".owners [data-stop]").first, risky=False)
    p.click("#clear")
    after = state()
    need("Rows after stopping one", after[1], rows - 1)
    need("Less memory after stopping one", after[0] < gb, True)

    p.fill("#search", "checkout")
    pick(p, "Fix the checkout flow")
    browsers = p.locator(".procs tbody tr").filter(has_text="chrome-headless-shell.exe")
    many = browsers.count()
    script = p.locator(".procs tbody tr").nth(1)  # the first one below the session itself
    need("What the session runs", script.locator("td").first.text_content().startswith("node.exe"), True)
    stop(script.locator("[data-pid]"), risky=True)
    need("Browsers before and after stopping the script that started them", (many > 5, browsers.count()), (True, 0))
    p.click("#clear")
    p.click("#details .close")
    need("Rows after stopping a part", state()[1], rows - 1)

    check_lanes(p)
    check_aim(p)
    check_combined(p)
    check_details(p)
    check_opening(p)
    check_programs(p)
    check_files(p)
    check_words(p)
    p.click("#tab-processes")
    check_slips(p)
    check_pointer(p)
    check_listed(p)
    check_escape(p)

    p.click("#tab-settings")
    p.fill("#word", "storefront")
    p.click("#addWord button")
    p.wait_for_function("(was) => Number((document.getElementById('wordsNow').textContent.match(/protects (\\d+)/) || [])[1]) > was", arg=held)
    p.fill("#set-idle_hours", "40")
    p.locator("form.setting").filter(has=p.locator("#set-idle_hours")).locator("button[type=submit]").click()
    p.wait_for_function("document.getElementById('state').options[1].textContent.includes('40 h')")
    row = p.locator("form.setting").filter(has=p.locator("#set-idle_hours"))
    row.locator("button", has_text="Reset").click()
    p.wait_for_function("() => document.getElementById('state').options[1].textContent.includes('24 h')")
    need("A setting at its default has nothing to reset", (row.locator("button", has_text="Reset").count(), p.evaluate("document.activeElement.id")), (0, "set-idle_hours"))
    need("What must not be reset", p.locator(".setting:not(form) button").count(), 0)
    check_frame(p)

    p.click("#tab-history")
    for i in range(3):
        p.locator("#periods button").nth(i).click()
        p.wait_for_function("document.querySelectorAll('#commitChart svg').length === 1 && !document.querySelector('.waiting')")
    need("Rows of the table of sessions", p.locator("#largest tbody tr").count(), 10)
    need("The chart of ChatGPT and Codex", (p.locator("#codexChart svg").count(), "It is recorded since" in p.text_content("#codexNote"), "Not recorded yet" in p.text_content("#codexChart")), (1, True, True))
    need("The tools of Codex say what they cover", ("The averages cover" in p.text_content("#pastToolsNote"), "@playwright/mcp" in p.text_content("#pastTools")), (True, True))
    cause = p.locator("#pastCauses tbody tr").first
    part = int(cause.locator("td").last.text_content())
    cause.locator("button").click()
    need("Slowdowns opened by a click on their cause", (part > 1, p.locator("#pastSlow [aria-expanded=true]").count()), (True, part))
    p.locator("#pastCauses tbody tr").first.locator("button").click()
    need("Slowdowns still open after a second click", p.locator("#pastSlow [aria-expanded=true]").count(), 0)
    p.click("#tab-activity")
    need("The activity is there", p.locator("#activity tbody tr").count() > 5, True)
    p.reload()
    p.wait_for_selector(".owners", state="attached")
    need("A reload brings everything back", state(), (gb, rows, held))
    need("What went wrong in the demo", watch.bad, [])
    check_recording(browser, address)
    check_theme(browser, address)
    check_touch(browser, address)


def check_site(browser, address):
    """Every link and picture of the website works, from the folder in which GitHub Pages serves it."""
    for width, scheme in ((WIDTH, "light"), (375, "dark")):
        watch = Watch(browser, address, color_scheme=scheme)
        p = watch.page
        p.set_viewport_size({"width": width, "height": 800})
        p.goto(address)
        for picture in p.locator("img").all():
            picture.scroll_into_view_if_needed()
            p.wait_for_function("(i) => i.complete && i.naturalWidth > 0", arg=picture.element_handle())
        need("The page fits a screen of %d" % width, p.evaluate("document.documentElement.scrollWidth <= innerWidth"), True)
        links = [a.get_attribute("href") for a in p.locator("a").all()]
        for what in ("demo/", build.REPOSITORY):
            need("Buttons that lead to " + what, sum(link == what for link in links) >= 2, True)
        need("A version stands in the page", (build.__version__ in p.content(), "{version}" in p.content()), (True, False))
        for link in sorted(set(links)):
            if link.startswith("#"):
                need("The place that %s leads to" % link, p.locator(link).count(), 1)
            elif not urllib.parse.urlsplit(link).scheme:
                need("The answer for " + link, p.request.get(urllib.parse.urljoin(address, link)).status, 200)
        need("What went wrong on the website", watch.bad, [])
        p.click("a[href='demo/']")
        p.wait_for_selector("#tabs")
        need("The way back from the demo", p.locator(".demo a").first.get_attribute("href"), build.SITE)
        need("What went wrong on the way to the demo", watch.bad, [])


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextlib.contextmanager
def served():
    """The website as it is published, in a folder below the root. Gives its address."""
    with tempfile.TemporaryDirectory() as folder:
        name = urllib.parse.urlsplit(build.SITE).path.strip("/")
        build.site(Path(folder) / name)
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=folder)) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                yield "http://127.0.0.1:%d/%s/" % (server.server_address[1], name)
            finally:
                server.shutdown()


def main():
    from playwright.sync_api import sync_playwright
    import several  # here, because it takes some functions from this file
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="check the demo and the website, and take no pictures")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            if not args.check:
                take(browser)
                return print("Took %d pictures in docs/images." % (2 * len(NAMES)))
            with served() as address:
                check_demo(browser, build.PAGE.as_uri())
                check_demo(browser, address + "demo/")
                check_site(browser, address)
            for check in several.CHECKS.values():
                check(browser, build.PAGE.as_uri())
            return print("The demo and the website work.")
        finally:
            browser.close()


if __name__ == "__main__":
    main()

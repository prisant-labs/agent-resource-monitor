"""Browser checks of stopping several rows at once. pictures.py --check runs them with its own.

    python demo/several.py [name ...]    only these checks, or some of them by name: ticks, question, rest, outcomes, listed, series

Nothing real can be stopped. Most of it happens in the built demo. `series` uses the real server on the sample PC, where
`only` holds invented numbers, and where ending a process only takes it out of the sample.
"""

import sys
import threading
import time
from unittest import mock

import build
from agent_resource_monitor import screen, stop
from pictures import Watch, need

READY = "() => !document.getElementById('severalGo').disabled"
CLOSE = "() => document.getElementById('severalCancel').textContent === 'Close' && !document.getElementById('severalCancel').disabled"
TICKED = "() => [...document.querySelectorAll('#list [data-tick]:checked')].map((b) => b.dataset.tick).filter((t) => t !== 'all')"
PLAIN = ["Add dark mode to the reader", "Clean up old test data", "Clean up old test data", "Compare three print layouts", "Sketch the garden sensor", "Untitled session"]


def fresh(browser, address, **more):
    watch = Watch(browser, address, **more)
    watch.page.goto(address)
    watch.page.click("#tab-processes")
    watch.page.wait_for_selector(".owners")
    return watch, watch.page


def box(p, title, at=0):
    return p.locator(".owners tbody tr").filter(has_text=title).locator("[data-tick]").nth(at)


def done(what, watch):
    need("What went wrong in the check of " + what, watch.bad, [])
    watch.page.close()


def ask(p, *more):
    """Tick what the box above ticks, and these. Then ask, and wait for the server to know the question."""
    p.click("[data-tick=all]")
    for title in more:
        box(p, title).click()
    p.click("#tickStop")
    p.wait_for_function(READY)


def confirm(p):
    p.wait_for_timeout(720)  # a faster click belongs to the one that opened the question
    p.click("#severalGo")


# ---------- the boxes and the bar ----------

def check_ticks(browser, address):
    watch, p = fresh(browser, address)
    labels = "() => [...ticks.values()].map((t) => t.name).sort()"
    boxes, can = p.evaluate("""() => [[...document.querySelectorAll("#list tbody [data-tick]")].map((b) => b.dataset.tick).sort(), page.rows.filter(list.canTick).map(list.id).sort()]""")
    need("The rows with a box", (boxes == can, len(boxes) > 15), (True, True))
    need("The bar without a tick", p.is_visible("#tickLine"), False)
    tops = "() => [...document.querySelectorAll('#list [data-hold]')].map((r) => r.getBoundingClientRect().top)"
    p.hover("[data-tick=all]")
    was = p.evaluate(tops)
    p.click("[data-tick=all]")
    need("The bar moves no row when it comes", p.evaluate(tops), was)
    need("What the box above ticks", p.evaluate(labels), PLAIN)
    need("A tick does not open the details", p.is_visible("#details"), False)
    sums = """() => { const some = page.rows.filter((r) => ticks.has(list.id(r)));
      return [some.length + " ticked", "~" + gb(some.reduce((n, r) => n + r.free, 0)), gb(some.reduce((n, r) => n + r.commit, 0)), "Stop " + some.length + "…"]; }"""
    shown = lambda: [p.text_content(s) for s in ("#tickCount", "#tickFree", "#tickCommit", "#tickStop")]  # noqa: E731
    need("The figures of the bar", shown(), p.evaluate(sums))
    above = "() => { const b = document.querySelector('[data-tick=all]'); return [b.checked, b.indeterminate, b.disabled]; }"
    need("The box above, all ticked", p.evaluate(above), [True, False, False])
    box(p, "Sketch the garden sensor").click()
    need("The box above, some ticked", p.evaluate(above), [False, True, False])
    box(p, "Speed up the search page").click()  # it has a warning
    need("A row with a warning is ticked by itself", "Speed up the search page" in p.evaluate(labels), True)
    p.click("[data-tick=all]")
    p.click("[data-tick=all]")
    need("The box above leaves the tick of a row with a warning alone", p.evaluate(labels), ["Speed up the search page"])
    p.click("[data-tick=all]")
    p.fill("#search", "storefront")
    need("Ticked rows that a search hides", (p.text_content("#tickHiddenText"), p.text_content("#tickCount")), ("4 of them are not in the list now.", "7 ticked"))
    p.click("#tickShow")
    need("They are shown again", (p.is_visible("#tickHidden"), p.input_value("#search"), len(p.evaluate(TICKED))), (False, "", 7))
    p.evaluate("() => { const s = document.getElementById('search'); s.value = 'explorer.exe'; s.dispatchEvent(new Event('input')); }")
    need("The box above, when no row can be ticked with it", p.evaluate(above), [False, False, True])
    p.click("#clear")

    p.select_option("#group", "folder")
    p.click("#tickClear")
    need("No tick is left", (p.evaluate("() => ticks.size"), p.is_visible("#tickLine")), (0, False))
    group = p.locator(".group button").filter(has_text="C:\\work\\storefront\\api")
    group.click()
    p.click("[data-tick=all]")
    need("Rows in a closed group are not ticked", p.evaluate(labels), [x for x in PLAIN if x != "Clean up old test data"])
    group.click()
    p.click("[data-tick=all]")
    need("Now all of them", p.evaluate(labels), PLAIN)
    group.click()
    need("A closed group hides ticked rows", p.text_content("#tickHiddenText"), "2 of them are not in the list now.")
    p.click("#tickShow")
    need("The group is open again", (group.get_attribute("aria-expanded"), p.is_visible("#tickHidden")), ("true", False))
    p.select_option("#group", "none")
    for tab in ("#tab-history", "#tab-processes"):
        p.click(tab)
    need("The ticks after another page of the tool", len(p.evaluate(TICKED)), 6)

    # What takes a tick away.
    p.evaluate("""async () => {
      const real = api.page;
      api.page = async (fresh) => {
        const next = await real(fresh);
        next.rows.find((r) => r.label === "Sketch the garden sensor").status_at_ms += 5;
        return next;
      };
      await load(true);
      api.page = real;
    }""")
    need("One that has worked since", (p.text_content("#tickLostText"), "Sketch the garden sensor" in p.evaluate(labels)), ("Sketch the garden sensor is not ticked any more. It has worked since.", False))
    p.evaluate("async () => { await api.neverStop(true, 'field-guide'); await load(true); }")
    need("Two that are on the never-stop list now", (p.text_content("#tickLostText").count("It is on your never-stop list."), len(p.evaluate(labels))), (2, 3))
    p.click("#tickLostClose")
    need("The message is closed, and the ticks stay", (p.text_content("#tickLostText"), p.text_content("#tickCount")), ("", "3 ticked"))
    p.evaluate("async () => { await api.neverStop(false, 'field-guide', true); await load(true); }")
    need("No reading adds a tick", len(p.evaluate(labels)), 3)
    row = p.locator(".owners tbody tr").filter(has_text="Untitled session").first
    row.locator("[data-stop]").click()
    p.wait_for_selector("#ask[open]")
    p.wait_for_timeout(720)
    p.click("#askGo")
    p.wait_for_selector("#askResult .good")
    p.click("#askCancel")
    p.wait_for_function("() => !page.rows.some((r) => r.label === 'Untitled session')")
    need("A single stop takes its own tick away, and nobody is told that it is lost", (p.evaluate(labels), p.text_content("#tickLostText")), (["Clean up old test data"] * 2, ""))

    # A box under a resting mouse, and the keyboard.
    p.click("#tickClear")
    p.fill("#search", "clean up old")  # two rows of the same height
    there = box(p, "Clean up old test data").bounding_box()
    x, y = there["x"] + 8, there["y"] + 8
    p.mouse.move(x, y)
    other = p.evaluate("""([x, y]) => {  // the rows change places under the mouse
      const at = () => document.elementFromPoint(x, y)?.closest("[data-tick]"), first = at().dataset.tick;
      sort = { by: "commit", down: !sort.down };
      drawList();
      return at() && at().dataset.tick !== first ? at().dataset.tick : null;
    }""", [x, y])
    need("Another box is under the mouse", bool(other), True)
    p.mouse.down()
    p.mouse.up()
    need("A click on it does nothing", (p.evaluate(TICKED), p.text_content("#hint")), ([], "Nothing was ticked. Move the mouse onto the box first."))
    p.mouse.move(x + 2, y + 1)
    p.mouse.down()
    p.mouse.up()
    need("It counts once the mouse has moved onto it", p.evaluate(TICKED), [other])
    p.click("#clear")
    first = box(p, "Add dark mode to the reader")
    first.focus()
    p.keyboard.press("Space")
    need("The space key ticks and opens nothing", (first.is_checked(), p.is_visible("#details")), (True, False))
    p.locator(".owners .pick").first.click()
    need("No box in the details", (p.is_visible("#details"), p.locator("#details [data-tick]").count()), (True, 0))
    first.focus()
    p.keyboard.press("Escape")
    need("Escape on a box closes the details", p.is_visible("#details"), False)
    done("the ticks", watch)

    watch, p = fresh(browser, address, has_touch=True)
    box(p, "Add dark mode to the reader").tap()
    need("A finger ticks", (len(p.evaluate(TICKED)), p.is_visible("#details")), (1, False))
    p.locator("#tickStop").tap()
    p.wait_for_selector("#several[open]")
    done("the ticks with a finger", watch)


# ---------- the question, and a series in the demo ----------

def check_question(browser, address):
    watch, p = fresh(browser, address)
    p.evaluate("() => { window.said = []; const real = api.cancelSeveral; api.cancelSeveral = (q) => { said.push(q); return real(q); }; }")
    memory = "node.exe  @modelcontextprotocol/server-memory"
    ask(p, "Speed up the search page", memory)
    names = p.locator("#severalRows summary .title").all_text_contents()
    need("Rows with a warning come first", (sorted(names[:2]), sorted(names[2:])), (sorted(["Speed up the search page", memory]), PLAIN))
    parts = p.locator("#severalRows .one")
    need("Each warning stands at its row", ["It is also running" in parts.nth(names.index("Speed up the search page")).text_content(), "may still be using it" in parts.nth(names.index(memory)).text_content(),
                                           parts.nth(3).locator(".cautions").count()], [True, True, 0])
    subs = dict(zip(names, parts.locator("summary").all_text_contents()))
    twice = [s for n, s in zip(names, parts.locator("summary").all_text_contents()) if n == "Clean up old test data"]
    need("Two that read the same show their ID", (len({s[s.index("session "):][:16] for s in twice}), "session " in subs["Untitled session"], "number " in subs[memory]), (2, True, True))
    after = p.locator("#severalAfter p").all_text_contents()
    need("What stays, once for each kind", (len(after), sum("6 sessions of the Claude app: The conversation is kept" in t for t in after), sum(t.startswith(memory) and "This cannot be undone." in t for t in after),
                                           sum(t.startswith("Clean up old test data, session ") and "did not start this session" in t for t in after)), (3, 1, 1, 1))
    need("The sums are those of the bar", p.locator("#severalFacts dd").all_text_contents(), ["8", p.text_content("#tickFree"), p.text_content("#tickCommit")])
    parts.first.locator("summary").click()
    need("An open row shows its processes", parts.first.locator(".tree div").count(), p.evaluate("() => asking.rows[0].tree.length"))
    was = p.text_content("#several")
    p.evaluate("() => load(true)")
    need("Nothing changes under the question", (p.text_content("#several") == was, p.evaluate("() => missed")), (True, True))

    for width, height in ((390, 700), (1200, 700)):
        size = p.viewport_size
        p.set_viewport_size({"width": width, "height": height})
        need("The question in a window of %d by %d" % (width, height), p.evaluate("""() => {
          const inside = (id) => { const r = document.getElementById(id).getBoundingClientRect(); return r.height > 0 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth; };
          const d = document.getElementById("several"), b = document.getElementById("severalBody");
          return [["severalTitle", "severalFacts", "severalCancel", "severalGo"].every(inside), d.scrollHeight <= d.clientHeight, b.scrollHeight > b.clientHeight, b.scrollWidth <= b.clientWidth];
        }"""), [True, True, True, True])
        p.set_viewport_size(size)
    p.keyboard.press("Escape")
    p.wait_for_function("() => !asking")
    need("No is said once, and the ticks stay", (p.evaluate("() => said.length"), len(p.evaluate(TICKED))), (1, 8))

    # An answer that comes after its question was closed belongs to no other question.
    p.evaluate("() => { window.realAsk = api.askSeveral; window.first = null; api.askSeveral = (...of) => new Promise((done) => { window.first = () => realAsk(...of).then(done); }); }")
    p.click("#tickStop")
    need("Stop waits for the server", (p.is_disabled("#severalGo"), p.text_content("#severalGo")), (True, "Preparing…"))
    p.keyboard.press("Escape")
    p.wait_for_function("() => !asking")
    p.evaluate("() => { api.askSeveral = realAsk; }")
    box(p, memory).click()
    p.click("#tickStop")
    p.wait_for_function(READY)
    mine = p.evaluate("() => [asking.question, asking.rows.length]")
    p.evaluate("async () => { first(); await new Promise((done) => setTimeout(done, 50)); }")
    need("The open question keeps its number and rows, and the late one is cancelled", (p.evaluate("() => [asking.question, asking.rows.length]") == mine, mine[1], p.evaluate("() => said.length")), (True, 7, 2))
    p.keyboard.press("Escape")
    p.wait_for_function("() => !asking")

    # A slow answer, and a double click on the button that it enables.
    p.evaluate("() => { api.askSeveral = async (...of) => { await new Promise((done) => setTimeout(done, 900)); return realAsk(...of); }; }")
    p.click("#tickStop")
    p.wait_for_function(READY)
    p.evaluate("() => document.getElementById('severalGo').click()")
    need("A click right after a slow answer does nothing", p.evaluate("() => asking.state"), "asked")
    p.keyboard.press("Escape")
    p.evaluate("() => { api.askSeveral = realAsk; }")

    # A page that the server does not know any more, and a series that another window runs.
    p.evaluate("() => { api.askSeveral = async () => { throw new Error('This page is too old. Refresh it and try again.'); }; }")
    p.click("#tickStop")
    p.wait_for_function(CLOSE)
    need("A page that is too old", ("too old" in p.text_content("#severalSaid"), p.is_visible("#severalGo")), (True, False))
    p.click("#severalCancel")
    p.evaluate("() => { api.askSeveral = realAsk; window.realStop = api.stopSeveral; api.stopSeveral = async () => { throw Object.assign(new Error('Another series of stops is still running.'), { refused: true }); }; }")
    p.wait_for_function("() => !asking && !busy")
    p.click("#tickStop")
    p.wait_for_function(READY)
    confirm(p)
    p.wait_for_function("() => document.getElementById('severalSaid').textContent.includes('Another series')")
    need("A confirmation that was refused can be given again", (p.evaluate("() => asking.state"), p.is_disabled("#severalGo"), len(p.evaluate(TICKED))), ("asked", False, 7))

    # It was called off before the refusal came. The server keeps that, so this question can only be closed, and it says no.
    p.evaluate("() => { said.length = 0; api.stopSeveral = () => new Promise((_, fail) => { window.refuse = () => fail(Object.assign(new Error('Another series of stops is still running.'), { refused: true })); }); }")
    confirm(p)
    p.click("#severalCancel")
    need("Called off before anything began", (p.text_content("#severalCancel"), p.is_disabled("#severalCancel")), ("Calling it off…", True))
    p.evaluate("() => refuse()")
    p.wait_for_function(CLOSE)
    need("It cannot be confirmed again", p.is_visible("#severalGo"), False)
    p.click("#severalCancel")
    p.wait_for_function("() => !asking && !busy")
    need("It was said to the server", p.evaluate("() => said.length"), 1)
    p.evaluate("() => { api.stopSeveral = realStop; }")
    p.click("#tickStop")
    p.wait_for_function(READY)

    # The series of the demo, with a double click on Stop, and the details open behind it.
    p.keyboard.press("Escape")
    p.wait_for_function("() => !asking")
    p.set_viewport_size({"width": 1400, "height": 900})  # in a smaller window the details lie over the bar
    p.locator(".owners .pick").first.click()
    p.click("#tickStop")
    p.wait_for_function(READY)
    p.wait_for_timeout(720)
    p.dblclick("#severalGo")
    p.wait_for_function("() => /^Stopping 3 of 7: 2 done, 4 to go\\./.test(document.getElementById('severalSaid').textContent)")
    need("A double click on Stop calls nothing off", (p.text_content("#severalCancel"), p.is_disabled("#severalCancel"), p.is_visible("#severalGo")), ("Stop no more", False, False))
    need("The ticks are gone once it runs", p.evaluate("() => ticks.size"), 0)
    p.evaluate("() => gone()")
    need("The button works also when the monitor did not answer another request", p.is_disabled("#severalCancel"), False)
    for _ in range(3):
        p.keyboard.press("Escape")
    need("Escape closes nothing during a series", p.is_visible("#several"), True)
    p.click("#severalCancel")
    need("It says that it finishes the one under way", (p.text_content("#severalCancel"), p.is_disabled("#severalCancel")), ("Finishing the one under way…", True))
    p.wait_for_function(CLOSE)
    words = p.locator("#severalRows .state").all_text_contents()
    stopped = words.count("Stopped")
    need("Called off after some", (stopped in (3, 4), set(words[stopped:]), p.locator("#severalFacts dd").first.text_content()), (True, {"Called off"}, "%d of 7" % stopped))
    p.evaluate("() => document.getElementById('severalCancel').click()")
    need("A late click on Stop no more does not close the result", p.is_visible("#several"), True)
    p.wait_for_timeout(720)
    p.keyboard.press("Escape")
    p.wait_for_function("() => !asking")
    need("Escape leaves the details behind it open", p.is_visible("#details"), True)
    p.wait_for_function("() => !busy")
    p.keyboard.press("Escape")

    # The keyboard alone.
    p.locator("[data-tick=all]").focus()
    p.keyboard.press("Space")
    need("The box above with the space key", p.evaluate("() => ticks.size") > 1, True)
    p.focus("#tickStop")
    p.keyboard.press("Enter")
    p.wait_for_function(READY)
    need("The focus in the question", p.evaluate("() => document.activeElement.id"), "severalCancel")
    p.wait_for_timeout(720)
    p.keyboard.press("Tab")
    need("The next stop of the focus", p.evaluate("() => document.activeElement.id"), "severalGo")
    p.keyboard.press("Enter")
    p.wait_for_function("() => asking.state === 'running'")
    need("The focus during the series", p.evaluate("() => document.activeElement.id"), "severalCancel")
    p.keyboard.press("Enter")
    p.wait_for_function(CLOSE)
    need("The focus at the result", (p.evaluate("() => document.activeElement.id"), p.locator("#severalRows .state").all_text_contents().count("Called off") > 0), ("severalCancel", True))
    done("the question", watch)


# ---------- a mouse that rests ----------

def check_rest(browser, address):
    """A question that opens under a resting mouse is not confirmed by a click before the mouse moves. This holds for both questions."""
    watch, p = fresh(browser, address)
    p.evaluate("() => { window.stops = []; api.stopSeveral = () => { stops.push('several'); return new Promise(() => {}); }; api.stop = () => { stops.push('one'); return new Promise(() => {}); }; }")
    p.click("[data-tick=all]")
    for which, opens, stop_id in (("several", "#tickStop", "severalGo"), ("one", ".owners tr:has-text('Compare three print layouts') [data-stop]", "askGo")):
        dialog = "#several" if which == "several" else "#ask"
        opener = p.locator(opens).first
        opener.click()
        p.wait_for_function("(id) => !document.getElementById(id).disabled", arg=stop_id)
        spot = p.locator("#" + stop_id).bounding_box()
        x, y = spot["x"] + spot["width"] / 2, spot["y"] + spot["height"] / 2
        p.mouse.move(x, y)  # onto the button of this question, which is not the next one
        p.keyboard.press("Escape")
        p.wait_for_function("() => !asking && !busy")
        opener.focus()
        p.keyboard.press("Enter")
        p.wait_for_function("(id) => !document.getElementById(id).disabled", arg=stop_id)
        p.wait_for_timeout(720)
        need("The button is under the mouse", p.evaluate("([x, y]) => document.elementFromPoint(x, y).id", [x, y]), stop_id)
        p.mouse.down()
        p.mouse.up()
        need("A click of a mouse that rests, " + which, (p.evaluate("() => stops.length"), p.is_visible(dialog), p.text_content("#hint"), p.is_visible("#hint")),
             (0, True, "Nothing was stopped. Move the mouse onto the button first.", True))
        need("The hint lies over the question, and not over its buttons", p.evaluate("(id) => { const at = (n) => document.getElementById(n).getBoundingClientRect(); return [document.getElementById('hint').parentNode.id, at('hint').bottom < at(id).top]; }", stop_id), [dialog[1:], True])
        p.wait_for_timeout(600)  # or the next click would be the second one of a double click
        p.mouse.move(x + 2, y)
        p.mouse.down()
        p.mouse.up()
        need("After the mouse moved, " + which, p.evaluate("() => stops.splice(0)"), [which])
        p.evaluate("(id) => document.getElementById(id).close()", dialog[1:])
        p.wait_for_function("() => !asking && !busy")

    # Someone quick is on the button before the server has answered, and has read the question by then.
    p.evaluate("() => { const real = api.askSeveral; api.askSeveral = async (...of) => { await new Promise((done) => setTimeout(done, 900)); return real(...of); }; }")
    p.click("#tickStop")
    spot = p.locator("#severalGo").bounding_box()
    p.mouse.move(spot["x"] + spot["width"] / 2, spot["y"] + spot["height"] / 2)
    need("The button waits", p.is_disabled("#severalGo"), True)
    p.wait_for_function(READY)
    p.wait_for_timeout(720)
    p.mouse.down()
    p.mouse.up()
    need("A mouse that came onto the button while it waited", p.evaluate("() => stops.splice(0)"), ["several"])
    done("a resting mouse", watch)


# ---------- every way in which a series can end ----------

def check_outcomes(browser, address):
    watch, p = fresh(browser, address)
    p.evaluate("""() => {
      window.calls = [];
      api.callOff = (q) => { calls.push(q); return window.noAnswer ? Promise.reject(new Error("late")) : Promise.resolve({}); };
      api.stopSeveral = (q, rows, say, ending) => new Promise((done, fail) => { Object.assign(window, { tell: say, ends: done, fails: fail, ending }); });
    }""")
    memory = "node.exe  @modelcontextprotocol/server-memory"

    def run(*lines, error=None):
        ask(p, memory)
        confirm(p)
        p.evaluate("""([lines, error]) => {
          lines.forEach((line) => tell(line));
          if (error) fails(Object.assign(new Error(error), { closed: error === "closed" }));
          else ends(lines);
        }""", [lines, error])
        p.wait_for_function(CLOSE)
        p.keyboard.press("Escape")
        need("Escape right after the end does not close the result", p.is_visible("#several"), True)
        out = {"green": p.locator("#severalSaid .good").count() > 0, "names": p.locator("#severalRows .title").all_text_contents(),
               "facts": p.locator("#severalFacts dd").all_text_contents(), "said": p.text_content("#severalSaid"), "after": p.locator("#severalAfter p").all_text_contents(),
               "rows": [(r.locator(".state").text_content(), " ".join(r.locator(".lines p").all_text_contents())) for r in p.locator("#severalRows .one").all()]}
        p.wait_for_timeout(720)
        p.click("#severalCancel")
        p.wait_for_function("() => !asking && !busy")
        return out
    gone = lambda n, **more: {"row": n, "outcome": "stopped", "problems": [], "ended": 2, "free_mb": 100, "commit_mb": 200, "still_there": 0, **more}  # noqa: E731
    begins = lambda n: {"row": n, "begins": True}  # noqa: E731
    # Rows: the leftover, then the six sessions, of which one is not from the Claude app.
    got = run(begins(0), {"row": 0, "outcome": "refused", "problems": ["It is gone, or is in use again."]}, begins(1), gone(1), begins(2), gone(2, ended=0, free_mb=50, commit_mb=0),
              begins(3), gone(3, outcome="partly stopped", problems=["node.exe has not exited yet"], free_mb=70), begins(4), gone(4, still_there=2), begins(5), gone(5), begins(6), gone(6),
              {"end": None, "text": "", "left": [], "logged": True})
    need("The number and the sums", [x.lstrip("~") for x in got["facts"]], ["5 of 7", "400 MB", "800 MB"])
    need("The word for each row", [w for w, _ in got["rows"]], ["Refused", "Stopped", "Stopped", "Partly stopped", "Stopped", "Stopped", "Stopped"])
    need("The reason for each row", ["in use again" in got["rows"][0][1], "ended by itself" in got["rows"][2][1], "has not exited yet" in got["rows"][3][1], "2 processes started at the last moment" in got["rows"][4][1]], [True] * 4)
    need("What stays is said only of what was stopped, and once", ("cannot be undone" in str(got["after"]), any(memory in t for t in got["after"]), sum("conversation is kept" in t for t in got["after"]),
                                                                  any("conversation is kept" in t for _, t in got["rows"])), (False, False, 1, False))
    need("It did not all go well", "Stopped 5 of 7." in got["said"], True)

    for end, text in screen.SERIES_ENDS.items():
        got = run(begins(0), gone(0), begins(1), {"end": end, "text": text, "left": [2, 3, 4, 5, 6], "logged": end != "unlogged"})
        word = "Called off" if end == "called-off" else "Not begun"
        need("The words after the end " + end, [w for w, _ in got["rows"]], ["Stopped", "Not known", *[word] * 5])
        need("The reason of the end " + end, (text in got["said"], got["rows"][2][1], "missing in the activity log" in got["said"], "next reading" in got["rows"][1][1]), (True, text, end == "unlogged", True))
        need("Only the leftover was stopped", (len(got["after"]), got["after"][0].startswith(memory)), (1, True))
    got = run(begins(0), gone(0), begins(1), error="network error")
    need("An answer that was cut off", ([w for w, _ in got["rows"]], "cut off" in got["said"], "The next reading shows" in got["said"], "Activity" in got["said"]), (["Stopped", *["Not known"] * 6], True, True, False))
    got = run(error="network error")
    need("An answer that broke before its first line", ([w for w, _ in got["rows"]], "cut off" in got["said"], got["facts"][0]), (["Not known"] * 7, True, "0 of 7"))
    p.click("#tickClear")  # nothing was heard of them, so the ticks stayed

    # Every row was stopped, and something of two of them goes on. Nothing may look as if all went well.
    fine = [x for n in range(7) for x in (begins(n), gone(n, **{2: {"still_there": 3}, 4: {"problems": ["2 of the processes in the question no longer belonged to it and went on."]}}.get(n, {})))]
    got = run(*fine, {"end": None, "text": "", "left": [], "logged": True})
    names = [r.split(" · ")[0] for r in got["names"]]
    need("What did not go as planned is named above the list", (got["green"], "Stopped 7 of 7." in got["said"], "Not everything went as planned with these: %s; %s." % (names[2], names[4]) in got["said"]), (False, True, True))
    got = run(*[x for n in range(7) for x in (begins(n), gone(n))], {"end": None, "text": "", "left": [], "logged": True})
    need("All went well", (got["green"], got["said"]), (True, "Stopped 7 of 7."))

    got = run(error="closed")
    need("A monitor that is gone", ("closed before it answered" in got["said"], got["facts"][0]), (True, "0 of 7"))
    p.click("#tickClear")

    # No connection is left for calling off: then the request of the series itself ends.
    ask(p)
    confirm(p)
    p.evaluate("() => { window.noAnswer = true; tell({ row: 0, begins: true }); }")
    p.click("#severalCancel")
    p.wait_for_function("() => ending.signal.aborted")
    p.evaluate("() => fails(new DOMException('ended', 'AbortError'))")
    p.wait_for_function(CLOSE)
    p.wait_for_timeout(720)
    p.click("#severalCancel")

    # It is called off before its first row begins.
    p.evaluate("() => { window.noAnswer = false; calls.length = 0; }")
    p.wait_for_function("() => !asking && !busy")
    ask(p)
    confirm(p)
    need("Before the first row begins", (p.text_content("#severalCancel"), p.is_disabled("#severalCancel"), p.evaluate("() => document.activeElement.id")), ("Stop no more", False, "severalCancel"))
    p.click("#severalCancel")
    need("The server hears of it", p.evaluate("() => calls.length"), 1)
    p.evaluate("() => tell({ row: 0, begins: true })")
    need("A row that began all the same is finished", (p.text_content("#severalCancel"), p.is_disabled("#severalCancel")), ("Finishing the one under way…", True))
    p.evaluate("() => { tell({ end: 'called-off', text: 'The rest was called off.', left: [1, 2, 3, 4, 5], logged: true }); ends([]); }")
    p.wait_for_function(CLOSE)
    p.wait_for_timeout(720)
    p.click("#severalCancel")

    # Something else closes the question during a series. The rest is called off, and the result still appears.
    p.evaluate("() => { window.noAnswer = false; calls.length = 0; }")
    p.wait_for_function("() => !asking && !busy")
    ask(p)
    confirm(p)
    p.evaluate("() => { tell({ row: 0, begins: true }); document.getElementById('several').close(); }")
    p.wait_for_function("() => calls.length === 1")
    p.evaluate("""() => {
      tell({ row: 0, outcome: "stopped", problems: [], ended: 1, free_mb: 1, commit_mb: 1, still_there: 0 });
      tell({ end: "called-off", text: "The rest was called off.", left: [1, 2, 3, 4, 5], logged: true });
      ends([]);
    }""")
    p.wait_for_function("() => document.getElementById('notice').textContent.includes('Stopped 1 of 6. The rest was called off.')")

    # Leaving the page ends the request.
    p.wait_for_function("() => !asking && !busy")
    ask(p)
    confirm(p)
    p.evaluate("() => dispatchEvent(new PageTransitionEvent('pagehide'))")
    need("Leaving the page ends the series", p.evaluate("() => ending.signal.aborted"), True)
    done("the ends of a series", watch)


# ---------- a list that is older than the newest reading ----------

def check_several_listed(browser, address):
    """After a drawing that failed, the question shows the rows of the list and sends the number of the list."""
    watch, p = fresh(browser, address)
    got = p.evaluate("""async () => {
      const real = { page: api.page, askSeveral: api.askSeveral, drawRow }, out = [];
      let sent = null;
      api.askSeveral = async (id, rows) => { sent = [id, rows.length]; return real.askSeveral(id, rows); };
      const read = async (id) => {
        api.page = async (fresh) => {
          const next = { ...await real.page(fresh), id };
          next.rows = next.rows.filter((r) => id === "first" || r.label !== "Sketch the garden sensor").map((r) => (r.label.startsWith("Add dark") || r.label === "first" ? { ...r, label: id, free: id === "first" ? 1 : 9999 } : r));
          return next;
        };
        await load(true);
      };
      const look = async () => {
        document.getElementById("tickStop").click();
        while (asking.state === "asking") await new Promise((done) => setTimeout(done, 5));
        out.push([page.id, ...sent, asking.rows.filter((r) => ["first", "second"].includes(r.label)).map((r) => r.label + " " + r.free).join(), document.getElementById("severalRows").textContent.includes("Sketch the garden sensor")]);
        await new Promise((done) => { document.getElementById("several").addEventListener("close", done, { once: true }); document.getElementById("several").close(); });
      };
      await read("first");
      document.querySelector("[data-tick=all]").click();
      await look();
      drawRow = () => { throw new TypeError("a row that cannot be drawn"); };
      await read("second");
      out.push([document.getElementById("notice").textContent.startsWith("This page could not be updated"), ticks.size, document.getElementById("tickLostText").textContent]);
      await look();
      drawRow = real.drawRow;
      await read("second");
      out.push([ticks.size, document.getElementById("tickLostText").textContent]);
      await look();
      return out;
    }""")
    need("The newest reading, and what the question shows and sends", got, [["first", "first", 6, "first 1", True], [True, 6, ""], ["second", "first", 6, "first 1", True],
                                                                          [5, "Sketch the garden sensor is not ticked any more. It has ended."], ["second", "second", 5, "second 9999", False]])
    done("an older list", watch)


# ---------- the real server ----------

def check_series(browser, _):
    """The real server and the real requests of the page, on the sample PC."""
    with build.tool() as (pc, m, con):
        hold = {"s": 0.15}

        class Held:
            over = False

            def __init__(self, row):
                self.pid = row["pid"]

            def exited(self, wait_s=0.0):
                return self.over

            def end(self):
                time.sleep(hold["s"])
                self.over = True
                pc.rows = [r for r in pc.rows if r["pid"] != self.pid]

            def close(self):
                pass
        first = m.page(fresh=True)
        m.only = {r["tree"][0]["pid"] for r in first["rows"] if r["label"] in PLAIN}
        server, failed = screen.Server(m, lambda text: failed.append(text)), []
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

        def log():
            return [r[0] for r in con.execute("SELECT outcome FROM activity WHERE id > ? ORDER BY id", (last,))]

        def over():
            for _ in range(200):
                if not m.series.locked():
                    return
                time.sleep(0.05)
            raise SystemExit("The series goes on.")

        def start(p):
            ask(p)
            p.evaluate("() => { const real = heard; heard = (...of) => { (window.times ??= []).push(performance.now()); real(...of); }; }")
            confirm(p)
        last = con.execute("SELECT COALESCE(MAX(id), 0) FROM activity").fetchone()[0]
        try:
            with mock.patch.object(stop.run, "__defaults__", ((), None, Held, pc.uss)):
                watch = Watch(browser, server.origin)
                p = watch.page
                p.goto(server.url)
                p.click("#tab-processes")
                p.wait_for_selector(".owners")
                other = browser.new_page()  # a second window, which reads in between and is then hidden and closed
                other.goto(server.url)
                start(p)
                p.wait_for_function("() => asking.said[1]?.outcome")
                other.evaluate("() => load(true)")
                other.close()
                p.click("#severalCancel")
                p.wait_for_function(CLOSE)
                words = p.locator("#severalRows .state").all_text_contents()
                stopped = words.count("Stopped")
                need("Called off after the second row", (stopped in (2, 3), set(words[stopped:])), (True, {"Called off"}))
                need("The log of it", log(), ["stopped"] * stopped + ["cancelled"] * (6 - stopped))
                times = p.evaluate("() => times")
                need("The lines came one after the other", times[2] - times[0] > 100, True)
                p.wait_for_timeout(720)
                p.click("#severalCancel")
                p.wait_for_function("() => !asking && !busy")
                need("The list after it", p.evaluate("() => page.rows.filter((r) => list.canTick(r) && !r.cautions.length).length"), 6 - stopped)

                # A reload in the middle calls off the rest.
                last += 6
                hold["s"] = 0.5
                start(p)
                p.wait_for_function("() => asking.state === 'running'")
                p.reload()
                over()
                need("After a reload, the one under way is finished and the rest is called off", log(), ["stopped"] + ["cancelled"] * (5 - stopped))

                # A series without any trouble, as the real server tells it.
                last += 6 - stopped
                hold["s"] = 0.05
                p.click("#tab-processes")
                p.wait_for_selector(".owners")
                start(p)
                p.wait_for_function(CLOSE)
                left = 5 - stopped
                need("It all went well, and nothing else is said", (p.locator("#severalSaid .good").count(), p.text_content("#severalSaid"), log()), (1, "Stopped %d of %d." % (left, left), ["stopped"] * left))
                need("What went wrong with the real server", (watch.bad, failed), ([], []))
                p.close()
        finally:
            server.shutdown()
            server.server_close()


CHECKS = {"ticks": check_ticks, "question": check_question, "rest": check_rest, "outcomes": check_outcomes, "listed": check_several_listed, "series": check_series}


def main(names):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for name in names or CHECKS:
                CHECKS[name](browser, build.PAGE.as_uri())
                print("Stopping several rows, %s: it works." % name)
        finally:
            browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])

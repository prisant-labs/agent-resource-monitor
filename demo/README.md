# The sample PC and the demo

`index.html` is the tool's own page in one file, on a PC that is invented. Open it in a browser and try anything, also **Stop**. It loads nothing from the network, and a reload starts it again. The buttons for File Explorer open nothing there, and say so.

| File | What it is |
|---|---|
| `pc.py` | The sample PC: its processes, its sessions, 92 days of history and a log. All of it is invented |
| `build.py` | Builds `index.html` from the page in `agent_resource_monitor/web` and the sample PC |
| `api.js` | Answers the page in the demo, in place of the tool's server |
| `pictures.py` | Takes the pictures in `docs/images`, and checks the demo and the website in a browser |
| `several.py` | The browser checks of stopping several rows at once. `pictures.py --check` runs them too |
| `index.html` | The built demo. Never edit it by hand |

## Commands

```powershell
python demo/build.py                # build the demo again
python demo/build.py --serve        # the real screen on the sample PC. Nothing can be stopped there
python demo/build.py --site _site   # the website with the demo, as they are published
python demo/pictures.py             # take the pictures again
python demo/pictures.py --check     # click through the demo and the website in a browser
```

The last two need `python -m pip install playwright` and `python -m playwright install --only-shell chromium`.

`--serve` is the way to work on the page: it shows the page without your own session titles, and it does not touch your history. File Explorer does not open there either, because the folders do not exist.

## When you change the tool

1. Change the page or the code.
2. Run `python demo/build.py`, and commit the built file with the change.
3. Run the tests. `tests/test_words.py` and `tests/test_demo.py` say what is missing.

| You add | What the tests ask for |
|---|---|
| A field, a column or a setting | An example with a value in `pc.py` |
| A kind of row, leftover, risk, limit, event or outcome | The word on its list in the code, its text in the page, and an example in `pc.py` |
| A request that the page makes | An answer in `api.js` |
| Something that happens after a click | The same in `api.js`. The tests compare stops, the never-stop list and settings with the real server |

The tests cannot tell whether a new feature is shown well, or notice a new condition inside existing code. Look at the demo before you merge.

After a stop, the demo differs from the tool in three small ways:

- What a stopped program had started can become a leftover or a row of its own on a real PC. In the demo it stays in the row where it was.
- A leftover keeps its kind, and so its caution, even when the program that gave it this kind has ended.
- The demo adds up processor figures that are rounded already. Right at 1 percent it can name a share where the tool names none.

## How the data is made

`pc.py` describes processes, not answers. The tool's own recorder samples the invented PC for the last 26 hours, and the tool's own code then answers the page. Older history is written directly, one sample for each hour, and the tool rolls it up. A new field therefore appears in the demo by itself.

The sample stands still at one moment. The demo moves all its times to the present when it opens.

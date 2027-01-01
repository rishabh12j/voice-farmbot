# The GrowMate demo

GrowMate in a web page: talk to a simulated FarmBot and watch it look after a
garden. There is nothing to install, and no robot behind it.

| | |
|---|---|
| **Maynooth garden** | The 56 plants of the greenhouse GrowMate was built for. |
| **My garden** | A bed you plan yourself. Days pass, plants grow, soil dries and weeds come up. |

**What is real.** The behaviour trees, the safety checks and the reading of the
AI's replies are the files in `src/`, unchanged, run by Python in the browser
([Pyodide](https://pyodide.org)). The robot moves in the
[MuJoCo](https://mujoco.org) physics engine.

**What is not.** Water, soil, growth, weather and weeds follow invented rules
(the numbers are at the top of `season.py` and `garden.py`). The game tells the
robot where the weeds are; the real one has to find them with its camera. The
weeding depth and the soil-probe depth fit this drawn soil only, and must be
measured on a real bed. Nothing here is a research result.

## Run it on your computer

You need Python 3.11 or newer, Node 22 or newer, and [Ollama](https://ollama.com)
with `gemma3:4b`. From the `voice-farmbot` folder:

```bash
python -m venv venv-demo
venv-demo/Scripts/python -m pip install -r demo/requirements-dev.txt -r demo/requirements-local.txt
(cd demo/web && npm install)
venv-demo/Scripts/python demo/tools/build_assets.py
(cd demo/web && npm run build)
venv-demo/Scripts/python demo/tools/run_local.py        # or double-click demo/run_local.cmd
```

On Linux or a Mac it is `venv-demo/bin/python`. Your voice and your words stay
on the computer.

## Where things are

| Path | What it does |
|---|---|
| `py/growmate_demo/` | The virtual robot (`robot.py`), the scene (`scene.py`), a visitor's session (`session.py`), and My garden: the bed (`garden.py`), its days (`season.py`) and playing it (`play.py`). |
| `web/` | The page: TypeScript, three.js, Vite. |
| `worker/` | The Cloudflare Worker that turns speech into text, and text into one of a fixed list of jobs. |
| `plants/`, `farmbot_parts/` | The 3D models. Each has its own README, with sources and licences. |
| `tools/` | Building, running on your own computer, and testing gardens. |

After changing Python, the map or a model, run `build_assets.py` again. It writes
`web/public/gen/`, which is not in the repo.

## Test it

```bash
venv-demo/Scripts/python demo/tests/run_all.py          # robot, scene, garden rules: under a minute
(cd demo/worker && npm install && npm test)
(cd demo/web && npm run test:e2e)                       # the page, in a real browser: about 6 minutes
```

The browser tests need a full Chromium: run `npx playwright install chromium`,
or set `PW_CHROMIUM` to one you have.

### Run a garden for many days

`tools/run_garden.py` plays a garden without the page, about a hundred times
faster, and logs every command and every morning. Use a file saved from the page
(Change the garden, then Save to a file), or `salad`, `maynooth` or `empty`.

```bash
venv-demo/Scripts/python demo/tools/run_garden.py garden.json --days 30 --seed 7 --routine dry --commands orders.json --out run.jsonl
```

`orders.json` is what to say, and on which day:

```json
[
  {"day": 2, "say": "clear the weeds"},
  {"day": 3, "say": "water the tomatoes",
   "reply": {"intents": [{"action": "water", "target": "tomato", "question": null, "response": "Watering."}]}}
]
```

With a `reply`, no AI is asked, and the same seed gives the same log every time.
Without one, the local Ollama model is asked. The summary counts failed commands
and moves sent outside the bed. The second number must be 0; if it isn't, the
tool exits with an error.

## Publish it

The page and the Worker go out together, on Cloudflare's free plan.

```bash
cd demo/worker
npx wrangler login
npx wrangler deploy
```

Build the page first. `npx wrangler deploy` makes it public. There are no keys in
the repo or in the page. The Worker allows each visitor 20 requests a minute. When
the free daily allowance of AI runs out, the page falls back to the recorded
replies in `web/public/examples.json` and says so.

To record those again: `tools/record_examples.py`.
To compare the hosted AI with the local one on the evaluation corpus:
`tools/hosted_ollama_shim.py`.

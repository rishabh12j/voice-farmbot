# The GrowMate demo

GrowMate in a web page: talk to a simulated FarmBot and watch it look after a
garden. There is nothing to install, and no robot behind it.

| | |
|---|---|
| **Demo Greenhouse** | The 56 plants of the greenhouse GrowMate was built for. |
| **My garden** | A bed you plan yourself. Days pass, plants grow, soil dries and weeds come up. |

Visitors start at a welcome with these two ways in, which can be answered while
the robot loads. A first garden comes with three steps to try. A shared link
skips the welcome.

**What is real.** The behaviour trees, the safety checks and the reading of the
AI's replies are the files in `src/`, unchanged, run by Python in the browser
([Pyodide](https://pyodide.org)). The robot moves in the
[MuJoCo](https://mujoco.org) physics engine.

| Ask for | What happens |
|---|---|
| "Water the dry ones", "check the moisture" | Nozzle and soil probe, plant by plant. |
| "Sow three basil", "clear the weeds" | Seeder and weeder. My garden only, because they change it. |
| "Take a photo of the tomatoes", "show me the whole bed" | A picture drawn from the 3D scene. |
| "How is my garden doing?" | Fixed code answers, from the garden itself. |
| "How often should I water basil?" | A second AI call answers in words. Those words are only ever shown and read out. They can't start, change or stop a job. |

The rotating weeder can be fetched, but the project has no job for it. Making a
map of a new bed isn't in the demo.

**What is not.** Water, soil, growth, weather and weeds follow invented rules
(the numbers are at the top of `season.py` and `garden.py`). The game tells the
robot where the weeds are; the real one has to find them with its camera. The
weeding, sowing and soil-probe depths, and the seed tray's place, fit this drawn
bed only, and must be measured on a real one. Nothing here is a research result.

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
| `worker/` | The Cloudflare Worker that turns speech into text, text into one of a fixed list of jobs, and gardening questions into short answers. |
| `plants/`, `farmbot_parts/` | The 3D models. Each has its own README, with sources and licences. |
| `tools/` | Building, running on your own computer, and testing gardens. |

After changing Python, the map or a model, run `build_assets.py` again. It writes
`web/public/gen/`, which is not in the repo.

## Test it

```bash
venv-demo/Scripts/python demo/tests/run_all.py          # robot, scene, garden rules: a few minutes
(cd demo/worker && npm install && npm test)
(cd demo/web && npm run test:e2e)                       # the page, in a real browser: about 8 minutes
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

A new Cloudflare account has to pick its `workers.dev` address first, on the
Workers page of its dashboard.

Build the page first. `npx wrangler deploy` makes it public. There are no keys in
the repo or in the page. The Worker allows each visitor 20 requests a minute. When
the free daily allowance of AI runs out, the page falls back to the recorded
replies in `web/public/examples.json` and says so.

The AI can also run through Hugging Face, which is paid per request: the same Gemma 4,
at DeepInfra, with Cloudflare as the spare. Give the Worker a key that can only ask
models, and keep it out of the repo:

```bash
npx wrangler secret put HF_TOKEN      # the published Worker
```

For `npx wrangler dev`, put `HF_TOKEN=...` in `demo/worker/.dev.vars` (git-ignored).
Speech to text stays at Cloudflare. At most 1000 requests a day are paid for, about
30 US cents (`PAID_A_DAY` in `worker/src/index.ts`); after that Cloudflare's free
allowance answers.

To record those again: `tools/record_examples.py`.
To compare the hosted AI with the local one on the evaluation corpus:
`tools/hosted_ollama_shim.py`.

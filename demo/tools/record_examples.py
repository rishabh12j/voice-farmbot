"""Record the AI's reply to each example command.

The page asks the live AI first. These recordings are its fallback when the AI
is down or the daily allowance is used up, and it labels them as recorded.

    python demo/tools/record_examples.py                      # from `npx wrangler dev`
    python demo/tools/record_examples.py --ollama gemma3:4b   # from a local model
"""

from __future__ import annotations

import argparse
import datetime
import json
import urllib.request
from pathlib import Path

from run_local import answer_question, ask_ollama

DEMO = Path(__file__).resolve().parents[1]
OUT = DEMO / "web" / "public" / "examples.json"
EXAMPLES = (
    "Water the marigolds",
    "Water the dry marigolds",
    "How is the basil doing?",
    "Water the begonias",
    "My knees hurt, please water the spearmint",
    "Check the tomatoes, then go home",
    "Pick up the watering nozzle",
    "Turn on the lights",
    "Take a photo of the tomatoes",
    "When should I plant basil?",
)
# For My garden, where the plants are whatever the visitor put there.
GARDEN_EXAMPLES = (
    "Water the dry ones",
    "How is my garden doing?",
    "Sow three basil",
    "Water the lettuces, then go home",
    "Clear the weeds",
    "Check the moisture",
    "Show me the whole bed",
    "How often should I water basil?",
    "Water everything",
)
QUESTIONS = {"When should I plant basil?", "How often should I water basil?"}     # the helper's answer is kept too


def post(url: str, body: dict) -> dict:
    origin = "/".join(url.split("/")[:3])
    request = urllib.request.Request(url, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Origin": origin})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--worker", default="http://localhost:8787")
    ap.add_argument("--ollama", metavar="MODEL", help="use this local model instead of the Worker")
    args = ap.parse_args()

    recorded, answers = {}, {}
    for text in EXAMPLES + GARDEN_EXAMPLES:
        if args.ollama:
            reply = ask_ollama(text, model=args.ollama)
            model = f"{args.ollama}, run locally"
        else:
            answer = post(f"{args.worker}/api/classify", {"text": text})
            reply, model = answer["text"], answer["model"]
        # Drop the model's spacing; the page only parses this.
        recorded[text] = json.dumps(json.loads(reply), ensure_ascii=False)
        print(f"{text}\n    {recorded[text]}")
        if text in QUESTIONS:
            answers[text] = answer_question(text, model=args.ollama) if args.ollama else post(
                f"{args.worker}/api/answer", {"text": text})["text"]
            print(f"    {answers[text]}")
    lists = {name: [{"text": text, "reply": recorded[text], **({"answer": answers[text]} if text in answers else {})}
                    for text in texts]
             for name, texts in (("examples", EXAMPLES), ("garden", GARDEN_EXAMPLES))}
    OUT.write_text(json.dumps({"model": model, "date": datetime.date.today().isoformat(), **lists},
                              indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

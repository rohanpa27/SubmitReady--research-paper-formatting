"""Read each seeded journal's live guidelines and report where the seed disagrees.

Needs open internet access; uses Claude if ANTHROPIC_API_KEY is set. Changes nothing.
    python -m scripts.verify_journals
"""
import json
from pathlib import Path

from app.engine.extract import extract_profile
from app.engine.fetch import FetchError, fetch_text
from app.engine.llm import LLMError


def main() -> None:
    seeds = json.loads((Path(__file__).resolve().parent.parent / "app" / "journals_seed.json").read_text())
    for seed in seeds:
        if not seed["source_url"]:
            continue
        print(f"\n== {seed['name']}  {seed['source_url']}")
        try:
            live = extract_profile(fetch_text(seed["source_url"]), seed["source_url"], seed["name"])
        except (FetchError, LLMError) as exc:
            print(f"   could not read: {exc}")
            continue
        for group in ("layout", "limits"):
            for field in sorted(set(seed[group]) | set(live[group])):
                ours, theirs = seed[group].get(field), live[group].get(field)
                status = "OK " if ours == theirs else "?? "
                quote = live["evidence"].get(field, {}).get("quote", "")
                print(f"   {status}{field}: seed={ours} page={theirs}  {quote[:110]}")


if __name__ == "__main__":
    main()

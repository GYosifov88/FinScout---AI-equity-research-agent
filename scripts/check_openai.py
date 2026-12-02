"""Verify each configured model is reachable with the current key (one tiny call each)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.llm.models import Role, get_model, model_name


def main() -> int:
    if not get_settings().openai_api_key:
        print("OPENAI_API_KEY is not set (.env)")
        return 2
    failed = 0
    roles: list[Role] = ["cheap", "fallback", "flagship"]
    for role in roles:
        try:
            r = get_model(role, max_tokens=16).invoke("Reply with the word: ok")
            print(f"OK   {role:9} {model_name(role)}: {str(r.content)[:40]!r}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {role:9} {model_name(role)}: {type(e).__name__}: {e}"[:200])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

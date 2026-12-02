"""Time one small structured call per Gemini reasoning level, so a slow or rejected setting shows up in seconds.

Usage: python3 scripts/check_llm.py            (uses LLM_MODEL from .env, default gemini-3.5-flash)
"""
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
from langchain.chat_models import init_chat_model
from pydantic import BaseModel, Field


class Pick(BaseModel):
    venue_ids: list[str] = Field(max_length=3)


def attempt(model, level):
    options = {} if level == "default" else {"thinking_level": level}
    llm = init_chat_model(model, model_provider="google_genai", temperature=0.0, max_retries=0, timeout=40, **options)
    began = time.perf_counter()
    try:
        out = llm.with_structured_output(Pick, include_raw=True).invoke(
            [("system", "Pick up to three ids from the list."), ("user", '{"ids": ["a", "b", "c", "d"]}')])
        usage = getattr(out["raw"], "usage_metadata", None) or {}
        reasoning = (usage.get("output_token_details") or {}).get("reasoning")
        return (f"ok   {time.perf_counter() - began:5.1f}s  in={usage.get('input_tokens')} "
                f"out={usage.get('output_tokens')} reasoning={reasoning} parsed={out['parsed'] is not None}")
    except Exception as error:
        return f"FAIL {time.perf_counter() - began:5.1f}s  {type(error).__name__}: {str(error)[:300]}"


def main():
    model = os.getenv("LLM_MODEL", "").strip() or "gemini-3.5-flash"
    print("model:", model)
    for level in ("default", "low", "minimal"):
        print(f"{level:8}", attempt(model, level))


if __name__ == "__main__":
    main()

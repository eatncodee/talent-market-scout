import argparse
import os
import sys
from pathlib import Path
from uuid import uuid4

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.types import Command

from .brief import markdown
from .graph import ModelError, build_graph, initial_state


def main():
    parser = argparse.ArgumentParser(description="Build a market brief from live Adzuna listings.")
    parser.add_argument("request", help="Hiring role, location and any must-haves")
    parser.add_argument("--out", type=Path, help="A new directory for the brief")
    args = parser.parse_args()
    for name in ("GEMINI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        if not os.environ.get(name):
            parser.exit(2, f"Missing {name}. Configure .env and run with uv run --env-file .env.\n")
    thread = uuid4().hex
    out = args.out or Path("runs") / thread[:12]
    if out.exists():
        parser.exit(2, f"Output already exists: {out}\n")
    model = ChatGoogleGenerativeAI(model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
                                   api_key=os.environ["GEMINI_API_KEY"], temperature=0, max_retries=0, timeout=45)
    graph = build_graph(model)
    config = {"configurable": {"thread_id": thread}}
    payload = initial_state(args.request)
    try:
        while True:
            state = graph.invoke(payload, config=config)
            if not state.get("__interrupt__"):
                break
            print("\n".join(state["__interrupt__"][0].value))
            payload = Command(resume=input("> ").strip())
    except (EOFError, KeyboardInterrupt):
        parser.exit(1, "\nRun cancelled.\n")
    except ModelError as error:
        parser.exit(1, f"{error}\n")
    if "brief" not in state:
        parser.exit(1, f"{state['error']}\n")
    brief = state["brief"]
    report = markdown(brief)
    out.mkdir(parents=True)
    (out / "brief.json").write_text(brief.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (out / "brief.md").write_text(report, encoding="utf-8")
    print(report)
    print(f"Saved to {out}", file=sys.stderr)


if __name__ == "__main__":
    main()

"""Local browser entry point. Each paused run owns one in-memory graph."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from uuid import uuid4

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.types import Command

from .brief import markdown
from .graph import ModelError, build_graph, initial_state


class Runs:
    def __init__(self, model):
        self.model = model
        self.paused = {}

    def advance(self, text, ticket=None):
        if ticket is None:
            thread = uuid4().hex
            graph = build_graph(self.model)
            payload = initial_state(text)
        else:
            previous = self.paused.pop(ticket, None)
            if previous is None:
                raise ValueError("This question has expired. Start a new search.")
            thread, graph = previous
            payload = Command(resume=text)
        state = graph.invoke(payload, {"configurable": {"thread_id": thread}})
        if state.get("__interrupt__"):
            if len(self.paused) >= 32:
                self.paused.pop(next(iter(self.paused)))
            ticket = uuid4().hex
            self.paused[ticket] = thread, graph
            return {"questions": state["__interrupt__"][0].value, "ticket": ticket}
        if "brief" not in state:
            raise ValueError(state["error"])
        brief = state["brief"]
        return {"brief": brief.model_dump(mode="json"), "markdown": markdown(brief)}


class Handler(BaseHTTPRequestHandler):
    def send_body(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        self.send_body(200, Path(__file__).with_name("web.html").read_bytes(), "text/html; charset=utf-8")

    def do_POST(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin") != f"http://{host}":
            self.send_error(403)
            return
        if self.path != "/run":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16000:
                raise ValueError("Enter a shorter request.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict) or not isinstance(data.get("text"), str) or not data["text"].strip():
                raise ValueError("Enter a hiring request or clarification.")
            ticket = data.get("ticket")
            if ticket is not None and not isinstance(ticket, str):
                raise ValueError("Invalid run.")
            result = self.server.runs.advance(data["text"].strip(), ticket)
            status = 200
        except (ValueError, ModelError) as error:
            status, result = 400, {"error": str(error)}
        except Exception:
            status, result = 500, {"error": "The search could not finish. Start a new search."}
        self.send_body(status, json.dumps(result).encode(), "application/json")


def main():
    for key in ("GEMINI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        if not os.environ.get(key):
            raise SystemExit(f"Missing {key}. Launch with --env-file .env.")
    model = ChatGoogleGenerativeAI(model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
                                   api_key=os.environ["GEMINI_API_KEY"], temperature=0, max_retries=0, timeout=45)
    with HTTPServer(("127.0.0.1", 8765), Handler) as server:
        server.runs = Runs(model)
        print("Talent Market Scout: http://127.0.0.1:8765", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()

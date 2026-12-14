"""Vercel's Python HTTP entry point; credentials stay on the server."""
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path

from langchain_google_genai import ChatGoogleGenerativeAI

from scout.graph import ModelError
from scout.hosted import HostedRuns, LimitReached, Redis, StoreUnavailable


class handler(BaseHTTPRequestHandler):
    def reply(self, status, body, content_type="application/json"):
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 429:
            self.send_header("Retry-After", "3600")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        page = Path(__file__).resolve().parents[1] / "scout" / "web.html"
        self.reply(200, page.read_bytes(), "text/html; charset=utf-8")

    def do_POST(self):
        host = self.headers.get("Host", "")
        hosts = {os.getenv("VERCEL_URL"), os.getenv("VERCEL_PROJECT_PRODUCTION_URL")}
        if not host or host not in hosts or self.headers.get("Origin") != f"https://{host}":
            return self.reply(403, {"error": "Use the public demo page to run a search."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16000:
                raise ValueError("Enter a shorter request.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict) or not isinstance(body.get("text"), str):
                raise ValueError("Enter a hiring request or clarification.")
            text = body["text"].strip()
            if not 0 < len(text) <= 3000:
                raise ValueError("Enter a request between 1 and 3,000 characters.")
        except (ValueError, UnicodeError) as error:
            message = str(error) if type(error) is ValueError else "Enter a valid request."
            return self.reply(400, {"error": message})
        try:
            keys = ("GEMINI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY")
            if not all(os.getenv(k) for k in keys):
                raise StoreUnavailable()
            redis = Redis.configured()
            try:
                model = ChatGoogleGenerativeAI(model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
                                               api_key=os.environ["GEMINI_API_KEY"], temperature=0,
                                               max_retries=0, timeout=30)
            except (ValueError, TypeError):
                raise StoreUnavailable() from None
            client = self.headers.get("x-vercel-forwarded-for", "unknown").split(",", 1)[0].strip()
            result = HostedRuns(model, redis, os.getenv("VERCEL_PROJECT_PRODUCTION_URL") or host).advance(
                text, body.get("ticket"), client=client)
        except LimitReached:
            return self.reply(429, {"error": "This demo has reached its search limit. Please try later or use the saved samples."})
        except StoreUnavailable:
            return self.reply(503, {"error": "Live demo storage or data providers are not configured or temporarily unavailable."})
        except (ValueError, ModelError) as error:
            return self.reply(400, {"error": str(error)})
        except Exception:
            return self.reply(500, {"error": "The search could not finish. Start a new search."})
        return self.reply(200, result)

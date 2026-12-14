"""Short-lived serverless pause storage and public request budgets."""
import base64
from hashlib import sha256
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from langgraph.types import Command

from .brief import markdown
from .graph import build_graph, initial_state, memory_checkpointer
from .jobs import search_jobs


TTL = 30 * 60
MAX_IP_REQUESTS = 12
MAX_DAILY_REQUESTS = 60
BUDGET = """
local a = tonumber(redis.call('GET', KEYS[1]) or '0')
local b = tonumber(redis.call('GET', KEYS[2]) or '0')
if a >= tonumber(ARGV[1]) or b >= tonumber(ARGV[2]) then return 0 end
if redis.call('INCR', KEYS[1]) == 1 then redis.call('EXPIRE', KEYS[1], 3600) end
if redis.call('INCR', KEYS[2]) == 1 then redis.call('EXPIRE', KEYS[2], 86400) end
return 1
"""
TAKE = """
local value = redis.call('GET', KEYS[1])
if value then redis.call('DEL', KEYS[1]) end
return value
"""


class StoreUnavailable(Exception):
    pass


class LimitReached(Exception):
    pass


class Redis:
    def __init__(self, url, token):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".upstash.io") or not token:
            raise StoreUnavailable()
        self.url, self.token = url, token

    @classmethod
    def configured(cls):
        return cls(os.getenv("UPSTASH_REDIS_REST_URL") or os.getenv("KV_REST_API_URL", ""),
                   os.getenv("UPSTASH_REDIS_REST_TOKEN") or os.getenv("KV_REST_API_TOKEN", ""))

    def call(self, *command):
        request = Request(self.url, data=json.dumps(command).encode(),
                          headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=6) as response:
                data = json.load(response)
            if "error" in data or "result" not in data:
                raise ValueError
            return data["result"]
        except (OSError, ValueError, TypeError, KeyError):
            raise StoreUnavailable() from None


def encode_pair(pair):
    return pair[0], base64.b64encode(pair[1]).decode()


def decode_pair(pair):
    return pair[0], base64.b64decode(pair[1], validate=True)


def dump_pause(memory, thread_id):
    """Persist the trusted LangGraph saver records, not a pickled object."""
    checkpoints = [[ns, key, encode_pair(checkpoint), encode_pair(meta), parent]
                   for ns, by_id in memory.storage[thread_id].items()
                   for key, (checkpoint, meta, parent) in by_id.items()]
    writes = [[list(k), list(wk), tid, channel, encode_pair(value), path]
              for k, by_task in memory.writes.items() if k[0] == thread_id
              for wk, (tid, channel, value, path) in by_task.items()]
    blobs = [[list(k), encode_pair(v)] for k, v in memory.blobs.items() if k[0] == thread_id]
    return json.dumps([1, thread_id, checkpoints, writes, blobs], separators=(",", ":"))


def load_pause(memory, raw):
    version, thread_id, checkpoints, writes, blobs = json.loads(raw)
    if version != 1:
        raise ValueError("This saved question is no longer supported. Start a new search.")
    for ns, key, checkpoint, meta, parent in checkpoints:
        memory.storage[thread_id][ns][key] = decode_pair(checkpoint), decode_pair(meta), parent
    for k, wk, tid, channel, value, path in writes:
        memory.writes[tuple(k)][tuple(wk)] = tid, channel, decode_pair(value), path
    memory.blobs.update({tuple(k): decode_pair(v) for k, v in blobs})
    return thread_id


class HostedRuns:
    def __init__(self, model, redis, namespace, jobs_tool=search_jobs):
        self.model, self.redis, self.jobs_tool = model, redis, jobs_tool
        scope = sha256(namespace.encode()).hexdigest()[:16]
        self.prefix = "talent-scout:{scout-" + scope + "}:"

    def advance(self, text, ticket=None, *, client):
        memory = memory_checkpointer()
        if ticket is not None:
            try:
                if not isinstance(ticket, str) or UUID(ticket).hex != ticket:
                    raise ValueError
            except (ValueError, AttributeError):
                raise ValueError("Invalid clarification ticket.") from None

        client_key = self.prefix + "hour:" + sha256(client.encode()).hexdigest()
        allowed = self.redis.call("EVAL", BUDGET, 2, client_key, self.prefix + "daily",
                                  MAX_IP_REQUESTS, MAX_DAILY_REQUESTS)
        if allowed != 1:
            raise LimitReached()

        if ticket is None:
            thread_id, data = uuid4().hex, initial_state(text)
        else:
            raw = self.redis.call("EVAL", TAKE, 1, self.prefix + "pause:" + ticket)
            if raw is None:
                raise ValueError("This question has expired or was already answered. Start a new search.")
            thread_id, data = load_pause(memory, raw), Command(resume=text)
        graph = build_graph(self.model, self.jobs_tool, checkpointer=memory)
        result = graph.invoke(data, {"configurable": {"thread_id": thread_id}})
        if result.get("__interrupt__"):
            token = uuid4().hex
            if self.redis.call("SET", self.prefix + "pause:" + token, dump_pause(memory, thread_id),
                               "EX", TTL, "NX") != "OK":
                raise StoreUnavailable()
            return {"questions": result["__interrupt__"][0].value, "ticket": token}
        if "brief" not in result:
            raise ValueError(result["error"])
        brief = result["brief"]
        return {"brief": brief.model_dump(mode="json"), "markdown": markdown(brief)}

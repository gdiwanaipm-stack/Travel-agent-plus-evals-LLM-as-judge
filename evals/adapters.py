"""Target adapters: how the eval harness talks to a travel agent.

The harness never imports agent code directly. A target is any of:

  python:<module_path>:<factory>   e.g. python:agent/travel_agent.py:TravelAgent
      factory() returns an object with .send(str) -> str (one instance per conversation)
  http://... or https://...        POST {"session_id", "message"} -> {"reply"}

Any travel agent that fits one of these shapes can be evaluated with no code changes.
"""

import importlib.util
import json
import urllib.request
import uuid
from pathlib import Path


class PythonTarget:
    def __init__(self, spec: str):
        path, factory = spec.rsplit(":", 1)
        mod_spec = importlib.util.spec_from_file_location("eval_target", Path(path).resolve())
        module = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(module)
        self.factory = getattr(module, factory)
        self.name = spec

    def new_session(self):
        agent = self.factory()
        return agent.send, getattr(agent, "session_id", None)


class HttpTarget:
    def __init__(self, url: str):
        self.url = url
        self.name = url

    def new_session(self):
        session_id = uuid.uuid4().hex

        def send(message: str) -> str:
            body = json.dumps({"session_id": session_id, "message": message}).encode()
            req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as resp:
                return json.loads(resp.read())["reply"]

        return send, session_id


def load_target(target: str):
    if target.startswith(("http://", "https://")):
        return HttpTarget(target)
    if target.startswith("python:"):
        return PythonTarget(target[len("python:"):])
    raise ValueError(f"Unknown target {target!r}: use python:<path>:<factory> or an http(s) URL")

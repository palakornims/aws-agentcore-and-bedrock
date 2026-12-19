"""AgentCore Runtime agent: HTTP on :8080 with GET /ping and POST /invocations.

Behavior comes from system_prompt.md, test targets from test_targets.md, and skills from skills/*.md.
"""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from prompt_files import FILES  # generated from the markdown files by build_agent.py


def load_skill(text):
    """Split a skill file into its header fields (name, description, keywords) and its steps."""
    _, header, steps = text.split("---", 2)
    skill = {k.strip(): v.strip() for k, v in (line.split(":", 1) for line in header.strip().splitlines())}
    skill["steps"] = steps.strip()
    return skill


SKILLS = [load_skill(text) for name, text in FILES.items() if name.startswith("skills/")]
# What a real model would receive with every question.
SYSTEM_PROMPT = "\n\n".join(
    [FILES["system_prompt.md"], FILES["test_targets.md"]]
    + [f"# Skill: {s['name']}\n{s['description']}\n\n{s['steps']}" for s in SKILLS])

ANSWERS = {
    "who are you": "I am a senior QA automation engineer agent. I plan, run and report tests. My skills: "
                   + ", ".join(s["name"] for s in SKILLS) + ".",
    "agentcore": "AgentCore is an AWS service for running AI agents. This POC uses its Runtime, Gateway, Memory and Code Interpreter.",
    "lambda": "Your question came through API Gateway to a Lambda function, which called me.",
}

turns = 0  # process memory: should persist for the life of a runtime session


def answer(prompt):
    """Stand-in for a language model: keyword matching only. It runs no tests.

    To use a real model, replace this body with a call that sends SYSTEM_PROMPT and prompt.
    """
    text = prompt.lower()
    for skill in SKILLS:
        if any(k.strip() in text for k in skill["keywords"].split(",")):
            return f"[No model connected: showing the playbook, no test was run]\nSkill: {skill['name']}\n\n{skill['steps']}"
    return next((a for key, a in ANSWERS.items() if key in text), f"agent heard: {prompt}")


class Agent(BaseHTTPRequestHandler):
    def _reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._reply({"status": "Healthy"})

    def do_POST(self):
        global turns
        turns += 1
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._reply({"answer": answer(json.loads(raw or b"{}").get("prompt", "")), "turn": turns})


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Agent).serve_forever()

"""Local web page for the POC. Run with ./stack.sh web, then open http://127.0.0.1:8000

The browser talks only to this server, which signs each request and sends it to API Gateway.
"""
import json
import os
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import boto3
import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

PORT = 8000
PAGE = Path(__file__).with_name("web") / "index.html"
session = boto3.Session()


@lru_cache
def api_url():
    stack = session.client("cloudformation").describe_stacks(StackName="agentcore-poc")["Stacks"][0]
    api_id = next(o["OutputValue"] for o in stack["Outputs"] if o["OutputKey"] == "WebApiId")
    return session.client("apigatewayv2").get_api(ApiId=api_id)["ApiEndpoint"].rstrip("/") + "/ask"


def ask(question, session_id):
    """Returns (HTTP status, JSON text) from the Lambda backend."""
    body = json.dumps({"question": question, "sessionId": session_id})
    req = AWSRequest("POST", api_url(), data=body, headers={"content-type": "application/json"})
    SigV4Auth(session.get_credentials().get_frozen_credentials(), "execute-api", session.region_name).add_auth(req)
    resp = requests.post(req.url, data=body, headers=dict(req.headers.items()),
                         verify=os.environ["AWS_CA_BUNDLE"], timeout=40)
    return resp.status_code, resp.text


class Web(BaseHTTPRequestHandler):
    def send(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.send(200, "text/html; charset=utf-8", PAGE.read_bytes())
        else:
            self.send(404, "text/plain", b"Not found")

    def do_POST(self):
        # Only this page may post: other websites cannot send JSON here or fake the Host header.
        local = self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
        if self.path != "/ask" or not local or self.headers.get("Content-Type") != "application/json":
            return self.send(403, "application/json", b'{"error": "Not allowed."}')
        try:
            data = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)))
            status, body = ask(data["question"], data["sessionId"])
        except (ValueError, KeyError, TypeError):
            status, body = 400, '{"error": "Send JSON with question and sessionId."}'
        except Exception as exc:
            print("backend error:", repr(exc))
            status, body = 502, '{"error": "The backend did not answer. Is the stack deployed?"}'
        self.send(status, "application/json", body.encode())


if __name__ == "__main__":
    print("Backend:", api_url())
    print(f"Open http://127.0.0.1:{PORT}  (Ctrl+C to stop)", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Web).serve_forever()
    except KeyboardInterrupt:
        pass

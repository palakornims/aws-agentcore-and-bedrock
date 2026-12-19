"""Use the resources deployed by poc-stack.yaml. Run with ./stack.sh test"""
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import boto3
import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from poc import wait
from web import ask

session = boto3.Session()
data = session.client("bedrock-agentcore")
stack = session.client("cloudformation").describe_stacks(StackName="agentcore-poc")["Stacks"][0]
out = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
gateway_url = session.client("bedrock-agentcore-control").get_gateway(gatewayIdentifier=out["GatewayId"])["gatewayUrl"]


def mcp(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    req = AWSRequest("POST", gateway_url, data=body, headers={
        "content-type": "application/json", "accept": "application/json, text/event-stream"})
    SigV4Auth(session.get_credentials().get_frozen_credentials(),
              "bedrock-agentcore", session.region_name).add_auth(req)
    resp = requests.post(req.url, data=body, headers=dict(req.headers.items()),
                         verify=os.environ["AWS_CA_BUNDLE"], timeout=60)
    resp.raise_for_status()
    text = resp.text.strip()
    if not text.startswith("{"):
        text = [line[5:] for line in text.splitlines() if line.startswith("data:")][-1]
    return json.loads(text)["result"]


# Runtime
reply = json.loads(data.invoke_agent_runtime(
    agentRuntimeArn=out["RuntimeArn"], runtimeSessionId=f"{uuid.uuid4()}", contentType="application/json",
    accept="application/json", payload=b'{"prompt": "hello"}')["response"].read())
assert "hello" in reply["answer"], reply
print("runtime  PASS", reply)

# Web backend: API Gateway -> Lambda -> Runtime
status, body = ask("what is lambda?", str(uuid.uuid4()))
assert status == 200 and "API Gateway" in json.loads(body)["answer"], (status, body)
status, _ = ask("", str(uuid.uuid4()))
assert status == 400, status
# The skill text in the answer must be the local markdown file's text
steps = Path(__file__).with_name("agent").joinpath("skills/test-planning.md").read_text().split("---", 2)[2].strip()
status, skill = ask("write a test plan", str(uuid.uuid4()))
assert status == 200 and steps in json.loads(skill)["answer"], (status, skill)
print("skills   PASS test-planning.md reached the agent")
print("web api  PASS", json.loads(body)["answer"])

# Gateway and Lambda
result = mcp("tools/call", {"name": "weather___getWeather", "arguments": {"city": "Bangkok"}})
assert json.loads(result["content"][0]["text"]) == {"city": "Bangkok", "tempC": 31}, result
print("gateway  PASS", result["content"][0]["text"])

# Memory: a new actor each run, so an earlier run's record cannot satisfy the check
actor, word = f"user-{uuid.uuid4().hex[:8]}", uuid.uuid4().hex[:8]
data.create_event(memoryId=out["MemoryId"], actorId=actor, sessionId="s1", eventTimestamp=datetime.now(timezone.utc),
                  payload=[{"conversational": {"role": "USER", "content": {"text": f"My project codename is {word}."}}}])
records = wait(lambda: data.retrieve_memory_records(
    memoryId=out["MemoryId"], namespace=f"/facts/{actor}",
    searchCriteria={"searchQuery": "project codename", "topK": 3})["memoryRecordSummaries"], bool, "memory record")
assert word in json.dumps(records[0]["content"]), records
print("memory   PASS", f"found codename {word}")

# Code Interpreter
ci = {"codeInterpreterIdentifier": out["CodeInterpreterId"]}
ci["sessionId"] = data.start_code_interpreter_session(**ci)["sessionId"]
try:
    stream = data.invoke_code_interpreter(**ci, name="executeCode", arguments={
        "language": "python", "code": "print(sum(i*i for i in range(10)))"})["stream"]
    text = json.dumps([e["result"] for e in stream if "result" in e])
    assert "285" in text, text
    print("code     PASS 285")
finally:
    data.stop_code_interpreter_session(**ci)

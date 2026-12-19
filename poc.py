"""AgentCore POC against AWS Emulator. Usage: python poc.py [runtime gateway memory code]"""
import io
import json
import os
import sys
import time
import traceback
import uuid
import zipfile
from datetime import datetime, timezone

import boto3
import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from build_agent import build

session = boto3.Session()
REGION = session.region_name
RUN = uuid.uuid4().hex[:8]
control = session.client("bedrock-agentcore-control")
data = session.client("bedrock-agentcore")
iam, s3, lam = (session.client(n) for n in ("iam", "s3", "lambda"))


def wait(read, done, what, timeout=90):
    deadline = time.monotonic() + timeout
    while True:
        value = read()
        if done(value):
            return value
        if time.monotonic() > deadline:
            raise TimeoutError(f"{what}: last value {value!r}")
        time.sleep(0.5)


def ready(read, what, good="READY"):
    def done(r):
        if "FAILED" in r["status"] or "UNSUCCESSFUL" in r["status"]:
            raise RuntimeError(f"{what}: {r['status']} {r.get('failureReason') or r.get('statusReasons')}")
        return r["status"] == good
    return wait(read, done, what)


def zip_of(name, source):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, source)
    return buf.getvalue()


def role(name, service, actions):
    name = f"poc-{name}-{RUN}"
    trust = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}]}
    arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
    iam.put_role_policy(RoleName=name, PolicyName="poc", PolicyDocument=json.dumps({
        "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": actions, "Resource": "*"}]}))
    return arn


def demo_runtime():
    """Deploy the agent folder from S3 and chat with it in two sessions."""
    bucket = f"poc-agent-{RUN}"
    s3.create_bucket(Bucket=bucket)
    s3.put_object(Bucket=bucket, Key="agent.zip",
                  Body=build()[1])
    rt = control.create_agent_runtime(
        agentRuntimeName=f"poc_{RUN}",
        agentRuntimeArtifact={"codeConfiguration": {
            "code": {"s3": {"bucket": bucket, "prefix": "agent.zip"}},
            "runtime": "PYTHON_3_13", "entryPoint": ["agent.py"]}},
        roleArn=role("runtime", "bedrock-agentcore.amazonaws.com", ["s3:GetObject", "logs:*"]),
        networkConfiguration={"networkMode": "PUBLIC"})
    ready(lambda: control.get_agent_runtime(agentRuntimeId=rt["agentRuntimeId"]), "runtime")
    print("  deployed", rt["agentRuntimeArn"])

    def ask(sid, prompt):
        r = data.invoke_agent_runtime(agentRuntimeArn=rt["agentRuntimeArn"], runtimeSessionId=sid,
                                      contentType="application/json", accept="application/json",
                                      payload=json.dumps({"prompt": prompt}).encode())
        raw = r["response"].read()
        print("  raw reply:", raw[:300])
        return json.loads(raw)

    a, b = uuid.uuid4().hex + "-a", uuid.uuid4().hex + "-b"
    replies = [ask(a, "hello"), ask(a, "again"), ask(b, "new session")]
    assert replies[0].get("answer") == "agent heard: hello", "agent code did not produce the reply"
    turns = [r["turn"] for r in replies]
    if turns == [1, 1, 1]:
        return "session process memory is not kept between invokes (real AWS gives turns 1, 2, 1)"
    assert turns == [1, 2, 1], f"unexpected turns {turns}"


def demo_gateway():
    """Expose a Lambda function as an MCP tool and call it."""
    src = "def handler(event, context):\n    return {'city': event['city'], 'tempC': 31}\n"
    fn = lam.create_function(FunctionName=f"poc-weather-{RUN}", Runtime="python3.13", Handler="tool.handler",
                             Role=role("lambda", "lambda.amazonaws.com", ["logs:*"]),
                             Code={"ZipFile": zip_of("tool.py", src)}, Timeout=30)["FunctionArn"]
    wait(lambda: lam.get_function_configuration(FunctionName=fn)["State"], lambda s: s == "Active", "lambda")
    gw = control.create_gateway(name=f"poc-gw-{RUN}", authorizerType="AWS_IAM",
                                roleArn=role("gateway", "bedrock-agentcore.amazonaws.com", ["lambda:InvokeFunction"]))
    gid = gw["gatewayId"]
    ready(lambda: control.get_gateway(gatewayIdentifier=gid), "gateway")
    tid = control.create_gateway_target(
        gatewayIdentifier=gid, name="weather",
        targetConfiguration={"mcp": {"lambda": {"lambdaArn": fn, "toolSchema": {"inlinePayload": [{
            "name": "getWeather", "description": "Current weather for a city",
            "inputSchema": {"type": "object", "required": ["city"],
                            "properties": {"city": {"type": "string"}}}}]}}}},
        credentialProviderConfigurations=[{"credentialProviderType": "GATEWAY_IAM_ROLE"}])["targetId"]
    ready(lambda: control.get_gateway_target(gatewayIdentifier=gid, targetId=tid), "target")
    print("  gatewayUrl", gw["gatewayUrl"])

    def mcp(method, params):
        url = gw["gatewayUrl"].rstrip("/")
        url = url if url.endswith("/mcp") else url + "/mcp"
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        req = AWSRequest("POST", url, data=body, headers={
            "content-type": "application/json", "accept": "application/json, text/event-stream"})
        SigV4Auth(session.get_credentials().get_frozen_credentials(), "bedrock-agentcore", REGION).add_auth(req)
        resp = requests.post(url, data=body, headers=dict(req.headers.items()),
                             verify=os.environ["AWS_CA_BUNDLE"], timeout=60)
        resp.raise_for_status()
        text = resp.text.strip()
        if not text.startswith("{"):
            text = [l[5:] for l in text.splitlines() if l.startswith("data:")][-1]
        return json.loads(text)

    print("  tools:", [t["name"] for t in mcp("tools/list", {})["result"]["tools"]])
    reply = mcp("tools/call", {"name": "weather___getWeather", "arguments": {"city": "Bangkok"}})
    print("  tools/call:", reply)
    assert json.loads(reply["result"]["content"][0]["text"]) == {"city": "Bangkok", "tempC": 31}


def demo_memory():
    """Short-term events, then a long-term record extracted from them."""
    mid = control.create_memory(
        name=f"poc_{RUN}", eventExpiryDuration=7,
        memoryExecutionRoleArn=role("memory", "bedrock-agentcore.amazonaws.com", ["bedrock:InvokeModel"]),
        memoryStrategies=[{"semanticMemoryStrategy": {
            "name": "facts", "namespaceTemplates": ["/facts/{actorId}"]}}])["memory"]["id"]
    ready(lambda: control.get_memory(memoryId=mid)["memory"], "memory", "ACTIVE")
    fact = f"My favourite project codename is quetzal-{RUN}. Remember this fact."
    data.create_event(memoryId=mid, actorId="alice", sessionId="s1", eventTimestamp=datetime.now(timezone.utc),
                      payload=[{"conversational": {"role": "USER", "content": {"text": fact}}}])
    events = data.list_events(memoryId=mid, actorId="alice", sessionId="s1", includePayloads=True)["events"]
    assert events[0]["payload"][0]["conversational"]["content"]["text"] == fact
    print("  short-term: event stored and read back")
    found = wait(lambda: data.retrieve_memory_records(
        memoryId=mid, namespace="/facts/alice",
        searchCriteria={"searchQuery": "project codename", "topK": 3})["memoryRecordSummaries"],
        bool, "long-term extraction")
    print("  long-term:", found[0]["content"])
    assert f"quetzal-{RUN}" in json.dumps(found[0]["content"])


def demo_code():
    """Run Python in the managed code interpreter."""
    ident = "aws.codeinterpreter.v1"
    sid = data.start_code_interpreter_session(codeInterpreterIdentifier=ident)["sessionId"]
    try:
        stream = data.invoke_code_interpreter(
            codeInterpreterIdentifier=ident, sessionId=sid, name="executeCode",
            arguments={"language": "python", "code": "print(sum(i*i for i in range(10)))"})["stream"]
        results = [e["result"] for e in stream if "result" in e]
        print("  result:", results)
        assert not any(r.get("isError") for r in results) and "285" in json.dumps(results)
    finally:
        data.stop_code_interpreter_session(codeInterpreterIdentifier=ident, sessionId=sid)


DEMOS = {"runtime": demo_runtime, "gateway": demo_gateway, "memory": demo_memory, "code": demo_code}

if __name__ == "__main__":
    # Refuse to run against real AWS.
    account = session.client("sts").get_caller_identity()["Account"]
    if account != "000000000000":
        sys.exit(f"Not the emulator (account {account}); source ~/.aws/emulator/9297.env first.")
    outcome = {}
    for name in sys.argv[1:] or DEMOS:
        print(f"\n== {name}: {DEMOS[name].__doc__}")
        start = time.monotonic()
        try:
            gap = DEMOS[name]()  # a demo returns a description of any known emulator gap it hit
            outcome[name] = f"PASS WITH GAP: {gap}" if gap else "PASS"
        except Exception:
            traceback.print_exc(file=sys.stdout)
            outcome[name] = "FAIL"
        print(f"  {outcome[name]} in {time.monotonic() - start:.1f}s")
    print("\nSummary:", *(f"  {k}: {v}" for k, v in outcome.items()), sep="\n")
    sys.exit("FAIL" in outcome.values())

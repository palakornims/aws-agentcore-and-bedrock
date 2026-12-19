# QA Agent on real AWS: implementation plan

Status: plan only, nothing deployed. Builds on the POC in [POC.md](POC.md). A first version of
this design was written and passed local tests on 2026-12-19, then removed before deployment;
section 9 lists what is known to work and what is still unproven.

## 1. Target architecture

```
User / CI ──> Trigger (CLI, chat page, CI job, schedule)
                 │ InvokeAgentRuntime {task, target}
                 ▼
         AgentCore Runtime: QA agent (Python 3.13, arm64)        one microVM per session
           ├─> Amazon Bedrock Converse (Ergo, or a Claude model)
           ├─> AgentCore Browser (managed Chrome over a signed CDP WebSocket)
           │       └─> app under test (staging URL reachable from AWS)
           ├─> AgentCore Memory (optional: past runs, known issues)
           ├─> AgentCore Gateway (optional: API tools, test data setup, ticketing)
           └─> S3: reports/<run>/report.md, screenshots/, status.json
                 │
                 ▼
         Notification (SNS/Slack) + report link; optional bug tickets
```

Everything is created with one CloudFormation (or CDK) stack.

## 2. What changes from the POC

| POC (`agent/qa_agent.py`) | Real implementation |
|---|---|
| Command-line script | HTTP server on port 8080: `POST /invocations` starts a run and answers at once with a run ID; `GET /ping` returns `HealthyBusy` while running (otherwise sessions can stop after ~15 min idle). The `bedrock-agentcore` SDK can provide this wrapper |
| Playwright MCP on the Mac | AgentCore Browser (`aws.browser.v1`): `StartBrowserSession`, then Chrome DevTools Protocol over the returned `automationStream` WebSocket, signed with SigV4 (service `bedrock-agentcore`). Alternative: Playwright connected over CDP to the same endpoint |
| App on `127.0.0.1` | A staging URL reachable from AWS (public, or private through a VPC-mode runtime) |
| Local `reports/` folder | S3, plus `status.json` updated during the run |
| `aws login` | The runtime's IAM execution role |
| `model_config.json` | Environment variables on the runtime (MODEL_ID, MAX_STEPS, MAX_TOKENS, TARGET_URL, REPORT_BUCKET) |
| macOS venv | Zip with dependencies built for Linux arm64 (≤250 MB zipped), or a container image in ECR |
| Markdown read from disk | Same files, packaged into the zip (or read from S3 for edits without redeploys) |

Unchanged: the persona, skills and test targets; the Converse loop; the guards (allowed origins,
blocked tools, step cap, report at the cap); the report format and screenshots.

## 3. AWS resources

| Resource | Purpose | Notes |
|---|---|---|
| `AWS::S3::Bucket` | Agent code (`code/`) and reports (`reports/`) | Block public access, encryption, TLS-only policy, 30-day expiry on reports |
| `AWS::BedrockAgentCore::Runtime` | The agent | `CodeConfiguration` (S3 zip, `PYTHON_3_13`, entry point `main.py`), `NetworkMode` PUBLIC or VPC, `ProtocolConfiguration: HTTP`, `LifecycleConfiguration` (idle 900 s, max lifetime up to 8 h), `EnvironmentVariables` |
| `AWS::IAM::Role` (runtime) | Execution role | Trust `bedrock-agentcore.amazonaws.com` with `aws:SourceAccount` / `aws:SourceArn` conditions |
| `AWS::BedrockAgentCore::Memory` | Optional | Remember flaky tests and known bugs across runs |
| `AWS::BedrockAgentCore::Gateway` + targets | Optional | API tools: reset test data, create tickets, call app APIs |
| SNS topic / EventBridge rule | Optional | Notify when a report is ready; scheduled regression runs |
| Test app | Only for demos | The POC's login app ported to Lambda + Function URL + DynamoDB; real projects use their staging environment |

### Runtime role permissions (least privilege)

- `s3:GetObject` on `code/*`; `s3:PutObject` on `reports/*`
- `bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream` on the chosen inference profile
  and its foundation model ARNs (include the Region-less `arn:aws:bedrock:::foundation-model/...` form)
- `bedrock-agentcore:StartBrowserSession`, `StopBrowserSession`, `GetBrowserSession`,
  `ConnectBrowserAutomationStream`, `UpdateBrowserStream` on `arn:aws:bedrock-agentcore:<region>:aws:browser/*`
- CloudWatch Logs under `/aws/bedrock-agentcore/runtimes/*`, X-Ray, `cloudwatch:PutMetricData`
  limited to namespace `bedrock-agentcore`
- Workload access token actions on the default workload identity directory

### Caller permissions

- Deployer: CloudFormation, IAM (role creation), S3, AgentCore control plane (and Lambda/DynamoDB if
  the demo app is included). The POC's developer user cannot deploy.
- Test runner: `bedrock-agentcore:InvokeAgentRuntime` on the runtime, `s3:GetObject` and
  `s3:ListBucket` on `reports/`.

## 4. Agent code layout

```
cloud/
├── template.yaml          the stack
├── build.py               builds the arm64 zip; embeds agent/*.md as prompt_files.py
├── agent/
│   ├── main.py            HTTP server, run thread, Converse loop, guards, report, S3 writer
│   └── browser.py         AgentCore Browser session + CDP tools
├── test_targets.md        criteria with {TARGET_URL} filled in at runtime
cloud.sh                   deploy | run | delete
cloud_run.py               invoke, poll status.json, download the report
```

Browser tools offered to the model (CDP-based, matching the POC's set): `browser_navigate`,
`browser_snapshot` (elements with refs), `browser_click`, `browser_fill`, `browser_press_key`,
`browser_evaluate`, `browser_take_screenshot`.

Dependencies: `boto3`, `websockets` (or `playwright`), built with
`uv pip install --target ... --python-platform aarch64-manylinux2014 --python-version 3.13 --only-binary :all:`.
The POC build was 18.8 MB.

## 5. Deployment steps

1. Admin signs in on its own profile: `aws login --profile admin`.
2. First deploy creates the bucket and roles (empty code-key parameter).
3. Build the zip, upload to `s3://<bucket>/code/agent-<hash>.zip`.
4. Second deploy passes the code key; the runtime is created or updated.
5. Run: `cloud_run.py "<task>"` → `InvokeAgentRuntime` with a new `runtimeSessionId` (≥33 chars)
   → poll `status.json` → download `reports/<run>/`.
6. `./cloud.sh delete` empties the bucket and deletes the stack.

Later: move to CDK or a CI pipeline (build on every change to `agent/`, deploy to a test account first).

## 6. Scaling: many tests in parallel

- Deploy the agent **once**. Each `InvokeAgentRuntime` with a different `runtimeSessionId` gets
  its own isolated microVM, so 50 parallel tests are 50 invocations of one runtime, not 50 runtimes.
- Each run starts its own AgentCore Browser session.
- Split work by test suite or criterion; give each run its own test accounts so runs do not
  interfere (for example the lockout test).
- Check service quotas first: concurrent runtime sessions, concurrent browser sessions, and Bedrock
  tokens per minute for the model. Request increases before large runs.
- An orchestrator (Step Functions Map state, or a small Lambda) can fan out and merge the reports.

## 7. Security and operations

- **Scope**: keep the allowed-origins guard in code and keep `test_targets.md` as the single list of
  allowed apps. QA only, never security testing.
- **Network**: test staging, not production. For private apps, use a VPC-mode runtime and
  browser, not a public URL. If a public demo app is used, delete it after the demo.
- **Data**: fake test accounts only; store any real test credentials in Secrets Manager or
  AgentCore Identity, never in prompts or markdown.
- **Prompt injection**: the system prompt tells the agent to ignore instructions in pages; the
  code guards (origins, blocked tools, step cap) enforce the limits regardless of the model.
- **Cost controls**: `MAX_STEPS`, `MAX_TOKENS`, runtime max lifetime, browser session timeout,
  AWS Budgets alert, report expiry.
- **Observability**: runtime logs in CloudWatch Logs, traces in X-Ray, Bedrock metrics in
  `AWS/Bedrock`, `status.json` per run. Turn on Bedrock invocation logging only if prompts may be
  stored (they can contain page content).
- **Models**: Ergo rejects explicit `cachePoint`; rely on implicit caching. Ergo is text-only, so
  screenshots are evidence only; switch to a vision-capable model if the agent should judge visuals.

## 8. Cost estimate (rough)

| Item | Per test run (~30–80 model calls, ~5 min) |
|---|---|
| Bedrock Ergo tokens | ~$0.03–0.10 (POC run: $0.035 with implicit caching) |
| AgentCore Runtime | Billed for CPU and memory while active; a few minutes per run |
| AgentCore Browser | Billed per session time; a few minutes per run |
| S3, CloudWatch, Lambda/DynamoDB demo app | Pennies |

Check current AgentCore and Bedrock pricing before committing; estimate under $1 per run for the POC scale.

## 9. Known risks and open items

Verified locally with the removed first version:
- template passed `cfn-lint`; the arm64 zip built correctly;
- the HTTP contract (`/ping` Healthy/HealthyBusy, 400 on bad input, 409 on a second run in a session);
- the CDP browser tools against local Chrome (login, reset hook, origin guard, screenshots, report).

Unproven until deployed on real AWS:
- AgentCore accepting the direct-code zip and starting `main.py`;
- the SigV4-signed WebSocket to AgentCore Browser;
- the exact IAM resource ARNs for the managed browser;
- Lambda Function URL permissions for the demo app;
- Ergo quality on the full nine criteria (the POC run stopped at test 4 on the old step cap).

Decisions to make:
- which staging apps to test, and whether they are public or need VPC mode;
- model choice per run (Ergo for cost, a Claude model for harder flows or visual checks);
- how runs are triggered (CLI, CI on deploy, nightly schedule) and where results go (S3 only,
  Slack, tickets);
- whether to adopt Playwright on AgentCore Browser instead of the minimal CDP driver.

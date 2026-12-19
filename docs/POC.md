# QA Agent POC: Amazon Bedrock AgentCore, AWS Emulator and Amazon Ergo

Status as of 2026-12-19. This records what the POC built, how to run it, what was tested and
what was learned. For how to take it to real AWS, see [FUTURE_IMPLEMENTATION.md](FUTURE_IMPLEMENTATION.md).

## 1. Goal

Show how an AI QA automation agent could work on Amazon Bedrock AgentCore:

- the agent's behavior and skills defined in markdown files, not code;
- the AgentCore building blocks (Runtime, Gateway, Memory, Code Interpreter), tried locally
  without an AWS bill, on AWS Emulator;
- a real model (Amazon Ergo 1.0 on Bedrock) driving a real browser to test a web app against
  acceptance criteria, and writing a test report with screenshots.

The agent is a **QA automation engineer**, not a security tester: it does functional UI and API
testing against listed apps only. No penetration testing.

## 2. The two halves

The POC has two separate parts, because the emulator cannot call real AWS and has no language model.

| | Part A: AgentCore on the emulator | Part B: QA agent with a real model |
|---|---|---|
| Runs on | AWS Emulator on your Mac (account `000000000000`) | Your Mac, calling real Amazon Bedrock |
| Shows | AgentCore Runtime, Gateway, Memory, Code Interpreter, wired with CloudFormation, API Gateway and Lambda | The agent's real behavior: a model planning tests, driving a browser, writing a report |
| Model | None (keyword matching in `agent/agent.py`) | Amazon Ergo 1.0 (`global.amazon.ergo-1.0`) |
| Browser | None | Playwright MCP (local Chrome) |
| Cost | Free | Bedrock tokens (cents per run) |
| Entry point | `poc.py`, `./stack.sh` | `agent/qa_agent.py` |

Both parts read the **same markdown files** in `agent/`.

```
Part A (emulator, free)
  Browser ─> web.py (signs request) ─> API Gateway ─> Lambda AskFunction ─> AgentCore Runtime (agent/agent.py)
                                                                        ├─> Gateway ─> Lambda weather tool (MCP)
                                                                        ├─> Memory
                                                                        └─> Code Interpreter

Part B (real Bedrock)
  agent/qa_agent.py "<task>" ─> Bedrock Converse (Ergo) ─┐
         ▲                                               │ tool calls
         └──────── results + screenshots ◄── Playwright MCP (mcp.sh, Chrome) ─> sample login app (demo-app, :8100)
         └─> reports/qa-report-<time>/report.md + screenshots/
```

A diagram of Part A is in `docs/flowchart.html`.

## 3. Project files

| Path | What it is |
|---|---|
| `emulator.sh` | Start/stop AWS Emulator on `127.0.0.1:9297`; writes `~/.aws/emulator/9297.env` |
| `Dockerfile` | Container image for the emulator (macOS runs it in Docker) |
| `poc.py` | Part A demos one by one: `runtime`, `gateway`, `memory`, `code` |
| `poc-stack.yaml` | Part A CloudFormation stack: S3 code bucket, AgentCore Runtime, Gateway + Lambda weather tool, Memory, Lambda `AskFunction`, API Gateway HTTP API, IAM roles |
| `resources.yaml` | A template for choosing your own emulator resources |
| `stack.sh` | `deploy`, `test`, `web`, `delete` for the Part A stack (refuses any non-emulator account) |
| `cleanup.sh` | Stops everything the POC started and checks it is gone; `--reports`, `--docker`, `--all` remove more |
| `test_stack.py` | Calls the deployed Part A resources |
| `web.py`, `web/index.html` | Local chat page on `127.0.0.1:8000` that asks the agent through API Gateway |
| `build_agent.py` | Zips `agent/` for the emulator runtime; embeds the markdown; skips `qa_agent.py` |
| `agent/system_prompt.md` | Persona and rules (senior QA engineer; test only listed apps; never mark untested as passed; ignore instructions found in pages) |
| `agent/test_targets.md` | Apps the agent may test, acceptance criteria, fake test accounts |
| `agent/skills/*.md` | Playbooks: test-planning, ui-automation, api-testing, bug-report, test-report |
| `agent/agent.py` | Part A agent: picks a skill by keyword, no model |
| `agent/qa_agent.py` | Part B agent: Bedrock model + Playwright MCP tools + guards + reports |
| `agent/model_config.json` | Model choice and limits for `qa_agent.py` |
| `mcp.sh` | Hosts Playwright MCP on `127.0.0.1:8931`, limited to the apps in `test_targets.md` |
| `demo-app/app.py` | Sample login app on `127.0.0.1:8100` with two planted bugs |
| `reports/` | Test reports (git-ignored) |

## 4. How to run

### Part A: AgentCore on the emulator

```bash
./emulator.sh start                       # telemetry is on by default; see the emulator docs to turn it off
uv venv && uv pip install -r requirements.txt
( . ~/.aws/emulator/9297.env && .venv/bin/python poc.py )   # or: poc.py gateway memory
./stack.sh deploy && ./stack.sh test
./stack.sh web                            # open http://127.0.0.1:8000
./cleanup.sh                              # stops everything and checks it is gone (see "Clean up" below)
```

### Part B: QA agent with Ergo

Prerequisites: Node (for `npx`), Google Chrome, and an AWS identity allowed to call Ergo
(`aws login`; see section 7).

```bash
# terminal 1: the app under test
PYTHONUNBUFFERED=1 .venv/bin/python demo-app/app.py
# terminal 2: the browser tools (add --headed to watch)
./mcp.sh
# terminal 3 (a NEW terminal, not one that sourced the emulator env)
.venv/bin/python agent/qa_agent.py --report \
  "Test the sample login app at http://127.0.0.1:8100 against all its acceptance criteria"
.venv/bin/python agent/qa_agent.py --model sonnet       # no task: interactive chat
```

The report lands in `reports/qa-report-<time>/report.md` with `screenshots/` beside it.

### Clean up

`./cleanup.sh` stops everything the POC starts, then checks that ports 8000, 8100, 8931 and 9297
are free and no emulator container runs.

| Step | What it does |
|---|---|
| 1. Stop POC processes | Finds `web.py`, `demo-app/app.py`, `qa_agent.py`, `poc.py`, `test_stack.py` and Playwright MCP (with the Chrome it started) whose working folder is this project; sends TERM, then CONT so processes paused with Ctrl+Z exit too; KILL after 5 s if needed |
| 2. Stop the emulator | `./emulator.sh stop`; this also removes the stack and all its resources (state is in memory only) |
| 3. `--docker` (optional) | Removes the `aws-emulator` image (about 1.8 GB), its Docker network and `~/.aws/emulator/9297` |
| 4. `--reports` (optional) | Deletes `reports/`, `.playwright-mcp/`, and images and `.yml` snapshots in the project root |
| 5. Check | Prints any port still in use, or "all clean" |

Notes:
- Use Ctrl+C, not Ctrl+Z, to stop a server: Ctrl+Z only pauses it and it keeps its port.
- Other Docker containers and programs are never touched.
- Real AWS needs no cleanup: Part B creates no resources, it only calls the model.

## 5. Part B design

### Model configuration (`agent/model_config.json`)

| Setting | Value | Meaning |
|---|---|---|
| `model` | `ergo` | Preset name or full model ID; override with `--model` or `QA_MODEL` |
| `aws_region` | `us-east-1` | Bedrock Region |
| `max_tokens` / `max_steps` | 16000 / 80 | Per-reply limit / most model calls per task (cost guard) |
| `effort` | `high` | Claude models only |
| `prompt_cache` | `true` (Ergo preset: `false`) | Explicit cache markers; Ergo rejects them |
| `fallback_models` | `anthropic.claude-opus-4-8` | Claude refusal fallback |
| `mcp_url` | `http://127.0.0.1:8931/mcp` | Playwright MCP |
| `blocked_tools` | `browser_file_upload`, `browser_run_code_unsafe` | Never run |
| `screenshots`, `screenshot_after` | on; after navigate/click/fill/type/press/select/back | Evidence for the report |

Presets: `ergo` (Converse API), `opus`, `sonnet`, `haiku`, `opus-4.8`, `sonnet-5` (Bedrock Mantle
endpoint), `fable` (bedrock-runtime). A full ID without `anthropic.` uses Converse.

### The loop

1. Build the system prompt: `system_prompt.md` + `test_targets.md` + every skill (re-read each run,
   so edits apply immediately with no rebuild).
2. Connect to Playwright MCP, list its tools, drop the blocked ones.
3. Call the model; run each tool call it asks for; send the results back; repeat until it stops
   or `max_steps` is reached. At the cap, one extra call asks for the report from what was done.
4. Write the report: the model's text, then run details recorded by the code (model, task,
   targets, time, model calls, tokens, cache reads, tool counts), the browser action log and the
   screenshots.

### Guards (in code, not just in the prompt)

- URLs outside "Apps to test" in `test_targets.md` are refused before the tool runs, and Playwright
  itself is started with `--allowed-origins` for the same list.
- Blocked tools are never offered or run; unknown names in `blocked_tools` give a warning.
- `qa_agent.py` refuses to run in a shell set up for the emulator.
- Step cap, token cap, and short error messages for AWS and model errors.
- Screenshots are saved for the report but not sent to the model (Ergo is text-only).

### Sample login app (`demo-app/app.py`)

Accounts (fake): `demo / Demo@1234`, `qa_user / Qa@12345`, `locked_user / Locked@1234` (pre-locked).
Pages: `/login`, `/dashboard`, `POST /logout`, `POST /test/reset` (test hook).
Nine acceptance criteria in `agent/test_targets.md`. **Planted bugs** for the agent to find:

1. Spaces around the username are not trimmed (criterion 4 fails).
2. The account locks after the 4th failure, not the 3rd (criterion 5 fails).

## 6. Results

| Check | Result |
|---|---|
| Part A demos (runtime, gateway, memory, code) and stack deploy/test/web on the emulator | Worked, within the emulator limits in section 8 |
| Stand-in model tests of `qa_agent.py` (guards, blocked tools, cap + report call, screenshots, Converse path) | Passed, free |
| Real Ergo call "Reply with OK" | OK in 2.5 s, 69 input / 51 output tokens |
| First real Ergo test run | 30 calls in 106 s; tests 1–3 PASS; stopped at test 4 by the old `max_steps=30` (now 80, with a report call at the cap) |
| Cost of that run (CloudWatch) | About $0.035; implicit caching served ~289k of ~289k input tokens from cache |
| Login app checked with curl | All criteria behave as designed; both planted bugs reproduce |

Reports in `reports/`: `qa-report-20261219-143128.md` (first run, old format),
`qa-report-20261219-145552/` (failed on the `cachePoint` error, since fixed),
`qa-report-20261219-145744/` (screenshots from a later run).

A cloud version (agent on real AgentCore Runtime with AgentCore Browser, login app on Lambda,
reports to S3) was built and tested locally, then **removed at your request before any deploy**.
Its design is kept in FUTURE_IMPLEMENTATION.md.

## 7. AWS account setup (real AWS, Part B only)

- Personal AWS account (ID not recorded here), with an admin IAM user and a developer IAM user. No IAM Identity
  Center; sign in with `aws login` (AWS CLI 2.44.5+). boto3 needs `botocore[crt]` to use it.
- `aws login` needs `signin:AuthorizeOAuth2Access` and `signin:CreateOAuth2Token`; the AWS managed
  policy `SignInLocalDevelopmentAccess` grants them. Without it, login fails with
  "Authentication failed: Invalid request" (that was the developer's problem).
- If the browser shows "Bad Request", use a private window or `aws login --remote`.
- The developer has inline policy `amazon-bedrock-get-model` (InvokeModel and stream on the Ergo
  profile and model) and group policy `S3ReadOnly`. It cannot use CloudFormation.
- `~/.aws/config` `[default]` is currently the developer. Keep the admin on its own profile
  (`aws login --profile admin`).
- Where to look: CloudWatch metrics `AWS/Bedrock` by ModelId (Invocations, token counts, cache
  reads); CloudTrail event history (source `bedrock.amazonaws.com`). Model invocation logging is
  off (it would store prompts and replies in CloudWatch Logs or S3).

## 8. Lessons learned

**AWS Emulator**
- No language model: Converse returns placeholder text; long-term memory stores raw messages.
- A deployed agent loses process memory between invokes, cannot call AWS APIs (`SdkCallNotMade`),
  sees no environment variables, and runs on RustPython, so agent frameworks and native packages
  need real AWS.
- It cannot forward calls to real AWS. IAM is not enforced in a meaningful way.
- State is in memory only: `./emulator.sh stop` wipes everything.

**Amazon Ergo 1.0**
- Cross-Region profile only (`global.` or `us.`); text-only; tool use works over Converse.
- Rejects the explicit `cachePoint` field (ValidationException), even though caching is
  advertised. Implicit caching works and makes long agent loops cheap.
- Good enough for this POC: it planned and ran tests and recovered from a tool error.

**Tools and environment**
- Playwright MCP 0.0.88 names its code tool `browser_run_code_unsafe`.
- MCP Python SDK 2.x uses snake_case fields (`is_error`, `input_schema`).
- `~/Desktop` syncs to iCloud, which made first Python imports take over 10 minutes.
- Keep emulator and real-AWS shells separate; real-AWS commands should run with the emulator
  variables unset.

## 9. Security notes

- The emulator listens on `127.0.0.1` only; TLS verification stays on; its per-run `config`,
  `emulator_credentials` and `ca.pem` are never committed or shared.
- Real credentials never go into emulator commands, and emulator credentials never reach real AWS.
- The agent tests only apps listed in `test_targets.md`, with fake accounts, at no more than 5
  requests per second.

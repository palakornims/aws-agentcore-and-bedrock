# AgentCore POC on AWS Emulator

Full write-up: [docs/POC.md](docs/POC.md). Plan for real AWS: [docs/FUTURE_IMPLEMENTATION.md](docs/FUTURE_IMPLEMENTATION.md).

## Prerequisites

Install these before you start. The parts of the README that need each one are marked.

| Tool | Version | Needed for | Install (macOS) |
|---|---|---|---|
| Docker (Docker Desktop, Rancher Desktop or similar) | any recent, running | Emulator (part A) | [docker.com](https://www.docker.com/products/docker-desktop/) |
| AWS CLI | v2; **2.44 or later** for `aws login` | Emulator scripts; real AWS sign-in (part B) | `brew install awscli` |
| uv | any recent | Creating the Python environment | `brew install uv` |
| Python | **3.10 or later** (the packages require it) | All Python scripts | `uv python install 3.12` (uv can fetch it) |
| curl, bash, git | built into macOS | `emulator.sh` health check, scripts, cloning | already installed |
| Node.js (with `npx`) | **20 or later** (Playwright MCP requires it) | Browser tools, `./mcp.sh` (part B) | `brew install node` |
| Google Chrome | any recent | Browser tools, `./mcp.sh` (part B) | [google.com/chrome](https://www.google.com/chrome/) |

Python packages come from `requirements.txt` (`boto3`, `botocore[crt]`, `requests`,
`anthropic[bedrock]`, `mcp`); step 1 below installs them into `.venv`.

Part B (the QA agent with a real model) also needs an **AWS account** with access to Amazon
Ergo (`global.amazon.ergo-1.0`) in Amazon Bedrock, and an identity allowed to call it. See
[Give it AWS credentials](#2-give-it-aws-credentials).

The first run downloads files from the internet: the emulator package and Amazon Linux base
image (Docker build, about 1.8 GB), the Python packages, and Playwright MCP from npm.

Check what you have:

```bash
docker info --format '{{.ServerVersion}}'   # Docker is running
aws --version                                # aws-cli/2.44 or later
uv --version
uv run --no-project python --version         # Python 3.10 or later
node --version                               # v20 or later
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --version
```

## Test AgentCore step by step (emulator, free)

Everything in this section runs on AWS Emulator on your Mac (account `000000000000`). Nothing
calls real AWS. Needs Docker, the AWS CLI, uv and Python (see [Prerequisites](#prerequisites)).

### 1. Start the emulator and set up Python

```bash
./emulator.sh start                          # prints "ready"; listens on 127.0.0.1:9297 only
uv venv && uv pip install -r requirements.txt   # first time only
. ~/.aws/emulator/9297.env                   # point this terminal at the emulator
aws sts get-caller-identity --query Account --output text   # must print 000000000000
```

Run every command below in this terminal. Use a **new** terminal for anything on real AWS.

### 2. Quick demos: one AgentCore feature at a time

```bash
.venv/bin/python poc.py                      # all four demos, then a summary
.venv/bin/python poc.py runtime              # or just one: runtime | gateway | memory | code
```

| Demo | What it shows |
|---|---|
| runtime | Deploys the `agent` folder from S3 and invokes it |
| gateway | Lambda function exposed as an MCP tool, then `tools/list` and `tools/call` |
| memory | Conversation event, then long-term record retrieval |
| code | Python run in the code interpreter |

`poc.py` refuses to run unless the account is the emulator's `000000000000`.

### 3. Deploy the full stack with CloudFormation

```bash
./stack.sh deploy        # S3, Runtime, Gateway + Lambda tool, Memory, Lambda AskFunction, API Gateway
./stack.sh test          # checks runtime, web API, skills, gateway, memory and code interpreter: each prints PASS
./stack.sh web           # chat page at http://127.0.0.1:8000 (Ctrl+C to stop)
```

Run `./stack.sh deploy` again after editing anything in `agent/`: it rebuilds the zip and
updates the Runtime.

### 4. Clean up

One command stops everything the POC started on your Mac and checks that it is gone:

```bash
./cleanup.sh             # stops web.py, the login app, qa_agent.py, Playwright MCP and the emulator
./cleanup.sh --reports   # also deletes reports/, .playwright-mcp/ and screenshots/snapshots the agent saved here
./cleanup.sh --docker    # also removes the emulator's Docker image (1.8 GB), network and ~/.aws/emulator/9297
./cleanup.sh --all       # all of the above
```

It ends with `all clean: ports 8000, 8100, 8931 and 9297 are free, no emulator container`.

- It stops only processes started from this folder, including ones paused with **Ctrl+Z** (they
  keep their port until resumed; the script resumes them so they exit). Stop servers with
  **Ctrl+C**, not Ctrl+Z.
- Stopping the emulator removes the stack and every resource in it, because emulator state is in
  memory only. To remove just the stack and keep the emulator running: `./stack.sh delete`.
- Nothing to clean on real AWS: the README creates no AWS resources. `qa_agent.py` only calls
  the Bedrock model, which is billed per call.

## Ask questions in a browser

```bash
./stack.sh deploy
./stack.sh web      # then open http://127.0.0.1:8000, Ctrl+C to stop
```

Browser -> `web.py` (signs the request) -> API Gateway -> Lambda `AskFunction` -> Runtime `agent/agent.py`.

### Prompts to test the agent in the chat page

The emulator has no language model, so `agent/agent.py` answers by keyword: a skill's keywords
(in the `keywords:` line of each `agent/skills/*.md`) show that skill's playbook; a few fixed
questions get a fixed answer; anything else is echoed back. Type these into http://127.0.0.1:8000:

| Type this | Expected answer | What it proves |
|---|---|---|
| `who are you` | "I am a senior QA automation engineer agent..." and the list of 5 skills | Persona and skills reached the Runtime |
| `what is agentcore?` | "AgentCore is an AWS service for running AI agents..." | Fixed answer |
| `how did my question reach you? lambda?` | "Your question came through API Gateway to a Lambda function, which called me." | The path Browser → API Gateway → Lambda → Runtime |
| `write a test plan for the login page` | Skill: **test-planning** | Skill routing |
| `what should we test on the sign-in page?` | Skill: **test-planning** | Another keyword for the same skill |
| `test the ui of the login page` | Skill: **ui-automation** | |
| `run an end to end test with playwright` | Skill: **ui-automation** | |
| `test the api endpoint /ask` | Skill: **api-testing** | |
| `check the status code of a bad request` | Skill: **api-testing** | |
| `report a bug: dashboard shows the wrong name` | Skill: **bug-report** | |
| `write the report for today's run` | Skill: **test-report** | |
| `generate report` | Skill: **test-report** | |
| `hello` | "agent heard: hello" | No keyword matched: echo |
| *(empty, or only spaces)* | Error: "Question must be 1-2000 characters..." | Input validation in the Lambda |

Every skill answer starts with "[No model connected: showing the playbook, no test was run]":
the playbook is shown, nothing is tested. That text comes from your local markdown, so edit a
skill, run `./stack.sh deploy`, and ask again to see the change.

Known quirk: `write a test report` shows **bug-report**, not test-report, because "test report"
is also a bug-report keyword and skills are checked in file-name order. Use `generate report` or
`write the report` for the test-report skill.

## The agent

| File | Purpose |
|---|---|
| `agent/system_prompt.md` | Behavior: role, rules, style |
| `agent/test_targets.md` | Apps the agent may test |
| `agent/skills/*.md` | One playbook per QA task: planning, UI, API, bug reports, test reports |
| `agent/agent.py` | The emulator agent: loads the files and answers (keyword matching, no model) |
| `agent/qa_agent.py` | The agent with a real model: same files, Bedrock model, Playwright browser tools (runs on your Mac) |
| `agent/model_config.json` | Which Bedrock model `qa_agent.py` uses, and its limits |
| `build_agent.py` | Packages the folder for the emulator (skips `qa_agent.py`); embeds the markdown, because the emulator drops non-Python files |

Edit any of them, then run `./stack.sh deploy`. No model is connected: `answer()` in `agent.py`
matches keywords and shows the playbook. It tests nothing.

## Host a browser tool for the agent (Playwright MCP)

```bash
./mcp.sh            # hosts Playwright MCP at http://127.0.0.1:8931/mcp (Ctrl+C to stop)
```

This runs a [Playwright MCP](https://github.com/microsoft/playwright-mcp) server that exposes
browser actions (navigate, click, type, snapshot, screenshot, read network and console) as MCP
tools. An agent with a language model connects to this URL and drives a real browser to test a
web UI. Hosting the tool is separate from using it: the agent, through its model, decides which
actions to take. Needs Node (for `npx`) and Google Chrome.

The browser may only request the apps listed under "Apps to test" in `agent/test_targets.md`
(`mcp.sh` passes them to Playwright's `--allowed-origins`).

## Run the QA agent with a model on Amazon Bedrock

**This part calls real AWS (Amazon Bedrock) and costs money.** Everything else in this POC
stays on the emulator. Run it in a new terminal where you have **not** sourced
`~/.aws/emulator/9297.env`. `qa_agent.py` refuses to start in an emulator shell.

```
qa_agent.py (on your Mac) ── Claude on Bedrock (real AWS)
      │
      └── MCP ──> ./mcp.sh ──> Chrome ──> http://127.0.0.1:8000 (the chat page)
```

The loop runs on the Mac because the emulator's agent runtime cannot reach your Mac's ports or
real AWS. It uses the same `agent/*.md` files (persona, test targets, skills) as the emulator agent.

### 1. Choose the model in `agent/model_config.json`

| Setting | What it does |
|---|---|
| `model` | A name from `models` (`ergo`, `opus`, `sonnet`, `haiku`, `opus-4.8`, `sonnet-5`, `fable`) or a full Bedrock model ID |
| `aws_region` | Bedrock region, e.g. `us-east-1`, `us-west-2`, `ap-southeast-1` |
| `aws_profile` | AWS profile to sign with; empty = default credential chain |
| `effort` | `low` / `medium` / `high` / `xhigh` / `max`: how hard the model thinks (Claude only; Ergo's is fixed) |
| `max_tokens` | Longest reply per step |
| `max_steps` | Most model calls per task: a cost guard |
| `fallback_models` | Model to retry on if a Claude model declines a request (Claude only) |
| `blocked_tools` | Browser tools the agent may not use |

Model IDs on Bedrock:

| Name | Model ID | Notes |
|---|---|---|
| `ergo` (default) | `global.amazon.ergo-1.0` | Amazon Ergo 1.0, called through the Bedrock **Converse** API. Text only (screenshots become a note; use `browser_snapshot`), reasoning effort fixed. Cross-Region only: `global.` or `us.` profile, not the bare `amazon.ergo-1.0` |
| `opus` | `anthropic.claude-opus-5-5` | Best for multi-step agent work |
| `sonnet` | `anthropic.claude-sonnet-5-5` | Faster, cheaper |
| `haiku` | `anthropic.claude-haiku-5-5` | Cheapest, fastest |
| `opus-4.8` / `sonnet-5` | `anthropic.claude-opus-4-8` / `anthropic.claude-sonnet-5` | Open to every Bedrock account without an access request |
| `fable` | `global.anthropic.claude-fable-5-2` | Most capable and most expensive; `bedrock-runtime` endpoint only |

Ergo, Opus 5.5, Sonnet 5.5 and Haiku 5.5 may need model access in the Bedrock console
(Bedrock → Model access) for your region. For one run, override with `--model sonnet` or
`QA_MODEL=haiku`; `AWS_REGION` and `AWS_PROFILE` also override the file.

### 2. Give it AWS credentials

Any one of:
- **SSO (recommended):** `aws configure sso --profile bedrock`, then `aws sso login --profile bedrock`
  and set `"aws_profile": "bedrock"`.
- **Access keys:** `aws configure --profile bedrock` (prefer short-lived credentials).
- **Bedrock API key:** `export AWS_BEARER_TOKEN_BEDROCK=...` (AWS calls this the least preferred option).

The identity needs `bedrock:InvokeModel` on the inference profile and model for `ergo` and `fable`, and `bedrock-mantle:CreateInference` for the other Claude models.

### 3. Run it

```bash
./mcp.sh                       # terminal 1: browser tools
.venv/bin/python web.py        # terminal 2: the app under test (needs the stack deployed)
.venv/bin/python agent/qa_agent.py "Test the chat page: ask 'who are you' and check the reply names the QA skills"
.venv/bin/python agent/qa_agent.py --model haiku    # no task: chat with the agent; 'exit' to stop
```

### Sample login app and test reports

`demo-app/app.py` is a small login app to test (standard library only), at `http://127.0.0.1:8100`.
Its acceptance criteria and fake test accounts are in `agent/test_targets.md`.

```bash
.venv/bin/python demo-app/app.py     # host the app (Ctrl+C to stop)
./mcp.sh                             # restart after editing test_targets.md, so the browser allows new apps
.venv/bin/python agent/qa_agent.py --report "Test the sample login app against all its acceptance criteria"
```

`--report` saves `reports/qa-report-<time>/report.md`: the model's report (summary, results table,
bugs, not covered; see `agent/skills/test-report.md`), then run details recorded by the script
(model, tokens, every browser tool call, and calls the guards refused), then a **Screenshots**
section. The script takes a screenshot after each browser action listed in `screenshot_after`
(`agent/model_config.json`) and saves it in `screenshots/` next to the report. The model is told each
file name so it can cite it as evidence; the images are not sent to the model (Ergo reads text
only). Set `"screenshots": false` to turn this off.

Guards in `qa_agent.py`: any URL outside `test_targets.md` is refused before the tool runs,
`blocked_tools` are never offered, and a task stops after `max_steps` model calls.

## Limits seen on emulator 1.0.1320

- No language model: `bedrock-runtime` Converse returns fixed placeholder text, and long-term
  memory records are the raw messages, not extracted facts.
- A deployed agent loses process memory between invokes of one session (AWS keeps it).
- A deployed agent cannot call AWS APIs (`SdkCallNotMade`) and sees no environment variables. It
  runs on RustPython, not CPython, so expect agent frameworks and native packages to need real AWS.
- IAM permissions are not a meaningful test here.

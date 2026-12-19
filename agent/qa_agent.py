#!/usr/bin/env python3
"""QA agent with a real model: a Bedrock model (Amazon Ergo by default) + the Playwright MCP browser tools.

    ./mcp.sh                                   # terminal 1: browser tools on :8931
    ./web.py                                   # terminal 2: the chat page on :8000 (the test target)
    .venv/bin/python agent/qa_agent.py "Test the chat page: ask 'who are you' and check the answer"
    .venv/bin/python agent/qa_agent.py --model sonnet          # no task: chat with the agent

The model is chosen in agent/model_config.json. This calls REAL AWS (Bedrock), which costs money,
so run it in a shell WITHOUT the emulator settings (do not source ~/.aws/emulator/9297.env).
Behavior, skills and test targets come from the same agent/*.md files the emulator agent uses.
"""
import argparse
import asyncio
import base64
import json
import os
import re
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from anthropic import (AsyncAnthropicBedrock, AsyncAnthropicBedrockMantle, BetaFallbackState,
                       BetaRefusalFallbackMiddleware)
import anthropic
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

HERE = Path(__file__).resolve().parent   # the agent folder: prompts, skills, model_config.json
ROOT = HERE.parent                         # the project: reports/ and .venv
# What happened in this run, for the report: every tool call, model calls and tokens.
RUN = {"shot_dir": None, "shots": [], "tools": [], "model_calls": 0, "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0, "last_text": ""}
CAP_ASK = ("You have reached the step limit. Stop testing now and write the final test report in Markdown, "
           "following the test-report skill. Mark every criterion you did not finish as NOT RUN. Use no tools.")
REPORT_ASK = ("\n\nWhen you have finished testing, reply with the final test report in Markdown, "
              "following the test-report skill. Put only the report in that last reply.")
AGENT = HERE


def load_config(model_override):
    cfg = json.loads((HERE / "model_config.json").read_text())
    name = model_override or os.environ.get("QA_MODEL") or cfg["model"]
    preset = cfg["models"].get(name)
    if preset:
        model_id, endpoint = preset["id"], preset["endpoint"]
        if "prompt_cache" in preset:  # a model entry can override the global setting
            cfg["prompt_cache"] = preset["prompt_cache"]
    else:  # a full model ID was given
        model_id = name
        if "anthropic." not in name:
            endpoint = "converse"  # non-Claude Bedrock models (e.g. Amazon Ergo) use the Converse API
        else:
            endpoint = "runtime" if re.match(r"^(global|us|eu|apac|jp|au)\.", name) else "mantle"
    cfg["model_id"], cfg["endpoint"] = model_id, endpoint
    cfg["aws_region"] = os.environ.get("AWS_REGION") or cfg["aws_region"]
    cfg["aws_profile"] = os.environ.get("AWS_PROFILE") or cfg.get("aws_profile") or None
    if endpoint == "runtime":  # bedrock-runtime needs inference-profile IDs for the fallbacks too
        cfg["fallback_models"] = ["global." + m if m.startswith("anthropic.") else m
                                  for m in cfg["fallback_models"]]
    return cfg


def refuse_emulator_env():
    """Bedrock is real AWS. Stop if this shell points the AWS SDK at the local emulator."""
    signs = [v for v in ("AWS_ENDPOINT_URL", "AWS_CA_BUNDLE", "AWS_CONFIG_FILE",
                         "AWS_SHARED_CREDENTIALS_FILE") if "emulator" in os.environ.get(v, "")
             or (v == "AWS_ENDPOINT_URL" and os.environ.get(v))]
    if signs:
        sys.exit(f"This shell is set up for the AWS Emulator ({', '.join(signs)}). Bedrock runs on "
                 "real AWS: open a new terminal without sourcing ~/.aws/emulator/9297.env.")


def system_prompt():
    parts = [(AGENT / "system_prompt.md").read_text(), (AGENT / "test_targets.md").read_text()]
    parts += [p.read_text() for p in sorted((AGENT / "skills").glob("*.md"))]
    return "\n\n".join(parts)


def allowed_origins():
    """Origins listed under 'Apps to test' in test_targets.md. The browser may open only these."""
    text = (AGENT / "test_targets.md").read_text()
    section = text.split("## Apps to test", 1)[-1].split("\n## ", 1)[0]
    return {f"{u.scheme}://{u.netloc}" for u in map(urlsplit, re.findall(r"https?://[^\s)`]+", section))}


def out_of_scope(tool_input, origins):
    """Return the first URL in the tool input that is not a listed test target, if any."""
    for value in json.dumps(tool_input).split('"'):
        if re.match(r"^https?://", value):
            u = urlsplit(value)
            if f"{u.scheme}://{u.netloc}" not in origins:
                return value
    return None


def field(obj, snake, camel):
    """MCP SDK 2.x uses snake_case field names; 1.x used camelCase."""
    return getattr(obj, snake, None) if hasattr(obj, snake) else getattr(obj, camel, None)


def to_blocks(result):
    """MCP tool result -> Claude tool_result content (text and screenshots)."""
    blocks = []
    for c in result.content:
        if c.type == "text":
            blocks.append({"type": "text", "text": c.text})
        elif c.type == "image":
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": field(c, "mime_type", "mimeType"), "data": c.data}})
    return blocks or [{"type": "text", "text": "(no output)"}]


def make_client(cfg):
    if cfg["endpoint"] == "converse":
        import boto3
        session = boto3.Session(profile_name=cfg["aws_profile"])
        return session.client("bedrock-runtime", region_name=cfg["aws_region"])
    kwargs = {"aws_region": cfg["aws_region"]}
    if cfg["aws_profile"]:
        kwargs["aws_profile"] = cfg["aws_profile"]
    if cfg["fallback_models"]:  # on a refusal, retry on these models (Bedrock has no server-side fallback)
        kwargs["middleware"] = [BetaRefusalFallbackMiddleware([{"model": m} for m in cfg["fallback_models"]])]
    cls = AsyncAnthropicBedrock if cfg["endpoint"] == "runtime" else AsyncAnthropicBedrockMantle
    return cls(**kwargs)


def save_images(result, label):
    """Save any screenshots in an MCP result to the report folder. Returns the saved file names."""
    if not RUN["shot_dir"]:
        return []
    saved = []
    for c in result.content:
        if c.type == "image":
            ext = (field(c, "mime_type", "mimeType") or "image/png").split("/")[-1]
            name = f"{len(RUN['shots']) + 1:03d}-{label}.{ext}"
            RUN["shot_dir"].mkdir(parents=True, exist_ok=True)
            (RUN["shot_dir"] / name).write_bytes(base64.b64decode(c.data))
            RUN["shots"].append((len(RUN["tools"]), label, name))
            saved.append(name)
    return saved


async def evidence(mcp, cfg, label):
    """Screenshot the page after a browser action, for the report (not sent to the model)."""
    if not RUN["shot_dir"] or not cfg.get("screenshots", True):
        return []
    try:
        return save_images(await mcp.call_tool("browser_take_screenshot", {"type": "png"}), label)
    except Exception as e:  # evidence must never break the test run
        print(f"  (screenshot failed: {e})")
        return []


async def run_tool(name, tool_input, mcp, cfg, origins):
    """Run one browser tool after the guards. Returns (content blocks, is_error)."""
    bad_url = out_of_scope(tool_input, origins)
    if name in cfg["blocked_tools"]:
        msg = f"Tool {name} is turned off for this agent."
    elif bad_url:
        msg = f"Blocked: {bad_url} is not in test_targets.md. Allowed: {', '.join(sorted(origins))}."
    else:
        print(f"  tool: {name} {json.dumps(tool_input)[:120]}")
        r = await mcp.call_tool(name, tool_input)
        is_error = bool(field(r, "is_error", "isError"))
        RUN["tools"].append((name, tool_input, "error" if is_error else "ok"))
        label = name.removeprefix("browser_")
        shots = save_images(r, label)  # screenshots the model asked for
        if not is_error and name in cfg.get("screenshot_after", []):
            shots += await evidence(mcp, cfg, label)
        blocks = to_blocks(r)
        if shots:
            blocks.append({"type": "text", "text": "Screenshot saved as evidence for the report: "
                           + ", ".join(f"screenshots/{n}" for n in shots)})
        return blocks, is_error
    print(f"  tool: {name} refused: {msg}")
    RUN["tools"].append((name, tool_input, "refused"))
    return [{"type": "text", "text": msg}], True


async def run_task(client, cfg, mcp, tools, messages, state, origins):
    """One user turn: call the model, run the browser tools it asks for, repeat until it is done."""
    for step in range(cfg["max_steps"] + 1):
        if step == cfg["max_steps"]:
            if not cfg.get("final_report"):
                break
            messages[-1]["content"].append({"type": "text", "text": CAP_ASK})
        with state:
            response = await client.beta.messages.create(
                model=cfg["model_id"],
                max_tokens=cfg["max_tokens"],
                system=system_prompt(),
                tools=tools,
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": cfg["effort"]},
                cache_control={"type": "ephemeral"},  # caches the system prompt + tools between steps
            )
        messages.append({"role": "assistant", "content": response.content})
        RUN["model_calls"] += 1
        RUN["input_tokens"] += (response.usage.input_tokens + (response.usage.cache_read_input_tokens or 0)
                                + (response.usage.cache_creation_input_tokens or 0))
        RUN["output_tokens"] += response.usage.output_tokens
        texts = [b.text for b in response.content if b.type == "text" and b.text.strip()]
        if texts:
            RUN["last_text"] = "\n\n".join(texts)
        for text in texts:
            print(f"\nagent> {text}")
        if response.model != cfg["model_id"]:
            print(f"  (answered by fallback model {response.model})")

        if response.stop_reason == "refusal":
            print("  (the model declined this request)")
            return
        if response.stop_reason == "max_tokens":
            print("  (reply cut off at max_tokens; raise max_tokens in model_config.json)")
            return
        if response.stop_reason != "tool_use" or step == cfg["max_steps"]:
            if step == cfg["max_steps"]:
                print(f"  (stopped after max_steps={cfg['max_steps']}; raise it in model_config.json)")
            return

        results = []
        for call in (b for b in response.content if b.type == "tool_use"):
            content, is_error = await run_tool(call.name, call.input, mcp, cfg, origins)
            results.append({"type": "tool_result", "tool_use_id": call.id,
                            "content": content, "is_error": is_error})
        messages.append({"role": "user", "content": results})
    print(f"  (stopped after max_steps={cfg['max_steps']}; raise it in model_config.json)")


def converse_tools(tools):
    return {"tools": [{"toolSpec": {"name": t["name"], "description": t["description"] or t["name"],
                                    "inputSchema": {"json": t["input_schema"]}}} for t in tools]}


def converse_result(blocks):
    """Tool result for Converse. Ergo reads text only, so screenshots become a note."""
    out = [{"text": b["text"]} for b in blocks if b["type"] == "text"]
    if any(b["type"] == "image" for b in blocks):
        out.append({"text": "(the screenshot image is not shown to this model, which reads text only; "
                            "use browser_snapshot to read the page)"})
    return out


async def run_task_converse(client, cfg, mcp, tools, messages, state, origins):
    """Same loop as run_task, through the Bedrock Converse API (for non-Claude models such as Ergo)."""
    for m in messages:  # Converse wants content as a list of blocks
        if isinstance(m["content"], str):
            m["content"] = [{"text": m["content"]}]
    from botocore.exceptions import ClientError
    use_cache = cfg.get("prompt_cache", True)
    for step in range(cfg["max_steps"] + 1):
        # Explicit cache markers on the tools, the system prompt and the conversation so far.
        # Some models (Amazon Ergo) reject them; Bedrock then still caches automatically.
        cache = [{"cachePoint": {"type": "default"}}] if use_cache else []
        toolconfig = converse_tools(tools)
        toolconfig["tools"] += cache
        system = [{"text": system_prompt()}] + cache
        if step == cfg["max_steps"]:
            if not cfg.get("final_report"):
                break
            messages[-1]["content"].append({"text": CAP_ASK})   # one last call for the report
        last = messages[-1]
        request_messages = messages[:-1] + [{**last, "content": last["content"] + cache}]
        try:
            response = await asyncio.to_thread(
                client.converse,
                modelId=cfg["model_id"],
                system=system,
                messages=request_messages,
                toolConfig=toolconfig,
                inferenceConfig={"maxTokens": cfg["max_tokens"]},
            )
        except ClientError as e:
            if use_cache and "cachePoint" in str(e):
                print("  (this model does not take cache markers; retrying without them)")
                use_cache = False
                response = await asyncio.to_thread(
                    client.converse, modelId=cfg["model_id"], system=[{"text": system_prompt()}],
                    messages=messages, toolConfig=converse_tools(tools),
                    inferenceConfig={"maxTokens": cfg["max_tokens"]})
            else:
                raise
        content = response["output"]["message"]["content"]
        messages.append({"role": "assistant", "content": content})  # reasoning blocks go back unchanged
        RUN["model_calls"] += 1
        usage = response["usage"]
        RUN["input_tokens"] += usage["inputTokens"] + usage.get("cacheReadInputTokens", 0) + usage.get("cacheWriteInputTokens", 0)
        RUN["cache_read_tokens"] += usage.get("cacheReadInputTokens", 0)
        RUN["output_tokens"] += response["usage"]["outputTokens"]
        texts = [b["text"] for b in content if b.get("text", "").strip()]
        if texts:
            RUN["last_text"] = "\n\n".join(texts)
        for text in texts:
            print(f"\nagent> {text}")

        stop = response["stopReason"]
        if stop == "max_tokens":
            print("  (reply cut off at max_tokens; raise max_tokens in model_config.json)")
            return
        if stop in ("guardrail_intervened", "content_filtered"):
            print(f"  (stopped by Bedrock: {stop})")
            return
        if stop != "tool_use" or step == cfg["max_steps"]:
            if step == cfg["max_steps"]:
                print(f"  (stopped after max_steps={cfg['max_steps']}; raise it in model_config.json)")
            return

        results = []
        for call in (b["toolUse"] for b in content if "toolUse" in b):
            blocks, is_error = await run_tool(call["name"], call["input"], mcp, cfg, origins)
            result = {"toolUseId": call["toolUseId"], "content": converse_result(blocks)}
            if is_error:
                result["status"] = "error"
            results.append({"toolResult": result})
        messages.append({"role": "user", "content": results})
    print(f"  (stopped after max_steps={cfg['max_steps']}; raise it in model_config.json)")


async def safe_run(client, cfg, *rest):
    """Run one turn; turn Bedrock errors into a short message instead of a traceback."""
    where = f"{cfg['model_id']} in {cfg['aws_region']}"
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        if cfg["endpoint"] == "converse":
            await run_task_converse(client, cfg, *rest)
        else:
            await run_task(client, cfg, *rest)
    except ClientError as e:
        err = e.response.get("Error", {})
        return f"Bedrock {err.get('Code')} for {where}: {err.get('Message')}"
    except BotoCoreError as e:  # no or expired credentials, network errors
        return f"Bedrock call failed for {where}: {e}"
    except anthropic.AuthenticationError as e:
        return f"AWS credentials were rejected: {e.message}"
    except anthropic.PermissionDeniedError as e:
        return f"Access denied for {where}. Check Bedrock model access and IAM permissions: {e.message}"
    except anthropic.NotFoundError as e:
        return f"Model not found: {where}: {e.message}"
    except anthropic.APIStatusError as e:
        return f"Bedrock error {e.status_code} for {where}: {e.message}"
    except anthropic.APIConnectionError as e:
        return f"Could not reach Bedrock in {cfg['aws_region']}: {e}"
    except RuntimeError as e:  # e.g. AWS credentials could not be resolved or have expired
        return f"AWS credentials problem: {e}"
    return None


def write_report(path, cfg, task, origins, started, error):
    """Save the model's final report plus a log of what the agent actually did."""
    lines = [
        f"<!-- Generated by qa_agent.py on {started:%Y-%m-%d %H:%M}. The report below is written by the model; "
        "the run details after it are recorded by the script. -->",
        "",
        RUN["last_text"] or "_The model did not write a report._",
        "",
        "---",
        "## Run details (recorded by qa_agent.py)",
        f"- Model: `{cfg['model_id']}` on Amazon Bedrock ({cfg['aws_region']})",
        f"- Task: {task}",
        f"- Test targets: {', '.join(sorted(origins))}",
        f"- Started: {started:%Y-%m-%d %H:%M:%S}, took {time.time() - started.timestamp():.0f} s",
        f"- Model calls: {RUN['model_calls']}, tokens in: {RUN['input_tokens']:,} "
        f"({RUN['cache_read_tokens']:,} read from cache), out: {RUN['output_tokens']:,}",
        f"- Browser tool calls: {len(RUN['tools'])} "
        f"({sum(r == 'error' for *_, r in RUN['tools'])} errors, {sum(r == 'refused' for *_, r in RUN['tools'])} refused by the guards)",
    ]
    if error:
        lines.append(f"- **Run ended with an error:** {error}")
    rel = os.path.relpath(RUN["shot_dir"], path.parent) if RUN["shot_dir"] else ""
    by_step = {}
    for step, _, file in RUN["shots"]:
        by_step.setdefault(step, []).append(file)
    lines += ["", "<details><summary>Tool call log</summary>", "",
              "| # | Tool | Input | Result | Screenshot |", "|---|---|---|---|---|"]
    for i, (name, tool_input, result) in enumerate(RUN["tools"], 1):
        shown = json.dumps(tool_input)[:150].replace("|", "\\|")
        links = " ".join(f"[{f}]({rel}/{f})" for f in by_step.get(i, []))
        lines.append(f"| {i} | {name} | `{shown}` | {result} | {links} |")
    lines += ["", "</details>", ""]
    if RUN["shots"]:
        lines += ["## Screenshots", "", f"Taken by qa_agent.py after each browser action ({len(RUN['shots'])} in total).", ""]
        for step, label, file in RUN["shots"]:
            name, tool_input, _ = RUN["tools"][step - 1]
            what = json.dumps(tool_input)[:100]
            lines += [f"**Step {step}: {name}** `{what}`", "", f"![Step {step}: {label}]({rel}/{file})", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))
    print(f"\nreport saved: {path}")


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", nargs="?", help="what to test; leave out to chat")
    ap.add_argument("--model", help="a name from model_config.json 'models', or a full model ID")
    ap.add_argument("--report", action="store_true",
                    help="save a Markdown test report to reports/qa-report-<time>.md; needs a task")
    ap.add_argument("--report-file", metavar="PATH", help="save the report here instead (implies --report)")
    args = ap.parse_args()
    args.report = args.report or bool(args.report_file)
    report_path = None
    if args.report:  # reports/qa-report-<time>/report.md, with its screenshots/ next to it
        started_name = f"qa-report-{datetime.now():%Y%m%d-%H%M%S}"
        report_path = Path(args.report_file) if args.report_file else ROOT / "reports" / started_name / "report.md"
        RUN["shot_dir"] = report_path.parent / ("screenshots" if not args.report_file else report_path.stem + "-screenshots")
    if args.report and not args.task:
        sys.exit("--report needs a task, e.g. qa_agent.py --report \"Test the sample login app\"")
    started = datetime.now()

    refuse_emulator_env()
    cfg = load_config(args.model)
    cfg["final_report"] = args.report
    origins = allowed_origins()
    print(f"model: {cfg['model_id']} ({cfg['endpoint']}, {cfg['aws_region']}"
          f"{', profile ' + cfg['aws_profile'] if cfg['aws_profile'] else ''}), effort {cfg['effort'] if cfg['endpoint'] != 'converse' else 'fixed by the model'}")
    print(f"test targets: {', '.join(sorted(origins))}")

    u = urlsplit(cfg["mcp_url"])
    try:
        socket.create_connection((u.hostname, u.port or 80), timeout=3).close()
    except OSError:
        sys.exit(f"No MCP server at {cfg['mcp_url']}. Start it first with ./mcp.sh")

    if not os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
        import boto3
        if boto3.Session(profile_name=cfg["aws_profile"]).get_credentials() is None:
            sys.exit("No AWS credentials found. Sign in first, for example: aws sso login --profile <name>, "
                     "then set aws_profile in model_config.json (or export AWS_PROFILE). See README.")

    client = make_client(cfg)
    error = None
    async with streamable_http_client(cfg["mcp_url"]) as (read, write, *_):
        async with ClientSession(read, write) as mcp:
            await mcp.initialize()
            listed = (await mcp.list_tools()).tools
            tools = [{"name": t.name, "description": t.description or "", "input_schema": field(t, "input_schema", "inputSchema")}
                     for t in listed if t.name not in cfg["blocked_tools"]]
            unknown = set(cfg["blocked_tools"]) - {t.name for t in listed}
            if unknown:
                print(f"  warning: blocked_tools names not on this MCP server (check spelling): {', '.join(sorted(unknown))}")
            print(f"browser tools: {len(tools)} from {cfg['mcp_url']}")
            messages, state = [], BetaFallbackState()  # one state per conversation
            task = args.task
            while True:
                if not task:
                    try:
                        task = input("\nyou> ").strip()
                    except EOFError:
                        break
                    if task in ("", "exit", "quit"):
                        break
                messages.append({"role": "user", "content": task + (REPORT_ASK if args.report else "")})
                error = await safe_run(client, cfg, mcp, tools, messages, state, origins)
                if error or args.task:
                    break
                task = None
    if args.report:
        write_report(report_path, cfg, args.task, origins, started, error)
    if error:
        sys.exit(error)


if __name__ == "__main__":
    asyncio.run(main())

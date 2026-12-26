# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The bridge between HybridCAD and the Claude agent of one review task."""
import argparse
import json
import os
import sys
import threading
import time
import urllib.request

PREFIX = "mcp__hybridcad__"
_out_lock = threading.Lock()


def emit(kind, **fields):
    fields["type"] = kind
    line = json.dumps(fields, ensure_ascii=False)
    with _out_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def short(value, n=600):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= n else text[:n] + "..."


def read_stdin(put):
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            put(json.loads(line))
        except ValueError:
            emit("error", text="not JSON from HybridCAD: %s" % short(line, 120))
    put({"type": "stop", "why": "stdin closed"})


def mcp(method, params):
    url, token = os.environ["HD_AGENT_URL"], os.environ["HD_AGENT_TOKEN"]
    body = {"jsonrpc": "2.0", "id": int(time.time() * 1000) % 100000, "method": method, "params": params}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=3600) as r:
        answer = json.loads(r.read().decode("utf-8"))
    if "error" in answer:
        raise RuntimeError(answer["error"].get("message", ""))
    return answer["result"]


def mcp_call(name, args):
    try:
        res = mcp("tools/call", {"name": name, "arguments": args})
    except RuntimeError as exc:
        return True, str(exc)
    text = " ".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return bool(res.get("isError")), text


def run_fake(task, script):
    import queue
    inbox = queue.Queue()
    threading.Thread(target=read_stdin, args=(inbox.put,), daemon=True).start()
    rounds = script.get(task.get("role") or "rounds") or []
    emit("started", session="fake-" + str(task.get("id")))
    k = 0
    while True:
        steps = rounds[k] if k < len(rounds) else [{"say": "(the fake agent has no more rounds)"}]
        for step in steps:
            try:
                msg = inbox.get_nowait()
            except queue.Empty:
                msg = None
            if msg and msg.get("type") == "stop":
                emit("exit", code=0)
                return 0
            if msg:
                inbox.put(msg)
            if "say" in step:
                emit("text", text=step["say"])
            elif "call" in step:
                emit("tool", name=step["call"], input=step.get("args") or {})
                try:
                    failed, text = mcp_call(step["call"], step.get("args") or {})
                except Exception as exc:
                    failed, text = True, "%s: %s" % (type(exc).__name__, exc)
                emit("tool_result", is_error=failed, text=("..." + text[-600:]) if failed and len(text) > 600
                     else short(text))
            elif "sleep" in step:
                time.sleep(float(step["sleep"]))
            elif "turn_error" in step:
                emit("turn_done", result=step["turn_error"], is_error=True, subtype="error_during_execution",
                     cost_usd=0.0, auth=bool(step.get("auth")))
                emit("waiting")
            elif "fail" in step:
                emit("error", text=step["fail"])
                emit("exit", code=1)
                return 1
        emit("turn_done", result="", is_error=False, subtype="success", cost_usd=0.0)
        emit("waiting")
        msg = inbox.get()
        if msg.get("type") == "stop":
            emit("exit", code=0)
            return 0
        k += 1


WEB_TOOLS = ["WebSearch", "WebFetch"]
FILE_TOOLS = ["Read", "Glob", "Grep"]


def full_access(task):
    return bool(task.get("full"))


def sdk_tools(task):
    web = list(WEB_TOOLS) if task.get("web") else []
    return web + (list(FILE_TOOLS) if task.get("files") else []), ["mcp__hybridcad"] + web


def system_text(task):
    text = task.get("system")
    return text + ("\nHybridCAD's tools are called by their full names: run_python is %srun_python, operation is "
                   "%soperation, and so on." % (PREFIX, PREFIX)) if text else None


async def run_real(task):
    import asyncio
    import paths
    paths.use_packages("bridge-env")
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, TextBlock,
                                  ToolResultBlock, ToolUseBlock, UserMessage)
    loop = asyncio.get_running_loop()
    inbox = asyncio.Queue()
    threading.Thread(target=read_stdin, args=(lambda m: loop.call_soon_threadsafe(inbox.put_nowait, m),),
                     daemon=True).start()
    built_in, allowed = sdk_tools(task)
    full = full_access(task)
    options = ClaudeAgentOptions(
        tools=None if full else built_in,
        allowed_tools=[] if full else allowed,
        permission_mode="bypassPermissions" if full else "dontAsk",
        mcp_servers={"hybridcad": {"type": "http", "url": os.environ["HD_AGENT_URL"],
                                   "headers": {"Authorization": "Bearer " + os.environ["HD_AGENT_TOKEN"]}}},
        strict_mcp_config=True,
        setting_sources=[],
        system_prompt=system_text(task),
        model=task.get("model") or "claude-opus-5-5",
        max_turns=int(task.get("max_turns") or 80),
        cwd=task.get("cwd") or None,
        add_dirs=list(task.get("dirs") or []),
        stderr=lambda line: emit("log", text=short(line, 300)),
    )
    async with ClaudeSDKClient(options=options) as client:
        emit("started", session=str(task.get("id")))
        pending = [task["prompt"]]
        while True:
            await client.query(pending.pop(0))
            stop = False

            async def watch():
                nonlocal stop
                while True:
                    msg = await inbox.get()
                    if msg.get("type") == "stop":
                        stop = True
                        await client.interrupt()
                        return
                    pending.append(msg.get("text", ""))
            watcher = asyncio.ensure_future(watch())
            auth = False
            try:
                async for message in client.receive_response():
                    if isinstance(message, AssistantMessage):
                        if getattr(message, "error", None) == "authentication_failed":
                            auth = True
                            continue
                        for block in message.content:
                            if isinstance(block, TextBlock) and block.text.strip():
                                emit("text", text=block.text)
                            elif isinstance(block, ToolUseBlock):
                                emit("tool", name=block.name.replace(PREFIX, ""), input=block.input)
                    elif isinstance(message, UserMessage) and isinstance(message.content, list):
                        for block in message.content:
                            if isinstance(block, ToolResultBlock):
                                content = block.content
                                if isinstance(content, list):
                                    content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
                                text = content or ""
                                if block.is_error and len(text) > 600:
                                    text = "..." + text[-600:]
                                emit("tool_result", is_error=bool(block.is_error), text=short(text, 700))
                    elif isinstance(message, ResultMessage):
                        emit("turn_done", result=message.result or "", is_error=bool(message.is_error),
                             subtype=message.subtype, cost_usd=message.total_cost_usd or 0.0, auth=auth)
            finally:
                if not watcher.done():
                    watcher.cancel()
            if stop:
                return 0
            if not pending:
                emit("waiting")
                msg = await inbox.get()
                if msg.get("type") == "stop":
                    return 0
                pending.append(msg.get("text", ""))


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True)
    ap.add_argument("--fake", default=None)
    a = ap.parse_args(argv)
    with open(a.task, encoding="utf-8") as f:
        task = json.load(f)
    if not os.environ.get("HD_AGENT_URL") or len(os.environ.get("HD_AGENT_TOKEN", "")) < 32:
        emit("error", text="HD_AGENT_URL / HD_AGENT_TOKEN are not set")
        emit("exit", code=2)
        return 2
    if a.fake:
        with open(a.fake, encoding="utf-8") as f:
            return run_fake(task, json.load(f))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import providers
    try:
        if providers.split(task.get("model"))[0]:
            import chat_bridge
            code = chat_bridge.run(task, emit, read_stdin, mcp)
        else:
            import asyncio
            code = asyncio.run(run_real(task))
    except Exception as exc:
        emit("error", text="the agent stopped: %s: %s" % (type(exc).__name__, short(str(exc), 800)))
        code = 1
    emit("exit", code=code)
    return code


if __name__ == "__main__":
    sys.exit(main())

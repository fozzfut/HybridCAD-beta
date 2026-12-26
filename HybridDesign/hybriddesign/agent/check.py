# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What the review agent needs on this computer, checked (the window of HD_AgentSetup, gui/agent_setup.py, runs this in the bridge environment - Python with claude-agent-sdk)."""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


NEWER = ({"id": "claude-opus-5-6", "text": "Opus 5.6"},)


def say(step, **fields):
    sys.stdout.write(json.dumps(dict(fields, step=step), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def account():
    exe = paths.claude_exe()
    if not exe:
        say("account", signed_in=False, plan="", reason="Claude Code is not in the agent's folder")
        return
    try:
        p = subprocess.run([exe, "auth", "status"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=60, creationflags=FLAGS)
        state = json.loads(p.stdout.decode("utf-8", "replace"))
        say("account", signed_in=bool(state.get("loggedIn")), plan=state.get("subscriptionType") or "", reason="")
    except Exception as exc:
        say("account", signed_in=None, plan="", reason="%s: %s" % (type(exc).__name__, str(exc)[:300]))


def model_text(entry):
    parts = [p.strip() for p in (entry.get("description") or "").split("\u00b7")]
    parts = [p for p in parts if p and not p.startswith("$")]
    name = entry.get("displayName") or entry.get("value") or ""
    if not any(c.isdigit() for c in name):
        if parts and parts[0].startswith(name) and any(c.isdigit() for c in parts[0]):
            name = parts.pop(0)
        else:
            name = "%s (%s)" % (name, entry.get("resolvedModel") or entry.get("value"))
    return " - ".join([name] + parts)


def model_list(entries):
    out, seen = [], set()
    for entry in sorted(entries or [], key=lambda e: e.get("value") == "default"):
        mid = entry.get("resolvedModel") or entry.get("value")
        if mid and mid not in seen:
            seen.add(mid)
            out.append({"id": mid, "text": model_text(entry)})
    return [dict(m) for m in NEWER if m["id"] not in seen] + out if out else []


def options(**more):
    from claude_agent_sdk import ClaudeAgentOptions
    return ClaudeAgentOptions(tools=[], setting_sources=[], strict_mcp_config=True, **more)


async def models():
    from claude_agent_sdk import ClaudeSDKClient
    async with ClaudeSDKClient(options=options()) as client:
        info = await client.get_server_info()
    say("models", models=model_list((info or {}).get("models")), reason="")


async def ask(model):
    from claude_agent_sdk import AssistantMessage, ClaudeSDKClient, ResultMessage
    start = time.time()
    auth = False
    more = {"system_prompt": "Answer with one word.", "max_turns": 1}
    if model:
        more["model"] = model
    async with ClaudeSDKClient(options=options(**more)) as client:
        await client.query("Say ready")
        async for message in client.receive_response():
            if isinstance(message, AssistantMessage):
                auth = auth or getattr(message, "error", None) == "authentication_failed"
            elif isinstance(message, ResultMessage):
                say("answer", ok=not message.is_error, auth=auth, text=(message.result or message.subtype or "")[:400],
                    seconds=round(time.time() - start, 1))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--ask", default=None)
    a = ap.parse_args()
    paths.use_packages("bridge-env")
    if a.ask is not None:
        try:
            asyncio.run(asyncio.wait_for(ask(a.ask), 90))
        except Exception as exc:
            say("answer", ok=False, auth=False, text="%s: %s" % (type(exc).__name__, str(exc)[:400]), seconds=0)
        return 0
    account()
    try:
        asyncio.run(asyncio.wait_for(models(), 60))
    except Exception as exc:
        say("models", models=[], reason="%s: %s" % (type(exc).__name__, str(exc)[:300]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

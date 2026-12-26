# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The agent of a review task played by a model that is not Claude: Ollama, LM Studio, DeepSeek, Qwen (providers.py)."""
import json
import queue
import re
import threading

import providers

CONTEXT = 32768
CHARS_PER_TOKEN = 3.0
REPEATS = 4
CUT = "(cut: the answer was long ago; call the tool again if it is needed)"
THINK = re.compile(r"<think>.*?(</think>|$)", re.S)
CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*(?:</tool_call>|$)", re.S)


class Talk(object):
    def __init__(self, provider, model, tools, system="", context=CONTEXT):
        self.provider, self.model, self.context = provider, model, int(context)
        self.ollama = providers.dialect(provider) == "ollama"
        self.tools = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                        "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}}}
                      for t in tools]
        self.messages = [{"role": "system", "content": system}] if system else []
        self.sees = True

    def say(self, text):
        self.messages.append({"role": "user", "content": text})

    def picture(self, data):
        if not self.sees:
            return
        self.messages.append(dict(self._picture(data), role="user", picture=True))

    def _picture(self, data):
        text = "The picture the tool answered with."
        if self.ollama:
            return {"content": text, "images": [data]}
        return {"content": [{"type": "text", "text": text},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}]}

    def answer(self, call, text):
        self.messages.append({"role": "tool", "tool_name": call["name"], "content": text} if self.ollama else
                             {"role": "tool", "tool_call_id": call["id"], "content": text})

    def fit(self):
        room = self.context * CHARS_PER_TOKEN * 0.8 - len(json.dumps(self.tools, ensure_ascii=False))
        size = sum(self._size(m) for m in self.messages)
        for m in self.messages[:-4]:
            if size <= room:
                return
            before = self._size(m)
            if m.get("picture"):
                m.pop("images", None)
                m.update(content="(an earlier picture)", picture=False)
            elif m["role"] == "tool" and len(m["content"]) > len(CUT):
                m["content"] = CUT
            size -= before - self._size(m)

    @staticmethod
    def _size(m):
        return 3000 if m.get("picture") else len(json.dumps(m, ensure_ascii=False))

    def body(self):
        messages = [{k: v for k, v in m.items() if k != "picture"} for m in self.messages]
        body = {"model": self.model, "messages": messages, "tools": self.tools, "stream": False}
        if self.ollama:
            body["options"] = {"num_ctx": self.context}
        return body

    def ask(self):
        self.fit()
        path = "/api/chat" if self.ollama else "/chat/completions"
        try:
            got = providers.ask(self.provider, path, self.body())
        except providers.Refused as exc:
            if exc.status not in (400, 415, 422, 500) or not any(m.get("picture") for m in self.messages):
                raise
            self.sees = False
            for m in self.messages:
                if m.pop("picture", None):
                    m.pop("images", None)
                    m["content"] = "(a picture: this model does not read pictures)"
            got = providers.ask(self.provider, path, self.body())
        if self.ollama:
            message = got.get("message") or {}
        else:
            message = ((got.get("choices") or [{}])[0]).get("message") or {}
        text, calls = message.get("content") or "", []
        for n, c in enumerate(message.get("tool_calls") or []):
            f = c.get("function") or {}
            calls.append(_call(c.get("id") or "call-%d-%d" % (len(self.messages), n), f.get("name"), f.get("arguments")))
        kept = {"role": "assistant", "content": text}
        if message.get("tool_calls"):
            kept["tool_calls"] = message["tool_calls"]
            if not self.ollama:
                for c, call in zip(kept["tool_calls"], calls):
                    c["id"] = call["id"]
        self.messages.append(kept)
        written = THINK.sub("", text)
        if not calls:
            for n, m in enumerate(CALL.finditer(written)):
                try:
                    d = json.loads(m.group(1))
                except ValueError:
                    d = {"name": "", "arguments": m.group(1)}
                calls.append(dict(_call("text-%d-%d" % (len(self.messages), n), d.get("name"), d.get("arguments")), written=True))
        return CALL.sub("", written).strip(), calls


def _call(ident, name, args):
    call = {"id": ident, "name": str(name or ""), "args": {}}
    if isinstance(args, dict):
        call["args"] = args
    elif args not in (None, ""):
        try:
            call["args"] = json.loads(args)
            if not isinstance(call["args"], dict):
                raise ValueError("no object")
        except ValueError:
            call.update(args={}, wrong="the arguments are no JSON object: %s" % str(args)[:300])
    return call


def run(task, emit, read_stdin, mcp):
    provider, model = providers.split(task["model"])
    lacks = providers.lacks(provider)
    if lacks:
        emit("error", text=lacks)
        return 1
    inbox, answers = queue.Queue(), queue.Queue()
    threading.Thread(target=read_stdin, args=(inbox.put,), daemon=True).start()
    talk = Talk(provider, model, mcp("tools/list", {}).get("tools") or [], task.get("system") or "", task.get("context") or CONTEXT)
    known = set(t["function"]["name"] for t in talk.tools)
    emit("started", session=str(task.get("id")))
    pending = [task["prompt"]]

    def work(fn, *args):
        def go():
            try:
                answers.put((fn(*args), None))
            except Exception as exc:
                answers.put((None, exc))
        threading.Thread(target=go, daemon=True).start()
        while True:
            try:
                value, failed = answers.get(timeout=0.1)
            except queue.Empty:
                if take():
                    return None
                continue
            if failed is not None:
                raise failed
            return value

    def take():
        while True:
            try:
                msg = inbox.get_nowait()
            except queue.Empty:
                return False
            if msg.get("type") == "stop":
                return True
            pending.append(msg.get("text", ""))

    while True:
        talk.say(pending.pop(0))
        done, refused = {"result": "", "is_error": False, "subtype": "success"}, []
        for _step in range(int(task.get("max_turns") or 80)):
            try:
                got = work(talk.ask)
            except providers.Refused as exc:
                done = {"result": str(exc), "is_error": True, "subtype": "error_during_execution"}
                break
            if got is None:
                return 0
            text, calls = got
            if text:
                emit("text", text=text)
            if not calls:
                break
            for call in calls:
                emit("tool", name=call["name"], input=call["args"])
                pictures = []
                if call.get("wrong") or call["name"] not in known:
                    failed, said = True, call.get("wrong") or "there is no tool %r; the tools: %s" % (call["name"], ", ".join(sorted(known)))
                else:
                    try:
                        result = work(mcp, "tools/call", {"name": call["name"], "arguments": call["args"]})
                        if result is None:
                            return 0
                        content = result.get("content") or []
                        failed = bool(result.get("isError"))
                        said = "\n".join(c.get("text", "") for c in content if c.get("type") == "text")
                        pictures = [c["data"] for c in content if c.get("type") == "image" and c.get("data")]
                    except Exception as exc:
                        failed, said = True, "%s: %s" % (type(exc).__name__, exc)
                emit("tool_result", is_error=failed, text=said if len(said) <= 700 else "..." + said[-600:] if failed else said[:700] + "...")
                if call.get("written"):
                    talk.say("The tool %s answered: %s" % (call["name"], said or "done"))
                else:
                    talk.answer(call, said or "done")
                for data in pictures:
                    talk.picture(data)
                refused = refused + [(call["name"], json.dumps(call["args"], sort_keys=True))] if failed else []
            if len(refused) >= REPEATS and len(set(refused[-REPEATS:])) == 1:
                done = {"result": "%s made the same call %d times, and it was refused each time: %s" % (model, REPEATS, said[-300:]),
                        "is_error": True, "subtype": "error_during_execution"}
                break
        else:
            done = {"result": "%s used all %d steps of a task" % (model, int(task.get("max_turns") or 80)), "is_error": True,
                    "subtype": "error_max_turns"}
        emit("turn_done", cost_usd=0.0, auth=False, **done)
        if not pending:
            emit("waiting")
            msg = inbox.get()
            if msg.get("type") == "stop":
                return 0
            pending.append(msg.get("text", ""))

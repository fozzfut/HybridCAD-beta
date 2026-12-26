# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The models that are not Claude: where they answer and how their names are written."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request


PROVIDERS = {
    "ollama": ("Ollama", "ollama", "http://127.0.0.1:11434", True),
    "lmstudio": ("LM Studio", "openai", "http://127.0.0.1:1234/v1", True),
    "deepseek": ("DeepSeek", "openai", "https://api.deepseek.com", False),
    "qwen": ("Qwen", "openai", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", False),
}
KEYS = {"deepseek": "DEEPSEEK_API_KEY", "qwen": "DASHSCOPE_API_KEY"}

ADDRESS = "HD_%s_URL"


def split(model):
    name, colon, rest = (model or "").partition(":")
    return (name, rest) if colon and name in PROVIDERS and rest else (None, model)


def title(provider):
    return PROVIDERS[provider][0]


def dialect(provider):
    return PROVIDERS[provider][1]


def own(provider):
    return PROVIDERS[provider][3]


def where(model):
    provider, name = split(model)
    if not own(provider):
        return False, "%s, a service on the internet" % title(provider)
    if provider == "ollama" and name.lower().endswith(("-cloud", ":cloud")):
        return False, "Ollama's cloud, a service on the internet"
    host = urllib.parse.urlsplit(address(provider)).hostname or ""
    if host == "localhost" or host == "::1" or host.startswith("127."):
        return True, "%s on this computer" % title(provider)
    return False, "%s at %s, another computer" % (title(provider), host)


def address(provider):
    return (os.environ.get(ADDRESS % provider.upper()) or PROVIDERS[provider][2]).rstrip("/")


def key(provider):
    return os.environ.get(KEYS.get(provider, ""), "")


def lacks(provider):
    if provider in KEYS and not key(provider):
        return "%s wants a key: set the environment variable %s and start HybridCAD again" % (title(provider), KEYS[provider])
    return ""


class Refused(Exception):
    def __init__(self, text, status=0):
        super().__init__(text)
        self.status = status


def ask(provider, path, body=None, timeout=1800.0):
    req = urllib.request.Request(address(provider) + path, method="GET" if body is None else "POST",
                                 data=None if body is None else json.dumps(body).encode("utf-8"))
    req.add_header("Content-Type", "application/json")
    if key(provider):
        req.add_header("Authorization", "Bearer " + key(provider))

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if own(provider) else urllib.request.build_opener()
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        text = exc.read()[:2000].decode("utf-8", "replace")
        try:
            said = json.loads(text).get("error")
            text = said.get("message") if isinstance(said, dict) else said or text
        except (ValueError, AttributeError):
            pass
        if key(provider):
            text = str(text or "").replace(key(provider), "***")
        if exc.code in (401, 403):
            text = "%s does not take the key in %s (%s)" % (title(provider), KEYS.get(provider, "its settings"), text)
        raise Refused("%s: %s" % (title(provider), text or exc.reason), exc.code)
    except ValueError:
        raise Refused("%s answered with something that is no JSON" % title(provider))
    except OSError as exc:
        why = getattr(exc, "reason", exc)
        raise Refused("%s does not answer at %s%s (%s)" % (
            title(provider), address(provider), ": start it" if own(provider) else "", why))


def models(provider, timeout=3.0):
    if dialect(provider) == "ollama":
        names = [m.get("name") for m in ask(provider, "/api/tags", timeout=timeout).get("models") or []]
    else:
        names = [m.get("id") for m in ask(provider, "/models", timeout=timeout).get("data") or []]
    return ["%s:%s" % (provider, n) for n in names if n and "embed" not in n.lower()]


def text(model):
    provider, name = split(model)
    return "%s - %s" % (name, where(model)[1])


def found():
    out, silent = [], []
    for provider in PROVIDERS:
        if lacks(provider):
            silent.append(lacks(provider))
            continue
        try:
            names = models(provider)
        except Refused as exc:
            silent.append(str(exc) if exc.status else "%s is not running" % title(provider) if own(provider)
                          else "%s does not answer" % title(provider))
            continue
        if not names:
            silent.append("%s has no models yet" % title(provider))
        out += [{"id": m, "text": text(m), "here": where(m)[0]} for m in names]
    return sorted(out, key=lambda m: not m["here"]), silent


def check(model):
    import time
    provider, name = split(model)
    if lacks(provider):
        return {"ok": False, "text": lacks(provider), "seconds": 0}
    import chat_bridge
    talk = chat_bridge.Talk(provider, name, [{"name": "report_ready", "description": "Say that you are ready",
                                              "inputSchema": {"type": "object", "properties": {}}}], "You work with tools.")
    talk.say("Call the tool report_ready now.")
    start = time.time()
    try:
        said, calls = talk.ask()
    except Refused as exc:
        return {"ok": False, "text": str(exc), "seconds": round(time.time() - start, 1)}
    if any(c["name"] == "report_ready" for c in calls):
        return {"ok": True, "text": "", "seconds": round(time.time() - start, 1)}
    return {"ok": False, "seconds": round(time.time() - start, 1),
            "text": "%s answers but did not call the tool it was given: choose a model that works with tools" % name}


def main(argv):
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if argv[:1] == ["--ask"]:
        event = dict(check(argv[1]), step="answer", auth=False)
    else:
        some, silent = found()
        event = {"step": "others", "models": some, "silent": silent}
    print(json.dumps(event, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    import sys
    sys.modules["providers"] = sys.modules["__main__"]
    sys.exit(main(sys.argv[1:]))

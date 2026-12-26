# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Agent access: the live scene of this HybridCAD to a Claude agent over MCP, read only."""
import base64
import hmac
import json
import os
import secrets
import tempfile
import threading
import time

import FreeCAD as App

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
ON_PREF = "AgentAccess"
PORT_PREF = "AgentAccessPort"
DEFAULT_PORT = 47811
CALL_TIMEOUT_S = 20.0
MAX_BODY = 1 << 20
PROTOCOL = "2025-06-18"
NAME = "hybridcad"
MAX_TREE = 2000
MAX_PROPS = 150

_state = {"server": None, "thread": None, "port": None, "calls": 0, "errors": 0, "terminal": False}
_tasks = {}


def say(text):
    App.Console.PrintLog("[HD] agent access: %s\n" % text)


def access_file():
    return os.path.join(App.getUserAppDataDir(), "hd-agent", "access.json")


def token():
    path = access_file()
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f).get("token", "")
        if len(value) >= 32:
            return value
    except (OSError, ValueError):
        pass
    value = secrets.token_hex(32)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"token": value, "made": time.strftime("%Y-%m-%dT%H:%M:%S")}, f)
    return value


def port():
    return int(App.ParamGet(PREF).GetInt(PORT_PREF, DEFAULT_PORT) or DEFAULT_PORT)


def add_command(port_=None):
    return ('claude mcp add --transport http %s http://127.0.0.1:%d/mcp --header "Authorization: Bearer %s"'
            % (NAME, port_ or port(), token()))


class Busy(Exception):
    pass


def on_gui(fn, timeout=None):
    from hybriddesign import main_thread
    timeout = CALL_TIMEOUT_S if timeout is None else timeout
    if main_thread.on_main_thread() or not App.GuiUp:
        return fn()
    done, box = threading.Event(), {"cancelled": False}

    def job():
        if box["cancelled"]:
            done.set()
            return
        try:
            box["value"] = fn()
        except BaseException as exc:
            box["error"] = exc
        finally:
            done.set()

    main_thread.call_on_main(job, label="agent access")
    if not done.wait(timeout):
        box["cancelled"] = True
        raise Busy("HybridCAD is busy (the GUI thread did not answer in %.0f s) - call again" % timeout)
    if "error" in box:
        raise box["error"]
    return box["value"]


def _vec(v):
    return [round(float(v.x), 6), round(float(v.y), 6), round(float(v.z), 6)]


def _doc(name):
    if not name:
        doc = App.ActiveDocument
        if doc is None:
            raise ValueError("no document is open")
        return doc
    docs = App.listDocuments()
    if name in docs:
        return docs[name]
    for doc in docs.values():
        if doc.Label == name or os.path.basename(doc.FileName or "") in (name, name + ".FCStd"):
            return doc
    raise ValueError("no open document %r (open: %s)" % (name, ", ".join(sorted(docs)) or "none"))


def _obj(doc, name):
    obj = doc.getObject(name)
    if obj is None:
        found = doc.getObjectsByLabel(name)
        obj = found[0] if found else None
    if obj is None:
        raise ValueError("no object %r in %s" % (name, doc.Name))
    return obj


def _state_of(obj):
    try:
        return [s for s in obj.State if s in ("Invalid", "Touched", "Error", "Restore", "Recompute")]
    except Exception:
        return []


def _shape_summary(shape):
    if shape is None or shape.isNull():
        return None
    out = {"type": shape.ShapeType, "solids": len(shape.Solids), "faces": len(shape.Faces), "edges": len(shape.Edges)}
    try:
        out["valid"] = bool(shape.isValid())
    except Exception:
        pass
    try:
        out["volume"] = round(float(shape.Volume), 6)
        out["area"] = round(float(shape.Area), 6)
    except Exception:
        pass
    b = shape.BoundBox
    if b.isValid():
        out["bbox"] = {"min": [round(b.XMin, 6), round(b.YMin, 6), round(b.ZMin, 6)],
                       "max": [round(b.XMax, 6), round(b.YMax, 6), round(b.ZMax, 6)]}
    return out


def t_documents(args):
    from hybriddesign.gui import review
    out = {"active": getattr(App.ActiveDocument, "Name", None), "documents": review._documents()}
    try:
        out["versions"] = review._versions()
    except Exception as exc:
        out["versions"] = "not read: %s" % exc
    return out


def _children(obj):
    group = getattr(obj, "Group", None)
    return list(group) if isinstance(group, list) else []


def _node(obj, depth, budget):
    budget[0] -= 1
    node = {"name": obj.Name, "label": obj.Label, "type": obj.TypeId}
    state = _state_of(obj)
    if state:
        node["state"] = state
    try:
        node["visible"] = bool(obj.Visibility)
    except Exception:
        pass
    linked = getattr(obj, "LinkedObject", None)
    if linked is not None and linked is not obj:
        try:
            node["links_to"] = {"doc": linked.Document.Name, "file": linked.Document.FileName, "object": linked.Name,
                                "label": linked.Label}
        except Exception:
            pass
    if obj.TypeId == "PartDesign::Body":
        tip = getattr(obj, "Tip", None)
        node["tip"] = tip.Name if tip is not None else None
    kids = _children(obj)
    if kids:
        if depth <= 0 or budget[0] <= 0:
            node["children_not_listed"] = len(kids)
        else:
            node["children"] = [_node(k, depth - 1, budget) for k in kids]
    return node


def t_tree(args):
    doc = _doc(args.get("document"))
    depth = int(args.get("depth", 6))
    inside = set()
    for obj in doc.Objects:
        for kid in _children(obj):
            inside.add(kid.Name)
    roots = [o for o in doc.Objects if o.Name not in inside and not o.TypeId.startswith("App::Origin")
             and o.TypeId not in ("App::Line", "App::Plane", "App::Point")]
    budget = [MAX_TREE]
    out = {"document": doc.Name, "label": doc.Label, "file": doc.FileName,
           "roots": [_node(o, depth, budget) for o in roots]}
    if budget[0] <= 0:
        out["truncated"] = "more than %d objects - ask for a smaller depth or one object" % MAX_TREE
    return out


def _plain(value):
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    if isinstance(value, App.Vector):
        return _vec(value)
    if isinstance(value, App.Placement):
        return {"position": _vec(value.Base), "axis": _vec(value.Rotation.Axis),
                "angle_deg": round(float(value.Rotation.Angle) * 57.29577951308232, 6)}
    if hasattr(value, "UserString") and hasattr(value, "Value"):
        return value.UserString
    if isinstance(value, App.DocumentObject):
        return {"object": value.Name, "label": value.Label}
    if isinstance(value, (list, tuple)):
        if len(value) > 50:
            return "%d items" % len(value)
        items = [_plain(v) for v in value]
        return items if all(i is not None for i in items) else None
    return None


def t_object(args):
    doc = _doc(args.get("document"))
    obj = _obj(doc, args.get("object", ""))
    out = {"document": doc.Name, "name": obj.Name, "label": obj.Label, "type": obj.TypeId, "state": _state_of(obj),
           "in": [o.Name for o in obj.InList][:50], "out": [o.Name for o in obj.OutList][:50]}
    props = {}
    for prop in obj.PropertiesList:
        if len(props) >= MAX_PROPS:
            out["properties_truncated"] = True
            break
        if prop in ("Shape", "Proxy", "ExpressionEngine", "Label2", "Visibility"):
            continue
        try:
            value = _plain(getattr(obj, prop))
        except Exception:
            continue
        if value is not None and value != "" and value != []:
            props[prop] = value
    out["properties"] = props
    try:
        out["expressions"] = [[p, e] for p, e in obj.ExpressionEngine][:100]
    except Exception:
        pass
    shape = getattr(obj, "Shape", None)
    if shape is not None:
        out["shape"] = _shape_summary(shape)
    if obj.TypeId == "Sketcher::SketchObject":
        cons = []
        for i, c in enumerate(obj.Constraints):
            item = {"index": i, "type": c.Type}
            if c.Name:
                item["name"] = c.Name
            if c.Type in ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle"):
                item["value"] = round(float(c.Value), 6)
            cons.append(item)
        out["sketch"] = {"geometry": len(obj.Geometry), "constraints": cons,
                         "fully_constrained": bool(getattr(obj, "FullyConstrained", False))}
    return out


def t_element(args):
    from hybriddesign.ops import review_element
    doc = _doc(args.get("document"))
    obj = _obj(doc, args.get("object", ""))
    sub = args.get("element", "")
    if not sub:
        raise ValueError("give 'element': Face7, Edge3, Vertex2 - or a path through links: Link.Pad.Face7")
    owner, owner_doc = review_element.owner_of(obj, sub)
    name = review_element.element_of(sub)
    shape = review_element.local_shape(owner)
    sig = review_element.signature_of(shape, name) if shape is not None else None
    if sig is None:
        raise ValueError("%s has no %s" % (owner.Label, name))
    out = {"owner": {"document": owner_doc.Name, "object": owner.Name, "label": owner.Label, "type": owner.TypeId},
           "element": name, "signature": sig}
    try:
        element = shape.getElement(name)
        if element.ShapeType == "Face":
            around = set()
            for edge in element.Edges:
                for i, face in enumerate(shape.Faces):
                    if not face.isSame(element) and any(e.isSame(edge) for e in face.Edges):
                        around.add("Face%d" % (i + 1))
            out["adjacent_faces"] = sorted(around, key=lambda s: int(s[4:]))
        elif element.ShapeType == "Edge":
            out["faces"] = ["Face%d" % (i + 1) for i, face in enumerate(shape.Faces)
                            if any(e.isSame(element) for e in face.Edges)]
    except Exception as exc:
        out["adjacent_not_read"] = str(exc)
    return out


def t_selection(args):
    from hybriddesign.gui import review
    return {"selection": review._selection(), "preselection": review._preselection()}


def t_view(args):
    import FreeCADGui as Gui
    from hybriddesign.gui import review
    view = review._active_view()
    if view is None:
        raise ValueError("no 3D view is active")
    width = max(200, min(2400, int(args.get("width", 1200))))
    height = max(150, min(1600, int(args.get("height", 800))))
    fd, path = tempfile.mkstemp(prefix="hd-agent-", suffix=".png")
    os.close(fd)
    try:
        view.saveImage(path, width, height, "Current")
        with open(path, "rb") as f:
            data = f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    doc = Gui.ActiveDocument
    return {"__image__": base64.b64encode(data).decode("ascii"),
            "about": "the active 3D view of %s, %d x %d" % (doc.Document.Name if doc else "?", width, height)}


def t_reviews(args):
    from hybriddesign import review_box
    from hybriddesign.gui import review
    status = args.get("status")
    out = []
    for path, data in review_box.load_boxes(review.all_boxes()):
        if status and data.get("status") != status:
            continue
        out.append({"id": data.get("id"), "title": data.get("title"), "status": data.get("status"),
                    "category": data.get("category"), "severity": data.get("severity"),
                    "created": data.get("created"), "folder": path,
                    "anchor": (data.get("anchor") or {}).get("sub")})
    out.sort(key=lambda r: r.get("created") or "", reverse=True)
    return {"reviews": out[:int(args.get("limit", 50))], "total": len(out)}


def t_review(args):
    from hybriddesign import review_box
    from hybriddesign.gui import review
    rid = args.get("id", "")
    path, misses = None, []
    for b in review.all_boxes():
        try:
            path = review_box.find_review(b, rid)
            break
        except review_box.UnknownReview as exc:
            misses.append(str(exc))
    if path is None:
        raise ValueError("; ".join(misses) or "no review box")
    data = review_box.read_json(os.path.join(path, "review.json"))
    keep = {k: data.get(k) for k in ("id", "title", "text", "category", "severity", "status", "history", "anchor",
                                      "marks", "element_check", "documents_copied", "project")}
    keep["folder"] = path
    keep["files"] = sorted(os.listdir(path))
    keep["selection"] = (data.get("capture") or {}).get("selection")
    return keep


def t_log(args):
    from hybriddesign.gui import review
    from hybriddesign import review_box
    path = review.log_path()
    lines = review_box.tail_lines(path) if path else []
    n = max(1, min(2000, int(args.get("lines", 200))))
    return {"file": path, "lines": lines[-n:]}


def _schema(props=None, required=()):
    return {"type": "object", "properties": props or {}, "required": list(required)}


DOC = {"type": "string", "description": "a document Name, Label or file name; the active document when left out"}
TOOLS = {
    "documents": (t_documents, "The open documents: file, modified, objects not up to date (Invalid/Touched/Error), "
                  "the active one; versions of HybridDesign, FreeCAD, OCCT.", _schema()),
    "tree": (t_tree, "The model tree of a document: assemblies, parts, bodies, features, links (with the file and "
             "object they show), visibility, state.",
             _schema({"document": DOC, "depth": {"type": "integer", "description": "levels, 6 by default"}})),
    "object": (t_object, "One object: type, state, parameters (lengths, radii, placement, references), expressions, "
               "its shape (solids, faces, volume, bounding box); a sketch's constraints with their values.",
               _schema({"document": DOC, "object": {"type": "string", "description": "Name or Label"}}, ["object"])),
    "element": (t_element, "A face / edge / vertex of an object: surface or curve type, area or length, centre, "
                "normal, radius, axis, the faces around it. The element may be a path through links "
                "('Link.Pad.Face7') - the answer names the object that owns it.",
                _schema({"document": DOC, "object": {"type": "string"},
                         "element": {"type": "string", "description": "Face7, Edge3, Vertex2 or Link.Pad.Face7"}},
                        ["object", "element"])),
    "selection": (t_selection, "What the user has selected now (documents, objects, faces/edges with their "
                  "signature and the point clicked) and what is under the cursor.", _schema()),
    "view": (t_view, "A picture of the active 3D view as the user sees it now (PNG).",
             _schema({"width": {"type": "integer"}, "height": {"type": "integer"}})),
    "reviews": (t_reviews, "The user's remarks (F8) in the review boxes of the open projects: id, title, status, "
                "the element they are about.",
                _schema({"status": {"type": "string", "description": "new, accepted, fixed, ..."},
                         "limit": {"type": "integer"}})),
    "review": (t_review, "One remark by its id: text, category, history, the element, the drawing, the files in "
               "its folder (pictures, log, copies of documents).",
               _schema({"id": {"type": "string"}}, ["id"])),
    "rules": (lambda args: {"rules": __import__("hybriddesign.gui.agent_tools", fromlist=["x"]).rules_text()},
              "HybridCAD's binding modelling rules for agents (component structure, parametrics, checks).", _schema()),
    "capabilities": (lambda args: __import__("hybriddesign.gui.agent_tools", fromlist=["x"]).capabilities(),
                     "What is installed here for an agent: tools, HybridDesign's operations, FreeCAD's workbenches, "
                     "Python packages, programs (FEM solver, mesher, PDF).", _schema()),
    "log": (t_log, "The last lines of FreeCAD.log (Report view messages, Err / Wrn included).",
            _schema({"lines": {"type": "integer", "description": "200 by default"}})),
}


def handle(message, scope=None):
    from hybriddesign.gui import agent_tools
    method = message.get("method")
    mid = message.get("id")
    if mid is None:
        return None
    try:
        if method == "initialize":
            asked = (message.get("params") or {}).get("protocolVersion") or PROTOCOL
            result = {"protocolVersion": asked if asked <= PROTOCOL else PROTOCOL,
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": NAME, "version": _hd_version()},
                      "instructions": _instructions(scope)}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [{"name": name, "description": desc, "inputSchema": schema,
                                 "annotations": {"readOnlyHint": True}}
                                for name, (_fn, desc, schema) in TOOLS.items()]}
            if scope is not None:
                result["tools"] += [{"name": name, "description": desc, "inputSchema": schema,
                                     "annotations": {"readOnlyHint": name in agent_tools.READ}}
                                    for name, (_fn, desc, schema) in scope.tools().items()]
        elif method == "tools/call":
            params = message.get("params") or {}
            result = call_tool(params.get("name", ""), params.get("arguments") or {}, scope)
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "no method %s" % method}}
    except Exception as exc:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "%s: %s" % (type(exc).__name__, exc)}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _instructions(scope):
    from hybriddesign.gui import agent_tools
    if scope is None:
        rules = agent_tools.rules_text()
        return ("The live scene of the user's HybridCAD (FreeCAD + HybridDesign). Read only. `capabilities` lists what "
                "is installed." + ("\n\n" + rules if rules else ""))
    try:
        path = scope.doc().FileName
    except Exception:
        path = None
    return scope.instructions(path)


def _named(label, fn):
    def run():
        from hybriddesign.gui import stall_watch
        with stall_watch.doing(label):
            return fn()
    return run


DOC_TOOLS = ("tree", "object", "element")


def _in_worker(name, arguments, scope):
    from hybriddesign.gui import agent_tools
    if scope is None or getattr(scope, "worker", None) is None:
        return False
    if name in agent_tools.IN_WORKER:
        return True
    return name in DOC_TOOLS and scope.own_document(arguments.get("document"))


def call_tool(name, arguments, scope=None):
    from hybriddesign.gui import agent_tools
    if _in_worker(name, arguments, scope):
        run = lambda: scope.in_worker(name, arguments)
    elif scope is not None and name in scope.tools():
        fn = scope.tools()[name][0]
        if name in agent_tools.OFF_GUI:
            run = lambda: fn(scope, arguments)
        else:
            run = lambda: on_gui(_named("agent " + name, lambda: fn(scope, arguments)),
                                 agent_tools.EDIT_TIMEOUT_S)
    elif name in TOOLS:
        fn = TOOLS[name][0]
        run = lambda: on_gui(_named("agent " + name, lambda: fn(arguments)))
    else:
        names = list(TOOLS) + (list(scope.tools()) if scope is not None else [])
        return {"isError": True, "content": [{"type": "text", "text": "no tool %r (%s)" % (name, ", ".join(names))}]}
    _state["calls"] += 1
    try:
        value = run()
    except Exception as exc:
        _state["errors"] += 1
        lines = [l for l in str(exc).strip().splitlines() if l.strip()]
        say("%s refused: %s: %s" % (name, type(exc).__name__, lines[-1] if lines else ""))
        if scope is not None:
            scope.tool_done(name, arguments, "%s: %s" % (type(exc).__name__, exc), True)
        return {"isError": True, "content": [{"type": "text", "text": "%s: %s" % (type(exc).__name__, exc)}]}
    if scope is not None:
        scope.tool_done(name, arguments, value, False)
    if isinstance(value, dict) and "__image__" in value:
        return {"content": [{"type": "image", "data": value["__image__"], "mimeType": "image/png"},
                            {"type": "text", "text": value.get("about", "")}]}
    if isinstance(value, dict) and "__images__" in value:
        return {"content": [{"type": "text", "text": value.get("about", "")}] +
                [{"type": "image", "data": d, "mimeType": "image/png"} for d in value["__images__"]]}
    text = json.dumps(value, ensure_ascii=False, default=str)

    plain = json.loads(text)
    return {"content": [{"type": "text", "text": text}],
            "structuredContent": plain if isinstance(plain, dict) else {"value": plain}}


def _hd_version():
    try:
        from hybriddesign import VERSION
        return str(VERSION)
    except Exception:
        return "?"


def _make_handler(expected):
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        server_version = "HybridCAD-agent/1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body=None, ctype="application/json"):
            data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))
            self.send_response(code)
            if data:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def _allowed(self):
            host = (self.headers.get("Host") or "").split(":")[0].strip("[]").lower()
            if host not in ("127.0.0.1", "localhost", "::1"):
                self._send(403, {"error": "host %r: only a local client" % host})
                return False
            origin = self.headers.get("Origin")
            if origin and not origin.lower().startswith(("http://127.0.0.1", "http://localhost")):
                self._send(403, {"error": "a browser page of another origin"})
                return False
            given = (self.headers.get("Authorization") or "").encode("utf-8")
            self.scope = None
            for tok, scope in list(_tasks.items()):
                if hmac.compare_digest(given, ("Bearer " + tok).encode("utf-8")):
                    self.scope = scope
                    return True

            if _state["terminal"] and hmac.compare_digest(given, ("Bearer " + expected).encode("utf-8")):
                return True
            self._send(401, {"error": "a token is needed (HybridDesign > Agent Access prints the line)"})
            return False

        def do_GET(self):
            if self._allowed():
                self._send(405, {"error": "POST JSON-RPC to /mcp (no server-sent events)"})

        def do_DELETE(self):
            if self._allowed():
                self._send(405)

        def do_POST(self):
            if not self._allowed():
                return
            if self.path.split("?")[0].rstrip("/") != "/mcp":
                self._send(404, {"error": "the endpoint is /mcp"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY:
                self._send(400, {"error": "a JSON-RPC body of 1..%d bytes" % MAX_BODY})
                return
            try:
                message = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError as exc:
                self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
                return
            if isinstance(message, list):
                answers = [a for a in (handle(m, self.scope) for m in message) if a is not None]
                self._send(200, answers) if answers else self._send(202)
                return
            answer = handle(message, self.scope)
            self._send(202) if answer is None else self._send(200, answer)

    return Handler


def running():
    return _state["server"] is not None


def _server_class():
    import socket
    from http.server import ThreadingHTTPServer

    class Server(ThreadingHTTPServer):
        allow_reuse_address = False

        def server_bind(self):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            ThreadingHTTPServer.server_bind(self)
    return Server


def start(port_=None, terminal=True, quiet=False):
    if running():
        _state["terminal"] = _state["terminal"] or terminal
        return True
    from hybriddesign import main_thread
    main_thread.relay()
    port_ = port() if port_ is None else int(port_)
    try:
        server = _server_class()(("127.0.0.1", port_), _make_handler(token()))
    except OSError as exc:
        if quiet:
            say("127.0.0.1:%d taken (%s)" % (port_, exc))
            return False
        App.Console.PrintError("[HD] Agent Access did not start: 127.0.0.1:%d - %s. Another HybridCAD may hold it; "
                               "set Mod/HybridDesign/%s to another port.\n" % (port_, exc, PORT_PREF))
        return False
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="hd-agent-access", daemon=True)
    thread.start()
    _state.update(server=server, thread=thread, port=server.server_address[1], terminal=bool(terminal))
    say("listening on 127.0.0.1:%d" % _state["port"])
    return True


def ensure_running():
    if running():
        return _state["port"]
    if start(terminal=False, quiet=True) or start(0, terminal=False):
        return _state["port"]
    return None


def url():
    return "http://127.0.0.1:%d/mcp" % _state["port"] if running() else None


def register_task(scope):
    tok = secrets.token_hex(32)
    scope.token = tok
    _tasks[tok] = scope
    return tok


def unregister_task(scope_or_token):
    tok = getattr(scope_or_token, "token", scope_or_token)
    _tasks.pop(tok, None)
    if not _tasks and not _state["terminal"]:
        stop()


def stop():
    server = _state["server"]
    if server is None:
        return
    _state.update(server=None, thread=None, terminal=False)
    try:
        server.shutdown()
        server.server_close()
    except Exception as exc:
        say("stop: %s" % exc)
    say("stopped")


def enabled():
    return App.ParamGet(PREF).GetBool(ON_PREF, False)


def set_enabled(on):
    App.ParamGet(PREF).SetBool(ON_PREF, bool(on))
    if not on:
        _state["terminal"] = False
        if not _tasks:
            stop()
        App.Console.PrintMessage("[HD] Agent Access is off.\n")
        _show("HybridDesign: Agent Access is off")
        return
    if start():
        line = add_command(_state["port"])
        App.Console.PrintMessage("[HD] Agent Access is on (127.0.0.1:%d, read only). In a terminal, once:\n    %s\n"
                                 % (_state["port"], line))
        try:
            from PySide import QtWidgets
            QtWidgets.QApplication.clipboard().setText(line)
            App.Console.PrintMessage("[HD] (the line is in the clipboard)\n")
            _show("HybridDesign: Agent Access is on - the command for your terminal is in the clipboard, paste it there "
                  "once")
        except Exception as exc:
            say("the clipboard was not reached: %s" % exc)
            _show("HybridDesign: Agent Access is on - the command for your terminal is in the Report view")


def sync_command():
    on = enabled() and running()
    try:
        import FreeCADGui as Gui
        command = Gui.Command.get("HD_AgentAccess")
        for action in (command.getAction() if command is not None else []):
            if action.isCheckable() and action.isChecked() != on:
                action.setChecked(on)
    except Exception as exc:
        say("the check mark was not set: %s" % exc)


def _show(text):
    try:
        from hybriddesign.gui import status
        status.show(text, 12000)
    except Exception as exc:
        say("no status bar: %s" % exc)


def install():
    if enabled():
        start()
    try:
        from PySide import QtWidgets
        QtWidgets.QApplication.instance().aboutToQuit.connect(stop)
    except Exception as exc:
        say("no quit hook: %s" % exc)

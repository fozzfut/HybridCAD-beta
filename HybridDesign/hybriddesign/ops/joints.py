# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Joint, As-built Joint and Ground, on top of FreeCAD's Assembly workbench."""
import math

import FreeCAD as App

from hybriddesign import HDError, log, warn
from hybriddesign.ops import absorbed, context, joint_facing, joint_frames, rack_line, refusal, riding

FUSION_TO_FREECAD = {
    "rigid": "Fixed",
    "fixed": "Fixed",
    "revolute": "Revolute",
    "slider": "Slider",
    "cylindrical": "Cylindrical",
    "ball": "Ball",
    "distance": "Distance",
    "parallel": "Parallel",
    "perpendicular": "Perpendicular",
    "angle": "Angle",
    "rack_pinion": "RackPinion",
    "screw": "Screw",
    "gears": "Gears",
    "belt": "Belt",
}
UNSUPPORTED = {
    "planar": "Planar joints are not available; use Parallel plus Distance",
    "pin_slot": "Pin-slot joints are not available; use Cylindrical",
}


_left = set()


def object_left(doc_name):
    _left.add(doc_name)


def forget_solve(assembly):
    if hasattr(assembly, "clearUndo"):
        assembly.clearUndo()


def _mods():
    try:
        import JointObject
        import UtilsAssembly
    except ImportError as exc:
        raise HDError("Assembly workbench modules are not available: %s" % exc)
    if not hasattr(UtilsAssembly.get_element, "stock"):
        UtilsAssembly.get_element = _plain_get_element(UtilsAssembly.get_element)
        UtilsAssembly.generatePropertySettings = _exact_settings(UtilsAssembly.generatePropertySettings)
    follow_first(JointObject)
    return JointObject, UtilsAssembly


def follow_first(JointObject):
    joint_class = JointObject.Joint
    if hasattr(joint_class.onChanged, "stock"):
        return
    changed, execute = joint_class.onChanged, joint_class.execute
    make, connect = joint_class.__init__, joint_class.setJointConnectors
    read, exchange = joint_class.updateJCSPlacements, getattr(joint_class, "ensureUnconnectedIsSecondRef", None)
    flip, restored = joint_class.flipOnePart, joint_class.onDocumentRestored

    def new_joint(self, joint, type_index):
        forget_solve(self.getAssembly(joint))
        make(self, joint, type_index)
        joint_frames.prepare(joint)

    def set_connectors(self, joint, refs):
        if joint.Document.Name in _left:
            _left.discard(joint.Document.Name)
            forget_solve(self.getAssembly(joint))
        done = connect(self, joint, refs)
        if len(refs) > 1:
            joint_facing.remember(joint)
        return done

    def turned_by_the_user(self, joint):
        done = flip(self, joint)
        joint_facing.remember(joint)
        return done

    def file_read(self, joint):
        done = restored(self, joint)
        joint_facing.as_saved(joint)
        return done

    def read_connectors(self, joint):
        joint_frames.settle(joint)
        done = read(self, joint)
        if joint.JointType == "RackPinion":
            rack_line.settle_one(joint)
        return done

    def free_side_second(self, joint):
        with joint_frames.exchanged(joint):
            return exchange(self, joint)

    def offset_typed(self, _quantity):
        if not self.blockOffsetRotation:
            offset = getattr(self.joint, "Offset%d" % (joint_frames.typed_side(self.joint) + 1))
            offset.Base = App.Vector(offset.Base.x, offset.Base.y, self.jForm.offsetSpinbox.property("rawValue"))
            setattr(self.joint, "Offset%d" % (joint_frames.typed_side(self.joint) + 1), offset)

    def turn_typed(self, quantity):
        if joint_frames.typed_side(self.joint):
            return dialog_turn(self, quantity)
        if not self.blockOffsetRotation:
            offset = self.joint.Offset1
            _yaw, pitch, roll = offset.Rotation.getYawPitchRoll()
            offset.Rotation.setYawPitchRoll(self.jForm.rotationSpinbox.property("rawValue"), pitch, roll)
            self.joint.Offset1 = offset
        return None

    def shown_from_the_first_side(self):
        if not joint_frames.typed_side(self.joint):
            held, self.blockOffsetRotation = getattr(self, "blockOffsetRotation", False), True
            self.jForm.offsetSpinbox.setProperty("rawValue", self.joint.Offset1.Base.z)
            self.jForm.rotationSpinbox.setProperty("rawValue", self.joint.Offset1.Rotation.getYawPitchRoll()[0])
            self.blockOffsetRotation = held

    def dialog_opened(self, *args, **kwargs):
        dialog_init(self, *args, **kwargs)
        if not joint_frames.typed_side(self.joint):
            import FreeCADGui as Gui
            Gui.ExpressionBinding(self.jForm.offsetSpinbox).bind(self.joint, "Offset1.Base.z")
            Gui.ExpressionBinding(self.jForm.rotationSpinbox).bind(self.joint, "Offset1.Rotation.Yaw")

    def fields_synced(self):
        dialog_sync(self)
        shown_from_the_first_side(self)

    def fields_filled(self):
        dialog_fill(self)
        shown_from_the_first_side(self)

    def on_changed(self, joint, prop):
        if joint_frames.writing() or prop in ("Reference1", "Reference2") and lost_reference(joint):
            return None
        doc = joint.Document
        if doc is not None and doc.Transacting:
            return None
        if doc is None or doc.Recomputing or App.isRestoring():
            return changed(self, joint, prop)
        with riding.following(doc):
            return changed(self, joint, prop)

    @refusal.one_line()
    def look_and_execute(self, joint):
        if lost_reference(joint):
            from hybriddesign.ops import face_follow
            face_follow.follow_lost(joint)
        gone = _gone(joint)
        if gone and _comes_later(joint):
            return None
        if gone and not joint_frames.let_go(joint):
            raise refusal.Refused("the %s it stood on is gone - edit the joint and pick another, or delete it" % gone)
        done = execute(self, joint)
        joint_facing.about_to_solve(joint)
        said = joint_frames.look_under(joint)
        if said:
            warn("%s: %s" % (joint.Label, said))
            if App.GuiUp:
                from hybriddesign.gui import status
                status.show("HybridDesign: " + said, 15000)
        return done
    on_changed.stock = changed
    joint_class.onChanged = on_changed
    joint_class.execute = look_and_execute
    joint_class.__init__ = new_joint
    joint_class.setJointConnectors = set_connectors
    joint_class.updateJCSPlacements = read_connectors
    joint_class.flipOnePart = turned_by_the_user
    joint_class.onDocumentRestored = file_read
    if exchange is not None:
        joint_class.ensureUnconnectedIsSecondRef = free_side_second
    view_class = getattr(JointObject, "ViewProviderJoint", None)
    if view_class is not None and hasattr(view_class, "getOverlayIcons"):
        overlays = view_class.getOverlayIcons

        def overlay_icons(self):
            out = dict(overlays(self) or {})
            if getattr(self.app_obj, joint_frames.UNSUPPORTED, ""):
                import FreeCADGui as Gui
                out[Gui.IconPosition.TopRight] = ":/icons/Warning.svg"
            return out
        view_class.getOverlayIcons = overlay_icons
    if hasattr(JointObject, "TaskAssemblyCreateJoint"):
        dialog = JointObject.TaskAssemblyCreateJoint
        dialog_init, dialog_turn = dialog.__init__, dialog.onRotationChanged
        dialog_sync, dialog_fill = dialog.updateOffsetWidgets, dialog.updateTaskboxFromJoint
        dialog.__init__, dialog.onOffsetChanged, dialog.onRotationChanged = dialog_opened, offset_typed, turn_typed
        dialog.updateOffsetWidgets, dialog.updateTaskboxFromJoint = fields_synced, fields_filled


def standing_on(body):
    from hybriddesign.ops import face_follow
    out = []
    for joint in body.Document.Objects:
        if not hasattr(joint, "JointType"):
            continue
        rows = {}
        for prop, owner, sub, _kind, name in face_follow._refs(joint):
            if owner is body and prop in ("Reference1", "Reference2"):
                rows.setdefault(prop, []).append((sub, face_follow.describe(body, name)))
        out.extend((joint, prop, found) for prop, found in rows.items() if all(row for _sub, row in found))
    return out


def go_with_pieces(standing, body, kept, pieces):
    from hybriddesign.ops import face_follow
    gone = []
    for joint, prop, rows in standing:
        def names_on(piece):
            return face_follow.find_pair(piece, [row for _sub, row in rows])
        if kept is not None and all(face_follow.lies_in(kept.Shape, row) for _sub, row in rows):
            continue
        there = [(piece, names) for piece, names in ((p, names_on(p)) for p in pieces) if names is not None]
        if len(there) != 1:
            continue
        piece, names = there[0]
        holder, subs = getattr(joint, prop)[0], [str(sub) for sub in getattr(joint, prop)[1]]
        if holder is body:
            holder, path = piece, ""
        else:
            path = subs[0][:subs[0].rfind(".") + 1]
            path = "".join((piece.Name if step == body.Name else step) + "." for step in path.split(".") if step)
            if holder.getSubObject(path, retType=1) is not piece:
                continue
        if len(names) == 1:
            names = names * len(subs)
        gone.append((joint, prop, getattr(joint, prop)))
        setattr(joint, prop, (holder, [path + name for name in names]))
        log("%s went with its face to %s" % (joint.Label, piece.Label))
    return gone


def come_back(gone):
    for joint, prop, was in gone:
        setattr(joint, prop, (was[0], list(was[1])) if isinstance(was, (tuple, list)) else was)


def hand_over(part, body):
    from hybriddesign.ops import component, face_follow
    chain, gone = component.container_chain(body), []
    for joint in component.joints_of(part):
        assembly = component.owner_assembly(joint)
        ground = getattr(joint, "ObjectToGround", None)
        if ground is not None:
            top = component.reference_from_chain(chain, assembly, []) if same_object(ground, part) else None
            if top is not None:
                gone.append((joint, "ObjectToGround", ground))
                joint.ObjectToGround = top[0]
            continue
        for prop in ("Reference1", "Reference2"):
            ref = getattr(joint, prop, None)
            if not ref or ref[0] is None:
                continue
            ends = [component.split_path(ref[0], sub) for sub in ref[1] or [""]]
            if not all(same_object(objs[-1], part) for objs, _element in ends):
                continue
            subs = [element for _objs, element in ends]
            names = face_follow.counterparts(part, subs, body) if all(subs) else subs
            new = component.reference_from_chain(chain, assembly, names) if names else None
            if new is None:
                warn("%s still holds the hidden %s: its place on %s was not found. Edit the joint and pick it again"
                     % (joint.Label, part.Label, body.Label))
                continue
            gone.append((joint, prop, ref))
            stood = joint_frames.whole_frame(ref)
            setattr(joint, prop, (new[0], new[1]))
            stands = joint_frames.whole_frame(new)
            if stood is not None and stands is not None:
                held = "Offset" + prop[-1]
                gone.append((joint, held, App.Placement(getattr(joint, held))))
                setattr(joint, held, stands.inverse() * stood * getattr(joint, held))
    if gone:
        log("%d reference(s) of joints went from %s to %s" % (len(gone), part.Label, body.Label))
    return gone


def lost_reference(joint):
    from hybriddesign.ops import face_follow
    within = False
    for name in ("Reference1", "Reference2"):
        ref = getattr(joint, name, None)
        if ref and len(ref) == 2:
            if any("?" in str(sub) for sub in ref[1]):
                return True
            within = within or any(face_follow.WITHIN in str(name) for name in face_follow.pair_names(ref[1]))
    return within and any(face_follow.WITHIN in name for _prop, _owner, name, _row in face_follow.lost_links(joint))


def _gone(joint):
    out = []
    for name in ("Reference1", "Reference2"):
        ref = getattr(joint, name, None)
        lost = [str(sub) for sub in ref[1] if "?" in str(sub)] if ref and len(ref) == 2 else []
        if lost:
            kind = next((k for k in ("Edge", "Vertex") if k in lost[0].rsplit(".", 1)[-1]), "Face")
            out.append("%s of %s" % (kind.lower(), ref[0].Label))
    return " and the ".join(out)


def _comes_later(joint):
    owners = []
    for name in ("Reference1", "Reference2"):
        ref = getattr(joint, name, None)
        for sub in ref[1] if ref and len(ref) == 2 else ():
            if "?" in str(sub):
                path = str(sub)
                on_it = [ref[0]] + [ref[0].getSubObject(path[:i + 1], retType=1) for i, letter in enumerate(path) if letter == "."]
                bodies = [o if context.is_body(o) else context.linked_body(o) for o in on_it if o is not None]
                owners.append(next((body for body in reversed(bodies) if body is not None), None))
    return bool(owners) and all(body is not None and context.rolled_back(body) for body in owners)


def _plain_get_element(stock):
    def get_element(shape, name):
        from hybriddesign.ops import geometry
        if name.startswith(("Face", "Edge", "Vertex")):
            shape = geometry.unnamed_same(shape)
        return stock(shape, name)
    get_element.stock = stock
    return get_element


def _exact_settings(stock):
    def settings(obj):
        out = []
        for line in stock(obj).split("\n"):
            name = line[4:].split(" = ", 1)[0]
            if " = App.Placement(" in line and hasattr(obj, name):
                place = getattr(obj, name)
                line = "obj.%s = App.Placement(App.Vector%r, App.Rotation%r)" % (name, tuple(place.Base), tuple(place.Rotation.Q))
            out.append(line)
        return "\n".join(out)
    settings.stock = stock
    return settings


def assembly_of(obj):
    return context.nearest_assembly(obj)


nearest_assembly = assembly_of


def ground_assembly(obj):
    if obj is None:
        return None
    return assembly_of(context.parent_container(obj))


def common_assembly(a, b):
    if a is None or b is None:
        return None
    outer = set(o.Name for o in context.enclosing_assemblies(b))
    for asm in context.enclosing_assemblies(a):
        if asm.Name in outer:
            return asm
    return None


def pick_chain(root, subname):
    from hybriddesign.ops import review_element
    if root is None:
        return []
    above = []
    node = context.parent_container(root)
    while node is not None and len(above) < 64:
        above.append(node)
        node = context.parent_container(node)
    above.reverse()
    path = review_element.object_path(subname or "")
    path = ".".join(p for p in path.split(".") if not p.startswith(";"))
    on_path = [root]
    if path:
        try:
            on_path = list(root.getSubObjectList(path)) or [root]
        except Exception as exc:
            log("joint: the path %s of %s could not be walked: %s" % (path, root.Name, exc))
    chain = above + on_path
    for i, obj in enumerate(chain):
        if getattr(obj, "TypeId", "") in context.LINK_TYPES:
            return chain[:i + 1]
    return chain


def _is_plain_group(obj):
    try:
        return bool(obj.isDerivedFrom("App::DocumentObjectGroup"))
    except Exception:
        return False


def picked_component(chain):
    for i in range(len(chain) - 1, -1, -1):
        obj = chain[i]
        if getattr(obj, "TypeId", "") in context.LINK_TYPES or context.is_container(obj):
            return obj
        if context.is_body(obj):
            j = i - 1
            while j >= 0 and _is_plain_group(chain[j]):
                j -= 1
            if j >= 0 and context.is_assembly(chain[j]):
                return obj
    return None


def same_object(a, b):
    if a is None or b is None:
        return False
    try:
        return a.Document.Name == b.Document.Name and a.Name == b.Name
    except Exception:
        return a is b


def chains_assembly(chain1, chain2):
    for obj in reversed(chain1 or []):
        if context.is_assembly(obj) and any(same_object(obj, o) for o in (chain2 or [])):
            return obj
    return None


def _asm_for(obj, other=None):
    asm = common_assembly(obj, other) if other is not None else None
    asm = asm or assembly_of(obj)
    if asm is not None:
        return asm
    doc = getattr(obj, "Document", None)
    if doc is None:
        raise HDError("%s is not a document object" % (obj,),
                      "A joint reference must be an object or (object, 'FaceN')")
    return context.ensure_root(doc)


def _path_from(assembly, obj):
    chain = []
    node = obj
    while node is not None and node is not assembly:
        chain.append(node.Name)
        node = context.parent_container(node)
    if node is not assembly:
        raise HDError("%s is not inside assembly %s" % (obj.Label, assembly.Label),
                      "Move the part into the assembly first")
    return "".join(n + "." for n in reversed(chain))


def make_ref(assembly, obj, sub="", snap=None):
    _, UtilsAssembly = _mods()
    absorbed.refuse_used_up(context.body_of(obj))
    if context.is_body(obj) and sub and obj.Tip is not None and not sub.startswith(obj.Tip.Name + "."):
        path = _path_from(assembly, obj) + obj.Tip.Name + "." + sub
    else:
        path = _path_from(assembly, obj) + (sub or "")
    comp, new_sub = UtilsAssembly.getComponentReference(assembly, assembly, path)
    if not comp:
        raise HDError("Cannot reference %s %s inside %s" % (obj.Label, sub, assembly.Label))
    if snap:
        snap_path = new_sub.rsplit(".", 1)[0] + "." + snap if "." in new_sub else snap
    else:
        snap_path = new_sub
    return [comp, [new_sub, snap_path]]


def _ref_arg(assembly, ref):
    if isinstance(ref, (tuple, list)) and len(ref) == 2 and hasattr(ref[0], "TypeId"):
        if isinstance(ref[1], (list, tuple)):
            return [ref[0], list(ref[1])]
        return make_ref(assembly, ref[0], ref[1])
    if hasattr(ref, "TypeId"):
        return make_ref(assembly, ref, "")
    raise HDError("Joint reference must be (object, 'FaceN') or an object")


def _new_joint(assembly, type_name, label):
    JointObject, _ = _mods()
    jg = context.joint_group(assembly)
    label = label or context.next_label(assembly.Document, "Joint")
    j = jg.newObject("App::FeaturePython", "Joint")
    j.Label = label
    JointObject.Joint(j, JointObject.JointTypes.index(type_name))
    if App.GuiUp and j.ViewObject is not None:
        try:
            JointObject.ViewProviderJoint(j.ViewObject)
        except Exception as exc:
            log("ViewProviderJoint failed: %s" % exc)
    return j


def _same_ref(a, b):
    if a is None or b is None:
        return False
    try:
        return (getattr(a[0], "Name", None) == getattr(b[0], "Name", None)
                and list(a[1]) == list(b[1]))
    except Exception:
        return False


def _ref_slot(joint_obj, ref):
    if _same_ref(joint_obj.Reference2, ref):
        return 2
    if _same_ref(joint_obj.Reference1, ref):
        return 1
    return 0


def components(assembly):
    out = []
    for o in (getattr(assembly, "Group", []) or []):
        if o.TypeId in (context.JOINT_GROUP_TYPE, "App::Origin"):
            continue
        if hasattr(o, "Placement"):
            out.append(o)
    return out


def _restore_placements(components, before):
    moved = []
    for o in components:
        was = before.get(o.Name)
        if was is None:
            continue
        if (o.Placement.Base - was.Base).Length > 1e-12 or not o.Placement.Rotation.isSame(was.Rotation, 1e-12):
            o.Placement = was
            moved.append(o.Label)
    return moved


def _offset_placement(offset, angle):
    if offset is None:
        base = App.Vector(0, 0, 0)
    elif isinstance(offset, (int, float)):
        base = App.Vector(0, 0, float(offset))
    else:
        base = App.Vector(*[float(v) for v in offset])
    rot = App.Rotation(App.Vector(0, 0, 1), float(angle or 0.0))
    return App.Placement(base, rot)


def joint(kind, ref_a, ref_b, *, assembly=None, offset=0.0, angle=0.0, flip=False, limits=None,
          length_limits=None, distance=None, name=None, solve=True):
    k = kind.lower()
    if k in UNSUPPORTED:
        raise HDError("%s joint is not supported" % kind, UNSUPPORTED[k])
    if k not in FUSION_TO_FREECAD:
        raise HDError("Unknown joint type %s" % kind, "One of: %s" % ", ".join(sorted(FUSION_TO_FREECAD)))
    first = ref_a[0] if isinstance(ref_a, (tuple, list)) else ref_a
    second = ref_b[0] if isinstance(ref_b, (tuple, list)) else ref_b
    asm = assembly if assembly is not None else _asm_for(first, second)
    r1 = _ref_arg(asm, ref_a)
    r2 = _ref_arg(asm, ref_b)
    doc = asm.Document
    if assembly is None and same_object(r1[0], r2[0]):
        raise HDError("Both sides of the joint are on %s: %s moves as one piece" % (r1[0].Label, r1[0].Label),
                      "Give an element of two different components of %s" % asm.Label)
    fc_type = FUSION_TO_FREECAD[k]

    if limits and len(limits) == 2 and fc_type not in ("Revolute", "Cylindrical", "Ball", "Slider"):
        raise HDError("%s joints have no limits" % kind,
                      "Limits are for revolute, cylindrical, ball and slider joints")
    movable = components(asm)
    started_at = {o.Name: App.Placement(o.Placement) for o in movable}
    grounded_at = {o.Name: started_at[o.Name] for o in grounded_parts(asm) if o.Name in started_at}
    if riding.make_ready(doc, (r1, r2), asm):
        doc.recompute()
    bound = riding.bound(doc)
    with riding.following(doc):
        j = _new_joint(asm, fc_type, name or context.next_label(doc, "Joint"))
        if distance is not None and fc_type in TRANSMISSION_JOINTS:
            j.Distance = float(distance)
        if limits and len(limits) == 2:
            lo, hi = limits
            if fc_type in ("Revolute", "Cylindrical", "Ball"):
                j.EnableAngleMin, j.AngleMin = True, float(lo)
                j.EnableAngleMax, j.AngleMax = True, float(hi)
            else:
                j.EnableLengthMin, j.LengthMin = True, float(lo)
                j.EnableLengthMax, j.LengthMax = True, float(hi)
        if length_limits and len(length_limits) == 2 and fc_type in ("Slider", "Cylindrical"):
            lo, hi = length_limits
            j.EnableLengthMin, j.LengthMin = True, float(lo)
            j.EnableLengthMax, j.LengthMax = True, float(hi)
        try:
            _check_elements(r1)
            _check_elements(r2)
            j.Proxy.setJointConnectors(j, [r1, r2])
        except Exception as exc:
            doc.removeObject(j.Name)
            raise HDError("Joint references could not be resolved: %s" % exc,
                          "Pick faces, edges or vertices of two different parts inside the assembly")
        if distance is not None and hasattr(j, "Distance"):
            j.Distance = float(distance)
        if offset or angle:
            slot = _ref_slot(j, r2) or 2
            setattr(j, "Offset%d" % slot, joint_frames.with_centre(j, slot, _offset_placement(offset, angle)))
        if flip:
            try:
                j.Proxy.flipOnePart(j)
            except Exception as exc:
                log("flip failed: %s" % exc)
        doc.recompute()
        if solve:
            from hybriddesign.ops import joint_chains
            res = joint_chains.solve(asm)
            if res in joint_chains.SOLVED:
                res = 0
            if res == 0 and _moved_grounds(movable, grounded_at):
                res = -1
            tied = next((t for t in bound if not riding.stands(t[0], t[3])), None) if res == 0 else None
            if res != 0 or tied:
                label = j.Label
                doc.removeObject(j.Name)
                _restore_placements(movable, started_at)
                doc.recompute()
                asm.solve()
                if tied:
                    raise HDError("%s was removed again: it would move %s, and %s stands on a plane outside it at an offset "
                                  "set by an expression (%s)" % (label, tied[0].Label, tied[1].Label, tied[2]),
                                  "Clear that expression of %s, or ground %s and let the other part move"
                                  % (tied[1].Label, tied[0].Label))
                raise HDError("Assembly could not be solved after %s; the joint was removed again" % label,
                              "Check for conflicting joints, or ground a different part")
        log("joint %s (%s) %s <-> %s" % (j.Label, j.JointType, r1[0].Label, r2[0].Label))
        return j


def _check_elements(ref):
    comp, subs = ref[0], (ref[1] if len(ref) > 1 else None) or []
    for sub in subs:
        prefix, _, elt = str(sub).rpartition(".")
        kind = elt.rstrip("0123456789")
        if kind not in ("Face", "Edge", "Vertex") or kind == elt:
            continue
        owner = comp.getSubObject(prefix + "." if prefix else "", retType=1) if prefix else comp
        shape = getattr(owner, "Shape", None)
        if shape is None or shape.isNull():
            continue

        from hybriddesign.ops import geometry
        geometry.unnamed(shape).getElement(elt)


def _moved_grounds(components, grounded_at, tol=1e-6):
    for o in components:
        was = grounded_at.get(o.Name)
        if was is None:
            continue
        if (o.Placement.Base - was.Base).Length > tol or not o.Placement.Rotation.isSame(was.Rotation, 1e-9):
            return True
    return False


def jcs_placement(joint_obj, index):
    _, UtilsAssembly = _mods()
    ref = joint_obj.Reference1 if index == 0 else joint_obj.Reference2
    stored = joint_obj.Placement1 if index == 0 else joint_obj.Placement2
    if ref is None or getattr(joint_obj, "Detach1" if index == 0 else "Detach2", False):
        return stored
    return UtilsAssembly.findPlacement(ref, joint_obj.JointType == "Distance") * joint_frames.offset(joint_obj, index)


def jcs_global(joint_obj, index):
    _, UtilsAssembly = _mods()
    ref = joint_obj.Reference1 if index == 0 else joint_obj.Reference2
    return UtilsAssembly.getJcsGlobalPlc(jcs_placement(joint_obj, index), ref)


COINCIDENT_JOINTS = ("Fixed", "Revolute", "Ball")
RESIDUAL_TOL = 1e-6


def residuals(assemblies):
    out = []
    for asm in assemblies:
        group = context.find_joint_group(asm)
        for j in (getattr(group, "Group", []) or []):
            if getattr(j, "JointType", None) not in COINCIDENT_JOINTS:
                continue
            if getattr(j, "Suppressed", False):
                continue
            try:
                d = (jcs_global(j, 0).Base - jcs_global(j, 1).Base).Length
            except Exception as exc:
                log("could not measure %s: %s" % (getattr(j, "Label", "?"), exc))
                continue
            out.append((j, d))
    return out


def apart(assembly):
    rows = [(j, d) for j, d in residuals([assembly]) if d > 1e-4 and not lost_reference(j)]
    bad = sorted(((d, j.Label) for j, d in rows), reverse=True)
    if not bad:
        over = ", ".join(j.Label for j in joint_facing.turned_over(assembly))
        return "%s: a part is turned over by 180 degrees - turn it back, or reverse the joint" % over if over else ""
    loose = [j for j, _d in rows if not all(
        assembly.isPartConnected(ref[0]) for ref in (j.Reference1, j.Reference2) if ref)]
    names = ", ".join(label for _d, label in bad)
    return "%s: the two sides are %.4g mm apart - %s" % (
        names, bad[0][0], "ground one of the parts" if len(loose) == len(bad) else
        "%s other joints of the same parts: edit or delete one" % ("it contradicts" if len(bad) == 1 else "they contradict each other or"))


def _bare_jcs_global(joint_obj, index):
    _, UtilsAssembly = _mods()
    ref = joint_obj.Reference1 if index == 0 else joint_obj.Reference2
    plc = UtilsAssembly.findPlacement(ref, getattr(joint_obj, "JointType", "") == "Distance")
    return UtilsAssembly.getJcsGlobalPlc(plc, ref)


def as_built(kind, ref_a, ref_b, *, assembly=None, name=None):
    k = kind.lower()
    if k not in FUSION_TO_FREECAD or k in UNSUPPORTED:
        raise HDError("Unknown or unsupported joint type %s" % kind)
    first = ref_a[0] if isinstance(ref_a, (tuple, list)) else ref_a
    second = ref_b[0] if isinstance(ref_b, (tuple, list)) else ref_b
    asm = assembly if assembly is not None else _asm_for(first, second)
    r1 = _ref_arg(asm, ref_a)
    r2 = _ref_arg(asm, ref_b)
    doc = asm.Document
    movable = components(asm)
    as_built_at = {o.Name: App.Placement(o.Placement) for o in movable}
    if riding.make_ready(doc, (r1, r2), asm):
        doc.recompute()
    with riding.following(doc):
        j = _new_joint(asm, FUSION_TO_FREECAD[k], name or context.next_label(doc, "Joint"))
        j.Reference1 = r1
        j.Reference2 = r2
        doc.recompute([j])
        j.Proxy.setJointConnectors(j, [r1, r2])
        _restore_placements(movable, as_built_at)
        if j.JointType in joint_frames.MEET:
            joint_frames.hold_as_built(j, (_ref_slot(j, r2) or 2) - 1)
        else:
            j.Offset1 = _bare_jcs_global(j, 0).inverse() * _bare_jcs_global(j, 1)
            if not j.Offset2.isIdentity():
                j.Offset2 = App.Placement()
        j.Proxy.updateJCSPlacements(j)
        joint_facing.remember(j)
        doc.recompute()

        from hybriddesign.ops import joint_chains
        if asm.solve(True) not in joint_chains.SOLVED:
            raise HDError("Assembly could not be solved after as-built %s" % j.Label)
        return j


def grounded_parts(assembly):
    group = context.find_joint_group(assembly) if assembly is not None else None
    out = []
    for o in (getattr(group, "Group", []) or []):
        target = getattr(o, "ObjectToGround", None)
        if target is not None:
            out.append(target)
    return out


def grounded_joint_of(obj):
    asm = ground_assembly(obj)
    group = context.find_joint_group(asm) if asm is not None else None
    for o in (getattr(group, "Group", []) or []):
        target = getattr(o, "ObjectToGround", None)
        if target is not None and target.Name == obj.Name:
            return o
    return None


def release_placement_lock(comp):
    if comp is None:
        return False
    try:
        if "ReadOnly" not in comp.getPropertyStatus("Placement"):
            return False
        comp.setPropertyStatus("Placement", "-ReadOnly")
        return True
    except Exception as exc:
        log("could not clear the Placement lock of %s: %s" % (getattr(comp, "Label", comp), exc))
        return False


def ground_target(obj, assembly=None):
    asm = assembly if assembly is not None else (ground_assembly(obj) or _asm_for(obj))
    comp = obj
    while comp is not None and context.parent_container(comp) is not asm:
        comp = context.parent_container(comp)
    if comp is None:
        raise HDError("%s is not inside assembly %s" % (obj.Label, asm.Label),
                      "Ground a component that sits directly in %s" % asm.Label)
    return asm, comp


def ground_together(objs):
    comps = []
    for obj in objs:
        _asm, comp = ground_target(obj)
        if all(comp is not c for c in comps):
            comps.append(comp)
    free = [c for c in comps if not is_grounded(c)]
    for comp in free or comps:
        ground(comp)
    return (free, []) if free else ([], comps)


def ground(obj, *, assembly=None):
    JointObject, _ = _mods()
    asm, comp = ground_target(obj, assembly)
    existing = grounded_joint_of(comp)
    doc = asm.Document
    if existing is not None:
        release_placement_lock(comp)
        doc.removeObject(existing.Name)
        doc.recompute()
        log("released the ground of %s in %s" % (comp.Label, asm.Label))
        return None
    g = context.joint_group(asm).newObject("App::FeaturePython", "GroundedJoint")
    g.Label = "Ground %s" % comp.Label
    JointObject.GroundedJoint(g, comp)
    if App.GuiUp and g.ViewObject is not None:
        try:
            JointObject.ViewProviderGroundedJoint(g.ViewObject)
        except Exception as exc:
            log("ViewProviderGroundedJoint failed: %s" % exc)
    from hybriddesign.ops import joint_chains
    joint_chains.solve(asm, first=True)
    doc.recompute()
    if comp is obj:
        log("grounded %s in %s" % (comp.Label, asm.Label))
    elif context.is_assembly(comp):
        warn("grounded the whole sub-assembly %s, not %s: %s is not a direct child of %s"
             % (comp.Label, obj.Label, obj.Label, asm.Label))
    else:
        log("grounded %s in %s (asked for %s, which sits inside it)" % (comp.Label, asm.Label, obj.Label))
    return g


def is_grounded(obj):
    return grounded_joint_of(obj) is not None


def _detached_joints(assembly):
    try:
        from hybriddesign.ops import subassembly
    except ImportError:
        return []
    finder = getattr(subassembly, "detached_joints", None)
    if finder is None:
        return []
    return list(finder(assembly) or [])


def real_joints(assembly):
    group = context.find_joint_group(assembly) if assembly is not None else None
    return [o for o in (getattr(group, "Group", []) or []) if hasattr(o, "JointType")]


def _entry_label(entry):
    j = entry[0] if isinstance(entry, (tuple, list)) and entry else entry
    return getattr(j, "Label", str(j))


def solve(assembly):
    detached = _detached_joints(assembly)
    if detached:
        labels = ", ".join(sorted(set(_entry_label(e) for e in detached)))
        raise HDError("%s cannot be solved: %s names a component that is not a direct child of it"
                      % (assembly.Label, labels),
                      "The solver would move that component in the wrong frame; re-target the "
                      "joint at the container the component sits in now, or delete it")
    if not grounded_parts(assembly) and real_joints(assembly):
        warn("%s has joints but nothing grounded: solve() moves nothing and still returns 0"
             % assembly.Label)
    from hybriddesign.ops import joint_chains
    with riding.following(assembly.Document):
        return joint_chains.solve(assembly)


TRANSMISSION_JOINTS = ("Screw", "RackPinion", "Gears", "Belt")

SLIDING_JOINTS = ("Slider", "Cylindrical")

GUIDED_TRANSMISSIONS = ("Screw", "RackPinion")

AXIS_TOL = 1e-6


def is_transmission(joint_obj):
    return getattr(joint_obj, "JointType", None) in TRANSMISSION_JOINTS


def jcs_axis(joint_obj, index):
    plc = jcs_global(joint_obj, index)
    return plc.Base, plc.Rotation.multVec(App.Vector(0, 0, 1))


def _axis_gap(a, b):
    (pa, da), (pb, db) = a, b
    d = pb - pa
    return (d - da * d.dot(da)).Length, 1.0 - abs(da.dot(db))


def _sibling_joints(joint_obj):
    group = context.find_joint_group(assembly_of(joint_obj))
    return [o for o in (getattr(group, "Group", []) or []) if hasattr(o, "JointType")]


def guiding_slider(joint_obj):
    best = (None, None, None)
    for index in (0, 1):
        ref = joint_obj.Reference1 if index == 0 else joint_obj.Reference2
        if ref is None:
            continue
        part = ref[0]
        mine = jcs_axis(joint_obj, index)
        for other in _sibling_joints(joint_obj):
            if other is joint_obj or other.JointType not in SLIDING_JOINTS:
                continue
            if getattr(other, "Suppressed", False):
                continue
            for k in (0, 1):
                oref = other.Reference1 if k == 0 else other.Reference2
                if oref is None or oref[0] is not part:
                    continue
                gap, tilt = _axis_gap(mine, jcs_axis(other, k))
                if gap < AXIS_TOL and tilt < AXIS_TOL:
                    return other, gap, tilt
                if best[1] is None or gap < best[1]:
                    best = (other, gap, tilt)
    return best


def reaches_solver(joint_obj):
    if getattr(joint_obj, "JointType", None) not in GUIDED_TRANSMISSIONS:
        return True
    _slider, gap, tilt = guiding_slider(joint_obj)
    return gap is not None and gap < AXIS_TOL and tilt < AXIS_TOL


_MESH_SIGN = {"Gears": -1.0, "Belt": 1.0}


SIMULATION_NOTES = {
    "Screw": "A kinematic Simulation does transmit it exactly (measured 2.000000 and 8.000000 mm "
             "of travel per turn at pitches of 2.000 and 8.000 mm); Solve cannot.",
    "RackPinion": "A kinematic Simulation does transmit it exactly (measured 62.831853 and "
                  "25.132741 mm of rack travel per pinion turn at pitch radii of 10.000 and "
                  "4.000 mm, i.e. 2*pi*r); Solve cannot.",
    "Gears": "A kinematic Simulation does transmit it exactly (measured follower/driver "
             "-2.00000, -0.50000 and -1.00000 for radii 20/10, 20/40 and 5/5 mm, i.e. -r1/r2); "
             "Solve cannot.",
    "Belt": "A kinematic Simulation does transmit it exactly (measured follower/driver +2.00000, "
            "+0.50000 and +1.00000 for radii 20/10, 20/40 and 5/5 mm, i.e. +r1/r2 - belt pulleys "
            "turn the same way, gears the opposite way); Solve cannot.",
}


def simulation_note(joint_obj):
    return SIMULATION_NOTES.get(getattr(joint_obj, "JointType", None), "")


def _ratio_words(joint_obj):
    kind = joint_obj.JointType
    if kind == "Screw":
        pitch = float(getattr(joint_obj, "Distance", 0.0))
        return ("pitch %.3f mm" % pitch,
                "measured 0.000000 mm of travel for a full turn, where the pitch asks for %.6f mm"
                % pitch)
    if kind == "RackPinion":
        radius = float(getattr(joint_obj, "Distance", 0.0))
        return ("pitch radius %.3f mm" % radius,
                "measured 0.000000 mm of rack travel for a +90.000000 deg turn of the pinion, "
                "where that radius asks for %.6f mm" % (math.pi * radius / 2.0))
    r1 = float(getattr(joint_obj, "Distance", 0.0))
    r2 = float(getattr(joint_obj, "Distance2", 0.0))
    words = "radii %.3f / %.3f mm" % (r1, r2)
    if not r2:
        return (words, "it states no ratio at all: its second radius is 0.000 mm")
    asks = _MESH_SIGN.get(kind, -1.0) * 30.0 * r1 / r2
    return (words,
            "measured 0.000000 deg of follower rotation for a +30.000000 deg turn of the driver, "
            "where these radii ask for %+.6f deg" % asks)


def ratio_problem(joint_obj):
    kind = getattr(joint_obj, "JointType", None)
    if kind not in ("Gears", "Belt") or float(getattr(joint_obj, "Distance2", 0.0)):
        return None
    return ("%s (%s, radii %.3f / %.3f mm) states no ratio at all: its second radius is "
            "0.000 mm. Measured on 1.1.1, that does not merely transmit nothing - it breaks the "
            "solve: root.solve() returned -1 on a two-gear assembly that returns 0 with the same "
            "joint given a second radius. Set Distance2 to the follower's pitch radius."
            % (joint_obj.Label, kind, float(getattr(joint_obj, "Distance", 0.0)),
               float(getattr(joint_obj, "Distance2", 0.0))))


def transmission_problem(joint_obj):
    if not is_transmission(joint_obj) or getattr(joint_obj, "Suppressed", False):
        return None
    broken = ratio_problem(joint_obj)
    if broken:
        return broken
    kind = joint_obj.JointType
    ratio, travel = _ratio_words(joint_obj)
    note = simulation_note(joint_obj)
    ignores = ("FreeCAD 1.1.1's assembly solver ignores %s and %s joints - %s"
               % (", ".join(TRANSMISSION_JOINTS[:-1]), TRANSMISSION_JOINTS[-1], travel))
    if not reaches_solver(joint_obj):
        slider, gap, _tilt = guiding_slider(joint_obj)
        where = ("its slider %s runs %.6f mm off that axis" % (slider.Label, gap)
                 if slider is not None else "neither of its parts carries a Slider at all")
        return ("%s (%s, %s) never reaches the solver: FreeCAD 1.1.1 keeps a %s joint only when "
                "its sliding part is guided by a Slider on the same axis, and %s. Even when it is "
                "kept it would drive nothing: %s. %s"
                % (joint_obj.Label, kind, ratio, kind, where, ignores, note))
    return ("%s (%s, %s) transmits nothing under Solve: %s. %s"
            % (joint_obj.Label, kind, ratio, ignores, note))


def transmission_joints(assemblies):
    out = []
    for asm in assemblies:
        group = context.find_joint_group(asm)
        for j in (getattr(group, "Group", []) or []):
            if is_transmission(j) and not getattr(j, "Suppressed", False):
                out.append(j)
    return out


def transmission_report(assemblies):
    out = []
    for j in transmission_joints(assemblies):
        try:
            sentence = transmission_problem(j)
        except Exception as exc:
            log("could not read %s: %s" % (getattr(j, "Label", "?"), exc))
            continue
        if sentence:
            out.append((j, sentence))
    return out


def transmission_note(assemblies):
    found = transmission_joints(assemblies)
    if not found:
        return ""
    return ("; %d transmission joint%s (%s) %s inert in this FreeCAD and cannot be measured"
            % (len(found), "" if len(found) == 1 else "s",
               ", ".join("%s, %s" % (j.Label, j.JointType) for j in found),
               "is" if len(found) == 1 else "are"))

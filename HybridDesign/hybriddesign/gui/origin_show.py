# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An origin's planes or axes in the 3D view for as long as a command asks for one."""
import FreeCAD as App


def _write_visibility(vobj, value):
    vobj.setPropertyStatus("Visibility", "NoModify")
    try:
        vobj.Visibility = value
    finally:
        vobj.setPropertyStatus("Visibility", "-NoModify")


def _child_group(switch, roots):
    from pivy import coin
    for i in range(switch.getNumChildren()):
        child = switch.getChild(i)
        if getattr(child, "findChild", None) is None:
            if not child.isOfType(coin.SoGroup.getClassTypeId()):
                continue
            child = coin.cast(child, child.getTypeId().getName().getString())
        if any(child.findChild(root) >= 0 for root in roots):
            return i, child
    return None, None


def plane_scale(plane):
    from pivy import coin
    search = coin.SoSearchAction()
    search.setType(coin.SoType.fromName(coin.SbName("SoShapeScale")))
    search.setSearchingAll(True)
    search.apply(plane.ViewObject.RootNode)
    path = search.getPath()
    return path.getTail() if path is not None else None


def _picture(feature):
    from pivy import coin
    scale = plane_scale(feature)
    return coin.cast(scale, "SoBaseKit").getPart("shape", False) if scale is not None else None


def plane_parts(plane):
    from pivy import coin
    shape = _picture(plane)
    if shape is None:
        return None
    parts, group = [shape], None
    for kind in (coin.SoPickStyle, coin.SoSwitch, coin.SoTranslation):
        search = coin.SoSearchAction()
        search.setType(kind.getClassTypeId())
        search.setSearchingAll(True)
        search.apply(shape)
        if search.getPath() is None:
            return None
        parts.append(search.getPath().getTail())
        if group is None:
            group = coin.cast(search.getPath().getNodeFromTail(1), "SoGroup")
    return parts + [group]


def axis_line(axis):
    from pivy import coin
    shape = _picture(axis)
    if shape is None:
        return None
    search = coin.SoSearchAction()
    search.setType(coin.SoIndexedLineSet.getClassTypeId())
    search.setSearchingAll(True)
    search.apply(shape)
    path = search.getPath()
    return (shape, path.getTail(), coin.cast(path.getNodeFromTail(1), "SoGroup")) if path is not None else None


class PartFirst(object):
    def __init__(self, body, plane):
        self.body, self.placement = body, plane.Placement
        self.last = (None, False)

    def node(self):
        from pivy import coin
        node = coin.SoCallback()
        node.setCallback(self._visited, None)
        return node

    def forget(self):
        self.body = None

    def _visited(self, _data, action):
        from pivy import coin
        if self.body is None or not action.isOfType(coin.SoRayPickAction.getClassTypeId()):
            return
        try:
            if self._part_is_under(coin.cast(action, "SoRayPickAction")):
                coin.SoPickStyleElement.set(action.getState(), coin.SoPickStyleElement.UNPICKABLE)
        except Exception as exc:
            App.Console.PrintLog("[HD] what is behind an origin's plane was not found: %s\n" % exc)
            self.body = None

    def _part_is_under(self, pick):
        from pivy import coin
        from hybriddesign.gui import model_revision
        pick.setObjectSpace()
        line = pick.getLine()
        start, way = App.Vector(*line.getPosition().getValue()), App.Vector(*line.getDirection().getValue())
        if abs(way.z) < 1e-9:
            return False
        at = start - way * (start.z / way.z)
        if max(abs(at.x), abs(at.y)) > 70.0:
            return False
        size = App.Vector(*coin.SoModelMatrixElement.get(pick.getState()).getValue()[0][:3]).Length
        start = self.placement.multVec(start * size)
        way = self.placement.Rotation.multVec(way)
        key = tuple(start) + tuple(way) + (model_revision.value(),)
        if self.last[0] != key:
            self.last = (key, self._hits(start, way, pick.getViewportRegion()))
        return self.last[1]

    def _hits(self, start, way, region):
        from pivy import coin
        from hybriddesign.ops import sketch
        nearest = None
        for obj in self.body.Group:
            view = obj.ViewObject
            if view is None or not view.Visibility or not obj.isDerivedFrom("Part::Feature"):
                continue
            if obj.TypeId == "Sketcher::SketchObject" or not obj.Shape.Solids:
                continue
            ray = coin.SoRayPickAction(region)
            ray.setRay(coin.SbVec3f(*start), coin.SbVec3f(*way))
            ray.apply(view.RootNode)
            hit = ray.getPickedPoint()
            if hit is None or not hit.getDetail().isOfType(coin.SoFaceDetail.getClassTypeId()):
                continue
            far = (App.Vector(*hit.getPoint().getValue()) - start).dot(way)
            if nearest is None or far < nearest[0]:
                nearest = far, obj, coin.cast(hit.getDetail(), "SoFaceDetail").getPartIndex() + 1
        return nearest is not None and sketch.is_flat(nearest[1].Shape.getElement("Face%d" % nearest[2]))


def _handle(at):
    from pivy import coin
    node = coin.SoSeparator()
    unseen, on_top, around, corners = coin.SoDrawStyle(), coin.SoPickStyle(), coin.SoShapeHints(), coin.SoCoordinate3()
    unseen.style = coin.SoDrawStyle.INVISIBLE
    on_top.style = coin.SoPickStyle.SHAPE_ON_TOP
    around.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
    x, y = 2 * at[0], 2 * at[1]
    corners.point.setValues(0, 4, [(x - 18, y - 4, 0), (x + 4, y - 4, 0), (x + 4, y + 12, 0), (x - 18, y + 12, 0)])
    for child in (unseen, on_top, around, corners, coin.SoFaceSet()):
        node.addChild(child)
    return node


def _body_of(origin):
    from hybriddesign.ops import context
    owner = next((o for o in origin.InList if getattr(o, "Origin", None) == origin), None)
    return owner if owner is not None and context.is_body(owner) else None


def origin_display(origin):
    vobj = origin.ViewObject
    switch = vobj.SwitchNode
    features = [f for f in origin.OriginFeatures if getattr(f, "ViewObject", None) is not None]
    _index, group = _child_group(switch, [f.ViewObject.RootNode for f in features])
    on = switch.whichChild.getValue() >= 0
    out = [on]
    for f in origin.OriginFeatures:
        fv = getattr(f, "ViewObject", None)
        out.append(bool(on and fv is not None and group is not None and group.findChild(fv.RootNode) >= 0
                        and fv.SwitchNode.whichChild.getValue() >= 0))
    return out


def show_of(body, kind):
    import FreeCADGui as Gui
    origin = getattr(body, "Origin", None)
    if origin is None or origin.Document.Partial or Gui.ActiveDocument is None \
            or origin.Document != Gui.ActiveDocument.Document:
        return None
    show = OriginShow(origin)
    try:
        show.show(kind)
    except Exception as exc:
        App.Console.PrintWarning("[HD] the origin of %s could not be shown: %s\n" % (body.Label, exc))
        show.put_back()
        return None
    return show


class OriginShow(object):
    def __init__(self, origin):
        self.origin = origin
        self.vobj = origin.ViewObject
        self.was = bool(self.vobj.Visibility)
        self.switch = self.vobj.SwitchNode
        self.which = self.switch.whichChild.getValue()
        self.turned = False
        self.removed = []
        self.enlarged = []
        from hybriddesign.gui import held_nodes
        self.held = held_nodes.Held()
        self.behind = []
        self.handles = held_nodes.Inserted()
        self.first = []
        self.lines = []

    def show(self, kind="App::Plane"):
        features = [f for f in self.origin.OriginFeatures if getattr(f, "ViewObject", None) is not None]
        asked = [f for f in features if f.TypeId == kind]
        index, group = _child_group(self.switch, [f.ViewObject.RootNode for f in features])
        if group is None:
            raise RuntimeError("the view of %s holds no group of its planes" % self.origin.Label)
        for f in features:
            if f.TypeId == kind:
                continue
            node = f.ViewObject.RootNode
            i = group.findChild(node)
            if i >= 0:
                group.removeChild(i)
                self.removed.append((group, node, i))
                self.held.hold(group)

        factor = App.ParamGet("User parameter:BaseApp/Preferences/View").GetFloat("DatumTemporaryScaleFactor", 2.0)
        for node in [n for n in map(plane_scale, asked) if n is not None]:
            size = node.getField("scaleFactor")
            self.enlarged.append((node, size.getValue()))
            self.held.hold(node)
            size.setValue(size.getValue() * factor)
        if kind == "App::Plane":
            for plane in asked:
                parts = plane_parts(plane)
                if parts is not None:
                    self._let_the_model_through(plane, *parts)
        else:
            for axis in asked:
                found = axis_line(axis)
                if found is not None:
                    self._through_the_model(plane_scale(axis), *found[1:])
        if not self.was and self.which != index:
            self.switch.whichChild = index
            self.turned = True
        return [f for f in asked if f.ViewObject.Visibility]

    def _let_the_model_through(self, plane, shape, pick, name, at, group):
        from pivy import coin
        self.held.hold(pick, name)
        self.behind.append((name.whichChild, name.whichChild.getValue()))
        name.whichChild.setValue(coin.SO_SWITCH_ALL)
        body = _body_of(self.origin)
        if body is not None and body.Shape.isNull():
            return
        self.behind.append((pick.style, pick.style.getValue()))
        pick.style.setValue(coin.SoPickStyle.SHAPE)
        self.handles.put(shape, _handle(at.translation.getValue()), shape.getNumChildren())
        if body is not None:
            self.first.append(PartFirst(body, plane))
            self.handles.put(group, self.first[-1].node(), group.findChild(pick) + 1)

    def _through_the_model(self, axis, line, group):
        from pivy import coin
        from hybriddesign.gui import nearest_pick
        on_top = coin.SoPickStyle()
        on_top.style = coin.SoPickStyle.SHAPE_ON_TOP
        self.held.hold(axis, line)
        self.handles.put(group, on_top, group.findChild(line))
        self.lines.append(int(axis.this))
        nearest_pick.THROUGH.add(self.lines[-1])

    def restore_picture(self):
        self.handles.take_out("the handle of a plane")
        for first in self.first:
            first.forget()
        self.first = []
        if self.lines:
            from hybriddesign.gui import nearest_pick
            nearest_pick.THROUGH.difference_update(self.lines)
            self.lines = []
        behind, self.behind = self.behind, []
        for field, value in behind:
            field.setValue(value)
        enlarged, self.enlarged = self.enlarged, []
        for node, factor in enlarged:
            node.getField("scaleFactor").setValue(factor)
        removed, self.removed = self.removed, []
        for group, node, i in reversed(removed):
            if group.findChild(node) < 0:
                group.insertChild(node, min(i, group.getNumChildren()))
        self.held.release()

    def restore_origin(self):
        if bool(self.vobj.Visibility) != self.was:
            _write_visibility(self.vobj, self.was)
        elif self.turned:
            self.switch.whichChild = self.which
        self.turned = False

    def put_back(self):
        for half in (self.restore_picture, self.restore_origin):
            try:
                half()
            except ReferenceError:
                pass
            except Exception as exc:
                App.Console.PrintWarning("[HD] an origin's planes could not be put back as they were: %s\n" % exc)

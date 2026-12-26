# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""FreeCAD's own display nodes, held while HybridDesign keeps something in them."""
import FreeCAD as App


class Held(object):
    def __init__(self, *nodes):
        self.nodes = []
        self.hold(*nodes)

    def hold(self, *nodes):
        for node in nodes:
            if node is not None:
                node.ref()
                self.nodes.append(node)

    def release(self):
        nodes, self.nodes = self.nodes, []
        for node in reversed(nodes):
            node.unref()


class Inserted(list):
    def put(self, parent, node, index):
        parent.insertChild(node, index)
        parent.ref()
        self.append((parent, node))

    def take_out(self, what="a node"):
        pairs = list(self)
        del self[:]
        for parent, node in reversed(pairs):
            try:
                index = parent.findChild(node)
                if index >= 0:
                    parent.removeChild(index)
            except Exception as exc:
                App.Console.PrintLog("[HD] %s was not taken out of the display (%s)\n" % (what, exc))
            finally:
                parent.unref()

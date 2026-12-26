# HybridDesign, the module of HybridCAD

**English** · [Русский](README.ru.md)

This is what HybridCAD adds to FreeCAD: the ribbon, the modelling operations, the review with AI agents, the drawings. It is the code of HybridCAD beta 1.

**You may read it, but it is not open source:** see [LICENSE](LICENSE). To try the program, [ask me for the beta](../README.md#ask-for-access).

| Folder | What is in it |
|---|---|
| [hybriddesign/ops](hybriddesign/ops) | the operations: Extrude, Hole, Fillet, Shell, Press Pull, patterns, joints, import of STEP |
| [hybriddesign/gui](hybriddesign/gui) | the window: the ribbon, panels, handles on the model, the section, the timeline, the review |
| [hybriddesign/agent](hybriddesign/agent) | the processes of the AI agents and of the voice input |
| [hybriddesign/drawdocs](hybriddesign/drawdocs) | drawings by ESKD and ISO |
| [Resources](Resources), HybridDesign_Dark, HybridDesign_Light | icons, fonts, the two themes |

Not here: my development notes, which I took out of the code, my tests, and `hd_bgdedup.pyd`, a compiled helper that comes with the installer.

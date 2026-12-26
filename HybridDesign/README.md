# HybridDesign, the module of HybridCAD

**English** · [Русский](README.ru.md)

This is what HybridCAD adds to FreeCAD: the ribbon, the modelling operations, the review with AI agents, the drawings. It is the code of HybridCAD beta 1.

**For your hobby and for study it is free. For work you need a licence from me: [write to me](https://iliasidorov.com/#contact).** Nobody else may sell it or build it into products. The terms: [LICENSE.md](LICENSE.md).

## How to use it

- The easy way is [the installer](../README.md#ask-for-the-installer): everything in it is ready.
- To build HybridCAD yourself, build FreeCAD 26.3, its kernel and its solver with [my patches](../patches/README.md) and copy this folder into the folder `Mod` of that FreeCAD. In a FreeCAD without my patches some operations may refuse or give other results: I do not test that.

## What is in it

| Folder | What is in it |
|---|---|
| [hybriddesign/ops](hybriddesign/ops) | the operations: Extrude, Hole, Fillet, Shell, Press Pull, patterns, joints, import of STEP |
| [hybriddesign/gui](hybriddesign/gui) | the window: the ribbon, panels, handles on the model, the section, the timeline, the review |
| [hybriddesign/agent](hybriddesign/agent) | the processes of the AI agents and of the voice input |
| [hybriddesign/drawdocs](hybriddesign/drawdocs) | drawings by ESKD and ISO |
| [Resources](Resources), HybridDesign_Dark, HybridDesign_Light | icons, fonts, the two themes |

Not here: my development notes, which I took out of the code, my tests, and `hd_bgdedup.pyd`, a compiled helper that comes with the installer. Without it the module looks for equal parts of an imported STEP file more slowly.

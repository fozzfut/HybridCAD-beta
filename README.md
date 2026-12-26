# HybridCAD

**CAD where AI agents do the routine work and you make the decisions.**<br>
A fork of FreeCAD 26.3 for Windows. Beta.

**[Download](https://github.com/fozzfut/HybridCAD-beta/releases/latest/download/HybridCAD-beta-setup.exe)**, 259 MB · **[Film, 28 min](https://youtu.be/81Wh3bxc23Y)** · [Русский](README.ru.md)

Free for hobby and study. For work you need [a licence from me](#code-and-licences).

![Three levels of help: by hand, from a drawing, from rough blocks](img/three-levels.png)

- **By hand.** Extrude, Hole, Press Pull, Fillet, joints and a timeline, the way Fusion 360 does it.
- **From a drawing.** Give an agent a drawing or a hand sketch, and [it builds the part](https://youtu.be/81Wh3bxc23Y?t=358).
- **From rough blocks.** Rough out a machine, and [a team of agents](https://youtu.be/81Wh3bxc23Y?t=276) makes the parts. You accept each one or send it back with a remark.

| Same job, same laptop | FreeCAD 26.3.0 | HybridCAD |
|---|---|---|
| One more M6 hole in a part | 18 actions | **9** |
| One hole through three files of an assembly | 34 actions | **12** |
| A bearing block from an empty file | 81 actions | **68** |
| 316 chamfers and shells with a known answer | 84 right, 87 wrong, 145 refused | **290 right, 0 wrong, 26 refused** |
| First picture of an assembly of 1,141 parts | 32 s | **13 s** |
| Dragging that assembly | 12 frames per second | **50** |

An action is one click, one key or one typed value. The film shows how I measured: [1:31](https://youtu.be/81Wh3bxc23Y?t=91), [7:28](https://youtu.be/81Wh3bxc23Y?t=448), [14:52](https://youtu.be/81Wh3bxc23Y?t=892).

## Install

1. [Download the installer](https://github.com/fozzfut/HybridCAD-beta/releases/latest/download/HybridCAD-beta-setup.exe) and run it.
2. Your browser and Windows do not know it yet, because it is not signed. Keep the file, then click **More info** and **Run anyway** in the Windows dialog.
3. Start **HybridCAD beta** from the Start menu.

You need Windows 11, 64-bit, and 2.5 GB of free space, 1 GB after the installation. I have not tried Windows 10. The beta does not touch your FreeCAD and keeps its own settings.

If there is no **Run anyway** button, [Smart App Control](https://support.microsoft.com/kb/5008908) has stopped the installer. Do not switch your protection off for a beta, [tell me](https://iliasidorov.com/#contact) instead.

**Agents are optional**, everything else works without them. They need your own [Claude Console](https://platform.claude.com) account: you pay Anthropic for what they use, and Claude is [not available in every country](https://www.anthropic.com/supported-countries). The button **Install** in HybridDesign > Review > Set Up Agent and Voice downloads the rest, 0.4 GB. Models of Ollama and LM Studio on your computer can be connected too, but I have hardly tested that.

## What is not ready

- It can crash or build a wrong shape. **Work on copies of your files** and check the result.
- Drawings are a first trial. Check every sheet against the model.
- FreeCAD opens the `.FCStd` files of HybridCAD and shows the shape, but does not rebuild the history.
- An assembly of 1,000 different parts opens more slowly than in FreeCAD: 9.5 s against 6.6.
- Voice input needs Python 3.9 and a download of 3.6 GB.
- There is no strength analysis (CalculiX, Gmsh), no video of a moving assembly and no sun path in BIM: their licence, the GNU GPL, does not fit. The official FreeCAD has them.

## If something breaks

Press **F8** and write what you expected. Then open Reviews, click **Export selected** and [send me](https://iliasidorov.com/#contact) the ZIP. Your name, folders and e-mail are taken out of it. **The model and the pictures stay in it**, so do not send parts that you have no right to show.

## Your data

There are no accounts and no telemetry, and your models stay on your computer.

Agents are the exception: the part, its pictures, your words and the files an agent reads go to the AI service, through your own account. An agent reads only the folder of your project and the folders you add. You can switch its web search off, and it gets full access to your computer only if you allow it. This keeps an agent to its task, but **it is not a wall**: its code runs with your rights. Do not let agents work on a computer with other people's secrets.

## Code and licences

| What | Where | Licence |
|---|---|---|
| my changes in FreeCAD, in its kernel Open CASCADE Technology and in OndselSolver, the solver of assemblies | [`patches`](patches) | **open source**, GNU LGPL 2.1, for any use |
| my own module: the ribbon, the operations, the review, the agents, the drawings | [`HybridDesign`](HybridDesign) | **[free for hobby and study](HybridDesign/LICENSE.md)**, for work only with a licence from me; only I may sell it |
| the program | [Releases](https://github.com/fozzfut/HybridCAD-beta/releases) | the same licences and [the terms of the beta](BETA-TERMS.md) |

The complete sources of the libraries I changed lie beside the installer. Some of my kernel fixes, with the cases they solve, are in [freecad-kernel-fixes](https://github.com/fozzfut/freecad-kernel-fixes).

## Who makes it

I am Ilia Sidorov, an R&D engineer. I got tired of Fusion 360, so I forked FreeCAD.

Write to me about your parts, about what broke, or about a licence for work. My e-mail, Telegram, WhatsApp and LinkedIn are on [iliasidorov.com](https://iliasidorov.com/#contact).

HybridCAD is an independent project, not affiliated with or endorsed by the FreeCAD project, Open Cascade, Autodesk or Anthropic. Fusion 360 is a trademark of Autodesk, Claude is a trademark of Anthropic. FreeCAD itself lives at [freecad.org](https://www.freecad.org).

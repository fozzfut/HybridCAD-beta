# HybridCAD beta

**English** · [Русский](README.ru.md)

CAD for Windows, made for an engineer and AI agents who work on the same project. It is my fork of FreeCAD 26.3.

![Three levels of help: by hand, from a drawing, from rough blocks](img/three-levels.png)

My name is Ilia Sidorov, I am an R&D engineer. I got tired of Fusion 360, so I forked FreeCAD. I rebuild its tools and the geometry kernel under them, and I added a review module: I give parts to AI agents there, check what they made, and finish by hand what is left.

- **Film**, 28 minutes, contents in its description, the same jobs in FreeCAD 26.3.0 and in HybridCAD beta: [youtu.be/81Wh3bxc23Y](https://youtu.be/81Wh3bxc23Y)
- **Price**: free for your hobby and for study. For work you need [a licence from me](#code-and-licences)
- **The code** is here. My changes in FreeCAD and its geometry kernel are open source, my own module has its own licence. [What lies where](#code-and-licences)
- **My site**: [iliasidorov.com](https://iliasidorov.com)

## Ask for the installer

The installer has no public download yet, I send it on request. Write to me: my e-mail, Telegram, WhatsApp and LinkedIn are [on my site](https://iliasidorov.com/#contact). Please tell me:

1. what you design;
2. which CAD you work in now;
3. what you want HybridCAD for: your hobby, study or work;
4. your version of Windows, and your graphics card if you know it;
5. whether you want to try the AI agents.

I read every request myself and give access step by step. The answer is a link to the installer and to the complete sources of the libraries I changed.

**Now, 26 December 2026:** I am checking the first build for testers. You can write already, I will answer when it is ready.

For your hobby and for study the beta is free. For work you need a licence from me: tell me about it in your letter, and we will agree on the terms. [The terms for testers](BETA-TERMS.md) take two minutes to read.

## What is different

| Same job, same laptop | FreeCAD 26.3.0 | HybridCAD beta | In the film |
|---|---|---|---|
| One more M6 hole in a part | 18 actions | **9** | [7:28](https://youtu.be/81Wh3bxc23Y?t=448) |
| One hole through three files of an assembly | 34 actions | **12** | [7:28](https://youtu.be/81Wh3bxc23Y?t=448) |
| A whole bearing block from an empty file | 81 actions | **68** | [7:28](https://youtu.be/81Wh3bxc23Y?t=448) |
| 316 chamfers and shells with an exact answer | 84 right, 145 refused, 87 wrong with the status Valid | **290 right, 26 refused, none wrong** | [14:52](https://youtu.be/81Wh3bxc23Y?t=892) |
| Assembly of 1,141 separate parts, first picture | 32 s | **13 s** | [1:31](https://youtu.be/81Wh3bxc23Y?t=91) |
| Dragging that assembly across the screen, NVIDIA RTX 3050 | 12 frames per second | **50** | [1:31](https://youtu.be/81Wh3bxc23Y?t=91) |

One action is one click, one key or one typed value.

And beyond the numbers:

- **AI agents and review.** Mark a face, write what you want, and an agent changes the part. Agents also build parts [from rough blocks](https://youtu.be/81Wh3bxc23Y?t=276) and [from a drawing or a sketch](https://youtu.be/81Wh3bxc23Y?t=358). You accept the result or send it back with a reason.
- **Modelling the way Fusion 360 does it.** A ribbon with Extrude, Hole, Press Pull, Fillet and Joint, familiar shortcuts, a timeline for every part.
- **Faces of other parts in your sketch** [without a ShapeBinder by hand](https://youtu.be/81Wh3bxc23Y?t=807), also when the other part is in another file.
- **A section view** [with hatching](https://youtu.be/81Wh3bxc23Y?t=762) that stays on while the plane moves.
- **An honest refusal.** When an operation cannot be built, HybridCAD says why and leaves the model as it was.

![The window of HybridCAD beta with the Hole panel](img/window.png)

## What you need

- Windows 11, 64-bit. I have not tried Windows 10.
- About 2.5 GB of free disk space while it installs. The program itself takes 1 GB.
- My own laptop has a Ryzen 5 5600U, 16 GB of memory and an NVIDIA RTX 3050. How the beta feels on other computers is one of the things I want to learn from you.
- For the AI agents: your own [Claude Console](https://platform.claude.com) account. You pay Anthropic for what the agents use, and Claude is [not available in every country](https://www.anthropic.com/supported-countries). The rest, about 0.4 GB, is downloaded by the button **Install** in HybridCAD, menu HybridDesign > Review > Set Up Agent and Voice. Models of Ollama or LM Studio on your own computer need no account, but that is new and I have hardly tried it.
- Everything else works without agents.

The beta installs next to your FreeCAD, for your Windows user only, and keeps its settings separately. The installer is not signed yet, so Windows says that it protected your PC: press **More info**, then **Run anyway**. On some computers with Windows 11 there is no such button, because [Smart App Control](https://support.microsoft.com/kb/5008908) stops every unsigned program. Please do not switch your protection off for a beta: write to me instead, so that I know how many people this stops.

## What is not ready

- It is a beta: it can crash or build a wrong shape. **Work on copies of your files** and check the result.
- Some shapes are still refused.
- HybridCAD saves `.FCStd` files. FreeCAD opens them and shows the shapes, but the history of HybridCAD operations does not rebuild there.
- STEP import takes about as long as in FreeCAD, and 1,000 different parts open more slowly: 9.5 s against 6.6.
- Drawings and design documents are a first trial version. Check every sheet against the model, also when the program has no remarks on it.
- Voice input takes patience to set up: it needs Python 3.9 and a download of 3.6 GB.
- Left out because of their licences: the FEM solver and mesher (CalculiX, Gmsh), the video of an assembly's motion and the sun's path in BIM. The official FreeCAD has them.
- Windows only.

## If something goes wrong

Press **F8** in HybridCAD: it takes a picture of the window, the last actions and a copy of the model, and you write what you expected. Then open the list of reviews, choose **Export selected**, and send me the ZIP.

The export replaces your user name, folders, computer name and e-mail. **The model and the pictures stay in it**, so do not send parts that you have no right to show.

## Your files and your data

- HybridCAD has no accounts and no telemetry. It does not report anything to me.
- Your models stay on your computer.
- AI agents are the exception. When you give an agent a task, the part, its pictures, your words and the files that the agent reads go to the AI service, through your own account with it. An agent may search the web, and it reads only the folder of your project and the folders you add yourself. You can switch both off. Full access to your computer is off until you turn it on.
- These limits keep an agent to its work, but **they are not a wall**: its code runs inside HybridCAD with your rights. Do not let agents work on a computer with other people's secrets.

## Code and licences

| Where | What it is | Licence |
|---|---|---|
| [`patches`](patches) | everything I changed in FreeCAD, in its geometry kernel Open CASCADE Technology and in OndselSolver, the solver of assemblies | **open source**, GNU LGPL 2.1: for any use |
| [`HybridDesign`](HybridDesign) | my own module: the ribbon, the modelling operations, the review, the agents, the drawings | **free for hobby and study**; for work only with a licence from me, and nobody else may sell it: [the licence](HybridDesign/LICENSE.md) |
| the installer | the beta, on request | the same licences and [the terms for testers](BETA-TERMS.md) |

This is the code of HybridCAD beta 1. Everyone who gets the program also gets the complete sources of the libraries I changed. Some of my kernel fixes are explained with the cases they solve in [freecad-kernel-fixes](https://github.com/fozzfut/freecad-kernel-fixes).

HybridCAD is an independent project. It is not affiliated with or endorsed by the FreeCAD project, Open Cascade, Autodesk or Anthropic. Fusion 360 is a trademark of Autodesk, Claude is a trademark of Anthropic. FreeCAD itself lives at [freecad.org](https://www.freecad.org).

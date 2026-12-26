# My changes in FreeCAD, Open CASCADE Technology and OndselSolver

**English** · [Русский](README.ru.md)

HybridCAD stands on these three projects. Here is everything I changed in them for HybridCAD beta 2. The official source plus these patches is exactly the source of the changed libraries in the beta.

- **This part is open.** Every patch is under the licence of the project it changes: FreeCAD, GNU LGPL 2.1 or later; OndselSolver, GNU LGPL 2.1; Open CASCADE Technology, GNU LGPL 2.1 with the Open CASCADE exception. The texts are in the folder [LICENSES](LICENSES).
- **I work with AI agents, and they wrote much of this code.** FreeCAD does not accept AI-made code in pull requests, see [its policy](https://github.com/FreeCAD/FreeCAD/blob/main/AI_POLICY.md), so please do not send these patches there as they are.
- Some of the kernel fixes lie in [freecad-kernel-fixes](https://github.com/fozzfut/freecad-kernel-fixes) too, with the cases they solve.

## FreeCAD 26.3

Made for commit `019f5c50a945743b89cabf422ac5f5f1e297d890` of [FreeCAD](https://github.com/FreeCAD/FreeCAD), the weekly build of 23 September 2026.

| File | What it does |
|---|---|
| [00-changed-files](freecad-26.3/00-changed-files.patch) | the list of every changed file |
| [01-app-base](freecad-26.3/01-app-base.patch) | references keep the names of faces and edges; a document can be copied in memory; calculations in parallel threads are safe |
| [02-main](freecad-26.3/02-main.patch) | the program closes in order, whatever ends it |
| [03-gui](freecad-26.3/03-gui.patch) | smooth Home and Fit, an honest frame counter, showing and hiding can be undone, a saved file is no longer called modified |
| [04-part](freecad-26.3/04-part.patch) | an operation never spoils the shapes it was given; a sketch refuses a wrong face in place of a lost one; draft, sweep and shell say why they failed |
| [05-part-gui](freecad-26.3/05-part-gui.patch) | large models are drawn and picked faster |
| [06-part-design](freecad-26.3/06-part-design.patch) | Fillet and Chamfer do not pass a broken result as good; Thickness takes a wall of its own for chosen faces; Pad and Pocket are computed ahead |
| [07-part-design-gui](freecad-26.3/07-part-design-gui.patch) | the panel shows a failed result before OK; bodies keep the colours of their features |
| [08-sketcher](freecad-26.3/08-sketcher.patch) | a sketch of another file is edited in place with snapping; the solver gives the same answer on every run |
| [09-assembly](freecad-26.3/09-assembly.patch) | conflicting joints are named; parts do not jump to the mirrored position; gears, belts and linked motion |
| [10-other-modules](freecad-26.3/10-other-modules.patch) | glTF export at the export quality, meshing in parallel threads, small fixes of Measure, Show and Spreadsheet |
| [11-techdraw](freecad-26.3/11-techdraw.patch) | the table of fits gives the right n6 for every size |

## Open CASCADE Technology 8.0.1

Made for the tag `V8_0_1` of [OCCT](https://github.com/Open-Cascade-SAS/OCCT).

| File | What it does |
|---|---|
| [00-changed-files](occt-8.0.1/00-changed-files.patch) | the list of every changed file |
| [01-TKFillet](occt-8.0.1/01-TKFillet.patch) | fillets that end on the seam of a round face, chamfers that would fold over, the ridge where two of them meet |
| [02-TKOffset](occt-8.0.1/02-TKOffset.patch) | Shell keeps or names every piece and trims folds; Draft says why it cannot be built |
| [03-TKBO](occt-8.0.1/03-TKBO.patch) | booleans do not lose the tool on faces wider than one turn; their cost follows the region they touch |
| [04-TKBool](occt-8.0.1/04-TKBool.patch) | a sweep that would cross itself is refused with the place where it happens |
| [05-TKTopAlgo](occt-8.0.1/05-TKTopAlgo.patch) | volume, area and centre of mass are right on spline faces too; faces with hundreds of holes are checked quickly |
| [06-TKShHealing](occt-8.0.1/06-TKShHealing.patch) | repair of imported bodies does not slow down on faces with many holes and shells of many bodies |
| [07-TKMesh](occt-8.0.1/07-TKMesh.patch) | long faces and faces with many holes are meshed quickly; two threads can mesh shared faces |
| [08-TKBRep](occt-8.0.1/08-TKBRep.patch) | the graph of a large model is built faster |
| [09-TKGeomBase](occt-8.0.1/09-TKGeomBase.patch) | projection onto long spline faces is faster, with the same values |
| [10-TKGeomAlgo](occt-8.0.1/10-TKGeomAlgo.patch) | no crossing of a curve with a plane, cylinder, cone or sphere is lost silently |
| [11-TKGeomCert](occt-8.0.1/11-TKGeomCert.patch) | two new libraries: proven bounds of curves and surfaces, proven distance between an edge and its faces |
| [12-TKMath](occt-8.0.1/12-TKMath.patch) | products of positions in deep assemblies are remembered |
| [13-draw-test](occt-8.0.1/13-draw-test.patch) | tests of the new library for OCCT's own test program |
| [14-TKXCAF](occt-8.0.1/14-TKXCAF.patch) | a STEP file of 1000 parts gives its colours in 5.5 s instead of 13.6 |

## OndselSolver, the solver of assemblies

Made for commit `4be80eef02a3486cda0d78f3ccbb308d207a9639` of [OndselSolver](https://github.com/FreeCAD/OndselSolver), the one that this FreeCAD uses.

| File | What it does |
|---|---|
| [00-changed-files](ondselsolver/00-changed-files.patch) | the list of every changed file |
| [01-solver](ondselsolver/01-solver.patch) | conflicts are told from redundancy, mechanisms do not flip, long and far-away models converge, joints can be coupled |

## How to apply them

In Git Bash, with the path to this folder in place of `PATCHES`:

```
git clone -c core.autocrlf=false https://github.com/FreeCAD/FreeCAD
cd FreeCAD
git checkout 019f5c50a945743b89cabf422ac5f5f1e297d890
git am --keep-cr PATCHES/freecad-26.3/*.patch
git submodule update --init --recursive
cd src/3rdParty/OndselSolver
git am --keep-cr PATCHES/ondselsolver/*.patch
```

```
git clone -c core.autocrlf=false --branch V8_0_1 https://github.com/Open-Cascade-SAS/OCCT
cd OCCT
git am --keep-cr PATCHES/occt-8.0.1/*.patch
```

## How to build

Windows 10 or 11 x64, the C++ compiler of Visual Studio 2022 or later, CMake, Ninja and [FreeCAD-LibPack 3.5.5](https://github.com/FreeCAD/FreeCAD-LibPack/releases/tag/3.5.5). I build only the libraries that I changed and put them into the official build of FreeCAD.

**FreeCAD and OndselSolver**, in the x64 command prompt of Visual Studio, two commands:

```
cmake -G Ninja -S FreeCAD -B build -D CMAKE_BUILD_TYPE=Release -D FREECAD_LIBPACK_DIR=<folder of the LibPack>
cmake --build build --target FreeCADMain FreeCADMainCmd Part PartGui PartDesign PartDesignGui Sketcher SketcherGui Assembly AssemblyGui Import MeasureGui MeshPart Spreadsheet
```

**Open CASCADE Technology**: as `build_opencascade` in `compile_all.py` of FreeCAD-LibPack does it, with C++17, `BUILD_RELEASE_DISABLE_EXCEPTIONS=OFF` and without optimization at link time. The options of the compiler in my builds: `/EHa /GR /std:c++17 /O2 /Ob2 /MD /fp:precise`. `GeomCertBRepC.dll` is made afterwards, as `tools/GeomCertBRepC/README.txt` says.

FreeCAD's libraries are compiled against the headers of the kernel: after a change in a header, build both.

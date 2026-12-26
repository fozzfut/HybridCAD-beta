# HybridDesign, модуль программы HybridCAD

[English](README.md) · **Русский**

Это то, что HybridCAD добавляет к FreeCAD: лента, операции моделирования, ревью с ИИ-агентами, чертежи. Здесь код HybridCAD beta 1.

**Его можно читать, но это не открытый код:** см. [LICENSE](LICENSE). Чтобы попробовать программу, [попросите у меня бету](../README.ru.md#как-попросить-доступ).

| Папка | Что в ней |
|---|---|
| [hybriddesign/ops](hybriddesign/ops) | операции: Extrude, Hole, Fillet, Shell, Press Pull, массивы, соединения, импорт STEP |
| [hybriddesign/gui](hybriddesign/gui) | окно: лента, панели, ручки на модели, разрез, таймлайн, ревью |
| [hybriddesign/agent](hybriddesign/agent) | процессы ИИ-агентов и голосового ввода |
| [hybriddesign/drawdocs](hybriddesign/drawdocs) | чертежи по ЕСКД и ISO |
| [Resources](Resources), HybridDesign_Dark, HybridDesign_Light | значки, шрифты, две темы оформления |

Чего здесь нет: моих рабочих заметок, их я убрал из кода, моих тестов и файла `hd_bgdedup.pyd`, это готовый скомпилированный помощник, он идёт вместе с установщиком.

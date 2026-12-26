# Font source

`HybridCADDrawing-Regular.ttf` is OpenGost Type B with three signs of ISO 129-1 added: the depth of a hole (U+21A7), a
counterbore (U+2334), a countersink (U+2335). It is made by `tools/build_drawing_font.py` from this file:

- Font: OpenGost Type B, Regular, variant `ostroke` (GOST 2.304-81 type B, upright, italicAngle 0)
- File: `OpenGostTypeB-Regular-ostroke.ttf`, sha256 `1e4179812dc42970fc85834f52554e3f6d4b91150fee81df3be13ba14a0e4dda`
- Origin: OpenGostFonts 0.4.0, https://codeberg.org/nadevko/opengostfonts/releases/download/v0.4.0/OpenGostFonts-0.4.0.zip
- Archive sha256: `e36be621d86d99ff54a23735bd48d75c19c7172c189c4d7c1938c5e55a55f26a` (262709 bytes)
- Downloaded: 2026-10-31
- License: SIL Open Font License, Version 1.1 - 26 February 2007 (`OFL.txt`, copied from the archive `LICENSE`); the changed
  font is under the same license. Reserved Font Name: "OpenGost Type B", so the changed font has a name of its own.
- Why `ostroke`: the plain variant has no U+00D8 (the project uses "Ø"); `ostroke` duplicates the diameter sign onto U+00D8.
- The archive has only upright type B (no slanted ~75 degree variant). GOST 2.304-81 p. 2.1 allows type B both without
  slant and with slant about 75 degrees (figure 8 - upright type B).

"""Check the demo font builder using small, synthetic TrueType fonts."""

import runpy
import tempfile
import unittest
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

BUILDER = Path(__file__).resolve().parents[2] / "demos" / "fonts" / "build.py"


def triangle(width):
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0))
    pen.lineTo((width, 0))
    pen.lineTo((width, 500))
    pen.closePath()
    return pen.glyph()


def fixture(path, cmap, width):
    names = [".notdef", *cmap.values()]
    font = FontBuilder(1000, isTTF=True)
    font.setupGlyphOrder(names)
    font.setupCharacterMap(cmap)
    font.setupGlyf({name: triangle(width) for name in names})
    font.setupHorizontalMetrics({name: (width, 0) for name in names})
    font.setupHorizontalHeader(ascent=800, descent=-200)
    font.setupNameTable({
        "familyName": "Test",
        "styleName": "Regular",
        "uniqueFontIdentifier": "Test Regular",
        "fullName": "Test Regular",
        "psName": "Test-Regular",
    })
    font.setupOS2()
    font.setupPost()
    font.setupMaxp()
    font.save(path)


class DemoFontTest(unittest.TestCase):
    def test_adds_only_missing_symbols_and_centres_them_in_one_cell(self):
        build = runpy.run_path(str(BUILDER))["build"]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base.ttf"
            source = Path(tmp) / "symbols.ttf"
            output = Path(tmp) / "demo.ttf"
            fixture(base, {48: "zero", 0x2190: "left"}, 600)
            fixture(source, {65: "A", 0x2190: "left", 0x2192: "right"}, 1200)
            with TTFont(source) as symbols:
                self.assertEqual(build(base, symbols, output, "Regular"), 1)
            with TTFont(output) as font:
                self.assertEqual(font.getBestCmap(), {
                    48: "zero", 0x2190: "left", 0x2192: "uni2192",
                })
                self.assertEqual(font["hmtx"]["uni2192"], (600, 30))
                self.assertEqual(font["glyf"]["uni2192"].xMax, 570)
                self.assertEqual(font["name"].getDebugName(1), "Atuin Demo Mono")
                self.assertEqual(font["name"].getDebugName(6), "AtuinDemoMono-Regular")

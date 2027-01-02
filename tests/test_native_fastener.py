import math
import re

import pytest

import cadflow as cad


with cad.NativeSession() as session:
    pytestmark = pytest.mark.skipif("analytic" in session.version, reason="requires OCCT")


@pytest.mark.parametrize("style,head_volume", [
    ("hex", 50 * math.sqrt(3) * 4),
    ("cylindrical", 25 * math.pi * 4),
    ("countersunk", (25 + 15 + 9) * math.pi * 4 / 3),
])
def test_native_bolt_geometry(style, head_volume):
    with cad.Model() as m:
        bolt = cad.fastener.bolt(m, 6, 16, head_style=style, head_width=10, head_height=4)
        assert isinstance(bolt, cad.Shape)
        assert bolt.validate().ok and bolt.topology["solids"] == 1
        assert bolt.bbox[2::3] == pytest.approx((-4, 16), abs=1e-6)
        assert bolt.volume == pytest.approx(head_volume + 9 * math.pi * 16)


def test_native_fastener_assembly(tmp_path):
    with cad.Model() as m, cad.Model() as other:
        plate = m.box(24, 24, 8)
        plate = m.cut(plate, m.translate(m.cylinder(3.5, 10), 12, 12, -1))
        bolt = cad.fastener.bolt(m, 6, 16, head_style="hex")
        washer = cad.fastener.washer(m, 7, 14, 1)
        nut = cad.fastener.nut(m, 6, 10, 5)
        assert washer.volume == pytest.approx(math.pi * (49 - 3.5**2))
        assert nut.volume == pytest.approx((50 * math.sqrt(3) - 9 * math.pi) * 5)
        with pytest.raises(ValueError, match="this Model"):
            other.compound([other.box(1, 1, 1), bolt])

        parts = [plate, m.translate(bolt, 12, 12, 0), m.translate(washer, 12, 12, 8),
                 m.translate(nut, 12, 12, 9)]
        parts = [m.rotate(part, 90, axis=(0, 1, 0)) for part in parts]
        assert parts[1].bbox[0::3] == pytest.approx((-4, 16), abs=1e-6)
        for part in parts:
            assert part.validate().ok and part.topology["solids"] == 1 and part.area > 0
        assert m.interference_pairs(parts) == []
        assembly = m.compound(parts)
        assert assembly.validate().ok and assembly.topology["solids"] == 4
        path = tmp_path / "fasteners.step"
        colors = [(.5, .6, .7), (.9, .7, .1), (.3, .4, .5), (.6, .3, .2)]
        assembly.export_step(str(path), colors=colors)
        restored = m.import_step(str(path))
        assert restored.validate().ok and restored.topology["solids"] == 4
        assert restored.volume == pytest.approx(sum(part.volume for part in parts))
        step = path.read_text()
        assert step.count("STYLED_ITEM(") == 4
        rgb = re.findall(r"COLOUR_RGB\('',([^)]+)\)", step)
        for actual, expected in zip(rgb, colors, strict=True):
            assert tuple(map(float, actual.split(","))) == pytest.approx(expected)


def test_native_fastener_invalid_dimensions():
    with cad.Model() as m:
        with pytest.raises(ValueError, match="head_style"):
            cad.fastener.bolt(m, 6, 16, head_style="unknown")
        with pytest.raises(ValueError, match="head_width"):
            cad.fastener.bolt(m, 6, 16, head_style="hex", head_width=6)
        with pytest.raises(ValueError, match="length"):
            cad.fastener.bolt(m, 6, math.nan, head_style="hex")
        with pytest.raises(ValueError, match="width"):
            cad.fastener.nut(m, 6, 5, 4)
        with pytest.raises(ValueError, match="outer_diameter"):
            cad.fastener.washer(m, 7, 7, 1)

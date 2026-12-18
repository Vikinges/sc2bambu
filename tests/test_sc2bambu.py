"""Tests for sc2bambu. Run: python -m unittest discover -s tests"""
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sc2bambu  # noqa: E402

CUBE_V = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
CUBE_T = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
          (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]


def mesh(oid, name, pindex, scale, dz):
    v = "".join(f'<vertex x="{x * scale}" y="{y * scale}" z="{z * scale + dz}"/>' for x, y, z in CUBE_V)
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in CUBE_T)
    return (f'<object id="{oid}" type="model" name="{name}" pid="1" pindex="{pindex}">'
            f'<mesh><vertices>{v}</vertices><triangles>{t}</triangles></mesh></object>')


def solidcraft_3mf(path: Path, grouped: bool, colours=("#FFFFFF", "#000000", "#ffffff")):
    """A 3MF shaped like SolidCraft's export: a base, a logo on it and a second white body."""
    bases = "".join(f'<base name="B{i}" displaycolor="{c}"/>' for i, c in enumerate(colours))
    objs = mesh(2, "Base", 0, 20, 0) + mesh(3, "Logo", 1, 10, 20) + mesh(4, "Rim", 2, 5, 0)
    if grouped:
        objs += ('<object id="5" type="model" name="Part:1"><components>'
                 '<component objectid="2"/><component objectid="3"/><component objectid="4"/>'
                 '</components></object>')
        build = '<item objectid="5"/>'
    else:
        build = '<item objectid="2"/><item objectid="3"/><item objectid="4"/>'
    model = ('<?xml version="1.0" encoding="UTF-8"?>'
             '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<resources><basematerials id="1">{bases}</basematerials>{objs}</resources>'
             f'<build>{build}</build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", model)


def read(path: Path, name: str) -> str:
    return zipfile.ZipFile(path).read(name).decode()


def part_extruders(model_settings: str):
    return re.findall(r'<part id="\d+"[^>]*>\s*<metadata key="name" value="([^"]*)"/>\s*'
                      r'<metadata key="matrix"[^>]*/>\s*<metadata key="extruder" value="(\d+)"/>', model_settings)


class Sc2BambuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def convert(self, grouped, **kw):
        src, dst = self.tmp / "design.3mf", self.tmp / "out.3mf"
        solidcraft_3mf(src, grouped)
        colours = sc2bambu.convert(src, dst, **kw)
        return colours, dst

    def test_one_object_with_a_filament_per_colour(self):
        for grouped in (True, False):
            colours, dst = self.convert(grouped)
            self.assertEqual(colours, ["#FFFFFF", "#000000"])  # white twice -> one slot
            ms = read(dst, "Metadata/model_settings.config")
            self.assertEqual(ms.count("<object id"), 1)
            self.assertEqual(part_extruders(ms), [("Base", "1"), ("Logo", "2"), ("Rim", "1")])

    def test_separate_keeps_build_items(self):
        _, dst = self.convert(False, separate=True)
        self.assertEqual(read(dst, "Metadata/model_settings.config").count("<object id"), 3)

    def test_parts_keep_their_places_and_sit_on_the_bed(self):
        _, dst = self.convert(True)
        obj = read(dst, "3D/Objects/object_1.model")
        zs = [float(z) for z in re.findall(r'z="([-\d.e]+)"', obj)]
        self.assertEqual(min(zs), 0)
        self.assertEqual(max(zs), 30)  # logo (10 mm) on top of the 20 mm base
        xs = [float(x) for x in re.findall(r' x="([-\d.e]+)"', obj)]
        self.assertEqual((min(xs), max(xs)), (-10, 10))  # centred on the object origin

    def test_no_presets_written(self):
        _, dst = self.convert(True)
        names = zipfile.ZipFile(dst).namelist()
        self.assertNotIn("Metadata/project_settings.config", names)
        self.assertIn("BambuStudio", read(dst, "3D/3dmodel.model"))

    def test_component_transforms_are_applied(self):
        src, dst = self.tmp / "t.3mf", self.tmp / "o.3mf"
        solidcraft_3mf(src, True)
        s = read(src, "3D/3dmodel.model").replace('<component objectid="3"/>',
                                                   '<component objectid="3" transform="1 0 0 0 1 0 0 0 1 0 0 5"/>')
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("3D/3dmodel.model", s)
        sc2bambu.convert(src, dst)
        zs = [float(z) for z in re.findall(r'z="([-\d.e]+)"', read(dst, "3D/Objects/object_1.model"))]
        self.assertEqual(max(zs), 35)


if __name__ == "__main__":
    unittest.main()

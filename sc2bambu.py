#!/usr/bin/env python3
"""sc2bambu - turn a coloured SolidCraft 3MF into a Bambu Studio project.

SolidCraft writes each body's colour as a 3MF <basematerials> entry. Bambu Studio
reads those only as "different materials", and when the bodies are grouped as one
object it drops them. This tool writes a Bambu Studio project instead:

  * the bodies stay together as parts of one object, where the design put them;
  * every distinct colour gets its own filament slot, in order of first appearance;
  * every part is assigned to the filament slot of its colour.

The project carries no printer, process or filament presets, so Bambu Studio keeps
the ones you have selected. Load the filaments whose colours the tool prints (or
sync them from your AMS) into those slots.

Standard library only. Usage:  python sc2bambu.py design.3mf [-o out.3mf]
"""
from __future__ import annotations

import argparse
import sys
import uuid
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

__version__ = "0.1.0"

NS = {
    "c": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02",
    "p": "http://schemas.microsoft.com/3dmanufacturing/production/2015/06",
}
MATERIAL_NS = "{http://schemas.microsoft.com/3dmanufacturing/material/2015/02}"
DEFAULT_COLOUR = "#808080"


# --------------------------------------------------------------------------- 3MF reading

@dataclass
class Mesh:
    name: str
    colour: str
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]


@dataclass
class Part:
    name: str
    colour: str
    vertices: list[tuple[float, float, float]]  # world coordinates
    triangles: list[tuple[int, int, int]]


@dataclass
class Group:
    name: str
    parts: list[Part] = field(default_factory=list)


def parse_transform(text: str | None) -> list[float]:
    """3MF 3x4 matrix, row-vector convention: p' = p * M."""
    if not text:
        return [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
    vals = [float(v) for v in text.split()]
    if len(vals) != 12:
        raise ValueError(f"bad transform: {text!r}")
    return vals


def compose(a: list[float], b: list[float]) -> list[float]:
    """Transform that applies a, then b."""
    def m(t):  # 4x4 rows
        return [[t[0], t[1], t[2], 0], [t[3], t[4], t[5], 0], [t[6], t[7], t[8], 0], [t[9], t[10], t[11], 1]]
    A, B = m(a), m(b)
    C = [[sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    return [C[0][0], C[0][1], C[0][2], C[1][0], C[1][1], C[1][2], C[2][0], C[2][1], C[2][2], C[3][0], C[3][1], C[3][2]]


def apply(t: list[float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = v
    return (x * t[0] + y * t[3] + z * t[6] + t[9],
            x * t[1] + y * t[4] + z * t[7] + t[10],
            x * t[2] + y * t[5] + z * t[8] + t[11])


def norm_colour(c: str | None) -> str:
    if not c:
        return DEFAULT_COLOUR
    c = c.strip().upper()
    if not c.startswith("#"):
        c = "#" + c
    return c[:7] if len(c) >= 7 else DEFAULT_COLOUR  # drop alpha, Bambu wants #RRGGBB


def read_3mf(path: Path) -> list[Group]:
    with zipfile.ZipFile(path) as z:
        model_name = next((n for n in z.namelist() if n.lower().endswith("3d/3dmodel.model")), None)
        if model_name is None:
            raise SystemExit(f"{path}: no 3D/3dmodel.model inside - not a 3MF file")
        root = ET.fromstring(z.read(model_name))

    res = root.find("c:resources", NS)
    if res is None:
        raise SystemExit(f"{path}: the model has no resources")

    materials: dict[str, list[str]] = {}
    for bm in res.findall("c:basematerials", NS):
        materials[bm.get("id")] = [norm_colour(b.get("displaycolor")) for b in bm.findall("c:base", NS)]
    for cg in res.findall(f"{MATERIAL_NS}colorgroup"):
        materials[cg.get("id")] = [norm_colour(c.get("color")) for c in cg]

    def colour_of(obj: ET.Element) -> str:
        pid = obj.get("pid")
        i = int(obj.get("pindex", "0"))
        if pid in materials and i < len(materials[pid]):
            return materials[pid][i]
        return DEFAULT_COLOUR

    meshes: dict[str, Mesh] = {}
    components: dict[str, tuple[str, list[tuple[str, list[float]]]]] = {}
    for obj in res.findall("c:object", NS):
        oid, name = obj.get("id"), obj.get("name") or f"Object {obj.get('id')}"
        mesh = obj.find("c:mesh", NS)
        if mesh is not None:
            verts = [(float(v.get("x")), float(v.get("y")), float(v.get("z")))
                     for v in mesh.find("c:vertices", NS)]
            tris = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3")))
                    for t in mesh.find("c:triangles", NS)]
            meshes[oid] = Mesh(name, colour_of(obj), verts, tris)
        comps = obj.find("c:components", NS)
        if comps is not None:
            components[oid] = (name, [(c.get("objectid"), parse_transform(c.get("transform")))
                                      for c in comps.findall("c:component", NS)])

    def flatten(oid: str, t: list[float], depth: int = 0) -> list[Part]:
        if depth > 16:
            raise SystemExit(f"{path}: components nested too deep")
        if oid in meshes:
            m = meshes[oid]
            return [Part(m.name, m.colour, [apply(t, v) for v in m.vertices], m.triangles)]
        if oid in components:
            out: list[Part] = []
            for child, ct in components[oid][1]:
                out += flatten(child, compose(ct, t), depth + 1)
            return out
        raise SystemExit(f"{path}: the build refers to a missing object {oid}")

    groups: list[Group] = []
    build = root.find("c:build", NS)
    for item in build.findall("c:item", NS) if build is not None else []:
        oid = item.get("objectid")
        name = components[oid][0] if oid in components else (meshes[oid].name if oid in meshes else oid)
        groups.append(Group(name.split(":")[0], flatten(oid, parse_transform(item.get("transform")))))
    groups = [g for g in groups if any(p.vertices for p in g.parts)]
    if not groups:
        raise SystemExit(f"{path}: nothing to print (the build is empty)")
    return groups


# --------------------------------------------------------------------------- Bambu project writing

HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">\n')


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def fmt(x: float) -> str:
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def bbox(parts: list[Part]):
    xs = [v[0] for p in parts for v in p.vertices]
    ys = [v[1] for p in parts for v in p.vertices]
    zs = [v[2] for p in parts for v in p.vertices]
    return min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)


def build_project(groups: list[Group], bed: tuple[float, float], source_name: str):
    """Return the project's XML files and the filament colours, slot 1 first."""
    colours: list[str] = []
    for g in groups:
        for p in g.parts:
            if p.colour not in colours:
                colours.append(p.colour)
    slot = {c: i + 1 for i, c in enumerate(colours)}

    obj_file = [HEAD, ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n']
    main_objs, items, settings_objs, instances = [], [], [], []
    mesh_id = 0
    next_id = sum(len(g.parts) for g in groups) + 1
    gap = 10.0
    widths = [bbox(g.parts)[1] - bbox(g.parts)[0] for g in groups]
    cursor = bed[0] - (sum(widths) + gap * (len(groups) - 1)) / 2

    for gi, g in enumerate(groups):
        x0, x1, y0, y1, z0, _ = bbox(g.parts)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        comps, parts_cfg = [], []
        for p in g.parts:
            mesh_id += 1
            obj_file.append(f'  <object id="{mesh_id}" p:UUID="{uuid.uuid4()}" type="model">\n'
                            '   <mesh>\n    <vertices>\n')
            obj_file += [f'     <vertex x="{fmt(v[0] - cx)}" y="{fmt(v[1] - cy)}" z="{fmt(v[2] - z0)}"/>\n'
                         for v in p.vertices]
            obj_file.append('    </vertices>\n    <triangles>\n')
            obj_file += [f'     <triangle v1="{t[0]}" v2="{t[1]}" v3="{t[2]}"/>\n' for t in p.triangles]
            obj_file.append('    </triangles>\n   </mesh>\n  </object>\n')
            comps.append(f'    <component p:path="/3D/Objects/object_1.model" objectid="{mesh_id}" '
                         f'p:UUID="{uuid.uuid4()}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>\n')
            parts_cfg.append(
                f'    <part id="{mesh_id}" subtype="normal_part">\n'
                f'      <metadata key="name" value="{esc(p.name)}"/>\n'
                f'      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                f'      <metadata key="extruder" value="{slot[p.colour]}"/>\n'
                f'      <metadata key="source_file" value="{esc(source_name)}"/>\n'
                f'    </part>\n')
        oid = next_id
        next_id += 1
        px = cursor + widths[gi] / 2
        cursor += widths[gi] + gap
        main_objs.append(f'  <object id="{oid}" p:UUID="{uuid.uuid4()}" type="model">\n   <components>\n'
                         + "".join(comps) + '   </components>\n  </object>\n')
        items.append(f'  <item objectid="{oid}" p:UUID="{uuid.uuid4()}" '
                     f'transform="1 0 0 0 1 0 0 0 1 {fmt(px)} {fmt(bed[1])} 0" printable="1"/>\n')
        settings_objs.append(f'  <object id="{oid}">\n    <metadata key="name" value="{esc(g.name)}"/>\n'
                             f'    <metadata key="extruder" value="{slot[g.parts[0].colour]}"/>\n'
                             + "".join(parts_cfg) + '  </object>\n')
        instances.append(f'    <model_instance>\n      <metadata key="object_id" value="{oid}"/>\n'
                         f'      <metadata key="instance_id" value="0"/>\n'
                         f'      <metadata key="identify_id" value="{100 + gi}"/>\n    </model_instance>\n')
    obj_file.append(' </resources>\n <build/>\n</model>\n')

    main = (HEAD + ' <metadata name="Application">BambuStudio-02.00.00.00</metadata>\n'
            ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
            f' <metadata name="CreationDate">{date.today().isoformat()}</metadata>\n'
            f' <metadata name="Title">{esc(Path(source_name).stem)}</metadata>\n'
            ' <resources>\n' + "".join(main_objs) + ' </resources>\n'
            f' <build p:UUID="{uuid.uuid4()}">\n' + "".join(items) + ' </build>\n</model>\n')
    model_settings = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' + "".join(settings_objs)
                      + '  <plate>\n    <metadata key="plater_id" value="1"/>\n'
                        '    <metadata key="plater_name" value=""/>\n    <metadata key="locked" value="false"/>\n'
                      + "".join(instances) + '  </plate>\n  <assemble>\n  </assemble>\n</config>\n')
    return {"3D/3dmodel.model": main, "3D/Objects/object_1.model": "".join(obj_file),
            "Metadata/model_settings.config": model_settings}, colours


CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
                 ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
                 ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
                 ' <Default Extension="png" ContentType="image/png"/>\n</Types>\n')
RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        ' <Relationship Target="{target}" Id="rel-1" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n</Relationships>\n')


def convert(src: Path, dst: Path, separate: bool = False, bed: tuple[float, float] = (128, 128)) -> list[str]:
    groups = read_3mf(src)
    if not separate and len(groups) > 1:
        groups = [Group(src.stem, [p for g in groups for p in g.parts])]
    files, colours = build_project(groups, bed, src.name)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS.format(target="/3D/3dmodel.model"))
        z.writestr("3D/_rels/3dmodel.model.rels", RELS.format(target="/3D/Objects/object_1.model"))
        for name, text in files.items():
            z.writestr(name, text)
    return colours


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sc2bambu", description=__doc__.split("\n\n")[0])
    ap.add_argument("input", type=Path, help="3MF exported from SolidCraft")
    ap.add_argument("-o", "--output", type=Path, help="Bambu project to write (default: <input>.bambu.3mf)")
    ap.add_argument("--separate", action="store_true",
                    help="keep each 3MF build item as its own object (default: all bodies form one object)")
    ap.add_argument("--bed", default="128,128", help="bed centre in mm as x,y (default 128,128; A1 mini: 90,90)")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    a = ap.parse_args(argv)
    out = a.output or a.input.with_suffix(".bambu.3mf")
    bx, by = (float(v) for v in a.bed.split(","))
    colours = convert(a.input, out, a.separate, (bx, by))
    print(out)
    for i, c in enumerate(colours):
        print(f"  filament {i + 1}: {c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

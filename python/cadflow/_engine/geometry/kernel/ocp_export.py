"""OCP-native export helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from OCP.BRep import BRep_Builder
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.StlAPI import StlAPI_Writer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape
from OCP.IFSelect import IFSelect_RetDone


def make_compound(shapes: Sequence[TopoDS_Shape]) -> TopoDS_Shape:
    if not shapes:
        raise ValueError("No shapes to export")
    if len(shapes) == 1:
        return shapes[0]
    return make_compound_always(shapes)


def make_compound_always(shapes: Sequence[TopoDS_Shape]) -> TopoDS_Shape:
    if not shapes:
        raise ValueError("No shapes to export")
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def export_step_shapes(shapes: Sequence[TopoDS_Shape], filename: str) -> None:
    writer = STEPControl_Writer()
    compound = make_compound(shapes)
    status = writer.Transfer(compound, STEPControl_AsIs)
    # Some OCP builds return int-like statuses; keep failure detection conservative.
    if status != IFSelect_RetDone and int(status) != int(IFSelect_RetDone):
        raise ValueError(f"STEP transfer failed: {status}")
    path = str(Path(filename))
    write_status = writer.Write(path)
    if write_status != IFSelect_RetDone and int(write_status) != int(IFSelect_RetDone):
        raise ValueError(f"STEP write failed: {write_status}")


def write_colored_step(source: Path, filename: str, colors: Sequence[tuple[float, float, float]]) -> None:
    """Style the native STEP without flattening holes or fusing seated components."""
    from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_DocumentTool

    reader = STEPControl_Reader()
    if reader.ReadFile(str(source)) != IFSelect_RetDone or reader.TransferRoots() != 1:
        raise ValueError("Could not reopen the native STEP for coloring")
    shape = reader.OneShape()
    doc = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    palette = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    root = shapes.AddShape(shape, False)
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    for rgb in colors:
        if len(rgb) != 3 or not all(0 <= value <= 1 for value in rgb):
            raise ValueError("STEP colors must be sRGB triples in [0, 1]")
        if not solids.More():
            raise ValueError("Expected one color per solid")
        solid = solids.Current()
        label = root if solid.IsSame(shape) else shapes.AddSubShape(root, solid)
        if label.IsNull():
            raise ValueError("Could not identify the solid to color")
        palette.SetColor(label, Quantity_Color(*rgb, Quantity_TOC_sRGB), XCAFDoc_ColorGen)
        solids.Next()
    if solids.More() or not colors:
        raise ValueError("Expected one color per solid")
    writer = STEPCAFControl_Writer()
    if not writer.Transfer(doc, STEPControl_AsIs) or writer.Write(str(filename)) != IFSelect_RetDone:
        raise ValueError("Could not write colored STEP")


def export_stl_shape(shape: TopoDS_Shape, filename: str) -> None:
    BRepMesh_IncrementalMesh(shape, 0.1).Perform()
    writer = StlAPI_Writer()
    ok = writer.Write(shape, str(Path(filename)))
    if ok is False:
        raise ValueError("STL write failed")

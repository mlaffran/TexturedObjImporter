"""Create persistent FreeCAD objects backed by textured Coin3D geometry."""

from pathlib import Path

import FreeCAD as App

from .path_utils import doc_dir as _doc_dir, safe_resolve as _safe_resolve, to_relative as _to_relative, to_absolute as _to_absolute
from .view_provider import TexturedObjViewProvider


def _unique_name(document, stem):
    base = "TexturedOBJ_" + "".join(c if c.isalnum() else "_" for c in stem)
    name = base
    counter = 2
    while document.getObject(name) is not None:
        name = "{}_{}".format(base, counter)
        counter += 1
    return name


def import_textured_obj(obj_path, mtl_path=None, texture_path=None, document=None):
    """Import *obj_path* and return a persistent FreeCAD FeaturePython object."""
    obj_path = _safe_resolve(Path(obj_path).expanduser())
    if not Path(obj_path).is_file():
        raise FileNotFoundError(obj_path)

    document = document or App.ActiveDocument or App.newDocument("TexturedOBJ")
    name = _unique_name(document, Path(obj_path).stem)
    # App::GeometryPython derives from App::GeoFeature, which is required for the
    # Transform and Placement tools to be enabled in the context menu.
    # GeoFeature also provides the "Placement" property automatically.
    obj = document.addObject("App::GeometryPython", name)
    obj.Label = Path(obj_path).stem
    obj.addProperty("App::PropertyFile", "ObjFile", "Textured OBJ", "Source OBJ mesh")
    obj.addProperty("App::PropertyFile", "MtlFile", "Textured OBJ", "Optional material library override")
    obj.addProperty("App::PropertyFile", "TextureFile", "Textured OBJ", "Optional diffuse texture override")
    obj.addProperty("App::PropertyString", "Status", "Textured OBJ", "Import status")
    obj.addProperty("App::PropertyVector", "Scale", "Textured OBJ", "Scale factors (X, Y, Z)")
    obj.addProperty("App::PropertyBool", "LazyLoading", "Textured OBJ",
                    "When enabled, hidden objects are not loaded from disk until made visible")
    obj.addProperty("App::PropertyBool", "UseRelativePath", "Textured OBJ",
                    "Store OBJ, MTL and texture paths relative to the FCStd document file")
    obj.setEditorMode("Status", 1)
    # Attach proxies before setting file/scale properties so that onChanged
    # and updateData are never called with an uninitialised view provider.
    obj.Proxy = TexturedObjFeature()
    TexturedObjViewProvider(obj.ViewObject)
    obj.ObjFile = obj_path
    obj.MtlFile = _safe_resolve(Path(mtl_path).expanduser()) if mtl_path else ""
    obj.TextureFile = _safe_resolve(Path(texture_path).expanduser()) if texture_path else ""
    obj.Scale = App.Vector(1, 1, 1)
    # recompute() causes FreeCAD to call attach() on the view provider, which
    # sets up self.root and registers the display mode.  After that we call
    # rebuild() explicitly so the mesh is visible immediately without needing
    # a save/reload cycle.
    document.recompute()
    obj.ViewObject.Proxy.rebuild(obj)
    return obj


class TexturedObjFeature:
    """Minimal document proxy; geometry lives in the view provider."""

    def execute(self, obj):
        return None

    def onChanged(self, obj, prop):
        if prop != "UseRelativePath":
            return
        doc_dir = _doc_dir(obj.Document)
        if doc_dir is None:
            # Document not yet saved — cannot convert, leave paths unchanged.
            return
        use_rel = getattr(obj, "UseRelativePath", False)
        convert = _to_relative if use_rel else _to_absolute
        for attr in ("ObjFile", "MtlFile", "TextureFile"):
            current = getattr(obj, attr, "")
            if current:
                converted = convert(current, doc_dir)
                if converted != current:
                    setattr(obj, attr, converted)

    def dumps(self):
        return None

    def loads(self, state):
        return None


"""Coin3D view provider for UV-mapped OBJ meshes."""

from pathlib import Path

import FreeCAD as App
from pivy import coin

from .obj_parser import Material, discover_materials, parse_obj
from .path_utils import doc_dir as _doc_dir, to_absolute as _to_absolute

_MESH_PROPS = frozenset(("ObjFile", "MtlFile", "TextureFile"))


class TexturedObjViewProvider:

    def _init_attrs(self):
        """Initialise all instance attributes.  Called from both __init__ and
        loads() because on document restore FreeCAD reconstructs the proxy via
        __new__ + loads(), bypassing __init__ entirely."""
        self.root = None
        self.scale_node = None      # SoScale — updated in-place; Placement is handled
                                    # automatically by the C++ ViewProviderDragger base
                                    # via its own pcTransform node.
        self.coin_materials = []    # (SoMaterial, base_transparency) pairs — updated
                                    # in-place when ViewObject.Transparency changes.
        self.mesh_loaded = False
        self.dirty = True

    def __init__(self, view_object):
        # Initialise all instance attributes BEFORE assigning Proxy, because
        # view_object.Proxy = self triggers FreeCAD's C++ side synchronously,
        # which can call updateData() or attach() before __init__ continues.
        self._init_attrs()
        view_object.Proxy = self

    def attach(self, view_object):
        if self.root is None:
            self.root = coin.SoSeparator()
            # SoScale lives permanently as child 0.  Placement (position + rotation)
            # is intentionally NOT replicated here — the C++ ViewProviderDragger base
            # writes the Placement property directly into its own pcTransform node
            # (prepended to pcRoot by ViewProvider.cpp), so we must not apply it
            # again or the transform is doubled and the drag preview mismatches the
            # committed result.
            self.scale_node = coin.SoScale()
            self.scale_node.scaleFactor.setValue(1.0, 1.0, 1.0)
            self.root.addChild(self.scale_node)
            view_object.addDisplayMode(self.root, "Textured")
        # If attach() is called after ObjFile is already set (e.g. on document
        # restore or when FreeCAD calls attach() after recompute()), load the mesh.
        obj = getattr(view_object, "Object", None)
        if obj and getattr(obj, "ObjFile", ""):
            self.rebuild(obj)

    def getDisplayModes(self, view_object):
        return ["Textured"]

    def getDefaultDisplayMode(self):
        return "Textured"

    def setDisplayMode(self, mode):
        return mode

    def onChanged(self, view_object, prop):
        """React to ViewObject property changes."""
        if prop == "Visibility" and getattr(view_object, "Visibility", False):
            # When lazy loading is on, trigger a rebuild on the hidden→visible
            # transition so deferred geometry is loaded the first time it is shown.
            obj = getattr(view_object, "Object", None)
            if self.dirty and obj and getattr(obj, "LazyLoading", False):
                self.rebuild(obj)
        elif prop == "Transparency":
            self._apply_transparency(view_object)

    def updateData(self, obj, prop):
        """Called when any property on the document object changes.

        Placement is handled entirely by the C++ ViewProviderDragger base class
        (it writes pcTransform automatically) — we must not touch it here.
        Scale is updated in-place on the SoScale node.
        File properties trigger a full mesh reload.
        """
        if prop == "Scale":
            self._apply_scale(obj)
        elif prop in _MESH_PROPS:
            self.rebuild(obj)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _apply_scale(self, obj):
        """Update the SoScale node in-place from obj.Scale."""
        if self.scale_node is None:
            return
        scale = getattr(obj, "Scale", App.Vector(1, 1, 1))
        sx = scale.x if scale.x != 0 else 1.0
        sy = scale.y if scale.y != 0 else 1.0
        sz = scale.z if scale.z != 0 else 1.0
        self.scale_node.scaleFactor.setValue(sx, sy, sz)

    def _apply_transparency(self, view_object):
        """Apply ViewObject.Transparency (0–100) to all SoMaterial nodes.

        The final per-material transparency combines the global slider value
        with any opacity specified in the MTL file so that semi-transparent
        materials remain relatively more transparent than opaque ones.
        """
        if not self.coin_materials:
            return
        # ViewObject.Transparency is 0 (opaque) – 100 (fully transparent).
        global_t = max(0.0, min(1.0, getattr(view_object, "Transparency", 0) / 100.0))
        for coin_mat, base_t in self.coin_materials:
            # Combine: start from the material's own base transparency, then
            # add the global slider on top (clamped to [0, 1]).
            combined = max(0.0, min(1.0, base_t + global_t * (1.0 - base_t)))
            coin_mat.transparency = combined

    def rebuild(self, obj):
        """Full mesh reload: re-parses OBJ/MTL from disk and rebuilds all
        geometry nodes.  The SoScale node at index 0 is preserved."""
        if self.root is None:
            self.dirty = True
            return

        # When lazy loading is enabled, skip disk I/O for hidden objects and
        # wait until the object becomes visible (onChanged handles that transition).
        if getattr(obj, "LazyLoading", False):
            try:
                visible = obj.ViewObject.Visibility
            except Exception:
                visible = True
            if not visible:
                self.dirty = True
                return

        # Remove everything except the SoScale node at index 0.
        while self.root.getNumChildren() > 1:
            self.root.removeChild(self.root.getNumChildren() - 1)
        self.coin_materials = []

        # Nothing to load yet — property not set or cleared.
        if not getattr(obj, "ObjFile", ""):
            return

        # Resolve relative paths against the document directory when
        # UseRelativePath is enabled.
        doc_dir = _doc_dir(obj.Document)
        def _resolve(path):
            return _to_absolute(path, doc_dir) if path else path

        self.mesh_loaded = False
        self.dirty = True
        try:
            obj_file = _resolve(obj.ObjFile)
            mtl_file = _resolve(obj.MtlFile) if obj.MtlFile else None
            texture_override = _resolve(obj.TextureFile) if obj.TextureFile else None
            data = parse_obj(obj_file)
            materials = discover_materials(obj_file, data, mtl_file)

            # Sync scale into the persistent node.
            self._apply_scale(obj)

            hints = coin.SoShapeHints()
            hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
            hints.shapeType = coin.SoShapeHints.SOLID
            self.root.addChild(hints)

            coordinates = coin.SoCoordinate3()
            coordinates.point.setValues(0, len(data.vertices), data.vertices)
            self.root.addChild(coordinates)

            texcoords = None
            if data.texcoords:
                texcoords = coin.SoTextureCoordinate2()
                # OBJ and OpenGL/Coin both use a bottom-left UV origin.
                texcoords.point.setValues(0, len(data.texcoords), data.texcoords)
                self.root.addChild(texcoords)

            for material_name, (coord_indices, uv_indices) in data.groups.items():
                group = coin.SoSeparator()
                material = materials.get(material_name, Material(material_name))
                texture_file = texture_override or material.texture
                coin_material = coin.SoMaterial()
                coin_material.diffuseColor = material.diffuse
                base_t = max(0.0, min(1.0, 1.0 - material.opacity))
                coin_material.transparency = base_t
                self.coin_materials.append((coin_material, base_t))
                group.addChild(coin_material)
                if texture_file and Path(texture_file).is_file() and texcoords is not None and uv_indices:
                    texture = coin.SoTexture2()
                    texture.filename = str(texture_file)
                    texture.model = coin.SoTexture2.MODULATE
                    group.addChild(texture)
                    binding = coin.SoTextureCoordinateBinding()
                    binding.value = coin.SoTextureCoordinateBinding.PER_VERTEX_INDEXED
                    group.addChild(binding)
                faces = coin.SoIndexedFaceSet()
                faces.coordIndex.setValues(0, len(coord_indices), coord_indices)
                if uv_indices:
                    faces.textureCoordIndex.setValues(0, len(uv_indices), uv_indices)
                group.addChild(faces)
                self.root.addChild(group)
            obj.Status = "Loaded: {} vertices, {} faces, {} material group(s)".format(
                len(data.vertices), sum(indices.count(-1) for indices, _ in data.groups.values()), len(data.groups)
            )
            # Apply the current transparency slider value to the freshly built materials.
            self._apply_transparency(obj.ViewObject)
            self.mesh_loaded = True
            self.dirty = False
        except Exception as exc:
            obj.Status = "Error: {}".format(exc)
            self.mesh_loaded = False
            self.dirty = True
            raise

    def dumps(self):
        return None

    def loads(self, state):
        # On document restore FreeCAD calls loads() on a bare instance created
        # via __new__, so __init__ never ran.  Initialise all attributes here.
        self._init_attrs()

"""Dependency-free OBJ/MTL parser used by the FreeCAD view provider."""

from dataclasses import dataclass, field
from pathlib import Path
import shlex

from .path_utils import safe_resolve as _safe_resolve


@dataclass
class Material:
    name: str
    diffuse: tuple = (1.0, 1.0, 1.0)
    opacity: float = 1.0
    texture: str = ""


@dataclass
class ObjData:
    vertices: list = field(default_factory=list)
    texcoords: list = field(default_factory=list)
    normals: list = field(default_factory=list)
    # material name -> (coordinate indices, texture-coordinate indices)
    groups: dict = field(default_factory=dict)
    material_libraries: list = field(default_factory=list)


def _resolve_index(value, length):
    index = int(value)
    if index == 0:
        raise ValueError("OBJ indices are one-based; zero is invalid")
    resolved = index - 1 if index > 0 else length + index
    if resolved < 0 or resolved >= length:
        raise ValueError("OBJ index {} is out of range for {} items".format(index, length))
    return resolved


def parse_obj(filename):
    data = ObjData()
    current_material = "__default__"
    data.groups[current_material] = ([], [])
    complete_uvs = {current_material: True}

    with open(filename, "r", encoding="utf-8", errors="replace") as stream:
        for line_number, raw_line in enumerate(stream, 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            keyword = fields[0]
            try:
                if keyword == "v" and len(fields) >= 4:
                    data.vertices.append(tuple(float(v) for v in fields[1:4]))
                elif keyword == "vt" and len(fields) >= 3:
                    data.texcoords.append((float(fields[1]), float(fields[2])))
                elif keyword == "vn" and len(fields) >= 4:
                    data.normals.append(tuple(float(v) for v in fields[1:4]))
                elif keyword == "mtllib":
                    data.material_libraries.extend(shlex.split(line[len(keyword):].strip()))
                elif keyword == "usemtl":
                    current_material = line[len(keyword):].strip() or "__default__"
                    data.groups.setdefault(current_material, ([], []))
                    complete_uvs.setdefault(current_material, True)
                elif keyword == "f" and len(fields) >= 4:
                    coord_indices, uv_indices = data.groups[current_material]
                    face_coords = []
                    face_uvs = []
                    has_uv = True
                    for ref in fields[1:]:
                        parts = ref.split("/")
                        face_coords.append(_resolve_index(parts[0], len(data.vertices)))
                        if len(parts) > 1 and parts[1]:
                            face_uvs.append(_resolve_index(parts[1], len(data.texcoords)))
                        else:
                            has_uv = False
                    coord_indices.extend(face_coords)
                    coord_indices.append(-1)
                    if has_uv and complete_uvs[current_material]:
                        uv_indices.extend(face_uvs)
                        uv_indices.append(-1)
                    else:
                        # Keep the streams aligned. This group will be rendered untextured.
                        uv_indices.clear()
                        complete_uvs[current_material] = False
            except (TypeError, ValueError) as exc:
                raise ValueError("{}:{}: {}".format(filename, line_number, exc)) from exc

    if not data.vertices:
        raise ValueError("OBJ file contains no vertices: {}".format(filename))
    data.groups = {name: value for name, value in data.groups.items() if value[0]}
    return data


def parse_mtl(filename):
    materials = {}
    current = None
    with open(filename, "r", encoding="utf-8", errors="replace") as stream:
        for raw_line in stream:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            keyword = fields[0].lower()
            if keyword == "newmtl":
                name = line[len(fields[0]):].strip()
                current = Material(name=name)
                materials[name] = current
            elif current is not None and keyword == "kd" and len(fields) >= 4:
                current.diffuse = tuple(float(v) for v in fields[1:4])
            elif current is not None and keyword in ("d", "tr") and len(fields) >= 2:
                value = float(fields[1])
                current.opacity = value if keyword == "d" else 1.0 - value
            elif current is not None and keyword == "map_kd":
                # The final token is the filename; this also tolerates common map options.
                values = shlex.split(line[len(fields[0]):].strip())
                if values:
                    current.texture = values[-1]
    return materials


def discover_materials(obj_filename, data, mtl_filename=None):
    obj_dir = Path(obj_filename).parent
    candidates = [Path(mtl_filename)] if mtl_filename else [obj_dir / name for name in data.material_libraries]
    materials = {}
    for candidate in candidates:
        candidate = Path(_safe_resolve(candidate))
        if candidate.is_file():
            for material in parse_mtl(candidate).values():
                if material.texture:
                    texture = Path(material.texture).expanduser()
                    if not texture.is_absolute():
                        texture = candidate.parent / texture
                    material.texture = _safe_resolve(texture)
                materials[material.name] = material
    return materials

#!/usr/bin/env python
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Symmetry — IngeTrazo plugin.

Select a group and a reference line; the plugin creates a new group holding
the mirrored (and optionally repeated) geometry, already selected.

Modes
-----
Mirror
    Reflect the selected group across the reference line. The result holds the
    original plus its mirror (unless "keep originals" is on).

Radial
    Repeat the selected group ``N`` times around the reference line's centre.
    A full motif (a whole star point) becomes a radial array.

Star
    Mirror the selected group across the reference line, then repeat the pair
    ``N`` times around the centre. Draw HALF a star point on one side of a line
    that passes through the star's centre, choose 5 copies, and the star is
    built in one step.

Glide
    A row along the reference line whose copies alternate
    mirrored/unmirrored — the classic frieze or wing-rib pattern.

Ring
    Rotate the group ``N`` times around the reference line itself (the line is
    the axis, not the centre), for propellers, fans and radial assemblies.

Helix
    A ring that also advances along the line by Spacing on every copy, for
    helical stacks of blades.

The reference line can be a loose Edge or a group made only of collinear
lines. Select it first and press "Use selected line as reference", then select
the group(s) to copy and press CREATE SYMMETRY. The whole operation is one
undo step.

The Plane normal control says which axis is normal to the reference plane —
the plane the line lies in (X, Y, Z, or Auto), with an angle that turns that
axis about the line to tilt the plane. Mirroring reflects across the plane
through the line perpendicular to it, and Radial/Star turn the copies inside
it — so a flat drawing and a block follow the same rule instead of the plugin
guessing a plane from the geometry.

"Copies as components" turns the source group(s) into one component definition
and every copy into an instance of it: editing one instance updates all of
them, exactly as Make Component does. With it off the copies are ordinary
groups holding baked geometry.
"""
from __future__ import annotations

import copy
import math
import traceback

from PySide6.QtGui import QMatrix4x4, QVector3D
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QLabel, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from core.group import (
    Group, iter_placements, transformed_attrs, world_mesh,
)
from core.history import SnapshotImport
from core.mesh import Mesh

try:  # Component commands (Make Component machinery).
    from core.history import (
        CompoundCommand, GroupToComponentCommand, MakeComponentOfCommand,
    )
    COMPONENTS_SUPPORTED = True
except Exception:  # pragma: no cover - older IngeTrazo builds
    CompoundCommand = GroupToComponentCommand = MakeComponentOfCommand = None
    COMPONENTS_SUPPORTED = False

PLUGIN_NAME = "Symmetry"
TOL = 1e-9
MODE_MIRROR = "mirror"
MODE_RADIAL = "radial"
MODE_STAR = "star"
MODE_GLIDE = "glide"
MODE_RING = "ring"
MODE_HELIX = "helix"
MODE_NAMES = {
    MODE_MIRROR: "Symmetry Mirror",
    MODE_RADIAL: "Symmetry Radial",
    MODE_STAR: "Symmetry Star",
    MODE_GLIDE: "Symmetry Glide",
    MODE_RING: "Symmetry Ring",
    MODE_HELIX: "Symmetry Helix",
}


def log(message):
    print(f"[Symmetry] {message}")


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def _unit(vector):
    """``vector`` normalised by hand — Qt returns a null vector below 1e-5."""
    length = vector.length()
    if length < TOL:
        return None
    return QVector3D(vector) / length


def _perpendicular(vector, axis):
    """The part of ``vector`` perpendicular to ``axis``, normalised."""
    axis = _unit(QVector3D(axis))
    if axis is None:
        return None
    normal = QVector3D(vector) - axis * QVector3D.dotProduct(vector, axis)
    return _unit(normal)


def _fallback_perpendicular(axis):
    for candidate in (QVector3D(0, 0, 1), QVector3D(0, 1, 0),
                      QVector3D(1, 0, 0)):
        normal = _perpendicular(candidate, axis)
        if normal is not None:
            return normal
    return QVector3D(0, 0, 1)


def _mirror_matrix(centre, normal):
    """Reflection about the plane through ``centre`` with normal ``normal``."""
    n = _unit(QVector3D(normal))
    if n is None:
        return QMatrix4x4()
    r = QMatrix4x4(
        1 - 2 * n.x() * n.x(), -2 * n.x() * n.y(), -2 * n.x() * n.z(), 0,
        -2 * n.y() * n.x(), 1 - 2 * n.y() * n.y(), -2 * n.y() * n.z(), 0,
        -2 * n.z() * n.x(), -2 * n.z() * n.y(), 1 - 2 * n.z() * n.z(), 0,
        0, 0, 0, 1)
    t_in = QMatrix4x4()
    t_in.translate(-QVector3D(centre))
    t_out = QMatrix4x4()
    t_out.translate(QVector3D(centre))
    return t_out * r * t_in


def _rotation_matrix(centre, axis, degrees):
    """Rotation of ``degrees`` around the line through ``centre`` with ``axis``."""
    axis = _unit(QVector3D(axis))
    if axis is None:
        return QMatrix4x4()
    m = QMatrix4x4()
    m.translate(QVector3D(centre))
    m.rotate(float(degrees), axis)
    m.translate(-QVector3D(centre))
    return m


def _point_on_line(a, b, mode):
    """The centre used by radial/star: start, midpoint or end of the line."""
    if mode == "start":
        return QVector3D(a)
    if mode == "end":
        return QVector3D(b)
    return (QVector3D(a) + QVector3D(b)) * 0.5


def _translation(vector):
    matrix = QMatrix4x4()
    matrix.translate(QVector3D(vector))
    return matrix


def _closest_on_line(point, a, u):
    """The point of the infinite line ``a + t*u`` closest to ``point``."""
    return QVector3D(a) + u * QVector3D.dotProduct(QVector3D(point) - a, u)


def _mesh_points(meshes):
    """Every vertex position used by faces or edges, without duplicates."""
    points = []
    seen = set()

    def add(point):
        key = (round(point.x(), 7), round(point.y(), 7),
               round(point.z(), 7))
        if key not in seen:
            seen.add(key)
            points.append(QVector3D(point))

    for mesh in meshes:
        for face in getattr(mesh, "faces", ()) or ():
            for point in getattr(face, "vertices", ()) or ():
                add(point)
        for edge in getattr(mesh, "edges", ()) or ():
            add(edge.a)
            add(edge.b)
    return points


def _farthest_pair(points):
    best = None
    best_distance = -1.0
    for i, p in enumerate(points):
        for q in points[i + 1:]:
            distance = (q - p).lengthSquared()
            if distance > best_distance:
                best_distance = distance
                best = (p, q)
    return best


def _farthest_direction(points, a, axis_dir):
    """The direction from the reference line to the motif's farthest point.

    For a star point the tip is the farthest vertex, so this recovers the
    radial direction even when the line is the star's central (vertical) axis.
    """
    best = None
    best_distance = -1.0
    for point in points:
        offset = QVector3D(point) - _closest_on_line(point, a, axis_dir)
        distance = offset.lengthSquared()
        if distance > best_distance:
            best_distance = distance
            best = offset
    return _unit(best) if best is not None else None


def _plane_normal(meshes, axis_dir):
    """The plane the motif actually lies in, as a unit normal.

    Faces give their own normals (a filled drawing is planar), otherwise three
    non-collinear points. The candidate is accepted only when **every** point
    of the motif lies on it: a 3D block has no drawing plane, and inventing one
    from three of its corners put the rotation axis through the block — the
    reason a block seemed not to turn. ``None`` then lets the caller use the
    plane chosen in the panel (or the reference line's own).
    """
    points = _mesh_points(meshes)
    if not points:
        return None
    scale = max((point - points[0]).length() for point in points) or 1.0
    tolerance = max(1e-6, scale * 1e-6)

    def coplanar(normal, origin):
        return all(
            abs(QVector3D.dotProduct(normal, point - origin)) <= tolerance
            for point in points)

    normal = QVector3D()
    for mesh in meshes:
        for face in getattr(mesh, "faces", ()) or ():
            try:
                weight = max(face.area(), 1e-12)
                normal += face.normal() * weight
            except Exception:
                pass
    normal = _unit(normal)
    if normal is not None and coplanar(normal, points[0]):
        return normal

    if len(points) >= 3:
        pair = _farthest_pair(points)
        if pair is not None:
            p0, p1 = pair
            base = p1 - p0
            best = None
            best_area = 0.0
            for point in points:
                offset = point - p0
                area = QVector3D.crossProduct(base, offset).length()
                if area > best_area:
                    best_area = area
                    best = offset
            if best is not None and best_area > 1e-12 * max(base.length(), 1.0):
                normal = _unit(QVector3D.crossProduct(base, best))
                if normal is not None and coplanar(normal, p0):
                    return normal

    # Two points (a line motif): the plane contains the reference line and
    # that line as well.
    if len(points) >= 2:
        pair = _farthest_pair(points)
        if pair is not None:
            normal = _unit(QVector3D.crossProduct(axis_dir, pair[1] - pair[0]))
            if normal is not None and coplanar(normal, pair[0]):
                return normal
    return None


#: World axes offered as the reference plane's normal.
_WORLD_AXIS_NORMALS = {
    "x": QVector3D(1, 0, 0),
    "y": QVector3D(0, 1, 0),
    "z": QVector3D(0, 0, 1),
}


def _chosen_plane_normal(choice, angle, axis_dir):
    """Normal of the reference plane, from the axis chosen in the panel.

    The axis is the plane's normal; the plane must contain the reference
    line, so the axis is made perpendicular to the line first. ``angle`` then
    turns that axis about the line itself, tilting the plane. ``None`` for
    the "auto" choice.
    """
    base = _WORLD_AXIS_NORMALS.get(choice)
    axis = _unit(QVector3D(axis_dir))
    if base is None or axis is None:
        return None
    normal = QVector3D(base) - axis * QVector3D.dotProduct(base, axis)
    normal = _unit(normal)
    if normal is None:
        # The chosen axis is parallel to the line, so no plane containing the
        # line can have it as normal: use the nearest one that can.
        normal = _fallback_perpendicular(axis)
    if abs(float(angle)) > TOL:
        rotation = QMatrix4x4()
        rotation.rotate(float(angle), axis)
        rotated = rotation.mapVector(normal)
        rotated = _unit(rotated)
        if rotated is not None:
            normal = rotated
    return normal


def _world_edges(group):
    """Every edge of ``group`` (and its placements) in world coordinates."""
    edges = []
    try:
        for placed, matrix in iter_placements(group):
            mesh = getattr(placed, "mesh", None)
            if mesh is None:
                continue
            for edge in getattr(mesh, "edges", ()) or ():
                a, b = QVector3D(edge.a), QVector3D(edge.b)
                if matrix is not None:
                    a, b = matrix.map(a), matrix.map(b)
                edges.append((a, b))
    except Exception:
        log("Could not read the group's edges:\n" + traceback.format_exc())
        return []
    return edges


def _group_line(group):
    """``(a, b)`` when ``group`` is made only of collinear lines, else None."""
    mesh = None
    try:
        mesh = world_mesh(group)
    except Exception:
        return None
    if getattr(mesh, "faces", None):
        return None
    edges = _world_edges(group)
    if not edges:
        return None

    points = []
    seen = set()
    for a, b in edges:
        for point in (a, b):
            key = (round(point.x(), 6), round(point.y(), 6),
                   round(point.z(), 6))
            if key not in seen:
                seen.add(key)
                points.append(point)
    if len(points) < 2:
        return None

    a, b = _farthest_pair(points)
    length = (b - a).length()
    if length < TOL:
        return None
    u = (b - a) / length
    tolerance = max(1e-6, length * 1e-6)
    for point in points:
        offset = point - a
        along = QVector3D.dotProduct(offset, u)
        if (offset - u * along).length() > tolerance:
            return None          # a bend: not a reference line
    return QVector3D(a), QVector3D(b)


def _candidate_label(kind, group, a, b):
    where = (f"({a.x():.3f}, {a.y():.3f}, {a.z():.3f}) → "
             f"({b.x():.3f}, {b.y():.3f}, {b.z():.3f})")
    if kind == "group":
        return f'Line group "{getattr(group, "name", "?")}"  {where}'
    return f"Edge  {where}"


def _line_candidates(scene, selection):
    """Every selected thing that can act as a reference line."""
    items = []
    seen = set()

    def remember(kind, group, a, b, edge=None):
        key = tuple(sorted((
            (round(a.x(), 6), round(a.y(), 6), round(a.z(), 6)),
            (round(b.x(), 6), round(b.y(), 6), round(b.z(), 6)))))
        if key in seen:
            return
        seen.add(key)
        items.append({"kind": kind, "group": group, "edge": edge,
                      "a": QVector3D(a), "b": QVector3D(b),
                      "label": _candidate_label(kind, group, a, b)})

    for entry in selection or ():
        # A loose edge: the selection itself is the line.
        if (hasattr(entry, "v0") and hasattr(entry, "v1")
                and not hasattr(entry, "mesh")):
            try:
                remember("edge", None, entry.v0.position, entry.v1.position,
                         edge=entry)
            except Exception:
                pass

    for entry in selection or ():
        # A group made only of collinear lines.
        if not (hasattr(entry, "mesh") and hasattr(entry, "name")):
            continue
        line = _group_line(entry)
        if line is not None:
            remember("group", entry, line[0], line[1])
    return items


def _copy_edge_flags(source, target, curve_ids):
    """Carry soft/hidden/layer/material/curve onto a copy, with fresh curves."""
    try:
        target.soft = bool(getattr(source, "soft", False))
    except Exception:
        pass
    try:
        target.hidden = bool(getattr(source, "hidden", False))
    except Exception:
        pass
    try:
        target.layer = getattr(source, "layer", None)
    except Exception:
        pass
    try:
        material = getattr(source, "material", None)
        target.material = copy.deepcopy(material) if material else None
    except Exception:
        pass
    try:
        curve = getattr(source, "curve", None)
        if curve is None:
            target.curve = None
        else:
            if curve not in curve_ids:
                curve_ids[curve] = Mesh.next_curve_id()
            target.curve = curve_ids[curve]
    except Exception:
        pass


def _merge_mesh(destination, source, matrix):
    """Merge ``source`` mapped through ``matrix`` into ``destination``.

    Face rings are reversed under a mirror so every face keeps its front, and
    texture maps are re-fitted. Edges keep their display flags and get fresh
    curve ids (so a mirrored circle does not select together with the
    original).
    """
    mirror = matrix.determinant() < 0.0
    curve_ids = {}

    def mapped(point):
        return matrix.map(QVector3D(point))

    for face in getattr(source, "faces", ()) or ():
        points = [mapped(point) for point in face.vertices]
        holes = [[mapped(point) for point in hole]
                 for hole in getattr(face, "holes", ()) or ()]
        if mirror:
            points.reverse()
            holes = [hole[::-1] for hole in holes]
        try:
            new_face = destination.add_face(points, holes or None)
        except Exception:
            continue
        try:
            attrs = (transformed_attrs(dict(face.attrs), matrix)
                     if getattr(face, "attrs", None) else {})
        except Exception:
            attrs = dict(getattr(face, "attrs", None) or {})
        if attrs:
            new_face.attrs.update(attrs)

    for edge in getattr(source, "edges", ()) or ():
        try:
            new_edge = destination.add_edge(mapped(edge.a), mapped(edge.b))
        except Exception:
            continue
        _copy_edge_flags(edge, new_edge, curve_ids)


def _merge_group(destination, group, matrix):
    """Merge every placement of ``group`` through ``matrix``."""
    for placed, placement in iter_placements(group):
        mesh = getattr(placed, "mesh", None)
        if mesh is None:
            continue
        world = matrix if placement is None else matrix * placement
        _merge_mesh(destination, mesh, world)


#: Group attributes an instance inherits from its definition.
_INHERITED = ("layer", "ifc", "billboard", "text3d", "ext", "hidden", "locked",
              "source")


def _copy_shared_attrs(source, target):
    """Carry the user-facing attributes across a shared placement."""
    for attr in _INHERITED:
        try:
            value = getattr(source, attr, None)
            if attr in ("ifc", "text3d", "ext"):
                value = copy.deepcopy(value) if value else None
            setattr(target, attr, value)
        except Exception:
            pass
    try:
        material = getattr(source, "material", None)
        target.material = copy.deepcopy(material) if material else None
    except Exception:
        pass
    try:
        target.images = list(getattr(source, "images", None) or ())
    except Exception:
        pass


def _shared_placement(group):
    """A placement of ``group`` that SHARES its mesh instead of copying it.

    The nested children of a component are placements of their own: same
    prototype mesh, own matrix. Nothing on ``group`` is modified, so the
    operation stays undoable without hidden side effects.
    """
    placement = Group(group.mesh, name=getattr(group, "name", None))
    placement.xform = (QMatrix4x4(group.xform)
                       if getattr(group, "xform", None) is not None
                       else QMatrix4x4())
    placement.component = bool(getattr(group, "component", False))
    _copy_shared_attrs(group, placement)
    placement.children = [_shared_placement(child)
                          for child in (getattr(group, "children", None) or ())]
    return placement


def _component_instance(prototype, matrix):
    """A new instance of ``prototype``'s definition placed by ``matrix``.

    The mesh and the nested placements are shared, never copied: editing the
    definition (or any instance) reaches every copy.
    """
    base = (QMatrix4x4(prototype.xform)
            if getattr(prototype, "xform", None) is not None else QMatrix4x4())
    instance = Group(prototype.mesh, name=getattr(prototype, "name", None))
    instance.xform = QMatrix4x4(matrix) * base
    instance.component = True
    _copy_shared_attrs(prototype, instance)
    instance.children = [_shared_placement(child)
                         for child in (getattr(prototype, "children", None) or ())]
    return instance


# ---------------------------------------------------------------------------
# Symmetry plan
# ---------------------------------------------------------------------------
def _symmetry_plan(mode, copies, include_original, mirror, rotation_centre,
                   rotation_axis, axis_dir=None, origin=None, spacing=1.0):
    """The list of matrices to apply to the motif.

    ``include_original`` is True when the source group is being consumed: the
    result then starts at the original position. When the source is kept, that
    first position is skipped so the result does not sit on top of it.
    """
    identity = QMatrix4x4()
    matrices = []
    if mode == MODE_MIRROR:
        if include_original:
            matrices.append(identity)
        matrices.append(mirror)
        return matrices

    copies = max(1, int(copies))

    if mode == MODE_GLIDE:
        axis = _unit(QVector3D(axis_dir)) if axis_dir is not None else None
        if axis is None:
            axis = QVector3D(1, 0, 0)
        for k in range(copies):
            if k == 0 and not include_original:
                continue
            matrix = _translation(axis * (float(spacing) * k))
            if k % 2 == 1:
                matrix = matrix * mirror
            matrices.append(matrix)
        return matrices

    if mode in (MODE_RING, MODE_HELIX):
        centre = QVector3D(origin) if origin is not None else QVector3D(
            rotation_centre)
        axis = _unit(QVector3D(rotation_axis)) if rotation_axis is not None \
            else None
        if axis is None:
            axis = QVector3D(0, 0, 1)
        for k in range(copies):
            if k == 0 and not include_original:
                continue
            rotation = _rotation_matrix(centre, axis, 360.0 * k / copies)
            if mode == MODE_HELIX:
                rotation = _translation(axis * (float(spacing) * k)) * rotation
            matrices.append(rotation)
        return matrices

    for k in range(copies):
        angle = 360.0 * k / copies
        rotation = _rotation_matrix(rotation_centre, rotation_axis, angle)
        if mode == MODE_RADIAL:
            if k == 0 and not include_original:
                continue
            matrices.append(rotation)
        else:  # star
            matrices.append(rotation * mirror)
            if include_original or k > 0:
                matrices.append(rotation)
    return matrices


class ReferenceDialog(QDialog):
    """Pick which selected line is the reference axis."""

    def __init__(self, candidates, parent=None):
        super().__init__(parent)
        self.setWindowTitle(PLUGIN_NAME + " — choose the reference line")
        self.setModal(True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "More than one line is selected. Which one is the reference?"))
        self.combo = QComboBox()
        for index, candidate in enumerate(candidates):
            self.combo.addItem(candidate["label"], index)
        layout.addWidget(self.combo)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok |
            QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected(self):
        index = self.combo.currentData()
        return None if index is None else int(index)


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------
class SymmetryPanel:
    def __init__(self, app):
        self.app = app
        self.widget = QWidget()
        self._reference = None          # (QVector3D, QVector3D)
        self._reference_group = None    # Group when the line is a group
        self._reference_edge = None     # loose Edge when the line is an edge
        self._reference_groups = []     # every selected line-only group
        self._build_ui()
        self._update_controls()

    # ---- UI ----------------------------------------------------------------
    def _build_ui(self):
        layout = QVBoxLayout(self.widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        title = QLabel("Symmetry from a group and a reference line")
        title.setStyleSheet("font-weight:bold; font-size:13px;")
        layout.addWidget(title)

        help_lbl = QLabel(
            "Select an Edge or a line-only group as the reference and press "
            "\"Use selected line as reference\". Then select the group(s) to "
            "copy. Mirror reflects it; Star mirrors HALF a point and repeats "
            "it around the centre; Glide marches alternating mirrored copies "
            "along the line; Ring/Helix turn copies around the line itself.\n"
            "The Plane normal is the axis normal to the plane the line lies "
            "in (a line along Y uses Z); the angle tilts that axis about the "
            "line.\n"
            "Copies as components: the source becomes the shared definition "
            "and every copy an instance of it.")
        help_lbl.setWordWrap(True)
        layout.addWidget(help_lbl)

        self.ref_lbl = QLabel("Reference: not set")
        self.ref_lbl.setWordWrap(True)
        layout.addWidget(self.ref_lbl)

        self.btn_capture = QPushButton("Use selected line as reference")
        self.btn_capture.clicked.connect(self._capture_reference)
        layout.addWidget(self.btn_capture)

        layout.addWidget(QLabel("Mode"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Mirror (one reflection)", MODE_MIRROR)
        self.mode_combo.addItem("Radial (N rotated copies around a centre)",
                                MODE_RADIAL)
        self.mode_combo.addItem("Star (mirror + N rotated copies)", MODE_STAR)
        self.mode_combo.addItem("Glide (row along the line, alternating "
                                "mirrored)", MODE_GLIDE)
        self.mode_combo.addItem("Ring (N copies around the line itself)",
                                MODE_RING)
        self.mode_combo.addItem("Helix (ring + advance along the line)",
                                MODE_HELIX)
        self.mode_combo.currentIndexChanged.connect(self._update_controls)
        layout.addWidget(self.mode_combo)

        self.copies_lbl = QLabel("Copies around the centre")
        layout.addWidget(self.copies_lbl)
        self.copies_spin = QSpinBox()
        self.copies_spin.setRange(1, 64)
        self.copies_spin.setValue(5)
        self.copies_spin.valueChanged.connect(self._update_step_label)
        layout.addWidget(self.copies_spin)

        self.spacing_lbl = QLabel("Spacing along the line (m)")
        layout.addWidget(self.spacing_lbl)
        self.spacing_spin = QDoubleSpinBox()
        self.spacing_spin.setRange(0.001, 1000.0)
        self.spacing_spin.setDecimals(3)
        self.spacing_spin.setSingleStep(0.1)
        self.spacing_spin.setValue(1.0)
        self.spacing_spin.valueChanged.connect(self._update_step_label)
        layout.addWidget(self.spacing_spin)

        self.centre_lbl = QLabel("Centre of rotation")
        layout.addWidget(self.centre_lbl)
        self.centre_combo = QComboBox()
        self.centre_combo.addItem("Reference line: midpoint", "mid")
        self.centre_combo.addItem("Reference line: start", "start")
        self.centre_combo.addItem("Reference line: end", "end")
        layout.addWidget(self.centre_combo)

        self.plane_lbl = QLabel("Plane normal (axis)")
        layout.addWidget(self.plane_lbl)
        self.plane_combo = QComboBox()
        self.plane_combo.addItem("Auto — from the geometry", "auto")
        self.plane_combo.addItem("X axis", "x")
        self.plane_combo.addItem("Y axis", "y")
        self.plane_combo.addItem("Z axis", "z")
        self.plane_combo.setToolTip(
            "The axis normal to the reference plane (the plane the line lies "
            "in). Example: a line along Y uses the Z axis.\n"
            "Mirroring reflects across the plane through the line "
            "perpendicular to this one; Radial/Star turn the copies inside "
            "this plane.\n"
            "Auto reads the plane of a flat drawing; for a 3D block it uses "
            "the axis closest to the world axes.")
        self.plane_combo.currentIndexChanged.connect(self._update_controls)
        layout.addWidget(self.plane_combo)

        self.plane_angle_lbl = QLabel("Angle around the reference line (°)")
        layout.addWidget(self.plane_angle_lbl)
        self.plane_angle_spin = QDoubleSpinBox()
        self.plane_angle_spin.setRange(-180.0, 180.0)
        self.plane_angle_spin.setDecimals(1)
        self.plane_angle_spin.setSingleStep(5.0)
        self.plane_angle_spin.setValue(0.0)
        self.plane_angle_spin.setToolTip(
            "Turns the chosen axis (the plane's normal) about the reference "
            "line, so the same X/Y/Z base can be tilted to any plane that "
            "still contains the line. Ignored by Auto.")
        layout.addWidget(self.plane_angle_spin)

        self.step_lbl = QLabel("")
        self.step_lbl.setWordWrap(True)
        layout.addWidget(self.step_lbl)

        self.keep_chk = QCheckBox("Keep original groups in the document")
        self.keep_chk.setChecked(False)
        self.keep_chk.setToolTip(
            "Off: the source groups are replaced by the result, which already "
            "includes the original position.\n"
            "On: the source groups stay where they are and the result holds "
            "only the new copies (no duplicate on top of the original).")
        layout.addWidget(self.keep_chk)

        self.component_chk = QCheckBox("Copies as components")
        self.component_chk.setChecked(False)
        self.component_chk.setToolTip(
            "Off: every copy is an ordinary group with its own baked "
            "geometry.\n"
            "On: the selected group(s) become ONE component definition and "
            "every copy is an instance of it. Editing one instance updates "
            "all of them (and the original), as Make Component does.")
        if not COMPONENTS_SUPPORTED:
            self.component_chk.setChecked(False)
            self.component_chk.setEnabled(False)
            self.component_chk.setToolTip(
                "This IngeTrazo version has no component commands.")
        layout.addWidget(self.component_chk)

        self.erase_groups_chk = QCheckBox("Erase reference group(s)")
        self.erase_groups_chk.setChecked(False)
        self.erase_groups_chk.setToolTip(
            "Remove the line-only group(s) that were selected as the "
            "reference. The reference axis itself is erased only if it is one "
            "of those groups, or when \"Erase reference line\" is also on.")
        layout.addWidget(self.erase_groups_chk)

        self.erase_line_chk = QCheckBox("Erase reference line")
        self.erase_line_chk.setChecked(False)
        self.erase_line_chk.setToolTip(
            "Remove the reference line from the document: a loose Edge is "
            "deleted, and a line-only group used as the axis is removed.")
        layout.addWidget(self.erase_line_chk)

        self.btn_run = QPushButton("CREATE SYMMETRY")
        self.btn_run.setStyleSheet(
            "font-weight:bold; padding:10px; background:#2a6; "
            "color:white; font-size:13px;")
        self.btn_run.clicked.connect(self._execute)
        layout.addWidget(self.btn_run)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        layout.addStretch(1)

    def _set_status(self, message):
        self.status_lbl.setText(message)

    def _scene(self):
        return self.app.viewport.scene

    def _mode(self):
        return self.mode_combo.currentData() or MODE_MIRROR

    def _update_step_label(self):
        mode = self._mode()
        copies = max(1, int(self.copies_spin.value()))
        if mode == MODE_MIRROR:
            text = "One reflection across the line."
        elif mode == MODE_RADIAL:
            text = (f"{copies} cop{'y' if copies == 1 else 'ies'} — step "
                    f"{360.0 / copies:.4g}° around the centre.")
        elif mode == MODE_STAR:
            text = (f"{copies} point{'s' if copies != 1 else ''}, each "
                    f"mirrored — step {360.0 / copies:.4g}° around the "
                    "centre.")
        elif mode == MODE_GLIDE:
            text = (f"{copies} cop{'y' if copies == 1 else 'ies'} along the "
                    "line, alternating mirrored/unmirrored.")
        elif mode == MODE_RING:
            text = (f"{copies} cop{'y' if copies == 1 else 'ies'} turning "
                    "around the reference line itself.")
        elif mode == MODE_HELIX:
            text = (f"{copies} cop{'y' if copies == 1 else 'ies'} turning "
                    "and advancing along the reference line.")
        else:
            text = "Choose a mode."
        self.step_lbl.setText(text)

    def _update_controls(self):
        mode = self._mode()
        translating = mode in (MODE_GLIDE, MODE_HELIX)
        radial = mode in (MODE_RADIAL, MODE_STAR)
        planar = mode not in (MODE_RING, MODE_HELIX)
        self.copies_spin.setEnabled(mode != MODE_MIRROR)
        self.centre_lbl.setVisible(radial)
        self.centre_combo.setVisible(radial)
        self.spacing_lbl.setVisible(translating)
        self.spacing_spin.setVisible(translating)
        self.plane_lbl.setVisible(planar)
        self.plane_combo.setVisible(planar)
        manual_plane = (planar
                        and (self.plane_combo.currentData() or "auto") != "auto")
        self.plane_angle_lbl.setVisible(manual_plane)
        self.plane_angle_spin.setVisible(manual_plane)
        self.erase_groups_chk.setVisible(mode == MODE_MIRROR)

        if mode == MODE_MIRROR:
            self.copies_lbl.setText("Copies")
            self.copies_lbl.setVisible(False)
            self.copies_spin.setVisible(False)
        else:
            self.copies_lbl.setVisible(True)
            self.copies_spin.setVisible(True)
            if mode in (MODE_RADIAL, MODE_STAR, MODE_RING):
                self.copies_lbl.setText("Copies around the centre")
            else:
                self.copies_lbl.setText("Copies along the line")
        self._update_step_label()

    def _pick_candidate(self, candidates):
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        dialog = ReferenceDialog(candidates, self.widget)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        index = dialog.selected()
        if index is None or not (0 <= index < len(candidates)):
            return None
        return candidates[index]

    # ---- reference ---------------------------------------------------------
    def _capture_reference(self):
        scene = self._scene()
        candidates = _line_candidates(scene, scene.selection)
        chosen = self._pick_candidate(candidates)
        if chosen is None:
            if not candidates:
                QMessageBox.warning(
                    self.widget, PLUGIN_NAME,
                    "Select one reference line first: an Edge, or a group "
                    "made only of collinear lines.")
            return
        self._reference = (QVector3D(chosen["a"]), QVector3D(chosen["b"]))
        self._reference_group = chosen["group"]
        self._reference_edge = chosen.get("edge")
        self._reference_groups = [item["group"] for item in candidates
                                  if item["group"] is not None]
        self.ref_lbl.setText("Reference: " + chosen["label"])
        self._set_status("Reference captured. Now select the group(s) to "
                         "copy and press CREATE SYMMETRY.")

    def _current_reference(self):
        """The captured line, or one auto-detected from the selection.

        Returns ``(line, chosen_group, chosen_edge, reference_groups)`` so the
        erase options know exactly which objects to remove.
        """
        if self._reference is not None:
            return (self._reference, self._reference_group,
                    self._reference_edge, self._reference_groups)
        scene = self._scene()
        candidates = _line_candidates(scene, scene.selection)
        chosen = None
        if len(candidates) == 1:
            chosen = candidates[0]
        elif len(candidates) > 1:
            chosen = self._pick_candidate(candidates)
        if chosen is None:
            return None, None, None, []
        groups = [item["group"] for item in candidates
                  if item["group"] is not None]
        return ((QVector3D(chosen["a"]), QVector3D(chosen["b"])),
                chosen["group"], chosen.get("edge"), groups)

    # ---- execute -----------------------------------------------------------
    def _execute(self):
        scene = self._scene()
        reference, reference_group, reference_edge, reference_groups = \
            self._current_reference()
        if reference is None:
            QMessageBox.warning(
                self.widget, PLUGIN_NAME,
                "No reference line. Select an Edge or a line-only group and "
                "press \"Use selected line as reference\".")
            return

        motifs = [entry for entry in scene.selection
                  if isinstance(entry, Group) and entry in scene.groups]
        if reference_group is not None:
            motifs = [group for group in motifs if group is not reference_group]
        if not motifs:
            QMessageBox.warning(
                self.widget, PLUGIN_NAME,
                "Select at least one group to copy (a different group from "
                "the reference line).")
            return

        a, b = reference
        axis_dir = _unit(b - a)
        if axis_dir is None:
            QMessageBox.warning(self.widget, PLUGIN_NAME,
                                "The reference line is too short.")
            return

        mode = self._mode()
        copies = max(1, int(self.copies_spin.value()))
        keep_originals = self.keep_chk.isChecked()
        include_original = not keep_originals
        rotation_centre = _point_on_line(a, b, self.centre_combo.currentData())
        spacing = float(self.spacing_spin.value())
        erase_groups = (mode == MODE_MIRROR
                        and self.erase_groups_chk.isChecked())
        erase_line = self.erase_line_chk.isChecked()
        plane_choice = self.plane_combo.currentData() or "auto"
        plane_angle = float(self.plane_angle_spin.value())

        base_meshes = []
        for group in motifs:
            try:
                base_meshes.append(world_mesh(group))
            except Exception:
                log("Could not read a group:\n" + traceback.format_exc())
        if not base_meshes:
            QMessageBox.warning(self.widget, PLUGIN_NAME,
                                "The selected groups have no geometry.")
            return

        # The reference plane — the plane the line belongs to — named by its
        # normal axis. Both the mirror and the turn read that normal, so a
        # flat drawing and a block follow the same rule instead of guessing a
        # plane from the geometry.
        drawing_normal = _chosen_plane_normal(plane_choice, plane_angle,
                                              axis_dir)
        if drawing_normal is None:                      # Auto
            drawing_normal = _plane_normal(base_meshes, axis_dir)
        if drawing_normal is None:
            # A 3D block has no drawing plane: use the plane through the
            # line closest to the world planes.
            drawing_normal = _fallback_perpendicular(axis_dir)

        mirror_normal = _unit(QVector3D.crossProduct(axis_dir, drawing_normal))
        if mirror_normal is None:
            offset = _farthest_direction(
                _mesh_points(base_meshes), a, axis_dir)
            mirror_normal = (_unit(QVector3D.crossProduct(
                axis_dir, offset)) if offset is not None else None)
        if mirror_normal is None:
            mirror_normal = _fallback_perpendicular(axis_dir)

        rotation_axis = drawing_normal
        mirror = _mirror_matrix(rotation_centre, mirror_normal)

        if mode in (MODE_RING, MODE_HELIX):
            plan_centre = QVector3D(a)
            plan_axis = axis_dir
        else:
            plan_centre = rotation_centre
            plan_axis = rotation_axis

        matrices = _symmetry_plan(
            mode, copies, include_original, mirror, plan_centre, plan_axis,
            axis_dir=axis_dir, origin=a, spacing=spacing)
        if not matrices:
            QMessageBox.warning(
                self.widget, PLUGIN_NAME,
                "Nothing to create: with \"Keep original groups\" on, choose "
                "at least 2 copies.")
            return

        name = MODE_NAMES.get(mode, "Symmetry")
        use_components = bool(self.component_chk.isChecked()
                              and COMPONENTS_SUPPORTED)
        state = {"results": [], "faces": 0, "edges": 0}

        def _erase_reference(current_scene):
            # Optional erase of the reference after the copies exist.
            if erase_groups:
                for group in reference_groups:
                    if group is not None and group in current_scene.groups:
                        current_scene.groups.remove(group)
                        try:
                            current_scene.selection.discard(group)
                        except Exception:
                            pass
            if erase_line:
                if reference_edge is not None:
                    try:
                        current_scene.mesh.remove_edge(reference_edge)
                        current_scene.mesh.prune_orphan_vertices()
                    except Exception:
                        log("Could not erase the reference edge:\n"
                            + traceback.format_exc())
                if (reference_group is not None
                        and reference_group in current_scene.groups):
                    current_scene.groups.remove(reference_group)
                    try:
                        current_scene.selection.discard(reference_group)
                    except Exception:
                        pass

        if use_components:
            # The source becomes ONE definition and every copy an instance of
            # it. A single group is converted in place (Make Component); a
            # multi-group selection is nested into a container component.
            definition = {"group": None}
            if len(motifs) == 1:
                convert = GroupToComponentCommand(motifs[0])
                definition["group"] = motifs[0]
            else:
                convert = MakeComponentOfCommand([], [], motifs, name=name)

            def make_instances(current_scene):
                prototype = (definition["group"]
                             or getattr(convert, "container", None))
                if prototype is None:
                    return
                definition["group"] = prototype
                instances = []
                for matrix in matrices:
                    instance = _component_instance(prototype, matrix)
                    current_scene.groups.append(instance)
                    instances.append(instance)
                if not instances:
                    return
                # The source was consumed: the definition leaves the model,
                # but the instances keep its shared mesh alive.
                if not keep_originals and prototype in current_scene.groups:
                    current_scene.groups.remove(prototype)
                try:
                    current_scene.selection.clear()
                    for instance in instances:
                        current_scene.selection.add(instance)
                except Exception:
                    pass
                _erase_reference(current_scene)
                state["results"] = instances
                state["faces"] = len(prototype.mesh.faces)
                state["edges"] = len(prototype.mesh.edges)
                for child in getattr(prototype, "children", None) or ():
                    state["faces"] += len(child.mesh.faces)
                    state["edges"] += len(child.mesh.edges)

            # Both halves are one undo step: the conversion first, then the
            # copies, reverted in reverse.
            command = CompoundCommand([convert, SnapshotImport(make_instances)])
        else:
            def mutate(current_scene):
                mesh = Mesh()
                for matrix in matrices:
                    for group in motifs:
                        _merge_group(mesh, group, matrix)
                if not mesh.faces and not mesh.edges:
                    return

                result = Group(mesh, name=name)
                try:
                    result.layer = getattr(motifs[0], "layer", None)
                except Exception:
                    pass
                try:
                    first_material = getattr(motifs[0], "material", None)
                    if first_material is not None and all(
                            getattr(group, "material", None) == first_material
                            for group in motifs):
                        result.material = copy.deepcopy(first_material)
                except Exception:
                    pass

                if not keep_originals:
                    for group in motifs:
                        if group in current_scene.groups:
                            current_scene.groups.remove(group)
                current_scene.groups.append(result)
                try:
                    current_scene.selection.clear()
                    current_scene.selection.add(result)
                except Exception:
                    pass

                _erase_reference(current_scene)

                state["results"] = [result]
                state["faces"] = len(mesh.faces)
                state["edges"] = len(mesh.edges)

            command = SnapshotImport(mutate)

        # A fresh curve id per copied contour: otherwise selecting one copy's
        # circle would select every copy's.
        viewport = self.app.viewport
        try:
            viewport.history.execute(command)
        except Exception:
            log("Symmetry failed:\n" + traceback.format_exc())
            QMessageBox.critical(self.widget, PLUGIN_NAME,
                                 "Symmetry failed: " + traceback.format_exc())
            return
        if getattr(viewport.history, "last_error", None):
            QMessageBox.critical(
                self.widget, PLUGIN_NAME,
                f"Symmetry failed: {viewport.history.last_error}")
            return

        results = state["results"]
        if not results:
            QMessageBox.warning(self.widget, PLUGIN_NAME,
                                "The selection produced no geometry.")
            return

        notify = getattr(viewport, "notify_scene_changed", None)
        if callable(notify):
            notify()
        viewport.update()
        try:
            scene.selection.clear()
            for result in results:
                scene.selection.add(result)
        except Exception:
            pass

        if use_components:
            message = (f"{len(results)} component instance(s) from "
                       f"{len(motifs)} group(s), sharing one definition. "
                       "The new components are selected.")
        else:
            message = (f"{len(matrices)} cop{'y' if len(matrices) == 1 else 'ies'} "
                       f"from {len(motifs)} group(s) — {state['faces']} face(s), "
                       f"{state['edges']} edge(s). The new group is selected.")
        flash = getattr(viewport, "flash_status", None)
        if callable(flash):
            flash(message, 6000)
        log(message)
        self._set_status(message)

    # ---- document lifecycle -------------------------------------------------
    def reset(self, *_args):
        self._reference = None
        self._reference_group = None
        self._reference_edge = None
        self._reference_groups = []
        self.ref_lbl.setText("Reference: not set")
        self._set_status("Select the reference line and the group(s) to copy.")


def setup(app):
    """IngeTrazo entry point — called when the application starts."""
    try:
        panel = SymmetryPanel(app)
        dock = app.add_panel(PLUGIN_NAME, panel.widget, name="symmetry_panel")
        app.add_menu_action(
            "Symmetry…",
            lambda: app.show_panel(dock),
            tip=("Mirror, radial, star, glide, ring and helix copies from a "
                 "group and a reference line."))
        if hasattr(app, "on_document_changed"):
            app.on_document_changed(panel.reset)
        log("Setup OK")
    except Exception:
        log("SETUP CRASH:\n" + traceback.format_exc())

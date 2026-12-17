import json
import math
import os
import re
import adsk.core
import adsk.fusion

from lib import fusionAddInUtils as futil
import config

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_cmd'
CMD_NAME = f'Heat-Set Insert Fastener v{config.VERSION}'
CMD_DESCRIPTION = (
    'Zaznacz dowolną liczbę okrągłych krawędzi otworów i kliknij „Wstaw”, '
    'aby dodać modele 3D mosiężnych wkładek gwintowanych do wspólnego komponentu Inserty.'
)
IS_PROMOTED = True

WORKSPACE_ID = 'FusionSolidEnvironment'
PANEL_ID = 'InsertPanel'
BESIDE_CMD_ID = 'FusionFastenersCommand'

ADDIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ICON_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', '')
PRESET_FILE = os.path.join(ADDIN_ROOT, 'presets.json')
MODELS_DIR = os.path.join(ADDIN_ROOT, 'models')

local_handlers = []

PRESETS = []
PRESET_BY_NAME = {}
STEP_FILES = []

# Standard ISO metric minor (tap-drill) diameters in mm
METRIC_MINOR_MM = {
    1.6: 1.25,
    2.0: 1.60,
    2.5: 2.05,
    3.0: 2.50,
    3.5: 2.90,
    4.0: 3.30,
    5.0: 4.20,
    6.0: 5.00,
    8.0: 6.80,
    10.0: 8.50,
    12.0: 10.20,
}

# Standard ISO metric coarse pitches in mm (for thread lookup fallback)
METRIC_COARSE_PITCH_MM = {
    1.6: 0.35,
    2.0: 0.4,
    2.5: 0.45,
    3.0: 0.5,
    4.0: 0.7,
    5.0: 0.8,
    6.0: 1.0,
    8.0: 1.25,
    10.0: 1.5,
    12.0: 1.75,
}

# Session memory
LAST_GROUP_NAME = 'Inserty'
LAST_MANUFACTURER = None
LAST_PRESET_NAME = None
LAST_AUTO_SIZE = True
LAST_ADD_THREAD = True
LAST_LOCK_POSITION = True
LAST_CUT_HOLE = False
AUTO_SIZED_IN_DIALOG = False
PREVIEW_CG_GROUP = None


def _load_presets() -> list:
    try:
        with open(PRESET_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        presets = data.get('presets', data) if isinstance(data, dict) else data
        if isinstance(presets, list) and presets:
            return presets
    except Exception as exc:
        futil.log(f'Nie udało się wczytać presets.json: {exc}', force_console=True)

    return [
        {
            'Manufacturer': 'ruthex',
            'Thread': 'M3',
            'outer_dia': 4.6,
            'pilot_dia': 3.9,
            'hole_dia': 4.0,
            'length': 5.7,
            'length_plus': 1.0,
        }
    ]


def _scan_step_files() -> list:
    if not os.path.isdir(MODELS_DIR):
        return []
    found = []
    for name in sorted(os.listdir(MODELS_DIR)):
        lower = name.lower()
        if lower.endswith('.step') or lower.endswith('.stp'):
            found.append(name)
    return found


def _parse_thread_major_mm(thread_text: str) -> float:
    if not thread_text:
        return 3.0
    m = re.search(r'[mM]\s*([0-9]+(?:[.,][0-9]+)?)', str(thread_text))
    if not m:
        return 3.0
    try:
        return float(m.group(1).replace(',', '.'))
    except Exception:
        return 3.0


def _minor_diameter_mm(major_mm: float) -> float:
    key = round(major_mm, 2)
    if key in METRIC_MINOR_MM:
        return METRIC_MINOR_MM[key]
    return max(0.8, round(major_mm * 0.82, 2))


def _preset_manufacturer(preset: dict) -> str:
    return str(preset.get('Manufacturer', 'Generic')).strip() or 'Generic'


def _preset_display_name(preset: dict) -> str:
    mfg = _preset_manufacturer(preset)
    thr = str(preset.get('Thread', '')).strip()
    length = preset.get('length', preset.get('Length', ''))
    if thr and length != '':
        return f'{mfg} {thr} (L={length} mm)'
    if thr:
        return f'{mfg} {thr}'
    return mfg


def _unique_manufacturers(presets: list) -> list:
    result = []
    seen = set()
    for p in presets:
        m = _preset_manufacturer(p)
        if m not in seen:
            seen.add(m)
            result.append(m)
    return result


def _clear_dropdown(dropdown: adsk.core.DropDownCommandInput):
    items = dropdown.listItems
    try:
        items.clear()
        return
    except Exception:
        pass
    for i in range(items.count - 1, -1, -1):
        try:
            items.item(i).deleteMe()
        except Exception:
            pass


def _populate_presets(dropdown: adsk.core.DropDownCommandInput, manufacturer: str, preferred_name: str = None):
    global PRESET_BY_NAME
    PRESET_BY_NAME = {}
    _clear_dropdown(dropdown)

    filtered = [p for p in PRESETS if _preset_manufacturer(p).lower() == manufacturer.lower()]
    if not filtered:
        filtered = list(PRESETS)

    select_idx = 0
    names = []
    for idx, p in enumerate(filtered):
        name = _preset_display_name(p)
        if name in PRESET_BY_NAME:
            n = 2
            while f'{name} ({n})' in PRESET_BY_NAME:
                n += 1
            name = f'{name} ({n})'
        PRESET_BY_NAME[name] = p
        names.append(name)
        if preferred_name and name == preferred_name:
            select_idx = idx
        elif not preferred_name and str(p.get('Thread', '')).strip().lower() == 'm3':
            select_idx = idx

    for idx, name in enumerate(names):
        dropdown.listItems.add(name, idx == select_idx, '')


def _apply_preset_to_inputs(preset: dict, inputs: adsk.core.CommandInputs):
    if not preset:
        return
    outer_mm = float(preset.get('outer_dia', preset.get('Diameter_d1', 4.6)))
    length_mm = float(preset.get('length', preset.get('Length', 5.7)))
    hole_mm = float(preset.get('hole_dia', preset.get('Diameter_d3', 4.0)))
    length_plus_mm = float(preset.get('length_plus', preset.get('Length_plus', 1.0)))

    outer_in: adsk.core.ValueCommandInput = inputs.itemById('outer_dia')
    length_in: adsk.core.ValueCommandInput = inputs.itemById('length')
    hole_dia_in: adsk.core.ValueCommandInput = inputs.itemById('hole_dia')
    hole_depth_in: adsk.core.ValueCommandInput = inputs.itemById('hole_depth')

    if outer_in:
        outer_in.expression = f'{outer_mm:g} mm'
    if length_in:
        length_in.expression = f'{length_mm:g} mm'
    if hole_dia_in:
        hole_dia_in.expression = f'{hole_mm:g} mm'
    if hole_depth_in:
        hole_depth_in.expression = f'{(length_mm + length_plus_mm):g} mm'


def _find_best_preset_for_diameter(hole_dia_mm: float, manufacturer: str):
    """Pick closest preset in selected manufacturer by printed hole_dia or outer_dia."""
    candidates = [p for p in PRESETS if _preset_manufacturer(p).lower() == manufacturer.lower()]
    if not candidates:
        candidates = list(PRESETS)

    best_preset = None
    best_score = 1e9
    for p in candidates:
        hole_d = float(p.get('hole_dia', p.get('Diameter_d3', 4.0)))
        outer_d = float(p.get('outer_dia', p.get('Diameter_d1', 4.6)))
        d_hole = abs(hole_d - hole_dia_mm)
        d_outer = abs(outer_d - hole_dia_mm) + 0.08
        score = min(d_hole, d_outer)
        thread_l = str(p.get('Thread', '')).lower()
        if 'short' in thread_l or 'kurz' in thread_l:
            score += 0.03
        if '2.5' in thread_l:
            score += 0.015
        if score < best_score:
            best_score = score
            best_preset = p

    if best_preset is not None and best_score <= 1.25:
        return best_preset
    return None


def _extract_circular_geometry(edge: adsk.fusion.BRepEdge):
    """Return (center: Point3D, normal: Vector3D, radius_cm: float) or None."""
    if not edge:
        return None
    geom = edge.geometry
    circ = adsk.core.Circle3D.cast(geom) or adsk.core.Arc3D.cast(geom)
    if not circ:
        return None
    center = circ.center.copy()
    normal = circ.normal.copy()
    if normal.length < 1e-9:
        return None
    normal.normalize()
    return center, normal, float(circ.radius)


def _determine_inward_direction(
    edge: adsk.fusion.BRepEdge,
    center: adsk.core.Point3D,
    normal: adsk.core.Vector3D,
    radius_cm: float
) -> adsk.core.Vector3D:
    """Determine unit vector along hole axis pointing INTO the hole/body."""
    z_axis = normal.copy()
    z_axis.normalize()

    # 1. Primary: look for an adjacent cylindrical or conical hole wall face.
    try:
        for face in edge.faces:
            fgeom = face.geometry
            if adsk.core.Cylinder.cast(fgeom) or adsk.core.Cone.cast(fgeom):
                bbox = face.boundingBox
                mid = adsk.core.Point3D.create(
                    0.5 * (bbox.minPoint.x + bbox.maxPoint.x),
                    0.5 * (bbox.minPoint.y + bbox.maxPoint.y),
                    0.5 * (bbox.minPoint.z + bbox.maxPoint.z),
                )
                vec = center.vectorTo(mid)
                dot = vec.dotProduct(z_axis)
                if abs(dot) > 1e-5:
                    if dot < 0:
                        z_axis.scaleBy(-1.0)
                    return z_axis
                pof = face.pointOnFace
                if pof:
                    dot2 = center.vectorTo(pof).dotProduct(z_axis)
                    if abs(dot2) > 1e-5:
                        if dot2 < 0:
                            z_axis.scaleBy(-1.0)
                        return z_axis
    except Exception:
        pass

    # 2. Secondary: radial rim pointContainment test against the solid body.
    try:
        body = edge.body
        if body:
            ref = adsk.core.Vector3D.create(1, 0, 0) if abs(z_axis.x) < 0.9 else adsk.core.Vector3D.create(0, 1, 0)
            radial = ref.crossProduct(z_axis)
            radial.normalize()
            r_probe = radius_cm + 0.05
            dz = 0.03

            p_plus = adsk.core.Point3D.create(
                center.x + radial.x * r_probe + z_axis.x * dz,
                center.y + radial.y * r_probe + z_axis.y * dz,
                center.z + radial.z * r_probe + z_axis.z * dz,
            )
            p_minus = adsk.core.Point3D.create(
                center.x + radial.x * r_probe - z_axis.x * dz,
                center.y + radial.y * r_probe - z_axis.y * dz,
                center.z + radial.z * r_probe - z_axis.z * dz,
            )
            inside_plus = body.pointContainment(p_plus) == adsk.fusion.PointContainment.PointInsidePointContainment
            inside_minus = body.pointContainment(p_minus) == adsk.fusion.PointContainment.PointInsidePointContainment
            if inside_minus and not inside_plus:
                z_axis.scaleBy(-1.0)
    except Exception:
        pass

    return z_axis


def _build_local_transform(
    world_origin: adsk.core.Point3D,
    world_z_axis: adsk.core.Vector3D,
    parent_inv: adsk.core.Matrix3D = None,
) -> adsk.core.Matrix3D:
    """Build an orthonormal Matrix3D aligned to world_z_axis, expressed in parent component space."""
    z = world_z_axis.copy()
    z.normalize()
    ref = adsk.core.Vector3D.create(1, 0, 0) if abs(z.x) < 0.9 else adsk.core.Vector3D.create(0, 1, 0)
    x = ref.crossProduct(z)
    x.normalize()
    y = z.crossProduct(x)
    y.normalize()

    origin = world_origin.copy()
    if parent_inv is not None:
        origin.transformBy(parent_inv)
        x.transformBy(parent_inv)
        y.transformBy(parent_inv)
        z.transformBy(parent_inv)
        x.normalize()
        y.normalize()
        z.normalize()

    mat = adsk.core.Matrix3D.create()
    mat.setWithCoordinateSystem(origin, x, y, z)
    return mat


def _collect_selected_holes(holes_input: adsk.core.SelectionCommandInput):
    """Return list of dicts describing unique selected circular edges."""
    holes = []
    seen_keys = set()
    for i in range(holes_input.selectionCount):
        try:
            sel = holes_input.selection(i)
            edge = adsk.fusion.BRepEdge.cast(sel.entity)
        except Exception:
            continue
        if not edge:
            continue
        extracted = _extract_circular_geometry(edge)
        if not extracted:
            continue
        center, normal, radius_cm = extracted
        key = (round(center.x, 4), round(center.y, 4), round(center.z, 4), round(radius_cm, 4))
        if key in seen_keys:
            continue
        seen_keys.add(key)

        z_inward = _determine_inward_direction(edge, center, normal, radius_cm)
        holes.append({
            'edge': edge,
            'center': center,
            'z_inward': z_inward,
            'radius_cm': radius_cm,
            'occurrence': edge.assemblyContext,
        })
    return holes


def _get_or_create_container_occurrence(root_comp: adsk.fusion.Component, group_name: str) -> adsk.fusion.Occurrence:
    """Find or create the top-level container component (e.g. 'Inserty') to keep the browser tree clean."""
    clean_name = (group_name or 'Inserty').strip() or 'Inserty'
    for occ in root_comp.occurrences:
        try:
            if occ.component and occ.component.name == clean_name:
                return occ
        except Exception:
            continue

    container_occ = root_comp.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    container_occ.component.name = clean_name
    return container_occ


def _get_or_create_brass_appearance(design: adsk.fusion.Design):
    """Find or copy a Brass appearance into the active design."""
    try:
        for existing in design.appearances:
            if 'brass' in existing.name.lower() or 'mosiądz' in existing.name.lower():
                return existing
    except Exception:
        pass

    preferred_names = (
        'Brass - Polished',
        'Brass - Satin',
        'Brass - Soft',
        'Brass - Matte',
        'Brass',
    )
    try:
        for lib in app.materialLibraries:
            apps = lib.appearances
            if not apps:
                continue
            for pref in preferred_names:
                found = apps.itemByName(pref)
                if found:
                    return design.appearances.addByCopy(found, found.name)
            for item in apps:
                if 'brass' in item.name.lower():
                    return design.appearances.addByCopy(item, item.name)
    except Exception:
        pass
    return None


def _get_brass_material():
    try:
        for lib in app.materialLibraries:
            mats = lib.materials
            if not mats:
                continue
            for pref in ('Brass', 'Brass, Soft Yellow', 'Brass - Polished'):
                m = mats.itemByName(pref)
                if m:
                    return m
            for item in mats:
                if 'brass' in item.name.lower():
                    return item
    except Exception:
        pass
    return None


def _apply_cosmetic_thread(comp: adsk.fusion.Component, body: adsk.fusion.BRepBody, inner_radius_cm: float, major_mm: float):
    """Apply an internal ISO Metric cosmetic thread to the insert's inner bore."""
    try:
        inner_face = None
        best_err = 1e9
        for face in body.faces:
            cyl = adsk.core.Cylinder.cast(face.geometry)
            if not cyl:
                continue
            err = abs(cyl.radius - inner_radius_cm)
            if err < 0.015 and err < best_err:
                best_err = err
                inner_face = face

        if not inner_face:
            return

        thread_feats = comp.features.threadFeatures
        query = thread_feats.threadDataQuery
        thread_type = None
        try:
            thread_type = query.defaultMetricThreadType
        except Exception:
            pass
        if not thread_type:
            for t in query.allThreadTypes:
                if 'iso metric' in t.lower():
                    thread_type = t
                    break
        if not thread_type:
            return

        size_match = None
        for s in query.allSizes(thread_type):
            try:
                if abs(float(s) - major_mm) < 0.05:
                    size_match = s
                    break
            except Exception:
                continue
        if not size_match:
            return

        designations = query.allDesignations(thread_type, size_match)
        if not designations:
            return

        coarse_pitch = METRIC_COARSE_PITCH_MM.get(round(major_mm, 2))
        designation = designations[0]
        if coarse_pitch is not None:
            target_suffix = f'x{coarse_pitch:g}'
            for d in designations:
                if target_suffix in d.lower():
                    designation = d
                    break

        classes = query.allClasses(True, thread_type, designation)
        if not classes:
            return
        thread_class = '6H' if '6H' in classes else classes[0]

        thread_info = thread_feats.createThreadInfo(True, thread_type, designation, thread_class)
        thread_input = thread_feats.createInput(inner_face, thread_info)
        thread_input.isFullLength = True
        thread_input.isModeled = False
        thread_feats.add(thread_input)
    except Exception as exc:
        futil.log(f'Pominięto gwint kosmetyczny: {exc}')


def _build_procedural_insert_body(
    comp: adsk.fusion.Component,
    design: adsk.fusion.Design,
    outer_dia_cm: float,
    pilot_dia_cm: float,
    length_cm: float,
    major_mm: float,
    add_thread: bool,
):
    """Build a realistic 3D revolved brass heat-set insert inside `comp` (top at Z=0, extends to +Z)."""
    inner_dia_cm = _minor_diameter_mm(major_mm) / 10.0

    length_cm = max(length_cm, 0.15)
    outer_dia_cm = max(outer_dia_cm, inner_dia_cm + 0.08)

    r_in = inner_dia_cm / 2.0
    r_out = outer_dia_cm / 2.0
    wall = r_out - r_in

    r_pil = pilot_dia_cm / 2.0
    r_pil = max(r_in + wall * 0.52, min(r_pil, r_out - min(0.015, wall * 0.15)))
    r_grv = max(r_in + wall * 0.42, min(r_pil, r_out - min(0.032, wall * 0.35)))

    ch_in = min(0.025, wall * 0.28, length_cm * 0.08)
    ch_out = min(0.018, (r_out - r_grv) * 0.65, length_cm * 0.06)
    ch_bot = min(0.020, (r_pil - r_in) * 0.35, length_cm * 0.08)
    ch_bot_in = min(0.015, (r_pil - r_in) * 0.25, length_cm * 0.06)

    if (r_in + ch_in) >= (r_out - ch_out - 0.005):
        ch_in = wall * 0.2
        ch_out = wall * 0.15

    z1 = length_cm * 0.35
    z2 = length_cm * 0.51
    z3 = length_cm * 0.78
    bevel = min(0.022, (z2 - z1) * 0.28)
    bevel_p = min(0.022, (length_cm - ch_bot - z3) * 0.35)

    if z1 <= ch_out + 0.005:
        z1 = ch_out + length_cm * 0.25
    if z2 <= z1 + 2.0 * bevel + 0.005:
        bevel = max(0.004, (z2 - z1) * 0.2)
    if z3 <= z2 + 0.01:
        z3 = min(length_cm - ch_bot - 0.015, z2 + length_cm * 0.2)
    if (length_cm - ch_bot) <= (z3 + bevel_p + 0.005):
        bevel_p = max(0.003, (length_cm - ch_bot - z3) * 0.25)

    pts_rz = [
        (r_in + ch_in, 0.0),
        (r_out - ch_out, 0.0),
        (r_out, ch_out),
        (r_out, z1),
        (r_grv, z1 + bevel),
        (r_grv, z2 - bevel),
        (r_out, z2),
        (r_out, z3),
        (r_pil, z3 + bevel_p),
        (r_pil, length_cm - ch_bot),
        (r_pil - ch_bot, length_cm),
        (r_in + ch_bot_in, length_cm),
        (r_in, length_cm - ch_bot_in),
        (r_in, ch_in),
    ]

    sketch = comp.sketches.add(comp.xZConstructionPlane)
    sketch.name = 'InsertProfile'
    lines = sketch.sketchCurves.sketchLines

    sketch_pts = [
        sketch.modelToSketchSpace(adsk.core.Point3D.create(r, 0.0, z))
        for (r, z) in pts_rz
    ]
    for idx in range(len(sketch_pts)):
        p1 = sketch_pts[idx]
        p2 = sketch_pts[(idx + 1) % len(sketch_pts)]
        lines.addByTwoPoints(p1, p2)

    if sketch.profiles.count < 1:
        raise RuntimeError('Nie udało się utworzyć zamkniętego profilu wkładki.')

    profile = sketch.profiles.item(0)
    revolve_feats = comp.features.revolveFeatures
    rev_input = revolve_feats.createInput(
        profile,
        comp.zConstructionAxis,
        adsk.fusion.FeatureOperations.NewBodyFeatureOperation,
    )
    rev_input.setAngleExtent(False, adsk.core.ValueInput.createByReal(2.0 * math.pi))
    rev_feat = revolve_feats.add(rev_input)
    sketch.isVisible = False

    body = rev_feat.bodies.item(0) if rev_feat and rev_feat.bodies.count > 0 else comp.bRepBodies.item(0)
    body.name = 'BrassInsert'

    brass_mat = _get_brass_material()
    if brass_mat:
        try:
            comp.material = brass_mat
        except Exception:
            pass
    brass_app = _get_or_create_brass_appearance(design)
    if brass_app:
        try:
            body.appearance = brass_app
        except Exception:
            pass

    if add_thread:
        _apply_cosmetic_thread(comp, body, r_in, major_mm)

    return body


def _find_existing_component(design: adsk.fusion.Design, comp_name: str):
    for comp in design.allComponents:
        try:
            if comp.name == comp_name and comp.bRepBodies.count > 0:
                return comp
        except Exception:
            continue
    return None


def _sanitize_name(text: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9._-]+', '_', str(text).strip())
    return cleaned.strip('_') or 'Insert'


def _cut_hole_for_edge(
    edge: adsk.fusion.BRepEdge,
    hole_dia_cm: float,
    hole_depth_cm: float,
    chamfer_cm: float,
    target_occ=None,
):
    """Optionally enlarge/cut the pocket hole and chamfer on the target solid body.
    Returns an updated BRepEdge (in root context) if the hole edge was recreated, else original edge.
    """
    try:
        native_edge = edge.nativeObject or edge
        native_body = native_edge.body
        if not native_body or not native_body.isSolid:
            return edge
        native_comp = native_body.parentComponent

        extracted = _extract_circular_geometry(native_edge)
        if not extracted:
            return edge
        local_center, local_normal, local_radius = extracted

        planar_face = None
        for face in native_edge.faces:
            if adsk.core.Plane.cast(face.geometry):
                planar_face = face
                break
        if not planar_face:
            return edge

        sketch = native_comp.sketches.addWithoutEdges(planar_face)
        sketch.name = 'InsertPocketSketch'
        sk_center = sketch.modelToSketchSpace(local_center)
        circle = sketch.sketchCurves.sketchCircles.addByCenterRadius(sk_center, hole_dia_cm / 2.0)
        sketch.isVisible = False

        profile = None
        for prof in sketch.profiles:
            for loop in prof.profileLoops:
                for curve in loop.profileCurves:
                    if curve.sketchEntity == circle:
                        profile = prof
                        break
                if profile:
                    break
            if profile:
                break
        if not profile:
            sketch.deleteMe()
            return edge

        extrudes = native_comp.features.extrudeFeatures
        vol_before = native_body.volume
        cut_feature = None
        for direction in (
            adsk.fusion.ExtentDirections.PositiveExtentDirection,
            adsk.fusion.ExtentDirections.NegativeExtentDirection,
        ):
            feat = None
            try:
                ext_in = extrudes.createInput(profile, adsk.fusion.FeatureOperations.CutFeatureOperation)
                ext_def = adsk.fusion.DistanceExtentDefinition.create(
                    adsk.core.ValueInput.createByReal(abs(hole_depth_cm))
                )
                ext_in.setOneSideExtent(ext_def, direction)
                ext_in.participantBodies = [native_body]
                feat = extrudes.add(ext_in)
                if not feat or feat.healthState == adsk.fusion.FeatureHealthStates.ErrorFeatureHealthState:
                    if feat:
                        feat.deleteMe()
                    continue
                if vol_before - native_body.volume > max(1e-9, abs(vol_before) * 1e-12):
                    cut_feature = feat
                    break
                feat.deleteMe()
            except Exception:
                if feat:
                    try:
                        feat.deleteMe()
                    except Exception:
                        pass

        if not cut_feature:
            try:
                sketch.deleteMe()
            except Exception:
                pass
            return edge

        opening = circle.worldGeometry
        tol = 1e-4
        target_edge = None
        for e in native_body.edges:
            g = adsk.core.Circle3D.cast(e.geometry) or adsk.core.Arc3D.cast(e.geometry)
            if not g:
                continue
            if abs(g.radius - opening.radius) <= tol and g.center.distanceTo(opening.center) <= tol:
                target_edge = e
                break

        if chamfer_cm > 1e-4 and target_edge:
            try:
                ch_feats = native_comp.features.chamferFeatures
                coll = adsk.core.ObjectCollection.create()
                coll.add(target_edge)
                ch_in = ch_feats.createInput(coll, False)
                ch_in.setToEqualDistance(adsk.core.ValueInput.createByReal(chamfer_cm))
                ch_feats.add(ch_in)
                # After chamfer, re-locate the inner circular edge at depth = chamfer or outer edge at z = 0
                best_e = None
                best_d = 1e9
                for e in native_body.edges:
                    g = adsk.core.Circle3D.cast(e.geometry) or adsk.core.Arc3D.cast(e.geometry)
                    if not g:
                        continue
                    d = g.center.distanceTo(opening.center)
                    if d < best_d and abs(g.radius - (opening.radius + chamfer_cm)) < 0.02:
                        best_d = d
                        best_e = e
                if best_e:
                    target_edge = best_e
            except Exception:
                pass

        if target_edge and target_edge.isValid:
            if target_occ is not None:
                try:
                    return target_edge.createForAssemblyContext(target_occ)
                except Exception:
                    return target_edge
            return target_edge
    except Exception as exc:
        futil.log(f'Pominięto wycinanie otworu: {exc}', force_console=True)
    return edge


def _set_occurrence_grounding(occ: adsk.fusion.Occurrence, grounded: bool):
    """Safely enable or disable both Ground-to-Parent (Fusion 2025/2026) and legacy Ground."""
    if not occ:
        return
    try:
        if hasattr(occ, 'isGroundToParent'):
            if occ.isGroundToParent != grounded:
                occ.isGroundToParent = grounded
    except Exception:
        pass
    try:
        if occ.isGrounded != grounded:
            occ.isGrounded = grounded
    except Exception:
        pass


def _get_occ_proxy_in_root(
    container_occ: adsk.fusion.Occurrence,
    insert_occ: adsk.fusion.Occurrence,
):
    """Return the root-assembly proxy Occurrence for `insert_occ` inside `container_occ`."""
    try:
        proxy = insert_occ.createForAssemblyContext(container_occ)
        if proxy:
            return proxy
    except Exception:
        pass
    try:
        for child in container_occ.childOccurrences:
            if child.nativeObject == insert_occ or child.name == insert_occ.name:
                return child
    except Exception:
        pass
    return None


def _find_insert_top_proxy_entities(occ_proxy: adsk.fusion.Occurrence):
    """Find (top_planar_face_proxy, top_circular_edge_proxy) directly on `occ_proxy.bRepBodies`
    so both entities are guaranteed root-assembly proxies for THIS exact insert instance.
    """
    if not occ_proxy or occ_proxy.bRepBodies.count < 1:
        return None, None

    body_proxy = occ_proxy.bRepBodies.item(0)

    # 1. Preferred: top planar face (native Z ~= 0, normal along native Z) + largest circular edge on it
    best_face = None
    best_face_z = 1e9
    for face_proxy in body_proxy.faces:
        native_face = face_proxy.nativeObject or face_proxy
        plane = adsk.core.Plane.cast(native_face.geometry)
        if not plane:
            continue
        if abs(plane.normal.z) < 0.95:
            continue
        z_dist = abs(plane.origin.z)
        if z_dist < best_face_z:
            best_face_z = z_dist
            best_face = face_proxy

    if best_face is not None and best_face_z < 0.05:
        best_edge = None
        best_radius = -1.0
        for edge_proxy in best_face.edges:
            circ = adsk.core.Circle3D.cast(edge_proxy.geometry)
            if circ and circ.radius > best_radius:
                best_radius = circ.radius
                best_edge = edge_proxy
        if best_edge is not None:
            return best_face, best_edge

    # 2. Fallback (e.g. custom STEP model): circular edge closest to native Z=0
    best_edge = None
    best_z = 1e9
    for edge_proxy in body_proxy.edges:
        native_edge = edge_proxy.nativeObject or edge_proxy
        circ = adsk.core.Circle3D.cast(native_edge.geometry)
        if not circ:
            continue
        z_dist = abs(circ.center.z)
        if z_dist < best_z:
            best_z = z_dist
            best_edge = edge_proxy
    return None, best_edge


def _find_hole_planar_face(hole_edge: adsk.fusion.BRepEdge):
    """Return the planar face adjacent to the selected circular hole edge, if any."""
    if not hole_edge:
        return None
    try:
        for face in hole_edge.faces:
            if adsk.core.Plane.cast(face.geometry):
                return face
    except Exception:
        pass
    return None


def _create_rigid_joint_for_insert(
    root_comp: adsk.fusion.Component,
    container_occ: adsk.fusion.Occurrence,
    insert_occ: adsk.fusion.Occurrence,
    hole_edge: adsk.fusion.BRepEdge,
    target_occ,
    desired_world_origin: adsk.core.Point3D,
    desired_z_dir: adsk.core.Vector3D,
    offset_cm: float,
    joint_name: str,
) -> bool:
    """Create a real parametric Rigid Joint using the center point on 2 planes:
      - Plane 1: top planar face + outer circular edge of THIS insert proxy (`CenterKeyPoint`)
      - Plane 2: planar face around the hole + selected circular hole edge (`CenterKeyPoint`)
    Both container and insert occurrences have Ground-to-Parent disabled beforehand so
    multiple inserts inside `Inserty` never conflict.
    """
    try:
        _set_occurrence_grounding(insert_occ, False)
        occ_proxy = _get_occ_proxy_in_root(container_occ, insert_occ)
        if not occ_proxy:
            raise RuntimeError('Nie udało się pobrać proxy wystąpienia wkładki.')

        face_proxy, edge_proxy = _find_insert_top_proxy_entities(occ_proxy)

        geom1 = None
        if face_proxy is not None and edge_proxy is not None:
            geom1 = adsk.fusion.JointGeometry.createByPlanarFace(
                face_proxy,
                edge_proxy,
                adsk.fusion.JointKeyPointTypes.CenterKeyPoint,
            )
        elif edge_proxy is not None:
            geom1 = adsk.fusion.JointGeometry.createByCurve(
                edge_proxy,
                adsk.fusion.JointKeyPointTypes.CenterKeyPoint,
            )

        geom2 = None
        if hole_edge is not None and hole_edge.isValid:
            hole_planar_face = _find_hole_planar_face(hole_edge)
            if hole_planar_face is not None:
                geom2 = adsk.fusion.JointGeometry.createByPlanarFace(
                    hole_planar_face,
                    hole_edge,
                    adsk.fusion.JointKeyPointTypes.CenterKeyPoint,
                )
            else:
                geom2 = adsk.fusion.JointGeometry.createByCurve(
                    hole_edge,
                    adsk.fusion.JointKeyPointTypes.CenterKeyPoint,
                )

        if geom1 is not None and geom2 is not None:
            joints = root_comp.joints
            joint_input = joints.createInput(geom1, geom2)
            joint_input.setAsRigidJointMotion()

            # Empirically verified in Fusion 360 for two createByPlanarFace geometries:
            #   isFlipped = False -> primaryAxisVectors are PARALLEL (same direction, dot > 0)
            #                        => top face of insert flush with top face of part (insert INTO hole!)
            #   isFlipped = True  -> primaryAxisVectors are OPPOSED (facing each other, dot < 0)
            #                        => insert sticks OUT above the face (flipped 180 deg)
            # Since Pass 1 already oriented the insert as desired (including user's Flip toggle),
            # match that orientation directly:
            try:
                v1 = geom1.primaryAxisVector
                v2 = geom2.primaryAxisVector
                if v1 and v2 and v1.dotProduct(v2) < 0:
                    joint_input.isFlipped = True
                else:
                    joint_input.isFlipped = False
            except Exception:
                joint_input.isFlipped = False

            if abs(offset_cm) > 1e-6:
                # Positive UI "Zagłębienie (Offset)" sinks the insert deeper along desired_z_dir.
                signed_offset = offset_cm
                try:
                    v2 = geom2.primaryAxisVector
                    if v2 and v2.dotProduct(desired_z_dir) < 0:
                        signed_offset = -offset_cm
                except Exception:
                    pass
                joint_input.offset = adsk.core.ValueInput.createByReal(signed_offset)

            joint = joints.add(joint_input)
            if joint:
                try:
                    joint.name = joint_name
                except Exception:
                    pass
                return True
    except Exception as exc:
        futil.log(f'Nie udało się utworzyć 2-płaszczyznowego Rigid Joint ({joint_name}), fallback: {exc}', force_console=True)

    # Fallback: AsBuiltJoint (sub-component) or Ground (root)
    try:
        if target_occ is not None:
            _set_occurrence_grounding(insert_occ, False)
            occ_proxy = _get_occ_proxy_in_root(container_occ, insert_occ)
            if occ_proxy:
                ab_joints = root_comp.asBuiltJoints
                ab_in = ab_joints.createInput(occ_proxy, target_occ, None)
                ab_in.setAsRigidJointMotion()
                ab_joint = ab_joints.add(ab_in)
                if ab_joint:
                    try:
                        ab_joint.name = joint_name
                    except Exception:
                        pass
                    return True
            return False

        _set_occurrence_grounding(container_occ, True)
        _set_occurrence_grounding(insert_occ, True)
        return True
    except Exception as exc:
        futil.log(f'Nie udało się zablokować wkładki ({joint_name}): {exc}', force_console=True)
        return False


def _place_inserts(args: adsk.core.CommandEventArgs) -> bool:
    design = adsk.fusion.Design.cast(app.activeProduct)
    if not design:
        ui.messageBox('Brak aktywnego projektu Design w Fusion 360.')
        return False

    inputs = args.command.commandInputs
    holes_input: adsk.core.SelectionCommandInput = inputs.itemById('holes')
    group_name_input: adsk.core.StringValueCommandInput = inputs.itemById('group_name')
    source_input: adsk.core.DropDownCommandInput = inputs.itemById('model_source')
    step_input: adsk.core.DropDownCommandInput = inputs.itemById('step_file')
    mfg_input: adsk.core.DropDownCommandInput = inputs.itemById('manufacturer')
    preset_input: adsk.core.DropDownCommandInput = inputs.itemById('preset')
    outer_input: adsk.core.ValueCommandInput = inputs.itemById('outer_dia')
    length_input: adsk.core.ValueCommandInput = inputs.itemById('length')
    offset_input: adsk.core.ValueCommandInput = inputs.itemById('offset')
    flip_input: adsk.core.BoolValueCommandInput = inputs.itemById('flip')
    thread_input: adsk.core.BoolValueCommandInput = inputs.itemById('add_thread')
    lock_input: adsk.core.BoolValueCommandInput = inputs.itemById('lock_position')
    cut_input: adsk.core.BoolValueCommandInput = inputs.itemById('cut_hole')
    hole_dia_input: adsk.core.ValueCommandInput = inputs.itemById('hole_dia')
    hole_depth_input: adsk.core.ValueCommandInput = inputs.itemById('hole_depth')
    cut_chamfer_input: adsk.core.ValueCommandInput = inputs.itemById('cut_chamfer')

    holes = _collect_selected_holes(holes_input)
    if not holes:
        return False

    group_name = (group_name_input.value if group_name_input else 'Inserty').strip() or 'Inserty'

    use_step = bool(source_input and source_input.selectedItem and source_input.selectedItem.index == 1)
    step_path = None
    if use_step:
        if not step_input or not step_input.selectedItem or not STEP_FILES:
            ui.messageBox(
                f'Brak plików .step/.stp w folderze:\n{MODELS_DIR}\n\n'
                'Wrzuć tam plik STEP lub wybierz „Generator 3D (Mosiądz)”.'
            )
            return False
        step_path = os.path.join(MODELS_DIR, step_input.selectedItem.name)
        if not os.path.isfile(step_path):
            return False

    preset = PRESET_BY_NAME.get(preset_input.selectedItem.name) if (preset_input and preset_input.selectedItem) else None
    mfg = mfg_input.selectedItem.name if (mfg_input and mfg_input.selectedItem) else 'Insert'
    thread_label = str(preset.get('Thread', 'M3')) if preset else 'M3'
    major_mm = _parse_thread_major_mm(thread_label)

    outer_cm = abs(outer_input.value)
    length_cm = abs(length_input.value)
    offset_cm = offset_input.value
    flip = bool(flip_input.value)
    add_thread = bool(thread_input.value)
    lock_pos = bool(lock_input.value)
    cut_hole = bool(cut_input.value)
    hole_dia_cm = abs(hole_dia_input.value) if hole_dia_input else outer_cm
    hole_depth_cm = abs(hole_depth_input.value) if hole_depth_input else (length_cm + 0.1)
    chamfer_cm = max(0.0, cut_chamfer_input.value) if cut_chamfer_input else 0.0

    pilot_mm = float(preset.get('pilot_dia', preset.get('Diameter_d2', (outer_cm * 10.0) * 0.86))) if preset else (outer_cm * 10.0 * 0.86)
    pilot_cm = pilot_mm / 10.0

    # Save session defaults
    global LAST_GROUP_NAME, LAST_MANUFACTURER, LAST_PRESET_NAME, LAST_ADD_THREAD, LAST_LOCK_POSITION, LAST_CUT_HOLE
    LAST_GROUP_NAME = group_name
    LAST_MANUFACTURER = mfg
    LAST_PRESET_NAME = preset_input.selectedItem.name if (preset_input and preset_input.selectedItem) else None
    LAST_ADD_THREAD = add_thread
    LAST_LOCK_POSITION = lock_pos
    LAST_CUT_HOLE = cut_hole

    # Optional: cut/enlarge pockets first (and keep updated hole edge references for Joints)
    if cut_hole:
        for h in holes:
            h['edge'] = _cut_hole_for_edge(
                h['edge'], hole_dia_cm, hole_depth_cm, chamfer_cm, h['occurrence']
            )

    root_comp = design.rootComponent

    # Create or reuse container component (e.g. 'Inserty') so root browser tree stays clean
    container_occ = _get_or_create_container_occurrence(root_comp, group_name)
    container_comp = container_occ.component

    # Keep container ungrounded so child inserts can be freely jointed to any part
    _set_occurrence_grounding(container_occ, False)

    parent_inv = None
    try:
        t = container_occ.transform2.copy()
        if t.invert():
            parent_inv = t
    except Exception:
        parent_inv = None

    if use_step:
        comp_name = _sanitize_name(f'InsertSTEP_{os.path.splitext(os.path.basename(step_path))[0]}')
    else:
        comp_name = _sanitize_name(
            f'Insert_{mfg}_{thread_label}_{outer_cm * 10.0:.1f}x{length_cm * 10.0:.1f}'
        )

    insert_comp = _find_existing_component(design, comp_name)

    # Pass 1: place ALL inserts first while container_occ stays stationary,
    # and explicitly clear Fusion's auto Ground-to-Parent on every occurrence.
    placed_inserts = []
    for idx, h in enumerate(holes, start=1):
        z_dir = h['z_inward'].copy()
        if flip:
            z_dir.scaleBy(-1.0)
        c = h['center']
        world_origin = adsk.core.Point3D.create(
            c.x + z_dir.x * offset_cm,
            c.y + z_dir.y * offset_cm,
            c.z + z_dir.z * offset_cm,
        )
        local_transform = _build_local_transform(world_origin, z_dir, parent_inv)

        if insert_comp is None:
            occ = container_comp.occurrences.addNewComponent(local_transform)
            insert_comp = occ.component
            insert_comp.name = comp_name
            if use_step:
                import_mgr = app.importManager
                step_opts = import_mgr.createSTEPImportOptions(step_path)
                import_mgr.importToTarget(step_opts, insert_comp)
            else:
                _build_procedural_insert_body(
                    insert_comp,
                    design,
                    outer_cm,
                    pilot_cm,
                    length_cm,
                    major_mm,
                    add_thread,
                )
        else:
            occ = container_comp.occurrences.addExistingComponent(insert_comp, local_transform)

        # Critical in Fusion 2025/2026: disable automatic Ground-to-Parent on the 1st child
        # inside `Inserty` so individual inserts never weld to the container and conflict.
        _set_occurrence_grounding(occ, False)
        placed_inserts.append((idx, occ, h, world_origin, z_dir))

    # Pass 2: create real Rigid Joints using center point on 2 planes (insert top plane + hole plane)
    if lock_pos:
        for idx, occ, h, world_origin, z_dir in placed_inserts:
            joint_name = f'{comp_name}_Joint_{idx}'
            _create_rigid_joint_for_insert(
                root_comp,
                container_occ,
                occ,
                h['edge'],
                h['occurrence'],
                world_origin,
                z_dir,
                offset_cm,
                joint_name,
            )

    return True


def _clear_preview_graphics():
    global PREVIEW_CG_GROUP
    if PREVIEW_CG_GROUP is not None:
        try:
            if PREVIEW_CG_GROUP.isValid:
                PREVIEW_CG_GROUP.deleteMe()
        except Exception:
            pass
        PREVIEW_CG_GROUP = None
        try:
            if app.activeViewport:
                app.activeViewport.refresh()
        except Exception:
            pass


def _build_preview_temp_body(
    outer_cm: float,
    pilot_cm: float,
    length_cm: float,
    major_mm: float,
):
    """Build a lightweight in-memory TemporaryBRep solid of the brass insert (Z=0 top -> Z=L bottom)."""
    tb = adsk.fusion.TemporaryBRepManager.get()
    inner_cm = _minor_diameter_mm(major_mm) / 10.0

    length_cm = max(length_cm, 0.15)
    outer_cm = max(outer_cm, inner_cm + 0.08)

    r_in = inner_cm / 2.0
    r_out = outer_cm / 2.0
    wall = r_out - r_in
    r_pil = max(r_in + wall * 0.52, min(pilot_cm / 2.0, r_out - min(0.015, wall * 0.15)))
    r_grv = max(r_in + wall * 0.42, min(r_pil, r_out - min(0.032, wall * 0.35)))

    z1 = length_cm * 0.36
    z2 = length_cm * 0.50
    z3 = length_cm * 0.78

    # Build stepped outer brass body (upper knurl + groove + lower knurl + tapered pilot nose)
    body = tb.createCylinderOrCone(
        adsk.core.Point3D.create(0.0, 0.0, 0.0), r_out,
        adsk.core.Point3D.create(0.0, 0.0, z1), r_out,
    )
    parts = [
        tb.createCylinderOrCone(
            adsk.core.Point3D.create(0.0, 0.0, max(0.0, z1 - 0.01)), r_grv,
            adsk.core.Point3D.create(0.0, 0.0, min(length_cm, z2 + 0.01)), r_grv,
        ),
        tb.createCylinderOrCone(
            adsk.core.Point3D.create(0.0, 0.0, z2), r_out,
            adsk.core.Point3D.create(0.0, 0.0, z3), r_out,
        ),
        tb.createCylinderOrCone(
            adsk.core.Point3D.create(0.0, 0.0, max(0.0, z3 - 0.01)), r_pil,
            adsk.core.Point3D.create(0.0, 0.0, length_cm), max(r_in + 0.01, r_pil * 0.94),
        ),
    ]
    for p in parts:
        if p:
            tb.booleanOperation(body, p, adsk.fusion.BooleanTypes.UnionBooleanType)

    bore = tb.createCylinderOrCone(
        adsk.core.Point3D.create(0.0, 0.0, -0.02), r_in,
        adsk.core.Point3D.create(0.0, 0.0, length_cm + 0.02), r_in,
    )
    if bore:
        tb.booleanOperation(body, bore, adsk.fusion.BooleanTypes.DifferenceBooleanType)
    return body


def _update_preview_graphics(inputs: adsk.core.CommandInputs):
    """Render live non-blocking translucent 3D brass insert previews at every selected hole
    (like Insert Fastener) using CustomGraphics, without touching the timeline or selection focus.
    """
    global PREVIEW_CG_GROUP
    _clear_preview_graphics()

    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        if not design:
            return

        holes_in: adsk.core.SelectionCommandInput = inputs.itemById('holes')
        if not holes_in or holes_in.selectionCount < 1:
            return

        holes = _collect_selected_holes(holes_in)
        if not holes:
            return

        outer_in: adsk.core.ValueCommandInput = inputs.itemById('outer_dia')
        length_in: adsk.core.ValueCommandInput = inputs.itemById('length')
        offset_in: adsk.core.ValueCommandInput = inputs.itemById('offset')
        flip_in: adsk.core.BoolValueCommandInput = inputs.itemById('flip')
        preset_in: adsk.core.DropDownCommandInput = inputs.itemById('preset')

        outer_cm = abs(outer_in.value) if outer_in and outer_in.value > 0 else 0.46
        length_cm = abs(length_in.value) if length_in and length_in.value > 0 else 0.57
        offset_cm = offset_in.value if offset_in else 0.0
        flip = bool(flip_in.value) if flip_in else False

        preset = PRESET_BY_NAME.get(preset_in.selectedItem.name) if (preset_in and preset_in.selectedItem) else None
        thread_label = str(preset.get('Thread', 'M3')) if preset else 'M3'
        major_mm = _parse_thread_major_mm(thread_label)
        pilot_mm = float(preset.get('pilot_dia', preset.get('Diameter_d2', (outer_cm * 10.0) * 0.86))) if preset else (outer_cm * 10.0 * 0.86)
        pilot_cm = pilot_mm / 10.0

        tb = adsk.fusion.TemporaryBRepManager.get()
        template_body = _build_preview_temp_body(outer_cm, pilot_cm, length_cm, major_mm)
        if not template_body:
            return

        cg_group = design.rootComponent.customGraphicsGroups.add()
        PREVIEW_CG_GROUP = cg_group

        brass_effect = adsk.fusion.CustomGraphicsBasicMaterialColorEffect.create(
            adsk.core.Color.create(235, 185, 55, 255),
            adsk.core.Color.create(120, 90, 25, 255),
            adsk.core.Color.create(255, 235, 165, 255),
            adsk.core.Color.create(30, 22, 0, 255),
            64.0,
            0.82,
        )

        for h in holes:
            z_dir = h['z_inward'].copy()
            if flip:
                z_dir.scaleBy(-1.0)
            c = h['center']
            world_origin = adsk.core.Point3D.create(
                c.x + z_dir.x * offset_cm,
                c.y + z_dir.y * offset_cm,
                c.z + z_dir.z * offset_cm,
            )
            world_mat = _build_local_transform(world_origin, z_dir, None)
            inst_body = tb.copy(template_body)
            tb.transform(inst_body, world_mat)
            cg_body = cg_group.addBRepBody(inst_body)
            if cg_body:
                cg_body.color = brass_effect
                try:
                    cg_body.isSelectable = False
                except Exception:
                    pass

        if app.activeViewport:
            app.activeViewport.refresh()
    except Exception as exc:
        futil.log(f'Błąd podglądu CustomGraphics: {exc}')


def _update_visibility(inputs: adsk.core.CommandInputs):
    source_in: adsk.core.DropDownCommandInput = inputs.itemById('model_source')
    use_step = bool(source_in and source_in.selectedItem and source_in.selectedItem.index == 1)
    cut_in: adsk.core.BoolValueCommandInput = inputs.itemById('cut_hole')
    cut_on = bool(cut_in and cut_in.value)

    step_in = inputs.itemById('step_file')
    if step_in:
        step_in.isVisible = use_step

    for cid in ('outer_dia', 'length', 'add_thread'):
        ctrl = inputs.itemById(cid)
        if ctrl:
            ctrl.isVisible = not use_step

    for cid in ('hole_dia', 'hole_depth', 'cut_chamfer'):
        ctrl = inputs.itemById(cid)
        if ctrl:
            ctrl.isVisible = cut_on


def _update_detected_label(inputs: adsk.core.CommandInputs, holes: list):
    info_in: adsk.core.TextBoxCommandInput = inputs.itemById('detected_info')
    if not info_in:
        return
    if not holes:
        info_in.text = 'Zaznacz jedną lub wiele okrągłych krawędzi otworów, a potem kliknij „Wstaw”.'
        return
    unique_dias = sorted({round(h['radius_cm'] * 20.0, 2) for h in holes})
    dia_str = ', '.join(f'Ø {d:.2f} mm' for d in unique_dias[:3])
    if len(unique_dias) > 3:
        dia_str += ', ...'
    preset_in: adsk.core.DropDownCommandInput = inputs.itemById('preset')
    preset_txt = preset_in.selectedItem.name if (preset_in and preset_in.selectedItem) else ''
    info_in.text = f'Zaznaczone otwory: {len(holes)} ({dia_str})  →  {preset_txt}'


# === Fusion Add-In Command Lifecycle ===

def start():
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()

    cmd_def = ui.commandDefinitions.addButtonDefinition(
        CMD_ID,
        CMD_NAME,
        CMD_DESCRIPTION,
        ICON_FOLDER,
    )
    futil.add_handler(cmd_def.commandCreated, command_created)

    workspace = ui.workspaces.itemById(WORKSPACE_ID)
    if not workspace:
        return
    panel = workspace.toolbarPanels.itemById(PANEL_ID)
    if not panel:
        panel = workspace.toolbarPanels.itemById('SolidCreatePanel')
    if not panel:
        return

    existing_ctrl = panel.controls.itemById(CMD_ID)
    if existing_ctrl:
        existing_ctrl.deleteMe()

    if panel.controls.itemById(BESIDE_CMD_ID):
        control = panel.controls.addCommand(cmd_def, BESIDE_CMD_ID, False)
    else:
        control = panel.controls.addCommand(cmd_def)
    control.isPromoted = IS_PROMOTED


def stop():
    workspace = ui.workspaces.itemById(WORKSPACE_ID)
    if workspace:
        for pid in (PANEL_ID, 'SolidCreatePanel'):
            panel = workspace.toolbarPanels.itemById(pid)
            if panel:
                ctrl = panel.controls.itemById(CMD_ID)
                if ctrl:
                    ctrl.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()


def command_created(args: adsk.core.CommandCreatedEventArgs):
    global PRESETS, STEP_FILES, AUTO_SIZED_IN_DIALOG
    PRESETS = _load_presets()
    STEP_FILES = _scan_step_files()
    AUTO_SIZED_IN_DIALOG = False

    cmd = args.command
    try:
        cmd.okButtonText = 'Wstaw'
    except Exception:
        pass

    inputs = cmd.commandInputs

    # 1. Multi-selection of circular edges (no preview interruptions!)
    holes_in = inputs.addSelectionInput(
        'holes',
        'Otwory (krawędzie)',
        'Klikaj kolejne okrągłe krawędzie otworów, potem kliknij „Wstaw”'
    )
    holes_in.addSelectionFilter('CircularEdges')
    holes_in.setSelectionLimits(1, 0)

    inputs.addTextBoxCommandInput(
        'detected_info',
        '',
        'Zaznacz jedną lub wiele okrągłych krawędzi otworów, a potem kliknij „Wstaw”.',
        2,
        True,
    )

    # 2. Target container component name (keeps browser tree tidy)
    inputs.addStringValueInput('group_name', 'Komponent zbiorczy', LAST_GROUP_NAME)

    inputs.addBoolValueInput('auto_size', 'Auto-dopasuj rozmiar do otworu', True, '', LAST_AUTO_SIZE)

    # 3. Model source: built-in 3D brass generator vs custom STEP library
    source_in = inputs.addDropDownCommandInput(
        'model_source',
        'Model 3D wkładki',
        adsk.core.DropDownStyles.TextListDropDownStyle,
    )
    source_in.listItems.add('Generator 3D (Mosiądz)', True, '')
    source_in.listItems.add('Własny plik STEP (models/)', False, '')

    step_in = inputs.addDropDownCommandInput(
        'step_file',
        'Plik STEP',
        adsk.core.DropDownStyles.TextListDropDownStyle,
    )
    if STEP_FILES:
        for idx, fn in enumerate(STEP_FILES):
            step_in.listItems.add(fn, idx == 0, '')
    else:
        step_in.listItems.add('(brak plików .step w models/)', True, '')

    # 4. Manufacturer & Preset
    manufacturers = _unique_manufacturers(PRESETS)
    default_mfg = LAST_MANUFACTURER if (LAST_MANUFACTURER in manufacturers) else (manufacturers[0] if manufacturers else 'ruthex')

    mfg_in = inputs.addDropDownCommandInput(
        'manufacturer',
        'Producent',
        adsk.core.DropDownStyles.TextListDropDownStyle,
    )
    for m in manufacturers:
        mfg_in.listItems.add(m, m == default_mfg, '')

    preset_in = inputs.addDropDownCommandInput(
        'preset',
        'Rozmiar / Preset',
        adsk.core.DropDownStyles.TextListDropDownStyle,
    )
    _populate_presets(preset_in, default_mfg, LAST_PRESET_NAME)

    # 5. Insert 3D dimensions & placement
    inputs.addValueInput('outer_dia', 'Średnica zewn. (d1)', 'mm', adsk.core.ValueInput.createByString('4.6 mm'))
    inputs.addValueInput('length', 'Długość wkładki (L)', 'mm', adsk.core.ValueInput.createByString('5.7 mm'))
    inputs.addValueInput('offset', 'Zagłębienie (Offset)', 'mm', adsk.core.ValueInput.createByString('0 mm'))
    inputs.addBoolValueInput('flip', 'Odwróć kierunek (Flip)', True, '', False)
    inputs.addBoolValueInput('add_thread', 'Gwint wewnętrzny (ISO)', True, '', LAST_ADD_THREAD)
    inputs.addBoolValueInput('lock_position', 'Utwórz połączenie sztywne (Rigid Joint)', True, '', LAST_LOCK_POSITION)

    # 6. Optional pocket cutting
    inputs.addBoolValueInput('cut_hole', 'Dopasuj / wytnij otwór pod wkładkę', True, '', LAST_CUT_HOLE)
    inputs.addValueInput('hole_dia', 'Średnica gniazda (d3)', 'mm', adsk.core.ValueInput.createByString('4.0 mm'))
    inputs.addValueInput('hole_depth', 'Głębokość gniazda', 'mm', adsk.core.ValueInput.createByString('6.7 mm'))
    inputs.addValueInput('cut_chamfer', 'Faza wejściowa', 'mm', adsk.core.ValueInput.createByString('0.3 mm'))

    if preset_in.selectedItem and preset_in.selectedItem.name in PRESET_BY_NAME:
        _apply_preset_to_inputs(PRESET_BY_NAME[preset_in.selectedItem.name], inputs)

    _update_visibility(inputs)

    try:
        holes_in.hasFocus = True
    except Exception:
        pass

    # Note: intentionally NO executePreview handler so multi-selecting many edges
    # is instant, glitch-free, and inserts are created cleanly on clicking "Wstaw".
    futil.add_handler(cmd.inputChanged, command_input_changed, local_handlers=local_handlers)
    futil.add_handler(cmd.validateInputs, command_validate_inputs, local_handlers=local_handlers)
    futil.add_handler(cmd.execute, command_execute, local_handlers=local_handlers)
    futil.add_handler(cmd.destroy, command_destroy, local_handlers=local_handlers)


def command_input_changed(args: adsk.core.InputChangedEventArgs):
    global LAST_AUTO_SIZE, AUTO_SIZED_IN_DIALOG
    changed = args.input
    inputs = args.inputs
    if not changed:
        return

    if changed.id == 'auto_size':
        LAST_AUTO_SIZE = bool(changed.value)

    if changed.id in ('model_source', 'cut_hole'):
        _update_visibility(inputs)

    if changed.id == 'manufacturer':
        preset_in: adsk.core.DropDownCommandInput = inputs.itemById('preset')
        mfg = changed.selectedItem.name if changed.selectedItem else ''
        _populate_presets(preset_in, mfg)
        if preset_in.selectedItem and preset_in.selectedItem.name in PRESET_BY_NAME:
            _apply_preset_to_inputs(PRESET_BY_NAME[preset_in.selectedItem.name], inputs)

    if changed.id == 'preset':
        if changed.selectedItem and changed.selectedItem.name in PRESET_BY_NAME:
            _apply_preset_to_inputs(PRESET_BY_NAME[changed.selectedItem.name], inputs)

    if changed.id == 'holes':
        holes_in: adsk.core.SelectionCommandInput = inputs.itemById('holes')
        auto_in: adsk.core.BoolValueCommandInput = inputs.itemById('auto_size')
        mfg_in: adsk.core.DropDownCommandInput = inputs.itemById('manufacturer')
        preset_in: adsk.core.DropDownCommandInput = inputs.itemById('preset')

        holes = _collect_selected_holes(holes_in)
        if not holes:
            AUTO_SIZED_IN_DIALOG = False
        elif auto_in and auto_in.value and not AUTO_SIZED_IN_DIALOG:
            AUTO_SIZED_IN_DIALOG = True
            first_dia_mm = holes[0]['radius_cm'] * 20.0
            mfg = mfg_in.selectedItem.name if (mfg_in and mfg_in.selectedItem) else 'ruthex'
            best = _find_best_preset_for_diameter(first_dia_mm, mfg)
            if best:
                for item_name, p in PRESET_BY_NAME.items():
                    if p is best:
                        for idx in range(preset_in.listItems.count):
                            li = preset_in.listItems.item(idx)
                            if li.name == item_name:
                                li.isSelected = True
                                break
                        _apply_preset_to_inputs(best, inputs)
                        break
            # Keep selection focus on holes so user can keep clicking edges seamlessly
            try:
                holes_in.hasFocus = True
            except Exception:
                pass
        _update_detected_label(inputs, holes)
    else:
        holes_in = inputs.itemById('holes')
        if holes_in:
            _update_detected_label(inputs, _collect_selected_holes(holes_in))

    # Refresh live translucent 3D brass preview whenever selection or insert settings change
    if changed.id in ('holes', 'auto_size', 'manufacturer', 'preset', 'outer_dia', 'length', 'offset', 'flip', 'model_source'):
        _update_preview_graphics(inputs)


def command_validate_inputs(args: adsk.core.ValidateInputsEventArgs):
    inputs = args.inputs
    holes_in: adsk.core.SelectionCommandInput = inputs.itemById('holes')
    outer_in: adsk.core.ValueCommandInput = inputs.itemById('outer_dia')
    length_in: adsk.core.ValueCommandInput = inputs.itemById('length')
    source_in: adsk.core.DropDownCommandInput = inputs.itemById('model_source')

    if not holes_in or holes_in.selectionCount < 1:
        args.areInputsValid = False
        return

    use_step = bool(source_in and source_in.selectedItem and source_in.selectedItem.index == 1)
    if use_step:
        args.areInputsValid = len(STEP_FILES) > 0
        return

    if outer_in.value <= 0 or length_in.value <= 0:
        args.areInputsValid = False
        return

    args.areInputsValid = True


def command_execute(args: adsk.core.CommandEventArgs):
    _clear_preview_graphics()
    try:
        ok = _place_inserts(args)
        if not ok:
            args.executeFailed = True
            args.executeFailedMessage = 'Nie udało się wstawić wkładek.'
    except Exception:
        args.executeFailed = True
        args.executeFailedMessage = 'Błąd podczas wstawiania wkładek (szczegóły w Text Commands).'
        futil.handle_error('HeatSetInsertFastener: execute')


def command_destroy(args: adsk.core.CommandEventArgs):
    global local_handlers
    _clear_preview_graphics()
    local_handlers = []

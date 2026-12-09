"""Engineering converters for Tahwela: CAD (DWG/DXF/DGN), GIS (GeoJSON etc.), BIM (IFC). Open-source engines only."""
import os, json, math, subprocess, shutil, tempfile

# ---------- DWG <-> DXF (LibreDWG) ----------
def _child_limits():
    """Cap a converter child so a heavy file fails instead of OOM-killing the container."""
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (350 * 1024 * 1024, 350 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (140, 140))

def dwg_to_dxf(src, out):
    d = os.path.dirname(out)
    try:
        r = subprocess.run(["dwg2dxf", "-y", "-o", out, src], capture_output=True, timeout=150, preexec_fn=_child_limits)
    except subprocess.TimeoutExpired:
        raise ValueError("cadcomplex")
    if not os.path.exists(out) or os.path.getsize(out) < 200:
        # Killed by a signal (memory/cpu cap) = too heavy; plain error = unreadable file.
        if getattr(r, "returncode", 0) and r.returncode < 0:
            raise ValueError("cadcomplex")
        raise ValueError("cadfail")

# ---------- DXF reading / rendering (ezdxf) ----------
def _open_dxf(path):
    import ezdxf
    from ezdxf import recover
    try:
        return ezdxf.readfile(path)
    except Exception:
        doc, _ = recover.readfile(path)
        return doc

def dxf_render(src, out, fmt):
    """fmt: pdf | svg | png"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import RenderContext, Frontend
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    doc = _open_dxf(src)
    msp = doc.modelspace()
    if len(msp) == 0: raise ValueError("cadempty")
    if len(msp) > 200000: raise ValueError("cadbig")
    from ezdxf.addons.drawing.config import Configuration, BackgroundPolicy, ColorPolicy
    cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK)
    fig = plt.figure(figsize=(11.69, 8.27))
    ax = fig.add_axes([0, 0, 1, 1])
    ctx = RenderContext(doc)
    Frontend(ctx, MatplotlibBackend(ax), config=cfg).draw_layout(msp, finalize=True)
    fig.savefig(out, format=fmt, dpi=200 if fmt == "png" else None)
    plt.close(fig)

# ---------- geometry helpers ----------
def _arc_pts(cx, cy, r, a0, a1, n=24):
    if a1 <= a0: a1 += 360
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)), cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]

def dxf_to_features(path, max_entities=300000):
    """Return list of (shapely geometry, props) from a DXF modelspace."""
    from shapely.geometry import LineString, Polygon, Point, mapping
    doc = _open_dxf(path)
    feats = []
    n = 0
    def walk(ents, depth=0):
        for e in ents:
            if e.dxftype() == "INSERT" and depth < 4:
                try: yield from walk(list(e.virtual_entities()), depth + 1)
                except Exception: pass
            else: yield e
    for e in walk(doc.modelspace()):
        n += 1
        if n > max_entities: raise ValueError("cadbig")
        t = e.dxftype(); lay = e.dxf.layer
        g = None
        try:
            if t == "LINE":
                g = LineString([(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)])
            elif t == "LWPOLYLINE":
                pts = [(p[0], p[1]) for p in e.get_points("xy")]
                if len(pts) >= 2:
                    g = Polygon(pts) if e.closed and len(pts) >= 3 else LineString(pts)
            elif t == "POLYLINE":
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
                if len(pts) >= 2:
                    g = Polygon(pts) if e.is_closed and len(pts) >= 3 else LineString(pts)
            elif t == "CIRCLE":
                c = e.dxf.center; g = Polygon(_arc_pts(c.x, c.y, e.dxf.radius, 0, 360, 48))
            elif t == "ARC":
                c = e.dxf.center; g = LineString(_arc_pts(c.x, c.y, e.dxf.radius, e.dxf.start_angle, e.dxf.end_angle))
            elif t == "POINT":
                g = Point(e.dxf.location.x, e.dxf.location.y)
            elif t in ("TEXT", "MTEXT"):
                p = e.dxf.insert; g = Point(p.x, p.y)
                txt = e.dxf.text if t == "TEXT" else e.text
                feats.append((g, {"layer": lay, "type": t, "text": str(txt)[:200]})); continue
            elif t == "SPLINE":
                pts = [(p[0], p[1]) for p in e.flattening(0.5)]
                if len(pts) >= 2: g = LineString(pts)
            elif t == "ELLIPSE":
                pts = [(p.x, p.y) for p in e.flattening(0.5)]
                if len(pts) >= 2: g = LineString(pts)
        except Exception:
            g = None
        if g is not None and not g.is_empty:
            feats.append((g, {"layer": lay, "type": t}))
    return feats

def features_to_geojson(feats, out):
    from shapely.geometry import mapping
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": p, "geometry": mapping(g)} for g, p in feats]}
    with open(out, "w", encoding="utf-8") as f: json.dump(fc, f, ensure_ascii=False)

def dxf_to_geojson(src, out):
    feats = dxf_to_features(src)
    if not feats: raise ValueError("cadempty")
    features_to_geojson(feats, out)

# ---------- GIS read (any OGR format via pyogrio) -> shapely ----------
def read_gis(path):
    """GeoJSON / KML / GPKG / zipped shapefile / DGN (v7) -> [(geom, props)]"""
    from shapely import wkb
    import pyogrio, pyogrio.raw
    p = path
    if path.lower().endswith(".zip"): p = "zip://" + path
    feats = []
    try: layers = pyogrio.list_layers(p)
    except Exception: raise ValueError("cadfail")
    for name, _gt in layers:
        meta, _fids, geoms, fields = pyogrio.raw.read(p, layer=name)
        names = list(meta.get("fields", []))
        for i, gb in enumerate(geoms):
            if gb is None: continue
            try: g = wkb.loads(bytes(gb))
            except Exception: continue
            if g.is_empty: continue
            props = {"layer": name}
            for k, col in zip(names, fields):
                v = col[i]
                try: v = v.item() if hasattr(v, "item") else v
                except Exception: v = str(v)
                if isinstance(v, float) and v != v: v = None
                props[str(k)] = v if isinstance(v, (int, float, str, type(None), bool)) else str(v)
            feats.append((g, props))
    return feats

def gis_to_geojson(src, out):
    feats = read_gis(src)
    if not feats: raise ValueError("cadempty")
    features_to_geojson(feats, out)

def gis_to_dxf(src, out):
    import ezdxf
    from shapely.geometry import Point, LineString, Polygon, MultiPolygon, MultiLineString, MultiPoint, GeometryCollection
    feats = read_gis(src)
    if not feats: raise ValueError("cadempty")
    doc = ezdxf.new("R2010"); msp = doc.modelspace()
    def add(g, layer, props):
        t = g.geom_type
        if t == "Point": msp.add_point((g.x, g.y), dxfattribs={"layer": layer})
        elif t == "LineString": msp.add_lwpolyline(list(g.coords)[:], dxfattribs={"layer": layer})
        elif t == "Polygon":
            msp.add_lwpolyline(list(g.exterior.coords), close=True, dxfattribs={"layer": layer})
            for r in g.interiors: msp.add_lwpolyline(list(r.coords), close=True, dxfattribs={"layer": layer})
        elif hasattr(g, "geoms"):
            for s in g.geoms: add(s, layer, props)
    for g, p in feats:
        base = f"Level_{p['Level']}" if p.get("Level") is not None else p.get("layer", "GIS")
        layer = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(base))[:60] or "GIS"
        if layer not in doc.layers: doc.layers.add(layer)
        add(g if g.geom_type != "Point" else g, layer, p)
        lab = p.get("Text") or p.get("name")
        if lab and g.geom_type == "Point":
            msp.add_text(str(lab), dxfattribs={"layer": layer, "insert": (g.x, g.y), "height": 1})
    doc.saveas(out)

def dxf_to_dgn(src, out):
    """DXF geometry -> MicroStation DGN v7 through GDAL's DGN writer (v7 only)."""
    import pyogrio.raw, numpy as np
    from shapely import wkb
    feats = dxf_to_features(src)
    feats = [(g, p) for g, p in feats if p["type"] not in ("TEXT", "MTEXT")]
    if not feats: raise ValueError("cadempty")
    geoms = np.array([wkb.dumps(g) for g, _ in feats], dtype=object)
    pyogrio.raw.write(out, geoms, [], [], layer="elements", driver="DGN", geometry_type="Unknown", crs=None)
    if not os.path.exists(out) or os.path.getsize(out) < 100: raise ValueError("cadfail")

# ---------- IFC (IfcOpenShell) ----------
FOOT_TYPES = ["IfcWall", "IfcWallStandardCase", "IfcSlab", "IfcRoof", "IfcColumn", "IfcBeam", "IfcDoor", "IfcWindow",
              "IfcStair", "IfcSpace", "IfcCovering", "IfcCurtainWall", "IfcRailing", "IfcBuildingElementProxy", "IfcFurnishingElement"]

def _storey_of(el):
    try:
        for rel in getattr(el, "ContainedInStructure", []) or []:
            s = rel.RelatingStructure
            if s.is_a("IfcBuildingStorey"): return s.Name
    except Exception: pass
    try:
        for rel in getattr(el, "Decomposes", []) or []:
            p = rel.RelatingObject
            if p is not None:
                r = _storey_of(p)
                if r: return r
    except Exception: pass
    return None

def _ifc_guard(src):
    if os.path.getsize(src) > 15 * 1024 * 1024: raise ValueError("cadbig")

def _map_conv(m):
    try:
        mc = m.by_type("IfcMapConversion")
        if not mc: return None
        mc = mc[0]
        e = float(mc.Eastings or 0); n = float(mc.Northings or 0)
        xa = mc.XAxisAbscissa; xo = mc.XAxisOrdinate
        th = math.atan2(float(xo), float(xa)) if xa not in (None, 0) or xo not in (None, 0) else 0.0
        sc = float(mc.Scale) if mc.Scale else 1.0
        crs = None
        try:
            t = mc.TargetCRS; crs = getattr(t, "Name", None) or getattr(t, "MapUnit", None)
            if crs and not str(crs).upper().startswith(("EPSG", "ESRI")): crs = str(crs)
        except Exception: pass
        import math as _m
        return (e, n, _m.cos(th) * sc, _m.sin(th) * sc, crs)
    except Exception:
        return None

def ifc_to_geojson(src, out):
    _ifc_guard(src)
    import ifcopenshell, ifcopenshell.geom
    import numpy as np
    from shapely.geometry import Polygon, mapping
    from shapely.ops import unary_union
    m = ifcopenshell.open(src)
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    feats = []; count = 0
    elems = []
    for t in FOOT_TYPES:
        try: elems += m.by_type(t, include_subtypes=False)
        except Exception: pass
    if len(elems) > 4000: raise ValueError("cadbig")
    for el in elems:
        if not getattr(el, "Representation", None): continue
        try:
            sh = ifcopenshell.geom.create_shape(settings, el)
            v = np.array(sh.geometry.verts).reshape(-1, 3); f = np.array(sh.geometry.faces).reshape(-1, 3)
        except Exception:
            continue
        if len(f) == 0: continue
        polys = []
        for tri in f:
            p = Polygon(v[tri][:, :2])
            if p.is_valid and p.area > 1e-6: polys.append(p)
        if not polys: continue
        g = unary_union(polys).buffer(0.001).buffer(-0.001)
        if g.is_empty: continue
        feats.append((g, {"ifc_type": el.is_a(), "name": el.Name, "global_id": el.GlobalId, "storey": _storey_of(el),
                          "z_min": round(float(v[:, 2].min()), 3), "z_max": round(float(v[:, 2].max()), 3)}))
        count += 1
    if not feats: raise ValueError("cadempty")
    conv = _map_conv(m)
    if conv:
        e0, n0, c, s_, crs = conv
        from shapely import affinity
        def tf(g):
            g = affinity.scale(g, xfact=c, yfact=c, origin=(0, 0))
            g = affinity.rotate(g, math.degrees(math.atan2(s_, c)), origin=(0, 0)) if abs(s_) > 1e-12 else g
            return affinity.translate(g, xoff=e0, yoff=n0)
        feats = [(tf(g), p) for g, p in feats]
    fc_crs = {"name": crs} if conv and crs else None
    features_to_geojson_crs(feats, out, fc_crs)

def features_to_geojson_crs(feats, out, crs):
    from shapely.geometry import mapping
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": p, "geometry": mapping(g)} for g, p in feats]}
    if crs: fc["crs"] = {"type": "name", "properties": crs}
    else: fc["tahwela:coordinates"] = "local engineering coordinates, NOT map coordinates"
    with open(out, "w", encoding="utf-8") as f: json.dump(fc, f, ensure_ascii=False)

def ifc_to_glb(src, out, fmt="glb"):
    _ifc_guard(src)
    import ifcopenshell, ifcopenshell.geom, numpy as np, trimesh
    m = ifcopenshell.open(src)
    settings = ifcopenshell.geom.settings(); settings.set("use-world-coords", True)
    scene = trimesh.Scene(); n = 0
    for el in m.by_type("IfcProduct"):
        if not getattr(el, "Representation", None) or el.is_a("IfcOpeningElement") or el.is_a("IfcSpace"): continue
        try:
            sh = ifcopenshell.geom.create_shape(settings, el)
            v = np.array(sh.geometry.verts).reshape(-1, 3); f = np.array(sh.geometry.faces).reshape(-1, 3)
        except Exception:
            continue
        if len(f) == 0: continue
        mesh = trimesh.Trimesh(v, f, process=False)
        try:
            col = sh.geometry.materials[0].diffuse
            c = [int(col.r() * 255), int(col.g() * 255), int(col.b() * 255), 255]
            mesh.visual.face_colors = np.tile(c, (len(f), 1))
        except Exception: pass
        scene.add_geometry(mesh, node_name=f"{el.is_a()}_{el.id()}"); n += 1
        if n > 6000: raise ValueError("cadbig")
    if n == 0: raise ValueError("cadempty")
    if fmt == "glb":
        scene.export(out)
    else:
        scene.dump(concatenate=True).export(out)

def geojson_to_ifc(src, out):
    """Polygons -> extruded IFC4 building elements. Height from properties height / building:levels, else 3 m."""
    import ifcopenshell, ifcopenshell.api, numpy as np
    from shapely.geometry import Polygon
    feats = read_gis(src)
    polys = []
    for g, p in feats:
        if g.geom_type == "Polygon": polys.append((g, p))
        elif g.geom_type == "MultiPolygon": polys += [(s, p) for s in g.geoms]
    if not polys: raise ValueError("cadempty")
    if len(polys) > 3000: raise ValueError("cadbig")
    # local origin = centroid of all (keeps numbers small); lon/lat degrees are projected to metres roughly
    allc = np.array([[g.centroid.x, g.centroid.y] for g, _ in polys]); ox, oy = allc.mean(0)
    deg = abs(ox) <= 180 and abs(oy) <= 90 and max(abs(allc[:, 0] - ox).max(), abs(allc[:, 1] - oy).max()) < 5
    kx = 111320 * math.cos(math.radians(oy)) if deg else 1.0; ky = 110574 if deg else 1.0
    f = ifcopenshell.api.run("project.create_file", version="IFC4")
    proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name="Tahwela")
    ifcopenshell.api.run("unit.assign_unit", f)
    ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
    body = ifcopenshell.api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
    site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
    ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
    bld = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="Building")
    ifcopenshell.api.run("aggregate.assign_object", f, products=[bld], relating_object=site)
    for i, (g, p) in enumerate(polys):
        ring = [((x - ox) * kx, (y - oy) * ky) for x, y in list(g.exterior.coords)[:-1]]
        if len(ring) < 3: continue
        h = 3.0
        for k in ("height", "building:height", "HEIGHT", "Height"):
            try:
                if p.get(k) not in (None, ""): h = float(str(p[k]).replace("m", "")); break
            except Exception: pass
        else:
            try:
                if p.get("building:levels"): h = float(p["building:levels"]) * 3.0
            except Exception: pass
        name = str(p.get("name") or p.get("Name") or f"Polygon {i+1}")[:80]
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingElementProxy", name=name)
        ifcopenshell.api.run("spatial.assign_container", f, products=[el], relating_structure=bld)
        rep = ifcopenshell.api.run("geometry.add_slab_representation", f, context=body, depth=h, polyline=ring) \
            if False else None
        pts = [f.createIfcCartesianPoint(list(map(float, q))) for q in ring]
        pts.append(pts[0])
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, f.createIfcPolyline(pts))
        solid = f.createIfcExtrudedAreaSolid(prof, f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0., 0., 0.))),
                                             f.createIfcDirection((0., 0., 1.)), float(h))
        shape = f.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid])
        el.Representation = f.createIfcProductDefinitionShape(None, None, [shape])
        ifcopenshell.api.run("geometry.edit_object_placement", f, product=el)
    f.write(out)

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
        pass
    try:
        doc, _ = recover.readfile(path)
        return doc
    except Exception:
        pass
    # Last resort: strip ACIS 3D entities (3DSOLID/BODY/surfaces). LibreDWG writes their SAT
    # data with non-ASCII bytes that break ezdxf's parser, and they are not convertible to 2D anyway.
    import io
    ACIS = {"3DSOLID", "BODY", "REGION", "SURFACE", "PLANESURFACE", "EXTRUDEDSURFACE",
            "REVOLVEDSURFACE", "SWEPTSURFACE", "LOFTEDSURFACE"}
    raw = open(path, "rb").read().decode("utf-8", "ignore")
    lines = raw.splitlines()
    out = []
    i, n = 0, len(lines)
    while i + 1 < n:
        if lines[i].strip() == "0" and lines[i + 1].strip() in ACIS:
            i += 2
            while i + 1 < n and lines[i].strip() != "0":
                i += 2  # step by code/value pairs so SAT content lines are never misread as group codes
            continue
        out.append(lines[i]); out.append(lines[i + 1])
        i += 2
    if i < n:
        out.append(lines[i])
    return ezdxf.read(io.StringIO("\n".join(out)))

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
    it = iter(walk(doc.modelspace()))
    while True:
        try: e = next(it)
        except StopIteration: break
        except Exception: continue  # entity failed to load (e.g. ACIS 3D solid SAT data from LibreDWG): skip, not convertible to 2D
        n += 1
        if n > max_entities: raise ValueError("cadbig")
        try:
            t = e.dxftype(); lay = e.dxf.layer
        except Exception:
            continue  # e.g. ACIS 3D solids with non-ASCII SAT data from LibreDWG: skip, not convertible to 2D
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
def _is_v8_dgn(path):
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # OLE compound = DGN V8
    except Exception:
        return False

def read_gis(path):
    """GeoJSON / KML / GPKG / zipped Shapefile or .gdb / DGN (v7 + v8) -> [(geom, props)]"""
    from shapely import wkb
    import pyogrio, pyogrio.raw, zipfile
    low = path.lower()
    if low.endswith(".dgn") and _is_v8_dgn(path):
        return dgnv8_to_features(path)
    p = path
    tmp = None
    if low.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            gdb = next((n for n in names if ".gdb/" in n), None)
            if gdb:
                tmp = tempfile.mkdtemp(prefix="gdb_")
                z.extractall(tmp)
                p = os.path.join(tmp, gdb.split(".gdb/")[0] + ".gdb")
            else:
                p = "zip://" + path
    try:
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
                props = {"layer": str(name)}
                for k, col in zip(names, fields):
                    v = col[i]
                    try: v = v.item() if hasattr(v, "item") else v
                    except Exception: v = str(v)
                    if isinstance(v, float) and v != v: v = None
                    props[str(k)] = v if isinstance(v, (int, float, str, type(None), bool)) else str(v)
                feats.append((g, props))
        return feats
    finally:
        if tmp: shutil.rmtree(tmp, ignore_errors=True)

def gis_to_geojson(src, out):
    feats = read_gis(src)
    if not feats: raise ValueError("cadempty")
    features_to_geojson(feats, out)

def _feats_to_dxf(feats, out, dxfversion="R2010"):
    import ezdxf
    if not feats: raise ValueError("cadempty")
    doc = ezdxf.new("R12" if dxfversion == "R12" else "R2010"); msp = doc.modelspace()
    def pline(pts, layer, closed=False):
        if dxfversion == "R12":
            msp.add_polyline2d(list(pts), dxfattribs={"layer": layer}).close(closed)
        else:
            msp.add_lwpolyline(list(pts), close=closed, dxfattribs={"layer": layer})
    def add(g, layer, props):
        t = g.geom_type
        if t == "Point": msp.add_point((g.x, g.y), dxfattribs={"layer": layer})
        elif t == "LineString": pline(list(g.coords), layer)
        elif t == "Polygon":
            pline(list(g.exterior.coords), layer, True)
            for r in g.interiors: pline(list(r.coords), layer, True)
        elif hasattr(g, "geoms"):
            for s in g.geoms: add(s, layer, props)
    for g, p in feats:
        base = f"Level_{p['Level']}" if p.get("Level") is not None else p.get("layer", "GIS")
        layer = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(base))[:60] or "GIS"
        if layer not in doc.layers: doc.layers.add(layer)
        add(g, layer, p)
        lab = p.get("Text") or p.get("name") or p.get("text")
        if lab and g.geom_type == "Point":
            try: h = float(p.get("height") or 1)
            except Exception: h = 1
            try: rot = float(p.get("rotation") or 0)
            except Exception: rot = 0
            msp.add_text(str(lab), dxfattribs={"layer": layer, "insert": (g.x, g.y), "height": h, "rotation": rot})
    doc.saveas(out)

def gis_to_dxf(src, out, dxfversion="R2010"):
    feats = read_gis(src)
    _feats_to_dxf(feats, out, dxfversion)

# ---------- GIS writers: Shapefile / File GDB / GeoPackage / KML / GeoJSON ----------
GIS_OUT_FMTS = ("shp", "gdb", "gpkg", "kml", "geojson")
_GIS_DRIVERS = {"shp": "ESRI Shapefile", "gdb": "OpenFileGDB", "gpkg": "GPKG", "kml": "KML"}
_GIS_GTYPE = {"points": "Point", "lines": "LineString", "polygons": "Polygon"}

def _gis_fam(g):
    t = g.geom_type
    if t in ("Point", "MultiPoint"): return "points"
    if t in ("LineString", "MultiLineString", "LinearRing"): return "lines"
    return "polygons"

def _coerce_fam(g, fam):
    t = g.geom_type
    if fam == "points":
        if t == "Point": return g
        if t == "MultiPoint": return g.geoms[0] if len(g.geoms) else None
        return g.centroid if not g.is_empty else None
    if fam == "lines":
        if t == "LineString": return g
        if t == "MultiLineString" and len(g.geoms): return max(g.geoms, key=lambda x: x.length)
        if t in ("Polygon", "MultiPolygon"):
            b = g.boundary
            return b if b.geom_type == "LineString" else max(b.geoms, key=lambda x: x.length)
        return None
    if t == "Polygon": return g
    if t == "MultiPolygon" and len(g.geoms): return max(g.geoms, key=lambda x: x.area)
    if t in ("LineString", "MultiLineString"):
        from shapely.geometry import Polygon
        c = g if t == "LineString" else max(g.geoms, key=lambda x: x.length)
        return Polygon(c) if c.is_ring else None
    return None

def features_to_gis(feats, out, fmt, crs=None):
    """Write [(shapely geom, props)] as shp/gdb/gpkg/kml/geojson. shp and gdb deliver a ZIP at `out`.
    One layer per geometry family (points/lines/polygons): Shapefile needs a single geometry type
    per file, so the zip holds tahwela_points/lines/polygons.shp; GDB/GPKG get 3 named layers."""
    from shapely import wkb as _wkb
    if fmt == "geojson":
        features_to_geojson_crs(feats, out, {"name": crs} if crs else None)
        return
    import numpy as np
    import pyogrio.raw
    fams = {}
    for g, p in feats:
        fams.setdefault(_gis_fam(g), []).append((g, p))
    if not fams: raise ValueError("cadempty")

    def write_layer(path, fam, items, driver):
        keys = []
        for _g, p in items:
            for k in p:
                if k not in keys: keys.append(k)
        geoms, cols = [], {k: [] for k in keys}
        for g, p in items:
            g2 = _coerce_fam(g, fam)
            if g2 is None or g2.is_empty: continue
            if fam == "polygons":
                if not g2.is_valid: g2 = g2.buffer(0)
                if g2.geom_type == "MultiPolygon":
                    g2 = max(g2.geoms, key=lambda x: x.area) if len(g2.geoms) else None
                if g2 is None or g2.is_empty or g2.area <= 0: continue
            elif fam == "lines" and g2.length <= 0: continue
            geoms.append(_wkb.dumps(g2))
            for k in keys:
                v = p.get(k)
                cols[k].append("" if v is None else str(v)[:254])
        if not geoms: return False
        field_data = [np.array(cols[k], dtype=str) for k in keys]
        crs_w = crs if (crs and driver != "KML") else ("EPSG:4326" if driver == "KML" else None)
        pyogrio.raw.write(path, geoms, field_data, keys,
                          layer=fam, driver=driver, geometry_type=_GIS_GTYPE[fam], crs=crs_w)
        return True

    if fmt in ("shp", "gdb"):
        import zipfile
        wd = tempfile.mkdtemp(prefix="gis_")
        try:
            for fam, items in fams.items():
                if fmt == "gdb":
                    write_layer(os.path.join(wd, "tahwela.gdb"), fam, items, _GIS_DRIVERS[fmt])
                else:
                    write_layer(os.path.join(wd, "tahwela_" + fam + ".shp"), fam, items, _GIS_DRIVERS[fmt])
            zf = zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED)
            for base, _dirs, files in os.walk(wd):
                for fn in files:
                    full = os.path.join(base, fn)
                    zf.write(full, os.path.relpath(full, wd))
            zf.close()
        finally:
            shutil.rmtree(wd, ignore_errors=True)
        if not os.path.exists(out) or os.path.getsize(out) < 100: raise ValueError("cadfail")
        return
    if fmt == "kml":
        minx = miny = float("inf"); maxx = maxy = float("-inf")
        for g, _p in feats:
            try:
                b = g.bounds
                minx = min(minx, b[0]); miny = min(miny, b[1]); maxx = max(maxx, b[2]); maxy = max(maxy, b[3])
            except Exception:
                pass
        if minx < -180 or maxx > 180 or miny < -90 or maxy > 90:
            raise ValueError("kmlrange")
    for fam, items in fams.items():
        write_layer(out, fam, items, _GIS_DRIVERS[fmt])
    if not os.path.exists(out) or os.path.getsize(out) < 50: raise ValueError("cadfail")

def dxf_to_gis(src, out, fmt):
    feats = dxf_to_features(src)
    if not feats: raise ValueError("cadempty")
    features_to_gis(feats, out, fmt)

def gis_to_gis(src, out, fmt):
    feats = read_gis(src)
    if not feats: raise ValueError("cadempty")
    features_to_gis(feats, out, fmt)

# ---------- MicroStation DGN V8 reader (ezdgn, MIT, independent of ODA) ----------
def dgnv8_to_features(src, max_entities=300000):
    """DGN V8 (OLE compound) -> [(shapely geom, props)]. Covers line, line string, shape, curve,
    point string, text, ellipse, arc, text node, complex chain/shape (flattened), cells (transformed),
    B-spline curve (polyline through poles). Shared-cell instances become a named point. 3D drops Z."""
    import ezdgn
    from shapely.geometry import Point, LineString, Polygon
    from shapely import affinity
    try:
        doc = ezdgn.open_document(src)
    except Exception:
        raise ValueError("cadfail")
    if not hasattr(doc, "models"):
        raise ValueError("cadfail")
    feats = []
    n = 0
    def xy(p):
        try: return (float(p.master[0]), float(p.master[1]))
        except Exception: return (float(p.uor[0]), float(p.uor[1]))
    def tgeom(g, tf):
        return affinity.affine_transform(g, [tf[0], tf[1], tf[2], tf[3], tf[4], tf[5]])
    def compose(a, b):  # apply b then a
        return (a[0]*b[0] + a[1]*b[2], a[0]*b[1] + a[1]*b[3],
                a[2]*b[0] + a[3]*b[2], a[2]*b[1] + a[3]*b[3],
                a[0]*b[4] + a[1]*b[5] + a[4], a[2]*b[4] + a[3]*b[5] + a[5])
    def ellipse_ring(c, a, b, rot):
        ring = Point(0, 0).buffer(1, resolution=48).boundary
        ring = affinity.scale(ring, xfact=max(a, 1e-9), yfact=max(b, 1e-9), origin=(0, 0))
        if rot: ring = affinity.rotate(ring, rot, origin=(0, 0))
        return affinity.translate(ring, xoff=c[0], yoff=c[1])
    def arc_pts(c, a, b, rot, start, sweep, seg=32):
        pts = []
        rr = math.radians(rot or 0)
        for i in range(seg + 1):
            t = math.radians((start or 0) + (sweep or 0) * i / seg)
            x, y = a * math.cos(t), b * math.sin(t)
            if rot:
                x, y = x * math.cos(rr) - y * math.sin(rr), x * math.sin(rr) + y * math.cos(rr)
            pts.append((c[0] + x, c[1] + y))
        return pts
    def emit(ents, model, tf=None, depth=0):
        nonlocal n
        for e in ents:
            n += 1
            if n > max_entities: raise ValueError("cadbig")
            t = e.dxftype(); d = e.data
            lay = "Level_%s" % (e.level if e.level is not None else 0)
            g = None
            try:
                if t == "LINE":
                    v = d.vertices
                    g = LineString([xy(v[0]), xy(v[1])])
                elif t in ("LINE_STRING", "CURVE", "POINT_STRING"):
                    pts = [xy(p) for p in d.vertices]
                    if len(pts) >= 2: g = LineString(pts)
                elif t == "SHAPE":
                    pts = [xy(p) for p in d.vertices]
                    if len(pts) >= 3:
                        g = Polygon(pts)
                        if not g.is_valid: g = g.buffer(0)
                elif t == "ELLIPSE":
                    g = ellipse_ring(xy(d.center), d.primary_axis_master or 0, d.secondary_axis_master or 0, d.rotation_degrees or 0)
                elif t == "ARC":
                    g = LineString(arc_pts(xy(d.center), d.primary_axis_master or 0, d.secondary_axis_master or 0,
                                           d.rotation_degrees or 0, d.start_angle_degrees or 0, d.sweep_angle_degrees or 0))
                elif t == "TEXT":
                    o = xy(d.origin); txt = d.text or ""
                    p2 = Point(apply_tf_xy(tf, o) if tf else o)
                    feats.append((p2, {"layer": lay, "type": "TEXT", "text": str(txt)[:200],
                                       "rotation": d.rotation_degrees or 0, "height": d.height_master or 1}))
                    continue
                elif t == "CELL":
                    if depth < 8:
                        ctf = tuple(d.transform) if d.transform else (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                        if len(ctf) >= 6: ctf = ctf[:6]
                        o = xy(d.origin) if d.origin else (0.0, 0.0)
                        comb = (ctf[0], ctf[1], ctf[2], ctf[3], ctf[4] + o[0], ctf[5] + o[1])
                        if tf: comb = compose(tf, comb)
                        emit(list(model.children(e)), model, comb, depth + 1)
                    continue
                elif t in ("COMPLEX_CHAIN", "COMPLEX_SHAPE", "TEXT_NODE"):
                    if depth < 8: emit(list(model.children(e)), model, tf, depth + 1)
                    continue
                elif t == "BSPLINE_CURVE":
                    pts = []
                    for ch in model.children(e):
                        cd = ch.data
                        cv = getattr(cd, "vertices", None) if cd else None
                        if cv: pts.extend(xy(p) for p in cv)
                        else:
                            an = getattr(cd, "anchor", None) if cd else None
                            if an is not None: pts.append(xy(an))
                    if len(pts) >= 2: g = LineString(pts)
                elif t == "SHARED_CELL_INSTANCE":
                    o = xy(d.origin) if d.origin else None
                    if o:
                        p2 = Point(apply_tf_xy(tf, o) if tf else o)
                        feats.append((p2, {"layer": lay, "type": "SHARED_CELL", "text": str(d.name or "")[:200]}))
                    continue
            except Exception:
                continue
            if g is None or g.is_empty: continue
            if tf: g = tgeom(g, tf)
            feats.append((g, {"layer": lay, "type": t}))
    def apply_tf_xy(tf, o):
        return (tf[0]*o[0] + tf[1]*o[1] + tf[4], tf[2]*o[0] + tf[3]*o[1] + tf[5])
    for mdl in doc.models:
        try:
            emit(list(mdl.entities), mdl)
        except ValueError:
            raise
        except Exception:
            continue
    if not feats: raise ValueError("cadempty")
    return feats

# ---------- DXF/DGN -> DWG (LibreDWG dxf2dwg, writes DWG r2000) ----------
def dxf_to_dwg(src, out):
    """DXF -> DWG r2000 via dxf2dwg. Retries through an R12 re-save when the input DXF is rejected."""
    def run(inp):
        try:
            r = subprocess.run(["dxf2dwg", "-y", "--as", "r2000", "-o", out, inp],
                               capture_output=True, timeout=150, preexec_fn=_child_limits)
        except subprocess.TimeoutExpired:
            raise ValueError("cadcomplex")
        if os.path.exists(out) and os.path.getsize(out) > 200: return True
        if getattr(r, "returncode", 0) and r.returncode < 0: raise ValueError("cadcomplex")
        return False
    if run(src): return
    try:
        doc = _open_dxf(src)
        tmp = src + ".r12.dxf"
        doc.saveas(tmp, dxfversion="R12")
        if run(tmp): return
    except ValueError:
        raise
    except Exception:
        pass
    raise ValueError("cadfail")

def dgn_to_dwg(src, out):
    """DGN -> DWG r2000. V8 goes through the high-fidelity DXF writer (3D, colors, levels,
    text styles, shared cells); V7 through the GIS feature path."""
    tmp = os.path.join(os.path.dirname(out), "t_hi.dxf")
    dgn_to_dxf(src, tmp)
    dxf_to_dwg(tmp, out)
    _merge_report_files(tmp + ".report.json", out)

# ---------- DGN V8 high-fidelity DXF writer ----------
_DGN2INSUNITS = {"m": 6, "mm": 4, "cm": 5, "km": 8, "in": 1, "ft": 2, "mi": 3, "yd": 10, "u": 0}
# MicroStation's 8 standard line styles -> DXF linetype dash patterns (approximation).
_DGN_LT = {
    1: ("DGN1_DOTTED", [0.0, -0.25]),
    2: ("DGN2_MEDDASH", [0.5, -0.25]),
    3: ("DGN3_LONGDASH", [1.0, -0.25]),
    4: ("DGN4_DOTDASH", [0.5, -0.2, 0.0, -0.2]),
    5: ("DGN5_SHORTDASH", [0.25, -0.25]),
    6: ("DGN6_DASH2DOT", [0.5, -0.2, 0.0, -0.2, 0.0, -0.2]),
    7: ("DGN7_LONGSHORT", [1.0, -0.2, 0.25, -0.2]),
}

def _dgn_palette():
    try:
        from ezdgn.plotting import _DEFAULT_V7_COLORS
        return [tuple(int(c) for c in rgb) for rgb in _DEFAULT_V7_COLORS]
    except Exception:
        return []

def _dgn_rgb(idx, ct):
    if ct is not None:
        try:
            c = ct[idx]
            return tuple(int(v) for v in c[:3])
        except Exception:
            pass
    pal = _dgn_palette()
    if 0 <= idx < len(pal):
        return pal[idx]
    return None

def _san_layer(name):
    import re as _re
    s = _re.sub(r'[<>/\\":;?*|=,`]', "_", str(name or "")).strip() or "0"
    return s[:120]

# ---------- conversion report: entity counts shown with the download ----------
def _new_report():
    return {"read": {}, "skipped": {}, "notes": {}}

def _rep_add(rep, sec, key):
    d = rep[sec]
    d[key] = d.get(key, 0) + 1

def _write_report(out, rep):
    try:
        rep = {k: v for k, v in rep.items() if v}
        if rep:
            with open(out + ".report.json", "w", encoding="utf-8") as f:
                json.dump(rep, f)
    except Exception:
        pass

def _merge_report_files(prev, out):
    """Chained converters: keep the source stage's read counts, sum skips/notes from all stages."""
    try:
        a = json.load(open(prev, encoding="utf-8")) if os.path.exists(prev) else {}
        b = json.load(open(out + ".report.json", encoding="utf-8")) if os.path.exists(out + ".report.json") else {}
        if not a and not b: return
        m = {"read": dict(a.get("read") or b.get("read") or {}), "skipped": {}, "notes": {}}
        for r in (a, b):
            for sec in ("skipped", "notes"):
                for k, v in (r.get(sec) or {}).items():
                    m[sec][k] = m[sec].get(k, 0) + v
        _write_report(out, m)
    except Exception:
        pass

def dgnv8_to_dxf(src, out, max_entities=300000):
    """DGN V8 -> DXF R2010 with maximum fidelity: 3D kept, level names as layers, true colors
    from the file's color table (or the standard MicroStation palette), line weights, the 8
    standard line styles as DXF linetypes (approximate patterns), text with height/rotation/font
    styles, shared cells as BLOCK/INSERT (exploded when the transform is skewed). Dimensions,
    hatches, multi-lines, references and other element kinds ezdgn does not decode are skipped."""
    import ezdgn, ezdxf, math as _m
    try:
        doc = ezdgn.open_document(src)
    except Exception:
        raise ValueError("cadfail")
    if not hasattr(doc, "models"):
        raise ValueError("cadfail")
    ct = getattr(doc, "color_table", None)
    rep = _new_report()
    lvl_by_id = {}
    try:
        for l in doc.levels:
            lvl_by_id[l.level_id] = l
    except Exception:
        pass
    d = ezdxf.new("R2010")
    msp = d.modelspace()
    for _code, (ltname, pat) in _DGN_LT.items():
        if ltname not in d.linetypes:
            d.linetypes.add(ltname, pattern=[abs(sum(pat)) + 0.001] + pat, description="MicroStation style (approx)")
    def p3(p):
        v = getattr(p, "master", None) or getattr(p, "uor", None)
        try:
            return (float(v[0]), float(v[1]), float(v[2]))
        except Exception:
            return (float(v[0]), float(v[1]), 0.0)
    def elem_attribs(e):
        ch = e.common
        lvl = lvl_by_id.get(ch.level)
        color_idx, weight, style = ch.color_index, ch.line_weight, ch.line_style
        if lvl is not None:
            if color_idx is None or color_idx > 255: color_idx = lvl.color_index
            if weight is None or weight > 31: weight = lvl.line_weight
            if style is None or style > 7: style = lvl.line_style
        lname = _san_layer(lvl.name) if lvl is not None and lvl.name else "Level_%s" % (ch.level or 0)
        if lname not in d.layers:
            la = {"lineweight": max(0, min(int(weight or 0), 24)) * 5}
            rgb = _dgn_rgb(color_idx or 0, ct)
            if rgb: la["true_color"] = (rgb[0] << 16) + (rgb[1] << 8) + rgb[2]
            d.layers.add(lname, **la)
        at = {"layer": lname}
        rgb = _dgn_rgb(color_idx or 0, ct)
        if rgb: at["true_color"] = (rgb[0] << 16) + (rgb[1] << 8) + rgb[2]
        if weight: at["lineweight"] = max(0, min(int(weight), 24)) * 5
        if style and style in _DGN_LT: at["linetype"] = _DGN_LT[style][0]
        return at
    def poly(ms, pts, closed, at):
        if len(pts) < 2: return
        if any(abs(p[2]) > 1e-12 for p in pts):
            ms.add_polyline3d(pts, close=closed, dxfattribs=at)
        else:
            ms.add_lwpolyline([(p[0], p[1]) for p in pts], close=closed, dxfattribs=at)
    def decompose(tf, o):
        (a, b), (c, dd) = tf[0], tf[1]
        xs, ys = _m.hypot(a, b), _m.hypot(c, dd)
        if xs < 1e-12 or ys < 1e-12: return None
        if abs(a * c + b * dd) > 1e-6 * xs * ys: return None  # skewed
        return xs, ys, _m.degrees(_m.atan2(b, a)), o
    def emit(ents, model, ms, base=(0.0, 0.0, 0.0), tf2d=None, depth=0, n=[0]):
        for e in ents:
            n[0] += 1
            if n[0] > max_entities: raise ValueError("cadbig")
            t = e.dxftype(); dd = e.data
            _rep_add(rep, "read", t)
            try:
                if getattr(e.common, "dimension", None): _rep_add(rep, "notes", "DIMENSION_DATA_LOST")
            except Exception:
                pass
            try:
                at = elem_attribs(e)
                def off(p):
                    x, y, z = p3(p)
                    if tf2d is not None:
                        x, y = tf2d[0]*x + tf2d[1]*y + tf2d[4], tf2d[2]*x + tf2d[3]*y + tf2d[5]
                    return (x - base[0], y - base[1], z - base[2])
                if t == "LINE":
                    v = dd.vertices
                    ms.add_line(off(v[0]), off(v[1]), dxfattribs=at)
                elif t in ("LINE_STRING", "CURVE", "POINT_STRING"):
                    poly(ms, [off(p) for p in dd.vertices], False, at)
                elif t == "SHAPE":
                    poly(ms, [off(p) for p in dd.vertices], True, at)
                elif t in ("ELLIPSE", "ARC"):
                    c = off(dd.center)
                    a = dd.primary_axis_master or 0.0; b = dd.secondary_axis_master or 0.0
                    rot = _m.radians(dd.rotation_degrees or 0.0)
                    if a <= 0 or b <= 0: _rep_add(rep, "skipped", "DEGENERATE_CURVE"); continue
                    if b > a:  # DGN primary axis can be the minor one; DXF needs major first
                        a, b = b, a
                        rot += _m.pi / 2
                        pshift = _m.pi / 2  # params measured from the primary axis
                    else:
                        pshift = 0.0
                    if abs(a - b) < 1e-9 * max(a, b):
                        if t == "ELLIPSE":
                            ms.add_circle(c, a, dxfattribs=at)
                        else:
                            s = dd.start_angle_degrees or 0.0; sw = dd.sweep_angle_degrees or 360.0
                            ms.add_arc(c, a, s, s + sw, dxfattribs=at)
                    else:
                        major = (a * _m.cos(rot), a * _m.sin(rot), 0.0)
                        kw = {}
                        if t == "ARC":
                            kw["start_param"] = _m.radians(dd.start_angle_degrees or 0.0) + pshift
                            kw["end_param"] = _m.radians((dd.start_angle_degrees or 0.0) + (dd.sweep_angle_degrees or 360.0)) + pshift
                        ms.add_ellipse(c, major_axis=major, ratio=b / a, dxfattribs=at, **kw)
                elif t == "TEXT":
                    txt = dd.text or ""
                    if not txt.strip(): continue
                    h = dd.height_master or 1.0
                    fid = dd.font_id or 0
                    sname = "DGNF%s" % fid
                    if sname not in d.styles: d.styles.add(sname, font="txt.shx")
                    at2 = dict(at); at2["style"] = sname; at2["rotation"] = dd.rotation_degrees or 0.0
                    te = ms.add_text(txt, height=h, dxfattribs=at2)
                    te.set_placement(off(dd.origin))
                elif t == "CELL":
                    if depth < 8:
                        ctf = tuple(dd.transform) if dd.transform else None
                        o = p3(dd.origin) if dd.origin else (0.0, 0.0, 0.0)
                        comb = (ctf[0], ctf[1], ctf[2], ctf[3], ctf[4] + o[0], ctf[5] + o[1]) if ctf and len(ctf) >= 6 else None
                        if tf2d is not None and comb is not None:
                            comb = (tf2d[0]*comb[0] + tf2d[1]*comb[2], tf2d[0]*comb[1] + tf2d[1]*comb[3],
                                    tf2d[2]*comb[0] + tf2d[3]*comb[2], tf2d[2]*comb[1] + tf2d[3]*comb[3],
                                    tf2d[0]*comb[4] + tf2d[1]*comb[5] + tf2d[4], tf2d[2]*comb[4] + tf2d[3]*comb[5] + tf2d[5])
                        emit(list(model.children(e)), model, ms, base, comb, depth + 1, n)
                elif t == "SHARED_CELL_DEFINITION":
                    name = _san_layer(dd.name or "CELL")
                    if name not in d.blocks:
                        blk = d.blocks.new(name=name)
                        bo = p3(dd.origin) if dd.origin else (0.0, 0.0, 0.0)
                        emit(list(model.children(e)), model, blk, bo, None, depth + 1, n)
                elif t == "SHARED_CELL_INSTANCE":
                    name = _san_layer(dd.name or "CELL")
                    tfm = tuple(dd.transform) if dd.transform else None
                    o = p3(dd.origin) if dd.origin else (0.0, 0.0, 0.0)
                    dec = decompose(tfm, o) if tfm and len(tfm) >= 2 else None
                    if dec and name in d.blocks:
                        xs, ys, rot, oo = dec
                        at2 = dict(at); at2["xscale"] = xs; at2["yscale"] = ys; at2["rotation"] = rot
                        ms.add_blockref(name, (oo[0], oo[1], oo[2]), dxfattribs=at2)
                    else:  # skewed transform or missing definition: explode
                        exploded = False
                        if depth < 8:
                            for de in model.entities:
                                if de.dxftype() == "SHARED_CELL_DEFINITION" and _san_layer(de.data.name or "CELL") == name:
                                    comb = (tfm[0][0], tfm[0][1], tfm[1][0], tfm[1][1], o[0], o[1]) if tfm else None
                                    emit(list(model.children(de)), model, ms, base, comb, depth + 1, n)
                                    exploded = True
                                    break
                        if not exploded:  # definition lives in an external cell library: keep at least the anchor
                            ms.add_point((o[0], o[1], o[2]), dxfattribs=at)
                            _rep_add(rep, "skipped", "SHARED_CELL_EXT_DEF")
                elif t in ("COMPLEX_CHAIN", "COMPLEX_SHAPE", "TEXT_NODE"):
                    if depth < 8:
                        emit(list(model.children(e)), model, ms, base, tf2d, depth + 1, n)
                elif t == "BSPLINE_CURVE":
                    pts = []
                    for ch2 in model.children(e):
                        cd = ch2.data
                        cv = getattr(cd, "vertices", None) if cd else None
                        if cv: pts.extend(off(p) for p in cv)
                        else:
                            an = getattr(cd, "anchor", None) if cd else None
                            if an is not None: pts.append(off(an))
                    poly(ms, pts, False, at)
                else:  # element kinds ezdgn does not decode (hatch, multi-line, reference, ...): counted as skipped
                    _rep_add(rep, "skipped", t)
            except ValueError:
                raise
            except Exception:
                _rep_add(rep, "skipped", t + "_FAILED")
                continue
    total = [0]
    for model in doc.models:
        try:
            mu = (model.metadata.master_unit or "").lower()
            if mu in _DGN2INSUNITS and _DGN2INSUNITS[mu]:
                d.header["$INSUNITS"] = _DGN2INSUNITS[mu]
        except Exception:
            pass
        emit(list(model.entities), model, msp, (0.0, 0.0, 0.0), None, 0, total)
    if total[0] == 0: raise ValueError("cadempty")
    d.saveas(out)
    _write_report(out, rep)

def dgn_to_dxf(src, out):
    """DGN -> DXF. V8 via the high-fidelity writer; V7 via the GDAL feature path."""
    if _is_v8_dgn(src):
        dgnv8_to_dxf(src, out)
    else:
        feats = read_gis(src)
        rep = _new_report()
        for g, _p in feats:
            try: _rep_add(rep, "read", getattr(g, "geom_type", None) or "UNKNOWN")
            except Exception: pass
        _feats_to_dxf(feats, out, dxfversion="R2010")
        _write_report(out, rep)

_ACI2DGN = {0: 0, 1: 3, 2: 4, 3: 2, 4: 6, 5: 1, 6: 5, 7: 0}
def _dxf_to_dgn_impl(src, out, max_entities=300000):
    """DXF -> MicroStation DGN v7 via ezdgn's native writer (no ODA). Levels 1-63 (layer names
    are numbered, V7 has no named levels), colors mapped to the DGN palette, line weights scaled,
    text kept with height/rotation. 3D is flattened to 2D (V7 2D seed). V8 DGN writing does not
    exist in any free component; MicroStation opens V7 and can Save As V8."""
    import ezdgn, math as _m
    edoc = _open_dxf(src)
    rep = _new_report()
    d = ezdgn.new()
    ms = d.modelspace()
    lvlmap = {}
    def lvl(name):
        if name not in lvlmap: lvlmap[name] = (len(lvlmap) % 62) + 1
        return lvlmap[name]
    def dgn_color(e):
        tc = getattr(e.dxf, "true_color", None)
        pal = _dgn_palette()
        if tc is not None and pal:
            r, g, b = (tc >> 16) & 255, (tc >> 8) & 255, tc & 255
            best, bd = 0, 1e18
            for i, (pr, pg, pb) in enumerate(pal):
                dd = (pr - r) ** 2 + (pg - g) ** 2 + (pb - b) ** 2
                if dd < bd: best, bd = i, dd
            return best
        aci = getattr(e.dxf, "color", 256) or 256
        if aci in (256, 257): return 0
        return _ACI2DGN.get(aci, aci if 0 <= aci <= 255 else 0)
    def attrs(e):
        lw = getattr(e.dxf, "lineweight", 0) or 0
        w = max(0, min(31, int(round(lw / 5.0)))) if lw > 0 else 0
        return {"level": lvl(e.dxf.layer), "color": dgn_color(e), "line_weight": w}
    written = [0]
    def chunked_write(pts, closed, at):
        # V7 elements hold at most 101 vertices: chain 100-vertex segments (1-point overlap)
        if closed and len(pts) >= 3 and len(pts) <= 101:
            ms.add_shape(pts, dgnattribs=at)
            return
        if len(pts) <= 101:
            ms.add_line_string(pts, dgnattribs=at)
            return
        i = 0
        while i < len(pts) - 1:
            seg = pts[i:i + 101]
            if len(seg) >= 2: ms.add_line_string(seg, dgnattribs=at)
            i += 100
        if closed:
            ms.add_line_string([pts[-1], pts[0]], dgnattribs=at)
    n = 0
    def _safe_entities():
        it = iter(edoc.modelspace())
        while True:
            try: yield next(it)
            except StopIteration: return
            except Exception: continue  # entity failed to load (ACIS/proxy data): skip
    def zchk(*vals):
        for v in vals:
            try:
                if abs(float(v)) > 1e-9: _rep_add(rep, "notes", "Z_FLATTENED"); return
            except Exception:
                pass
    for e in _safe_entities():
        n += 1
        if n > max_entities: raise ValueError("cadbig")
        t = e.dxftype()
        _rep_add(rep, "read", t)
        try:
            if t == "LINE":
                s, en = e.dxf.start, e.dxf.end
                zchk(s.z, en.z)
                ms.add_line((s.x, s.y), (en.x, en.y), dgnattribs=attrs(e))
            elif t == "LWPOLYLINE":
                zchk(getattr(e.dxf, "elevation", 0.0) or 0.0)
                pts = [(p[0], p[1]) for p in e.get_points("xy")]
                if len(pts) >= 2: chunked_write(pts, e.closed, attrs(e))
            elif t == "POLYLINE":
                zchk(*[v.dxf.location.z for v in e.vertices])
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
                if len(pts) >= 2: chunked_write(pts, e.is_closed, attrs(e))
            elif t == "CIRCLE":
                zchk(e.dxf.center.z)
                ms.add_circle((e.dxf.center.x, e.dxf.center.y), e.dxf.radius, dgnattribs=attrs(e))
            elif t == "ARC":
                c = e.dxf.center
                zchk(c.z)
                sweep = (e.dxf.end_angle - e.dxf.start_angle) % 360.0 or 360.0
                ms.add_arc((c.x, c.y), e.dxf.radius, e.dxf.radius, start_angle=e.dxf.start_angle,
                           sweep_angle=sweep, dgnattribs=attrs(e))
            elif t == "ELLIPSE":
                c = e.dxf.center; mj = e.dxf.major_axis
                zchk(c.z)
                a = _m.hypot(mj[0], mj[1]); b = a * e.dxf.ratio
                rot = _m.degrees(_m.atan2(mj[1], mj[0]))
                sp, ep = e.dxf.start_param, e.dxf.end_param
                if abs((ep - sp) % (2 * _m.pi)) < 1e-6:
                    ms.add_ellipse((c.x, c.y), a, b, rotation=rot, dgnattribs=attrs(e))
                else:  # elliptical arc: approximate with a polyline
                    pts = []
                    for i in range(33):
                        tt = sp + (ep - sp) * i / 32
                        x, y = a * _m.cos(tt), b * _m.sin(tt)
                        rr = _m.radians(rot)
                        pts.append((c.x + x * _m.cos(rr) - y * _m.sin(rr), c.y + x * _m.sin(rr) + y * _m.cos(rr)))
                    ms.add_line_string(pts, dgnattribs=attrs(e))
            elif t == "POINT":
                p = e.dxf.location
                zchk(p.z)
                ms.add_line_string([(p.x, p.y), (p.x, p.y)], dgnattribs=attrs(e))  # v7 has no plain point: degenerate segment
            elif t == "SPLINE":
                try: pts = [(p[0], p[1]) for p in e.flattening(0.1)]
                except Exception: pts = [(p[0], p[1]) for p in e.control_points]
                if len(pts) >= 2: ms.add_line_string(pts, dgnattribs=attrs(e))
            elif t in ("TEXT", "MTEXT"):
                txt = e.dxf.text if t == "TEXT" else e.plain_text()
                if not str(txt).strip(): continue
                ins = e.dxf.insert
                zchk(ins.z)
                h = getattr(e.dxf, "height", 1.0) or 1.0
                rot = getattr(e.dxf, "rotation", 0.0) or 0.0
                ms.add_text(str(txt)[:255], (ins.x, ins.y), height=h, rotation=rot,
                            errors="replace", dgnattribs=attrs(e))
            elif t == "INSERT":
                for ve in e.virtual_entities():
                    # explode one level; recurse by re-dispatching on the virtual entity
                    try:
                        vt = ve.dxftype()
                        if vt == "LINE":
                            s, en = ve.dxf.start, ve.dxf.end
                            ms.add_line((s.x, s.y), (en.x, en.y), dgnattribs=attrs(ve))
                        elif vt in ("LWPOLYLINE", "POLYLINE"):
                            pts = ([(p[0], p[1]) for p in ve.get_points("xy")] if vt == "LWPOLYLINE"
                                   else [(v.dxf.location.x, v.dxf.location.y) for v in ve.vertices])
                            closed = ve.closed if vt == "LWPOLYLINE" else ve.is_closed
                            if len(pts) >= 2: chunked_write(pts, closed, attrs(ve))
                        else:
                            _rep_add(rep, "skipped", "IN_BLOCK_" + vt)
                    except Exception:
                        _rep_add(rep, "skipped", "IN_BLOCK_FAILED")
                        continue
            else:
                _rep_add(rep, "skipped", t)
        except Exception:
            _rep_add(rep, "skipped", t + "_FAILED")
            continue
    if len(ms) == 0: raise ValueError("cadempty")
    d.saveas(out)
    _write_report(out, rep)
    if not os.path.exists(out) or os.path.getsize(out) < 100: raise ValueError("cadfail")

def dwg_to_dgn(src, out):
    """DWG -> DXF (LibreDWG) -> DGN v7."""
    tmp = os.path.join(os.path.dirname(out), "t_dgn.dxf")
    dwg_to_dxf(src, tmp)
    dxf_to_dgn(tmp, out)

def dgn_to_dgn(src, out):
    """DGN V8 -> DGN v7 (MicroStation opens v7 and can Save As V8). V7 input is copied as-is."""
    import shutil as _sh
    if _is_v8_dgn(src):
        tmp = os.path.join(os.path.dirname(out), "t_v87.dxf")
        dgnv8_to_dxf(src, tmp)
        dxf_to_dgn(tmp, out)
        _merge_report_files(tmp + ".report.json", out)
    else:
        _sh.copyfile(src, out)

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

def ifc_to_features(src):
    """IFC footprints -> ([(geom, props)], crs string or None)."""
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
    return feats, (crs if conv and crs else None)

def ifc_to_geojson(src, out):
    feats, crs = ifc_to_features(src)
    features_to_geojson_crs(feats, out, {"name": crs} if crs else None)

def ifc_to_gis(src, out, fmt):
    feats, crs = ifc_to_features(src)
    features_to_gis(feats, out, fmt, crs)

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


def dxf_to_dgn(src, out, max_entities=300000):
    try:
        _dxf_to_dgn_impl(src, out, max_entities)
    except ValueError:
        raise
    except Exception as ex:
        raise ValueError("dbg:" + type(ex).__name__)

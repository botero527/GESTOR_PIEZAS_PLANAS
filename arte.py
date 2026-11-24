"""
Arte automático de la pieza (banda negra + degradé + cajetín).

Réplica de la lógica de `macro_natalia/crear_arte_acad.py` (la que usa hoy la app
de artes), adaptada a Piezas Planas:

- Contorno del arte: TECOFLEX si la pieza tiene tecoflex (lo mismo que la casilla
  "Compensar 3 mm" de la app de artes), si no PERIMETRO. Con notch, ese contorno
  con el notch recortado (solo sale el arte con notch).
- PHANTOM: 1 polilínea cerrada = banda sin degradé; 2 = banda + degradé entre las dos.
- Capas (colores forzados): PLANES 8, K2 3, K 5, K3 1.
    K2 = anillo de 0.5 mm entre el contorno y su offset de 0.5 hacia adentro.
    K  = banda entre ese offset de 0.5 y el PHANTOM de afuera.
    K3 = pepas: bloque "25" cada ~3 mm sobre el PHANTOM de afuera corrido 2.5 mm
         hacia adentro, con las pepas grandes hacia la banda.
- Cajetín: se inserta `LAYERS Y CAJETINES 1.dwg`, se deja solo CAJETIN 1 + LOGO1,
  se centra sobre la pieza, se llenan los textos y se consolida en CAJETIN1.
- El archivo sale aparte: ARTE<base><pieza>.dwg (DWG, como la app de artes).

Mejoras sobre el macro original:
- El sentido del degradé se calcula: el camino se deja antihorario antes del
  DIVIDE (antes se preguntaba con una ventana y se invertía a mano con REVERSE).
- Sin esperas fijas: después del DIVIDE se cuenta que estén todas las pepas.
- Sin logo en el plano, el arte va sin logo (antes LOGO1 quedaba suelto por fuera
  de la pieza, donde se insertó) y sale un aviso.

La parte de geometría (arriba) es pura, sin COM, y tiene pruebas en tests/test_arte.py.
"""
import datetime
import math
import os
import re
import time

TOL = 1e-6

# ── Parámetros del arte (los mismos de crear_arte_acad.py) ─────────────────
OFFSET_PERIM = 0.5      # ancho de la franja K2
OFFSET_BN_DEG = 2.5     # camino de las pepas: PHANTOM de afuera, 2.5 mm hacia adentro
DIVISOR_DEG = 3.0       # una pepa cada ~3 mm
GAP_BLOQUE_25 = 5.0     # el bloque "25" está hecho para ~5 mm entre los dos PHANTOM
RADIO_MIN = 15.0        # radios menores en el PERIMETRO = aviso (no frena)

BLOQUE_25 = "25"
LAYER_PLANES, LAYER_K2, LAYER_K, LAYER_K3 = "PLANES", "K2", "K", "K3"
COLORES_ARTE = {LAYER_PLANES: 8, LAYER_K2: 3, LAYER_K: 5, LAYER_K3: 1}
LAYER_CAJETIN = "CAJETIN1"

ALIAS_PHANTOM = {"PHANTOM", "BANDA NEGRA", "BANDANEGRA", "BN"}
PATRON_LOGO = ("LOGO", "TRAZABILIDAD")

_CAJETIN_RED = (r"\\192.168.2.37\ingenieria\PRODUCCION\AGP PLANOS TECNICOS\Users"
                r"\ANDRES ING\LAYERS Y CAJETINES 1.dwg")

CAMPOS_CAJETIN = ["DIBUJO", "VEHICULO", "MODELO", "COD PLANO", "NAGS", "VERSION", "PIEZA",
                  "VITRO", "MALLA", "FECHA", "REVISADO", "MEDIDAS", "VISTA", "ESCALA"]
DEFAULTS_CAJETIN = {"REVISADO": "Santiago P.", "MEDIDAS": "Milimetros", "VISTA": "Interna",
                    "ESCALA": "1:1"}


class ArteError(ValueError):
    """El dibujo no sirve para crear el arte (mensaje para el usuario)."""


def es_layer_phantom(nombre):
    n = (nombre or "").strip().upper()
    return n in ALIAS_PHANTOM or n.startswith("PHANTOM")


def es_layer_logo(nombre):
    n = (nombre or "").strip().upper()
    return "OEM" not in n and any(p in n for p in PATRON_LOGO)


def ruta_cajetin():
    """Ruta del DWG de cajetines: AGP_CAJETIN si está, si no la de red (la misma
    de la app de artes), si no una copia junto a la app."""
    ruta = os.environ.get("AGP_CAJETIN") or _CAJETIN_RED
    if os.path.isfile(ruta):
        return ruta
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "LAYERS Y CAJETINES 1.dwg")
    return local if os.path.isfile(local) else None


# ── Geometría pura (polilíneas como [(x, y, bulge), ...]) ──────────────────

def _arco(p1, p2, b):
    """Centro, radio (con signo) y ángulo barrido de un tramo con bulge b != 0."""
    c = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
    theta = 4.0 * math.atan(b)
    r = c / (2.0 * math.sin(theta / 2.0))
    d = r * math.cos(theta / 2.0)
    ux, uy = (p2[0] - p1[0]) / c, (p2[1] - p1[1]) / c
    cx = (p1[0] + p2[0]) / 2.0 - uy * d
    cy = (p1[1] + p2[1]) / 2.0 + ux * d
    return (cx, cy), r, theta


def _tramos(verts):
    """Por cada tramo de la polilínea cerrada: (p1, p2, bulge, largo)."""
    n = len(verts)
    out = []
    for i in range(n):
        x1, y1, b = verts[i]
        x2, y2, _ = verts[(i + 1) % n]
        c = math.hypot(x2 - x1, y2 - y1)
        if c < TOL:
            continue
        if abs(b) > TOL:
            _, r, theta = _arco((x1, y1), (x2, y2), b)
            largo = abs(r * theta)
        else:
            largo = c
        out.append(((x1, y1), (x2, y2), b, largo))
    return out


def largo(verts):
    return sum(t[3] for t in _tramos(verts))


def area(verts):
    """Área con signo (positiva = antihoraria), contando los arcos."""
    total = 0.0
    n = len(verts)
    for i in range(n):
        x1, y1, b = verts[i]
        x2, y2, _ = verts[(i + 1) % n]
        total += x1 * y2 - x2 * y1
        if abs(b) > TOL:
            c = math.hypot(x2 - x1, y2 - y1)
            ang = 4 * math.atan(b)
            radio = c / (2 * math.sin(ang / 2))
            total += radio * radio * (ang - math.sin(ang))
    return total / 2


def invertir(verts):
    """La misma polilínea cerrada recorrida al revés."""
    n = len(verts)
    return [(verts[n - 1 - j][0], verts[n - 1 - j][1], -verts[(n - 2 - j) % n][2]) for j in range(n)]


def _punto_en_tramo(p1, p2, b, s):
    """Punto y ángulo de la tangente (sentido de avance) a distancia s del inicio del tramo."""
    if abs(b) <= TOL:
        c = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        t = s / c
        return (p1[0] + (p2[0] - p1[0]) * t, p1[1] + (p2[1] - p1[1]) * t), math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    (cx, cy), r, theta = _arco(p1, p2, b)
    a0 = math.atan2(p1[1] - cy, p1[0] - cx)
    phi = a0 + math.copysign(s / abs(r), theta)
    rr = abs(r)
    pos = (cx + rr * math.cos(phi), cy + rr * math.sin(phi))
    tang = phi + (math.pi / 2 if theta > 0 else -math.pi / 2)
    return pos, tang


def puntos_equidistantes(verts, n):
    """n puntos repartidos parejo sobre la polilínea cerrada (como DIVIDE, pero
    también en el punto de arranque): [(x, y, angulo_tangente), ...]."""
    tramos = _tramos(verts)
    total = sum(t[3] for t in tramos)
    out = []
    i, acumulado = 0, 0.0
    for k in range(n):
        s = k * total / n
        while i < len(tramos) - 1 and acumulado + tramos[i][3] < s:
            acumulado += tramos[i][3]
            i += 1
        p1, p2, b, l = tramos[i]
        pos, ang = _punto_en_tramo(p1, p2, b, min(max(s - acumulado, 0.0), l))
        out.append((pos[0], pos[1], ang))
    return out


def pepas_degrade(camino):
    """Modelo de lo que hace el DIVIDE del degradé (lo usan las pruebas):
    inserciones del bloque "25" sobre el camino, [(x, y, rotación)].

    El bloque tiene las pepas grandes en su -Y local y DIVIDE lo alinea con la
    tangente. Recorriendo el camino en sentido antihorario, el -Y local queda
    hacia afuera, o sea hacia la banda K: por eso el camino va siempre
    antihorario (si viene horario se invierte)."""
    if area(camino) < 0:
        camino = invertir(camino)
    n = int(round(largo(camino) / DIVISOR_DEG))
    return puntos_equidistantes(camino, n) if n > 0 else []


def muestrear(verts, paso=2.0):
    """Puntos sobre la polilínea cada ~paso mm (para validar posiciones)."""
    pts = []
    for p1, p2, b, l in _tramos(verts):
        k = max(1, int(math.ceil(l / paso)))
        for j in range(k):
            pts.append(_punto_en_tramo(p1, p2, b, l * j / k)[0])
    return pts


def _dentro(pt, poligono):
    x, y = pt
    dentro = False
    n = len(poligono)
    for i in range(n):
        x1, y1 = poligono[i]
        x2, y2 = poligono[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            if x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                dentro = not dentro
    return dentro


def _dist_punto_segmento(p, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    wx, wy = p[0] - a[0], p[1] - a[1]
    l2 = vx * vx + vy * vy
    t = 0.0 if l2 < TOL else max(0.0, min(1.0, (wx * vx + wy * vy) / l2))
    return math.hypot(wx - t * vx, wy - t * vy)


def distancia_minima(verts_a, verts_b, paso=1.0, celda=10.0):
    """Distancia mínima entre dos polilíneas cerradas: puntos de A cada `paso`
    contra los segmentos finos de B, buscando solo en las celdas vecinas de una
    grilla (comparar todo contra todo eran millones de cuentas en Python)."""
    pb = muestrear(verts_b, 0.5)
    grilla = {}
    for i in range(len(pb)):
        a, b = pb[i], pb[(i + 1) % len(pb)]
        for gx in range(int(math.floor(min(a[0], b[0]) / celda)), int(math.floor(max(a[0], b[0]) / celda)) + 1):
            for gy in range(int(math.floor(min(a[1], b[1]) / celda)), int(math.floor(max(a[1], b[1]) / celda)) + 1):
                grilla.setdefault((gx, gy), []).append((a, b))
    mejor = float("inf")
    for p in muestrear(verts_a, paso):
        cx, cy = int(math.floor(p[0] / celda)), int(math.floor(p[1] / celda))
        k = 0
        while True:
            for gx in range(cx - k, cx + k + 1):
                for gy in range(cy - k, cy + k + 1):
                    if max(abs(gx - cx), abs(gy - cy)) != k:
                        continue
                    for a, b in grilla.get((gx, gy), ()):
                        d = _dist_punto_segmento(p, a, b)
                        if d < mejor:
                            mejor = d
            # lo que esté más allá del anillo k queda a más de k*celda: ya no puede mejorar
            if k * celda >= mejor or k > 400:
                break
            k += 1
    return mejor


def radios_menores(verts, radio_min=RADIO_MIN):
    """Radios de los arcos de la polilínea que quedan por debajo de radio_min."""
    malos = []
    for p1, p2, b, _ in _tramos(verts):
        if abs(b) > TOL:
            _, r, _ = _arco(p1, p2, b)
            if abs(r) < radio_min:
                malos.append(round(abs(r), 3))
    return sorted(set(malos))


def validar_phantoms(contorno, phantoms):
    """Revisa que los PHANTOM sirvan para el arte y dice cómo va: {"afuera",
    "adentro" (índices en `phantoms`, adentro None si es uno solo), "degrade",
    "gap", "avisos"}. Frena con ArteError si algo no cuadra."""
    if not phantoms:
        raise ArteError("No hay PHANTOM para crear el arte.")
    if len(phantoms) > 2:
        raise ArteError(
            f"El layer PHANTOM tiene {len(phantoms)} polilíneas: el arte usa 1 (banda) o 2 "
            "(banda + degradé). Deja solo esas en el dibujo."
        )
    orden = sorted(range(len(phantoms)), key=lambda i: abs(area(phantoms[i])), reverse=True)
    afuera = orden[0]
    adentro = orden[1] if len(orden) > 1 else None
    poli_contorno = muestrear(contorno, 1.0)
    avisos = []

    # Si no se cruzan (distancia > 0) basta revisar unos pocos puntos para saber
    # si están adentro; los cruces los agarra la distancia mínima.
    ph = phantoms[afuera]
    if not all(_dentro(p, poli_contorno) for p in muestrear(ph, 50.0)):
        raise ArteError("El PHANTOM se sale del borde de la pieza: debe quedar todo por dentro del contorno.")
    margen = distancia_minima(ph, contorno)
    if margen <= OFFSET_PERIM + 0.05:
        raise ArteError(
            f"El PHANTOM queda a {margen:.2f} mm del borde: tiene que estar a más de "
            f"{OFFSET_PERIM} mm (la franja K2) para que quepa la banda."
        )

    gap = None
    if adentro is not None:
        poli_afuera = muestrear(ph, 1.0)
        gap = distancia_minima(phantoms[adentro], ph)
        if gap < 0.05 or not all(_dentro(p, poli_afuera) for p in muestrear(phantoms[adentro], 50.0)):
            raise ArteError("Los dos PHANTOM se cruzan: el de adentro debe quedar todo dentro del de afuera.")
        if abs(gap - GAP_BLOQUE_25) > 0.5:
            avisos.append(
                f"Entre los dos PHANTOM hay {gap:.2f} mm; el bloque de pepas \"25\" está hecho "
                f"para ~{GAP_BLOQUE_25:g} mm. Revisa el degradé en el arte."
            )
    return {"afuera": afuera, "adentro": adentro, "degrade": adentro is not None,
            "gap": gap, "margen": margen, "avisos": avisos}


# ── Cajetín ──────────────────────────────────────────────────────────────────

def valores_cajetin(valores, codigo_vehiculo, version, tipo_pieza, tipo_pieza_par=None, hoy=None):
    """Completa lo que falte del cajetín con lo que ya se sabe de la pieza
    (mismas reglas del cajetín de la app de artes). Lo que el usuario escribió
    no se toca."""
    v = {k: str((valores or {}).get(k) or "").strip() for k in CAMPOS_CAJETIN}
    pieza = f"{tipo_pieza} / {tipo_pieza_par}" if tipo_pieza_par else tipo_pieza
    sugeridos = {
        "NAGS": codigo_vehiculo,
        "VERSION": version,
        "PIEZA": pieza,
        "COD PLANO": " ".join(x for x in (codigo_vehiculo, version, tipo_pieza) if x)
                     + (f"-{tipo_pieza_par}" if tipo_pieza_par else ""),
        "FECHA": (hoy or datetime.date.today()).strftime("%d.%m.%Y"),
        **DEFAULTS_CAJETIN,
    }
    m = re.search(r"\b(19|20)\d{2}\b", v["VEHICULO"])
    if m:
        sugeridos["MODELO"] = m.group(0)
    for k, s in sugeridos.items():
        if not v.get(k):
            v[k] = s
    return v


# ── AutoCAD (COM) ───────────────────────────────────────────────────────────
# Se importa lo de COM aquí abajo para que la geometría se pueda probar sin AutoCAD.

def crear_arte(acad, original_path, destino, h_contorno, h_phantoms, h_logos,
               contorno_queda_en_perimetro, valores, log=None, h_gunport=()):
    """Crea el arte en una copia del DWG original (ya guardado) y lo guarda en
    `destino` (.dwg). h_*: Handles del contorno del arte, los PHANTOM (afuera
    primero) y lo del logo del plano. Devuelve un dict con el detalle."""
    import pythoncom
    import win32com.client
    import lites_processor as lp

    log = log or (lambda m: None)
    t0 = time.time()
    caj = ruta_cajetin()
    if not caj:
        raise ArteError("No se encontró el DWG de cajetines (LAYERS Y CAJETINES 1.dwg) en la red.")

    def pt(x, y):
        return win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(x), float(y), 0.0])

    def capa(doc, nombre):
        try:
            lyr = doc.Layers.Item(nombre)
        except Exception:
            lyr = doc.Layers.Add(nombre)
        if nombre.upper() in COLORES_ARTE:
            lyr.color = COLORES_ARTE[nombre.upper()]
        return lyr

    def bbox(ents):
        xs, ys = [], []
        for e in ents:
            try:
                lo, hi = e.GetBoundingBox()
                xs += [lo[0], hi[0]]; ys += [lo[1], hi[1]]
            except Exception:
                pass
        return (min(xs), min(ys), max(xs), max(ys)) if xs else None

    def centro(ents):
        b = bbox(ents)
        return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) if b else None

    def mover(ents, dx, dy):
        for e in ents:
            try:
                e.Move(pt(0, 0), pt(dx, dy))
            except Exception:
                pass

    def hatch(doc, afuera, adentro, layer):
        h = doc.ModelSpace.AddHatch(0, "SOLID", True)
        h.AppendOuterLoop(win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, [afuera]))
        h.AppendInnerLoop(win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, [adentro]))
        h.Evaluate()
        h.Layer = layer
        h.color = 256
        return h

    detalle = {"avisos": [], "tiempos": {}}
    t_paso = [time.time()]

    def marca(paso):
        """Tiempo de cada paso (queda en el detalle, para ver dónde se demora)."""
        ahora = time.time()
        detalle["tiempos"][paso] = round(ahora - t_paso[0], 2)
        t_paso[0] = ahora
        log(f"arte: {paso} {detalle['tiempos'][paso]}s")

    doc, temp_path = lp._abrir_copia_temporal(acad, original_path)
    marca("abrir")
    try:
        # 1. Solo lo que usa el arte: contorno, PHANTOM y logo del plano.
        conservar = {h_contorno, *h_phantoms, *h_logos, *h_gunport}
        for e in lp._enumerar_msp_seguro(doc):
            try:
                if e.Handle not in conservar:
                    e.Delete()
            except Exception:
                pass
        contorno = doc.HandleToObject(h_contorno)
        phantoms = [doc.HandleToObject(h) for h in h_phantoms]
        logos_plano = [doc.HandleToObject(h) for h in h_logos]
        for e in [contorno, *phantoms]:
            e.ConstantWidth = 0.0
        contorno.Layer = capa(doc, "PERIMETRO").Name
        for nombre in COLORES_ARTE:
            capa(doc, nombre)
        marca("limpiar")

        # 2. Cajetín: insertar el DWG de cajetines, explotarlo y dejar solo CAJETIN 1
        #    y LOGO1 (igual que la app de artes). La app de artes además explota un
        #    segundo nivel, pero nada de eso sobrevive a la limpieza (el marco
        #    "CAJETIN 03" queda como bloque igual): se omite y se ahorran ~15 s de
        #    llamadas COM borrando 144 entidades de muestra.
        ref = doc.ModelSpace.InsertBlock(pt(0, 0), caj, 1.0, 1.0, 1.0, 0.0)
        nuevos = list(ref.Explode())
        ref.Delete()
        cajetin, logo1 = [], []
        for e in nuevos:
            try:
                ly = e.Layer.upper()
            except Exception:
                continue
            if "CAJETIN 1" in ly:
                cajetin.append(e)
            elif "LOGO1" in ly:
                logo1.append(e)
            else:
                try:
                    e.Delete()
                except Exception:
                    pass
                continue
            try:
                if e.color == 0:  # ByBlock -> ByLayer
                    e.color = 256
            except Exception:
                pass
        if not cajetin:
            raise ArteError("El DWG de cajetines no trae el layer CAJETIN 1.")
        try:
            doc.Blocks.Item(BLOQUE_25)
        except Exception:
            raise ArteError('El DWG de cajetines no trae el bloque "25" de las pepas del degradé.')
        marca("insertar_cajetin")

        # 3. Logo: LOGO1 va donde estaba el logo del plano; sin logo en el plano,
        #    el arte va sin logo (se borra LOGO1) y solo queda el aviso.
        c_pieza = centro([contorno])
        c_caj = centro(cajetin)
        mover(cajetin, c_pieza[0] - c_caj[0], c_pieza[1] - c_caj[1])
        if logo1 and logos_plano:
            c_logo, c_l1 = centro(logos_plano), centro(logo1)
            mover(logo1, c_logo[0] - c_l1[0], c_logo[1] - c_l1[1])
            for e in logos_plano:
                e.Delete()
        else:
            for e in logo1:
                e.Delete()
            if not logos_plano:
                detalle["avisos"].append("El plano no trae LOGO: el arte va sin logo.")
        b_ph = bbox([phantoms[-1]])
        b_caj = bbox(cajetin)
        if b_ph and b_caj and not (b_ph[0] <= b_caj[0] and b_ph[1] <= b_caj[1]
                                   and b_caj[2] <= b_ph[2] and b_caj[3] <= b_ph[3]):
            detalle["avisos"].append("El cajetín no cabe dentro del área libre de la pieza: revísalo en el arte.")

        marca("cajetin")

        # 4. Textos del cajetín y consolidar CAJETIN 1$* -> CAJETIN1 (sobre la
        #    lista del cajetín: recorrer el dibujo con las pepas ya puestas es lento).
        capa(doc, LAYER_CAJETIN)
        escritos = 0
        for e in cajetin:
            try:
                ly = e.Layer.upper()
                if ly.startswith("CAJETIN 1$") and e.ObjectName in ("AcDbText", "AcDbMText"):
                    campo = ly[len("CAJETIN 1$"):].rsplit(" ", 1)[0]
                    if (valores or {}).get(campo):
                        e.TextString = valores[campo]
                        escritos += 1
                e.Layer = LAYER_CAJETIN
            except Exception:
                pass
        detalle["textos_cajetin"] = escritos
        for campo in ("DIBUJO", "VEHICULO", "VITRO", "MALLA"):
            if not (valores or {}).get(campo):
                detalle["avisos"].append(f"Cajetín: {campo} quedó vacío (sigue el texto de la plantilla).")
        marca("textos")

        # 5. K2 y K: offset de 0.5 del contorno y las dos bandas.
        off_perim = lp._offset_entity(contorno, -OFFSET_PERIM)[0]
        off_perim.Layer = LAYER_PLANES
        hk2 = hatch(doc, contorno, off_perim, LAYER_K2)
        hk = hatch(doc, off_perim, phantoms[0], LAYER_K)
        detalle["area_k2"] = hk2.Area
        detalle["area_k"] = hk.Area
        marca("bandas")

        # 6. Degradé (solo con 2 PHANTOM): bloque "25" a lo largo del PHANTOM de
        #    afuera corrido 2.5 mm adentro. Un solo DIVIDE (como la app de artes, es
        #    ~100 veces más rápido que insertar pepa por pepa por COM), pero con el
        #    camino puesto antes en sentido antihorario: así el bloque queda con las
        #    pepas grandes hacia la banda, sin tener que preguntar ni invertir.
        n_pepas = 0
        if len(phantoms) > 1:
            camino = lp._offset_entity(phantoms[0], -OFFSET_BN_DEG)[0]
            camino.Layer = LAYER_PLANES
            verts = lp._vertices(camino)
            if area(verts) < 0:
                verts = invertir(verts)
                camino.Coordinates = win32com.client.VARIANT(
                    pythoncom.VT_ARRAY | pythoncom.VT_R8, [c for x, y, _ in verts for c in (x, y)])
                for k, (_, _, b) in enumerate(verts):
                    camino.SetBulge(k, b)
            n_pepas = int(round(largo(verts) / DIVISOR_DEG))
            doc.ActiveLayer = doc.Layers.Item(LAYER_K3)
            antes_n = doc.ModelSpace.Count
            # SendCommand va al dibujo ACTIVO: si el usuario hizo clic en otro, el
            # DIVIDE caería en su dibujo. Solo se manda si el activo es esta copia.
            for _ in range(5):
                try:
                    doc.Activate()
                    if acad.ActiveDocument.FullName.lower() == doc.FullName.lower():
                        break
                except Exception:
                    pass
                time.sleep(0.3)
            else:
                raise RuntimeError("AutoCAD no dejó activar la copia del arte para el degradé (¿otro dibujo en uso?).")
            lp._retry_com(lambda: doc.SendCommand(
                f'_.DIVIDE\n(handent "{camino.Handle}")\n_B\n{BLOQUE_25}\n_Y\n{n_pepas}\n'))
            puestas = 0
            for _ in range(150):  # AutoCAD casi siempre termina antes de volver; esto es por si acaso
                try:
                    puestas = doc.ModelSpace.Count - antes_n
                    if puestas >= n_pepas:
                        break
                except Exception:
                    pass
                time.sleep(0.1)
            doc.ActiveLayer = doc.Layers.Item("0")
            if puestas != n_pepas:
                raise RuntimeError(f"El degradé quedó incompleto: {puestas} de {n_pepas} pepas.")
            # Orden de dibujo: el degradé va DEBAJO del azul (la pepa grande que pisa la
            # banda queda tapada). Es el DRAWORDER "Delante" de la banda K, vía SORTENTS.
            dic = doc.ModelSpace.GetExtensionDictionary()
            try:
                orden = dic.GetObject("ACAD_SORTENTS")
            except Exception:
                orden = dic.AddObject("ACAD_SORTENTS", "AcDbSortentsTable")
            orden.MoveToTop(win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, [hk]))
        detalle["pepas"] = n_pepas
        marca("degrade")

        # 7. Geometría original a PLANES. Con tecoflex el contorno queda en
        #    PERIMETRO (como "Compensar" en la app de artes); si no, a PLANES.
        for e in phantoms:
            e.Layer = LAYER_PLANES
        # Gunport: el hueco (base B) va en el arte como referencia, en PLANES.
        for h in h_gunport:
            g = doc.HandleToObject(h)
            g.Layer = LAYER_PLANES
            g.color = 256
        if not contorno_queda_en_perimetro:
            contorno.Layer = LAYER_PLANES

        # 8. Purgar y guardar (DWG).
        lp._purgar_dibujo(doc)
        destino = str(destino).replace("/", "\\")
        if os.path.exists(destino):
            try:
                os.remove(destino)
            except Exception:
                raise RuntimeError(f"No se pudo reemplazar {os.path.basename(destino)}: ¿está abierto en AutoCAD?")
        lp._retry_com(lambda: doc.SaveAs(destino))
        marca("guardar")
    finally:
        try:
            lp._retry_com(lambda: doc.Close(False))
        except Exception:
            pass
        try:
            os.remove(temp_path)
        except Exception:
            pass
    detalle["segundos"] = round(time.time() - t0, 1)
    return detalle

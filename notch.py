"""Geometría del notch, en Python puro (sin AutoCAD) para poder probarla sola.

El dibujo trae un layer NOTCH con una polilínea ABIERTA pegada al
PERIMETRO: sus dos puntas caen sobre el borde y el resto entra al vidrio.
Para una fuente dada (PERIMETRO, TECOFLEX, OFFSET...) se arma la "fuente con
notch", igual que se haría a mano en AutoCAD:

    1. Las dos patas del notch (primer y último tramo, rectos) cruzan un
       mismo tramo RECTO de la fuente: se corta lo que sobresale del notch
       y el tramo de la fuente que queda entre las dos patas (TRIM).
    2. En cada unión pata-borde se pone un fillet de radio 3 (FILLET).
    3. Todo queda en una sola polilínea cerrada (JOIN).

Las polilíneas se manejan como listas de (x, y, bulge): el bulge del vértice
i describe el tramo i -> i+1 (0 = recto; tan(ángulo/4) = arco, positivo
antihorario), igual que en AutoCAD.
"""
import math

RADIO_FILLET = 3.0
TOL = 1e-6


class NotchError(ValueError):
    """El notch no se puede aplicar a esta fuente (mensaje para el usuario)."""


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _norma(v):
    return math.hypot(v[0], v[1])


def _unit(v):
    n = _norma(v)
    return (v[0] / n, v[1] / n)


def _cruz(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _punto(p, v, d):
    return (p[0] + v[0] * d, p[1] + v[1] * d)


def _cruce_segmentos(p, p2, q, q2, extra_p=0.0):
    """Cruce del segmento p->p2 (alargado `extra_p` antes de p) con q->q2.
    Devuelve (punto, t_en_q) o None. t_en_q va de 0 (q) a 1 (q2)."""
    r = _sub(p2, p)
    s = _sub(q2, q)
    den = _cruz(r, s)
    if abs(den) < 1e-12:
        return None
    qp = _sub(q, p)
    t = _cruz(qp, s) / den
    u = _cruz(qp, r) / den
    largo = _norma(r)
    t_min = -extra_p / largo if largo else 0.0
    if t_min - TOL <= t <= 1 + TOL and -TOL <= u <= 1 + TOL:
        return (_punto(p, r, t), u)
    return None


def _invertir(verts):
    """Misma polilínea abierta recorrida al revés (los bulges cambian de tramo y de signo)."""
    n = len(verts)
    out = []
    for i in range(n):
        x, y, _ = verts[n - 1 - i]
        b = -verts[n - 2 - i][2] if i < n - 1 else 0.0
        out.append((x, y, b))
    return out


def _fillet(esquina, hacia_a, hacia_b, r):
    """Fillet de radio r en la esquina entre las semirrectas esquina->hacia_a
    (de donde se viene) y esquina->hacia_b (a donde se va). Devuelve
    (tangente_a, tangente_b, bulge, distancia)."""
    u = _unit(_sub(hacia_a, esquina))
    w = _unit(_sub(hacia_b, esquina))
    cos_t = max(-1.0, min(1.0, u[0] * w[0] + u[1] * w[1]))
    theta = math.acos(cos_t)
    if theta < 1e-6 or abs(theta - math.pi) < 1e-6:
        raise NotchError("El notch está alineado con el borde: no se puede redondear la unión.")
    d = r / math.tan(theta / 2)
    giro = _cruz((-u[0], -u[1]), w)
    bulge = math.tan((math.pi - theta) / 4) * (1 if giro > 0 else -1)
    return _punto(esquina, u, d), _punto(esquina, w, d), bulge, d


def fuente_con_notch(fuente, notch, radio=RADIO_FILLET, nombre_fuente="la fuente"):
    """fuente: polilínea cerrada [(x, y, bulge), ...]. notch: polilínea abierta.
    Devuelve los vértices de la polilínea cerrada con el notch aplicado."""
    if len(notch) < 3:
        raise NotchError("El notch debe tener al menos 3 vértices (dos patas y un fondo).")
    if abs(notch[0][2]) > TOL or abs(notch[-2][2]) > TOL:
        raise NotchError("Las patas del notch (primer y último tramo) deben ser rectas.")

    m = len(fuente)

    def cruces_de(pata_ext, pata_int):
        hallados = []
        for j in range(m):
            a, b = fuente[j][:2], fuente[(j + 1) % m][:2]
            hit = _cruce_segmentos(pata_ext, pata_int, a, b, extra_p=0.05)
            if hit:
                hallados.append((j, hit[0], hit[1]))
        return hallados

    def unico(hallados, cual):
        if not hallados:
            raise NotchError(
                f"El notch no alcanza a cruzar {nombre_fuente} ({cual}). Revisa que el notch "
                "esté pegado al PERIMETRO y sea más profundo que el offset de la fuente."
            )
        # Una pata que pasa justo por un vértice cuenta dos veces (dos tramos); se queda una.
        distintos = {(round(h[1][0], 4), round(h[1][1], 4)) for h in hallados}
        if len(distintos) > 1:
            raise NotchError(f"La {cual} del notch cruza {nombre_fuente} en más de un punto.")
        return hallados[0]

    j1, p1, t1 = unico(cruces_de(notch[0][:2], notch[1][:2]), "pata inicial")
    j2, p2, t2 = unico(cruces_de(notch[-1][:2], notch[-2][:2]), "pata final")
    if j1 != j2:
        raise NotchError(f"Las dos patas del notch caen en tramos distintos de {nombre_fuente}.")
    if abs(fuente[j1][2]) > TOL:
        raise NotchError(
            f"El notch cae sobre un borde curvo de {nombre_fuente}. Por ahora solo se "
            "soporta el notch sobre un tramo recto."
        )
    if t1 > t2:
        notch = _invertir(notch)
        p1, p2, t1, t2 = p2, p1, t2, t1
    if t2 - t1 < TOL:
        raise NotchError("Las dos patas del notch caen en el mismo punto del borde.")

    a = fuente[j1][:2]
    b = fuente[(j1 + 1) % m][:2]
    n1 = notch[1][:2]
    nk1 = notch[-2][:2]

    te1, tl1, bul1, d1 = _fillet(p1, a, n1, radio)
    tl2, te2, bul2, d2 = _fillet(p2, nk1, b, radio)
    if d1 > _norma(_sub(p1, a)) + TOL or d2 > _norma(_sub(b, p2)) + TOL:
        raise NotchError(f"El tramo de {nombre_fuente} donde cae el notch es muy corto para el fillet de radio {radio:g}.")
    if d1 > _norma(_sub(n1, p1)) + TOL or d2 > _norma(_sub(nk1, p2)) + TOL:
        raise NotchError(f"Las patas del notch son muy cortas dentro de {nombre_fuente} para el fillet de radio {radio:g}.")

    nuevo = [tuple(v) for v in fuente[: j1 + 1]]
    nuevo.append((te1[0], te1[1], bul1))
    nuevo.append((tl1[0], tl1[1], 0.0))
    # Fondo del notch: vértices interiores con sus bulges; el último tramo (pata final) es recto.
    for i in range(1, len(notch) - 1):
        x, y, bul = notch[i]
        nuevo.append((x, y, bul if i < len(notch) - 2 else 0.0))
    nuevo.append((tl2[0], tl2[1], bul2))
    nuevo.append((te2[0], te2[1], 0.0))
    nuevo.extend(tuple(v) for v in fuente[j1 + 1:])
    return _limpiar(nuevo)


def _limpiar(verts):
    """Quita vértices repetidos seguidos (p. ej. cuando el fillet cae justo en un vértice)."""
    out = []
    for v in verts:
        if out and math.hypot(v[0] - out[-1][0], v[1] - out[-1][1]) < 1e-6:
            out[-1] = (out[-1][0], out[-1][1], v[2])
            continue
        out.append(v)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) < 1e-6:
        out.pop()
    return out


def area(verts):
    """Área con signo de una polilínea cerrada, contando los arcos (para pruebas)."""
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

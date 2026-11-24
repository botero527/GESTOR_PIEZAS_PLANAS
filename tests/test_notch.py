"""Pruebas de la geometría del notch con las coordenadas reales de PRUEBAS.dwg
(Downloads, 2026-11-04). Correr con:  py -m pytest tests -q"""
import math
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from notch import NotchError, _invertir, area, fuente_con_notch  # noqa: E402

PERIMETRO = [(1116.71, 115.88, 0.0), (1116.71, 1025.7, 0.414), (1000.83, 1141.84, 0.0), (115.88, 1141.84, 0.414),
             (0.0, 1025.7, 0.0), (0.0, 115.88, 0.416), (115.88, 0.0, 0.0), (1000.83, 0.0, 0.416)]
NOTCH = [(583.17, 1141.84, 0.0), (578.03, 1135.65, -0.223), (574.18, 1133.84, 0.0),
         (542.73, 1133.84, -0.223), (538.88, 1135.65, 0.0), (533.74, 1141.84, 0.0)]


def rect(x0, y0, x1, y1, horario=False):
    pts = [(x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0), (x0, y0, 0.0)]
    return pts[::-1] if horario else pts


def radio_de(v1, v2):
    c = math.hypot(v2[0] - v1[0], v2[1] - v1[1])
    return c / (2 * math.sin(2 * math.atan(abs(v1[2]))))


def fillets(res):
    """Arcos nuevos que no estaban ni en la fuente ni en el notch: los fillet."""
    originales = {round(b, 3) for _, _, b in PERIMETRO + NOTCH if b}
    out = []
    for i, v in enumerate(res):
        if v[2] and round(v[2], 3) not in originales:
            out.append((v, res[(i + 1) % len(res)]))
    return out


def segmentos_rectos_se_cruzan(res):
    n = len(res)
    segs = [(res[i][:2], res[(i + 1) % n][:2]) for i in range(n) if not res[i][2]]

    def cruza(a, b, c, d):
        def o(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return o(a, b, c) * o(a, b, d) < -1e-9 and o(c, d, a) * o(c, d, b) < -1e-9

    return any(cruza(*segs[i], *segs[k]) for i in range(len(segs)) for k in range(i + 1, len(segs)))


def test_perimetro_real_con_notch():
    res = fuente_con_notch(PERIMETRO, NOTCH)
    # 8 vértices originales + 2 tangentes por unión x 2 + 4 del fondo del notch
    assert len(res) == 8 + 4 + 4
    fs = fillets(res)
    assert len(fs) == 2
    for v1, v2 in fs:
        assert radio_de(v1, v2) == pytest.approx(3.0, abs=1e-6)
    # El notch quita material: entre su área (~323 mm²) y un poco más por los fillet.
    quitado = abs(area(PERIMETRO)) - abs(area(res))
    assert 300 < quitado < 360
    xs = [v[0] for v in res]
    ys = [v[1] for v in res]
    assert min(ys) >= 0 - 1e-6 and max(ys) <= 1141.84 + 1e-6
    assert min(xs) >= -1e-6 and max(xs) <= 1116.71 + 1e-6
    assert not segmentos_rectos_se_cruzan(res)


def test_tecoflex_3mm_cruza_las_patas():
    tecoflex = rect(3, 3, 1113.71, 1138.84)
    res = fuente_con_notch(tecoflex, NOTCH, nombre_fuente="TECOFLEX")
    assert len(fillets(res)) == 2
    # Las patas cruzan y = 1138.84 en x ≈ 580.68 y 536.23: los fillet quedan a los lados.
    sobre_borde = sorted(v[0] for v in res if abs(v[1] - 1138.84) < 1e-6)
    assert sobre_borde[0] == pytest.approx(3.0)
    assert sobre_borde[-1] == pytest.approx(1113.71)
    tangentes = [x for x in sobre_borde if 400 < x < 700]
    assert len(tangentes) == 2
    assert tangentes[0] < 536.23 and tangentes[1] > 580.68
    assert not segmentos_rectos_se_cruzan(res)


def test_misma_figura_sin_importar_el_sentido():
    a = fuente_con_notch(rect(3, 3, 1113.71, 1138.84), NOTCH)
    b = fuente_con_notch(rect(3, 3, 1113.71, 1138.84, horario=True), NOTCH)
    c = fuente_con_notch(rect(3, 3, 1113.71, 1138.84), _invertir(NOTCH))
    assert abs(area(a)) == pytest.approx(abs(area(b)), rel=1e-12)
    assert abs(area(a)) == pytest.approx(abs(area(c)), rel=1e-12)


def test_fuente_muy_adentro_frena():
    with pytest.raises(NotchError, match="no alcanza"):
        fuente_con_notch(rect(20, 20, 1096.71, 1121.84), NOTCH, nombre_fuente="OFFSET")


def test_notch_sobre_borde_curvo_frena():
    notch_curva = [(1116.71 - 0.5, 1040.0, 0.0), (1100.0, 1050.0, 0.0), (1110.0, 1070.0, 0.0)]
    with pytest.raises(NotchError):
        fuente_con_notch(PERIMETRO, notch_curva)


def test_patas_curvas_frena():
    malo = [(583.17, 1141.84, 0.3)] + NOTCH[1:]
    with pytest.raises(NotchError, match="rectas"):
        fuente_con_notch(PERIMETRO, malo)

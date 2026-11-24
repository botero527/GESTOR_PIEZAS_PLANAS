"""Pruebas de la geometría del arte con las coordenadas reales de PRUEBAS (4).dwg
(Downloads, 2026-11-05). Correr con:  py -m pytest tests -q"""
import datetime
import math
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import arte  # noqa: E402
from notch import fuente_con_notch  # noqa: E402

PERIMETRO = [(1116.709, 115.878, 0.0), (1116.709, 1025.7, 0.4139), (1000.831, 1141.842, 0.0),
             (115.878, 1141.842, 0.4139), (0.0, 1025.7, 0.0), (0.0, 115.878, 0.4155),
             (115.878, 0.0, 0.0), (1000.831, 0.0, 0.4155)]
NOTCH = [(583.165, 1141.842, 0.0), (578.026, 1135.649, -0.2231), (574.178, 1133.842, 0.0),
         (542.73, 1133.842, -0.2231), (538.882, 1135.649, 0.0), (533.743, 1141.842, 0.0)]
PHANTOM_50 = [(1066.709, 115.814, 0.0), (1066.709, 1025.7, 0.4138), (1000.784, 1091.842, 0.0),
              (115.925, 1091.842, 0.4138), (50.0, 1025.731, 0.0), (50.0, 115.814, 0.416),
              (115.814, 50.0, 0.0), (1000.895, 50.0, 0.416)]
PHANTOM_55 = [(1061.709, 115.806, 0.0), (1061.709, 1025.7, 0.4137), (1000.778, 1086.842, 0.0),
              (115.93, 1086.842, 0.4137), (55.0, 1025.734, 0.0), (55.0, 115.806, 0.416),
              (115.806, 55.0, 0.0), (1000.903, 55.0, 0.416)]

# Centro de la pepa más grande y de la más chica dentro del bloque "25" (LAYERS Y CAJETINES 1.dwg)
PEPA_GRANDE = (-0.642, -2.495)
PEPA_CHICA = (0.59, 2.005)


def rect(x0, y0, x1, y1, horario=False):
    pts = [(x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0), (x0, y0, 0.0)]
    return pts[::-1] if horario else pts


def a_mundo(x, y, ang, local):
    c, s = math.cos(ang), math.sin(ang)
    return (x + local[0] * c - local[1] * s, y + local[0] * s + local[1] * c)


# ── Medidas básicas ──────────────────────────────────────────────────────────

def test_area_y_largo_de_un_rectangulo():
    r = rect(0, 0, 100, 50)
    assert arte.area(r) == pytest.approx(5000)
    assert arte.area(rect(0, 0, 100, 50, horario=True)) == pytest.approx(-5000)
    assert arte.largo(r) == pytest.approx(300)


def test_largo_con_arcos_es_el_de_un_circulo():
    # Dos semicírculos (bulge 1) de radio 10 = circunferencia 2·pi·10
    circulo = [(10, 0, 1.0), (-10, 0, 1.0)]
    assert arte.largo(circulo) == pytest.approx(2 * math.pi * 10)
    assert arte.area(circulo) == pytest.approx(math.pi * 100)


def test_invertir_cambia_el_sentido_y_conserva_la_forma():
    inv = arte.invertir(PERIMETRO)
    assert arte.area(inv) == pytest.approx(-arte.area(PERIMETRO))
    assert arte.largo(inv) == pytest.approx(arte.largo(PERIMETRO))
    assert arte.invertir(inv) == pytest.approx(PERIMETRO)


def test_puntos_equidistantes_quedan_sobre_la_curva():
    circulo = [(10, 0, 1.0), (-10, 0, 1.0)]
    for x, y, _ in arte.puntos_equidistantes(circulo, 37):
        assert math.hypot(x, y) == pytest.approx(10)
    pts = arte.puntos_equidistantes(rect(0, 0, 100, 50), 6)  # cada 50 mm
    assert [(round(x, 6), round(y, 6)) for x, y, _ in pts] == [
        (100, 0), (100, 50), (50, 50), (0, 50), (0, 0), (50, 0)]


# ── Degradé ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("camino", [PHANTOM_50, arte.invertir(PHANTOM_50)], ids=["antihorario", "horario"])
def test_pepas_grandes_siempre_hacia_la_banda(camino):
    """La pepa grande de cada bloque queda por fuera del camino (hacia la banda K)
    y la chica por dentro, venga la polilínea en el sentido que venga."""
    pepas = arte.pepas_degrade(camino)
    poligono = arte.muestrear(PHANTOM_50, 0.5)
    assert len(pepas) == round(arte.largo(PHANTOM_50) / arte.DIVISOR_DEG)
    for x, y, ang in pepas:
        assert not arte._dentro(a_mundo(x, y, ang, PEPA_GRANDE), poligono)
        assert arte._dentro(a_mundo(x, y, ang, PEPA_CHICA), poligono)


def test_pepas_cada_3_mm():
    pepas = arte.pepas_degrade(PHANTOM_50)
    paso = arte.largo(PHANTOM_50) / len(pepas)
    assert paso == pytest.approx(3.0, abs=0.01)


# ── Validación de los PHANTOM ───────────────────────────────────────────────

def test_dos_phantom_reales_van_con_degrade():
    r = arte.validar_phantoms(PERIMETRO, [PHANTOM_55, PHANTOM_50])
    assert r["degrade"] is True
    assert (r["afuera"], r["adentro"]) == (1, 0)  # el de 50 es el de afuera
    assert r["gap"] == pytest.approx(5.0, abs=0.05)
    assert r["margen"] == pytest.approx(50.0, abs=0.1)
    assert r["avisos"] == []


def test_un_phantom_es_banda_sin_degrade():
    r = arte.validar_phantoms(PERIMETRO, [PHANTOM_55])
    assert r["degrade"] is False and r["adentro"] is None


def test_phantom_con_notch_y_tecoflex():
    teco = arte.invertir(arte.invertir(PERIMETRO))  # misma forma; el offset real lo hace AutoCAD
    con_notch = fuente_con_notch(PERIMETRO, NOTCH, nombre_fuente="PERIMETRO")
    r = arte.validar_phantoms(con_notch, [PHANTOM_50, PHANTOM_55])
    # El notch tiene 8 mm de hondo: el PHANTOM de 50 mm queda a 42 del fondo del notch
    assert r["margen"] == pytest.approx(42.0, abs=0.1)
    assert arte.validar_phantoms(teco, [PHANTOM_50])["degrade"] is False


def test_mas_de_dos_phantom_frena():
    with pytest.raises(arte.ArteError, match="3 polilíneas"):
        arte.validar_phantoms(PERIMETRO, [PHANTOM_50, PHANTOM_55, rect(200, 200, 300, 300)])


def test_phantom_por_fuera_frena():
    with pytest.raises(arte.ArteError, match="se sale"):
        arte.validar_phantoms(rect(0, 0, 100, 100), [rect(-10, 10, 90, 90)])


def test_phantom_pegado_al_borde_frena():
    with pytest.raises(arte.ArteError, match="0.30 mm del borde"):
        arte.validar_phantoms(rect(0, 0, 100, 100), [rect(0.3, 10, 90, 90)])


def test_notch_que_llega_al_phantom_frena():
    hondo = [(583.165, 1141.842, 0.0), (583.165, 1080.0, 0.0), (533.743, 1080.0, 0.0), (533.743, 1141.842, 0.0)]
    con_notch = fuente_con_notch(PERIMETRO, hondo, nombre_fuente="PERIMETRO")
    with pytest.raises(arte.ArteError):
        arte.validar_phantoms(con_notch, [PHANTOM_50, PHANTOM_55])


def test_phantom_que_se_cruzan_frena():
    with pytest.raises(arte.ArteError, match="se cruzan"):
        arte.validar_phantoms(rect(0, 0, 200, 200), [rect(10, 10, 190, 190), rect(20, 5, 180, 180)])


def test_gap_distinto_de_5_avisa():
    r = arte.validar_phantoms(rect(0, 0, 200, 200), [rect(10, 10, 190, 190), rect(20, 20, 180, 180)])
    assert r["gap"] == pytest.approx(10.0, abs=0.01)
    assert len(r["avisos"]) == 1 and "10.00 mm" in r["avisos"][0]


def test_distancia_minima_es_exacta_en_rectangulos():
    assert arte.distancia_minima(rect(3, 7, 97, 90), rect(0, 0, 100, 100)) == pytest.approx(3.0, abs=1e-6)


# ── Radios y cajetín ────────────────────────────────────────────────────────

def test_radios_del_perimetro_real_son_mayores_a_15():
    assert arte.radios_menores(PERIMETRO) == []
    con_notch = fuente_con_notch(PERIMETRO, NOTCH, nombre_fuente="PERIMETRO")
    assert 3.0 in arte.radios_menores(con_notch)  # los fillet del notch


def test_cajetin_se_completa_con_los_datos_de_la_pieza():
    v = arte.valores_cajetin({"DIBUJO": "A. Botero", "VEHICULO": "BUS MARCOPOLO 2026"},
                             "1890", "000", "001", hoy=datetime.date(2026, 11, 6))
    assert v["NAGS"] == "1890" and v["VERSION"] == "000" and v["PIEZA"] == "001"
    assert v["COD PLANO"] == "1890 000 001"
    assert v["MODELO"] == "2026" and v["FECHA"] == "06.11.2026"
    assert v["REVISADO"] == "Santiago P." and v["VISTA"] == "Interna" and v["ESCALA"] == "1:1"
    assert v["VITRO"] == "" and v["MALLA"] == ""


def test_cajetin_con_simetria_lleva_los_dos_codigos():
    v = arte.valores_cajetin({}, "1890", "000", "001", tipo_pieza_par="002")
    assert v["PIEZA"] == "001 / 002"
    assert v["COD PLANO"] == "1890 000 001-002"


def test_cajetin_respeta_lo_que_escribio_el_usuario():
    v = arte.valores_cajetin({"PIEZA": "LDE (001)", "REVISADO": "Laura P."}, "1890", "000", "001")
    assert v["PIEZA"] == "LDE (001)" and v["REVISADO"] == "Laura P."


def test_layers_que_cuentan_como_phantom_y_logo():
    assert all(arte.es_layer_phantom(n) for n in ["PHANTOM", "phantom", "PHANTOM2", "BANDA NEGRA", "BN"])
    assert not any(arte.es_layer_phantom(n) for n in ["PERIMETRO", "TECOFLEX_BASE", "BNX", "NOTCH"])
    assert arte.es_layer_logo("LOGO") and arte.es_layer_logo("TRAZABILIDAD")
    assert not arte.es_layer_logo("LOGO OEM")

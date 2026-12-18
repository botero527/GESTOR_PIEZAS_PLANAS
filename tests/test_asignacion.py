"""asignacion.py tiene que mandar EXACTAMENTE el mismo SQL que la app de artes
(macro_natalia/db_app/asignaciones.py): las dos escriben en mallas.* y un cambio
de un solo lado puede dar vitros repetidos. Se corren las dos con una BD falsa
que graba cada SQL y sus parámetros."""
import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import asignacion  # noqa: E402

MACRO_DB_APP = os.path.join(os.path.dirname(__file__), "..", "..", "macro_natalia", "db_app")


class BDFalsa:
    """Graba el SQL. Simula N filas CANCELADO por tabla y una secuencia que arranca en 100."""

    def __init__(self, cancelados):
        self.sql = []
        self.cancelados = dict(cancelados)
        self.seq = 100

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.sql.append((sql, tuple(params) if params else ()))
        self._ultimo = sql
        self.rowcount = 1

    def fetchall(self):
        for tabla, filas in self.cancelados.items():
            if f"mallas.{tabla} " in self._ultimo and "OUTPUT" in self._ultimo:
                return [(f,) for f in filas]
        return []

    def fetchone(self):
        self.seq += 1
        return (self.seq,)

    def commit(self):
        self.sql.append(("COMMIT", ()))

    def rollback(self):
        self.sql.append(("ROLLBACK", ()))

    def close(self):
        pass


@pytest.fixture(scope="module")
def macro():
    if not os.path.isdir(MACRO_DB_APP):
        pytest.skip("No está macro_natalia en este PC")
    sys.path.insert(0, os.path.abspath(MACRO_DB_APP))
    return importlib.import_module("asignaciones")


def correr(modulo, cancelados, fn):
    bd = BDFalsa(cancelados)
    original = modulo.conectar
    modulo.conectar = lambda: bd
    try:
        resultado = fn(modulo)
    finally:
        modulo.conectar = original
    return bd.sql, resultado


ESCENARIOS = {
    "todo nuevo": {},
    "recicla cancelados": {"vitrojet": ["T-0050"], "grandes": ["A-77"], "pequenas": ["12345"]},
    "recicla una parte": {"vitrojet": ["T-0050"]},
}


@pytest.mark.parametrize("cancelados", ESCENARIOS.values(), ids=ESCENARIOS.keys())
@pytest.mark.parametrize("cantidades", [(1, 1, 0), (2, 0, 2), (3, 1, 2), (1, 0, 0)])
def test_reservar_igual_que_la_app_de_artes(macro, cancelados, cantidades):
    a, ra = correr(macro, cancelados, lambda m: m.reservar(*cantidades))
    b, rb = correr(asignacion, cancelados, lambda m: m.reservar(*cantidades))
    assert a == b
    assert ra == rb


DATOS = dict(vehiculo="BUS MARCOPOLO G8 2026", version="2026", pieza="001 / 002", cod_vehiculo="1890",
             cod_completo="1890 000 001-002", ruta_archivo=r"C:\Salida\ARTE1890000A001.dwg",
             responsable="A. BOTERO")
RESERVAS = [
    {"vitros": ["T-0101"], "grandes": ["A-102"], "pequenas": []},
    {"vitros": ["T-0101", "T-0102"], "grandes": [], "pequenas": [103, 104]},
    {"vitros": ["T-0101", "T-0102"], "grandes": ["A-5"], "pequenas": []},  # más vitros que mallas
]


@pytest.mark.parametrize("reserva", RESERVAS)
def test_confirmar_y_cancelar_igual_que_la_app_de_artes(macro, reserva):
    a, _ = correr(macro, {}, lambda m: m.confirmar(reserva, **DATOS))
    b, _ = correr(asignacion, {}, lambda m: m.confirmar(reserva, **DATOS))
    assert a == b
    a, _ = correr(macro, {}, lambda m: m.cancelar(reserva))
    b, _ = correr(asignacion, {}, lambda m: m.cancelar(reserva))
    assert a == b


def test_huerfanos_igual_que_la_app_de_artes(macro):
    a, _ = correr(macro, {}, lambda m: m.limpiar_pendientes_huerfanos(30))
    b, _ = correr(asignacion, {}, lambda m: m.limpiar_pendientes_huerfanos(30))
    assert a == b


def test_confirmar_desde_cajetin_usa_el_mapeo_de_la_app_de_artes(macro):
    """Mismo mapeo que agp_web.arte_iniciar: version=VERSION (no el año; corregido 2026-12-18),
    cod_vehiculo=NAGS, responsable=DIBUJO."""
    reserva = RESERVAS[0]
    caj = {"VEHICULO": "BUS MARCOPOLO G8 2026", "MODELO": "2026", "PIEZA": "001 / 002", "NAGS": "1890",
           "COD PLANO": "1890 000 001-002", "DIBUJO": "A. BOTERO", "VERSION": "000"}
    a, _ = correr(macro, {}, lambda m: m.confirmar(reserva, **dict(DATOS, version="000")))
    b, _ = correr(asignacion, {}, lambda m: m.confirmar_desde_cajetin(reserva, caj, DATOS["ruta_archivo"]))
    assert a == b


def test_texto_del_cajetin():
    assert asignacion.texto_cajetin({"vitros": ["T-0101", "T-0102"], "grandes": ["A-5"], "pequenas": [7]}) \
        == ("T-0101 / T-0102", "A-5 / 7")

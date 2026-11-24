"""_nombres_de_salida debe dar exactamente los archivos que escribe procesar_lites.
Las listas esperadas son las que salieron en corridas reales en AutoCAD (2026-11-06)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lites_processor import _nombres_de_salida  # noqa: E402


def test_notch_simetria_dos_pc_y_arte():
    # Lite 100 con notch, PC x2 con notch, simetría 001->002, con PHANTOM.
    # Desde 2026-11-23: PC y TAPA con notch salen SOLO con notch (UQ / MAQ); el lite sigue saliendo doble.
    n = _nombres_de_salida("1890000A", "001", "002", [100], {100}, "PC", 2, True, False, True)
    assert sorted(n) == sorted([
        "1890000A001_comparativo.dxf", "1890000A1001.dxf", "1890000A1002.dxf",
        "ARTE1890000A001.dwg", "MAQ1890000A1001.dxf", "MAQ1890000A1002.dxf",
        "MAQ1890000A9001.dxf", "MAQ1890000A9002.dxf", "UQ1890000APC1001.dxf", "UQ1890000APC1002.dxf",
        "UQ1890000APC2001.dxf", "UQ1890000APC2002.dxf"])


def test_un_pc_sin_notch_en_accesorio():
    n = _nombres_de_salida("1890000A", "001", None, [100], {100}, "PC", 1, False, False, True)
    assert sorted(n) == sorted([
        "1890000A001_comparativo.dxf", "1890000A1001.dxf", "1890000A9001.dxf", "1890000APC001.dxf",
        "ARTE1890000A001.dwg", "MAQ1890000A1001.dxf"])


def test_al_con_pu_sin_arte():
    n = _nombres_de_salida("1890000A", "001", None, [100, 200], set(), "AL", 0, False, True, False)
    assert sorted(n) == sorted([
        "1890000A001_comparativo.dxf", "1890000A1001.dxf", "1890000A2001.dxf", "1890000A9001.dxf",
        "1890000APU001.dxf"])

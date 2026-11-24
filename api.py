"""
Puente entre la UI (pywebview / HTML-JS) y la lógica real de Python.

Todo lo que la interfaz necesita de Python pasa por la clase Api. Cada
método devuelve dicts/listas planas (JSON-friendly) — la UI nunca toca
objetos COM directamente.
"""
import os
import time
from pathlib import Path

import webview

from dxf_processor import get_all_open_documents
import asignacion
import compensacion
import tracking
from lites_processor import info_dibujo, procesar_lites

TIPOS_CRISTAL = [
    {"id": "SODALIME_WHITE", "label": "Sodalime / White"},
    {"id": "ALUMINUM", "label": "Aluminum"},
    {"id": "OTROS", "label": "Otros"},
]


class Api:
    def __init__(self):
        # Id de sesión de tracking de tiempos (int) — lo llena main.py una
        # vez que abre la sesión en segundo plano. NUNCA guardar acá la
        # ventana (ver la regla de oro en main.py), pero un id plano no
        # tiene ese problema.
        self._sesion_id = None
        # Vitro/malla reservados (PENDIENTE en mallas.*) para el arte en curso.
        self._reserva = None

    # ── Archivo AutoCAD ────────────────────────────────────────────────

    def listar_documentos(self):
        """Lista los DWG abiertos en cualquier instancia de AutoCAD."""
        try:
            docs = get_all_open_documents()
        except Exception as ex:
            return {"ok": False, "error": str(ex), "documentos": []}
        return {
            "ok": True,
            "documentos": [
                {"name": d["name"], "path": d["path"], "guardado": os.path.isabs(d["path"])}
                for d in docs
            ],
        }

    def info_dibujo(self, documento: dict):
        """Qué trae el dibujo elegido (layer NOTCH, cuántos PHANTOM), para que la
        pantalla muestre o esconda las opciones de notch y el paso del arte."""
        try:
            return {"ok": True, **info_dibujo(documento)}
        except Exception as ex:
            return {"ok": False, "error": str(ex), "hay_notch": False, "hay_phantom": False}

    # ── Datos de referencia para la tabla de lites ──────────────────────

    def tipos_cristal(self):
        return TIPOS_CRISTAL

    def espesores_validos(self, tipo_cristal: str):
        try:
            return {"ok": True, "espesores": compensacion.espesores_validos(tipo_cristal)}
        except Exception as ex:
            return {"ok": False, "error": str(ex), "espesores": []}

    def calcular_compensacion(self, tipo_cristal, espesor, pintura, caja, pieza_grande):
        """Preview en vivo del valor de compensación mientras el usuario
        llena la tabla — sin tocar AutoCAD todavía."""
        try:
            comp = compensacion.obtener_compensacion(
                tipo_cristal, espesor, bool(pintura), bool(caja), bool(pieza_grande)
            )
            return {"ok": True, **comp}
        except ValueError as ex:
            return {"ok": False, "error": str(ex)}

    # ── Carpeta de destino (diálogo nativo) ─────────────────────────────

    def elegir_carpeta(self):
        # OJO: nunca guardar la ventana como atributo de esta clase (self.window = ...).
        # pywebview expone este objeto tal cual a JS vía js_api, e intenta describir
        # sus atributos — si uno de ellos es la ventana (que carga el control nativo
        # de Windows), pywebview termina recorriendo su AccessibilityObject y entra
        # en una recursión infinita que revienta la app al arrancar. Por eso se pide
        # la ventana viva en cada llamada, igual que en PipeMirror/main.py.
        if not webview.windows:
            return {"ok": False, "error": "Ventana no inicializada."}
        resultado = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
        if not resultado:
            return {"ok": False, "carpeta": None}
        return {"ok": True, "carpeta": resultado[0]}

    # ── Vitro / malla (mismas tablas y números que la app de artes) ─────────

    def reservar_vitro_malla(self, n_vitros, n_grandes, n_pequenas):
        """Reserva números reales (PENDIENTE). Si ya había una reserva, se libera
        primero (queda CANCELADO, reciclable), igual que en la app de artes."""
        try:
            n_vitros, n_grandes, n_pequenas = (max(0, int(x or 0)) for x in (n_vitros, n_grandes, n_pequenas))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Las cantidades deben ser números enteros."}
        if not (n_vitros or n_grandes or n_pequenas):
            return {"ok": False, "error": "Indica al menos 1 vitro o 1 malla."}
        if max(n_vitros, n_grandes, n_pequenas) > 20:
            return {"ok": False, "error": "Máximo 20 por tipo (igual que en la app de artes)."}
        try:
            self.cancelar_reserva()
            self._reserva = asignacion.reservar(n_vitros, n_grandes, n_pequenas)
        except Exception as ex:
            return {"ok": False, "error": str(ex)}
        vitro, malla = asignacion.texto_cajetin(self._reserva)
        return {"ok": True, "vitros": self._reserva["vitros"], "grandes": self._reserva["grandes"],
                "pequenas": [str(p) for p in self._reserva["pequenas"]], "vitro": vitro, "malla": malla}

    def cancelar_reserva(self):
        """Libera la reserva en curso (PENDIENTE -> CANCELADO, reciclable)."""
        reserva, self._reserva = self._reserva, None
        if reserva:
            try:
                asignacion.cancelar(reserva)
            except Exception as ex:
                # Si no se pudo, la app de artes la libera sola a los 30 min (huérfanos).
                return {"ok": False, "error": str(ex)}
        return {"ok": True}

    def _confirmar_reserva(self, resultado, cajetin):
        """Con el arte ya guardado: PENDIENTE -> ASIGNADO con los datos del cajetín
        y la ruta del arte. Si el arte no se creó, la reserva sigue PENDIENTE para
        reintentar con los mismos números."""
        if not self._reserva:
            return
        if not resultado.get("archivo_arte"):
            resultado["warnings"].append(
                "Vitro/malla: el arte no se creó, así que los números siguen reservados "
                "(no asignados). Si vuelves a procesar se usan los mismos.")
            return
        ultimo = None
        for intento in range(3):
            try:
                asignacion.confirmar_desde_cajetin(self._reserva, cajetin, resultado["archivo_arte"])
                vitro, malla = asignacion.texto_cajetin(self._reserva)
                resultado["asignacion"] = {"vitro": vitro, "malla": malla}
                self._reserva = None
                return
            except Exception as ex:
                ultimo = ex
                time.sleep(1.5 * (intento + 1))
        vitro, malla = asignacion.texto_cajetin(self._reserva)
        resultado["warnings"].append(
            f"Vitro/malla: el arte quedó con {vitro} {malla} pero NO se pudieron confirmar en la "
            f"base ({ultimo}). Asígnalos en la app de artes (Gestión BD) antes de 30 min, o se "
            "liberan solos y podrían salir repetidos.")

    # ── Procesamiento real ───────────────────────────────────────────────

    def procesar(self, payload: dict):
        """
        payload esperado:
            {
              "documento": {"name": ..., "path": ...},
              "tiene_tecoflex": bool,
              "pacha": bool,                  # global, requiere tiene_tecoflex=True
              "pieza_grande": bool,          # ya no se pregunta: la UI siempre manda False (pequeña)
              "simetria": bool,               # además guarda la pieza contraria espejada
              "notch_accesorio": bool,        # PC/TAPA también con notch (si el dibujo trae NOTCH)
              "modo_accesorio": "PC"|"AL"|"PC_AL"|None,
              "cantidad_pc": int,             # si modo_accesorio es "PC" o "PC_AL"
              "pu": bool,                      # independiente de PC/AL, siempre disponible
              "lites": [{"posicion":100,"tipo_cristal":...,"espesor":...,
                         "pintura":bool,"caso":1|2|None,"caja":bool}, ...],
                                              # "caja" se muestra como "Notch" en pantalla
              "codigo_vehiculo": "1890", "version": "000", "letra": "A",
              "tipo_pieza": "001",           # arman el nombre de los archivos
              "carpeta_destino": "C:/...",
              "arte_cajetin": {"DIBUJO": ..., "VEHICULO": ..., ...}  # solo si hay PHANTOM
            }
        """
        inicio = time.time()
        exito = False
        detalle_error = None
        cajetin = dict(payload.get("arte_cajetin") or {})
        if self._reserva and payload.get("arte_cajetin") is not None:
            # La reserva manda: lo que va al cajetín es exactamente lo que se confirma en BD.
            cajetin["VITRO"], cajetin["MALLA"] = asignacion.texto_cajetin(self._reserva)
        try:
            resultado = procesar_lites(
                acad_doc=payload["documento"],
                tiene_tecoflex=bool(payload.get("tiene_tecoflex")),
                lites=payload["lites"],
                codigo_vehiculo=payload["codigo_vehiculo"],
                version=payload["version"],
                letra=payload["letra"],
                tipo_pieza=payload["tipo_pieza"],
                carpeta_destino=payload["carpeta_destino"],
                pieza_grande=bool(payload.get("pieza_grande")),
                modo_accesorio=payload.get("modo_accesorio"),
                cantidad_pc=int(payload.get("cantidad_pc") or 0),
                pacha=bool(payload.get("pacha")),
                # Todas las piezas llevan PU (Andrés 2026-11-23): ya no se pregunta.
                pu=bool(payload.get("pu", True)),
                simetria=bool(payload.get("simetria")),
                notch_accesorio=bool(payload.get("notch_accesorio")),
                arte_cajetin=cajetin if payload.get("arte_cajetin") is not None else None,
                gunport_tecoflex=bool(payload.get("gunport_tecoflex")),
            )
            self._confirmar_reserva(resultado, cajetin)
            exito = True
            return {"ok": True, **resultado}
        except Exception as ex:
            detalle_error = str(ex)
            return {"ok": False, "error": str(ex)}
        finally:
            # Duración REAL de la parte pesada (COM + AutoCAD + guardado de
            # archivos), sin importar si terminó bien o mal — es la métrica
            # más útil para saber si la app se está poniendo lenta en campo.
            tracking.registrar_procesamiento(
                self._sesion_id,
                cantidad_lites=len(payload.get("lites") or []),
                modo_accesorio=payload.get("modo_accesorio"),
                cantidad_pc=int(payload.get("cantidad_pc") or 0),
                tiene_tecoflex=bool(payload.get("tiene_tecoflex")),
                pieza_grande=bool(payload.get("pieza_grande")),
                duracion_ms=int((time.time() - inicio) * 1000),
                exito=exito,
                detalle_error=detalle_error,
            )

    # ── Tracking de tiempos de uso (mejor esfuerzo, ver tracking.py) ─────

    def registrar_paso_wizard(self, paso: str, duracion_ms: int):
        """La UI llama esto cada vez que el usuario avanza/retrocede de
        pantalla en el wizard, con cuánto se demoró en la pantalla que
        deja (ver goStep() en app.js)."""
        tracking.registrar_paso(self._sesion_id, paso, int(duracion_ms))
        return {"ok": True}

    def marcar_actividad(self):
        """La UI llama esto (con throttle) ante cualquier click/tecla/
        mouse real — separa 'app abierta sin usar' de 'en uso real'."""
        tracking.marcar_actividad(self._sesion_id)
        return {"ok": True}

    # ── Utilidades de resultado ──────────────────────────────────────────

    def abrir_carpeta(self, ruta_archivo: str):
        """Abre en el explorador de Windows la carpeta que contiene el
        archivo indicado (usado en la pantalla de resultado)."""
        try:
            os.startfile(str(Path(ruta_archivo).parent))
            return {"ok": True}
        except Exception as ex:
            return {"ok": False, "error": str(ex)}

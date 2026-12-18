"""
Procesador de LITES — nueva lógica de piezas planas.

Modelo real del dibujo: el layer PERIMETRO (o su alias "0100") tiene
SIEMPRE una sola pieza (una polilínea cerrada). Esa misma pieza se usa
para calcular el lite 100. Si además existe un layer OFFSET (o su alias
"BASE"), TODO LO DEMÁS (los demás lites, PC y TAPA) sale de ESE layer en
vez de PERIMETRO — el lite 100 es la única excepción, siempre sale de
PERIMETRO. Si no existe OFFSET, todo (incluido el lite 100) sale de
PERIMETRO, tal como funcionaba antes de que existiera esta distinción.

El lite 100 NUNCA pasa por TECOFLEX — compensa directo sobre el
PERIMETRO crudo, así la pieza tenga TECOFLEX activado o no (el TECOFLEX
de PERIMETRO igual se calcula y se guarda como capa, pero solo para
poder compararlo visualmente en el archivo comparativo, no se usa como
fuente de ningún cálculo). ÚNICA EXCEPCIÓN: si la pieza es PACHA
(pregunta global nueva, requiere TECOFLEX activo), el lite 100 SÍ
compensa desde TECOFLEX. PACHA no afecta a ningún otro lite, ni a PC,
ni a TAPA.

Regla de oro (no negociable): cada lite/PC/TAPA se calcula SIEMPRE
agarrando de nuevo su fuente original (PERIMETRO u OFFSET, con o sin
TECOFLEX) — nunca se encadena el resultado de uno para calcular otro.

Flujo por archivo (un solo DWG abierto en AutoCAD, se trabaja sobre el
original):

    1. Se valida que el layer PERIMETRO/0100 exista, tenga UNA sola
       pieza, y que esté cerrada. Si existe además un layer OFFSET/BASE,
       se valida igual (opcional, pero si existe también debe ser una
       sola pieza cerrada).
    2. Si tiene TECOFLEX: offset de 3mm hacia adentro desde PERIMETRO
       (layer TECOFLEX, solo para comparar visualmente, el lite 100 NO
       lo usa) y, si hay OFFSET, otro offset de 3mm desde OFFSET (layer
       TECOFLEX_BASE, esta sí es la fuente real de "el resto").
    3. Por cada lite: se busca la compensación en la tabla
       (compensacion.py) y se hace un offset hacia AFUERA desde la
       fuente que le toque (PERIMETRO crudo si es el lite 100,
       OFFSET/TECOFLEX_BASE si no) -> layer "<posicion>_<compensacion>"
       (ej. "200_1.5").
    4. Si se eligió PC (o PC_AL): por cada PC (1..n) un offset
       independiente hacia adentro desde la fuente de "el resto" ->
       layers PC_1..PC_n (PC_1 = cantidad_pc+3 mm, bajando de a 1 hasta 4
       en el último).
    5. TAPA (siempre que se eligió PC, AL o PC_AL; AL y PC_AL requieren
       TECOFLEX): la fórmula depende del modo de accesorio (no de PACHA).
       PC: 1mm hacia AFUERA de la fuente de "el resto" (esa fuente ya es
       el tecoflex de la base si hay tecoflex, o la base cruda si no) —
       el tamaño de la pieza (grande/pequeña) ya no cambia esta cuenta.
       AL y PC_AL: copia EXACTA de PERIMETRO, sin ningún offset (0mm) —
       si AL está en la selección, la TAPA va con la lógica de AL.
    6. PU (opcional, independiente de PC/AL/PC_AL): 10mm hacia AFUERA de
       la fuente de "el resto" — mismo criterio de fuente que PC/TAPA,
       solo cambia la magnitud fija (10mm).
    7. Se guarda el archivo principal (SaveAs, como siempre — este sí
       queda en DWG, es el archivo de trabajo original del usuario).
       Antes de cada guardado (principal y cada archivo de salida) se
       purga el dibujo (mejor esfuerzo, nunca bloquea el guardado) para
       que los archivos queden limpios de layers/bloques sin usar.
    8. Se genera un DXF independiente por lite (SOLO su resultado,
       centrado en el origen), uno para PC (SOLO PC_1..PC_n, sin TAPA),
       uno para TAPA sola, uno para PU sola (si se pidió), y un DXF
       comparativo con TODO lo fabricado (un slot por lite + PC + TAPA +
       PU, cada uno con su base + su TECOFLEX si aplica + su resultado,
       con etiqueta — este es el único que conserva más de una cosa por
       diseño, para poder comparar). Todos (lite/PC/TAPA/PU/comparativo) se guardan en
       DXF, no DWG. El guardado de cada archivo de salida reintenta
       agresivamente (copia+apertura completa, no solo la llamada COM)
       ante fallas intermitentes vistas en campo en otros computadores —
       si aun después de todos los reintentos algo no se pudo generar,
       queda como aviso (warning) en vez de tumbar el resto del proceso.

Nombre de los archivos de salida (lo arma el usuario con 4 campos):
código de vehículo + versión + letra + <dígito de posición, o "9" para
TAPA, "PC" para el archivo PC, o "PU" para el archivo PU> + tipo de
pieza, todo pegado (ej. "1890" + "000" + "A" + "2" + "001" =
"1890000A2001.dxf" para el lite de posición 200; "1890000A9001.dxf" para
la TAPA; "1890000APC001.dxf" para el PC; "1890000APU001.dxf" para el PU).
El comparativo usa la misma base + tipo de pieza + sufijo
"_comparativo.dxf".
"""
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import ctypes
from ctypes import wintypes

import pythoncom
import win32com.client
import pywintypes

from dxf_processor import (
    _get_live_doc,
    _ensure_layer,
    _offset_entity,
    _bbox_diagonal,
    _do_offset,
    _apply_layer_color,
    COLOR_RED,
)
import compensacion
import notch as geo_notch
import arte as geo_arte

COLOR_RESULTADO = 2        # amarillo (ACI) — usado en TODOS los resultados: lites, PC_1..PC_n, TAPA
GAP_COMPARATIVO = 50.0       # separación (mm) entre piezas en el archivo comparativo

# Nombres alternativos aceptados para cada layer fuente (todo en mayúsculas,
# la comparación siempre es case-insensitive).
ALIAS_PERIMETRO = {"PERIMETRO", "0100"}
ALIAS_OFFSET = {"OFFSET", "BASE"}

# Pares LH/RH del tipo de pieza (Z_PIECE_TYPE), copiados de MODULO_5/app.py
# (_PARES_SIMETRIA). El archivo simétrico usa el tipo de pieza par en el nombre.
PARES_SIMETRIA = {
    "001": "002", "002": "001",  # Lateral Delantero
    "003": "004", "004": "003",  # Lateral Trasero
    "005": "006", "006": "005",  # Ventilete Trasero
    "007": "008", "008": "007",  # Cabina Trasera
    "011": "012", "012": "011",  # Lateral Extendido
    "013": "014", "014": "013",  # Posterior Izq/Der
    "015": "016", "016": "015",  # Claraboya
    "019": "020", "020": "019",  # Ventilete Delantero
    "021": "022", "022": "021",  # Cabina Delantera
    "023": "024", "024": "023",  # Cabina Superior
    "026": "027", "027": "026",  # Parabrisas Der/Izq
    "028": "029", "029": "028",  # Lateral Secundario
}


def tipo_pieza_simetrico(tipo_pieza):
    """Tipo de pieza de la pieza contraria (LH<->RH), o None si no tiene par."""
    return PARES_SIMETRIA.get(str(tipo_pieza).strip().zfill(3))

# AutoCAD necesita editar en DWG (formato nativo), pero los archivos de
# salida (lite/PC/TAPA/comparativo) deben quedar en DXF. AC2018_DXF=65 es
# una constante fija confirmada en la documentación oficial de Autodesk —
# se usa el número literal en vez de pedirle la constante con nombre a
# `win32com.client.constants` porque esa vía depende de que pywin32 pueda
# generar su caché de tipos (falla en instalaciones/exe empaquetados),
# mismo fix ya probado en producción en PipeMirror.
DXF_TYPE = 65


# ── Filtro de mensajes COM (IMessageFilter) ────────────────────────────
# Cuando AutoCAD está ocupado contesta "intenta luego" (RPC_E_CALL_REJECTED,
# "La llamada fue rechazada por el destinatario"). Sin filtro, esa respuesta
# llega a Python como error en CUALQUIER llamada, incluso un simple `.Layer`
# (en producción tumbó 10 de 32 procesos). Con el filtro registrado en el
# hilo, COM reintenta solo. pywin32 no expone CoRegisterMessageFilter en
# esta versión, así que el objeto COM se arma con ctypes.
_WT = ctypes.WINFUNCTYPE
_QI = _WT(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
_ADDREF = _WT(ctypes.c_ulong, ctypes.c_void_p)
_HANDLE_IN = _WT(wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p)
_RETRY = _WT(wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD)
_PENDING = _WT(wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD)


class _VtblFiltro(ctypes.Structure):
    _fields_ = [("qi", _QI), ("addref", _ADDREF), ("release", _ADDREF),
                ("handle_in", _HANDLE_IN), ("retry", _RETRY), ("pending", _PENDING)]


class _ObjFiltro(ctypes.Structure):
    _fields_ = [("vtbl", ctypes.POINTER(_VtblFiltro))]


_IIDS_FILTRO = {bytes(pywintypes.IID(i)) for i in (
    "{00000000-0000-0000-C000-000000000046}",  # IUnknown
    "{00000016-0000-0000-C000-000000000046}",  # IMessageFilter
)}
REINTENTOS_COM = {"n": 0}  # cuántas veces AutoCAD dijo "ocupado" (para pruebas)


def _qi(this, riid, ppv):
    if ctypes.string_at(riid, 16) in _IIDS_FILTRO:
        ppv[0] = this
        return 0
    ppv[0] = None
    return -2147467262  # E_NOINTERFACE


def _retry(this, tarea, ticks, tipo_rechazo):
    if tipo_rechazo in (1, 2) and ticks < 60000:  # SERVERCALL_REJECTED/RETRYLATER, hasta 60 s
        REINTENTOS_COM["n"] += 1
        return 250  # volver a intentar en 250 ms
    return 0xFFFFFFFF  # rendirse


_VTBL_FILTRO = _VtblFiltro(_QI(_qi), _ADDREF(lambda this: 1), _ADDREF(lambda this: 1),
                           _HANDLE_IN(lambda *a: 0), _RETRY(_retry), _PENDING(lambda *a: 2))
_FILTRO = _ObjFiltro(ctypes.pointer(_VTBL_FILTRO))


def _registrar_filtro_com():
    """Registra el filtro en el hilo actual (STA). Si falla, siguen los reintentos manuales."""
    try:
        anterior = ctypes.c_void_p()
        ctypes.windll.ole32.CoRegisterMessageFilter(ctypes.byref(_FILTRO), ctypes.byref(anterior))
    except Exception:
        pass


def _retry_com(func, intentos=8, espera=0.5):
    """Reintenta una llamada COM ante AutoCAD ocupado (RPC_E_CALL_REJECTED
    y similares) — al generar varios archivos seguidos (uno por lite +
    comparativo), AutoCAD a veces rechaza la siguiente llamada porque
    todavía está terminando la anterior."""
    ultimo_error = None
    for intento in range(intentos):
        try:
            return func()
        except pywintypes.com_error as ex:
            ultimo_error = ex
            time.sleep(espera * (intento + 1))
    raise ultimo_error


def _retry_cualquier_error(func, intentos=8, espera=0.5):
    """Como _retry_com, pero atrapa CUALQUIER excepción, no solo
    pywintypes.com_error. Visto en campo (otros computadores, 28-sept-2026):
    un objeto COM dinámico de pywin32 que queda desconectado/inválido
    puede fallar con un simple AttributeError al pedirle un método (ej.
    '<unknown>.Open'), no con com_error — y _retry_com no lo reintentaba,
    tiraba la toalla al primer intento."""
    ultimo_error = None
    for intento in range(intentos):
        try:
            return func()
        except Exception as ex:
            ultimo_error = ex
            time.sleep(espera * (intento + 1))
    raise ultimo_error


def _purgar_dibujo(doc):
    """Purga el dibujo (layers/bloques/estilos/linetypes sin usar) antes
    de guardarlo, para que los archivos de salida queden limpios — mejor
    esfuerzo: si el purge falla por lo que sea, se guarda igual SIN
    purgar en vez de romper el guardado completo (el guardado nunca debe
    fallar por esto)."""
    try:
        doc.SendCommand("_.-PURGE\n_All\n*\n_No\n")
        time.sleep(0.4)
    except Exception:
        pass


# ── Offset hacia afuera (opuesto a _offset_entity, que es hacia adentro) ──

def _offset_outward(entity, distance):
    """Offset hacia AFUERA: se queda con el resultado de MAYOR diagonal
    (la pieza crece), al contrario de _offset_entity (que busca la de
    menor diagonal, hacia adentro)."""
    if distance <= 0:
        return [entity.Copy()]
    src_diag = _bbox_diagonal(entity)
    for sign in (1, -1):
        try:
            result = _do_offset(entity, abs(distance) * sign)
            if not result:
                continue
            res_diag = _bbox_diagonal(result[0])
            if res_diag >= src_diag - 0.001:
                return result
            for e in result:
                try:
                    e.Delete()
                except Exception:
                    pass
        except Exception:
            continue
    raise RuntimeError(
        f"No se pudo calcular el offset hacia afuera ({distance} mm).\n"
        "Verifica que la polilínea sea válida."
    )


def _traducir_error_guardado(ex) -> str:
    """AutoCAD casi siempre devuelve el MISMO error genérico de COM al
    fallar un guardado ('Error saving the document'), sin decir la causa
    real. En vez de mostrar solo el código crudo, se listan las causas
    más comunes para que el usuario las descarte una por una."""
    return (
        "AutoCAD no pudo guardar el archivo. Causas mas comunes a revisar:\n"
        "  1. Que el archivo NO este en modo solo lectura (clic derecho -> Propiedades).\n"
        "  2. Que tengas permisos de escritura en esa carpeta (ojo si es una carpeta de red).\n"
        "  3. Que nadie mas tenga el archivo abierto al mismo tiempo.\n"
        "  4. Que haya espacio suficiente en el disco/servidor.\n"
        f"Detalle tecnico de AutoCAD: {ex}"
    )


def _verificar_carpeta_escribible(ruta: str, etiqueta: str, es_carpeta: bool = False):
    """Prueba a escribir un archivo temporal en la carpeta antes de
    tocar AutoCAD — así, si no hay permisos, se corta de una en vez de
    ofsetear todo el dibujo y recién ahí descubrir que no se puede
    guardar nada.

    es_carpeta=True: `ruta` YA es la carpeta a validar (ej. carpeta de
    destino elegida por el usuario). es_carpeta=False: `ruta` es un
    archivo, se valida la carpeta que lo contiene (ej. el DWG original)."""
    carpeta = ruta if es_carpeta else os.path.dirname(ruta)
    if not carpeta or not os.path.isdir(carpeta):
        raise RuntimeError(f"{etiqueta}: la carpeta '{carpeta}' no existe o no es accesible.")
    prueba = os.path.join(carpeta, f".piezasplanas_test_{os.getpid()}.tmp")
    try:
        with open(prueba, "w") as f:
            f.write("test")
    except Exception as ex:
        raise RuntimeError(
            f"{etiqueta}: no tienes permisos de escritura en '{carpeta}'. "
            f"Revísalo antes de procesar (detalle: {ex})."
        )
    finally:
        try:
            os.remove(prueba)
        except Exception:
            pass


def _fmt_valor(v):
    """Formatea un número de compensación para usarlo en un nombre de layer:
    3.0 -> "3", 1.5 -> "1.5" (sin ceros decimales de más, sin puntos raros)."""
    v = round(float(v), 2)
    return str(int(v)) if v == int(v) else str(v)


def _limpiar_layer(doc, nombre_layer):
    """Borra cualquier entidad que ya exista en ese layer — necesario
    para que reprocesar el mismo archivo abierto no vaya acumulando
    resultados viejos junto a los nuevos."""
    nombre_layer = nombre_layer.upper()
    for e in _enumerar_msp_seguro(doc):
        try:
            if e.Layer.upper() == nombre_layer:
                e.Delete()
        except Exception:
            pass


def _limpiar_layers_de_posicion(doc, pos):
    """El layer de resultado ahora se llama '<posicion>_<compensacion>'
    (ej. "200_1.5"), así que si se reprocesa el mismo archivo con un
    espesor/pintura/caja distinto, el NOMBRE del layer cambia (la
    compensación es otra) y un borrado por nombre exacto ya no encuentra
    el layer viejo — quedaría huérfano con entidades viejas. Esto borra
    las entidades de cualquier layer que empiece por "<posicion>_", sin
    importar qué compensación tenía la vez anterior, y de paso borra la
    definición del layer ya vacío para no dejar basura en el dibujo."""
    prefijo = str(pos)
    capas_afectadas = set()
    for e in _enumerar_msp_seguro(doc):
        try:
            capa = e.Layer
        except Exception:
            continue
        if capa.split("_", 1)[0] == prefijo:
            capas_afectadas.add(capa)
            try:
                e.Delete()
            except Exception:
                pass
    for nombre_capa in capas_afectadas:
        try:
            doc.Layers.Item(nombre_capa).Delete()
        except Exception:
            pass  # capa "0"/actual/con algo más adentro no se puede borrar, no pasa nada


def _mover(entity, dx, dy=0.0):
    """Traslada una entidad (dx, dy) usando Move nativo de AutoCAD."""
    p1 = win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [0.0, 0.0, 0.0])
    p2 = win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [dx, dy, 0.0])
    entity.Move(p1, p2)


def _espejar_horizontal(doc):
    """Espeja horizontalmente (izquierda-derecha) TODAS las entidades del
    ModelSpace dado, REEMPLAZANDO cada una por su versión espejada (no
    deja las dos) — usado solo para el archivo PC, según pidió el
    usuario ("guardarlo invertido horizontalmente, un mirror")."""
    entidades = _enumerar_msp_seguro(doc)
    if not entidades:
        return
    min_x = max_x = None
    for e in entidades:
        try:
            mn, mx = e.GetBoundingBox()
        except Exception:
            continue
        if min_x is None:
            min_x, max_x = mn[0], mx[0]
        else:
            min_x = min(min_x, mn[0]); max_x = max(max_x, mx[0])
    if min_x is None:
        return
    eje_x = (min_x + max_x) / 2.0  # eje vertical por el centro del conjunto
    p1 = win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [eje_x, 0.0, 0.0])
    p2 = win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [eje_x, 1.0, 0.0])
    for e in entidades:
        try:
            espejo = e.Mirror(p1, p2)
            espejo.Layer = e.Layer
            espejo.color = e.color
            e.Delete()
        except Exception:
            pass


def _centrar_en_origen(doc):
    """Mueve TODAS las entidades del ModelSpace dado para que la ESQUINA
    inferior-izquierda de su bounding-box conjunto quede exactamente en
    (0,0,0) — no el centro geométrico. Todas las coordenadas quedan en
    positivo, como se ve en la imagen de referencia (UCS/origen pegado a
    la esquina de abajo-izquierda de la pieza). Se usa al guardar los
    archivos individuales (lite/PC/TAPA)."""
    entidades = _enumerar_msp_seguro(doc)
    if not entidades:
        return
    min_x = min_y = 1e18
    max_x = max_y = -1e18
    for e in entidades:
        try:
            mn, mx = e.GetBoundingBox()
        except Exception:
            continue
        min_x = min(min_x, mn[0]); max_x = max(max_x, mx[0])
        min_y = min(min_y, mn[1]); max_y = max(max_y, mx[1])
    if min_x > max_x:
        return  # ninguna entidad tenía bounding box válido
    cx = min_x
    cy = min_y
    for e in entidades:
        try:
            _mover(e, -cx, -cy)
        except Exception:
            pass


# ── Detección y validación de layers fuente (PERIMETRO/0100, OFFSET/BASE) ──

def _enumerar_msp_seguro(doc, intentos=6, espera=0.3):
    """Recorre ModelSpace de forma segura, pidiéndolo FRESCO desde `doc`
    en cada intento (no reutiliza el mismo objeto Python).

    Lo que pasaba: después de varias operaciones seguidas sobre el
    dibujo (offsets, limpiezas de layers viejos), el enumerador COM que
    pywin32 cachea en el objeto `ModelSpace` que ya tenías en una
    variable quedaba en mal estado, y NINGÚN reintento sobre ESE MISMO
    objeto lo arreglaba, ni esperando — porque el problema no era
    timing, era el objeto en sí. Pedir `doc.ModelSpace` de nuevo cada
    vez entrega un objeto fresco, sin ese enumerador viejo cacheado."""
    ultimo_error = None
    for intento in range(intentos):
        try:
            msp_fresco = doc.ModelSpace
            return list(msp_fresco)
        except pywintypes.com_error as ex:
            ultimo_error = ex
            time.sleep(espera * (intento + 1))
    raise RuntimeError(
        "No se pudo leer el contenido del dibujo (AutoCAD no respondió bien "
        f"al enumerar las entidades). Detalle: {ultimo_error}"
    )


def _layer_que_usa_la_app(nombre):
    n = (nombre or "").strip().upper()
    return (n in ALIAS_PERIMETRO or n in ALIAS_OFFSET or n == LAYER_NOTCH
            or geo_arte.es_layer_phantom(n) or es_layer_gunport(n))


def _convertir_polilineas_viejas(doc):
    """Cambia las polilíneas viejas (POLYLINE / AcDb2dPolyline) de los layers que usa la
    app por polilíneas livianas idénticas (lo mismo que CONVERTPOLY). Muchos dibujos
    llegan así y la app solo leía las livianas: decía "no se encontró el layer
    PERIMETRO" aunque estaba (RE 1915 003 030 A, 2026-12-18). Las suavizadas (fit/spline)
    o fuera del plano XY no se tocan: frenan con un mensaje claro."""
    convertidas = 0
    for e in _enumerar_msp_seguro(doc):
        try:
            if e.ObjectName != "AcDb2dPolyline" or not _layer_que_usa_la_app(_nombre_layer(e)):
                continue
        except Exception:
            continue
        capa = e.Layer
        if e.Type != 0:
            raise ValueError(
                f"La polilínea del layer {capa} es curva suavizada (fit/spline). Quítale el "
                "suavizado en AutoCAD (PEDIT → Decurve) y vuelve a procesar."
            )
        normal = list(e.Normal)
        if abs(normal[0]) > 1e-9 or abs(normal[1]) > 1e-9 or normal[2] < 0:
            raise ValueError(
                f"La polilínea del layer {capa} no está en el plano XY (está girada o volteada). "
                "Revísala en AutoCAD (UCS universal) y vuelve a procesar."
            )
        c = list(e.Coordinates)
        n = len(c) // 3
        verts = [(c[3 * k], c[3 * k + 1], e.GetBulge(k)) for k in range(n)]
        plano = [v for x, y, _ in verts for v in (x, y)]
        pl = _retry_com(lambda: doc.ModelSpace.AddLightWeightPolyline(
            win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, plano)))
        for k, (_, _, b) in enumerate(verts):
            if b:
                pl.SetBulge(k, b)
        pl.Closed = bool(e.Closed)
        pl.Elevation = e.Elevation
        pl.Layer = capa
        pl.color = e.color
        e.Delete()
        convertidas += 1
    return convertidas


def _es_poli_cerrada(e):
    """Polilínea cerrada, liviana o vieja (las viejas se convierten antes de procesar)."""
    return e.ObjectName in ("AcDbPolyline", "AcDb2dPolyline") and bool(e.Closed)


def _closed_polyline_por_alias(doc, aliases):
    """Todas las polilíneas cerradas cuyo layer coincide (sin distinguir
    mayúsculas) con alguno de los nombres en `aliases`."""
    return [
        e for e in _enumerar_msp_seguro(doc)
        if e.ObjectName == "AcDbPolyline" and _nombre_layer(e).upper() in aliases
    ]


def _nombre_layer(entity):
    try:
        return entity.Layer
    except Exception:
        return ""


def _entidad_unica_por_alias(doc, aliases, etiqueta):
    """Devuelve la ÚNICA polilínea cerrada cuyo layer sea alguno de
    `aliases` (ej. PERIMETRO/0100). Error duro (con humor) si no hay
    ninguna, si hay más de una, o si no está cerrada."""
    entidades = _closed_polyline_por_alias(doc, aliases)
    nombres = "/".join(sorted(aliases))
    if not entidades:
        # Decir qué hay en ese layer en vez de un "no se encontró" que confunde
        # (el layer puede existir con líneas sueltas, una spline o una polilínea 3D).
        tipos = {}
        for e in _enumerar_msp_seguro(doc):
            if _nombre_layer(e).upper() in aliases:
                t = e.ObjectName.replace("AcDb", "")
                tipos[t] = tipos.get(t, 0) + 1
        if tipos:
            hay = ", ".join(f"{n} {t}" for t, n in tipos.items())
            raise ValueError(
                f"El layer '{nombres}' existe pero no tiene una polilínea cerrada: tiene {hay}. "
                "Únelo en una sola polilínea cerrada (JOIN o PEDIT → Unir) y vuelve a procesar."
            )
        raise ValueError(
            f"No se encontró nada dibujado en el layer '{nombres}' (en el espacio modelo).\n"
            f"Verifica que la pieza esté en ese layer y no en el espacio papel."
        )
    if len(entidades) > 1:
        raise ValueError(
            f"El layer '{nombres}' debe tener una sola pieza, pero "
            f"encontré {len(entidades)}. Revisa el dibujo antes de seguir, bro."
        )
    entidad = entidades[0]
    if not entidad.Closed:
        raise ValueError(
            f"La polilínea de '{nombres}' no está cerrada.\n"
            "¿Esto quedó abierto o el vidrio también? Ciérrala e intenta de nuevo."
        )
    return entidad


def _entidad_opcional_por_alias(doc, aliases, etiqueta):
    """Como _entidad_unica_por_alias, pero devuelve None si el layer
    simplemente no existe (es opcional). Si SÍ existe, igual debe ser
    una sola pieza cerrada — si no, error duro."""
    entidades = _closed_polyline_por_alias(doc, aliases)
    if not entidades:
        return None
    return _entidad_unica_por_alias(doc, aliases, etiqueta)


# ── Notch ─────────────────────────────────────────────────────────────────

LAYER_NOTCH = "NOTCH"
COLOR_FUENTE_NOTCH = 3  # verde, como el notch que entregan dibujado


def _notch_del_dibujo(doc):
    """La polilínea ABIERTA del layer NOTCH, o None si el dibujo no trae notch.
    Si hay más de una o está cerrada, error claro: hoy se soporta un notch."""
    polis = [
        e for e in _enumerar_msp_seguro(doc)
        # La vieja (AcDb2dPolyline) cuenta para el paso 1; procesar_lites la convierte antes.
        if e.ObjectName in ("AcDbPolyline", "AcDb2dPolyline") and _nombre_layer(e).upper() == LAYER_NOTCH
    ]
    if not polis:
        return None
    if len(polis) > 1:
        raise ValueError(
            f"El layer NOTCH tiene {len(polis)} polilíneas y por ahora se soporta una sola. "
            "Revisa el dibujo, bro."
        )
    if polis[0].Closed:
        raise ValueError(
            "La polilínea del NOTCH está cerrada: debe ser abierta, con sus dos puntas "
            "pegadas al PERIMETRO."
        )
    return polis[0]


def _vertices(entidad):
    c = list(entidad.Coordinates)
    return [(c[2 * k], c[2 * k + 1], entidad.GetBulge(k)) for k in range(len(c) // 2)]


def _crear_polilinea_cerrada(doc, verts, layer, color):
    plano = [v for x, y, _ in verts for v in (x, y)]
    pl = _retry_com(lambda: doc.ModelSpace.AddLightWeightPolyline(
        win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, plano)))
    for k, (_, _, b) in enumerate(verts):
        if b:
            pl.SetBulge(k, b)
    pl.Closed = True
    _ensure_layer(doc, layer, color)  # sin esto el layer no existe y la entidad se queda en "0"
    _apply_layer_color([pl], layer, color)
    return pl


def _limpiar_layers_prefijo(doc, prefijo):
    """Borra lo dibujado en cualquier layer que empiece por `prefijo` (una sola pasada)."""
    prefijo = prefijo.upper()
    for e in _enumerar_msp_seguro(doc):
        try:
            if e.Layer.upper().startswith(prefijo):
                e.Delete()
        except Exception:
            pass


_CURVAS = {"AcDbPolyline", "AcDb2dPolyline", "AcDbLine", "AcDbArc", "AcDbCircle",
           "AcDbSpline", "AcDbEllipse"}


def _phantoms_del_dibujo(doc):
    """Las polilíneas cerradas del layer PHANTOM (o sus alias). Cualquier otra
    curva en ese layer (abierta, línea suelta, polilínea vieja) frena: el arte
    necesita contornos cerrados, igual que en la app de artes."""
    curvas = [
        e for e in _enumerar_msp_seguro(doc)
        if geo_arte.es_layer_phantom(_nombre_layer(e)) and e.ObjectName in _CURVAS
    ]
    malas = [e for e in curvas if not _es_poli_cerrada(e)]
    if malas:
        raise ValueError(
            f"El layer PHANTOM tiene {len(malas)} curva(s) que no son polilíneas cerradas "
            "(abiertas, líneas sueltas o polilíneas viejas). Únelas/ciérralas (PEDIT o JOIN) "
            "para poder crear el arte."
        )
    return curvas


LAYER_GUNPORT_TECO = "TECOFLEX_GUNPORT"  # no empieza por GUN/GLU: no se confunde con el gunport


def es_layer_gunport(nombre):
    n = (nombre or "").strip().upper()
    return n.startswith("GLU") or n.startswith("GUN")


def _gunports_del_dibujo(doc):
    """Los huecos del gunport (layer que empieza por GLU o GUN): círculos o
    polilíneas cerradas. Cotas y textos de ese layer se ignoran; una curva abierta frena."""
    curvas = [
        e for e in _enumerar_msp_seguro(doc)
        if es_layer_gunport(_nombre_layer(e)) and e.ObjectName in _CURVAS
    ]
    malas = [e for e in curvas
             if not (e.ObjectName == "AcDbCircle" or _es_poli_cerrada(e))]
    if malas:
        raise ValueError(
            f"El layer del gunport tiene {len(malas)} curva(s) que no son círculos ni polilíneas "
            "cerradas. Ciérralas (PEDIT o JOIN) para poder procesar."
        )
    return curvas


def _archivos_abiertos_en_acad(acad):
    """Rutas (normalizadas) de todos los dibujos abiertos en AutoCAD."""
    rutas = set()
    docs = _retry_cualquier_error(lambda: acad.Documents)
    for i in range(_retry_cualquier_error(lambda: docs.Count)):
        try:
            rutas.add(os.path.normcase(os.path.abspath(
                _retry_cualquier_error(lambda: docs.Item(i).FullName, intentos=4, espera=0.3))))
        except Exception:
            pass
    return rutas


def _nombres_de_salida(base, pieza, pieza_sim, posiciones, lites_con_notch, modo_accesorio,
                       cantidad_pc, notch_accesorio, pu, hay_arte):
    """Los nombres de archivo que va a escribir procesar_lites (mismas reglas que
    el guardado de abajo: normal, simétrico, MAQ/UQ con notch, comparativo, arte)."""
    piezas = [pieza] + ([pieza_sim] if pieza_sim else [])
    # (código, prefijo con notch, ¿sale solo la versión con notch?)
    codigos = [(str(p // 100), "MAQ" if p in lites_con_notch else None, False) for p in posiciones]
    if modo_accesorio in ("PC", "PC_AL"):
        pcs = [f"PC{i}" for i in range(1, cantidad_pc + 1)] if cantidad_pc > 1 else ["PC"]
        codigos += [(c, "UQ" if notch_accesorio else None, notch_accesorio) for c in pcs]
    if modo_accesorio in ("PC", "AL", "PC_AL"):
        codigos.append(("9", "MAQ" if notch_accesorio else None, notch_accesorio))
    if pu:
        codigos.append(("PU", None, False))
    nombres = [f"{base}{pieza}_comparativo.dxf"]
    for codigo, prefijo_notch, solo_notch in codigos:
        for pz in piezas:
            if not solo_notch:
                nombres.append(f"{base}{codigo}{pz}.dxf")
            if prefijo_notch:
                nombres.append(f"{prefijo_notch}{base}{codigo}{pz}.dxf")
    if hay_arte:
        nombres.append(f"ARTE{base}{pieza}.dwg")
    return nombres


def info_dibujo(acad_doc: dict) -> dict:
    """Lo que la pantalla necesita saber del dibujo antes de preguntar: si trae
    NOTCH y cuántos PHANTOM (arte automático: 1 = banda, 2 = banda + degradé)."""
    pythoncom.CoInitialize()
    _registrar_filtro_com()
    _, doc = _get_live_doc(acad_doc)
    # Un PHANTOM mal dibujado se avisa desde ya, no después de llenar todo el cajetín.
    error_phantom = None
    try:
        n_phantom = len(_phantoms_del_dibujo(doc))
    except ValueError as ex:
        n_phantom, error_phantom = 0, str(ex)
    error_gunport = None
    try:
        n_gunport = len(_gunports_del_dibujo(doc))
    except ValueError as ex:
        n_gunport, error_gunport = 0, str(ex)
    return {"hay_notch": _notch_del_dibujo(doc) is not None,
            "hay_phantom": n_phantom > 0 or bool(error_phantom), "n_phantom": n_phantom,
            "error_phantom": error_phantom, "hay_gunport": n_gunport > 0, "n_gunport": n_gunport,
            "error_gunport": error_gunport}


# ── Proceso principal ─────────────────────────────────────────────────────

def procesar_lites(acad_doc: dict, tiene_tecoflex: bool, lites: list,
                    codigo_vehiculo: str, version: str, letra: str,
                    tipo_pieza: str, carpeta_destino: str,
                    pieza_grande: bool = False, modo_accesorio: str = None,
                    cantidad_pc: int = 0, pacha: bool = False,
                    pu: bool = False, simetria: bool = False,
                    notch_accesorio: bool = False, arte_cajetin: dict = None,
                    gunport_tecoflex: bool = False) -> dict:
    """
    lites: lista de dicts, uno por lite (posición 100, 200, 300...):
        {"posicion": 100, "tipo_cristal": "SODALIME_WHITE", "espesor": 8,
         "pintura": bool, "caja": bool}

    codigo_vehiculo/version/letra/tipo_pieza: arman el nombre de los
        archivos de salida (todos en DXF). Por lite: codigo+version+letra
        +<posicion/100>+tipo_pieza (ej. "1890"+"000"+"A"+"2"+"001" =
        "1890000A2001.dxf" para el lite 200). TAPA: mismo esquema con "9"
        en vez del dígito de posición ("1890000A9001.dxf"). PC: "PC" en
        vez del dígito ("1890000APC001.dxf"). PU: "PU" en vez del dígito
        ("1890000APU001.dxf"). Comparativo: la base + tipo de pieza +
        "_comparativo.dxf".

    pieza_grande: True = grande/mediana, False = pequeña. Define tanto
        la compensación de cada lite (tabla) como la lógica de la TAPA.

    modo_accesorio: None (no aplica), "PC", "AL" o "PC_AL".
        - "PC": se generan `cantidad_pc` layers PC_1..PC_n con offset
          hacia adentro (PC_1 = cantidad_pc+3, bajando de a 1 hasta 4 en
          el último), cada uno independiente (nunca encadenado), + un
          archivo PC aparte con todos esos layers. TAPA = 1mm hacia
          afuera de la fuente del resto (fórmula de siempre).
        - "AL": no genera layers PC. Requiere tiene_tecoflex (una pieza
          sin TECOFLEX no puede ir en AL). TAPA = copia EXACTA de
          PERIMETRO, sin ningún offset (0mm) — regla distinta a PC.
        - "PC_AL": genera layers PC_1..PC_n igual que "PC" (requiere
          tiene_tecoflex, igual que AL). TAPA con la lógica de AL (copia
          exacta de PERIMETRO) — regla confirmada por Andrés 7-oct-2026.
        Todos generan siempre el archivo TAPA (con la fórmula que le
        corresponda).

    pacha: True/False, global (como tecoflex). SOLO cambia el lite 100:
        si es pacha, el lite 100 compensa desde TECOFLEX en vez de
        PERIMETRO crudo (única excepción a la regla de "el lite 100
        nunca pasa por tecoflex"). Requiere tiene_tecoflex=True — no
        tiene sentido un PACHA sin TECOFLEX (se valida abajo). No afecta
        a ningún otro lite, ni a PC, ni a TAPA.

    pu: True/False, independiente de PC/AL/PC_AL. Si True, genera un
        layer y archivo PU adicional: 10mm hacia AFUERA de "la fuente
        del resto" (`fuente_resto` — TECOFLEX de la base si hay tecoflex,
        si no el OFFSET si existe, si no el PERIMETRO). Mismo criterio de
        fuente que ya usan el resto de lites/PC/TAPA, solo cambia la
        magnitud (10mm en vez de la compensación de la tabla o 1mm).

    Detección de layers fuente: PERIMETRO (o su alias "0100") SIEMPRE
    debe existir, una sola pieza cerrada — es la fuente del lite 100.
    Si ADEMÁS existe un layer OFFSET (o su alias "BASE", también una
    sola pieza cerrada), TODO LO DEMÁS (los otros lites, PC, TAPA, PU) sale
    de OFFSET en vez de PERIMETRO — el lite 100 es la única excepción,
    siempre sale de PERIMETRO (salvo PACHA, ver arriba). Si TECOFLEX
    está activo, se calcula por separado para cada fuente (PERIMETRO ->
    layer TECOFLEX, OFFSET -> layer TECOFLEX_BASE).

    caso (por lite, solo si tiene pintura): 1 o 2. Caso 2 = todo igual.
        Caso 1 = mismo resultado, pero el archivo de ese lite se guarda
        espejado horizontalmente.

    simetria: True/False. Además de los archivos normales, guarda la
        pieza contraria de cada lite, PC, TAPA y PU: el ESPEJO del archivo
        normal (si el normal ya iba espejado, como PC o un lite Caso 1, el
        simétrico queda sin espejar), con el tipo de pieza par en el
        nombre (PARES_SIMETRIA, ej. 001 -> 002). El comparativo no cambia.

    Notch (si el dibujo trae layer NOTCH, ver notch.py): cada lite con
        Notch marcado (cfg["caja"]) sale DOS veces: normal y con notch. La
        versión con notch se compensa igual, pero desde su fuente con el
        notch aplicado (trim + fillet r3 + join). notch_accesorio=True hace
        lo mismo con PC (hacia adentro) y TAPA (TAPA con notch = 2 mm más
        hacia afuera que la normal). PU nunca lleva notch. Los archivos con
        notch llevan "MAQ" delante del nombre, el PC "UQ".

    Arte (si el dibujo trae layer PHANTOM, ver arte.py): se crea solo, sin
        preguntar, en ARTE<base><pieza>.dwg. Contorno = TECOFLEX si hay tecoflex,
        si no PERIMETRO; con notch, ese contorno con el notch (un solo arte). Con
        Simetría es un solo arte con los dos códigos en el cajetín.
        arte_cajetin: los datos del cajetín que llenó el usuario (lo vacío se
        completa con los datos de la pieza, ver arte.valores_cajetin).

    Gunport (layer que empieza por GLU o GUN, círculos o polilíneas cerradas):
        el hueco va en TODAS las salidas, en el mismo layer de cada resultado.
        Base B = el hueco dibujado; con gunport_tecoflex, B = hueco 3 mm más
        grande (layer TECOFLEX_GUNPORT). Lites: B fijo. PC (todos): B +1 (crece).
        TAPA de PC: B -1. TAPA AL / PC y AL: B -2. PU: B -10. Arte: B en PLANES.
        (Reglas de PRUEBAS 6.dwg, confirmadas por Andrés 2026-11-23.)

    PC / TAPA con notch (notch_accesorio): sale SOLO la versión con notch.
    La TAPA con notch tiene el mismo tamaño que la normal.

    Devuelve:
        {"main_output", "archivos_lites", "comparativo_output",
         "archivo_pc", "archivos_pc", "archivo_tapa", "archivo_pu", "archivos_simetricos",
         "archivos_notch", "archivo_arte", "detalle_arte", "detalle", "warnings"}
    """
    if modo_accesorio in ("AL", "PC_AL") and not tiene_tecoflex:
        raise ValueError(
            "AL (solo o combinado con PC) necesita que la pieza tenga "
            "TECOFLEX — lo que no tiene TECOFLEX no tiene AL, bro. "
            "Revisa esa respuesta."
        )
    if modo_accesorio in ("PC", "PC_AL") and (not isinstance(cantidad_pc, int) or cantidad_pc < 1):
        raise ValueError("La cantidad de PC debe ser un número entero de 1 para arriba.")
    if pacha and not tiene_tecoflex:
        raise ValueError(
            "PACHA necesita que la pieza tenga TECOFLEX — no puede haber "
            "PACHA sin TECOFLEX, revisa esa respuesta, bro."
        )
    tipo_pieza_sim = tipo_pieza_simetrico(tipo_pieza) if simetria else None
    if simetria and not tipo_pieza_sim:
        raise ValueError(
            f"El tipo de pieza {tipo_pieza} no tiene simétrico (no es una pieza "
            "LH/RH). Desmarca Simetría o revisa el código de pieza."
        )
    for cfg in lites:
        if cfg.get("pintura") and cfg.get("caso") not in (1, 2):
            raise ValueError(f"Lite {cfg['posicion']}: con pintura hay que elegir Caso 1 o Caso 2.")

    pythoncom.CoInitialize()
    _registrar_filtro_com()
    acad, doc = _get_live_doc(acad_doc)
    original_path = str(acad_doc.get("path", doc.FullName))

    # Si el dibujo nunca se ha guardado en disco (ej. "Drawing1.dwg" recién
    # creado), AutoCAD no le da una ruta real — mejor decirlo claro que
    # dejar que la validación de carpeta de abajo tire un error críptico
    # de "la carpeta '' no existe".
    if not os.path.isabs(original_path):
        raise RuntimeError(
            "El archivo abierto en AutoCAD todavía no se ha guardado en disco "
            f"(aparece como '{original_path}', sin carpeta real). Guárdalo "
            "primero en AutoCAD (Ctrl+S) eligiendo dónde y con qué nombre, y "
            "vuelve a intentar."
        )

    # Verificar permisos ANTES de tocar el dibujo — si esto va a fallar,
    # mejor saberlo ya que ofsetear todo y descubrirlo al final.
    _verificar_carpeta_escribible(original_path, "Archivo principal", es_carpeta=False)
    _verificar_carpeta_escribible(carpeta_destino, "Carpeta de destino", es_carpeta=True)

    convertidas = _convertir_polilineas_viejas(doc)
    perimetro = _entidad_unica_por_alias(doc, ALIAS_PERIMETRO, "PERIMETRO")
    offset_entity = _entidad_opcional_por_alias(doc, ALIAS_OFFSET, "OFFSET")
    hay_offset = offset_entity is not None

    mn, mx = perimetro.GetBoundingBox()
    ancho_pieza = mx[0] - mn[0]

    warnings = []
    detalle = []

    # ── TECOFLEX ───────────────────────────────────────────────────────────
    # El lite 100 NUNCA usa tecoflex — compensa directo sobre el PERIMETRO
    # crudo. Aun así, si tiene_tecoflex está activo, se calcula igual el
    # offset de 3mm desde PERIMETRO (layer TECOFLEX) SOLO para poder verlo
    # en el archivo comparativo — no alimenta ningún cálculo real.
    fuente_100 = perimetro
    tecoflex_100_layer = None
    tecoflex_100_entity = None
    if tiene_tecoflex:
        _ensure_layer(doc, "TECOFLEX", COLOR_RED)
        _limpiar_layer(doc, "TECOFLEX")
        try:
            result = _offset_entity(perimetro, -3.0)
        except Exception as ex:
            raise RuntimeError(f"TECOFLEX falló: {ex}")
        _apply_layer_color(result, "TECOFLEX", COLOR_RED)
        tecoflex_100_layer = "TECOFLEX"
        tecoflex_100_entity = result[0]

    if pacha:
        # PACHA: única excepción a "el lite 100 nunca pasa por tecoflex".
        # Ya se validó arriba que pacha siempre viene con tiene_tecoflex
        # =True, así que tecoflex_100_entity siempre existe acá.
        fuente_100 = tecoflex_100_entity

    # Fuente de "el resto" (todo menos el lite 100): PERIMETRO si no hay
    # OFFSET (todo funciona como antes, una sola fuente); si hay OFFSET,
    # sale de ahí en vez de PERIMETRO. OJO: esto es independiente de si
    # hay TECOFLEX — a diferencia del lite 100 (que NUNCA pasa por
    # TECOFLEX), "el resto" SÍ debe pasar por TECOFLEX cuando está activo,
    # exista o no un OFFSET separado.
    base_resto = offset_entity if hay_offset else perimetro
    tecoflex_resto_layer = None
    if tiene_tecoflex:
        if hay_offset:
            _ensure_layer(doc, "TECOFLEX_BASE", COLOR_RED)
            _limpiar_layer(doc, "TECOFLEX_BASE")
            try:
                result_base = _offset_entity(offset_entity, -3.0)
            except Exception as ex:
                raise RuntimeError(f"TECOFLEX sobre OFFSET falló: {ex}")
            _apply_layer_color(result_base, "TECOFLEX_BASE", COLOR_RED)
            fuente_resto = result_base[0]
            tecoflex_resto_layer = "TECOFLEX_BASE"
        else:
            # Sin OFFSET, "el resto" comparte la misma base que el lite 100
            # (PERIMETRO) — pero a diferencia del lite 100, si hay TECOFLEX
            # sí debe compensar desde ahí. Bug real corregido acá: antes
            # esto quedaba en `fuente_100` (PERIMETRO crudo), saltándose el
            # TECOFLEX por completo cuando no había OFFSET.
            fuente_resto = tecoflex_100_entity
            tecoflex_resto_layer = tecoflex_100_layer
    else:
        fuente_resto = base_resto

    # ── Fuentes con notch (todas antes de offsetear, para frenar temprano) ──
    notch_entity = _notch_del_dibujo(doc)
    hay_notch = notch_entity is not None
    if notch_accesorio and modo_accesorio in ("PC", "AL", "PC_AL") and not hay_notch:
        raise ValueError("Marcaste notch en PC/AL, pero el dibujo no tiene layer NOTCH.")
    notch_accesorio = notch_accesorio and modo_accesorio in ("PC", "AL", "PC_AL")
    lites_con_notch = {cfg["posicion"] for cfg in lites if cfg.get("caja")} if hay_notch else set()
    if not hay_notch and any(cfg.get("caja") for cfg in lites):
        warnings.append(
            "Hay lites con Notch marcado, pero el dibujo no tiene layer NOTCH: "
            "solo se aplicó la compensación de notch, sin el recorte."
        )

    # Nombres y handles como texto desde ya: leerlos de AutoCAD más adelante,
    # mientras guarda archivos, es donde aparecía "La llamada fue rechazada".
    capa_perimetro = perimetro.Layer
    capa_base_resto = base_resto.Layer
    h_perimetro = perimetro.Handle
    h_resto = fuente_resto.Handle

    fuentes_notch = {}  # Handle de la fuente -> polilínea con el notch aplicado
    capas_notch = {}    # Handle de la fuente -> nombre del layer de su versión con notch
    # Tecoflex -> base cruda de la que sale. Con notch, el tecoflex sigue el borde
    # real del vidrio: primero se recorta el notch en la base cruda y DESPUÉS se
    # hacen los 3 mm (el notch también se corre 3 mm). Regla de Andrés 2026-11-23.
    origen_teco = {}
    if tiene_tecoflex:
        origen_teco[tecoflex_100_entity.Handle] = perimetro
        if hay_offset:
            origen_teco[fuente_resto.Handle] = offset_entity

    def _con_notch(fuente):
        """La fuente con el notch aplicado (se calcula una vez por fuente)."""
        clave = fuente.Handle
        if clave not in fuentes_notch:
            capa = fuente.Layer
            capas_notch[clave] = f"NOTCH_{capa}"
            if clave in origen_teco:
                cruda_n = _con_notch(origen_teco[clave])
                try:
                    res = _offset_entity(cruda_n, -3.0)
                except Exception as ex:
                    raise ValueError(f"Notch: no se pudo hacer el tecoflex de 3 mm sobre la pieza con notch ({ex}).")
                _ensure_layer(doc, capas_notch[clave], COLOR_FUENTE_NOTCH)
                _apply_layer_color(res, capas_notch[clave], COLOR_FUENTE_NOTCH)
                fuentes_notch[clave] = res[0]
                return fuentes_notch[clave]
            try:
                verts = geo_notch.fuente_con_notch(
                    _vertices(fuente), _vertices(notch_entity), nombre_fuente=capa
                )
            except geo_notch.NotchError as ex:
                raise ValueError(f"Notch: {ex}")
            fuentes_notch[clave] = _crear_polilinea_cerrada(doc, verts, capas_notch[clave], COLOR_FUENTE_NOTCH)
        return fuentes_notch[clave]

    if hay_notch:
        _limpiar_layers_prefijo(doc, "NOTCH_")
        for pos in lites_con_notch:
            _con_notch(fuente_100 if pos == 100 else fuente_resto)
        if notch_accesorio:
            _con_notch(perimetro if modo_accesorio in ("AL", "PC_AL") else fuente_resto)
            if modo_accesorio in ("PC", "PC_AL"):
                _con_notch(fuente_resto)

    # ── Gunport: base B de cada hueco (con tecoflex, 3 mm más grande) ─────────
    gunports = _gunports_del_dibujo(doc)
    _limpiar_layer(doc, LAYER_GUNPORT_TECO)
    bases_gunport = []
    if gunports and gunport_tecoflex:
        _ensure_layer(doc, LAYER_GUNPORT_TECO, COLOR_RED)
        for g in gunports:
            try:
                res = _offset_outward(g, 3.0)
            except Exception as ex:
                raise RuntimeError(f"Tecoflex del gunport falló: {ex}")
            _apply_layer_color(res, LAYER_GUNPORT_TECO, COLOR_RED)
            bases_gunport.append(res[0])
    else:
        bases_gunport = list(gunports)
    for b in bases_gunport:
        lo, hi = b.GetBoundingBox()
        if not (mn[0] < lo[0] and mn[1] < lo[1] and hi[0] < mx[0] and hi[1] < mx[1]):
            warnings.append("Gunport: hay un hueco que se sale del PERIMETRO. Revisa el dibujo.")

    def _agregar_gunport(layer, delta):
        """Pone el hueco de cada gunport en el layer del resultado (así va en su
        archivo, espejo y comparativo). delta > 0: el hueco crece; < 0: se achica."""
        for b in bases_gunport:
            if delta > 0:
                ents = _offset_outward(b, delta)
            elif delta < 0:
                ents = _offset_entity(b, -abs(delta))
            else:
                ents = [b.Copy()]
            _apply_layer_color(ents, layer, COLOR_RESULTADO)

    # ── Arte (si hay PHANTOM): se valida aquí, antes de los offsets, para frenar
    #    temprano; el archivo se crea al final, en una copia aparte.
    plan_arte = None
    phantoms = _phantoms_del_dibujo(doc)
    if phantoms:
        if not geo_arte.ruta_cajetin():
            raise ValueError(
                "El dibujo trae PHANTOM (arte automático) pero no se encontró el DWG de "
                "cajetines (LAYERS Y CAJETINES 1.dwg) en la red. Revisa la conexión a la red."
            )
        contorno_arte = tecoflex_100_entity if tiene_tecoflex else perimetro
        if hay_notch:
            contorno_arte = _con_notch(contorno_arte)
        try:
            val = geo_arte.validar_phantoms(_vertices(contorno_arte), [_vertices(p) for p in phantoms])
        except geo_arte.ArteError as ex:
            raise ValueError(f"Arte: {ex}")
        orden = [val["afuera"]] + ([val["adentro"]] if val["adentro"] is not None else [])
        plan_arte = {
            "h_contorno": contorno_arte.Handle,
            "h_phantoms": [phantoms[i].Handle for i in orden],
            "h_logos": [e.Handle for e in _enumerar_msp_seguro(doc)
                        if geo_arte.es_layer_logo(_nombre_layer(e))],
            "h_gunport": [b.Handle for b in bases_gunport],
            "contorno": ("TECOFLEX" if tiene_tecoflex else "PERIMETRO") + (" con notch" if hay_notch else ""),
            "degrade": val["degrade"],
            "gap": val["gap"],
        }
        warnings.extend(f"Arte: {a}" for a in val["avisos"])
        radios = geo_arte.radios_menores(_vertices(perimetro))
        if radios:
            warnings.append(
                f"Arte: el PERIMETRO tiene radios menores a {geo_arte.RADIO_MIN:g} mm "
                f"(mínimo {radios[0]} mm). El arte se creó igual."
            )

    # ── Archivos de salida abiertos en AutoCAD: AutoCAD no deja reemplazarlos
    #    ("Error saving the document") y antes eso salía como aviso al final, con
    #    el archivo sin crear. Se frena aquí, antes de calcular nada. No se cierran
    #    solos: pueden tener trabajo del usuario.
    abiertos = _archivos_abiertos_en_acad(acad)
    en_uso = [
        n for n in _nombres_de_salida(
            f"{codigo_vehiculo}{version}{letra}", tipo_pieza, tipo_pieza_sim,
            [cfg["posicion"] for cfg in lites], lites_con_notch, modo_accesorio,
            cantidad_pc, notch_accesorio, pu, plan_arte is not None)
        if os.path.normcase(os.path.join(carpeta_destino, n)) in abiertos
    ]
    if en_uso:
        raise ValueError(
            "Estos archivos de salida están abiertos en AutoCAD y no se pueden reemplazar: "
            + ", ".join(en_uso) + ". Ciérralos en AutoCAD y vuelve a procesar."
        )

    def _nombre_base(pos):
        """El nombre real del layer PERIMETRO/OFFSET (o sus alias) que le
        toca a este lite — usado para elegir qué capa base copiar en el
        comparativo."""
        return capa_perimetro if pos == 100 else capa_base_resto

    def _nombre_tecoflex(pos):
        """El layer TECOFLEX que le corresponde a este lite para el
        comparativo (None si tecoflex no está activo)."""
        return tecoflex_100_layer if pos == 100 else tecoflex_resto_layer

    # ── Compensación por lite (todos parten de su fuente, sin encadenar) ──
    resultados_por_lite = []
    for cfg in lites:
        pos = cfg["posicion"]
        fuente = fuente_100 if pos == 100 else fuente_resto

        try:
            comp = compensacion.obtener_compensacion(
                cfg["tipo_cristal"], cfg["espesor"],
                cfg["pintura"], cfg["caja"], pieza_grande,
            )
        except ValueError as ex:
            raise ValueError(f"Lite {pos}: {ex}")

        # Nombre del layer = posicion_compensacion (ej. "200_1.5") para que
        # se vea de una en AutoCAD cuánto se compensó esa pieza, sin tener
        # que consultar la tabla de resultado aparte.
        layer_resultado = f"{pos}_{_fmt_valor(comp['valor'])}"
        # Una sola pasada de limpieza (no dos seguidas): recorrer y borrar
        # ModelSpace dos veces seguidas revienta el enumerador COM de AutoCAD.
        _limpiar_layers_de_posicion(doc, pos)
        _ensure_layer(doc, layer_resultado, COLOR_RESULTADO)

        if comp["aplica"] and comp["valor"] > 0:
            resultado_ents = _offset_outward(fuente, comp["valor"])
        else:
            resultado_ents = [fuente.Copy()]
            warnings.append(
                f"Lite {pos}: sin compensación aplicable (matado de "
                "filos) — no hay nada extra que maquinar aparte del "
                "offset base."
            )

        _apply_layer_color(resultado_ents, layer_resultado, COLOR_RESULTADO)
        _agregar_gunport(layer_resultado, 0)  # en los lites el hueco queda fijo

        # Con notch: misma compensación, pero desde la fuente con el notch aplicado.
        layer_notch = None
        if pos in lites_con_notch:
            fuente_n = _con_notch(fuente)
            layer_notch = f"{layer_resultado}_NOTCH"
            _ensure_layer(doc, layer_notch, COLOR_RESULTADO)
            if comp["aplica"] and comp["valor"] > 0:
                notch_ents = _offset_outward(fuente_n, comp["valor"])
            else:
                notch_ents = [fuente_n.Copy()]
            _apply_layer_color(notch_ents, layer_notch, COLOR_RESULTADO)
            _agregar_gunport(layer_notch, 0)

        resultados_por_lite.append({
            "posicion": pos,
            "compensacion_mm": comp["valor"],
            "layer_resultado": layer_resultado,
            "layer_notch": layer_notch,
            "base_layer_name": _nombre_base(pos),
            "tecoflex_layer_name": _nombre_tecoflex(pos),
            "fuente_notch_layer": capas_notch[fuente.Handle] if layer_notch else None,
            # Caso 1 (solo con pintura): mismo resultado, archivo espejado.
            "espejar": bool(cfg.get("pintura")) and cfg.get("caso") == 1,
        })
        detalle.append({
            "posicion": pos,
            "compensacion_mm": comp["valor"],
            "aplica": comp["aplica"],
        })

    # ── PC (layers PC_1..PC_n, cada uno independiente desde fuente_resto) ──
    # Fuente: si hay tecoflex, sale del tecoflex de "el resto" (TECOFLEX o
    # TECOFLEX_BASE, lo que sea que fuente_resto ya represente); si no hay
    # tecoflex, sale directo del OFFSET/PERIMETRO que le toque.
    #
    # La tabla de magnitudes (PC_1=cantidad+3, bajando de a 1 hasta 4) es
    # la distancia TOTAL desde la base cruda (antes de tecoflex) — el
    # tecoflex YA representa 3mm de esa distancia. Si hay tecoflex,
    # `fuente_resto` ya está 3mm adentro, así que solo hay que ofsetear
    # el resto (total-3) DESDE ahí — si se le aplicara el total completo
    # otra vez sobre algo que ya tiene el tecoflex encima, quedaría 3mm
    # de más (bug real que hubo aquí). Sin tecoflex, `fuente_resto` es la
    # base cruda, así que ahí sí se aplica el total completo.
    # Ej. cantidad=2, con tecoflex: PC_1 = tecoflex -2mm, PC_2 = tecoflex -1mm
    # (2+3=5 y 1+3=4 en total desde la base cruda, cuadra con la tabla).
    layers_pc = []
    if modo_accesorio in ("PC", "PC_AL"):
        totales_pc = list(range(cantidad_pc + 3, 3, -1))  # distancia total desde la base cruda
        for i, total in enumerate(totales_pc, start=1):
            layer_pc = f"PC_{i}"
            dist = (total - 3) if tiene_tecoflex else total
            _ensure_layer(doc, layer_pc, COLOR_RESULTADO)
            _limpiar_layer(doc, layer_pc)
            try:
                resultado_pc = _offset_entity(fuente_resto, -abs(dist))
            except Exception as ex:
                raise RuntimeError(f"PC_{i} (offset {dist}mm) falló: {ex}")
            _apply_layer_color(resultado_pc, layer_pc, COLOR_RESULTADO)
            _agregar_gunport(layer_pc, 1.0)  # PC: el hueco crece 1 mm
            layers_pc.append(layer_pc)

    # PC con notch: la misma escalera hacia adentro, desde la fuente del resto con notch.
    layers_pc_notch = []
    if notch_accesorio and layers_pc:
        fuente_n = _con_notch(fuente_resto)
        for i, total in enumerate(totales_pc, start=1):
            layer_pc = f"PC_{i}_NOTCH"
            dist = (total - 3) if tiene_tecoflex else total
            _ensure_layer(doc, layer_pc, COLOR_RESULTADO)
            _limpiar_layer(doc, layer_pc)
            try:
                resultado_pc = _offset_entity(fuente_n, -abs(dist))
            except Exception as ex:
                raise RuntimeError(f"PC_{i} con notch (offset {dist}mm) falló: {ex}")
            _apply_layer_color(resultado_pc, layer_pc, COLOR_RESULTADO)
            _agregar_gunport(layer_pc, 1.0)
            layers_pc_notch.append(layer_pc)

    # ── TAPA (siempre que se eligió PC, AL o PC_AL) ───────────────────────
    # La fórmula depende del modo de accesorio (regla nueva, no tiene nada
    # que ver con PACHA):
    #   - PC: 1mm hacia AFUERA de la fuente de "el resto" (fuente_resto ya
    #     es el tecoflex de esa base si tiene tecoflex, o la base cruda si
    #     no) — ya no depende de si la pieza es grande o pequeña.
    #   - AL y PC_AL: copia EXACTA de PERIMETRO, sin ningún offset (0mm) —
    #     si AL está en la selección, la TAPA va con la lógica de AL.
    layer_tapa = None
    tapa_es_al = modo_accesorio in ("AL", "PC_AL")
    if modo_accesorio in ("PC", "AL", "PC_AL"):
        layer_tapa = "TAPA"
        _ensure_layer(doc, layer_tapa, COLOR_RESULTADO)
        _limpiar_layer(doc, layer_tapa)
        if tapa_es_al:
            tapa_ents = [perimetro.Copy()]
        else:
            tapa_ents = _offset_outward(fuente_resto, 1.0)
        _apply_layer_color(tapa_ents, layer_tapa, COLOR_RESULTADO)
        _agregar_gunport(layer_tapa, -2.0 if tapa_es_al else -1.0)  # TAPA AL -2, TAPA de PC -1

    # TAPA con notch: la MISMA fórmula y tamaño que la normal, desde la fuente con
    # notch (antes iba 2 mm más; Andrés 2026-11-23). AL: PERIMETRO con notch;
    # PC: fuente del resto con notch + 1.
    layer_tapa_notch = None
    if notch_accesorio and layer_tapa:
        layer_tapa_notch = "TAPA_NOTCH"
        _ensure_layer(doc, layer_tapa_notch, COLOR_RESULTADO)
        _limpiar_layer(doc, layer_tapa_notch)
        if tapa_es_al:
            tapa_notch_ents = [_con_notch(perimetro).Copy()]
        else:
            tapa_notch_ents = _offset_outward(_con_notch(fuente_resto), 1.0)
        _apply_layer_color(tapa_notch_ents, layer_tapa_notch, COLOR_RESULTADO)
        _agregar_gunport(layer_tapa_notch, -2.0 if tapa_es_al else -1.0)

    # ── PU (independiente de PC/AL/PC_AL) ─────────────────────────────────
    # 10mm hacia AFUERA de "la fuente del resto" (fuente_resto), el mismo
    # criterio de fuente que ya usan el resto de lites/PC/TAPA: TECOFLEX de
    # la base si hay tecoflex, si no el OFFSET si existe, si no el
    # PERIMETRO. Solo cambia la magnitud (10mm fijo).
    layer_pu = None
    if pu:
        layer_pu = "PU"
        _ensure_layer(doc, layer_pu, COLOR_RESULTADO)
        _limpiar_layer(doc, layer_pu)
        try:
            pu_ents = _offset_outward(fuente_resto, 10.0)
        except Exception as ex:
            raise RuntimeError(f"PU (offset 10mm) falló: {ex}")
        _apply_layer_color(pu_ents, layer_pu, COLOR_RESULTADO)
        _agregar_gunport(layer_pu, -10.0)  # PU: el hueco se cierra 10 mm

    # ── Guardar archivo principal (todo junto, como hoy) ─────────────────
    # Si esto falla, se corta TODO el proceso acá mismo: generar los
    # archivos de lite/PC/TAPA/comparativo a partir de un archivo que
    # nunca se guardó bien solo producía una cascada de errores confusos
    # más adelante (WinError 2 al copiar un archivo mal escrito).
    _purgar_dibujo(doc)
    try:
        _retry_com(lambda: doc.SaveAs(str(original_path)))
    except Exception as ex:
        raise RuntimeError(_traducir_error_guardado(ex))
    main_output = original_path

    nombre_base = f"{codigo_vehiculo}{version}{letra}"  # sin tipo_pieza ni dígito/código de posición

    # Pieza contraria (Simetría): el espejo del archivo normal, con el tipo de
    # pieza par en el nombre. Espejo de un archivo que ya iba espejado (PC,
    # lite Caso 1) = sin espejar.
    archivos_simetricos = []

    def _guardar_simetrico(etiqueta, codigo, layers, espejar_normal, prefijo=""):
        if not tipo_pieza_sim:
            return
        destino_sim = str(Path(carpeta_destino) / f"{prefijo}{nombre_base}{codigo}{tipo_pieza_sim}.dxf")
        try:
            _guardar_solo_layers(acad, original_path, destino_sim, layers, espejar=not espejar_normal)
            archivos_simetricos.append({"etiqueta": etiqueta, "ruta": destino_sim})
        except Exception as ex:
            warnings.append(f"{etiqueta} simétrico: no se pudo guardar: {ex}")

    # Versión con notch: mismo nombre con "MAQ" delante ("UQ" para el PC).
    archivos_notch = []

    def _guardar_notch(etiqueta, prefijo, codigo, layers, espejar):
        destino_n = str(Path(carpeta_destino) / f"{prefijo}{nombre_base}{codigo}{tipo_pieza}.dxf")
        try:
            _guardar_solo_layers(acad, original_path, destino_n, layers, espejar=espejar)
            archivos_notch.append({"etiqueta": etiqueta, "ruta": destino_n})
        except Exception as ex:
            warnings.append(f"{etiqueta}: no se pudo guardar el archivo con notch: {ex}")
        _guardar_simetrico(etiqueta, codigo, layers, espejar, prefijo=prefijo)

    # ── Archivos independientes por lite (SOLO el resultado, centrado) ────
    archivos_lites = []
    for info in resultados_por_lite:
        pos = info["posicion"]
        digito_pos = pos // 100
        fname = f"{nombre_base}{digito_pos}{tipo_pieza}.dxf"
        destino = str(Path(carpeta_destino) / fname)
        try:
            _guardar_solo_layers(acad, original_path, destino, {info["layer_resultado"]},
                                 espejar=info["espejar"])
            archivos_lites.append({"posicion": pos, "ruta": destino})
        except Exception as ex:
            warnings.append(
                f"Lite {pos}: no se pudo guardar el archivo independiente: {ex}"
            )
        _guardar_simetrico(str(pos), digito_pos, {info["layer_resultado"]}, info["espejar"])
        if info["layer_notch"]:
            _guardar_notch(f"{pos} NOTCH", "MAQ", digito_pos, {info["layer_notch"]}, info["espejar"])

    # ── Archivo comparativo: TODO lo fabricado (lites + PC + TAPA + PU) ───
    slots = [
        {
            "etiqueta": f"LITE {info['posicion']}",
            "base_layer_name": info["base_layer_name"],
            "tecoflex_layer_name": info["tecoflex_layer_name"],
            "layers_resultado": [info["layer_resultado"]],
        }
        for info in resultados_por_lite
    ]
    # PC / TAPA con notch: solo se fabrica la versión con notch (va abajo).
    if layers_pc and not layers_pc_notch:
        slots.append({
            "etiqueta": "PC",
            "base_layer_name": capa_base_resto,
            "tecoflex_layer_name": tecoflex_resto_layer,
            "layers_resultado": list(layers_pc),
        })
    if layer_tapa and not layer_tapa_notch:
        # TAPA de AL es copia de PERIMETRO -> se compara contra PERIMETRO;
        # TAPA de PC sale de la fuente del resto -> se compara contra esa.
        slots.append({
            "etiqueta": "TAPA",
            "base_layer_name": capa_perimetro if tapa_es_al else capa_base_resto,
            "tecoflex_layer_name": None if tapa_es_al else tecoflex_resto_layer,
            "layers_resultado": [layer_tapa],
        })
    if layer_pu:
        slots.append({
            "etiqueta": "PU",
            "base_layer_name": capa_base_resto,
            "tecoflex_layer_name": tecoflex_resto_layer,
            "layers_resultado": [layer_pu],
        })
    # Con notch: cada uno al lado de su fuente con notch (lo verde), para revisar el recorte.
    for info in resultados_por_lite:
        if info["layer_notch"]:
            slots.append({
                "etiqueta": f"LITE {info['posicion']} NOTCH",
                "base_layer_name": info["base_layer_name"],
                "tecoflex_layer_name": info["fuente_notch_layer"],
                "layers_resultado": [info["layer_notch"]],
            })
    if layers_pc_notch:
        slots.append({
            "etiqueta": "PC NOTCH",
            "base_layer_name": capa_base_resto,
            "tecoflex_layer_name": capas_notch[h_resto],
            "layers_resultado": list(layers_pc_notch),
        })
    if layer_tapa_notch:
        slots.append({
            "etiqueta": "TAPA NOTCH",
            "base_layer_name": capa_perimetro if tapa_es_al else capa_base_resto,
            "tecoflex_layer_name": capas_notch[h_perimetro if tapa_es_al else h_resto],
            "layers_resultado": [layer_tapa_notch],
        })

    comparativo_output = None
    try:
        fname = f"{nombre_base}{tipo_pieza}_comparativo.dxf"
        destino = str(Path(carpeta_destino) / fname)
        _guardar_comparativo(acad, original_path, destino, slots, ancho_pieza)
        comparativo_output = destino
    except Exception as ex:
        warnings.append(f"No se pudo crear el archivo comparativo: {ex}")

    # ── Archivo PC (SOLO los layers PC_1..PC_n, sin TAPA, espejado) ───────
    # En el nombre, donde va el dígito de posición, para PC va literal "PC".
    # Este es el único archivo que se guarda invertido horizontalmente.
    # Con más de 1 PC, cada PC_i va en su propio archivo: "PC1", "PC2"... en
    # vez de "PC" (con 1 solo PC el nombre queda como siempre).
    archivo_pc = None
    archivos_pc = []
    if modo_accesorio in ("PC", "PC_AL"):
        varios = len(layers_pc) > 1
        for i, layer_pc in enumerate(layers_pc, start=1):
            codigo = f"PC{i}" if varios else "PC"
            if layers_pc_notch:
                # Con notch sale SOLO el PC con notch (Andrés 2026-11-23).
                _guardar_notch(f"{codigo} NOTCH", "UQ", codigo, {layers_pc_notch[i - 1]}, True)
                continue
            try:
                destino = str(Path(carpeta_destino) / f"{nombre_base}{codigo}{tipo_pieza}.dxf")
                _guardar_solo_layers(acad, original_path, destino, {layer_pc}, espejar=True)
                archivos_pc.append(destino)
            except Exception as ex:
                warnings.append(f"No se pudo crear el archivo {codigo}: {ex}")
            _guardar_simetrico(codigo, codigo, {layer_pc}, True)
        archivo_pc = archivos_pc[0] if archivos_pc else None

    # ── Archivo TAPA (SOLO el layer TAPA, centrado) ───────────────────────
    # En el nombre, donde va el dígito de posición, para TAPA va literal "9".
    archivo_tapa = None
    if layer_tapa_notch:
        # Con notch sale SOLO la TAPA con notch (mismo tamaño que la normal).
        _guardar_notch("TAPA NOTCH", "MAQ", "9", {layer_tapa_notch}, False)
    elif layer_tapa:
        try:
            fname = f"{nombre_base}9{tipo_pieza}.dxf"
            destino = str(Path(carpeta_destino) / fname)
            _guardar_solo_layers(acad, original_path, destino, {layer_tapa})
            archivo_tapa = destino
        except Exception as ex:
            warnings.append(f"No se pudo crear el archivo TAPA: {ex}")
        _guardar_simetrico("TAPA", "9", {layer_tapa}, False)

    # ── Archivo PU (SOLO el layer PU, centrado) ───────────────────────────
    # En el nombre, donde va el dígito de posición, para PU va literal "PU".
    archivo_pu = None
    if layer_pu:
        try:
            fname = f"{nombre_base}PU{tipo_pieza}.dxf"
            destino = str(Path(carpeta_destino) / fname)
            _guardar_solo_layers(acad, original_path, destino, {layer_pu})
            archivo_pu = destino
        except Exception as ex:
            warnings.append(f"No se pudo crear el archivo PU: {ex}")
        _guardar_simetrico("PU", "PU", {layer_pu}, False)

    # ── Arte (ARTE<base><pieza>.dwg): un solo arte, aun con simetría (el
    #    cajetín lleva los dos códigos de pieza).
    archivo_arte = None
    detalle_arte = None
    if plan_arte:
        destino = str(Path(carpeta_destino) / f"ARTE{nombre_base}{tipo_pieza}.dwg")
        valores = geo_arte.valores_cajetin(arte_cajetin, codigo_vehiculo, version, tipo_pieza,
                                           tipo_pieza_sim)
        try:
            detalle_arte = geo_arte.crear_arte(
                acad, original_path, destino,
                plan_arte["h_contorno"], plan_arte["h_phantoms"], plan_arte["h_logos"],
                contorno_queda_en_perimetro=tiene_tecoflex, valores=valores,
                h_gunport=plan_arte["h_gunport"],
            )
            archivo_arte = destino
            warnings.extend(f"Arte: {a}" for a in detalle_arte.pop("avisos", []))
            detalle_arte.update({k: plan_arte[k] for k in ("contorno", "degrade", "gap")})
        except Exception as ex:
            warnings.append(f"ARTE: no se pudo crear el arte: {ex}")

    return {
        "main_output": main_output,
        "archivos_lites": archivos_lites,
        "comparativo_output": comparativo_output,
        "archivo_pc": archivo_pc,
        "archivos_pc": archivos_pc,
        "archivo_tapa": archivo_tapa,
        "archivo_pu": archivo_pu,
        "archivos_simetricos": archivos_simetricos,
        "archivos_notch": archivos_notch,
        "archivo_arte": archivo_arte,
        "detalle_arte": detalle_arte,
        "detalle": detalle,
        "warnings": warnings,
    }


# ── Generación de archivos por copia (mismo patrón que _create_pc_file) ──

def _abrir_copia_temporal(acad, original_path, intentos_totales=3):
    """Copia el DWG original a un archivo DWG temporal (AutoCAD necesita
    editar en DWG, no puede editar un DXF en vivo de la misma forma) y lo
    abre. Devuelve (doc, ruta_temporal) — quien llama guarda el resultado
    final donde corresponda (típicamente DXF, vía SaveAs) y después borra
    la ruta temporal con `_borrar_temp`.

    Blindado (28-sept-2026, reportado en otros computadores): el Open()
    reintenta con `_retry_cualquier_error` (no solo com_error), y si aun
    así toda la secuencia completa (copiar+abrir+esperar listo) falla, se
    reintenta DE CERO hasta `intentos_totales` veces, con una copia
    temporal NUEVA cada vez — un archivo temporal que quedó en mal estado
    no se arregla solo reintentando sobre el mismo archivo."""
    original_path = str(original_path).replace("/", "\\")
    ultimo_error = None
    for intento_total in range(intentos_totales):
        temp_path = os.path.join(
            tempfile.gettempdir(), f"piezasplanas_{os.getpid()}_{uuid.uuid4().hex[:8]}.dwg"
        )
        try:
            try:
                shutil.copy2(original_path, temp_path)
            except Exception as ex:
                raise RuntimeError(f"No se pudo copiar el DWG: {ex}")
            try:
                doc = _retry_cualquier_error(lambda: acad.Documents.Open(temp_path))
            except Exception as ex:
                raise RuntimeError(f"No se pudo abrir la copia: {ex}")
            try:
                doc.Activate()
            except Exception:
                pass

            # El documento recién abierto a veces no está "listo" de
            # inmediato — pedirle .ModelSpace un instante después de
            # Open() puede fallar con AttributeError.
            for intento in range(10):
                try:
                    _ = doc.ModelSpace.Count
                    break
                except Exception:
                    time.sleep(0.3 * (intento + 1))
            else:
                raise RuntimeError("La copia del DWG no terminó de abrir a tiempo.")

            return doc, temp_path
        except Exception as ex:
            ultimo_error = ex
            try:
                os.remove(temp_path)
            except Exception:
                pass
            time.sleep(1.0 * (intento_total + 1))
    raise ultimo_error


def _guardar_como_dxf(acad, doc, destino_dxf, temp_path):
    """Guarda `doc` como DXF en `destino_dxf` (AC2018_DXF), lo cierra, y
    borra el DWG temporal que se usó para editar. Purga antes de guardar
    (mejor esfuerzo) para que el DXF de salida quede limpio."""
    destino_dxf = str(destino_dxf).replace("/", "\\")
    if os.path.exists(destino_dxf):
        try:
            os.remove(destino_dxf)
        except Exception:
            pass
    _purgar_dibujo(doc)
    try:
        _retry_com(lambda: doc.SaveAs(destino_dxf, DXF_TYPE))
    finally:
        try:
            _retry_com(lambda: acad.ActiveDocument.Close(False))
        except Exception:
            pass
        try:
            os.remove(temp_path)
        except Exception:
            pass


def _guardar_solo_layers(acad, original_path, destino_dxf, layers_a_conservar, espejar=False):
    """Copia el DWG original y deja SOLO los layers indicados (nada de
    PERIMETRO/OFFSET/TECOFLEX de referencia) — cada archivo individual
    (lite/PC/TAPA) debe quedar con únicamente su resultado. Si
    espejar=True (solo el archivo PC), lo invierte horizontalmente antes
    de centrar. Al final centra en el origen (esquina inferior-izquierda
    en 0,0,0) y guarda como DXF."""
    copia_doc, temp_path = _abrir_copia_temporal(acad, original_path)

    layers_conservar = {n.upper() for n in layers_a_conservar}

    # Si no se puede leer el layer de una entidad, se corta el archivo con
    # error: borrarla "por si acaso" podía guardar un DXF sin su resultado.
    to_delete = []
    for e in _enumerar_msp_seguro(copia_doc):
        try:
            layer = _retry_cualquier_error(lambda: e.Layer, intentos=5, espera=0.3).upper()
        except Exception as ex:
            try:
                _retry_com(lambda: copia_doc.Close(False))
            except Exception:
                pass
            raise RuntimeError(f"AutoCAD no dejó leer el dibujo para filtrar layers: {ex}")
        if layer not in layers_conservar:
            to_delete.append(e)

    for e in to_delete:
        try:
            e.Delete()
        except Exception:
            pass

    if espejar:
        _espejar_horizontal(copia_doc)

    _centrar_en_origen(copia_doc)

    _guardar_como_dxf(acad, copia_doc, destino_dxf, temp_path)


def _guardar_comparativo(acad, original_path, destino, slots, ancho_pieza):
    """Copia el DWG original y arma una fila con TODO lo que se fabricó:
    un "slot" por cada lite, y además uno para PC (todos los PC_1..PC_n
    juntos), uno para TAPA y uno para PU si se generaron. Cada slot lleva
    su base (PERIMETRO u OFFSET), su TECOFLEX si aplica, y su resultado,
    uno al lado del otro con un espacio y una etiqueta de texto — para
    revisar a simple vista que todo compensó bien.

    slots: lista de dicts {"etiqueta", "base_layer_name",
    "tecoflex_layer_name" (o None), "layers_resultado" (lista)}.

    Cada slot recibe su PROPIA copia de base/tecoflex y al final se
    borran los originales — así ningún slot hereda bases ajenas (antes,
    el OFFSET original quedaba debajo del slot del lite 100)."""
    copia_doc, temp_path = _abrir_copia_temporal(acad, original_path)
    msp = copia_doc.ModelSpace  # solo para AddText — las lecturas usan _enumerar_msp_seguro

    layers_ref = set()       # bases + tecoflex (se copian a cada slot)
    layers_res = set()       # resultados (cada uno pertenece a un solo slot)
    for s in slots:
        layers_ref.add(s["base_layer_name"].upper())
        if s.get("tecoflex_layer_name"):
            layers_ref.add(s["tecoflex_layer_name"].upper())
        for l in s["layers_resultado"]:
            layers_res.add(l.upper())

    # Borrar todo lo que no sea base/tecoflex/resultado de algún slot (layers
    # huérfanos de otra corrida, etc.).
    for e in _enumerar_msp_seguro(copia_doc):
        try:
            if e.Layer.upper() not in layers_ref | layers_res:
                e.Delete()
        except Exception:
            pass

    # Foto de los originales de referencia ANTES de empezar a copiar — si
    # no, las copias recién hechas (mismo layer) se volverían a copiar.
    originales_ref = []
    for e in _enumerar_msp_seguro(copia_doc):
        try:
            if e.Layer.upper() in layers_ref:
                originales_ref.append(e)
        except Exception:
            pass

    for i, s in enumerate(slots):
        dx = i * (ancho_pieza + GAP_COMPARATIVO)
        base_up = s["base_layer_name"].upper()
        tf_up = (s.get("tecoflex_layer_name") or "").upper()
        res_up = {l.upper() for l in s["layers_resultado"]}

        bases = [e for e in originales_ref if e.Layer.upper() == base_up]
        if not bases:
            continue
        mn, _ = bases[0].GetBoundingBox()
        x0, y0 = mn[0], mn[1]

        for e in originales_ref:
            try:
                capa = e.Layer.upper()
            except Exception:
                continue
            if capa == base_up or (tf_up and capa == tf_up):
                try:
                    copia = e.Copy()
                    _mover(copia, dx)
                except Exception:
                    pass

        for e in _enumerar_msp_seguro(copia_doc):
            try:
                if e.Layer.upper() in res_up:
                    _mover(e, dx)
            except Exception:
                pass

        punto = win32com.client.VARIANT(
            pythoncom.VT_ARRAY | pythoncom.VT_R8,
            [x0 + dx, y0 - 20.0, 0.0]
        )
        try:
            texto = msp.AddText(s["etiqueta"], punto, 20.0)
            texto.Layer = "0"
        except Exception:
            pass

    for e in originales_ref:
        try:
            e.Delete()
        except Exception:
            pass

    _guardar_como_dxf(acad, copia_doc, destino, temp_path)

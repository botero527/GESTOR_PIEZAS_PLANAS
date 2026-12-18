"""
Asignación de vitro / malla para el arte — los MISMOS números y tablas que la app
de artes (Azure SQL `AGP_Ingenieria`, esquema `mallas.*`).

El SQL es copia literal de `macro_natalia/db_app/asignaciones.py` (reservar,
confirmar, cancelar, limpiar_pendientes_huerfanos): las dos apps escriben en las
mismas tablas y tienen que comportarse igual para que no haya repetidos.
`tests/test_asignacion.py` corre las dos versiones con una BD falsa y exige el
mismo SQL con los mismos parámetros. **Si cambia allá, cambiar acá.**

Estados (columna `estado` de vitrojet, grandes, pequenas):
  NULL -> histórico del Excel · PENDIENTE -> reservado mientras se llena el arte
  ASIGNADO -> confirmado con sus datos · CANCELADO -> número reciclable

Números: primero se reciclan los CANCELADO (UPDATE TOP ... OUTPUT, atómico) y si
faltan, `NEXT VALUE FOR mallas.seq_*` (atómico entre PCs). Así dos dibujantes,
en esta app o en la de artes, nunca reciben el mismo vitro.

Anular algo ya ASIGNADO se hace en la app de artes (Gestión BD → "Quedó mal").
"""
import pymssql

from db_config import BASE_DE_DATOS, CONTRASENIA_BD, SERVIDOR_BD, USUARIO_BD


class _CursorWrap:
    """Placeholders '?' (como en la app de artes) -> '%s' de pymssql."""
    def __init__(self, cur):
        self._c = cur

    def execute(self, sql, params=()):
        return self._c.execute(sql.replace("?", "%s"), params or ())

    def __getattr__(self, n):
        return getattr(self._c, n)


class _ConnWrap:
    def __init__(self, conn):
        self._c = conn

    def cursor(self):
        return _CursorWrap(self._c.cursor())

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()


def conectar():
    # Mismos parámetros de conexión que la app de artes (charset/tds para las tildes).
    try:
        return _ConnWrap(pymssql.connect(
            server=SERVIDOR_BD, port=1433, user=USUARIO_BD, password=CONTRASENIA_BD,
            database=BASE_DE_DATOS, timeout=30, login_timeout=30, charset="UTF-8",
            tds_version="7.3",
        ))
    except Exception as e:
        raise RuntimeError(f"No se pudo conectar a la base de vitros/mallas. Detalle: {e}")


# ── Copia literal de macro_natalia/db_app/asignaciones.py ────────────────────

def _next_from_seq(cur, seq_name, n, fmt):
    resultado = []
    for _ in range(n):
        cur.execute(f"SELECT NEXT VALUE FOR {seq_name}")
        resultado.append(fmt(cur.fetchone()[0]))
    return resultado


def reservar(n_vitros=0, n_grandes=0, n_pequenas=0):
    """Reserva códigos únicos con estado=PENDIENTE y los devuelve (ya en BD)."""
    cn = conectar()
    try:
        cur = cn.cursor()

        vitros   = _reservar_tabla(cur, n_vitros,   "vitrojet",  "vitro",
                                   "mallas.seq_vitro",
                                   lambda n: f"T-{n:04d}",
                                   "vitro LIKE 'T-[0-9]%'")
        grandes  = _reservar_tabla(cur, n_grandes,  "grandes",   "codigo",
                                   "mallas.seq_grande",
                                   lambda n: f"A-{n}",
                                   "codigo LIKE 'A-[0-9]%'")
        pequenas = _reservar_tabla(cur, n_pequenas, "pequenas",  "codigo",
                                   "mallas.seq_pequena",
                                   lambda n: n,
                                   "1=1")

        # Vincular vitros a sus mallas de una vez (visible aunque se cancele)
        all_mallas = grandes + [str(p) for p in pequenas]
        for v, m in zip(vitros, all_mallas):
            tm = "G" if str(m).startswith("A-") else "P"
            cur.execute(
                "UPDATE mallas.vitrojet SET codigo_malla=?, tipo_malla=? WHERE vitro=?",
                (m, tm, v))

        cn.commit()
        return {
            "vitros":    vitros,
            "grandes":   grandes,
            "pequenas":  pequenas,
            "n_vitros":  n_vitros,
            "n_grandes": n_grandes,
            "n_pequenas": n_pequenas,
        }
    except Exception:
        try:
            cn.rollback()
        except Exception:
            pass
        raise
    finally:
        cn.close()


def _reservar_tabla(cur, n, tabla, pk, seq, fmt, filtro_nuevo):
    """n códigos de mallas.{tabla}: primero CANCELADOS (reciclar), luego SEQUENCE."""
    if n <= 0:
        return []

    cur.execute(
        f"UPDATE TOP({n}) mallas.{tabla} "
        f"SET estado='PENDIENTE' "
        f"OUTPUT inserted.{pk} "
        f"WHERE estado='CANCELADO'"
    )
    reciclados = [str(r[0]) for r in cur.fetchall()]
    if reciclados:
        placeholders = ",".join(["?"] * len(reciclados))
        cur.execute(
            f"UPDATE mallas.{tabla} SET updated_at=GETDATE() "
            f"WHERE {pk} IN ({placeholders})", reciclados)
    faltan = n - len(reciclados)

    nuevos = []
    if faltan > 0:
        codigos_nuevos = _next_from_seq(cur, seq, faltan, fmt)
        for cod in codigos_nuevos:
            cur.execute(
                f"INSERT INTO mallas.{tabla} ({pk}, estado, cambio, updated_at) "
                f"VALUES (?, 'PENDIENTE', 'auto', GETDATE())", (cod,))
        nuevos = [str(c) for c in codigos_nuevos]

    return reciclados + nuevos


def confirmar(reserva, vehiculo="", version="", pieza="", cod_vehiculo="",
              cod_completo="", bnerig="BN", tipo="S", ruta_archivo="",
              responsable=None):
    """PENDIENTE -> ASIGNADO con todos los datos (lo que ve la app de artes)."""
    if not reserva:
        return reserva

    concat = _concatenar(vehiculo, cod_vehiculo, version, pieza)
    all_mallas = list(reserva.get("grandes", [])) + \
        [str(p) for p in reserva.get("pequenas", [])]
    vm_map = dict(zip(reserva.get("vitros", []), all_mallas))

    cn = conectar()
    try:
        cur = cn.cursor()

        for v in reserva.get("vitros", []):
            cm = vm_map.get(v, "")
            tm = "G" if str(cm).startswith("A-") else ("P" if cm else None)
            cur.execute(
                "UPDATE mallas.vitrojet SET "
                "estado='ASIGNADO', codigo_malla=?, tipo_malla=?, cod_completo=?, "
                "bnerig=?, vehiculo=?, version=?, ruta=?, responsable=?, "
                "updated_at=GETDATE() WHERE vitro=?",
                (_val(cm), tm, _val(cod_completo), _val(bnerig) or "BN",
                 _val(vehiculo), _val(version), _val(ruta_archivo),
                 _val(responsable), v))

        for g in reserva.get("grandes", []):
            cur.execute(
                "UPDATE mallas.grandes SET "
                "estado='ASIGNADO', cod_veh=?, descripcion=?, pieza=?, tipo=?, "
                "version=?, concatenar=?, ruta_dwg=?, responsable=?, updated_at=GETDATE() "
                "WHERE codigo=?",
                (_val(cod_vehiculo), _val(vehiculo), _val(pieza),
                 _val(tipo) or "S", _val(version),
                 _val(concat), _val(ruta_archivo), _val(responsable), g))

        for p in reserva.get("pequenas", []):
            cur.execute(
                "UPDATE mallas.pequenas SET "
                "estado='ASIGNADO', cod_veh=?, descripcion=?, pieza=?, tipo=?, "
                "version=?, concatenar=?, ruta_dwg=?, responsable=?, updated_at=GETDATE() "
                "WHERE codigo=?",
                (_val(cod_vehiculo), _val(vehiculo), _val(pieza),
                 _val(tipo) or "S", _val(version),
                 _val(concat), _val(ruta_archivo), _val(responsable), p))

        cn.commit()
        return reserva
    except Exception:
        try:
            cn.rollback()
        except Exception:
            pass
        raise
    finally:
        cn.close()


def cancelar(reserva):
    """PENDIENTE -> CANCELADO (reciclable). Lo ya ASIGNADO no se toca."""
    if not reserva:
        return
    vitros   = reserva.get("vitros",   [])
    grandes  = reserva.get("grandes",  [])
    pequenas = reserva.get("pequenas", [])
    if not (vitros or grandes or pequenas):
        return

    cn = conectar()
    try:
        cur = cn.cursor()
        for v in vitros:
            cur.execute("UPDATE mallas.vitrojet  SET estado='CANCELADO' WHERE vitro=?   AND estado='PENDIENTE'", (v,))
        for g in grandes:
            cur.execute("UPDATE mallas.grandes   SET estado='CANCELADO' WHERE codigo=?  AND estado='PENDIENTE'", (g,))
        for p in pequenas:
            cur.execute("UPDATE mallas.pequenas  SET estado='CANCELADO' WHERE codigo=?  AND estado='PENDIENTE'", (p,))
        cn.commit()
    finally:
        cn.close()


def limpiar_pendientes_huerfanos(minutos=30):
    """PENDIENTE de hace más de `minutos` (app cerrada a la fuerza) -> CANCELADO."""
    filtro = f"estado='PENDIENTE' AND updated_at < DATEADD(MINUTE, -{minutos}, GETDATE())"
    cn = conectar()
    try:
        cur = cn.cursor()
        cur.execute(f"UPDATE mallas.vitrojet  SET estado='CANCELADO' WHERE {filtro}")
        nv = cur.rowcount
        cur.execute(f"UPDATE mallas.grandes   SET estado='CANCELADO' WHERE {filtro}")
        ng = cur.rowcount
        cur.execute(f"UPDATE mallas.pequenas  SET estado='CANCELADO' WHERE {filtro}")
        np_ = cur.rowcount
        cn.commit()
        return nv, ng, np_
    finally:
        cn.close()


def _concatenar(vehiculo, cod_vehiculo, version, pieza):
    partes = "-".join(str(x) for x in [cod_vehiculo, version, pieza] if str(x).strip())
    if vehiculo and partes:
        return f"{vehiculo}-({partes})"
    return vehiculo or ""


def _val(s):
    if s is None:
        return None
    s = str(s).strip()
    return s if s else None


# ── Lo propio de Piezas Planas ───────────────────────────────────────────────

def texto_cajetin(reserva):
    """Cómo van en el cajetín (igual que la app de artes): varios separados por " / "."""
    vitros = list(reserva.get("vitros", []))
    mallas = list(reserva.get("grandes", [])) + [str(p) for p in reserva.get("pequenas", [])]
    return " / ".join(vitros), " / ".join(mallas)


def confirmar_desde_cajetin(reserva, cajetin, ruta_arte):
    """Confirma con los datos del cajetín, con el mismo mapeo que la app de artes
    (vehiculo=VEHICULO, version=MODELO, pieza=PIEZA, cod_vehiculo=NAGS,
    cod_completo=COD PLANO, responsable=DIBUJO) y la ruta del arte ya creado."""
    c = cajetin or {}
    return confirmar(
        reserva,
        vehiculo=c.get("VEHICULO", ""),
        version=c.get("VERSION", ""),
        pieza=c.get("PIEZA", ""),
        cod_vehiculo=c.get("NAGS", ""),
        cod_completo=c.get("COD PLANO", ""),
        ruta_archivo=ruta_arte,
        responsable=c.get("DIBUJO", "") or None,
    )

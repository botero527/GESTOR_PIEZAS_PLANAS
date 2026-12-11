# PIEZAS_PLANAS

## Quién es el usuario

Andrés Botero, Ingeniería/IT en AGP Glass (equipo con Laura Peláez, que define las reglas de negocio).
Trato bro a bro, todo en español. **Antes de asumir una regla de negocio, preguntar** (son piezas
reales de vidrio: un offset mal calculado es plata perdida). En cada entrega: explicar qué se hizo y
por qué, y cerrar con 3 tips (teórico, técnico, lógica). Protocolo completo en
`Documentos\CEREBRO\PROTOCOLO_TRABAJO_ANDRES.md`; lecciones en `CEREBRO\LECCIONES_APRENDIDAS.md`;
estado del proyecto en `CEREBRO\proyectos\PIEZAS_PLANAS.md`.

## Qué es

App de escritorio Python + **pywebview** (UI en `ui/`: HTML/CSS/JS) que maneja AutoCAD por COM
(`pywin32`) para sacar los offsets de "piezas planas" (vidrio/policarbonato). Se empaqueta con
PyInstaller (`PiezasPlanas.spec`) y se publica en
`\\192.168.2.37\ingenieria\PRODUCCION\AGP PLANOS TECNICOS\Users\ANDRES ING\PIEZAS_PLANAS\`
(si el .exe está en uso, se copia como `_v2`, `_v3`...). No se actualiza solo: recompilar y copiar.

## Modelo del dibujo

- `PERIMETRO` (alias `0100`): **siempre una sola** polilínea cerrada, reusada para todos los lites.
- `OFFSET` (alias `BASE`): opcional; si existe, todo lo que no es el lite 100 sale de ahí.
- **Regla de oro:** cada resultado sale de su fuente original, nunca encadenado sobre otro resultado.
- **Fuente del resto** (`fuente_resto`: lites ≠ 100, PC, TAPA de PC, PU) = TECOFLEX de la base si
  hay tecoflex; si no, OFFSET si existe; si no, PERIMETRO. Las 4 combinaciones
  (hay_offset × tiene_tecoflex) se prueban por separado: ya hubo un bug en una de ellas.
- **Lite 100**: siempre desde PERIMETRO crudo, salvo **PACHA** (entonces desde TECOFLEX).

## Asistente (5 pasos, 6 si hay PHANTOM)

1. **Archivo** abierto en AutoCAD (bloquea dibujos nunca guardados en disco).
2. **¿Tecoflex?** (3 mm hacia adentro, layer `TECOFLEX` o `TECOFLEX_BASE`) → si sí, **¿PACHA?**
3. **Datos**: cantidad de lites, nombre en 4 campos (vehículo + versión + letra + tipo de pieza),
   carpeta y casilla **Simetría**.
4. **Lites**: tipo de cristal (por defecto Sodalime/White), espesor, pintura, **Caso** (1 o 2, solo
   con pintura y obligatorio), **Notch** (en el código sigue siendo `caja`: misma columna de la tabla
   de compensación, solo cambió el nombre en pantalla).
5. **PC / AL / PC y AL** (+ cantidad de PC), **¿lleva notch?** (solo si el dibujo trae layer `NOTCH`;
   `info_dibujo` lo averigua al escoger el archivo) y **¿el gunport lleva tecoflex?** (solo si hay
   gunport). **PU ya no se pregunta: sale siempre** (2026-11-23).
6. **Arte / cajetín** — solo si el dibujo trae `PHANTOM` (`info_dibujo` → `hay_phantom`). Campos del
   cajetín; DIBUJO y VEHÍCULO obligatorios, el resto se sugiere (lo escrito no se pisa). Un PHANTOM
   mal dibujado se avisa en el paso 1 y no deja seguir.

No hay paso de tamaño: siempre se calcula como pieza pequeña (`pieza_grande=False`).

## Salidas

| Salida | Cálculo | Nombre (1890 + 000 + A, pieza 001) |
|---|---|---|
| Lite N | compensación de `compensacion.py` hacia afuera; layer `<pos>_<mm>` | `1890000A{N/100}001.dxf` |
| PC_1..PC_n | escalera hacia adentro desde la fuente del resto: `cantidad+3` bajando a 4 mm **medidos desde la base cruda** (con tecoflex se resta 3) | `1890000APC001.dxf`, **espejado**; con más de 1 PC, **un archivo por PC**: `…PC1001`, `…PC2001` (con notch `UQ…PC1001`) |
| TAPA | PC: 1 mm hacia afuera de la fuente del resto. AL o PC+AL: copia exacta de PERIMETRO | `1890000A9001.dxf` |
| PU | 10 mm hacia afuera de la fuente del resto | `1890000APU001.dxf` |
| Comparativo | todo lo fabricado en fila (cada slot con su base + tecoflex + resultado) | `1890000A001_comparativo.dxf` |
| Arte | solo si hay `PHANTOM` (ver "Arte") | `ARTE1890000A001.dwg` (**DWG**, sin centrar, uno solo aun con simetría) |

- Todo en **DXF** (`SaveAs(..., 65)` desde una copia DWG temporal), cada archivo solo con su
  resultado, esquina inferior izquierda en (0,0,0) y purgado. El archivo principal queda en DWG.
- **Caso 1**: mismo resultado, archivo del lite espejado. Caso 2: sin cambios.
- **Simetría**: además guarda el **espejo del archivo normal** de cada lite, PC, TAPA y PU, con el
  tipo de pieza par de `PARES_SIMETRIA` (copia de `_PARES_SIMETRIA` de MODULO_5: 001↔002 …
  028↔029). Espejo de algo ya espejado (PC, Caso 1) = sin espejar. Sin par → error. El
  comparativo nunca lleva simetría.

## Notch

- Layer `NOTCH`: **una** polilínea **abierta** con patas rectas que cruza el borde (la dan pegada al
  PERIMETRO). Aplica a los lites con la casilla Notch (`caja`) y, si se responde sí en el paso 5
  (`notch_accesorio`), al PC/AL/TAPA. **PU nunca.**
- **Fuente con notch** (`notch.fuente_con_notch`, geometría pura): a la fuente normal de cada
  resultado (PERIMETRO u OFFSET) se le quita el tramo entre las patas, se recortan las patas y se
  redondean las 2 esquinas con **fillet r = 3**. Queda en `NOTCH_<layer fuente>` (verde), una por
  fuente (por Handle) y **todas se calculan antes de cualquier offset** (si una falla, frena).
- **Tecoflex con notch: primero el notch, después los 3 mm** (2026-11-23): `NOTCH_TECOFLEX` =
  offset −3 de `NOTCH_PERIMETRO` (y `NOTCH_TECOFLEX_BASE` de `NOTCH_OFFSET`), así el tecoflex sigue el
  borde real y el notch también se corre 3 mm (`origen_teco` en `_con_notch`).
- Sobre esa fuente se compensa igual que lo normal: lite → `<pos>_<mm>_NOTCH`; PC → `PC_i_NOTCH`;
  **TAPA_NOTCH = mismo tamaño que la TAPA normal** (PC: fuente del resto con notch +1; AL / PC y AL:
  PERIMETRO con notch, copia).
- Lites con notch: salen **los dos** (normal y `MAQ…`). **PC y TAPA con notch (`notch_accesorio`):
  sale SOLO la versión con notch** (`UQ…PC…`, `MAQ…9…`, y sus simétricos); sin notch, solo la normal.
  Espejo del PC, Caso 1 y simetría iguales que el normal (`MAQ…1002`). El comparativo lleva slots
  `LITE N NOTCH`, `PC NOTCH`, `TAPA NOTCH` (y no los normales de PC/TAPA si van con notch).
- Frena con `NotchError` / `ValueError` claro: >1 NOTCH, cerrado, patas curvas, pata que no cruza el
  borde una vez, borde curvo, fuente tan adentro que el notch no la alcanza, o `notch_accesorio` sin
  layer NOTCH. Lite con Notch marcado y sin layer NOTCH: solo aviso.
- Pruebas: `py -m pytest tests` (coordenadas reales de PRUEBAS.dwg).

## Gunport (2026-11-23, reglas de `PRUEBAS 6.dwg`)

- Layer que empieza por **`GLU` o `GUN`**: el hueco (círculo o polilínea cerrada; cotas y textos se
  ignoran; curva abierta frena). Puede haber varios.
- **Base B** = el hueco dibujado; si en el paso 5 dicen que el gunport lleva tecoflex, B = hueco
  **3 mm más grande** (layer `TECOFLEX_GUNPORT`, que no empieza por GUN para no confundirse).
- Va en **todas** las salidas, en el **mismo layer** de cada resultado (`_agregar_gunport`): así viaja
  solo a su archivo, espejo, simétrico y comparativo. Lites (y lites con notch): B fijo. PC (todos):
  B +1 (el hueco crece). TAPA de PC: B −1. TAPA AL / PC y AL: B −2. PU: B −10. Arte: B en PLANES.
- Ej. r=120: sin teco 120 / PC 121 / TAPA 119 / TAPA AL 118 / PU 110; con teco 123 / 124 / 122 /
  121 / 113 (verificado en AutoCAD real).

## Arte automático (`arte.py`)

Réplica de `macro_natalia/crear_arte_acad.py` (la app de artes); se comprobó contra ese macro sobre
el mismo dibujo. Se crea **sin preguntar** si hay layer `PHANTOM` (alias `BANDA NEGRA`, `BANDANEGRA`,
`BN`, o que empiece por `PHANTOM`).

- **Contorno**: TECOFLEX si hay tecoflex (= casilla "Compensar 3 mm" de la app de artes; el contorno
  queda en layer PERIMETRO), si no PERIMETRO (queda en PLANES). Con notch: ese contorno con el notch
  (`_con_notch`) y **solo** sale el arte con notch. Nunca sale del OFFSET.
- **PHANTOM**: 1 polilínea cerrada = banda sin degradé; 2 = banda + degradé; >2, abierta o suelta =
  frena. Se valida antes de cualquier offset (`validar_phantoms`): dentro del contorno, a más de
  0.5 mm del borde, sin cruzarse. Gap entre los 2 ≠ ~5 mm → aviso (el bloque "25" es para 5 mm).
- **Capas**: PLANES 8, K2 3 (anillo 0.5 mm), K 5 (de ese offset al PHANTOM de afuera), K3 1 (pepas).
- **Degradé**: bloque `25` con un solo `DIVIDE` (cada ~3 mm) sobre el PHANTOM de afuera −2.5 mm. El
  camino se deja **antihorario antes** del DIVIDE → pepas grandes hacia la banda (el macro preguntaba
  con una ventana y hacía REVERSE). Se cuenta que estén todas; no hay esperas fijas. **Orden de
  dibujo: el degradé va DEBAJO del azul** (SORTENTS `MoveToTop` de la banda K; 2026-11-23).
- **Cajetín**: inserta `LAYERS Y CAJETINES 1.dwg` (red; `AGP_CAJETIN` lo cambia), explota **un** nivel
  (el segundo del macro no deja nada y costaba ~15 s), deja `CAJETIN 1*` + `LOGO1`, centra sobre la
  pieza, llena textos y consolida en `CAJETIN1`. Logo del plano (`LOGO`/`TRAZABILIDAD`) → ahí va
  LOGO1; sin logo en el plano el arte va **sin logo** (se borra LOGO1) + aviso. Simetría: PIEZA `001 / 002`.
- Tiempo: ~9 s (125 s con InsertBlock pepa por pepa; cada llamada COM sobre una entidad ~17 ms).
- **Vitro / malla** (`asignacion.py`): en el paso 6 se elige malla Grande o Pequeña, cuántas mallas
  y cuántos vitros (siguen a las mallas) → `reservar()` (PENDIENTE) llena VITRO/MALLA del cajetín.
  "Cambiar" / Procesar otro / cerrar la ventana / dibujo sin PHANTOM → `cancelar()` (CANCELADO,
  reciclable). Se **confirma solo si el arte quedó guardado** (`confirmar_desde_cajetin`: ASIGNADO
  con los datos y la ruta del arte; mapeo version=MODELO como en la app de artes); si el arte falla,
  la reserva sigue PENDIENTE para reintentar. Al arrancar: `limpiar_pendientes_huerfanos(30)`.
  Anular algo ya asignado = app de artes (Gestión BD). El SQL es **copia literal** de
  `macro_natalia/db_app/asignaciones.py`; `tests/test_asignacion.py` exige SQL idéntico al original
  (si cambia allá, cambiar acá). Conexión con `db_config.py` (mismo servidor/BD).
- Pruebas: `tests/test_arte.py` (geometría, coordenadas reales de `PRUEBAS (4).dwg`).

## COM

- **Siempre dinámico**: `dxf_processor` desactiva al importar las clases de la caché tipada de pywin32
  (`gencache.GetClassForCLSID = lambda clsid: None`) y conecta con `dynamic.Dispatch`. Si un PC tiene
  `gen_py` de AutoCAD, sin esto las entidades llegan como `IAcadEntity` sin `.Closed` (falló en
  producción el 2026-12-11). Para probarlo: `scratchpad\validar_todo.py` genera la caché en una carpeta
  aislada y valida todo con ella activa.
- `_registrar_filtro_com()` registra un **IMessageFilter** (hecho con `ctypes`: pywin32 3.14 no trae
  `CoRegisterMessageFilter`) justo después de `CoInitialize`: reintenta cada 250 ms (hasta 60 s) las
  llamadas que AutoCAD rechaza por estar ocupado (`RPC_E_CALL_REJECTED`, "La llamada fue rechazada
  por el destinatario"), que tumbaron 10 de 32 procesos en producción con el v3.
- Nombres y handles de layers que se usan en la fase de guardado se leen una vez, al principio.
- `_guardar_solo_layers` nunca borra una entidad cuyo layer no pudo leer: reintenta y si no, aborta.
- Salida abierta en AutoCAD = "Error saving the document". Antes de calcular, `procesar_lites`
  compara `_nombres_de_salida(...)` (probado en `tests/test_nombres.py`) con los dibujos abiertos y
  frena nombrándolos. Si se agrega una salida nueva, agregarla también ahí.

## Archivos

- `main.py` — bootstrap pywebview. **Nunca guardar la ventana como atributo del objeto js_api**
  (`self.window = ...`): pywebview recorre sus atributos y entra en recursión infinita al arrancar.
  Usar `webview.windows[0]` en el momento. Maximizar: pywebview 6 no tiene `is_maximized`, se lleva
  un bool `_maximizada` sincronizado con `events.maximized/restored`.
- `api.py` — puente único UI↔Python; `procesar(payload)` mide el tiempo real de cada proceso.
- `notch.py` — geometría pura del notch (sin COM) + `tests/test_notch.py`.
- `asignacion.py` — vitro/malla en `mallas.*` (copia literal del SQL de la app de artes).
- `arte.py` — arte automático: geometría pura arriba (probada en `tests/test_arte.py`) y
  `crear_arte()` (COM, en una copia del DWG) abajo.
- `compensacion.py` — tabla de compensación + mensajes de error chistosos a propósito.
- `lites_processor.py` — toda la lógica: detección de layers por alias, offsets, PC/AL/TAPA/PU,
  guardado por copia (`_guardar_solo_layers`, `_espejar_horizontal`, `_centrar_en_origen`,
  `_guardar_comparativo` con slots), `_enumerar_msp_seguro()` (pide `doc.ModelSpace` fresco en cada
  reintento), `_retry_com` / `_retry_cualquier_error`, `_purgar_dibujo`.
- `dxf_processor.py` — legacy; se reusan `get_all_open_documents`, `_get_live_doc`, `_ensure_layer`
  (blindado contra timing de COM), `_apply_layer_color` (fuerza `ConstantWidth = 0`).
- `tracking.py` + `db_config.py` — tiempos de uso en Azure SQL (`AGP_Ingenieria`, esquema
  `TIEMPOS`), todo "mejor esfuerzo": un fallo de red nunca frena la app.
- `ui/pacman.js` — easter egg (escribir "pacman"), aislado de la lógica.

## Seguridad (leer antes de tocar git)

- `db_config.py` tiene la clave de Azure SQL y **no se sube** (`.gitignore`; plantilla en
  `db_config.example.py`). Tampoco `build/`, `dist/` ni `__pycache__/`: el .exe lleva la clave
  adentro.
- El repo `botero527/GESTOR_PIEZAS_PLANAS` es **público** y el commit del 2026-10-01 tuvo la clave:
  sigue en el historial. Pendiente: repo privado + rotar la clave de `DevIngenieria`.
- El clasificador de Claude Code bloquea compilar con PyInstaller (embebe la clave): el build lo
  corre Andrés (`py -m PyInstaller PiezasPlanas.spec --noconfirm`). Copiar el .exe a la red sí.

## Estilo y cuidado

- Comentarios en español, solo cuando explican un porqué no obvio. Igualar el estilo vecino.
- **Nunca** cerrar AutoCAD ni sus documentos "todos de una": puede haber trabajo del usuario.
  Cerrar los de prueba por **ruta completa** (por nombre ya cerró dos DXF del usuario que se llamaban igual).
- Probar contra AutoCAD real. Para espejos, usar una pieza asimétrica (trapecio); un rectángulo
  espejado se ve igual y la prueba pasaría aunque el espejo no se aplicara.
- Desplegar solo con OK explícito de Andrés.

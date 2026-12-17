# Tickets de mantenimiento y soporte — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que cualquier empleado pida ayuda por un equipo a cargo, el encargo llegue a nombre de una persona del área que corresponde a la categoría del equipo, y aceptarlo abra o enganche la orden de trabajo.

**Architecture:** Una tabla propia de tickets con correlativo anual, un servicio que concentra el ruteo por categoría y las transiciones de estado, una zona del solicitante fuera del permiso del módulo, y el enganche a `OrdenTrabajoMantenimiento` al aceptar. La correspondencia categoría→área es un dato del catálogo, no código.

**Tech Stack:** Django 5.2.4, MySQL 8, Python 3.12. Sin dependencias nuevas.

**Spec:** `docs/superpowers/specs/2026-12-16-tickets-mantenimiento-design.md`

**Pruebas:** `venv/Scripts/python.exe manage.py test equipos --settings=SIWI.test_settings`

## Global Constraints

- Commits a nombre de `wilmergarcia7`. **Sin co-autor Claude y sin mencionar a Claude en el mensaje.**
- Rama `feature/modulo-equipos`. No tocar `core/static/core/timegridjs/` ni `agenda_medica`.
- La codificación sigue la de los demás módulos: nombres en español, vistas repartidas en `views_*.py` y reexportadas por `equipos/views.py`, permisos solo en `equipos/permisos.py`, reglas en `equipos/services/`, docstrings que explican el porqué.
- Rutas sin `app_name`: nombres planos con sufijo `_equipos`. Plantillas `<cosa>_equipos.html` en `equipos/templates/equipos/`.
- `is_staff` no concede acceso. La autorización es rol más unidad vía `PerfilUnidad`.
- MySQL 8 ignora los `UniqueConstraint` con condición (aviso W036): para unicidad parcial, columna calculada, como `AsignacionDispositivo.equipo_con_asignacion_abierta`.
- Un ticket **no se borra nunca**.
- Quien pide **nunca** elige la criticidad.
- Áreas: `AREAS_DE_MANTENIMIENTO = ("SOPORTE TECNOLOGICO", "BIOMEDICO", "MANTENIMIENTO")`.
- Correlativo del ticket: `TK-<año>-<5 dígitos>`, **reinicia en 00001 cada enero**.
- `equipos/tests.py` empieza con BOM UTF-8. Conservarlo.
- `makemigrations --check --dry-run` debe decir "No changes detected" al cerrar cada tarea.

## Review Focus

1. **Dos personas piden en el mismo segundo** → deben salir dos números distintos, nunca el mismo. (Tarea 2)
2. **Una categoría sin área responsable** (alguien agrega una categoría nueva al catálogo y no le pone área) → el alta del ticket lo dice, no crea un ticket que nadie ve. (Tarea 1)
3. **La persona elegida ya no está en el área** (le quitaron el perfil entre que se eligió y se aceptó) → el ticket sigue visible y reasignable, no desaparece. (Tarea 8)
4. **El equipo cambia de responsable después de pedido el ticket** → quien lo pidió sigue viendo su propio ticket aunque el equipo ya no sea suyo. (Tarea 5)
5. **Enganchar a una orden de otro tipo de equipo** → se rechaza; una hoja no mezcla tipos. (Tarea 7)

---

## Estructura de archivos

**Crear:**
- `equipos/services/ticket_service.py` — ruteo por categoría, numeración, transiciones, aceptar/enganchar.
- `equipos/services/ticket_reporte_service.py` — conteos por periodo.
- `equipos/views_tickets.py` — zona del solicitante, cola de encargos, aceptar, reasignar, papel, reportes.
- Plantillas: `mis_equipos_equipos.html`, `mis_tickets_equipos.html`, `pedir_ayuda_equipos.html`, `cola_tickets_equipos.html`, `detalle_ticket_equipos.html`, `ticket_papel_equipos.html`, `reporte_tickets_equipos.html`.

**Modificar:** `equipos/models.py`, `equipos/permisos.py`, `equipos/decorators.py`, `equipos/forms.py`, `equipos/urls.py`, `equipos/views.py`, `equipos/admin.py`, `equipos/tests.py`.

---

### Task 1: El área que atiende sale de la categoría

**Files:**
- Modify: `equipos/models.py` (`CategoriaEquipo`)
- Create: `equipos/migrations/0048_area_responsable_de_la_categoria.py`
- Create: `equipos/services/ticket_service.py`
- Test: `equipos/tests.py`

**Interfaces:**
- Consumes: `CategoriaEquipo`, `TipoDispositivo.categoria`, `Dispositivo.tipo`, `servicio.Unidad`.
- Produces: `CategoriaEquipo.area_responsable` (FK a `servicio.Unidad`, `null=True`, `on_delete=PROTECT`, `related_name="categorias_que_atiende"`); `ticket_service.area_que_atiende(dispositivo) -> Unidad | None`; `ticket_service.AREA_POR_CATEGORIA` (el mapa que siembra la migración).

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_la_categoria_informatica_la_atiende_soporte_tecnologico(self):
    dispositivo = self._dispositivo_de_prueba(categoria="INFORMATICA")
    self.assertEqual(area_que_atiende(dispositivo).nombre_unidad, "SOPORTE TECNOLOGICO")

def test_la_categoria_medico_la_atiende_biomedico(self):
    dispositivo = self._dispositivo_de_prueba(categoria="MEDICO")
    self.assertEqual(area_que_atiende(dispositivo).nombre_unidad, "BIOMEDICO")

def test_mobiliario_clinico_lo_atiende_mantenimiento(self):
    dispositivo = self._dispositivo_de_prueba(categoria="MOBILIARIO CLINICO")
    self.assertEqual(area_que_atiende(dispositivo).nombre_unidad, "MANTENIMIENTO")

def test_una_categoria_sin_area_responsable_no_tiene_quien_la_atienda(self):
    # Review Focus 2: una categoria nueva que nadie clasifico.
    categoria = CategoriaEquipo.objects.create(nombre="NUEVA")
    dispositivo = self._dispositivo_de_prueba(categoria="NUEVA")
    self.assertIsNone(area_que_atiende(dispositivo))
```

- [ ] **Step 2: Correr y ver que fallan**

Run: `venv/Scripts/python.exe manage.py test equipos --settings=SIWI.test_settings`
Expected: FAIL — `area_que_atiende` no existe.

- [ ] **Step 3: Agregar el campo `area_responsable` a `CategoriaEquipo`**

`verbose_name="Área que atiende"`, con `help_text` diciendo que de aquí sale el destino de los tickets. Es nullable porque una categoría nueva nace sin clasificar y el sistema debe decirlo en vez de adivinar.

- [ ] **Step 4: Escribir la migración `0048`**

`AddField` y luego `RunPython` que siembra, buscando cada `Unidad` por `nombre_unidad` y dejando en nulo la que no exista todavía (BIOMEDICO y MANTENIMIENTO aún no existen en la base real):

| Categoría | Unidad |
|---|---|
| INFORMATICA | SOPORTE TECNOLOGICO |
| MEDICO | BIOMEDICO |
| ELECTRICO | MANTENIMIENTO |
| INDUSTRIAL | MANTENIMIENTO |
| INFRAESTRUCTURA | MANTENIMIENTO |
| MOBILIARIO CLINICO | MANTENIMIENTO |

La reversa pone todo en nulo. El `RunPython` **no** debe fallar si falta una unidad: deja esa categoría sin área y el ticket lo avisará.

- [ ] **Step 5: Implementar `area_que_atiende(dispositivo)` en `equipos/services/ticket_service.py`**

Devuelve `dispositivo.tipo.categoria.area_responsable`, o `None` si no hay categoría o no tiene área. Un docstring explica que es dato y no código, y por qué.

- [ ] **Step 6: Correr las pruebas**

Expected: PASS. Y `makemigrations --check --dry-run` → "No changes detected".

- [ ] **Step 7: Commit**

```bash
git add equipos/models.py equipos/migrations/0048_area_responsable_de_la_categoria.py equipos/services/ticket_service.py equipos/tests.py
git commit -m "feat(equipos): el area que atiende un equipo sale de su categoria"
```

---

### Task 2: El ticket y su correlativo anual

**Files:**
- Modify: `equipos/models.py`
- Create: `equipos/migrations/0049_ticket_mantenimiento.py`
- Modify: `equipos/services/ticket_service.py`
- Test: `equipos/tests.py`

**Interfaces:**
- Consumes: `area_que_atiende` (Tarea 1), `Dispositivo`, `rrhh.Empleado`, `CriticidadDispositivo`, `OrigenOrdenTrabajo`.
- Produces:
  - `EstadoTicket(IntegerChoices)`: `PEDIDO=1, ACEPTADO=2, RESUELTO=3, RECHAZADO=4, RETIRADO=5`.
  - `TicketMantenimiento` con `PREFIJO = "TK"` y `numero_ticket` (property) → `TK-2026-00001`.
  - `CorrelativoTicket` (tabla del contador por año).
  - `ticket_service.siguiente_correlativo(anio) -> int`.

Campos de `TicketMantenimiento`: `dispositivo` (FK `Dispositivo`, `null=True`, PROTECT), `equipo_descrito` (CharField 150, blank), `ficha_o_inventario` (CharField 60, blank), `area_destino` (FK `Unidad`, PROTECT), `asignado_a` (FK `User`, PROTECT), `criticidad` (PositiveSmallIntegerField, `choices=CriticidadDispositivo.choices`, null), `problema` (TextField), `estado` (default `PEDIDO`, db_index), `origen` (`OrigenOrdenTrabajo`, default `DIGITAL`), `solicitante` (FK `User`, `null=True`, PROTECT), `solicitado_por` (CharField 150, blank — el papel), `fecha_solicitud` (DateField), `anio` + `correlativo` (PositiveIntegerField), `orden` (FK `OrdenTrabajoMantenimiento`, `null=True`, PROTECT, `related_name="tickets"`), `motivo_rechazo` (TextField, blank), `fecha_creado`, `creado_por`.

`Meta`: `db_table = "equipo_ticket_mantenimiento"`, `ordering = ["-anio", "-correlativo"]`, `UniqueConstraint(fields=["anio", "correlativo"], name="equipo_ticket_correlativo_unico")`, índices por `(estado, criticidad)` y `(asignado_a, estado)`.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_el_numero_del_ticket_lleva_prefijo_anio_y_cinco_digitos(self):
    ticket = self._ticket_de_prueba()
    self.assertEqual(ticket.numero_ticket, f"TK-{ticket.anio}-00001")

def test_el_correlativo_reinicia_cada_anio(self):
    self.assertEqual(siguiente_correlativo(2026), 1)
    self.assertEqual(siguiente_correlativo(2026), 2)
    self.assertEqual(siguiente_correlativo(2027), 1)

def test_dos_tickets_a_la_vez_no_sacan_el_mismo_numero(self):
    # Review Focus 1. Dos hilos pidiendo correlativo del mismo anio;
    # los dos numeros obtenidos deben ser distintos.
    ...

def test_un_ticket_sin_equipo_necesita_el_nombre_escrito(self):
    with self.assertRaises(ValidationError):
        TicketMantenimiento(dispositivo=None, equipo_descrito="", ...).full_clean()

def test_un_ticket_con_equipo_no_admite_nombre_escrito(self):
    # Los dos a la vez significa que alguien describio a mano un equipo que si existe.
    with self.assertRaises(ValidationError):
        TicketMantenimiento(dispositivo=self.dispositivo, equipo_descrito="Monitor", ...).full_clean()
```

- [ ] **Step 2: Correr y ver que fallan**

Expected: FAIL — los modelos no existen.

- [ ] **Step 3: Implementar `EstadoTicket`, `CorrelativoTicket` y `TicketMantenimiento`**

`CorrelativoTicket` tiene `anio` (unique) y `ultimo` (PositiveIntegerField). `numero_ticket` devuelve `"SIN ASIGNAR"` sin `pk`, igual que `OrdenTrabajoMantenimiento.numero_orden`. `clean()` impone: o hay `dispositivo` o hay `equipo_descrito`, nunca ambos ni ninguno; `fecha_solicitud` no futura; `motivo_rechazo` obligatorio si el estado es `RECHAZADO`. `save()` llama `full_clean()`, como el resto del módulo.

- [ ] **Step 4: Implementar `siguiente_correlativo(anio)`**

Dentro de `transaction.atomic()`, con `select_for_update()` sobre la fila del año (creándola si no existe) para que dos peticiones simultáneas no lean el mismo valor. Es el único punto del módulo que necesita bloqueo: el resto numera por `pk`. El docstring debe decir por qué se aparta.

- [ ] **Step 5: Migración `0049` y correr las pruebas**

Expected: PASS, incluida la de concurrencia.

- [ ] **Step 6: Commit**

```bash
git add equipos/models.py equipos/migrations/0049_ticket_mantenimiento.py equipos/services/ticket_service.py equipos/tests.py
git commit -m "feat(equipos): modelo del ticket de mantenimiento con correlativo anual"
```

---

### Task 3: La bitácora del ticket

**Files:**
- Modify: `equipos/models.py`, `equipos/services/ticket_service.py`
- Create: `equipos/migrations/0050_movimiento_ticket.py`
- Test: `equipos/tests.py`

**Interfaces:**
- Consumes: `TicketMantenimiento`.
- Produces: `TipoMovimientoTicket(IntegerChoices)`: `CRITICIDAD=1, ASIGNACION=2, ESTADO=3`. `MovimientoTicket` con `ticket` (FK, `related_name="movimientos"`), `tipo`, `valor_anterior` (CharField 150, blank), `valor_nuevo` (CharField 150, blank), `motivo` (TextField, blank), `fecha`, `hecho_por`. `ticket_service.anotar_movimiento(ticket, tipo, anterior, nuevo, hecho_por, motivo="") -> MovimientoTicket`.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_cambiar_la_criticidad_deja_de_que_valor_a_cual(self):
    anotar_movimiento(ticket, TipoMovimientoTicket.CRITICIDAD, "Baja", "Alta", self.tecnico)
    movimiento = ticket.movimientos.get()
    self.assertEqual((movimiento.valor_anterior, movimiento.valor_nuevo), ("Baja", "Alta"))

def test_dos_reasignaciones_dejan_dos_lineas_y_no_se_pisan(self):
    # El motivo de que esto sea tabla y no columnas.
    ...
```

- [ ] **Step 2: Correr y ver que fallan**

- [ ] **Step 3: Implementar `TipoMovimientoTicket`, `MovimientoTicket` y `anotar_movimiento`**

`db_table = "equipo_movimiento_ticket"`, `ordering = ["fecha", "id"]`. Los valores se guardan como texto legible (la etiqueta, no el número) porque la bitácora se lee, no se consulta por llave.

- [ ] **Step 4: Migración `0050`, correr las pruebas, commit**

```bash
git commit -m "feat(equipos): bitacora de los cambios de un ticket"
```

---

### Task 4: Quién puede qué

**Files:**
- Modify: `equipos/permisos.py`, `equipos/decorators.py`
- Test: `equipos/tests.py`

**Interfaces:**
- Consumes: `areas_hermanas`, `usuarios_en_areas` (de `area_service`), `puede_gestionar_mantenimiento_equipos`.
- Produces:
  - `puede_pedir_ayuda(user) -> bool` — **solo estar autenticado**. No exige rol, ni unidad, ni `Empleado` enlazado: el diseño dice que quien no tiene equipos a cargo entra igual y ve la zona vacía con el botón suelto, porque negarle la entrada lo devuelve al teléfono.
  - `puede_atender_tickets(user) -> bool` — alias de `puede_gestionar_mantenimiento_equipos`, para que las vistas de la cola no dependan del nombre del otro.
  - `puede_actuar_sobre_ticket(user, ticket) -> bool` — es el asignado, o ve todas las áreas.
  - `puede_reasignar_ticket(user, ticket) -> bool` — cualquiera del área destino o de sus hermanas, aunque no sea el asignado. Es la válvula del diseño.
  - Decoradores: `exige_pedir_ayuda`, `exige_atender_tickets`, `exige_pertenencia_al_ticket` (con variante `_json`), construidos con el `_exigir` y `_exigir_pertenencia` que ya existen.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_un_empleado_cualquiera_puede_pedir_ayuda(self):
    self.assertTrue(puede_pedir_ayuda(self.auxiliar))  # sin perfil en EQ

def test_un_usuario_sin_empleado_tambien_puede_pedir_ayuda(self):
    # No tiene equipos que listar, pero si puede reportar uno no registrado.
    self.assertTrue(puede_pedir_ayuda(self.usuario_suelto))
    self.assertEqual(list(equipos_a_cargo_de(self.usuario_suelto)), [])

def test_un_anonimo_no_puede_pedir_ayuda(self):
    self.assertFalse(puede_pedir_ayuda(AnonymousUser()))

def test_pedir_ayuda_no_abre_el_inventario(self):
    # El anti objetivo. El mismo usuario que puede pedir no puede ver el listado.
    self.assertFalse(puede_visualizar_equipos(self.auxiliar))

def test_solo_el_asignado_actua_sobre_el_ticket(self): ...

def test_otro_del_area_no_acepta_pero_si_reasigna(self):
    self.assertFalse(puede_actuar_sobre_ticket(self.otro_tecnico, ticket))
    self.assertTrue(puede_reasignar_ticket(self.otro_tecnico, ticket))

def test_el_decorador_falla_cerrado_si_la_ruta_no_trae_el_ticket(self):
    with self.assertRaises(ImproperlyConfigured):
        ...
```

- [ ] **Step 2 a 4: Correr, implementar, correr**

El decorador de pertenencia debe levantar `ImproperlyConfigured` cuando la ruta no trae `ticket_id`, como ya hacen los del plan y la visita: un candado que no encuentra su llave se cierra, no se abre.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(equipos): permisos y candados de los tickets"
```

---

### Task 5: La zona del solicitante

**Files:**
- Create: `equipos/views_tickets.py`, plantillas `mis_equipos_equipos.html`, `mis_tickets_equipos.html`, `pedir_ayuda_equipos.html`
- Modify: `equipos/forms.py`, `equipos/urls.py`, `equipos/views.py`
- Test: `equipos/tests.py`

**Interfaces:**
- Consumes: `puede_pedir_ayuda`, `exige_pedir_ayuda` (T4), `area_que_atiende` (T1), `TicketMantenimiento`, `siguiente_correlativo` (T2), `usuarios_en_areas`.
- Produces:
  - `ticket_service.equipos_a_cargo_de(user) -> QuerySet[Dispositivo]` — los de asignación abierta cuyo responsable es su `Empleado`.
  - `ticket_service.crear_ticket(solicitante, dispositivo=None, equipo_descrito="", ficha_o_inventario="", area_destino=None, asignado_a=None, problema="") -> TicketMantenimiento`.
  - `PedirAyudaForm(usuario=...)` en `equipos/forms.py`.
  - Rutas: `mis-equipos/` → `mis_equipos_equipos`, `mis-tickets/` → `mis_tickets_equipos`, `pedir-ayuda/` → `pedir_ayuda_equipos`.

Reglas que el formulario impone: el área se pregunta **solo** si no hay equipo registrado; con equipo, sale de `area_que_atiende`. `asignado_a` es **obligatorio** y su queryset son los usuarios del área destino (`usuarios_en_areas`). La criticidad **no** aparece en el formulario: con equipo se copia la del equipo, sin equipo queda nula.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_mis_equipos_solo_muestra_los_que_tengo_a_cargo(self): ...

def test_pedir_ayuda_de_un_equipo_registrado_no_pregunta_el_area(self):
    formulario = PedirAyudaForm(usuario=self.auxiliar, data={...con dispositivo...})
    self.assertNotIn("area_destino", formulario.fields_visibles)

def test_el_ticket_de_un_equipo_registrado_nace_con_la_criticidad_del_equipo(self):
    ticket = crear_ticket(self.auxiliar, dispositivo=self.monitor_critico, ...)
    self.assertEqual(ticket.criticidad, CriticidadDispositivo.ALTA)

def test_el_ticket_sin_equipo_nace_sin_criticidad(self): ...

def test_el_ticket_sin_equipo_exige_elegir_area(self): ...

def test_quien_pide_no_puede_elegir_la_criticidad(self):
    self.assertNotIn("criticidad", PedirAyudaForm(usuario=self.auxiliar).fields)

def test_la_persona_asignada_debe_ser_del_area_destino(self): ...

def test_sigo_viendo_mi_ticket_aunque_el_equipo_cambie_de_responsable(self):
    # Review Focus 4.
    ...

def test_un_equipo_de_categoria_sin_area_no_se_puede_pedir(self):
    # Review Focus 2, por el lado del formulario: lo dice, no crea un ticket invisible.
    ...
```

- [ ] **Step 2 a 4: Correr, implementar vistas y plantillas, correr**

Las vistas van en `views_tickets.py` y se reexportan en `equipos/views.py`, con su línea en el mapa de comentarios de la cabecera. Las plantillas extienden la base del módulo, sin menú del inventario.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(equipos): mis equipos, mis tickets y el formulario de pedir ayuda"
```

---

### Task 6: El turno que ve quien pide

**Files:**
- Modify: `equipos/services/ticket_service.py`, `equipos/views_tickets.py`, `mis_tickets_equipos.html`
- Test: `equipos/tests.py`

**Interfaces:**
- Produces: `ticket_service.turno_de(ticket) -> dict` con `{"delante": int, "atendiendo": TicketMantenimiento | None}` — cuántos tickets pendientes del mismo área están delante del suyo por criticidad y luego por número, y cuál se está atendiendo (el aceptado más reciente del área).

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_el_turno_cuenta_los_pendientes_del_area_que_van_delante(self): ...

def test_un_ticket_mas_critico_me_hace_retroceder(self):
    antes = turno_de(self.mio)["delante"]
    crear_ticket(..., criticidad_alta_en_la_misma_area)
    self.assertGreater(turno_de(self.mio)["delante"], antes)

def test_los_tickets_de_otra_area_no_cuentan_en_mi_turno(self): ...

def test_el_turno_no_cuenta_los_resueltos_ni_los_retirados(self): ...
```

- [ ] **Step 2 a 4: Correr, implementar, correr**

Un solo `COUNT` con el filtro de orden, no recorrer la tabla. La plantilla debe decir con todas sus letras que el turno puede retroceder si entra algo más crítico — es la diferencia con el banco y el solicitante tiene que leerlo.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(equipos): el solicitante ve por que turno va su ticket"
```

---

### Task 7: La cola de encargos y aceptar

**Files:**
- Modify: `equipos/services/ticket_service.py`, `equipos/views_tickets.py`, `equipos/forms.py`, `equipos/urls.py`, `equipos/views.py`
- Create: `cola_tickets_equipos.html`, `detalle_ticket_equipos.html`
- Test: `equipos/tests.py`

**Interfaces:**
- Consumes: `puede_atender_tickets`, `puede_actuar_sobre_ticket`, `anotar_movimiento`, `OrdenTrabajoMantenimiento`, `EquipoEnOrdenTrabajo`.
- Produces:
  - `ticket_service.cola_de(user) -> dict` con `{"mios": QuerySet, "del_area": QuerySet, "sin_clasificar": QuerySet}`.
  - `ticket_service.ordenes_enganchables(ticket) -> QuerySet[OrdenTrabajoMantenimiento]` — abiertas, del mismo tipo de equipo, de la misma área del solicitante, pedidas dentro de la misma hora.
  - `ticket_service.aceptar_ticket(ticket, usuario, criticidad=None, orden=None) -> OrdenTrabajoMantenimiento`.
  - `AceptarTicketForm(ticket=..., usuario=...)`.
  - Rutas: `tickets/` → `cola_tickets_equipos`, `tickets/<int:ticket_id>/` → `detalle_ticket_equipos`, `tickets/<int:ticket_id>/aceptar/` → `aceptar_ticket_equipos`.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_la_cola_ordena_por_criticidad_y_luego_por_numero(self): ...

def test_los_tickets_sin_criticidad_van_en_su_propio_bloque(self): ...

def test_aceptar_sin_criticidad_un_ticket_sin_equipo_es_un_error(self):
    with self.assertRaises(ValueError):
        aceptar_ticket(self.ticket_sin_equipo, self.tecnico, criticidad=None)

def test_aceptar_abre_una_orden_con_la_fecha_en_que_se_pidio(self):
    orden = aceptar_ticket(self.ticket, self.tecnico)
    self.assertEqual(orden.fecha_solicitud, self.ticket.fecha_solicitud)

def test_aceptar_un_ticket_sin_equipo_registrado_no_abre_orden(self):
    # Hay que registrar el equipo primero.
    with self.assertRaises(ValueError):
        aceptar_ticket(self.ticket_sin_equipo, self.tecnico, criticidad=ALTA)

def test_se_puede_enganchar_a_una_orden_abierta_de_la_misma_salida(self):
    orden = aceptar_ticket(self.segundo, self.tecnico, orden=self.orden_del_primero)
    self.assertEqual(orden.pk, self.orden_del_primero.pk)
    self.assertEqual(orden.tickets.count(), 2)

def test_no_se_engancha_a_una_orden_de_otro_tipo_de_equipo(self):
    # Review Focus 5: una hoja no mezcla tipos.
    with self.assertRaises(ValueError):
        aceptar_ticket(self.ticket, self.tecnico, orden=self.orden_de_otro_tipo)

def test_no_se_propone_enganchar_a_una_orden_pedida_mas_de_una_hora_antes(self): ...

def test_no_se_propone_enganchar_a_una_orden_de_otra_area(self): ...

def test_quien_no_es_el_asignado_no_acepta(self): ...

def test_aceptar_un_ticket_de_papel_copia_quien_lo_pidio_a_la_orden(self):
    # La orden exige el nombre cuando el origen es PAPEL: sin copiarlo, revienta.
    orden = aceptar_ticket(self.ticket_de_papel, self.tecnico)
    self.assertEqual(orden.origen, OrigenOrdenTrabajo.PAPEL)
    self.assertEqual(orden.solicitado_por, self.ticket_de_papel.solicitado_por)
```

- [ ] **Step 2: Correr y ver que fallan**

- [ ] **Step 3: Implementar `ordenes_enganchables` y `aceptar_ticket`**

`aceptar_ticket` dentro de `transaction.atomic()`: exige criticidad si el ticket no la tiene; exige `dispositivo` no nulo (si falta, `ValueError` — la vista redirige al alta); valida que la `orden` recibida sea del mismo tipo; crea la orden (con `operario=usuario`, `tipo=dispositivo.tipo`, `origen`, `fecha_solicitud` **y `solicitado_por`** copiados del ticket, `observaciones` con el problema del solicitante) o engancha a la dada; agrega la fila `EquipoEnOrdenTrabajo`; pasa el ticket a `ACEPTADO`; anota el movimiento de estado y, si cambió, el de criticidad.

- [ ] **Step 4: La vista de aceptar**

Cuando `aceptar_ticket` falla por equipo no registrado, la vista lleva al alta con `equipo_descrito` y `ficha_o_inventario` precargados y el ticket en la sesión, y al terminar vuelve al ticket con el equipo enlazado. **Comprobar `puede_editar_equipos` por separado** y decirlo con un mensaje claro si no lo tiene (ver "Advertencia para el plan" en el diseño).

- [ ] **Step 5: Correr las pruebas y commit**

```bash
git commit -m "feat(equipos): cola de encargos y aceptar un ticket como orden de trabajo"
```

---

### Task 8: Reasignar, rechazar, retirar y la orden anulada

**Files:**
- Modify: `equipos/services/ticket_service.py`, `equipos/views_tickets.py`, `equipos/forms.py`, `equipos/urls.py`, `equipos/views.py`, `detalle_ticket_equipos.html`
- Test: `equipos/tests.py`

**Interfaces:**
- Produces:
  - `ticket_service.reasignar_ticket(ticket, nuevo_asignado, usuario, motivo="") -> TicketMantenimiento` — acepta persona de otra área y mueve `area_destino` con ella.
  - `ticket_service.rechazar_ticket(ticket, usuario, motivo) -> TicketMantenimiento`.
  - `ticket_service.retirar_ticket(ticket, solicitante) -> TicketMantenimiento`.
  - `ticket_service.sincronizar_con_la_orden(orden) -> int` — al cerrar la orden pasa sus tickets a `RESUELTO`; al anularla los devuelve a `PEDIDO`. Se llama desde el cierre y la anulación en `views_mantenimiento.py`.
  - `ReasignarTicketForm(ticket=..., usuario=...)`.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_reasignar_a_otra_area_mueve_el_area_destino(self):
    reasignar_ticket(ticket, self.tecnico_de_mantenimiento, self.de_soporte)
    self.assertEqual(ticket.area_destino.nombre_unidad, "MANTENIMIENTO")

def test_reasignar_queda_en_la_bitacora_de_quien_a_quien(self): ...

def test_un_ticket_asignado_a_quien_ya_no_esta_en_el_area_sigue_siendo_reasignable(self):
    # Review Focus 3.
    PerfilUnidad.objects.filter(usuario=self.tecnico).delete()
    self.assertTrue(puede_reasignar_ticket(self.otro_tecnico, ticket))

def test_rechazar_exige_motivo(self): ...

def test_no_se_rechaza_un_ticket_ya_aceptado(self): ...

def test_el_solicitante_retira_su_ticket_mientras_nadie_lo_acepto(self): ...

def test_el_solicitante_no_retira_un_ticket_ya_aceptado(self): ...

def test_otro_solicitante_no_retira_un_ticket_ajeno(self): ...

def test_cerrar_la_orden_resuelve_sus_tickets(self): ...

def test_anular_la_orden_devuelve_sus_tickets_a_la_cola(self):
    sincronizar_con_la_orden(self.orden_anulada)
    self.assertEqual(self.ticket.estado, EstadoTicket.PEDIDO)
```

- [ ] **Step 2 a 4: Correr, implementar, correr**

Cada transición anota su movimiento. `sincronizar_con_la_orden` se engancha donde la orden ya cambia de estado, sin duplicar esa lógica.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(equipos): reasignar, rechazar y retirar tickets, y lo que pasa si la orden se anula"
```

---

### Task 9: Tickets de papel

**Files:**
- Modify: `equipos/views_tickets.py`, `equipos/forms.py`, `equipos/urls.py`, `equipos/views.py`
- Create: `ticket_papel_equipos.html`
- Test: `equipos/tests.py`

**Interfaces:**
- Produces: `ticket_service.crear_ticket_de_papel(recibido_por, solicitado_por, fecha_solicitud, asignado_a, **datos_del_equipo) -> TicketMantenimiento`; `TicketDePapelForm(usuario=...)`; ruta `tickets/papel/` → `ticket_papel_equipos`.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_el_ticket_de_papel_toma_numero_de_la_misma_serie(self):
    digital = crear_ticket(...)
    papel = crear_ticket_de_papel(...)
    self.assertEqual(papel.correlativo, digital.correlativo + 1)

def test_el_ticket_de_papel_exige_el_nombre_de_quien_lo_pidio(self): ...

def test_el_ticket_de_papel_guarda_la_fecha_en_que_se_pidio_no_la_de_hoy(self): ...

def test_la_fecha_de_solicitud_no_puede_ser_futura(self): ...

def test_un_solicitante_cualquiera_no_levanta_tickets_de_papel(self): ...
```

- [ ] **Step 2 a 4: Correr, implementar, correr**

`origen = PAPEL`, `solicitante = None`, `solicitado_por` con el nombre escrito, `creado_por` quien lo recibió.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(equipos): tickets recibidos en papel"
```

---

### Task 10: Reportes por periodo

**Files:**
- Create: `equipos/services/ticket_reporte_service.py`, `reporte_tickets_equipos.html`
- Modify: `equipos/views_tickets.py`, `equipos/urls.py`, `equipos/views.py`
- Test: `equipos/tests.py`

**Interfaces:**
- Produces: `PERIODOS = ("dia", "semana", "mes", "trimestre", "semestre", "anio")`; `contar_tickets(periodo, desde=None, hasta=None, area=None, criticidad=None, estado=None) -> list[dict]` con `{"periodo": date, "total": int}`; ruta `tickets/reporte/` → `reporte_tickets_equipos`.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
def test_cuenta_por_dia_semana_mes_trimestre_semestre_y_anio(self):
    for periodo in PERIODOS:
        self.assertEqual(sum(f["total"] for f in contar_tickets(periodo)), 7)

def test_el_trimestre_agrupa_tres_meses(self): ...

def test_el_semestre_agrupa_seis_meses(self): ...

def test_se_puede_cortar_por_area_criticidad_y_estado(self): ...

def test_el_reporte_no_cuenta_dos_veces_un_ticket_con_varios_movimientos(self): ...

def test_solo_mantenimiento_y_soporte_ven_el_reporte(self): ...
```

- [ ] **Step 2 a 4: Correr, implementar, correr**

Agrupación con `TruncDay`, `TruncWeek`, `TruncMonth`, `TruncQuarter` y `TruncYear` de Django. El semestre no tiene `Trunc` propio: se deriva del trimestre. Se cuenta por `fecha_solicitud`, no por el correlativo.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(equipos): reporte de tickets por periodo"
```

---

## Cierre

- [ ] Suite completa del proyecto: `venv/Scripts/python.exe manage.py test --settings=SIWI.test_settings` → OK.
- [ ] `makemigrations --check --dry-run` → "No changes detected".
- [ ] `manage.py check` → sin problemas.
- [ ] `git diff --name-only` no toca `core/static/core/timegridjs/` ni `agenda_medica`.

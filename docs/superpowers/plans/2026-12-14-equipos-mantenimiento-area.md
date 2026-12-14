# Mantenimiento de equipos por area — Plan de implementacion

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que cada area del taller vea y opere solo su propio mantenimiento, con calendario propio, arrastre diario de lo no realizado, alerta del dia y hoja en PDF.

**Architecture:** El area del usuario se lee de `PerfilUnidad` (ya existe); la agrupacion de areas que comparten numeracion se declara en codigo. `AreaGestora` desaparece y el area del equipo se deriva de quien lo registra. El calendario se reconstruye sobre `TimeGrid`, la libreria que ya esta en `core`.

**Tech Stack:** Django 5.2.4, MySQL 8, reportlab (ya en uso para las fichas), TimeGrid (`core/static/core/timegridjs`).

**Spec:** `docs/superpowers/specs/2026-12-14-equipos-mantenimiento-area-design.md`

## Global Constraints

- Las areas son unidades de `servicio.Unidad` via `PerfilUnidad`. **No se agregan campos a `servicio.Unidad`**: es un modelo compartido por todo el sistema.
- Areas en uso: **SOPORTE TECNOLOGICO** (ya existe, id 5), **BIOMEDICO**, **MANTENIMIENTO**. Ninguna otra.
- **BIOMEDICO y MANTENIMIENTO comparten numeracion** de ordenes. SOPORTE TECNOLOGICO lleva la suya.
- La agrupacion va **en codigo**, en un solo sitio, porque no esta cerrada.
- El area **no concede permisos**. Quien entra al modulo sigue entrando por rol y unidad.
- **No se toca `agenda_medica`** ni su calendario.
- **Sin firma electronica.** El PDF lleva los espacios de firma en blanco.
- MySQL 8 ignora `UniqueConstraint` con condicion (aviso W036): usar columna calculada, como en `PausaGarantia`.
- Pruebas: `venv\Scripts\python.exe manage.py test equipos --settings=SIWI.test_settings`

## Review Focus

Casos que la spec implica y que ninguna tarea ejercitaria por su cuenta. Cada uno tiene su prueba asignada abajo.

1. **Usuario sin `PerfilUnidad`, o con uno fuera de las tres areas.** No debe reventar ni ver todo: ve una cola vacia. (Tarea 1)
2. **Usuario con varios `PerfilUnidad`.** El modelo lo permite (`unique_together` incluye alcance). Hay que elegir uno de forma determinista. (Tarea 1)
3. **Arrastre de una visita que ya venia arrastrada.** La fecha original tiene que seguir siendo la primera, no la de ayer. (Tarea 4)
4. **Arrastre sobre fin de semana** cuando el plan no trabaja fines de semana. Debe caer en el lunes, no en el sabado. (Tarea 4)
5. **Actuar sobre una visita de otra area** por URL escrita a mano. Debe responder 403 o redirigir, nunca ejecutar. (Tarea 3)

---

### Task 1: El area del usuario y su grupo de numeracion

**Files:**
- Create: `equipos/services/area_service.py`
- Test: `equipos/tests.py` (clase nueva `AreaDelUsuarioTests`)

**Interfaces:**
- Produces:
  - `AREAS_DE_MANTENIMIENTO: tuple[str, ...]` — los tres nombres de unidad exactos.
  - `GRUPOS_DE_NUMERACION: dict[str, tuple[str, ...]]` — `{"SERVICIOS GENERALES": ("BIOMEDICO", "MANTENIMIENTO")}`. Unico sitio donde vive la agrupacion.
  - `area_de(user) -> str | None` — nombre de la unidad del usuario si es una de las tres, si no `None`.
  - `grupo_de(area: str | None) -> str | None` — el grupo al que pertenece un area; el area misma si no esta agrupada; `None` si el area es `None`.
  - `areas_hermanas(user) -> tuple[str, ...]` — todas las areas del grupo del usuario; vacio si no tiene area.

- [ ] **Step 1: Write the failing tests**

```python
class AreaDelUsuarioTests(TestCase):
    def test_usuario_de_biomedico_tiene_su_area(self):
        self.assertEqual(area_de(self.usuario_biomedico), "BIOMEDICO")

    def test_biomedico_y_mantenimiento_comparten_grupo(self):
        self.assertEqual(grupo_de("BIOMEDICO"), grupo_de("MANTENIMIENTO"))

    def test_soporte_tecnologico_lleva_grupo_propio(self):
        self.assertNotEqual(grupo_de("SOPORTE TECNOLOGICO"), grupo_de("BIOMEDICO"))

    def test_usuario_sin_perfil_no_tiene_area(self):
        # Review Focus 1: no revienta y no ve todo.
        self.assertIsNone(area_de(self.usuario_sin_perfil))
        self.assertEqual(areas_hermanas(self.usuario_sin_perfil), ())

    def test_usuario_de_unidad_ajena_no_tiene_area(self):
        # Review Focus 1: ADMISION no es area de mantenimiento.
        self.assertIsNone(area_de(self.usuario_de_admision))

    def test_con_varios_perfiles_gana_el_de_mantenimiento(self):
        # Review Focus 2: determinista, no el primero que devuelva la base.
        self.assertEqual(area_de(self.usuario_con_dos_perfiles), "BIOMEDICO")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv\Scripts\python.exe manage.py test equipos.tests.AreaDelUsuarioTests --settings=SIWI.test_settings`
Expected: FAIL, `ModuleNotFoundError: equipos.services.area_service`

- [ ] **Step 3: Implement `equipos/services/area_service.py`**

`area_de` consulta `PerfilUnidad` del usuario y se queda con el primer perfil cuya unidad este en `AREAS_DE_MANTENIMIENTO`, ordenando por nombre de unidad para que el resultado no dependa del orden de insercion. Superusuario sin perfil devuelve `None` como cualquiera: el acceso ampliado se resuelve en la Tarea 3, no aqui.

- [ ] **Step 4: Run tests to verify they pass**

- [ ] **Step 5: Commit**

```bash
git add equipos/services/area_service.py equipos/tests.py
git commit -m "feat(equipos): el area del usuario sale de su perfil de unidad"
```

---

### Task 2: El area del equipo se deriva, y `AreaGestora` desaparece

**Files:**
- Modify: `equipos/models.py`, `equipos/forms.py`, `equipos/admin.py`, `equipos/views_inventario.py`, `equipos/views_documentos.py`, `equipos/templates/equipos/buscar_dispositivo_equipos.html`
- Create: `equipos/migrations/0046_area_del_equipo_desde_el_perfil.py`
- Test: `equipos/tests.py` (clase nueva `AreaDelEquipoTests`)

**Interfaces:**
- Consumes: `area_de` de la Tarea 1.
- Produces: `Dispositivo.area` — `ForeignKey("servicio.Unidad", on_delete=models.PROTECT, related_name="equipos_gestionados", db_index=True)`, que sustituye a `Dispositivo.area_gestora`.

Va como llave foranea y no como texto: renombrar una unidad exige permiso y en la practica se crea una nueva, asi que el riesgo de reescribir el pasado no se da. `PROTECT` ademas impide borrar una unidad que tenga equipos colgando.

- [ ] **Step 1: Write the failing tests**

```python
class AreaDelEquipoTests(TestCase):
    def test_el_alta_toma_el_area_de_quien_registra(self):
        dispositivo = self._alta(usuario=self.usuario_biomedico)
        self.assertEqual(dispositivo.area, self.unidad_biomedico)

    def test_no_se_puede_borrar_una_unidad_con_equipos(self):
        self._alta(usuario=self.usuario_biomedico)
        with self.assertRaises(ProtectedError):
            self.unidad_biomedico.delete()

    def test_el_formulario_ya_no_pide_el_area(self):
        self.assertNotIn("area_gestora", DispositivoForm().fields)
        self.assertNotIn("area", DispositivoForm().fields)
```

- [ ] **Step 2: Run tests to verify they fail**

- [ ] **Step 3: Migracion de datos y esquema**

Un solo paso en `0046`: agregar `area` como FK nullable a `servicio.Unidad`, resolver las filas existentes buscando la `Unidad` cuyo `nombre_unidad` coincida con el `AreaGestora.nombre` actual (hay un unico dispositivo, `DISP-00002`, con `INFORMATICA`; si no existe esa unidad se deja en nulo y se reporta en la salida de la migracion), quitar `area_gestora` de `Dispositivo` y borrar el modelo `AreaGestora`. `RunPython` con su inversa.

`area` queda **nullable**: un equipo registrado por alguien sin area de mantenimiento no puede inventarse una.

- [ ] **Step 4: Quitar `area_gestora` del codigo**

Modelo, formulario (campo y su filtro de queryset), `admin.py`, el `select_related` de `views_documentos.py`, y el filtro del buscador en la plantilla. La vista de alta pasa `area=area_de(request.user)` al crear.

- [ ] **Step 5: Run the whole module's tests**

Run: `venv\Scripts\python.exe manage.py test equipos --settings=SIWI.test_settings`
Expected: PASS. Si alguna prueba existente usaba `area_gestora`, actualizarla aqui.

- [ ] **Step 6: Commit**

---

### Task 3: Aislamiento por area

**Files:**
- Modify: `equipos/permisos.py`, `equipos/decorators.py`, `equipos/views_mantenimiento.py`, `equipos/services/calendario_service.py`
- Test: `equipos/tests.py` (clase nueva `AislamientoPorAreaTests`)

**Interfaces:**
- Consumes: `area_de`, `areas_hermanas` de la Tarea 1; `Dispositivo.area` de la Tarea 2.
- Produces:
  - `permisos.puede_ver_todas_las_areas(user) -> bool` — cierto para superusuario y rol `admin`.
  - `decorators.exige_pertenencia_a_la_visita(vista)` — 403 JSON o redirect segun el tipo de vista, siguiendo el patron de `_exigir`.
  - `calendario_service.calendario_de(responsable, desde, hasta, solo_pendientes=True, areas=None)` — parametro `areas` nuevo; `None` conserva el comportamiento actual.

- [ ] **Step 1: Write the failing tests**

```python
class AislamientoPorAreaTests(TestCase):
    def test_no_puede_realizar_la_visita_de_otra_area(self):
        # Review Focus 5: URL escrita a mano.
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.post(
            reverse("realizar_visita_equipos", args=[self.visita_de_biomedico.pk])
        )
        self.assertIn(respuesta.status_code, (302, 403))
        self.visita_de_biomedico.refresh_from_db()
        self.assertEqual(self.visita_de_biomedico.estado, EstadoVisitaPreventiva.PROGRAMADA)

    def test_no_puede_mover_la_visita_de_otra_area(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.post(
            reverse("mover_visita_equipos", args=[self.visita_de_biomedico.pk]),
            data=json.dumps({"fecha": "2027-01-15"}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 403)

    def test_el_calendario_de_otro_responsable_exige_ser_admin(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"),
            {"responsable": self.usuario_biomedico.pk},
        )
        self.assertEqual(respuesta.context["responsable_elegido"], self.usuario_soporte)

    def test_el_admin_si_ve_el_de_otro(self):
        self.client.force_login(self.usuario_admin)
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"),
            {"responsable": self.usuario_biomedico.pk},
        )
        self.assertEqual(respuesta.context["responsable_elegido"], self.usuario_biomedico)

    def test_mantenimiento_si_ve_lo_de_biomedico_por_ser_la_misma_rama(self):
        self.client.force_login(self.usuario_mantenimiento)
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"),
            {"responsable": self.usuario_biomedico.pk},
        )
        self.assertEqual(respuesta.context["responsable_elegido"], self.usuario_biomedico)

    def test_el_panel_solo_cuenta_lo_de_su_grupo(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("panel_mantenimiento_equipos"))
        self.assertNotIn(self.visita_de_biomedico, respuesta.context["atrasadas"])
```

- [ ] **Step 2: Run tests to verify they fail**

- [ ] **Step 3: Implement**

`panel_mantenimiento` y `listado_ordenes` filtran por `areas_hermanas(request.user)` salvo que `puede_ver_todas_las_areas`. El selector de responsable del calendario solo acepta a alguien de las areas hermanas del que mira, o a cualquiera si puede ver todas. `mover_visita_calendario`, `realizar_visita` y `omitir_visita_calendario` llevan el decorador nuevo.

- [ ] **Step 4: Run tests to verify they pass**

- [ ] **Step 5: Commit**

---

### Task 4: Arrastre diario con memoria de la fecha original

**Files:**
- Modify: `equipos/models.py`, `equipos/services/calendario_service.py`
- Create: `equipos/migrations/0047_visita_fecha_original.py`
- Test: `equipos/tests.py` (clase nueva `ArrastreDeVisitasTests`)

**Interfaces:**
- Produces:
  - `VisitaPreventiva.fecha_original` (`DateField(null=True, blank=True, editable=False)`) — la fecha en que toco por primera vez. Se llena al primer arrastre y **no se vuelve a tocar**.
  - `VisitaPreventiva.dias_arrastrada -> int` — 0 si nunca se arrastro.
  - `calendario_service.arrastrar_pendientes(hoy=None) -> int` — mueve al dia siguiente toda visita PROGRAMADA con `fecha_programada < hoy`; devuelve cuantas movio.

El arrastre corre **perezosamente**: lo llaman el panel y el calendario al abrir. No hay tarea programada, porque el hospital no tiene un planificador corriendo y una cola que solo avanza cuando alguien mira es exactamente lo que se necesita aqui.

- [ ] **Step 1: Write the failing tests**

```python
class ArrastreDeVisitasTests(TestCase):
    def test_lo_no_realizado_pasa_al_dia_siguiente(self):
        visita = self._visita(fecha=date(2026, 12, 1))
        arrastrar_pendientes(hoy=date(2026, 12, 2))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, date(2026, 12, 2))

    def test_la_fecha_original_no_cambia_al_arrastrar_dos_veces(self):
        # Review Focus 3.
        visita = self._visita(fecha=date(2026, 12, 1))
        arrastrar_pendientes(hoy=date(2026, 12, 2))
        arrastrar_pendientes(hoy=date(2026, 12, 3))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_original, date(2026, 12, 1))
        self.assertEqual(visita.dias_arrastrada, 2)

    def test_salta_el_fin_de_semana_si_el_plan_no_trabaja_sabados(self):
        # Review Focus 4: viernes 4 dic 2026 -> lunes 7, no sabado 5.
        visita = self._visita(fecha=date(2026, 12, 4), fines_de_semana=False)
        arrastrar_pendientes(hoy=date(2026, 12, 5))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, date(2026, 12, 7))

    def test_no_toca_las_realizadas(self):
        visita = self._visita(fecha=date(2026, 12, 1), realizada=True)
        arrastrar_pendientes(hoy=date(2026, 12, 10))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, date(2026, 12, 1))

    def test_no_adelanta_las_futuras(self):
        visita = self._visita(fecha=date(2027, 3, 1))
        arrastrar_pendientes(hoy=date(2026, 12, 2))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, date(2027, 3, 1))
```

- [ ] **Step 2: Run tests to verify they fail**

- [ ] **Step 3: Implement**

Reutilizar `corresponde_dia_habil` de `models.py` para el salto de fin de semana. El arrastre **no** llama a `regenerar_visitas`: mover un atraso no debe recalcular el plan entero.

- [ ] **Step 4: Run tests to verify they pass**

- [ ] **Step 5: Mostrar el atraso en pantalla**

Donde se lista una visita, si `dias_arrastrada` es mayor que cero, decir "venia del {fecha_original}, lleva {dias_arrastrada} dias".

- [ ] **Step 6: Commit**

---

### Task 5: Alerta del dia

**Files:**
- Create: `equipos/views_alertas.py`, `core/static/core/scripts/equipos/alertasMantenimiento.js`
- Modify: `equipos/urls.py`, la plantilla base del modulo
- Test: `equipos/tests.py` (clase nueva `AlertaDelDiaTests`)

**Interfaces:**
- Consumes: `areas_hermanas` (Tarea 1), `arrastrar_pendientes` (Tarea 4).
- Produces: `GET alertas/mantenimiento/` → `{"hoy": [...], "arrastradas": [...], "total": int}`, solo del usuario que pregunta.

- [ ] **Step 1: Write the failing tests**

```python
class AlertaDelDiaTests(TestCase):
    def test_devuelve_lo_que_me_toca_hoy(self):
        self.client.force_login(self.usuario_biomedico)
        datos = self.client.get(reverse("alertas_mantenimiento_equipos")).json()
        self.assertEqual(datos["total"], 1)

    def test_no_devuelve_lo_de_otra_area(self):
        self.client.force_login(self.usuario_soporte)
        datos = self.client.get(reverse("alertas_mantenimiento_equipos")).json()
        self.assertEqual(datos["total"], 0)

    def test_anonimo_recibe_403_o_redirect(self):
        respuesta = self.client.get(reverse("alertas_mantenimiento_equipos"))
        self.assertIn(respuesta.status_code, (302, 403))
```

- [ ] **Step 2: Run tests to verify they fail**
- [ ] **Step 3: Implement la vista y la ruta**
- [ ] **Step 4: Run tests to verify they pass**
- [ ] **Step 5: El JS consulta al cargar y muestra el aviso** con toastr, que ya esta en `core`. Una sola consulta al abrir, sin repeticion periodica.
- [ ] **Step 6: Commit**

---

### Task 6: Calendario sobre TimeGrid

**Files:**
- Modify: `equipos/views_mantenimiento.py`, `equipos/urls.py`, `equipos/templates/equipos/calendario_mantenimiento_equipos.html`
- Rewrite: `core/static/core/scripts/equipos/calendarioMantenimiento.js`
- Test: `equipos/tests.py` (clase nueva `CalendarioEntriesTests`)

**Interfaces:**
- Consumes: `calendario_de(..., areas=...)` (Tarea 3), `arrastrar_pendientes` (Tarea 4).
- Produces: `GET mantenimiento/calendario/entries/` → `{"entries": [{"id", "title", "start", "color", "data"}]}`.

`TimeGrid.create("#calendario", {view: "month", locale: "es", onDateChange, entries})`; refrescar con `cambiarEntries`. **No se toca `agenda_medica`.**

- [ ] **Step 1: Write the failing tests**

```python
class CalendarioEntriesTests(TestCase):
    def test_las_entries_traen_lo_que_timegrid_necesita(self):
        self.client.force_login(self.usuario_biomedico)
        entry = self.client.get(reverse("calendario_entries_equipos")).json()["entries"][0]
        for clave in ("id", "title", "start", "color"):
            self.assertIn(clave, entry)

    def test_las_entries_no_traen_lo_de_otra_area(self):
        self.client.force_login(self.usuario_soporte)
        datos = self.client.get(reverse("calendario_entries_equipos")).json()
        self.assertEqual(datos["entries"], [])

    def test_la_visita_arrastrada_se_distingue_por_color(self):
        self.client.force_login(self.usuario_biomedico)
        entry = self.client.get(reverse("calendario_entries_equipos")).json()["entries"][0]
        self.assertNotEqual(entry["color"], self.COLOR_AL_DIA)
```

- [ ] **Step 2: Run tests to verify they fail**
- [ ] **Step 3: Implement el endpoint**
- [ ] **Step 4: Run tests to verify they pass**
- [ ] **Step 5: Plantilla y JS sobre TimeGrid**, cargando `timegrid.css`, `icons.js` e `index.js` desde `core`.
- [ ] **Step 6: Commit**

---

### Task 7: La hoja de trabajo en PDF

**Files:**
- Create: `equipos/services/orden_mantenimiento_pdf_service.py`
- Modify: `equipos/views_documentos.py`, `equipos/urls.py`
- Test: `equipos/tests.py` (clase nueva `OrdenPdfTests`)

**Interfaces:**
- Produces: `OrdenMantenimientoPdfService.generar(orden, usuario) -> HttpResponse` y `GET mantenimiento/ordenes/<id>/pdf/`.

Mismo formato que `imprimir_orden_equipos.html`: una hoja por tipo, sus aparatos, horas, lista de lo hecho, **y los dos espacios de firma en blanco**. Seguir el patron de `FichaBajaPdfService` (reportlab sobre `ReportePdfBaseService`).

- [ ] **Step 1: Write the failing tests**

```python
class OrdenPdfTests(TestCase):
    def test_devuelve_un_pdf(self):
        self.client.force_login(self.usuario_biomedico)
        respuesta = self.client.get(reverse("orden_pdf_equipos", args=[self.orden.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertTrue(respuesta.content.startswith(b"%PDF"))

    def test_no_entrega_la_orden_de_otra_area(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("orden_pdf_equipos", args=[self.orden.pk]))
        self.assertIn(respuesta.status_code, (302, 403, 404))
```

- [ ] **Step 2: Run tests to verify they fail**
- [ ] **Step 3: Implement el servicio y la vista**
- [ ] **Step 4: Run tests to verify they pass**
- [ ] **Step 5: Boton en la pantalla de la orden**, junto al de imprimir
- [ ] **Step 6: Commit**

---

### Task 8: El plan preventivo se crea al ingresar el equipo

**Files:**
- Modify: `equipos/forms.py`, `equipos/views_inventario.py`
- Test: `equipos/tests.py` (clase nueva `PlanEnElAltaTests`)

**Interfaces:**
- Consumes: `crear_plan` de `calendario_service`.

El alta ya pide la frecuencia. Se agregan **fecha de la primera visita** y **responsable**, obligatorios solo cuando hay frecuencia. Al guardar, el alta llama a `crear_plan` en la misma transaccion.

- [ ] **Step 1: Write the failing tests**

```python
class PlanEnElAltaTests(TestCase):
    def test_con_frecuencia_el_alta_deja_el_plan_creado(self):
        dispositivo = self._alta(frecuencia=6, primera_visita=date(2027, 1, 15))
        self.assertTrue(dispositivo.plan_mantenimiento.activo)
        self.assertTrue(dispositivo.plan_mantenimiento.visitas.exists())

    def test_sin_frecuencia_no_se_crea_plan_ni_se_exige_fecha(self):
        dispositivo = self._alta(frecuencia=None)
        self.assertFalse(hasattr(dispositivo, "plan_mantenimiento"))

    def test_con_frecuencia_y_sin_fecha_el_formulario_no_valida(self):
        formulario = DispositivoForm(data=self._datos(frecuencia=6, primera_visita=""))
        self.assertFalse(formulario.is_valid())
        self.assertIn("fecha_primera_visita", formulario.errors)
```

- [ ] **Step 2: Run tests to verify they fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run tests to verify they pass**
- [ ] **Step 5: Commit**

---

### Task 9: Verificacion final

- [ ] **Step 1: Toda la suite**

Run: `venv\Scripts\python.exe manage.py test --settings=SIWI.test_settings`
Expected: PASS, sin regresiones en los 185 que ya pasaban.

- [ ] **Step 2: `makemigrations --check` y `check`**

Expected: `No changes detected` y `System check identified no issues`.

- [ ] **Step 3: Crear las unidades BIOMEDICO y MANTENIMIENTO** si no existen, y dejar dicho en el informe que falta asignarles usuarios.

- [ ] **Step 4: Commit y push**

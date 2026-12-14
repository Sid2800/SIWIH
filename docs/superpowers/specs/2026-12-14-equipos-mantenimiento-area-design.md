# Mantenimiento de equipos: area, calendario, arrastre y alertas

Fecha: 2026-12-14
Modulo: `equipos` (SIWIH)
Estado: aprobado por el usuario en conversacion

## Intencion y por que

El modulo de equipos ya registra inventario, garantias, bajas, planes
preventivos y ordenes de trabajo. La auditoria del 2026-12-14 encontro que
seis reglas de negocio no se cumplen o se cumplen a medias. Este documento
recoge lo acordado para cerrarlas.

El motivo de fondo: el taller trabaja repartido en areas (biomedico,
mantenimiento, soporte tecnologico) y hoy todos ven y pueden tocar el trabajo
de todos. Eso no es solo incomodo, es un fallo: un tecnico puede marcar como
realizada la visita de otro.

## Objetivos

1. **Arrastre diario.** La visita preventiva que no se realiza pasa sola al
   dia siguiente, y asi sucesivamente.
2. **Alertas del mismo dia.** Al entrar, el usuario ve lo que le toca hoy.
3. **Aislamiento por area.** Cada quien ve y actua sobre lo de su area.
4. **PDF de mantenimientos.** Generado en el servidor, con los espacios de
   firma para llenar a mano.
5. **Calendario con `TimeGrid`.** La libreria que ya esta en `core`.
6. **Plan preventivo al ingresar el equipo.** No como paso suelto posterior.

## No objetivos

- **Firma electronica.** Queda fuera a peticion del usuario. Se firma a mano
  sobre el papel impreso. Implementacion futura.
- **Tocar el calendario de agenda medica.** Es de otro equipo. Se reutiliza la
  libreria `TimeGrid` de `core`, que es compartida, pero el calendario nuevo
  vive solo en `equipos`.
- **Cambiar el modelo de permisos del sistema.** Quien entra al modulo sigue
  entrando por rol y unidad, como en expedientes. El area no da permiso.
- **Catalogo de areas propio.** Se usa `PerfilUnidad`, que ya existe.

## Anti-objetivos

Que el arrastre borre el rastro del incumplimiento. Si un preventivo se
arrastra treinta dias, al dia treinta tiene que seguir viendose que venia del
dia uno. Un arrastre que solo mueve la fecha convierte un mes de atraso en
"programado para hoy", y entonces nadie responde por el.

## Restricciones

- MySQL 8: ignora los `UniqueConstraint` con condicion (aviso W036). Las
  unicidades parciales se resuelven con columna calculada, como ya se hace en
  `PausaGarantia`.
- `servicio.Unidad` es un modelo compartido por todo el sistema. **No se le
  agregan campos**: la jerarquia de areas vive en `equipos`.
- La agrupacion de areas no esta definida al 100%. Va en codigo, no en base,
  para poder cambiarla sin migracion.

## Aproximaciones consideradas

Para saber a que area pertenece un usuario:

**A) Una unidad por area, via `PerfilUnidad`.** El mecanismo que ya usa todo
el sistema. Costo: cada area nueva hay que agregarla a las cinco listas de
permisos de equipos, y quedarian dos catalogos de areas en paralelo
(`servicio.Unidad` y `equipos.AreaGestora`).

**B) Relacion propia usuario-area en `equipos`.** Los permisos no se tocan; el
area solo decide que se ve. Una sola lista. Costo: el area vive en el modulo,
no en el perfil global.

**C) Deducir el area del equipo.** Descartada: sin saber a que area pertenece
quien mira, no hay nada que filtrar.

**Elegida: B, con el giro que aporto el usuario** — el area no sale de un
catalogo nuevo sino de `PerfilUnidad`, que ya tiene las unidades reales
(SOPORTE TECNOLOGICO ya existe, id 5). Es la B en su intencion (los permisos
no se tocan, el area solo dice que te toca) sin crear catalogo alguno.

## Decisiones tomadas

### Areas

- Las areas son unidades de `servicio.Unidad`, via `PerfilUnidad`.
- **SOPORTE TECNOLOGICO** ya existe (id 5). **BIOMEDICO** y **MANTENIMIENTO**
  se crean. Las demas (INFORMATICA, REDES, ANALOGICA) no van.
- **BIOMEDICO y MANTENIMIENTO comparten numeracion** de ordenes y hojas de
  trabajo: estan en la misma rama. SOPORTE TECNOLOGICO lleva la suya.
- La agrupacion se declara **en codigo**, en un solo sitio, porque todavia no
  esta cerrada.

### `AreaGestora` desaparece

La reemplaza el area del usuario que registra el equipo: se llena sola y se
elimina un paso manual del alta. Hay un solo dispositivo registrado
(`DISP-00002`, INFORMATICA), asi que la migracion de datos es trivial.

Afecta: `models.py` (campo y modelo), `forms.py` (campo del alta y filtro),
`admin.py`, y el filtro de `buscar_dispositivo_equipos.html`.

### Arrastre

- La visita no realizada pasa al dia siguiente.
- **Se conserva la fecha en que le tocaba originalmente.** La pantalla muestra
  "venia del 3 de diciembre, lleva 4 dias". Esto es lo que impide que el
  arrastre borre el atraso.
- Las visitas realizadas no se mueven nunca. Esa regla ya existe y se respeta.

### Alertas

Del mismo dia, para el usuario que entro, con lo que le toca hoy y lo
arrastrado. Se aprovecha lo que ya se construyo en expedientes.

### Calendario

`TimeGrid` de `core/static/core/timegridjs`. Las visitas entran como *entries*
(`{id, title, start, color, data}`). Reemplaza el calendario HTML propio que
tiene hoy el modulo. Abre por defecto en lo del usuario, con opcion de ver lo
del area.

### PDF

Generado en el servidor, mismo formato que la hoja que el taller ya llena en
papel: una hoja por tipo de equipo, sus aparatos, horas, lista de lo que se
hizo y **los dos espacios de firma en blanco**. Ya existen servicios de PDF en
el modulo (`ficha_activo_fijo_pdf_service`, `ficha_baja_pdf_service`) de donde
copiar el patron.

### Plan al ingresar

La frecuencia ya se captura en el alta. Falta que la fecha inicial y el
responsable se pidan ahi mismo, para que no queden equipos con frecuencia
declarada y sin calendario.

## Lo que queda al constructor

- Como se guarda la fecha original de la visita arrastrada (campo nuevo en
  `VisitaPreventiva` frente a derivarla del historial).
- Donde exactamente vive la comprobacion de pertenencia: decorador propio
  frente a comprobacion dentro de cada vista.
- Si el arrastre corre por tarea programada o perezosamente al abrir la
  pantalla.
- El reparto concreto de las pantallas y plantillas.

# Tickets de mantenimiento y soporte — diseño

**Fecha:** 2026-12-16
**Módulo:** `equipos`
**Estado:** pendiente de aprobación

## Intención y por qué

Hoy una orden de trabajo de mantenimiento solo nace desde adentro: alguien de
mantenimiento o de soporte decide que hay trabajo y levanta la hoja. El
personal que usa los equipos no tiene por dónde pedir. Cuando algo se daña,
lo pide de palabra, por teléfono o en papel, y ni el que pide sabe si su
petición existe, ni el taller sabe cuántas tiene encima ni cuál es más
urgente.

Este trabajo abre esa puerta: cualquier empleado del hospital pide ayuda
desde el sistema por un equipo que tiene a cargo, elige a quién de
mantenimiento o soporte le pide el trabajo, recibe un número como el turno de
un banco, y puede ver por dónde va la cola. Al aceptar el ticket nace la
orden de trabajo.

El ticket es un turno, no un expediente. Lo que se va a hacer y a qué equipo
vive en la orden de trabajo, como hasta ahora.

## Objetivos

1. Cualquier empleado con usuario ve los equipos que tiene a cargo y pide
   ayuda sobre ellos, sin entrar al resto del módulo de equipos.
2. Puede pedir ayuda por un equipo que no está registrado, escribiendo su
   nombre, la ficha o el inventario si los tiene, y el problema.
3. **Quien pide elige a qué persona le pide el trabajo.** No hay opción de
   dejarlo "para quien lo tome". El área destino sale de la categoría del
   equipo; solo se pregunta cuando el equipo no está registrado.
4. Ese encargo se puede reasignar cuando la persona elegida no está.
5. Cada ticket lleva fecha y un número correlativo visible que **reinicia
   cada año**, único para todo el hospital.
6. Quien pide ve la cola: por qué turno van y en qué estado está el suyo.
7. Mantenimiento y soporte ven sus encargos ordenados por criticidad y los
   aceptan.
8. Aceptar un ticket abre la orden de trabajo, o lo engancha a una ya
   abierta de la misma salida.
9. Mantenimiento y soporte pueden levantar un ticket de papel, por quien no
   tiene sistema todavía, tomando número de la misma serie.
10. **Hay reporte de cuántos tickets por día, semana, mes, trimestre,
    semestre y año.**

## No objetivos

- El ticket no reemplaza a la orden de trabajo ni duplica su contenido: las
  actividades, el operario, las firmas y el cierre siguen siendo de la orden.
- No hay conversación ni hilo de comentarios dentro del ticket.
- No hay notificaciones por correo ni mensajes fuera del sistema.
- No hay encuesta de satisfacción ni medición de tiempos de respuesta.
- No se toca el aislamiento por área ya construido: esto es una segunda
  regla de visibilidad que convive con la primera, no un cambio a ella.
- No se toca la numeración de las órdenes de trabajo. (La numeración
  compartida por grupo sigue pendiente aparte.)

## Anti objetivos

Qué haría que esto fracase aunque funcione:

- **Que nadie se dé por aludido.** Si un ticket le aparece a toda un área y
  ninguno lo toma, la cola se llena y nadie responde por ella. Es la razón de
  que el encargo vaya siempre a nombre de una persona.
- **Que el encargo se pierda en manos de quien no está.** Rotan por turnos:
  un ticket dirigido a alguien de vacaciones no puede quedar invisible hasta
  que vuelva.
- **Que la cola deje de ordenar.** Si todo termina marcado como crítico, la
  cola es una lista cronológica con adornos y el taller vuelve a decidir de
  memoria.
- **Que el que pide quede a ciegas.** Si pide y no puede ver su turno
  avanzar, vuelve al teléfono y el sistema sobra.
- **Que pedir ayuda abra el inventario.** Un auxiliar que entra a reportar su
  computadora no puede terminar viendo, ni mucho menos editando, el
  inventario del hospital.
- **Que el ticket se vuelva la orden.** Si la gente empieza a escribir en el
  ticket lo que hizo, habrá dos registros del mismo trabajo y ninguno
  completo.

## Restricciones

- Django 5.2.4, MySQL 8, Python 3.12. Sin dependencias nuevas.
- **La codificación sigue la de los demás módulos del sistema**: misma forma
  de nombrar, misma separación en servicios, permisos en un solo sitio,
  comentarios que explican el porqué. Decisión del hospital.
- La autorización es rol más unidad vía `PerfilUnidad`
  (`equipos/permisos.py`). `is_staff` no concede acceso.
- El responsable de un equipo es un `Empleado` (`rrhh.Empleado`), con usuario
  opcional (`Empleado.usuario`, OneToOne con `User`). En la base real los 46
  empleados tienen usuario, pero no todo usuario tiene empleado.
- Un equipo tiene una sola asignación abierta a la vez
  (`AsignacionDispositivo` con `fecha_fin` nula).
- MySQL 8 ignora los `UniqueConstraint` con condición (aviso W036): donde
  haga falta unicidad parcial se usa una columna calculada, como ya hacen
  `AsignacionDispositivo` y `GarantiaDispositivo`.
- Las firmas son a mano, sobre papel impreso. No hay firma electrónica.
- **El sistema no sabe quién está de turno.** No hay rol ni tabla de turnos
  en el sistema, así que la lista de personas a quien pedirle el trabajo no
  se puede filtrar por disponibilidad: muestra a todos los del área. De ahí
  que la reasignación sea obligatoria en el diseño y no un extra.

## Lo que ya existe y este diseño aprovecha

- **El caso del papel ya está modelado en la orden.** `OrigenOrdenTrabajo`
  distingue `DIGITAL` de `PAPEL`, y `OrdenTrabajoMantenimiento` ya guarda
  `solicitado_por` (texto, porque el solicitante no suele tener usuario) y
  `fecha_solicitud`, separada de la fecha en que se digitó.
- **De quién es un equipo ya se sabe:** la asignación abierta apunta a un
  `Empleado`, y de ahí al usuario.
- **La criticidad del equipo ya existe:** `CriticidadDispositivo` — baja,
  media, alta.
- **Las áreas y sus grupos ya están resueltos** en
  `equipos/services/area_service.py`: `AREAS_DE_MANTENIMIENTO` son SOPORTE
  TECNOLOGICO, BIOMEDICO y MANTENIMIENTO, y BIOMEDICO con MANTENIMIENTO
  comparten rama bajo SERVICIOS GENERALES. `usuarios_en_areas` ya da la gente
  de un área y sus hermanas.
- **La orden de trabajo es una hoja por tipo de equipo** que cubre varios
  aparatos de la misma salida (`EquipoEnOrdenTrabajo`). Esa forma se respeta.

## Aproximaciones consideradas

### A. El ticket es una orden de trabajo en estado "pedida" *(descartada)*

Reutilizar `OrdenTrabajoMantenimiento` con un estado previo, de modo que
pedir ayuda cree la orden y aceptarla solo la active.

Lo descarta el código existente: la orden exige operario y tipo de equipo,
ninguno nulo, y ninguno se conoce cuando alguien reporta que algo no sirve —
menos aún si el equipo ni está registrado. Forzar el ticket dentro de esa
forma obligaría a aflojar las reglas de la pieza que ya funciona y se firma.

### B. Tabla propia de tickets, y aceptar crea o engancha la orden *(elegida)*

El ticket vive en su propia tabla: quién pide, cuándo, el equipo si está
registrado o su descripción a mano si no, el problema, a quién se le encarga,
la criticidad, el estado y el número. Aceptar abre la orden de trabajo o
engancha el ticket a una ya abierta de la misma salida.

Cuesta una tabla y un flujo nuevos, pero deja cada pieza haciendo una sola
cosa: el ticket es el turno y su rastro, la orden es el trabajo. Es lo que el
hospital describió: *"más que todo un turno"*.

### C. Tabla propia, y el ticket se resuelve en sí mismo *(descartada)*

Igual que B, pero el ticket se cierra con su propio registro de lo hecho y la
orden queda solo para el preventivo.

Se descarta porque parte el registro del trabajo correctivo en dos sitios:
unos arreglos quedarían en tickets y otros en órdenes, y ninguna de las dos
listas serviría para saber qué se le ha hecho a un equipo.

## Cómo funciona

### Quién entra y qué ve

Pedir ayuda **no pasa por el permiso del módulo de equipos**. Cualquier
empleado autenticado con un `Empleado` enlazado entra a una zona propia con
dos páginas y nada más:

- **Mis equipos** — los equipos cuya asignación abierta lo tiene como
  responsable, cada uno con un botón *Pedir ayuda*, más un botón suelto para
  pedir ayuda por un equipo que no aparece.
- **Mis tickets** — los que ha pedido, con número, estado y turno.

No ve el inventario del hospital, ni el detalle completo de un equipo, ni
puede editar nada. Es una puerta aparte, no un permiso rebajado sobre la que
ya existe. *(Decisión mía: es lo más factible sin tocar el aislamiento por
área ya construido.)*

Un usuario autenticado sin `Empleado` enlazado, o sin equipos a cargo, entra
igual y ve la zona vacía con el botón suelto: puede reportar un equipo no
registrado aunque no tenga ninguno asignado. *(Decisión mía: negarle la
entrada lo devuelve al teléfono, que es lo que esto viene a quitar.)*

### Pedir ayuda

El formulario pide, en este orden:

1. **El equipo.** Ya viene elegido si entró por el botón de un equipo suyo.
   Si entró por el botón suelto, elige entre sus equipos o marca que no está
   registrado.
2. **Si el equipo no está registrado:** el nombre del equipo, el número de
   ficha o de inventario si lo tiene, y **a qué área le pide** —soporte
   tecnológico, biomédico o mantenimiento—, porque no hay equipo de dónde
   deducirla.
3. **A qué persona de esa área le pide el trabajo.** Es obligatorio.
4. **La descripción del problema.**

### De dónde sale el área destino

**De la categoría del equipo**, que es justamente lo que dice si el aparato
es computacional, de salud o de planta física. El catálogo ya existe
(`CategoriaEquipo`) y la categoría ya cuelga del tipo de equipo:

| Categoría | Área que atiende |
|---|---|
| INFORMATICA — cómputo, redes, impresión, telefonía | SOPORTE TECNOLOGICO |
| MEDICO — equipo biomédico y de atención directa | BIOMEDICO |
| ELECTRICO — eléctrico y electromecánico de apoyo | MANTENIMIENTO |
| INDUSTRIAL — cocina, lavandería, calderas, planta física | MANTENIMIENTO |
| INFRAESTRUCTURA — aire acondicionado, plantas, agua | MANTENIMIENTO |
| MOBILIARIO CLINICO — camas, camillas, mesas | MANTENIMIENTO |

Cuando el equipo está registrado, el área **no se pregunta**: sale de su
categoría. Solo se pregunta cuando no hay equipo.

**La correspondencia es un dato, no código.** Va como una columna en el
catálogo de categorías que apunta a la unidad que la atiende, igual que el
módulo convirtió la tecnología en catálogo para no necesitar una migración
cada vez que aparece un caso nuevo. Así el hospital corrige el destino de una
categoría sin tocar el programa.

*(Decisión mía, la única discutible de la tabla: MOBILIARIO CLINICO va a
MANTENIMIENTO. Una camilla es mobiliario asistencial, pero lo que se le daña
—ruedas, soldadura, frenos— lo arregla mantenimiento, no biomédico. Si en el
hospital lo ve biomédico, se cambia en el catálogo sin tocar el programa.)*

Como el área sale de lo que **es** el aparato y no de lo que se le **dañó**,
habrá casos cruzados: la fuente quemada de una computadora es eléctrica y
llegará a soporte. Por eso **la reasignación cruza áreas**: soporte puede
pasarle ese ticket a mantenimiento, y queda registrado el paso.

Al enviar recibe su número: **`TK-2026-00001`**, que reinicia en 00001 cada
enero.

### La criticidad

- **Equipo registrado:** el ticket nace con la criticidad del equipo (baja,
  media o alta). Quien acepta puede ajustarla, y queda registrado que la
  cambió y de qué valor a cuál.
- **Equipo no registrado:** nace sin criticidad y **la elige quien acepta el
  encargo**, porque no hay equipo de dónde sacarla. Ponerla es obligatorio
  al aceptar.

Quien pide nunca elige la criticidad. Es lo que impide el anti objetivo de
que todo termine marcado como crítico.

### A quién le aparece

El ticket va **a nombre de la persona que el solicitante eligió** y aparece
en *Mis encargos* de esa persona, ordenado por criticidad y luego por número.
Los tickets sin criticidad van en un bloque *sin clasificar* arriba, porque
necesitan que alguien los clasifique antes de poder ordenarse. *(Decisión
mía.)*

El resto del área **ve** los encargos del área en una lista aparte, pero no
los puede aceptar: solo reasignarlos. *(Decisión mía, y es la válvula del
anti objetivo "que el encargo se pierda en manos de quien no está": como el
sistema no sabe quién está de turno, alguien tiene que poder mover un ticket
parado. No es una cola abierta donde cualquiera toma lo que quiere — eso es
justo lo que el hospital pidió quitar.)*

**Reasignar** se puede antes o después de aceptar, **también a una persona de
otra área**, y queda registrado quién lo movió, cuándo y de quién a quién.

### La cola que ve quien pide

Quien pide ve **por qué turno va el área** y dónde está el suyo, como el
tablero de un banco: el número que se está atendiendo y el suyo. Ve números,
criticidad y estado — **no** nombres de otras personas ni descripciones de
otros problemas.

Su posición puede retroceder si entra algo más crítico, y la pantalla lo
dice con todas sus letras. *(Decisión mía: un turno que nunca retrocede le
miente al solicitante, porque la atención es por criticidad y no por orden de
llegada.)*

### Aceptar

La persona a cargo acepta el encargo. Al aceptar:

- **Si el equipo no está registrado, hay que registrarlo primero.** No se
  abre una orden sobre un equipo que no existe. El sistema lleva al alta con
  lo que el solicitante escribió ya puesto —nombre, ficha, inventario— y al
  terminar vuelve al ticket con el equipo enlazado.
- Se abre la orden de trabajo, o se engancha a una ya abierta de la misma
  salida, con el equipo, el problema que describió el solicitante, y **la
  fecha en que se pidió de verdad**, no la de hoy.
- Ticket y orden quedan enlazados en los dos sentidos. Varios tickets pueden
  colgar de la misma orden.

**Qué cuenta como la misma salida**, y por tanto la misma hoja: mismo tipo de
equipo, misma área del solicitante, y pedidos **dentro de la misma hora**.
Pedidos de áreas distintas van en hojas distintas, y lo que se separa más de
una hora también. El sistema **propone** enganchar cuando se cumplen las
tres, y quien acepta decide; no lo impone. *(Decisión mía sobre la parte de
imponerlo: el técnico es quien sabe si de verdad fue una sola salida, y un
enganche automático equivocado obliga a partir una hoja ya firmada.)*

De ahí en adelante la orden sigue su curso como cualquier otra: actividades,
operario, cierre, PDF y firma a mano.

### Tickets de papel

Mantenimiento y soporte levantan un ticket por alguien que no tiene sistema,
desde su propia pantalla. Escriben quién lo pidió —texto, porque esa persona
no tiene usuario—, la fecha en que lo pidió, y a quién se le encarga. **Toma
número de la misma serie `TK`**, para que no haya dos numeraciones
compitiendo ni dos tickets con el mismo número en el papel.

### Estados del ticket

- **Pedido** — esperando a que lo acepte la persona a quien se le encargó.
- **Aceptado** — lo tomó; la orden de trabajo existe o está enganchada.
- **Resuelto** — la orden se cerró. Lo marca el cierre de la orden, no una
  acción aparte.
- **Rechazado** — no procede, con el motivo escrito. Solo desde *Pedido*.
- **Retirado** — el solicitante se dio cuenta de que no hacía falta. Solo
  mientras nadie lo haya aceptado. *(Decisión mía: el caso del cable
  desenchufado es real, y sin esto ocupa turno para siempre.)*

**Si la orden se anula, el ticket vuelve a *Pedido*** y a la cola: nunca se
resolvió, y dejarlo en *Aceptado* lo esconde de todos. *(Decisión mía.)*

Un ticket **no se borra nunca**, igual que los equipos no se borran sino que
se dan de baja.

### El rastro

Los cambios de criticidad y de persona asignada van en una **tabla de
bitácora del ticket** (quién, cuándo, qué cambió, de qué valor a cuál), no en
columnas sueltas: una persona asignada puede cambiar varias veces y con
columnas se pierde el rastro intermedio. *(Decisión mía.)*

### Los reportes

Cuántos tickets por **día, semana, mes, trimestre, semestre y año**, con
corte por área, por criticidad y por estado. Salen de la fecha del ticket, no
del número — el número reinicia por año por conveniencia de archivo, pero no
es lo que se cuenta.

## Lo que queda al constructor

- Los nombres exactos de modelos, campos, servicios y rutas, siguiendo lo que
  ya usa el módulo.
- La forma de las pantallas nuevas dentro de las plantillas que ya existen.
- Cómo se garantiza que el correlativo anual no repita número cuando dos
  personas piden a la vez. Es el único punto donde este diseño se aparta de
  la numeración por `pk` del resto del módulo, y necesita una prueba que lo
  demuestre bajo concurrencia, no solo a ojo.
- Si el estado del ticket se guarda o se deriva del estado de la orden —
  resolver con una prueba que fije el comportamiento visible, incluida la
  anulación.
- Cómo se calcula el turno de quien pide sin recorrer toda la tabla en cada
  carga.

## Advertencia para el plan

Registrar el equipo al aceptar un ticket pasa por el alta, que exige
`puede_editar_equipos` — permiso distinto de
`puede_gestionar_mantenimiento_equipos`. Hoy coinciden (ambos son `["admin",
"digitador"]` en `core/constants/permisos.py`), así que el flujo funciona,
pero el propio módulo dice que el técnico de taller no necesita el alta. El
plan no debe asumir que son el mismo permiso: si se separan, "aceptar un
ticket sin equipo registrado" se rompe para quien más lo va a usar.

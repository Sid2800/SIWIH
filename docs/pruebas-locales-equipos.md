# Datos de prueba del módulo de equipos (entorno local)

Cómo dejar un entorno local con material suficiente para juzgar las pantallas
de **Atención Técnica**: inventario que llene varias páginas, personal en las
tres áreas técnicas y un encargo ya abierto.

Hay dos caminos. El comando hace en un paso lo mismo que el procedimiento
manual, y el manual está escrito porque es el que explica **por qué** hacen
falta esas tres cosas y en qué orden — que es lo que se necesita saber
cuando algo no aparece en pantalla.

> Todo esto es para una base local. El comando se niega a correr contra una
> base que no esté en la misma máquina.

---

## Camino corto: el comando

```powershell
venv\Scripts\python.exe manage.py sembrar_equipos_prueba
```

Deja:

| Qué | Cuánto |
|---|---|
| Personal técnico en MANTENIMIENTO | 2 (`prueba_mant1`, `prueba_mant2`) |
| Personal técnico en BIOMEDICO | 2 (`prueba_bio1`, `prueba_bio2`) |
| Personas solicitantes, sin área técnica | 2 (`prueba_sol1`, `prueba_sol2`) |
| Proveedores con sus datos completos | 4, todos con `(PRUEBA)` en el nombre |
| Equipos repartidos entre las seis personas | 42 |
| Encargo ya abierto | 1 |

Para ver el calendario con trabajo, este otro programa el preventivo de cinco
equipos de prueba de un área: cuatro el mismo día y uno aparte. Volver a
correrlo no los duplica.

```powershell
venv\Scripts\python.exe manage.py sembrar_equipos_prueba --programar "SOPORTE TECNOLOGICO"
```

Clave de todas las cuentas: `prueba1234`, o la que se le pase con `--clave`.

A los cuatro técnicos se les da además el rol **digitador** en la unidad
**EQ**. El área dice de quién es el trabajo; el rol dice si la persona puede
entrar a las pantallas donde se gestiona. Sin eso, un técnico de prueba
entraba al sistema y recibía *Acceso denegado* en su propio panel, que no es
lo que le pasa a un técnico de verdad.

Los equipos cubren lo que atiende cada área:

- **Soporte Tecnológico**: computadoras de escritorio, portátiles e
  impresoras.
- **Biomédico**: rayos X y rayos X portátil, monitores de signos vitales,
  bombas de infusión, autoclave, ultrasonido, desfibriladores, incubadora
  neonatal y aspiradores. Están a nombre de personas, que es como ocurre de
  verdad: alguien responde por el monitor y el biomédico es quien lo atiende.
- **Mantenimiento**: lavadora industrial, refrigeradoras de vacunas, mesa,
  escritorio y estante.

El resto son escritorios y estantes de relleno, y están solo para que la
paginación tenga más de una página y los filtros tengan sobre qué filtrar.

El catálogo se llena entero: cada tipo sembrado queda con su categoría, su
tecnología, su frecuencia de preventivo, sus marcas y sus modelos, y cada
aparato con marca y modelo puestos. Un tipo a medio llenar no se nota hasta
que alguien filtra: el desplegable de marca sale vacío, el de modelo también,
y un equipo sin marca no aparece al filtrar por ninguna. La pantalla parece
rota cuando lo que falta es el dato.

De un tipo que ya existía solo se completa lo que está en blanco: los tipos
del hospital son suyos y su criterio de preventivo no se pisa.

Correrlo dos veces no duplica nada. Para deshacerlo:

```powershell
venv\Scripts\python.exe manage.py sembrar_equipos_prueba --borrar
```

El borrado no adivina: quita únicamente las filas que el propio comando
marcó al crearlas (usuarios con prefijo `prueba_`, equipos con la ficha en
el rango reservado y la palabra `DATOS DE PRUEBA` en observaciones, marcas y
modelos con esa misma palabra en la descripción, proveedores con `(PRUEBA)`
en el nombre). Una fila real nunca entra en ese filtro, y nada se borra si
todavía lo usa alguien: una marca que acabó en un equipo de verdad se queda.

### Qué mirar una vez sembrado

- Entrando como cualquiera de las seis cuentas: **Mis equipos** con los
  aparatos a su nombre, de diez en diez, y el botón **Ya solicitado**
  bloqueado en el que ya tiene encargo.
- En cualquier listado, el selector **Filas por página** del pie: 10, 25, 50
  o 100. Diez es lo que trae; el resto es para buscar a ojo en una lista
  larga.
- En **Listado de equipos**, los filtros de marca y de modelo: ahora
  devuelven algo, porque los equipos sembrados tienen ambos.
- Entrando como `prueba_bio1`: **Encargos** con el encargo de rayos X
  esperando, y el contador en el menú.
- En el formulario de solicitud: como ahora las tres áreas tienen dos
  personas o más, el combo de *quién le puede ayudar* aparece en las tres
  y se puede escribir para filtrar. Esa es la única forma de probarlo:
  con una sola persona el sistema oculta el combo a propósito.
- **Código del equipo por área**: `DISP-ST-0001`, `DISP-B-0001`,
  `DISP-M-0001`. Son las letras del ticket, sin año. Si el equipo cambia de
  área recibe el siguiente código de la nueva. Una etiqueta vieja
  (`DISP-00038`) se sigue encontrando en el buscador.
- **Aislamiento entre áreas**: `prueba_bio1` no ve nada de Mantenimiento ni
  de Soporte, y al revés. Una cuenta de superusuario tampoco: ve
  solo el área de su ficha en RR.HH., y nada si no tiene.
- **Numeración**: cada área lleva su propia serie con su prefijo —
  `TK-B-2026-0001`, `TK-M-2026-0001`, `TK-ST-2026-0001`. Dos áreas pueden
  tener el mismo correlativo el mismo año; el prefijo es lo que los separa.
- **Órdenes de trabajo**: al aceptar un ticket se abre su orden con el
  equipo y los datos puestos. Mientras está abierta se llama `OTM-ST-P14`
  (P de provisional) y recibe `OTM-ST-2026-00006` al cerrarse. Para verlo:
  abrir dos, cerrar primero la segunda, y anular otra; la anulada no gasta
  número y su ticket vuelve a la cola.
- **Correctivos en el calendario**: la orden sale todos los días que estuvo
  en curso, a nombre de quien la ejecuta.
- **Trabajo sin equipo**: pidiendo ayuda a Mantenimiento aparece la casilla
  *No es por un equipo*, para cableado, puertas o cielo falso. En Soporte y
  en Biomédico no aparece, porque ahí siempre hay un aparato de por medio.

---

## Camino largo: a mano, desde el panel de administración

El orden no es decorativo. Un empleado no puede registrarse sin unidad, y
un usuario no aparece como posible responsable de un encargo hasta que es
empleado **y** está vinculado como personal no clínico. Saltarse un paso da
el mismo síntoma que un error: la persona no sale en el combo.

### 1. Autenticación y autorización → crear el usuario

`Admin › Autenticación y autorización › Usuarios › Añadir`

Nombre de usuario y clave. Correo no hace falta: en local nadie envía nada.
Guardar, y en la pantalla siguiente llenar nombre y apellido — son los que
se verán en el combo de responsables, así que un usuario sin nombre aparece
como una fila en blanco.

El usuario **todavía no sirve para nada** en el módulo de equipos. Esto solo
le da con qué entrar.

### 2. Unidades → comprobar que el área existe

`Admin › Servicio › Unidades`

Tienen que existir, con el nombre exacto y en estado activo:

- `SOPORTE TECNOLOGICO`
- `BIOMEDICO`
- `MANTENIMIENTO`

Sin tilde y en mayúsculas: el ruteo de los encargos compara el nombre
literal, así que *BIOMÉDICO* con tilde es otra unidad y los encargos no
llegan a ella.

Si falta alguna, se crea aquí. Las tres existen en la base local actual
(ids 5, 20 y 21).

### 3. RR. HH. → registrar al empleado y vincularlo

Son dos registros distintos y hacen falta los dos.

**3a. Empleado** — `Admin › RR. HH. › Empleados › Añadir`

- DNI: cualquiera que no exista ya.
- Primer nombre y primer apellido.
- Estado: **Activo**. Un empleado inactivo no aparece como responsable.
- **Usuario**: el del paso 1. Este es el campo que une las dos mitades;
  en blanco, la persona no tiene equipos a cargo ni recibe encargos.

**3b. Personal no clínico** — `Admin › RR. HH. › Personal no clínico › Añadir`

- Empleado: el del paso 3a.
- Tipo: `TECNICO` para quien atiende encargos.
- **Servicio unidad**: el área del paso 2.

Esta última fila es la que decide a qué área pertenece la persona. Es la
tabla que consulta el sistema para armar el combo de responsables — no el
perfil de unidad del usuario, que es otra cosa y para esto no cuenta.

### 4. Darle equipos a cargo (solo para probar «Mis equipos»)

«Mis equipos» no lee el inventario: lee las **asignaciones abiertas**. Un
equipo aparece a nombre de alguien cuando existe una asignación suya sin
fecha de fin.

`Admin › Equipos › Asignaciones de dispositivo › Añadir`

- Dispositivo, unidad o área, y **responsable** = el empleado del paso 3a.
- Fecha de fin: **en blanco**. Con fecha, la asignación está cerrada y el
  equipo desaparece de la pantalla.

### 5. Abrir un encargo

No se hace por el admin: se hace por la aplicación, entrando como la persona
que tiene el equipo a cargo y pulsando **Solicitar asistencia**. Es lo que
hay que probar, y hacerlo por el admin se salta justamente las reglas que
se quieren ver funcionando.

---

## Si algo no aparece

| Síntoma | Causa casi siempre |
|---|---|
| «Mis equipos» vacío | El usuario no tiene **Empleado** vinculado, o la asignación tiene fecha de fin |
| La persona no sale en el combo de responsables | Falta su fila de **personal no clínico**, o su empleado está inactivo |
| «Esta área no tiene personal registrado» | Nadie en esa unidad en RR. HH. |
| El combo no aparece y sale un nombre fijo | Correcto: con una sola persona en el área no hay nada que elegir |
| El botón dice «Ya solicitado» | Correcto: ese equipo ya tiene un encargo en curso |

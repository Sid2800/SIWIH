"""Siembra equipos, personal y un encargo abierto para probar en local.

ORIGEN DEL FLUJO
----------------
    python manage.py sembrar_equipos_prueba
    python manage.py sembrar_equipos_prueba --borrar
    python manage.py sembrar_equipos_prueba --programar "SOPORTE TECNOLOGICO"

POR QUE EXISTE
--------------
Las pantallas de atencion tecnica no se pueden juzgar con el inventario real
de un entorno de desarrollo, que suele tener uno o dos aparatos: la
paginacion no se ve, los filtros no filtran nada y el bloqueo por solicitud
activa no llega a aparecer nunca. Este comando pone material suficiente para
que esas tres cosas se vean, y nada mas.

QUE CREA
--------
Personal tecnico en BIOMEDICO y MANTENIMIENTO (dos por area) con el rol que
les abre las pantallas de mantenimiento, dos personas solicitantes sin area
tecnica, cuatro proveedores con sus datos completos, el catalogo que faltaba
-tipos, marcas y modelos, con su frecuencia de preventivo-, los aparatos
propiamente dichos repartidos entre las tres areas, y un encargo ya abierto.

El catalogo se llena entero a proposito. Un tipo sin marcas deja vacios los
desplegables de marca y modelo, y un equipo sin marca no aparece al filtrar
por ninguna: la pantalla parece rota cuando lo que falta es el dato.

Hay equipo clinico de verdad -monitores, bombas de infusion, autoclave,
incubadora, desfibriladores- porque sin el la cola de biomedico se parece a
una lista de escritorios y no a su trabajo.

Con `--programar AREA` no siembra nada de lo anterior: solo programa el
preventivo de cinco equipos ya sembrados de esa area, cuatro el mismo dia y
con la misma persona y uno aparte. Es el caso que hay que poder ver en el
calendario: un dia lleno, y otro responsable al que cambiar.

TODO LO QUE CREA QUEDA MARCADO
------------------------------
Los usuarios llevan el prefijo de `PREFIJO_USUARIO`, los empleados un DNI
dentro de `RANGO_DNI` y los equipos una ficha dentro de `RANGO_FICHA` y la
palabra de `MARCA_OBSERVACION` en las observaciones. Esa marca es lo que
permite que `--borrar` quite exactamente lo sembrado y no toque una fila
real por parecido. Sin marca no habria vuelta atras fiable, y un comando que
escribe en la base sin vuelta atras no deberia correrse dos veces.

Es idempotente: correrlo de nuevo no duplica nada.

GUARDA DE ENTORNO
-----------------
Se niega a correr si la base no esta en la misma maquina, salvo que se le
pase `--aunque-no-sea-local`. Son datos falsos: en produccion no van.

La guia del procedimiento equivalente a mano, desde el panel de
administracion, esta en `docs/pruebas-locales-equipos.md`.
"""

import unicodedata
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.constants.choices_constants import (
    AlcanceUsuario,
    EstadoRegistro,
    TipoPersonalNoClinico,
)
from equipos.models import (
    AsignacionDispositivo,
    CategoriaEquipo,
    MarcaDispositivo,
    ModeloDispositivo,
    CriticidadDispositivo,
    Dispositivo,
    EstadoDispositivo,
    ModalidadProcedencia,
    MovimientoTicket,
    PlanMantenimiento,
    Procedencia,
    TipoProcedencia,
    TecnologiaEquipo,
    TicketMantenimiento,
    TipoDispositivo,
)
from equipos.forms import usuarios_de_mantenimiento
from equipos.services.area_service import AREAS_DE_MANTENIMIENTO, usuarios_en_areas
from equipos.services.calendario_service import crear_plan
from equipos.services.ticket_service import crear_ticket
from expediente.models import ExpedienteUbicacion
from rrhh.models import Empleado, PersonalNoClinico
from servicio.models import Unidad
from usuario.models import PerfilUnidad

PREFIJO_USUARIO = "prueba_"
MARCA_OBSERVACION = "DATOS DE PRUEBA (sembrar_equipos_prueba)"
RANGO_DNI = (900_000_000_000, 900_000_000_099)
RANGO_FICHA = (900_000, 900_099)
CLAVE_POR_DEFECTO = "prueba1234"
# El rol y la unidad que abren las pantallas de mantenimiento. La unidad se
# busca por su nombre corto porque asi la comprueba el propio permiso.
ROL_DE_MANTENIMIENTO = "digitador"
UNIDAD_DEL_ROL = "EQ"

PLANES_DE_PRUEBA = 5
PLANES_EL_MISMO_DIA = 4

HOSTS_LOCALES = {"", "localhost", "127.0.0.1", "::1"}


def _sin_tildes(texto):
    """Compara nombres de catalogo sin depender de como se escribieron."""
    return "".join(
        letra
        for letra in unicodedata.normalize("NFKD", (texto or "").upper())
        if not unicodedata.combining(letra)
    )

# Personal que se registra, por area. El tercer dato es el tipo de personal no
# clinico: los tecnicos atienden encargos, los solicitantes solo los piden.
PERSONAL = [
    ("prueba_mant1", "CARLOS", "MEJIA", "MANTENIMIENTO", TipoPersonalNoClinico.TECNICO),
    ("prueba_mant2", "LUCIA", "ANDINO", "MANTENIMIENTO", TipoPersonalNoClinico.TECNICO),
    ("prueba_bio1", "RAMON", "CASTILLO", "BIOMEDICO", TipoPersonalNoClinico.TECNICO),
    ("prueba_bio2", "SOFIA", "ZELAYA", "BIOMEDICO", TipoPersonalNoClinico.TECNICO),
    # Dos personas que no son de ninguna area tecnica: son quienes piden. Sin
    # ellas no hay forma de ver "Mis equipos" como lo ve un solicitante, que
    # es justo la pantalla que no puede probar un tecnico desde su cuenta.
    ("prueba_sol1", "MARTA", "FUNEZ", None, TipoPersonalNoClinico.ADMINISTRATIVO),
    ("prueba_sol2", "JOSE", "PAVON", None, TipoPersonalNoClinico.ADMINISTRATIVO),
]

# Los proveedores. Llevan el sufijo a la vista y no solo una marca interna:
# quien abre la pantalla de procedencias tiene que poder distinguir de un
# vistazo cual es de verdad del hospital y cual puso este comando.
# (nombre, tipo, rtn, telefono, contacto, correo)
PROVEEDORES = [
    (
        "SUMINISTROS MEDICOS DEL VALLE (PRUEBA)",
        TipoProcedencia.EMPRESA,
        "90000000000011",
        "25520001",
        "ANA PATRICIA REYES",
        "ventas@valle-prueba.test",
    ),
    (
        "TECNOLOGIA HOSPITALARIA SIGLO XXI (PRUEBA)",
        TipoProcedencia.EMPRESA,
        "90000000000022",
        "25520002",
        "MARIO ALFONSO DIAZ",
        "soporte@siglo21-prueba.test",
    ),
    (
        "COMPUTO Y OFICINA DE OCCIDENTE (PRUEBA)",
        TipoProcedencia.EMPRESA,
        "90000000000033",
        "25520003",
        "KARLA MEJIA LOPEZ",
        "info@occidente-prueba.test",
    ),
    (
        "FUNDACION AMIGOS DEL HOSPITAL (PRUEBA)",
        TipoProcedencia.EMPRESA,
        "90000000000044",
        "25520004",
        "ROSA ELENA CRUZ",
        "contacto@amigos-prueba.test",
    ),
]

# El catalogo que hace falta para que el filtrado sirva de algo. Un tipo sin
# marcas ni modelos deja los desplegables de marca y modelo vacios, y un
# equipo sin marca no aparece al filtrar por ninguna: la pantalla parece rota
# cuando lo que falta es el dato.
#
# (tipo, categoria, electronico, frecuencia en meses, {marca: [modelos]})
#
# La frecuencia solo se escribe si el tipo no la traia: los tipos que ya
# existen son del hospital y su criterio de preventivo no es nuestro de
# cambiar.
CATALOGO = [
    # --- Biomedico: equipo clinico ---
    ("RAYOS X", "MEDICO", True, 6, {
        "SIEMENS": ["MULTIX IMPACT"],
        "GE HEALTHCARE": ["OPTIMA XR220"],
    }),
    ("RAYOS X PORTATIL", "MEDICO", True, 6, {
        "GE HEALTHCARE": ["AMX 240"],
    }),
    ("MONITOR DE SIGNOS VITALES", "MEDICO", True, 6, {
        "MINDRAY": ["IMEC 8", "UMEC 10"],
        "PHILIPS": ["EFFICIA CM12"],
    }),
    ("AUTOCLAVE", "MEDICO", True, 4, {
        "TUTTNAUER": ["3870 EA"],
    }),
    ("ULTRASONIDO", "MEDICO", True, 6, {
        "MINDRAY": ["DC 40"],
    }),
    ("BOMBA DE INFUSION", "MEDICO", True, 6, {
        "BBRAUN": ["INFUSOMAT SPACE"],
        "MINDRAY": ["SK 600 II"],
    }),
    ("DESFIBRILADOR", "MEDICO", True, 3, {
        "PHILIPS": ["HEARTSTART FR3"],
    }),
    ("INCUBADORA NEONATAL", "MEDICO", True, 4, {
        "DRAGER": ["ISOLETTE C2000"],
    }),
    ("ASPIRADOR DE SECRECIONES", "MEDICO", True, 6, {
        "GIMA": ["ASPIRET 50"],
    }),
    # --- Mantenimiento ---
    ("LAVADORA INDUSTRIAL", "INDUSTRIAL", True, 12, {
        "MILNOR": ["30022V6J"],
    }),
    ("REFRIGERADORA DE VACUNAS", "INDUSTRIAL", True, 6, {
        "HAIER": ["HBC 120"],
    }),
    ("MESA DE TRABAJO", "MOBILIARIO CLINICO", False, None, {
        "INDUMETAL": ["MT 120"],
    }),
    ("ESCRITORIO", "MOBILIARIO CLINICO", False, None, {
        "INDUMETAL": ["ESC 150"],
    }),
    ("ESTANTE METALICO", "MOBILIARIO CLINICO", False, None, {
        "INDUMETAL": ["EST 5N"],
    }),
    # --- Soporte tecnologico ---
    ("COMPUTADORA DE ESCRITORIO", "INFORMATICA", True, 12, {
        "DELL": ["OPTIPLEX 3000"],
        "HP": ["PRODESK 400 G7"],
    }),
    ("COMPUTADORA PORTATIL", "INFORMATICA", True, 12, {
        "LENOVO": ["THINKPAD E14"],
    }),
    ("IMPRESORA MULTIFUNCIONAL", "INFORMATICA", True, 12, {
        "EPSON": ["L3250", "L5290"],
    }),
]

# Lo que cuesta y cuanto dura, por categoria. El formulario de alta pide
# estos datos y la ficha del equipo los muestra; sin ellos la pantalla de
# detalle sale llena de "INDEFINIDO" y no se puede juzgar como se ve de
# verdad. Son ordenes de magnitud, no precios reales.
# (costo en lempiras, vida util en anios)
COSTO_POR_CATEGORIA = {
    "MEDICO": (450_000, 10),
    "INDUSTRIAL": (85_000, 12),
    "INFORMATICA": (18_000, 5),
    "INFRAESTRUCTURA": (60_000, 15),
    "MOBILIARIO CLINICO": (4_500, 20),
    "ELECTRICO": (120_000, 15),
}

# Donde esta cada equipo. Un ultrasonido no vive en Admision: vive en la
# sala donde se usa, y quien responde por el es de esa sala. Sembrarlos
# todos en la primera ubicacion de la lista hacia que el inventario entero
# dijera "[NO CLINICA] ADMISION", que no se parece a nada real.
#
# El valor es un trozo del nombre de la ubicacion, sin tildes: se busca por
# coincidencia para no depender de como este escrito el catalogo.
UBICACION_POR_TIPO = {
    "ULTRASONIDO": "GINECOLOG",
    "DESFIBRILADOR": "OBSERVACION DE ADULTOS",
    "AUTOCLAVE": "QUIROFANO",
    "INCUBADORA NEONATAL": "NEONATOLOG",
    "BOMBA DE INFUSION": "MEDICINA DE MUJERES",
    "MONITOR DE SIGNOS VITALES": "QUIROFANO",
    "ASPIRADOR DE SECRECIONES": "LABOR Y PARTO",
    "RAYOS X": "IMAGENOLOGIA",
    "RAYOS X PORTATIL": "OBSERVACION DE ADULTOS",
    "REFRIGERADORA DE VACUNAS": "FARMACIA",
    "COMPUTADORA DE ESCRITORIO": "ESTADISTICA",
    "IMPRESORA MULTIFUNCIONAL": "ADMISION",
    "LAVADORA INDUSTRIAL": "SALA",
}

# Los aparatos: (tipo, cuantos). El area responsable no se escribe aqui
# porque no es nuestra de decidir: sale de la categoria del tipo, que es
# donde vive esa regla.
EQUIPOS = [
    # Soporte tecnologico
    ("COMPUTADORA DE ESCRITORIO", 3),
    ("COMPUTADORA PORTATIL", 2),
    ("IMPRESORA MULTIFUNCIONAL", 2),
    # Biomedico. Son los que de verdad tiene alguien a su nombre en un
    # hospital, y los que hacen que la cola de biomedico se parezca a su
    # trabajo y no a una lista de escritorios.
    ("RAYOS X", 1),
    ("RAYOS X PORTATIL", 1),
    ("MONITOR DE SIGNOS VITALES", 4),
    ("BOMBA DE INFUSION", 3),
    ("AUTOCLAVE", 1),
    ("ULTRASONIDO", 1),
    ("DESFIBRILADOR", 2),
    ("INCUBADORA NEONATAL", 1),
    ("ASPIRADOR DE SECRECIONES", 2),
    # Mantenimiento
    ("LAVADORA INDUSTRIAL", 1),
    ("REFRIGERADORA DE VACUNAS", 2),
    ("MESA DE TRABAJO", 1),
    ("ESCRITORIO", 1),
    ("ESTANTE METALICO", 1),
    # Relleno, para que la paginacion tenga primera, ultima y un salto en
    # medio, que es donde se rompe cuando se rompe.
    ("ESCRITORIO", 7),
    ("ESTANTE METALICO", 6),
]


class Command(BaseCommand):
    help = "Siembra equipos y personal ficticios para probar atencion tecnica en local."

    def add_arguments(self, parser):
        parser.add_argument(
            "--borrar",
            action="store_true",
            help="Quita todo lo sembrado en lugar de crearlo.",
        )
        parser.add_argument(
            "--programar",
            metavar="AREA",
            choices=AREAS_DE_MANTENIMIENTO,
            help="Solo programa cinco equipos de prueba de esa area.",
        )
        parser.add_argument(
            "--responsable",
            help="Usuario que lleva los cuatro del mismo dia (con --programar).",
        )
        parser.add_argument(
            "--clave",
            default=CLAVE_POR_DEFECTO,
            help="Clave de los usuarios de prueba.",
        )
        parser.add_argument(
            "--aunque-no-sea-local",
            action="store_true",
            help="Permite correrlo contra una base que no esta en esta maquina.",
        )

    def handle(self, *args, **opciones):
        self._exigir_base_local(opciones["aunque_no_sea_local"])

        if opciones["borrar"]:
            self._borrar()
            return

        if opciones["programar"]:
            self._programar(opciones["programar"], opciones["responsable"])
            return

        with transaction.atomic():
            autor = self._autor()
            personas = self._sembrar_personal(autor, opciones["clave"])
            self._sembrar_catalogo()
            equipos = self._sembrar_equipos(autor, personas)
            self._sembrar_encargo(equipos, personas)

        self.stdout.write(self.style.SUCCESS(
            f"Listo. {len(personas)} personas y {len(equipos)} equipos de prueba.\n"
            f"Usuarios: {', '.join(sorted(personas))}\n"
            f"Para deshacerlo: manage.py sembrar_equipos_prueba --borrar"
        ))

    # -- guardas -----------------------------------------------------------

    def _exigir_base_local(self, permitido):
        """Datos falsos en produccion son peores que no tener datos."""
        if permitido:
            return
        host = (settings.DATABASES["default"].get("HOST") or "").strip()
        if host.lower() not in HOSTS_LOCALES:
            raise CommandError(
                f"La base esta en «{host}», que no es esta maquina. Son datos "
                f"ficticios: si de verdad van ahi, pase --aunque-no-sea-local."
            )

    def _autor(self):
        """Quien figura como creador de las filas.

        Los modelos exigen `creado_por` y no admiten nulo, asi que hace falta
        alguien. Se toma un superusuario porque es el unico que con certeza
        existe en un entorno de desarrollo recien levantado.
        """
        autor = User.objects.filter(is_superuser=True).order_by("pk").first()
        if autor is None:
            raise CommandError(
                "No hay ningun superusuario. Cree uno con "
                "«manage.py createsuperuser» antes de sembrar."
            )
        return autor

    # -- siembra -----------------------------------------------------------

    def _sembrar_personal(self, autor, clave):
        personas = {}
        for i, (usuario, nombre, apellido, area, tipo) in enumerate(PERSONAL):
            unidad = self._unidad_para(area)
            cuenta, nueva = User.objects.get_or_create(
                username=usuario,
                defaults={
                    "first_name": nombre,
                    "last_name": apellido,
                    "is_active": True,
                },
            )
            if nueva:
                cuenta.set_password(clave)
                cuenta.save(update_fields=["password"])

            empleado, _ = Empleado.objects.get_or_create(
                usuario=cuenta,
                defaults={
                    "dni": str(RANGO_DNI[0] + i),
                    "primer_nombre": nombre,
                    "primer_apellido": apellido,
                    "estado": EstadoRegistro.ACTIVO,
                    "creado_por": autor,
                    "modificado_por": autor,
                },
            )
            PersonalNoClinico.objects.get_or_create(
                empleado=empleado,
                defaults={
                    "tipo": tipo,
                    "servicio_unidad": unidad,
                    "creado_por": autor,
                    "modificado_por": autor,
                },
            )
            if area is not None:
                self._dar_permiso_de_mantenimiento(cuenta)

            personas[usuario] = empleado
        return personas

    def _dar_permiso_de_mantenimiento(self, cuenta):
        """El rol que abre el panel, el calendario y las ordenes.

        El area dice de quien es el trabajo; el rol dice si la persona puede
        entrar a las pantallas donde se gestiona. Son dos cosas distintas y
        hacen falta las dos: sin esto, un tecnico de prueba entraba al sistema
        y recibia "Acceso denegado" en su propio panel, que no es lo que pasa
        con un tecnico de verdad.
        """
        unidad = Unidad.objects.filter(nombre_corto_unidad=UNIDAD_DEL_ROL).first()
        if unidad is None:
            raise CommandError(
                f"Falta la unidad con nombre corto «{UNIDAD_DEL_ROL}», que es "
                f"la que concede el permiso del modulo de equipos."
            )
        PerfilUnidad.objects.get_or_create(
            usuario=cuenta,
            servicio_unidad=unidad,
            alcance=AlcanceUsuario.UNIDAD,
            defaults={"rol": ROL_DE_MANTENIMIENTO},
        )

    def _unidad_para(self, nombre):
        """La unidad del area, o una cualquiera para quien no es tecnico.

        `PersonalNoClinico.servicio_unidad` no admite nulo, de modo que las
        personas solicitantes tambien necesitan una. Se les pone una que no
        sea ninguna de las tres tecnicas, para que no aparezcan como posibles
        responsables de un encargo.
        """
        if nombre is not None:
            unidad = Unidad.objects.filter(nombre_unidad=nombre).order_by("pk").first()
            if unidad is None:
                raise CommandError(
                    f"Falta la unidad «{nombre}». Creela en el panel de "
                    f"administracion (Servicio › Unidades) y vuelva a correr esto."
                )
            return unidad

        unidad = (
            Unidad.objects.exclude(
                nombre_unidad__in=["MANTENIMIENTO", "BIOMEDICO", "SOPORTE TECNOLOGICO"]
            )
            .order_by("pk")
            .first()
        )
        if unidad is None:
            raise CommandError(
                "No hay ninguna unidad fuera de las tres areas tecnicas donde "
                "ubicar a las personas solicitantes."
            )
        return unidad

    def _sembrar_catalogo(self):
        """Tipos, marcas y modelos, con todos sus campos puestos.

        Un tipo a medio llenar no se nota hasta que alguien filtra: el
        desplegable de marca sale vacio y el de modelo tambien, y la pantalla
        parece rota cuando lo que falta es el dato.

        De un tipo que ya existia solo se completa lo que esta en blanco. Los
        tipos del hospital son suyos: su criterio de preventivo no se pisa.
        """
        for nombre, categoria, electronico, frecuencia, marcas in CATALOGO:
            tipo = TipoDispositivo.objects.filter(nombre=nombre).first()
            if tipo is None:
                tipo = TipoDispositivo(
                    nombre=nombre,
                    categoria=self._categoria(categoria),
                    tecnologia=self._tecnologia(electronico),
                    frecuencia_mantenimiento_meses=frecuencia,
                    descripcion=MARCA_OBSERVACION,
                )
                tipo.save()
            elif frecuencia and tipo.frecuencia_mantenimiento_meses is None:
                tipo.frecuencia_mantenimiento_meses = frecuencia
                tipo.save()

            for nombre_marca, modelos in marcas.items():
                marca = self._marca(nombre_marca)
                # La marca se declara en el tipo aparte de los modelos: el
                # formulario ofrece las marcas del tipo, no las que ya tienen
                # un modelo registrado.
                tipo.marcas.add(marca)
                for nombre_modelo in modelos:
                    ModeloDispositivo.objects.get_or_create(
                        tipo=tipo,
                        marca=marca,
                        nombre=nombre_modelo,
                        defaults={"descripcion": MARCA_OBSERVACION},
                    )

    def _marca(self, nombre):
        marca = MarcaDispositivo.objects.filter(nombre=nombre).first()
        if marca is None:
            marca = MarcaDispositivo(nombre=nombre, descripcion=MARCA_OBSERVACION)
            marca.save()
        return marca

    def _categoria(self, nombre):
        categoria = CategoriaEquipo.objects.filter(nombre=nombre).first()
        if categoria is None:
            raise CommandError(
                f"Falta la categoria «{nombre}» en el catalogo de equipos."
            )
        return categoria

    def _tecnologia(self, electronico):
        nombre = "ELECTRONICO" if electronico else "NO ELECTRONICO"
        tecnologia = TecnologiaEquipo.objects.filter(nombre=nombre).first()
        if tecnologia is None:
            raise CommandError(f"Falta la tecnologia «{nombre}» en el catalogo.")
        return tecnologia

    def _proveedores(self):
        """Los proveedores inventados. `procedencia` no admite nulo.

        No se reutiliza un proveedor real del hospital: quedaria con dos
        docenas de equipos falsos a su nombre en los reportes de procedencia,
        y eso es ensuciar un dato que si es suyo. Son varios y no uno solo
        porque con un unico proveedor el filtro por procedencia no filtra:
        devuelve siempre la lista entera.
        """
        proveedores = []
        for nombre, tipo, rtn, telefono, contacto, correo in PROVEEDORES:
            proveedor = Procedencia.objects.filter(nombre=nombre).first()
            if proveedor is None:
                proveedor = Procedencia(
                    nombre=nombre,
                    tipo=tipo,
                    rtn=rtn,
                    telefono=telefono,
                    contacto=contacto,
                    correo=correo,
                    activo=True,
                )
                proveedor.save()
            proveedores.append(proveedor)
        return proveedores

    def _sembrar_equipos(self, autor, personas):
        """Los aparatos, contados por tipo y no por posicion.

        La ficha no identifica al equipo que toca: es solo un numero libre
        del rango de prueba. Antes se recorrian las fichas en orden y se
        daba por hecho que la ficha N era del tipo que ocupaba la posicion N
        de la lista; al cambiar la lista, cada ficha pasaba a ser de otro
        tipo y lo sembrado la vez anterior ocupaba el sitio de lo nuevo. Por
        eso se cuenta cuantos hay ya de cada tipo y se crean los que falten.
        """
        ubicacion = self._ubicacion()
        proveedores = self._proveedores()
        # Los equipos se reparten entre todas las personas de prueba, no solo
        # entre las dos solicitantes: un tecnico tambien responde por los
        # aparatos que tiene a su nombre, y sin eso su pantalla de "Mis
        # equipos" sale vacia y no se puede juzgar.
        responsables = [personas[usuario] for usuario, *_ in PERSONAL]

        por_tipo = {}
        for nombre_tipo, cantidad in EQUIPOS:
            por_tipo[nombre_tipo] = por_tipo.get(nombre_tipo, 0) + cantidad

        fichas = self._fichas_libres()
        creados = []
        for nombre_tipo, cantidad in por_tipo.items():
            tipo = TipoDispositivo.objects.get(nombre=nombre_tipo)
            ya_sembrados = list(
                Dispositivo.objects.filter(
                    tipo=tipo, observaciones__startswith=MARCA_OBSERVACION
                ).order_by("pk")[:cantidad]
            )

            for equipo in ya_sembrados:
                self._completar_equipo(equipo, autor)
                creados.append(equipo)

            for _ in range(cantidad - len(ya_sembrados)):
                # Los proveedores se van turnando: si todos los equipos
                # fueran del mismo, filtrar por procedencia devolveria
                # siempre la lista entera y no se veria si el filtro sirve.
                proveedor = proveedores[len(creados) % len(proveedores)]
                creados.append(
                    self._crear_equipo(tipo, next(fichas), autor, proveedor)
                )

        # Una version anterior sembraba de mas en algunos tipos, porque
        # contaba por posicion de la ficha. Esos sobrantes siguen en la base y
        # son relleno util para la paginacion, pero quedarian a medio llenar
        # si solo se completaran los que esta corrida maneja.
        for equipo in Dispositivo.objects.filter(
            observaciones__startswith=MARCA_OBSERVACION
        ).select_related("tipo__categoria"):
            if equipo not in creados:
                self._completar_equipo(equipo, autor)
                creados.append(equipo)

        for posicion, equipo in enumerate(creados):
            donde = self._ubicacion_para(equipo.tipo, ubicacion)
            # No se usa get_or_create: la condicion que identifica a la
            # asignacion vigente es `fecha_fin` nula, y eso es un filtro,
            # no un valor que se pueda pasar al constructor.
            vigente = AsignacionDispositivo.objects.filter(
                dispositivo=equipo, fecha_fin__isnull=True
            ).first()
            if vigente is None:
                AsignacionDispositivo.objects.create(
                    dispositivo=equipo,
                    ubicacion=donde,
                    responsable=responsables[posicion % len(responsables)],
                    observaciones=MARCA_OBSERVACION,
                    creado_por=autor,
                    modificado_por=autor,
                )
            elif (
                vigente.ubicacion_id != donde.pk
                and vigente.observaciones == MARCA_OBSERVACION
            ):
                # Se corrige la ubicacion de lo que sembro una version
                # anterior, que ponia todo en la primera de la lista. Solo
                # la de las asignaciones marcadas: la que movio una persona
                # no se toca.
                vigente.ubicacion = donde
                vigente.modificado_por = autor
                vigente.save()
        return creados

    def _fichas_libres(self):
        """Las fichas del rango de prueba que todavia no usa nadie."""
        ocupadas = set(
            Dispositivo.objects.filter(
                inventario_numero_ficha__startswith="F/9"
            ).values_list("inventario_numero_ficha", flat=True)
        )
        for ficha in range(RANGO_FICHA[0], RANGO_FICHA[1] + 1):
            if f"F/{ficha}" not in ocupadas:
                yield ficha
        raise CommandError("Se agoto el rango de fichas de prueba.")

    def _completar_equipo(self, equipo, autor):
        """Le pone lo que falte a un equipo sembrado por una version anterior.

        Se completa en vez de obligar a borrar y volver a sembrar, que se
        llevaria por delante los encargos y las ordenes que el usuario ya
        hizo sobre esos equipos.
        """
        cambios = False
        modelo = self._modelo_de(equipo.tipo)
        if equipo.marca_id is None and modelo is not None:
            equipo.marca = modelo.marca
            equipo.modelo = modelo
            cambios = True

        if not equipo.numero_serie:
            self._poner_ficha_tecnica(equipo)
            cambios = True

        if cambios:
            equipo.modificado_por = autor
            equipo.save()

    def _poner_ficha_tecnica(self, equipo):
        """Serie, inventario, fecha, costo y vida util.

        El formulario de alta los pide y la ficha del equipo los muestra.
        Sin ellos la pantalla de detalle sale llena de "INDEFINIDO" y no se
        puede ver como queda de verdad.

        Todo sale del numero de ficha, que ya es unico: asi dos corridas del
        comando no se pelean por una serie repetida.
        """
        numero = "".join(
            c for c in (equipo.inventario_numero_ficha or "") if c.isdigit()
        )
        costo, vida = COSTO_POR_CATEGORIA.get(
            equipo.tipo.categoria.nombre, (10_000, 10)
        )

        equipo.numero_serie = f"SN-PRUEBA-{numero}"
        equipo.inventario_bienes_nacionales = f"BN-{numero}"
        # Escalonadas hacia atras para que la garantia y la vida util no
        # salgan todas iguales el mismo dia.
        equipo.fecha_instalacion = timezone.localdate() - timedelta(
            days=30 * (int(numero[-2:] or 0) % 48)
        )
        equipo.costo_adquisicion = costo
        equipo.vida_util_anios = vida

    def _crear_equipo(self, tipo, ficha, autor, proveedor):
        # La marca y el modelo salen del catalogo que acaba de sembrarse.
        # Dejarlos en nulo, como quedaban antes, era justo lo que rompia el
        # filtrado: un equipo sin marca no aparece al filtrar por ninguna.
        modelo = self._modelo_de(tipo)
        equipo = Dispositivo(
            tipo=tipo,
            marca=modelo.marca if modelo else None,
            modelo=modelo,
            area=tipo.categoria.area_responsable,
            modalidad_procedencia=ModalidadProcedencia.COMPRA,
            procedencia=proveedor,
            inventario_numero_ficha=f"F/{ficha}",
            estado=EstadoDispositivo.OPERATIVO,
            criticidad=CriticidadDispositivo.MEDIA,
            observaciones=MARCA_OBSERVACION,
            creado_por=autor,
            modificado_por=autor,
        )
        self._poner_ficha_tecnica(equipo)
        equipo.save()
        return equipo

    def _modelo_de(self, tipo):
        """Un modelo cualquiera del tipo, para no dejar el equipo sin marca."""
        return (
            ModeloDispositivo.objects.filter(tipo=tipo, activo=True)
            .order_by("pk")
            .first()
        )

    def _ubicacion(self):
        ubicacion = ExpedienteUbicacion.objects.order_by("pk").first()
        if ubicacion is None:
            raise CommandError(
                "No hay ubicaciones en el catalogo. Correr antes "
                "«manage.py poblar_ubicaciones»."
            )
        return ubicacion

    def _ubicacion_para(self, tipo, por_defecto):
        """La sala donde se usa ese equipo, si se reconoce; si no, la de todos.

        Se compara contra el texto de la ubicacion y no contra una llave
        porque el catalogo de ubicaciones es del hospital: sus nombres se
        escriben con tildes, con prefijo y a veces repetidos, y cualquier
        llave que inventaramos aqui se desincronizaria a la primera.
        """
        buscado = UBICACION_POR_TIPO.get(tipo.nombre)
        if not buscado:
            return por_defecto

        for ubicacion in self._ubicaciones():
            if buscado in _sin_tildes(str(ubicacion)):
                return ubicacion
        return por_defecto

    def _ubicaciones(self):
        if not hasattr(self, "_cache_ubicaciones"):
            self._cache_ubicaciones = list(
                ExpedienteUbicacion.objects.order_by("pk")
            )
        return self._cache_ubicaciones

    def _sembrar_encargo(self, equipos, personas):
        """Un encargo ya abierto, para que el bloqueo se vea sin pedir nada.

        Es el unico dato de esta siembra que no es inventario: sin el, el
        boton «Ya solicitado» solo aparece despues de que alguien haga una
        solicitud a mano, y entonces ya no se esta probando el bloqueo sino
        recordandolo.

        El equipo no se elige por comodidad sino por su area: el encargo tiene
        que ir a nombre de alguien de la misma area de destino, igual que lo
        exige el formulario. Un encargo sembrado que el propio sistema
        rechazaria no prueba nada.
        """
        tecnicos = {
            "BIOMEDICO": personas["prueba_bio1"],
            "MANTENIMIENTO": personas["prueba_mant1"],
        }

        for equipo in equipos:
            area = equipo.area.nombre_unidad if equipo.area_id else None
            tecnico = tecnicos.get(area)
            if tecnico is None or tecnico.usuario is None:
                continue
            if TicketMantenimiento.objects.filter(dispositivo=equipo).exists():
                continue

            asignacion = AsignacionDispositivo.objects.filter(
                dispositivo=equipo, fecha_fin__isnull=True
            ).first()
            if asignacion is None or asignacion.responsable.usuario is None:
                continue

            crear_ticket(
                asignacion.responsable.usuario,
                dispositivo=equipo,
                asignado_a=tecnico.usuario,
                problema=f"{MARCA_OBSERVACION}: no enciende.",
            )
            return

    def _programar(self, area, usuario):
        """Cinco planes sobre equipos sembrados; los que ya haya cuentan."""
        personas = list(
            usuarios_de_mantenimiento().filter(pk__in=usuarios_en_areas([area]))
        )
        if usuario:
            personas.sort(key=lambda persona: persona.username != usuario)
        if not personas or (usuario and personas[0].username != usuario):
            raise CommandError(
                f"No hay a quien asignarle los planes en {area}: revise el "
                "personal del area o el usuario pedido."
            )

        equipos = Dispositivo.objects.filter(
            observaciones__startswith=MARCA_OBSERVACION,
            area__nombre_unidad=area,
            baja__isnull=True,
        ).order_by("pk")
        hechos = PlanMantenimiento.objects.filter(
            dispositivo__in=equipos, observaciones=MARCA_OBSERVACION
        ).count()
        libres = equipos.filter(plan_mantenimiento__isnull=True)[
            : max(0, PLANES_DE_PRUEBA - hechos)
        ]

        dia = self._dia_habil(timezone.localdate() + timedelta(days=1))
        otro_dia = self._dia_habil(dia + timedelta(days=6))

        with transaction.atomic():
            for numero, equipo in enumerate(libres, start=hechos):
                junto = numero < PLANES_EL_MISMO_DIA
                plan = crear_plan(
                    dispositivo=equipo,
                    responsable=personas[0] if junto else personas[-1],
                    frecuencia_meses=equipo.frecuencia_mantenimiento or 6,
                    fecha_inicio=dia if junto else otro_dia,
                    trabaja_fines_de_semana=False,
                    creado_por=self._autor(),
                    observaciones=MARCA_OBSERVACION,
                )
                self.stdout.write(
                    f"{equipo.codigo}: {plan.fecha_inicio:%d/%m/%Y}, "
                    f"{plan.responsable.username}"
                )

        self.stdout.write(self.style.SUCCESS("Programacion de prueba lista."))

    @staticmethod
    def _dia_habil(fecha):
        while fecha.weekday() > 4:
            fecha += timedelta(days=1)
        return fecha

    # -- vuelta atras --------------------------------------------------------

    def _borrar(self):
        """Quita lo sembrado, de la punta hacia la raiz.

        El orden importa: casi todas las llaves son PROTECT, asi que un
        equipo no se va mientras tenga encargos y un empleado no se va
        mientras tenga asignaciones.
        """
        with transaction.atomic():
            equipos = Dispositivo.objects.filter(
                observaciones__startswith=MARCA_OBSERVACION
            )
            tickets = TicketMantenimiento.objects.filter(dispositivo__in=equipos)
            MovimientoTicket.objects.filter(ticket__in=tickets).delete()
            cuantos_tickets = tickets.count()
            tickets.delete()

            # Los planes sujetan al equipo. Con ellos se van sus visitas.
            PlanMantenimiento.objects.filter(dispositivo__in=equipos).delete()
            AsignacionDispositivo.objects.filter(dispositivo__in=equipos).delete()
            cuantos_equipos = equipos.count()
            equipos.delete()

            # Modelos, luego marcas, luego tipos: las llaves son PROTECT y
            # cada uno sujeta al siguiente. Solo lo que puso este comando, y
            # solo si ya no lo usa nadie.
            ModeloDispositivo.objects.filter(
                descripcion=MARCA_OBSERVACION, dispositivos__isnull=True
            ).delete()
            marcas = MarcaDispositivo.objects.filter(
                descripcion=MARCA_OBSERVACION,
                dispositivos__isnull=True,
                modelos__isnull=True,
            )
            for marca in marcas:
                # La marca figura en los tipos; hay que soltarla de ahi antes
                # de quitarla, incluso de un tipo que si es del hospital.
                marca.tipos.clear()
            marcas.delete()

            # Los tipos, ya sueltos de modelos y marcas.
            TipoDispositivo.objects.filter(
                descripcion=MARCA_OBSERVACION,
                dispositivos__isnull=True,
                modelos__isnull=True,
            ).delete()

            # "PROVEEDOR DE PRUEBA" es el unico que sembraba la primera
            # version de este comando. Se sigue barriendo para que no quede
            # colgado en la pantalla de procedencias de quien ya lo corrio.
            Procedencia.objects.filter(
                nombre__in=(
                    [nombre for nombre, *_ in PROVEEDORES]
                    + ["PROVEEDOR DE PRUEBA"]
                ),
                dispositivos__isnull=True,
            ).delete()

            cuentas = User.objects.filter(username__startswith=PREFIJO_USUARIO)
            PerfilUnidad.objects.filter(usuario__in=cuentas).delete()
            empleados = Empleado.objects.filter(usuario__in=cuentas)
            PersonalNoClinico.objects.filter(empleado__in=empleados).delete()
            cuantas_personas = cuentas.count()
            empleados.delete()
            cuentas.delete()

        self.stdout.write(self.style.SUCCESS(
            f"Borrados {cuantos_equipos} equipos, {cuantos_tickets} encargos y "
            f"{cuantas_personas} personas de prueba."
        ))

"""Siembra equipos, personal y un encargo abierto para probar en local.

ORIGEN DEL FLUJO
----------------
    python manage.py sembrar_equipos_prueba
    python manage.py sembrar_equipos_prueba --borrar

POR QUE EXISTE
--------------
Las pantallas de atencion tecnica no se pueden juzgar con el inventario real
de un entorno de desarrollo, que suele tener uno o dos aparatos: la
paginacion no se ve, los filtros no filtran nada y el bloqueo por solicitud
activa no llega a aparecer nunca. Este comando pone material suficiente para
que esas tres cosas se vean, y nada mas.

QUE CREA
--------
Personal tecnico en BIOMEDICO y MANTENIMIENTO (dos por area), dos personas
solicitantes sin area tecnica, los equipos del catalogo que faltaban, los
aparatos propiamente dichos y un encargo ya abierto sobre uno de ellos.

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

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.constants.choices_constants import (
    EstadoRegistro,
    TipoPersonalNoClinico,
)
from equipos.models import (
    AsignacionDispositivo,
    CategoriaEquipo,
    CriticidadDispositivo,
    Dispositivo,
    EstadoDispositivo,
    ModalidadProcedencia,
    MovimientoTicket,
    Procedencia,
    TipoProcedencia,
    TecnologiaEquipo,
    TicketMantenimiento,
    TipoDispositivo,
)
from equipos.services.ticket_service import crear_ticket
from expediente.models import ExpedienteUbicacion
from rrhh.models import Empleado, PersonalNoClinico
from servicio.models import Unidad

PREFIJO_USUARIO = "prueba_"
MARCA_OBSERVACION = "DATOS DE PRUEBA (sembrar_equipos_prueba)"
RANGO_DNI = (900_000_000_000, 900_000_000_099)
RANGO_FICHA = (900_000, 900_099)
CLAVE_POR_DEFECTO = "prueba1234"
PROVEEDOR_DE_PRUEBA = "PROVEEDOR DE PRUEBA"

HOSTS_LOCALES = {"", "localhost", "127.0.0.1", "::1"}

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

# Tipos de equipo que el catalogo todavia no tenia. El cuarto dato dice si el
# aparato es electronico; de ahi sale la tecnologia.
TIPOS_NUEVOS = [
    ("RAYOS X", "MEDICO", True),
    ("RAYOS X PORTATIL", "MEDICO", True),
    ("LAVADORA INDUSTRIAL", "INDUSTRIAL", True),
    ("MESA DE TRABAJO", "MOBILIARIO CLINICO", False),
    ("ESCRITORIO", "MOBILIARIO CLINICO", False),
    ("ESTANTE METALICO", "MOBILIARIO CLINICO", False),
]

# Los aparatos: (tipo, cuantos). El area responsable no se escribe aqui
# porque no es nuestra de decidir: sale de la categoria del tipo, que es
# donde vive esa regla.
EQUIPOS = [
    ("COMPUTADORA DE ESCRITORIO", 3),
    ("COMPUTADORA PORTATIL", 2),
    ("IMPRESORA MULTIFUNCIONAL", 2),
    ("RAYOS X", 1),
    ("RAYOS X PORTATIL", 1),
    ("LAVADORA INDUSTRIAL", 1),
    ("MESA DE TRABAJO", 1),
    ("ESCRITORIO", 1),
    ("ESTANTE METALICO", 1),
    # Relleno. Trece equipos mas llevan el listado a veinticuatro, que son
    # tres paginas: suficiente para que la paginacion tenga primera,
    # ultima y un salto en medio, que es donde se rompe cuando se rompe.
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

        with transaction.atomic():
            autor = self._autor()
            personas = self._sembrar_personal(autor, opciones["clave"])
            self._sembrar_tipos()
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
            personas[usuario] = empleado
        return personas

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

    def _sembrar_tipos(self):
        for nombre, categoria, electronico in TIPOS_NUEVOS:
            if TipoDispositivo.objects.filter(nombre=nombre).exists():
                continue
            TipoDispositivo.objects.create(
                nombre=nombre,
                categoria=self._categoria(categoria),
                tecnologia=self._tecnologia(electronico),
                descripcion=MARCA_OBSERVACION,
            )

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

    def _proveedor(self):
        """Un proveedor inventado, porque `procedencia` no admite nulo.

        No se reutiliza un proveedor real del hospital: quedaria con dos
        docenas de equipos falsos a su nombre en los reportes de procedencia,
        y eso es ensuciar un dato que si es suyo.
        """
        proveedor, _ = Procedencia.objects.get_or_create(
            nombre=PROVEEDOR_DE_PRUEBA,
            defaults={"tipo": TipoProcedencia.EMPRESA, "activo": True},
        )
        return proveedor

    def _sembrar_equipos(self, autor, personas):
        ubicacion = self._ubicacion()
        proveedor = self._proveedor()
        # Los equipos se reparten entre las dos personas solicitantes, para que
        # ninguna de las dos vea una lista vacia.
        responsables = [personas["prueba_sol1"], personas["prueba_sol2"]]

        creados = []
        ficha = RANGO_FICHA[0]
        for nombre_tipo, cantidad in EQUIPOS:
            tipo = TipoDispositivo.objects.get(nombre=nombre_tipo)
            for _ in range(cantidad):
                if ficha > RANGO_FICHA[1]:
                    raise CommandError("Se agoto el rango de fichas de prueba.")
                equipo = self._equipo(tipo, ficha, autor, proveedor)
                ficha += 1
                creados.append(equipo)
                # No se usa get_or_create: la condicion que identifica a la
                # asignacion vigente es `fecha_fin` nula, y eso es un filtro,
                # no un valor que se pueda pasar al constructor.
                ya_asignado = AsignacionDispositivo.objects.filter(
                    dispositivo=equipo, fecha_fin__isnull=True
                ).exists()
                if not ya_asignado:
                    AsignacionDispositivo.objects.create(
                        dispositivo=equipo,
                        ubicacion=ubicacion,
                        responsable=responsables[len(creados) % 2],
                        observaciones=MARCA_OBSERVACION,
                        creado_por=autor,
                        modificado_por=autor,
                    )
        return creados

    def _equipo(self, tipo, ficha, autor, proveedor):
        existente = Dispositivo.objects.filter(
            inventario_numero_ficha=f"F/{ficha}"
        ).first()
        if existente is not None:
            return existente

        # Marca y modelo se quedan en nulo a proposito. El modelo exige que la
        # marca figure entre las del tipo, y sembrar esa correspondencia solo
        # para datos falsos ensuciaria el catalogo real, que es del hospital.
        return Dispositivo.objects.create(
            tipo=tipo,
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

    def _ubicacion(self):
        ubicacion = ExpedienteUbicacion.objects.order_by("pk").first()
        if ubicacion is None:
            raise CommandError(
                "No hay ubicaciones en el catalogo. Correr antes "
                "«manage.py poblar_ubicaciones»."
            )
        return ubicacion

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

            AsignacionDispositivo.objects.filter(dispositivo__in=equipos).delete()
            cuantos_equipos = equipos.count()
            equipos.delete()

            TipoDispositivo.objects.filter(
                descripcion=MARCA_OBSERVACION, dispositivos__isnull=True
            ).delete()

            Procedencia.objects.filter(
                nombre=PROVEEDOR_DE_PRUEBA, dispositivos__isnull=True
            ).delete()

            cuentas = User.objects.filter(username__startswith=PREFIJO_USUARIO)
            empleados = Empleado.objects.filter(usuario__in=cuentas)
            PersonalNoClinico.objects.filter(empleado__in=empleados).delete()
            cuantas_personas = cuentas.count()
            empleados.delete()
            cuentas.delete()

        self.stdout.write(self.style.SUCCESS(
            f"Borrados {cuantos_equipos} equipos, {cuantos_tickets} encargos y "
            f"{cuantas_personas} personas de prueba."
        ))

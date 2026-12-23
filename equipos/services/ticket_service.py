"""Reglas de los tickets de mantenimiento y soporte.

Aqui vive todo lo que decide que pasa con un encargo: el ruteo (a que area va
segun el equipo), la numeracion, los equipos que una persona tiene a cargo, el
alta, la bitacora, la cola de quien atiende y las transiciones.

Las transiciones son el grueso: aceptar -que abre la orden de trabajo o la
engancha a una ya abierta de la misma salida-, reasignar cuando la persona
elegida no esta de turno, rechazar lo que no corresponde, retirar lo que quien
pidio ya no necesita, y poner los encargos de acuerdo con su orden cuando esa
orden se cierra o se anula.

Todas siguen el mismo patron: releer la fila con `select_for_update()` como
primer paso dentro de la transaccion y abandonar si el encargo ya no esta
donde se creia. La copia que trae quien llama puede estar vieja, y dos POST
simultaneos pasarian los dos la comprobacion de estado.
"""

import datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from equipos.models import (
    ClaseMantenimiento,
    CorrelativoTicket,
    CriticidadDispositivo,
    Dispositivo,
    EquipoEnOrdenTrabajo,
    EstadoDispositivo,
    EstadoOrdenTrabajo,
    EstadoTicket,
    MovimientoTicket,
    OrdenTrabajoMantenimiento,
    OrigenOrdenTrabajo,
    TicketMantenimiento,
    TipoMovimientoTicket,
)
from equipos.permisos import (
    areas_de_encargos,
    puede_actuar_sobre_ticket,
    puede_atender_tickets,
)
from equipos.services.area_service import unidad_de

# Cuanto puede separar a dos encargos para seguir siendo la misma salida. El
# diseno lo fija en una hora: mas alla, el tecnico ya bajo, firmo y volvio.
VENTANA_MISMA_SALIDA = datetime.timedelta(hours=1)

# Correspondencia que siembra la migracion 0048. Es solo el punto de partida:
# la verdad vive en `CategoriaEquipo.area_responsable`, que se corrige desde el
# catalogo sin tocar codigo.
AREA_POR_CATEGORIA = {
    "INFORMATICA": "SOPORTE TECNOLOGICO",
    "MEDICO": "BIOMEDICO",
    "ELECTRICO": "MANTENIMIENTO",
    "INDUSTRIAL": "MANTENIMIENTO",
    "INFRAESTRUCTURA": "MANTENIMIENTO",
    "MOBILIARIO CLINICO": "MANTENIMIENTO",
}


# Lo que se le dice a quien intenta pedir ayuda por un equipo cuya categoria
# nadie clasifico. Una sola frase para el servicio y los formularios.
MENSAJE_CATEGORIA_SIN_AREA = (
    "Ese equipo pertenece a una categoría que todavía no tiene área "
    "responsable, así que la solicitud no llegaría a nadie. Avise a "
    "Equipos para que le asignen el área a esa categoría."
)


def area_que_atiende(dispositivo):
    """Unidad que da servicio al equipo, o None si nadie lo ha definido.

    Es un dato y no un if por categoria: quien pide ayuda nunca debe saber
    quien arregla que, y cuando alguien agregue una categoria nueva al
    catalogo el ruteo se le configura ahi, no en el codigo. None significa
    "categoria sin clasificar": quien llama debe avisarlo en vez de crear un
    ticket que ningun area veria.
    """
    categoria = getattr(dispositivo.tipo, "categoria", None)
    if categoria is None:
        return None
    return categoria.area_responsable


def siguiente_correlativo(anio, area):
    """Entrega el siguiente numero del anio para esa area, empezando en 1.

    Es el unico punto del modulo que bloquea en vez de numerar por `pk`: el
    correlativo reinicia cada enero, asi que no puede salir del id, y hay que
    leer el ultimo entregado y sumarle uno. Si dos peticiones leyeran a la vez
    recibirian el mismo turno; `select_for_update` sobre la fila hace que la
    segunda espere a la primera. El bloqueo evita que el error llegue a un
    usuario; lo que hace imposible un duplicado es el constraint
    `equipo_ticket_correlativo_unico` de la tabla de tickets.

    La fila es por area y anio, no por anio: cada area numera por su cuenta,
    de modo que el encargo numero 1 de soporte tecnologico y el numero 1 de
    biomedico conviven. Dos areas distintas no se bloquean entre si, que es
    ademas lo que uno quiere de un contador compartido por tres equipos.

    El llamador debe pedir el numero dentro de la misma transaccion que
    inserta el ticket: esta funcion cierra su `atomic` al volver, de modo que
    si el alta falla despues el numero se quema (hueco en la serie) y, si se
    reutiliza un numero ya entregado, el constraint responde con un
    IntegrityError crudo y no con un ValidationError.
    """
    with transaction.atomic():
        CorrelativoTicket.objects.get_or_create(anio=anio, area=area)
        fila = CorrelativoTicket.objects.select_for_update().get(
            anio=anio, area=area
        )
        fila.ultimo += 1
        fila.save(update_fields=["ultimo"])
        return fila.ultimo


def anotar_movimiento(ticket, tipo, anterior, nuevo, hecho_por, motivo=""):
    """Deja una linea en la bitacora del ticket y la devuelve.

    Siempre agrega: nunca reescribe una linea anterior, porque la bitacora
    existe para que cada traspaso intermedio siga siendo legible. Quien llama
    pasa los valores ya como texto legible (etiqueta o nombre) y es quien
    decide si la anotacion va dentro de su propia transaccion junto al cambio
    que describe.
    """
    return MovimientoTicket.objects.create(
        ticket=ticket,
        tipo=tipo,
        valor_anterior=anterior,
        valor_nuevo=nuevo,
        motivo=motivo,
        hecho_por=hecho_por,
    )


#: Lo que sigue en pie. Un encargo en estos estados ya esta ocupando a
#: alguien, asi que pedir otro por el mismo equipo solo duplica trabajo.
ESTADOS_ABIERTOS = (EstadoTicket.PEDIDO, EstadoTicket.ACEPTADO)


def equipos_con_encargo_abierto(user):
    """Ids de los equipos de esa persona que ya tienen una solicitud en pie.

    Evita el duplicado por la via que de verdad ocurre: la impresora sigue
    sin funcionar al dia siguiente, quien la reporto no recuerda si ya lo
    hizo y vuelve a pedir. Dos encargos por la misma falla son dos turnos en
    la cola y dos salidas del tecnico para una sola averia.

    Se mira el equipo y no quien pidio: si un companero ya reporto el mismo
    aparato, pedirlo de nuevo duplica igual. Resuelto, rechazado y retirado
    no cuentan, porque entonces si hace falta volver a pedir.
    """
    if user is None or not user.is_authenticated:
        return set()

    return set(
        TicketMantenimiento.objects.filter(
            dispositivo__in=equipos_a_cargo_de(user),
            estado__in=ESTADOS_ABIERTOS,
        ).values_list("dispositivo_id", flat=True)
    )


def apartar_equipo_sin_encargo(dispositivo):
    """Bloquea el equipo y comprueba que no tenga ya una solicitud en pie.

    La llaman las dos altas -digital y papel- justo antes de crear, dentro de
    su transaccion. El bloqueo es lo que sirve contra el doble clic: la segunda
    peticion espera a la primera y entonces si ve su encargo. Preguntar sin
    bloquear dejaria pasar a las dos.

    Un equipo descrito a mano no se puede comparar con otro: no se comprueba.
    """
    if dispositivo is None:
        return

    Dispositivo.objects.select_for_update().get(pk=dispositivo.pk)
    abierto = (
        TicketMantenimiento.objects.filter(
            dispositivo=dispositivo, estado__in=ESTADOS_ABIERTOS
        )
        .order_by("pk")
        .first()
    )

    if abierto is not None:
        raise ValueError(
            f"Ese equipo ya tiene la solicitud {abierto.numero_ticket} en curso. "
            "No hace falta pedirla otra vez."
        )


def equipos_a_cargo_de(user):
    """Los equipos por los que responde esa persona, y solo esos.

    Es la unica consulta de la zona del solicitante, y a proposito no pasa
    por el inventario: parte de la asignacion abierta (la que no tiene
    fecha_fin) y de que su responsable sea el Empleado enlazado al usuario.
    Quien no tiene Empleado enlazado no tiene equipos a cargo y ve la zona
    vacia; eso no lo deja fuera, porque todavia puede reportar un aparato que
    no esta registrado.

    Se filtra por el usuario y no por su area, de modo que entrar aqui nunca
    muestre un equipo ajeno: esta zona es una puerta aparte, no una version
    recortada del inventario.

    Queda fuera lo dado de baja, y solo eso: la baja no cierra la asignacion,
    asi que el aparato retirado seguiria figurando a nombre de alguien, y
    pedirle mantenimiento abriria una orden -con su hoja firmada- por un
    equipo que el hospital ya no tiene. Fuera de servicio, en mantenimiento y
    repuesto pendiente si se muestran: el equipo averiado es justamente el que
    alguien necesita reportar, y esconderlo lo devuelve al telefono.
    """
    if user is None or not user.is_authenticated:
        return Dispositivo.objects.none()

    return (
        Dispositivo.objects.exclude(estado=EstadoDispositivo.DADO_DE_BAJA)
        .filter(
            asignaciones__fecha_fin__isnull=True,
            asignaciones__responsable__usuario=user,
        )
        .select_related("tipo", "marca", "modelo")
        .distinct()
    )


def crear_ticket(
    solicitante,
    dispositivo=None,
    equipo_descrito="",
    ficha_o_inventario="",
    sin_equipo=False,
    area_destino=None,
    asignado_a=None,
    problema="",
):
    """Saca el turno: numera el encargo y lo inserta, todo de una vez.

    Con equipo registrado el destino y la criticidad salen del equipo, no de
    quien pide: el area de su categoria y la criticidad que ya tiene fijada.
    Sin equipo registrado el area la elige quien pide -es lo unico que puede
    saber- y la criticidad nace nula, para que la ponga quien acepte.

    El numero se pide dentro de la misma transaccion que inserta: si el alta
    fallara despues de pedirlo, el correlativo quedaria consumido y la serie
    con un hueco, que los reportes del periodo leen como un ticket perdido.
    """
    area_destino, criticidad = _destino_y_criticidad(
        dispositivo, area_destino, asignado_a
    )

    return _dar_de_alta(
        creado_por=solicitante,
        motivo="Pedido por el sistema.",
        dispositivo=dispositivo,
        equipo_descrito=equipo_descrito,
        ficha_o_inventario=ficha_o_inventario,
        sin_equipo=sin_equipo,
        area_destino=area_destino,
        asignado_a=asignado_a,
        criticidad=criticidad,
        problema=problema,
        solicitante=solicitante,
        fecha_solicitud=timezone.localdate(),
    )


def _destino_y_criticidad(dispositivo, area_pedida, asignado_a, por_persona=False):
    """Area y criticidad con que nace un encargo, o un ValueError si no hay area.

    Es la unica regla de destino de las dos altas (digital y papel). Con
    equipo registrado salen del equipo: el area de su categoria y la criticidad
    que ya tiene. Sin equipo la criticidad nace nula, y el area es la que se
    pidio o, solo en el papel (`por_persona`), la de la persona elegida: el area
    se va con la persona, como al reasignar.

    Una categoria o una persona sin area se dice aqui con un mensaje claro: de
    dejarla vacia llegaria a la base como un `ValidationError` del modelo
    hablando de un campo que nadie ve, y un encargo sin area es uno que ninguna
    cola muestra. Los formularios muestran este mismo texto.
    """
    if dispositivo is not None:
        area = area_que_atiende(dispositivo)

        if area is None:
            raise ValueError(MENSAJE_CATEGORIA_SIN_AREA)

        return area, dispositivo.criticidad

    area = area_pedida

    if area is None and por_persona:
        area = unidad_de(asignado_a)

    if area is None and not por_persona:
        raise ValueError("Falta el área a la que va el encargo.")

    if area is None:
        raise ValueError(
            f"{_nombre_de(asignado_a)} no pertenece a ningún área de "
            "mantenimiento, así que el encargo no le llegaría a nadie."
        )

    return area, None


def _dar_de_alta(creado_por, motivo, **campos):
    """Numera, inserta y deja la linea de nacimiento: el alta de todo encargo.

    El numero se pide dentro de la misma transaccion que inserta: si el alta
    fallara despues de pedirlo, el correlativo quedaria consumido y la serie
    con un hueco, que los reportes del periodo leen como un ticket perdido. La
    linea de bitacora va en la misma transaccion y es igual para los dos
    origenes: una bitacora donde la mitad de los encargos no tiene su primera
    linea no deja reconstruir un trimestre.

    El anio es el de hoy, el dia en que se da de alta, no el que diga el papel:
    el del papel meteria un numero en una serie de un anio ya cerrado.
    """
    hoy = timezone.localdate()

    with transaction.atomic():
        ticket = TicketMantenimiento(
            creado_por=creado_por,
            anio=hoy.year,
            correlativo=siguiente_correlativo(
                hoy.year, campos["area_destino"].nombre_unidad
            ),
            **campos,
        )
        ticket.save()

        anotar_movimiento(
            ticket,
            TipoMovimientoTicket.ESTADO,
            "",
            ticket.get_estado_display(),
            creado_por,
            motivo=motivo,
        )

    return ticket


def turno_de(ticket):
    """Que tan lejos esta un ticket de que lo atiendan, y cual fue el ultimo turno tomado.

    Devuelve `{"delante": int, "atendiendo": TicketMantenimiento | None}`.

    A diferencia del turno de un banco, esta cola no es de llegada sino de
    criticidad: un ticket que entra despues pero detiene un servicio pasa
    adelante, y por eso el `delante` de quien ya esperaba puede SUBIR. Es lo
    previsto, no un error, y la pantalla de quien pide lo dice con todas sus
    letras.

    El orden es el de la cola de quien atiende: primero los que aun no tienen
    criticidad (necesitan triage antes de poder ordenarse; esconderlos al
    fondo los dejaria sin atender), luego de mayor a menor criticidad y,
    dentro de la misma, por numero (anio y correlativo). Se cuenta con una
    sola consulta y no recorriendo la tabla, porque la pantalla la carga cada
    solicitante cada vez que entra.

    Solo cuentan los PEDIDO del mismo area destino: lo aceptado ya esta en
    manos de alguien, y lo resuelto, rechazado o retirado ya no espera.
    """
    antes_por_numero = Q(anio__lt=ticket.anio) | Q(
        anio=ticket.anio, correlativo__lt=ticket.correlativo
    )

    if ticket.criticidad is None:
        # Entre los sin clasificar solo manda el numero.
        delante_de_mi = Q(criticidad__isnull=True) & antes_por_numero
    else:
        # `criticidad__gt` no acepta nulos en SQL: los sin clasificar se
        # nombran aparte, porque tienen que ir delante y no desaparecer.
        delante_de_mi = (
            Q(criticidad__isnull=True)
            | Q(criticidad__gt=ticket.criticidad)
            | (Q(criticidad=ticket.criticidad) & antes_por_numero)
        )

    delante = TicketMantenimiento.objects.filter(
        delante_de_mi,
        area_destino_id=ticket.area_destino_id,
        estado=EstadoTicket.PEDIDO,
    ).count()

    # El ultimo turno que alguien tomo en el area, no "el que se atiende": con
    # varios tecnicos trabajando en paralelo no hay un unico ticket en curso.
    # Sin fecha de aceptacion (aun no la llena nadie) no se afirma nada.
    atendiendo = (
        TicketMantenimiento.objects.filter(
            area_destino_id=ticket.area_destino_id,
            estado=EstadoTicket.ACEPTADO,
            fecha_aceptado__isnull=False,
        )
        .order_by("-fecha_aceptado", "-id")
        .first()
    )

    return {"delante": delante, "atendiendo": atendiendo}


def cola_de(user):
    """La cola de quien atiende, en tres bloques: suyos, del area, sin clasificar.

    Devuelve `{"mios": QuerySet, "del_area": QuerySet, "sin_clasificar": QuerySet}`.

    Los bloques no se solapan: un encargo aparece en uno y solo en uno. Los
    sin clasificar van aparte y arriba porque necesitan triage antes de poder
    ordenarse -no hay con que compararlos- y repartirlos entre los otros dos
    bloques los dejaria al fondo de ambos, que es como se quedan sin atender.
    Es el mismo criterio con que `turno_de` los cuenta delante.

    Lo asignado a la persona se muestra aunque sea de otra area: a quien le
    quitaron el perfil del area le seguiria tocando responder por lo que ya
    tiene encargado. Lo del area se acota a su grupo de areas, y quien ve
    todas las areas no recibe ese filtro.
    """
    if user is None or not user.is_authenticated:
        return {
            "mios": TicketMantenimiento.objects.none(),
            "del_area": TicketMantenimiento.objects.none(),
            "sin_clasificar": TicketMantenimiento.objects.none(),
        }

    # Nadie se salta el area, asi que el filtro va siempre. Entra ademas lo
    # que esta a su nombre: un encargo puede acabar dirigido a alguien de
    # otra area tras una reasignacion, y entonces la persona que lo tiene que
    # atender debe seguir viendolo.
    visibles = TicketMantenimiento.objects.filter(
        Q(asignado_a=user)
        | Q(area_destino__nombre_unidad__in=areas_de_encargos(user)),
        estado=EstadoTicket.PEDIDO,
    )

    visibles = (
        visibles.select_related(
            "dispositivo__tipo",
            "dispositivo__marca",
            "area_destino",
            "asignado_a",
            "solicitante",
        )
        # Primero lo mas critico y, dentro de la misma criticidad, por numero.
        # El anio va antes que el correlativo porque la serie reinicia cada
        # enero: el 00009 de diciembre pasado va antes que el 00001 de hoy.
        .order_by("-criticidad", "anio", "correlativo")
    )

    clasificados = visibles.filter(criticidad__isnull=False)

    return {
        "mios": clasificados.filter(asignado_a=user),
        "del_area": clasificados.exclude(asignado_a=user),
        "sin_clasificar": visibles.filter(criticidad__isnull=True),
    }


def _asignacion_abierta(dispositivo):
    """La asignacion viva del equipo, que es la que dice donde esta."""
    return (
        dispositivo.asignaciones.filter(fecha_fin__isnull=True)
        .select_related("ubicacion", "ubicacion_fisica")
        .first()
    )


def ordenes_enganchables(ticket):
    """Las ordenes abiertas que podrian ser la misma salida que este encargo.

    Misma salida es: mismo tipo de equipo, misma ubicacion de donde se pidio y
    dentro de la misma hora. La ubicacion se lee de la asignacion abierta del
    equipo -la sala donde se carga el aparato-, que es lo que hace de dos
    reparaciones un solo viaje; el equipo sin asignacion abierta no propone
    nada, porque adivinar de donde salio engancharia hojas de dos salidas
    distintas.

    Propone, no decide. El tecnico es quien sabe si de verdad fue una sola
    salida, y `aceptar_ticket` acepta cualquier orden abierta del mismo tipo
    aunque no este en esta lista: una hoja mal enganchada obliga a partir un
    papel que quiza ya esta firmado.
    """
    if ticket.dispositivo_id is None:
        return OrdenTrabajoMantenimiento.objects.none()

    abierta = _asignacion_abierta(ticket.dispositivo)

    if abierta is None or abierta.ubicacion_id is None:
        return OrdenTrabajoMantenimiento.objects.none()

    desde = ticket.fecha_creado - VENTANA_MISMA_SALIDA
    hasta = ticket.fecha_creado + VENTANA_MISMA_SALIDA

    return (
        OrdenTrabajoMantenimiento.objects.filter(
            estado=EstadoOrdenTrabajo.ABIERTA,
            tipo_id=ticket.dispositivo.tipo_id,
            area_id=ticket.area_destino_id,
            tickets__fecha_creado__gte=desde,
            tickets__fecha_creado__lte=hasta,
            tickets__dispositivo__asignaciones__fecha_fin__isnull=True,
            tickets__dispositivo__asignaciones__ubicacion_id=abierta.ubicacion_id,
        )
        .select_related("tipo", "operario", "area")
        .distinct()
        .order_by("-id")
    )


def _hoja_abierta_del_equipo(dispositivo, area_id):
    """La orden correctiva en curso que ya atiende ese aparato en esa area.

    Dos solicitudes por la misma averia son un solo trabajo: la segunda se
    suma a la hoja abierta en vez de levantar otra para el mismo equipo.
    """
    return (
        OrdenTrabajoMantenimiento.objects.select_for_update()
        .filter(
            pk__in=EquipoEnOrdenTrabajo.objects.filter(
                dispositivo=dispositivo
            ).values("orden_id"),
            estado=EstadoOrdenTrabajo.ABIERTA,
            clase=ClaseMantenimiento.CORRECTIVO,
            area_id=area_id,
        )
        .order_by("pk")
        .first()
    )


def aceptar_ticket(ticket, usuario, criticidad=None, orden=None):
    """Toma el encargo y lo convierte en trabajo: abre la orden o la engancha.

    Es el gozne de todo el modulo, y por eso va entero dentro de una
    transaccion: si algo falla a mitad, el encargo no puede quedar aceptado
    sin hoja ni la hoja abierta sin encargo.

    Se exige, con mensajes distintos porque se resuelven de forma distinta:
    que el encargo siga PEDIDO -releido con la fila bloqueada, no fiado de la
    copia que trajo quien llama-; que tenga criticidad, porque sin ella no hay
    como ordenar la cola y la pone quien acepta, que es quien puede juzgar
    cuanto urge; y que tenga equipo registrado, porque sin el no hay a que
    aparato referirse, y entonces la vista manda a darlo de alta y volver. El
    trabajo sin equipo (cableado, una puerta) es la excepcion: su orden nace
    sin tipo y sin filas.

    La orden queda en el area del ticket y a nombre de quien acepta. Si ese
    aparato ya tiene una hoja correctiva abierta en el area, se suma a ella
    aunque no se haya elegido: no se abren dos ordenes por la misma averia.

    La orden que se reciba -releida tambien con la fila bloqueada, por lo
    mismo que el encargo- se acepta mientras este abierta y sea del mismo
    tipo de equipo, este o no entre las propuestas: el tecnico es quien sabe
    si fue la misma salida. De otro tipo se rechaza siempre, porque la lista
    de actividades de la hoja es comun a todos sus equipos y mezclar tipos
    dejaria la orden diciendo que a un glucometro se le hizo lo de un
    autoclave. Cerrada o anulada tambien se rechaza: una hoja firmada y
    archivada no admite un aparato mas.
    """
    with transaction.atomic():
        # Se relee bloqueando la fila antes de mirar nada. Sin esto, dos POST
        # del mismo tecnico (doble clic, red lenta) pasan los dos la
        # comprobacion de estado -cada uno con su copia leida cuando todavia
        # estaba PEDIDO-, abren dos ordenes y meten el aparato en las dos; el
        # ticket acaba apuntando solo a la segunda y la primera hoja queda
        # abierta sin encargo que la explique. Las ordenes no se borran nunca,
        # asi que esa hoja se queda en el archivo para siempre. El `atomic`
        # solo protege del fallo a mitad; de la carrera protege el candado.
        ticket_actual = (
            TicketMantenimiento.objects.select_for_update()
            .select_related("dispositivo__tipo")
            .get(pk=ticket.pk)
        )

        if ticket_actual.estado != EstadoTicket.PEDIDO:
            raise ValueError(
                f"El encargo {ticket_actual.numero_ticket} ya no está pedido: "
                f"está {ticket_actual.get_estado_display().lower()}. "
                "Probablemente ya lo aceptaron."
            )

        if ticket_actual.criticidad is None and criticidad is None:
            raise ValueError(
                "Este encargo todavía no tiene criticidad: hay que ponerle la "
                "criticidad antes de aceptarlo."
            )

        if ticket_actual.dispositivo_id is None and not ticket_actual.sin_equipo:
            raise ValueError(
                "El equipo de este encargo no está registrado en el "
                "inventario: regístrelo antes de aceptar, porque la orden de "
                "trabajo nombra un equipo y no un texto."
            )

        dispositivo = ticket_actual.dispositivo

        if orden is not None and dispositivo is None:
            raise ValueError(
                "Un trabajo sin equipo lleva su propia orden: no se engancha "
                "a la de un equipo."
            )

        if orden is None and dispositivo is not None:
            # Se bloquea el aparato antes de buscar: dos tecnicos aceptando a
            # la vez dos solicitudes del mismo equipo no encontrarian hoja
            # ninguno de los dos, y abririan una cada uno.
            Dispositivo.objects.select_for_update().get(pk=dispositivo.pk)
            orden = _hoja_abierta_del_equipo(
                dispositivo, ticket_actual.area_destino_id
            )
        elif orden is not None:
            # La hoja tambien se relee bloqueada, y por el mismo motivo: la
            # copia que trae quien llama se leyo cuando la orden todavia
            # estaba abierta, y entre ese render y este POST alguien pudo
            # cerrarla. Sin el candado, el encargo queda ACEPTADO colgando de
            # una hoja CERRADA: no sale en la cola, que solo muestra PEDIDO, y
            # no se puede rechazar, reasignar ni retirar, que exigen PEDIDO.
            # Ese estado no lo arregla ninguna pantalla.
            #
            # El orden de los candados es siempre el mismo -primero el
            # encargo, despues la hoja-, y el cierre de la orden lo respeta:
            # dos funciones que los tomen al reves cambian el encargo perdido
            # por un interbloqueo.
            #
            # Sin `select_related("tipo")` a proposito: en PostgreSQL el join
            # entraria en el FOR UPDATE y el candado se llevaria tambien la
            # fila del tipo de equipo, que es una fila de catalogo compartida y
            # muy transitada. Aceptar un monitor dejaria bloqueada la fila
            # "monitor" durante toda la aceptacion, y dos tecnicos aceptando
            # dos monitores distintos se esperarian entre si -justo el caso
            # para el que existe engancharse a la hoja de la misma salida, o
            # sea el corriente-. El nombre del tipo solo se lee en el mensaje
            # de error, asi que se paga una consulta mas unicamente ahi.
            orden = OrdenTrabajoMantenimiento.objects.select_for_update().get(
                pk=orden.pk
            )

            if orden.tipo_id != dispositivo.tipo_id:
                raise ValueError(
                    f"Esa orden es de {orden.tipo_nombre} y este equipo es "
                    f"{dispositivo.tipo.nombre}: no se engancha a una orden "
                    "de otro tipo de equipo, porque una hoja no mezcla tipos."
                )

            if orden.area_id != ticket_actual.area_destino_id:
                raise ValueError(
                    "Esa orden la ejecuta otra área: cada área lleva sus "
                    "propias órdenes."
                )

            # La pantalla hoy solo ofrece abiertas, pero la regla tiene que
            # vivir aqui: cualquier otro llamador -un comando, el admin, la
            # reasignacion- sumaria un aparato a una hoja ya firmada.
            if orden.estado != EstadoOrdenTrabajo.ABIERTA:
                raise ValueError(
                    f"La orden {orden.numero_orden} no está abierta: está "
                    f"{orden.get_estado_display().lower()}, y una hoja "
                    "cerrada no admite un equipo más."
                )

        criticidad_anterior = ticket_actual.criticidad
        se_abrio = orden is None

        if se_abrio:
            orden = OrdenTrabajoMantenimiento(
                tipo=dispositivo.tipo if dispositivo else None,
                area=ticket_actual.area_destino,
                desde_ticket=True,
                # Correctivo: el encargo nace de una falla que alguien
                # reporto, no de una visita programada.
                clase=ClaseMantenimiento.CORRECTIVO,
                operario=usuario,
                # El origen, la fecha y el nombre de quien pidio se copian del
                # encargo: la orden exige el nombre cuando el origen es PAPEL,
                # y la fecha en que se pidio no es la fecha en que se digito.
                origen=ticket_actual.origen,
                fecha_solicitud=ticket_actual.fecha_solicitud,
                solicitado_por=_quien_pidio(ticket_actual),
                observaciones=ticket_actual.problema,
                creado_por=usuario,
            )
            orden.save()

        # El ambiente queda escrito en la fila: si manana trasladan el equipo,
        # la hoja firmada tiene que seguir diciendo donde se atendio.
        if dispositivo is not None:
            EquipoEnOrdenTrabajo.objects.get_or_create(
                orden=orden,
                dispositivo=dispositivo,
                defaults={"ambiente": _ambiente_de(dispositivo)},
            )

        if criticidad is not None:
            ticket_actual.criticidad = criticidad

        estado_anterior = ticket_actual.get_estado_display()
        ticket_actual.estado = EstadoTicket.ACEPTADO
        ticket_actual.orden = orden
        # Lo unico que permite decir cual fue el ultimo turno tomado del area:
        # el numero del ticket no lo dice, porque se acepta por criticidad.
        ticket_actual.fecha_aceptado = timezone.now()
        ticket_actual.save()

        # La bitacora distingue abrir una hoja de sumarse a una ya abierta:
        # es la linea con que el hospital reconstruye lo que paso, y las dos
        # cosas no se deshacen igual.
        if se_abrio:
            motivo = f"Se abrió la orden {orden.numero_orden}."
        else:
            motivo = f"Se enganchó a la orden {orden.numero_orden}."

        anotar_movimiento(
            ticket_actual,
            TipoMovimientoTicket.ESTADO,
            estado_anterior,
            ticket_actual.get_estado_display(),
            usuario,
            motivo=motivo,
        )

        if ticket_actual.criticidad != criticidad_anterior:
            anotar_movimiento(
                ticket_actual,
                TipoMovimientoTicket.CRITICIDAD,
                _etiqueta_de_criticidad(criticidad_anterior),
                _etiqueta_de_criticidad(ticket_actual.criticidad),
                usuario,
            )

    return orden


def _quien_pidio(ticket):
    """El nombre de quien pidio, tenga usuario o haya pedido en papel."""
    if ticket.solicitado_por:
        return ticket.solicitado_por

    persona = ticket.solicitante
    return (persona.get_full_name() or persona.username)[:150] if persona else ""


def _etiqueta_de_criticidad(valor):
    """Como se lee una criticidad en la bitacora; "Sin clasificar" si no hay.

    La bitacora guarda la etiqueta y no el numero, para que la linea siga
    diciendo lo mismo aunque despues se renombre una criticidad.
    """
    if valor is None:
        return "Sin clasificar"

    return CriticidadDispositivo(valor).label


def _ambiente_de(dispositivo):
    """Donde esta el equipo ahora mismo, para escribirlo en la fila de la hoja."""
    abierta = _asignacion_abierta(dispositivo)

    donde = getattr(abierta, "ubicacion_fisica", None) or getattr(
        abierta, "ubicacion", None
    )

    return str(donde)[:120] if donde else ""


def enlazar_equipo_al_ticket(ticket_id, dispositivo, usuario):
    """Cierra la vuelta del alta: engancha el equipo recien registrado al encargo.

    Devuelve el ticket ya enlazado, o None si no corresponde hacerlo. El id
    viaja en la sesion de quien fue a registrar, pero se vuelve a preguntar
    por el permiso aqui: quien registra no tiene por que ser el asignado, y
    una sesion no es una autorizacion. Tampoco se toca un encargo que ya no
    espera ni uno que ya tiene equipo, para no reescribir lo hecho.
    """
    ticket = (
        TicketMantenimiento.objects.select_related("area_destino")
        .filter(pk=ticket_id, estado=EstadoTicket.PEDIDO, dispositivo__isnull=True)
        .first()
    )

    if ticket is None or not puede_actuar_sobre_ticket(usuario, ticket):
        return None

    ticket.dispositivo = dispositivo
    # `area_destino` no se recalcula con la categoria del aparato recien dado
    # de alta, y es a proposito: el encargo ya entro en la cola de un area y
    # moverlo solo porque se registro el equipo lo sacaria de la vista de quien
    # lo estaba mirando, sin que nadie quede nombrado ni la bitacora diga por
    # que. Si el destino resulto ser otro, la via es la reasignacion, que pide
    # la persona y deja la linea de quien a quien.
    # El nombre escrito a mano deja de tener sentido -y el modelo no admite
    # los dos- en cuanto el aparato existe en el inventario.
    ticket.equipo_descrito = ""
    ticket.save()

    return ticket


def _pedido_y_bloqueado(pk):
    """Relee el encargo con la fila bloqueada y exige que siga PEDIDO.

    El mismo patron de `aceptar_ticket` y por el mismo motivo: la copia que
    trae quien llama pudo leerse cuando el encargo todavia esperaba, y dos
    peticiones simultaneas -doble clic, red lenta, el tecnico y su companero a
    la vez- pasarian las dos la comprobacion de estado. El candado hace que la
    segunda espere y encuentre el estado ya cambiado.
    """
    actual = (
        TicketMantenimiento.objects.select_for_update()
        .select_related("area_destino", "asignado_a")
        .get(pk=pk)
    )

    if actual.estado != EstadoTicket.PEDIDO:
        raise ValueError(
            f"El encargo {actual.numero_ticket} ya no está pedido: "
            f"está {actual.get_estado_display().lower()}."
        )

    return actual


def _nombre_de(usuario):
    """Como se escribe a una persona en la bitacora.

    Va el nombre y no el id porque la bitacora se lee: la linea tiene que
    seguir diciendo lo mismo dentro de cinco anios. Se agrega el usuario entre
    parentesis para distinguir a dos personas que se llaman igual.
    """
    completo = usuario.get_full_name()

    if completo:
        return f"{completo} ({usuario.username})"[:150]

    return usuario.username[:150]


def reasignar_ticket(ticket, nuevo_asignado, usuario, motivo=""):
    """Pasa el encargo a otra persona y se lleva el area destino con ella.

    Es la valvula del diseno, no un extra: en mantenimiento rotan por turno y
    el sistema no sabe quien esta de guardia, asi que el encargo no puede
    quedarse en manos de quien no esta. Si no existiera, la solicitud se
    perderia justo en el caso que el modulo existe para evitar.

    El area destino se mueve con la persona porque el destino sale de lo que
    el equipo ES -su categoria- y no de lo que se averio: la fuente de poder
    quemada de una computadora llega a soporte, y soporte tiene que poder
    pasarsela a mantenimiento. Si el area se quedara quieta, el encargo
    figuraria en la cola de un area que ya no lo esta atendiendo.

    Solo mientras siga PEDIDO: una vez aceptado el trabajo lo lleva la orden,
    que tiene su propio operario, y mover el encargo por detras dejaria la
    hoja diciendo una cosa y el encargo otra.

    A quien no tiene area de mantenimiento no se le pasa nada: nadie volveria
    a ver el encargo en su cola, que es exactamente perderlo.
    """
    area = unidad_de(nuevo_asignado)

    if area is None:
        raise ValueError(
            f"{_nombre_de(nuevo_asignado)} no pertenece a ningún área de "
            "mantenimiento, así que el encargo no le llegaría a nadie."
        )

    with transaction.atomic():
        actual = _pedido_y_bloqueado(ticket.pk)
        anterior = actual.asignado_a

        actual.asignado_a = nuevo_asignado
        actual.area_destino = area
        actual.save()

        anotar_movimiento(
            actual,
            TipoMovimientoTicket.ASIGNACION,
            _nombre_de(anterior),
            _nombre_de(nuevo_asignado),
            usuario,
            motivo=motivo,
        )

    return actual


def rechazar_ticket(ticket, usuario, motivo):
    """Descarta el encargo, y exige decir por que.

    El motivo no es un formalismo: quien pidio lo lee en su pantalla, y una
    solicitud que desaparece sin explicacion lo devuelve al telefono, que es
    lo que este modulo existe para quitar. Queda en el ticket y en la
    bitacora, porque el ticket guarda el ultimo estado y la bitacora, el
    relato.

    Solo desde PEDIDO. Aceptado ya hay una hoja de trabajo abierta, y lo que
    se deshace entonces es la orden -anularla devuelve sus encargos a la
    cola-, no el encargo por detras.
    """
    motivo = (motivo or "").strip()

    if not motivo:
        raise ValueError(
            "Diga por qué se rechaza el encargo: quien lo pidió lo va a leer."
        )

    with transaction.atomic():
        actual = _pedido_y_bloqueado(ticket.pk)
        estado_anterior = actual.get_estado_display()

        actual.estado = EstadoTicket.RECHAZADO
        actual.motivo_rechazo = motivo
        actual.save()

        anotar_movimiento(
            actual,
            TipoMovimientoTicket.ESTADO,
            estado_anterior,
            actual.get_estado_display(),
            usuario,
            motivo=motivo,
        )

    return actual


def retirar_ticket(ticket, solicitante):
    """Quien pidio retira su propia solicitud, mientras nadie la haya aceptado.

    El caso es real y frecuente: era un cable suelto, se arreglo solo, o el
    equipo ya se cambio. Sin esta salida el encargo ocupa un turno para
    siempre y alguien baja a revisar un aparato que no tiene nada.

    Es suya y de nadie mas: no se comprueba un permiso del modulo sino la
    identidad del solicitante, porque retirar no es una decision tecnica. El
    encargo en papel no tiene solicitante con usuario, asi que tampoco lo
    retira nadie desde aqui.

    Aceptado ya no se retira: hay una hoja abierta y un tecnico que fue. Si de
    verdad no hacia falta, lo que corresponde es anular la orden.
    """
    if (
        solicitante is None
        or not solicitante.is_authenticated
        or ticket.solicitante_id != solicitante.pk
    ):
        raise ValueError(
            "Esa solicitud no es suya: solo lo retira quien lo pidió."
        )

    with transaction.atomic():
        actual = _pedido_y_bloqueado(ticket.pk)
        estado_anterior = actual.get_estado_display()

        actual.estado = EstadoTicket.RETIRADO
        actual.save()

        anotar_movimiento(
            actual,
            TipoMovimientoTicket.ESTADO,
            estado_anterior,
            actual.get_estado_display(),
            solicitante,
            motivo="Lo retiró quien lo pidió.",
        )

    return actual


def sincronizar_con_la_orden(orden, usuario=None):
    """Pone los encargos de la hoja de acuerdo con ella; devuelve cuantos movio.

    Cerrada, sus encargos quedan RESUELTO: el trabajo se hizo y se firmo, y es
    la unica forma de que quien pidio vea que termino sin que nadie tenga que
    acordarse de cerrarle la solicitud aparte.

    Anulada, vuelven a PEDIDO: nunca se resolvieron, y dejarlos ACEPTADO los
    esconderia de todos -de la cola, porque solo muestra lo pedido, y de quien
    pidio, que los veria "aceptados" para siempre-. Vuelven enteros a la cola,
    sin la hoja anulada colgando y sin la fecha de aceptacion, que es lo que
    `turno_de` lee para decir cual fue el ultimo turno tomado del area.

    Solo mueve los ACEPTADO, asi que llamarla dos veces -la pantalla puede
    repetir el POST- no escribe una segunda linea en la bitacora. Con la orden
    todavia abierta no toca nada y devuelve 0.

    `usuario` es quien firma las lineas de la bitacora; sin el se recurre a
    quien cerro la hoja, a su operario o a quien la abrio, porque una linea de
    bitacora sin autor no se puede escribir. Ese respaldo es lo que permite
    llamarla desde donde no hay peticion. La llaman el cierre, la anulacion y
    el admin.
    """
    if orden.estado == EstadoOrdenTrabajo.CERRADA:
        nuevo_estado = EstadoTicket.RESUELTO
        motivo = f"Se cerró la orden {orden.numero_orden}."
    elif orden.estado == EstadoOrdenTrabajo.ANULADA:
        nuevo_estado = EstadoTicket.PEDIDO
        motivo = (
            f"Se anuló la orden {orden.numero_orden}: el encargo vuelve a la cola."
        )
        if orden.motivo_anulacion:
            motivo = f"{motivo} Motivo: {orden.motivo_anulacion}"
    else:
        return 0

    firma = usuario or orden.cerrada_por or orden.operario or orden.creado_por
    movidos = 0

    with transaction.atomic():
        pendientes = (
            TicketMantenimiento.objects.select_for_update()
            .filter(orden=orden, estado=EstadoTicket.ACEPTADO)
            .order_by("pk")
        )

        for ticket in pendientes:
            estado_anterior = ticket.get_estado_display()
            ticket.estado = nuevo_estado

            if nuevo_estado == EstadoTicket.PEDIDO:
                # Vuelve a la cola de verdad: sin hoja y sin la fecha que lo
                # haria figurar como el ultimo turno que alguien tomo.
                ticket.orden = None
                ticket.fecha_aceptado = None

            ticket.save()

            anotar_movimiento(
                ticket,
                TipoMovimientoTicket.ESTADO,
                estado_anterior,
                ticket.get_estado_display(),
                firma,
                motivo=motivo,
            )
            movidos += 1

    return movidos


def crear_ticket_de_papel(
    recibido_por,
    solicitado_por,
    fecha_solicitud,
    asignado_a,
    dispositivo=None,
    equipo_descrito="",
    ficha_o_inventario="",
    problema="",
):
    """Digita en la cola una solicitud que llego en papel o por telefono.

    Hay personal sin usuario en el sistema, y su pedido tiene que entrar en la
    misma cola y con la misma serie de numeros que los digitales: dos series
    serian dos cuentas paralelas del mismo trabajo y los reportes del periodo
    no dirian nada. Por eso numera con el mismo correlativo del anio.

    Diferencias con `crear_ticket`, todas porque quien pide no esta:

    - Quien elige a la persona que lo hara es quien digita (`asignado_a`).
    - No hay solicitante: guarda el nombre escrito en el papel y quien lo
      recibio queda como `creado_por`.
    - Guarda la fecha en que se pidio y no la de hoy: el papel puede haber
      esperado dias en un cajon.
    - El numero sale del anio en que se digita, no del que dice el papel:
      si saliera de la fecha del papel, el de diciembre digitado en enero
      metería un numero en una serie ya cerrada.

    Con equipo registrado el area sale de su categoria y la criticidad del
    equipo, igual que en el pedido digital. Sin equipo el area es la de la
    persona elegida -como cuando se reasigna: el area se va con la persona- y
    la criticidad nace nula para que la ponga quien acepte.

    Una categoria sin area responsable, o una persona sin area, se dice con
    un `ValueError` claro: dejar el area vacia llegaria a la base como un
    `ValidationError` del modelo hablando de un campo que el usuario no ve.

    El numero se pide dentro de la misma transaccion que inserta, y la linea
    de bitacora tambien: si algo falla, no queda un hueco en la serie ni un
    ticket sin su primera linea.
    """
    if not puede_atender_tickets(recibido_por):
        raise PermissionError("Solo quien atiende encargos puede digitar un papel.")

    area_destino, criticidad = _destino_y_criticidad(
        dispositivo, None, asignado_a, por_persona=True
    )

    return _dar_de_alta(
        creado_por=recibido_por,
        motivo=(
            f"Recibido en papel de {solicitado_por.strip()}, "
            f"fechado el {fecha_solicitud:%d/%m/%Y}."
        ),
        origen=OrigenOrdenTrabajo.PAPEL,
        dispositivo=dispositivo,
        equipo_descrito=equipo_descrito,
        ficha_o_inventario=ficha_o_inventario,
        area_destino=area_destino,
        asignado_a=asignado_a,
        criticidad=criticidad,
        problema=problema,
        solicitante=None,
        solicitado_por=solicitado_por,
        fecha_solicitud=fecha_solicitud,
    )

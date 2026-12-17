"""Reglas de los tickets de mantenimiento y soporte.

Por ahora el ruteo (a que area va un encargo segun el equipo), la numeracion,
los equipos que una persona tiene a cargo y el alta del ticket. Las
transiciones y el enganche a la orden de trabajo llegan en las tareas
siguientes de este mismo modulo.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from equipos.models import (
    CorrelativoTicket,
    Dispositivo,
    EstadoDispositivo,
    EstadoTicket,
    MovimientoTicket,
    TicketMantenimiento,
)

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


def siguiente_correlativo(anio):
    """Entrega el siguiente numero de ticket del anio, empezando en 1.

    Es el unico punto del modulo que bloquea en vez de numerar por `pk`: el
    correlativo reinicia cada enero, asi que no puede salir del id, y hay que
    leer el ultimo entregado y sumarle uno. Si dos peticiones leyeran a la vez
    recibirian el mismo turno; `select_for_update` sobre la fila del anio hace
    que la segunda espere a la primera. El bloqueo evita que el error llegue a
    un usuario; lo que hace imposible un duplicado es el constraint
    `equipo_ticket_correlativo_unico` de la tabla de tickets.

    El llamador debe pedir el numero dentro de la misma transaccion que
    inserta el ticket: esta funcion cierra su `atomic` al volver, de modo que
    si el alta falla despues el numero se quema (hueco en la serie) y, si se
    reutiliza un numero ya entregado, el constraint responde con un
    IntegrityError crudo y no con un ValidationError.
    """
    with transaction.atomic():
        CorrelativoTicket.objects.get_or_create(anio=anio)
        fila = CorrelativoTicket.objects.select_for_update().get(anio=anio)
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
    if dispositivo is not None:
        area_destino = area_que_atiende(dispositivo)
        criticidad = dispositivo.criticidad
    else:
        criticidad = None

    hoy = timezone.localdate()

    with transaction.atomic():
        ticket = TicketMantenimiento(
            dispositivo=dispositivo,
            equipo_descrito=equipo_descrito,
            ficha_o_inventario=ficha_o_inventario,
            area_destino=area_destino,
            asignado_a=asignado_a,
            criticidad=criticidad,
            problema=problema,
            solicitante=solicitante,
            creado_por=solicitante,
            fecha_solicitud=hoy,
            anio=hoy.year,
            correlativo=siguiente_correlativo(hoy.year),
        )
        ticket.save()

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

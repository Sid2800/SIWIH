"""Filtros para ocultar en pantalla lo que el usuario no puede ejecutar.

Delegan en equipos/permisos.py, las mismas funciones que usan las vistas. No
se reimplementa la regla aqui: cuando la logica vive en dos sitios, uno de
los dos se queda atras y aparece el boton que lleva a un 403.

Ocultar es solo presentacion. Quien protege de verdad es el decorador de la
vista, porque una URL escrita a mano no pasa por la plantilla.
"""

from django import template

from equipos.models import EstadoTicket, TicketMantenimiento
from equipos.permisos import (
    puede_administrar_catalogos_equipos,
    puede_atender_tickets,
    puede_dar_baja_equipos,
    puede_editar_equipos,
    puede_pedir_ayuda,
    puede_visualizar_equipos,
)

register = template.Library()


@register.filter
def puede_ver_equipos(user):
    return puede_visualizar_equipos(user)


@register.filter
def puede_editar_equipo(user):
    return puede_editar_equipos(user)


@register.filter
def puede_administrar_catalogo_equipos(user):
    return puede_administrar_catalogos_equipos(user)


@register.filter
def puede_dar_baja_equipo(user):
    return puede_dar_baja_equipos(user)


@register.filter
def puede_atender_encargos(user):
    return puede_atender_tickets(user)


@register.filter
def puede_pedir_ayuda_equipos(user):
    return puede_pedir_ayuda(user)


@register.filter
def encargos_pendientes(user):
    """Cuantas solicitudes esperan a esa persona, para el aviso del menu.

    Es el aviso que el modulo no tenia: hasta ahora, quien recibia un encargo
    a su nombre solo se enteraba si abria la cola por su cuenta. El numero va
    en el menu porque es lo unico que esa persona tiene siempre a la vista.

    Solo se cuenta lo que sigue pedido: un encargo aceptado ya esta en manos
    de alguien y seguir avisando de el convierte el numero en ruido.

    No se consulta la base para quien no atiende encargos, que es casi todo el
    personal: el menu se dibuja en cada pagina del sistema.
    """
    if not puede_atender_tickets(user):
        return 0

    return TicketMantenimiento.objects.filter(
        asignado_a=user,
        estado=EstadoTicket.PEDIDO,
    ).count()

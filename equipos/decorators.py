"""Decoradores que aplican los permisos del modulo a cada vista.

No deciden nada por su cuenta: preguntan a equipos/permisos.py. Su unico
trabajo es traducir un "no" a la respuesta que corresponde segun quien
pregunta, que no es la misma para una pantalla que para un endpoint.
"""

from functools import wraps

from django.core.exceptions import ImproperlyConfigured
from django.http import JsonResponse
from django.shortcuts import redirect

from .models import (
    ActividadEnOrdenTrabajo,
    Dispositivo,
    EquipoEnOrdenTrabajo,
    OrdenTrabajoMantenimiento,
    PlanMantenimiento,
    TicketMantenimiento,
    VisitaPreventiva,
)

from .permisos import (
    puede_administrar_catalogos_equipos,
    puede_gestionar_mantenimiento_equipos,
    puede_actuar_sobre_dispositivo,
    puede_actuar_sobre_orden,
    puede_actuar_sobre_plan,
    puede_actuar_sobre_ticket,
    puede_atender_tickets,
    puede_pedir_ayuda,
    puede_actuar_sobre_visita,
    puede_dar_baja_equipos,
    puede_editar_equipos,
    puede_reasignar_ticket,
    puede_usar_formularios_equipos,
    puede_ver_el_ticket,
    puede_visualizar_equipos,
)


def _exigir(comprueba, como_json=False):
    """Construye un decorador a partir de una funcion de permiso.

    como_json distingue el destinatario: una pantalla lleva a la persona a
    acceso_denegado, mientras que un endpoint tiene que responder 403. Un 200
    con lista vacia seria indistinguible de "no hay datos", y el JavaScript
    de la pagina lo tomaria por bueno.
    """

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if comprueba(request.user):
                return vista(request, *args, **kwargs)

            if como_json:
                return JsonResponse(
                    {"error": "No tiene permiso para esta acción."},
                    status=403,
                )

            return redirect("acceso_denegado")

        return envoltura

    return decorador


def _exigir_pertenencia(resolver, claves, comprueba, mensaje, como_json):
    """Base de los decoradores que preguntan por el objeto de la URL.

    Si la URL no trae ninguna de las `claves` se levanta un error en lugar de
    dejar pasar: una ruta nueva con otro nombre de parametro quedaria sin
    guardia sin que ninguna prueba lo notara. Lo que si se deja pasar es un
    objeto que no existe, para que la vista responda su 404 de siempre.
    """

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if not (kwargs.keys() & claves):
                raise ImproperlyConfigured(
                    f"{vista.__name__} no recibe ninguno de {sorted(claves)}: "
                    "el decorador de pertenencia no sabe que objeto proteger."
                )

            objeto = resolver(kwargs)

            if objeto is None or comprueba(request.user, objeto):
                return vista(request, *args, **kwargs)

            if como_json:
                return JsonResponse({"error": mensaje}, status=403)

            return redirect("acceso_denegado")

        return envoltura

    return decorador


def _visita_de_la_url(kwargs):
    return (
        VisitaPreventiva.objects.select_related("plan__dispositivo__area")
        .filter(pk=kwargs["visita_id"])
        .first()
    )


def _plan_de_la_url(kwargs):
    return (
        PlanMantenimiento.objects.select_related("dispositivo__area")
        .filter(pk=kwargs["plan_id"])
        .first()
    )


def _dispositivo_de_la_url(kwargs):
    return (
        Dispositivo.objects.select_related("area")
        .filter(pk=kwargs["dispositivo_id"])
        .first()
    )


def _orden_de_la_url(kwargs):
    """La orden a la que apunta la URL, venga por su id o por una de sus filas.

    Quitar un equipo o una actividad llega con el id de la fila, no el de la
    orden; si solo se mirara orden_id esas dos rutas quedarian sin guardia.
    """
    if "orden_id" in kwargs:
        return OrdenTrabajoMantenimiento.objects.filter(pk=kwargs["orden_id"]).first()

    if "fila_id" in kwargs:
        fila = (
            EquipoEnOrdenTrabajo.objects.select_related("orden")
            .filter(pk=kwargs["fila_id"])
            .first()
        )
        return fila.orden if fila else None

    linea = (
        ActividadEnOrdenTrabajo.objects.select_related("orden")
        .filter(pk=kwargs["linea_id"])
        .first()
    )
    return linea.orden if linea else None


def _ticket_de_la_url(kwargs):
    return (
        TicketMantenimiento.objects.select_related("area_destino")
        .filter(pk=kwargs["ticket_id"])
        .first()
    )


def _exigir_pertenencia_a_la_visita(como_json=False):
    return _exigir_pertenencia(
        _visita_de_la_url,
        {"visita_id"},
        puede_actuar_sobre_visita,
        "Esa visita es de otra área.",
        como_json,
    )


def _exigir_pertenencia_a_la_orden(como_json=False):
    return _exigir_pertenencia(
        _orden_de_la_url,
        {"orden_id", "fila_id", "linea_id"},
        puede_actuar_sobre_orden,
        "Esa orden es de otra área.",
        como_json,
    )


exige_ver_equipos = _exigir(puede_visualizar_equipos)
# Las entradas del calendario las pide JavaScript: un redirect a
# acceso_denegado llegaria como HTML y el calendario quedaria vacio sin decir por que.
exige_ver_equipos_json = _exigir(puede_visualizar_equipos, como_json=True)
exige_editar_equipos = _exigir(puede_editar_equipos)
exige_catalogo_equipos = _exigir(puede_administrar_catalogos_equipos)
exige_baja_equipos = _exigir(puede_dar_baja_equipos)
exige_mantenimiento_equipos = _exigir(puede_gestionar_mantenimiento_equipos)

# El calendario y la orden de trabajo se llenan sin recargar: mover una visita
# o agregar una linea de actividad son peticiones fetch, y un redirect a
# acceso_denegado llegaria como HTML que el JavaScript no sabe leer.
exige_mantenimiento_equipos_json = _exigir(
    puede_gestionar_mantenimiento_equipos, como_json=True
)

# Los buscadores de los formularios responden a fetch, no a una navegacion.
exige_formularios_equipos_json = _exigir(puede_usar_formularios_equipos, como_json=True)

# Renombrar en el sitio tambien responde a fetch: un redirect a
# acceso_denegado llegaria como un trozo de HTML que el JavaScript no sabria
# leer, y la fila se quedaria en blanco sin decir que falta el permiso.
exige_catalogo_equipos_json = _exigir(
    puede_administrar_catalogos_equipos, como_json=True
)

# Se aplican debajo del de mantenimiento: primero se pregunta si puede entrar
# y despues si la visita es suya.
exige_pertenencia_a_la_visita = _exigir_pertenencia_a_la_visita()
exige_pertenencia_a_la_visita_json = _exigir_pertenencia_a_la_visita(como_json=True)
exige_pertenencia_a_la_orden = _exigir_pertenencia_a_la_orden()
exige_pertenencia_a_la_orden_json = _exigir_pertenencia_a_la_orden(como_json=True)
exige_pertenencia_al_plan = _exigir_pertenencia(
    _plan_de_la_url,
    {"plan_id"},
    puede_actuar_sobre_plan,
    "Ese plan es de otra área.",
    como_json=False,
)
exige_pertenencia_al_dispositivo = _exigir_pertenencia(
    _dispositivo_de_la_url,
    {"dispositivo_id"},
    puede_actuar_sobre_dispositivo,
    "Ese equipo es de otra área.",
    como_json=False,
)

# La zona del solicitante y la cola de encargos. Pedir ayuda no pasa por el
# permiso del modulo: es lo que impide que una solicitud abra el inventario.
exige_pedir_ayuda = _exigir(puede_pedir_ayuda)
exige_pedir_ayuda_json = _exigir(puede_pedir_ayuda, como_json=True)
exige_atender_tickets = _exigir(puede_atender_tickets)
exige_atender_tickets_json = _exigir(puede_atender_tickets, como_json=True)
# Dos candados y no uno: actuar (aceptar) es del asignado, reasignar es del
# area entera porque el asignado puede no estar. Fundirlos haria que el mas
# holgado ganara en toda ruta que lo lleve.
exige_pertenencia_al_ticket = _exigir_pertenencia(
    _ticket_de_la_url,
    {"ticket_id"},
    puede_actuar_sobre_ticket,
    "Ese encargo es de otra persona.",
    como_json=False,
)
exige_pertenencia_al_ticket_json = _exigir_pertenencia(
    _ticket_de_la_url,
    {"ticket_id"},
    puede_actuar_sobre_ticket,
    "Ese encargo es de otra persona.",
    como_json=True,
)
# Abrir el detalle es el mas holgado de los tres a proposito: el companero
# del area tiene que poder entrar para reasignar, porque la persona elegida
# puede no estar de turno. No se hace ensanchando `puede_actuar_sobre_ticket`,
# que seguiria siendo el candado de aceptar: un decorador no puede querer
# decir dos cosas.
exige_poder_ver_el_ticket = _exigir_pertenencia(
    _ticket_de_la_url,
    {"ticket_id"},
    puede_ver_el_ticket,
    "Ese encargo es de otra área.",
    como_json=False,
)
exige_poder_reasignar_el_ticket = _exigir_pertenencia(
    _ticket_de_la_url,
    {"ticket_id"},
    puede_reasignar_ticket,
    "Ese encargo es de otra área.",
    como_json=False,
)
exige_poder_reasignar_el_ticket_json = _exigir_pertenencia(
    _ticket_de_la_url,
    {"ticket_id"},
    puede_reasignar_ticket,
    "Ese encargo es de otra área.",
    como_json=True,
)

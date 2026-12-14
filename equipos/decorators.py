"""Decoradores que aplican los permisos del modulo a cada vista.

No deciden nada por su cuenta: preguntan a equipos/permisos.py. Su unico
trabajo es traducir un "no" a la respuesta que corresponde segun quien
pregunta, que no es la misma para una pantalla que para un endpoint.
"""

from functools import wraps

from django.http import JsonResponse
from django.shortcuts import redirect

from .models import (
    ActividadEnOrdenTrabajo,
    EquipoEnOrdenTrabajo,
    OrdenTrabajoMantenimiento,
    VisitaPreventiva,
)

from .permisos import (
    puede_administrar_catalogos_equipos,
    puede_gestionar_mantenimiento_equipos,
    puede_actuar_sobre_orden,
    puede_actuar_sobre_visita,
    puede_dar_baja_equipos,
    puede_editar_equipos,
    puede_usar_formularios_equipos,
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


def _exigir_pertenencia_a_la_visita(como_json=False):
    """Como _exigir, pero la pregunta es sobre la visita de la URL.

    Tener permiso de mantenimiento no basta para actuar sobre cualquier
    visita: tiene que ser de su grupo de areas. Si la visita no existe se
    deja pasar para que la vista responda su 404 de siempre.
    """

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            visita = (
                VisitaPreventiva.objects.select_related(
                    "plan__dispositivo__area"
                )
                .filter(pk=kwargs.get("visita_id"))
                .first()
            )

            if visita is None or puede_actuar_sobre_visita(request.user, visita):
                return vista(request, *args, **kwargs)

            if como_json:
                return JsonResponse(
                    {"error": "Esa visita es de otra área."},
                    status=403,
                )

            return redirect("acceso_denegado")

        return envoltura

    return decorador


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

    if "linea_id" in kwargs:
        linea = (
            ActividadEnOrdenTrabajo.objects.select_related("orden")
            .filter(pk=kwargs["linea_id"])
            .first()
        )
        return linea.orden if linea else None

    return None


def _exigir_pertenencia_a_la_orden(como_json=False):
    """Como _exigir, pero la pregunta es sobre la orden de la URL.

    Si la orden no existe se deja pasar para que la vista responda su 404.
    """

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            orden = _orden_de_la_url(kwargs)

            if orden is None or puede_actuar_sobre_orden(request.user, orden):
                return vista(request, *args, **kwargs)

            if como_json:
                return JsonResponse(
                    {"error": "Esa orden es de otra área."},
                    status=403,
                )

            return redirect("acceso_denegado")

        return envoltura

    return decorador


exige_ver_equipos = _exigir(puede_visualizar_equipos)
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

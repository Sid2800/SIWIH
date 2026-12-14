"""Alerta del dia: lo que el usuario tiene que hacer hoy, sin ir a buscarlo.

Es un punto JSON que la pagina consulta una sola vez al abrirse. No hay
sondeo periodico: el trabajo del dia no cambia por lo que ocurra mientras la
persona tiene la pagina abierta, y un temporizador solo cargaria el servidor.
"""

from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone

from .decorators import exige_mantenimiento_equipos_json
from .permisos import areas_visibles
from .services.calendario_service import alertas_del_dia, arrastrar_pendientes
from .view_helpers import registrar_errores_vista


def _como_dato(visita):
    dispositivo = visita.plan.dispositivo
    return {
        "id": visita.pk,
        "equipo": f"{dispositivo.tipo.nombre} {dispositivo.codigo}",
        "fecha_original": (
            visita.fecha_original.isoformat() if visita.fecha_original else None
        ),
        "dias_arrastrada": visita.dias_arrastrada,
        "url": reverse("realizar_visita_equipos", args=[visita.pk]),
    }


@exige_mantenimiento_equipos_json
@registrar_errores_vista("Error al consultar las alertas de mantenimiento")
def alertas_mantenimiento(request):
    # Se arrastra aqui tambien: quien abre el modulo por esta consulta sin
    # haber pasado por el panel veria las vencidas con su fecha vieja, y no
    # aparecerian ni como de hoy ni como arrastradas. Es idempotente.
    hoy = timezone.localdate()
    arrastrar_pendientes(hoy=hoy)

    del_dia, arrastradas = alertas_del_dia(
        request.user, areas_visibles(request.user), hoy=hoy
    )

    return JsonResponse(
        {
            "hoy": [_como_dato(v) for v in del_dia],
            "arrastradas": [_como_dato(v) for v in arrastradas],
            "total": len(del_dia) + len(arrastradas),
        }
    )

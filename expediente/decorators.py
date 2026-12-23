"""Permiso de las rutas de Expediente que entregan datos de pacientes."""

from functools import wraps

from django.http import JsonResponse

from core.constants import permisos
from usuario.permisos import verificar_permisos_usuario


def exige_alguno(*reglas):
    """Deja pasar a quien cumpla al menos una regla (roles, unidades).

    Son varias porque una misma búsqueda la usan pantallas de módulos
    distintos, cada una con su propio permiso. Responde 403 en JSON: quien
    pregunta es el JavaScript de la pantalla.
    """

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if any(
                verificar_permisos_usuario(request.user, roles, unidades)
                for roles, unidades in reglas
            ):
                return vista(request, *args, **kwargs)
            return JsonResponse(
                {"error": "No tiene permiso para consultar estos datos."}, status=403
            )

        return envoltura

    return decorador


exige_ver_expedientes = exige_alguno(
    (permisos.EXPEDIENTE_VISUALIZACION_ROLES, permisos.EXPEDIENTE_VISUALIZACION_UNIDADES),
)
# El formulario de paciente pide el siguiente expediente disponible.
exige_editar_pacientes = exige_alguno(
    (permisos.PACIENTE_EDITOR_ROLES, permisos.PACIENTE_EDITOR_UNIDADES),
)
# El formulario de ingreso lo abre también quien solo lo consulta.
exige_formulario_ingreso = exige_alguno(
    (permisos.INGRESO_EDITOR_ROLES, permisos.INGRESO_EDITOR_UNIDADES),
    (permisos.INGRESO_VISUALIZACION_ROLES, permisos.INGRESO_VISUALIZACION_UNIDADES),
)
# Imagenología y Referencias buscan al paciente por su número de expediente.
exige_registro_por_expediente = exige_alguno(
    (permisos.IMAGENOLOGIA_VISUALIZACION_ROLES, permisos.IMAGENOLOGIA_VISUALIZACION_UNIDADES),
    (permisos.REFERENCIA_EDITOR_ROLES, permisos.REFERENCIA_EDITOR_UNIDADES),
    (permisos.REFERENCIA_VISUALIZACION_ROLES, permisos.REFERENCIA_VISUALIZACION_UNIDADES),
)

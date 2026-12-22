# Ayudantes usados por mas de un modulo de vistas: registro central de
# errores con su decorador, y las consultas de asignacion, baja e
# imagenes que necesitan varios temas a la vez.


import logging
from functools import wraps

from django.db.models import Q
from django.http import Http404

from core.services.server_image.media_service import MediaService
from .forms import TIPOS_IMAGEN_DISPOSITIVO
from .models import BajaDispositivo, OrdenTrabajoBajaDispositivo
from .services.area_service import areas_del_usuario
from .view_constants import ICONOS_TIPO_IMAGEN

logger = logging.getLogger("siwi")
LOG_EXTRA = {"app": "equipos"}


def _registrar_error_vista(mensaje, request, **contexto):
    # Los logs del modulo registran solo errores tecnicos. No guardan exitos ni
    # valores del formulario para evitar ruido y datos sensibles innecesarios.
    usuario = getattr(getattr(request, "user", None), "username", "") or "anonimo"
    detalles = {
        "usuario": usuario,
        "metodo": getattr(request, "method", ""),
        "ruta": getattr(request, "path", ""),
        **contexto,
    }
    contexto_log = " ".join(
        f"{clave}={valor}"
        for clave, valor in detalles.items()
        if valor not in (None, "")
    )
    logger.exception("%s | %s", mensaje, contexto_log, extra=LOG_EXTRA)


def registrar_errores_vista(mensaje):
    def decorador(vista):
        @wraps(vista)
        def wrapper(request, *args, **kwargs):
            try:
                return vista(request, *args, **kwargs)
            except Http404:
                raise
            except Exception:
                _registrar_error_vista(mensaje, request, **kwargs)
                raise

        return wrapper

    return decorador


def _obtener_asignacion_actual(dispositivo):
    # La asignacion activa es la que no tiene fecha_fin.
    return dispositivo.asignaciones.filter(
        fecha_fin__isnull=True
    ).select_related(
        "ubicacion__unidad_clinica__area_atencion__servicio",
        "ubicacion__unidad_no_clinica",
        "ubicacion_fisica",
        "responsable",
    ).first()
def _obtener_baja_dispositivo(dispositivo):
    # Evita repetir try/except cada vez que necesitamos saber si el equipo
    # ya tiene baja administrativa.
    try:
        return dispositivo.baja
    except BajaDispositivo.DoesNotExist:
        return None


def _obtener_orden_trabajo_baja(dispositivo):
    try:
        return dispositivo.orden_trabajo_baja
    except OrdenTrabajoBajaDispositivo.DoesNotExist:
        return None


def _obtener_contexto_imagenes_dispositivo(dispositivo_id):
    # Ordena la respuesta remota según las seis categorías acordadas. La base
    # principal conserva solo el id del equipo; no duplica rutas de archivos.
    imagenes, media_server_offline = (
        MediaService.obtener_imagenes_dispositivo(dispositivo_id)
    )
    imagenes_por_tipo = {
        imagen.get("tipo_imagen"): imagen
        for imagen in imagenes
        if imagen.get("tipo_imagen")
    }
    imagenes_slots = [
        {
            "tipo": tipo,
            "etiqueta": etiqueta,
            "icono": ICONOS_TIPO_IMAGEN[tipo],
            "imagen": imagenes_por_tipo.get(tipo),
        }
        for tipo, etiqueta in TIPOS_IMAGEN_DISPOSITIVO
    ]
    tipos_ocupados = {
        slot["tipo"] for slot in imagenes_slots if slot["imagen"]
    }

    return {
        "imagen_general": imagenes_por_tipo.get("GENERAL"),
        "imagenes_slots": imagenes_slots,
        "cantidad_imagenes": len(tipos_ocupados),
        "tipos_imagen_ocupados": tipos_ocupados,
        "tipos_imagen_disponibles": (
            not media_server_offline
            and len(tipos_ocupados) < len(TIPOS_IMAGEN_DISPOSITIVO)
        ),
        "media_server_offline": media_server_offline,
    }


# Cuantas filas se muestran por pagina. Diez es lo que cabe en una pantalla
# sin desplazarse; el resto son para quien busca a ojo en una lista larga y
# prefiere una pagina sola. Cien es el techo: mas filas que eso no se leen,
# se buscan, y para eso esta el buscador.
TAMANOS_DE_PAGINA = (10, 25, 50, 100)
TAMANO_DE_PAGINA_POR_DEFECTO = 10


def tamano_de_pagina(request):
    """Cuantas filas pidio el usuario, de la lista permitida.

    Se valida contra la lista y no con un min/max: asi un `?por_pagina=99999`
    escrito a mano no puede pedirle a la base el inventario entero.
    """
    pedido = (request.GET.get("por_pagina") or "").strip()
    if pedido.isdigit() and int(pedido) in TAMANOS_DE_PAGINA:
        return int(pedido)
    return TAMANO_DE_PAGINA_POR_DEFECTO


def contexto_de_pagina(request, parametro_pagina="pagina"):
    """Lo que el selector de filas por pagina necesita en la plantilla.

    Incluye los filtros vigentes para que el selector los reenvie: es un
    formulario GET propio, y sin ellos cambiar el tamano de la pagina
    borraria la busqueda que el usuario acababa de escribir.
    """
    # "parcial" y "form" los pone el catalogo para pedir solo un trozo de la
    # pagina por AJAX; reenviarlos devolveria un pedazo suelto de HTML.
    descartados = {
        "por_pagina", parametro_pagina, "page", "pagina", "parcial", "form",
    }
    parametros = [
        (clave, valor)
        for clave in request.GET
        if clave not in descartados
        for valor in request.GET.getlist(clave)
    ]
    return {
        "por_pagina": tamano_de_pagina(request),
        "tamanos_de_pagina": TAMANOS_DE_PAGINA,
        "parametros_de_pagina": parametros,
    }


def acotar_al_area(dispositivos, user):
    """Deja solo los equipos del area del usuario, y los que no tienen area.

    El equipo sin area lo ve todo el mundo a proposito. No es de nadie, y si
    solo lo viera su area -que no tiene- no lo veria nadie: se quedaria
    invisible para siempre y sin forma de clasificarlo. Verlo es justo lo que
    permite arreglarlo.
    """
    areas = areas_del_usuario(user)
    return dispositivos.filter(
        Q(area__nombre_unidad__in=areas) | Q(area__isnull=True)
    )

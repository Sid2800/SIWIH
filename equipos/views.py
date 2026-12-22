# Fachada del modulo de vistas. Las vistas viven repartidas por tema; aqui
# solo se reexportan para que equipos/urls.py y cualquier import externo sigan
# encontrandolas en equipos.views sin cambiar una linea.
#
# Donde tocar cada cosa:
#   view_constants.py      mapas CSS, etiquetas e iconos compartidos
#   view_helpers.py        errores, y consultas que necesitan varios temas
#   views_inventario.py    alta, listado, busqueda, detalle, edicion, fotos
#   views_bajas.py         tramite de baja y ficha firmada
#   views_documentos.py    ficha de activo fijo y pantalla del QR
#   views_autocomplete.py  puntos JSON de los Select2
#   views_catalogos.py     tipos, marcas, modelos y procedencias
#   views_garantias.py     panel de garantias y pausas por reparacion
#   views_mantenimiento.py calendario, planes y ordenes de trabajo
#   views_tickets.py       los dos lados del mostrador de los encargos: la
#                          zona del solicitante (con el retiro de su propia
#                          solicitud) y la cola de quien atiende, con aceptar,
#                          reasignar y rechazar, y la digitacion de las que
#                          llegan en papel o por telefono, y el reporte de
#                          encargos por periodo

# MediaService no es una vista, pero se reexporta a proposito: hay codigo que
# lo sustituye por un doble apuntando a equipos.views.MediaService, y quitarlo
# de aqui romperia esa via sin que nada mas lo delatara.
from core.services.server_image.media_service import MediaService

from .views_autocomplete import (
    buscar_empleados,
    buscar_marcas,
    buscar_modelos,
    buscar_procedencias,
    buscar_tipos,
    datos_empleado,
    datos_tipo,
)
from .views_bajas import (
    ficha_baja_dispositivo_pdf,
    tramite_baja_dispositivo,
)
from .views_catalogos import (
    agregar_categoria_catalogo,
    agregar_marca_catalogo,
    agregar_modelo_catalogo,
    agregar_procedencia_catalogo,
    agregar_tecnologia_catalogo,
    renombrar_marca_catalogo,
    renombrar_modelo_catalogo,
    agregar_tipo_catalogo,
    cambiar_estado_marca,
    cambiar_estado_modelo,
    cambiar_estado_procedencia,
    cambiar_estado_tipo,
    catalogo_marcas_modelos,
    catalogo_procedencias,
    editar_procedencia_catalogo,
    editar_tipo_catalogo,
    quitar_marca_tipo,
)
from .views_documentos import (
    ficha_activo_fijo_pdf,
    orden_pdf,
    qr_dispositivo,
)
from .views_garantias import (
    gestionar_garantia,
    panel_garantias,
    registrar_garantia,
    registrar_retorno_garantia,
    registrar_salida_garantia,
    terminar_garantia,
)
from .views_mantenimiento import (
    agregar_actividad_orden,
    agregar_equipo_orden,
    calendario_entries,
    calendario_mantenimiento,
    cambiar_estado_plan,
    anular_orden,
    cerrar_orden,
    crear_orden,
    imprimir_orden,
    listado_ordenes,
    mover_visita_calendario,
    omitir_visita_calendario,
    orden_trabajo,
    panel_mantenimiento,
    programar_mantenimiento,
    quitar_actividad_orden,
    quitar_equipo_orden,
    realizar_visita,
    sugerir_actividades,
)
from .views_tickets import (
    aceptar_ticket_vista,
    cola_tickets,
    detalle_ticket,
    mis_equipos,
    mis_tickets,
    pedir_ayuda,
    reasignar_ticket_vista,
    rechazar_ticket_vista,
    reporte_tickets,
    retirar_ticket_vista,
    ticket_papel,
)
from .views_inventario import (
    agregar_imagen_dispositivo,
    buscar_dispositivo,
    detalle_dispositivo,
    editar_dispositivo,
    inicio,
    listado_dispositivos,
    registrar_dispositivo,
)

__all__ = [
    "MediaService",
    # inventario
    "inicio",
    "registrar_dispositivo",
    "listado_dispositivos",
    "buscar_dispositivo",
    "detalle_dispositivo",
    "editar_dispositivo",
    "agregar_imagen_dispositivo",
    # bajas
    "tramite_baja_dispositivo",
    "ficha_baja_dispositivo_pdf",
    # documentos
    "ficha_activo_fijo_pdf",
    "orden_pdf",
    "qr_dispositivo",
    # autocompletado
    "buscar_tipos",
    "buscar_procedencias",
    "buscar_marcas",
    "buscar_modelos",
    "buscar_empleados",
    "datos_empleado",
    "datos_tipo",
    # catalogos
    "catalogo_marcas_modelos",
    "agregar_categoria_catalogo",
    "agregar_tecnologia_catalogo",
    "agregar_marca_catalogo",
    "renombrar_marca_catalogo",
    "renombrar_modelo_catalogo",
    "agregar_modelo_catalogo",
    "cambiar_estado_marca",
    "agregar_tipo_catalogo",
    "editar_tipo_catalogo",
    "cambiar_estado_tipo",
    "cambiar_estado_modelo",
    "catalogo_procedencias",
    "agregar_procedencia_catalogo",
    "editar_procedencia_catalogo",
    "cambiar_estado_procedencia",
    "quitar_marca_tipo",
    # mantenimiento
    "panel_mantenimiento",
    "calendario_entries",
    "calendario_mantenimiento",
    "programar_mantenimiento",
    "cambiar_estado_plan",
    "realizar_visita",
    "mover_visita_calendario",
    "omitir_visita_calendario",
    "listado_ordenes",
    "crear_orden",
    "orden_trabajo",
    "agregar_equipo_orden",
    "quitar_equipo_orden",
    "agregar_actividad_orden",
    "quitar_actividad_orden",
    "anular_orden",
    "cerrar_orden",
    "imprimir_orden",
    "sugerir_actividades",
    # garantias
    "panel_garantias",
    "gestionar_garantia",
    "registrar_garantia",
    "terminar_garantia",
    "registrar_salida_garantia",
    "registrar_retorno_garantia",
    # tickets
    "aceptar_ticket_vista",
    "cola_tickets",
    "detalle_ticket",
    "mis_equipos",
    "mis_tickets",
    "pedir_ayuda",
    "reasignar_ticket_vista",
    "rechazar_ticket_vista",
    "reporte_tickets",
    "retirar_ticket_vista",
    "ticket_papel",
]

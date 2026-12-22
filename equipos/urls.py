from django.urls import path
from . import views
from . import views_alertas

# Este archivo conecta rutas internas del modulo con funciones de views.py.
# SIWI/urls.py incluye este archivo bajo el prefijo principal /equipos/.
urlpatterns = [
    path('', views.inicio, name='inicio_equipos'),
    path(
        'registrar-dispositivo/',
        views.registrar_dispositivo,
        name='registrar_dispositivo_equipos'
    ),
    path(
        'listado-dispositivos/',
        views.listado_dispositivos,
        name='listado_dispositivos_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/',
        views.detalle_dispositivo,
        name='detalle_dispositivo_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/editar/',
        views.editar_dispositivo,
        name='editar_dispositivo_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/imagenes/agregar/',
        views.agregar_imagen_dispositivo,
        name='agregar_imagen_dispositivo_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/tramite-baja/',
        views.tramite_baja_dispositivo,
        name='tramite_baja_dispositivo_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/tramite-baja/ficha/',
        views.ficha_baja_dispositivo_pdf,
        name='ficha_baja_dispositivo_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/ficha-activo-fijo/',
        views.ficha_activo_fijo_pdf,
        name='ficha_activo_fijo_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/qr/',
        views.qr_dispositivo,
        name='qr_dispositivo_equipos'
    ),
    path(
        'buscar-dispositivo/',
        views.buscar_dispositivo,
        name='buscar_dispositivo_equipos'
    ),
    path(
        'buscar-empleados/',
        views.buscar_empleados,
        name='buscar_empleados_equipos'
    ),

    # Garantias. El panel solo consulta, asi que lo abre cualquiera que pueda
    # ver el inventario; registrar salidas y retornos exige poder editar.
    path(
        'garantias/',
        views.panel_garantias,
        name='panel_garantias_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/garantia/',
        views.gestionar_garantia,
        name='gestionar_garantia_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/garantia/registrar/',
        views.registrar_garantia,
        name='registrar_garantia_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/garantia/terminar/',
        views.terminar_garantia,
        name='terminar_garantia_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/garantia/salida/',
        views.registrar_salida_garantia,
        name='registrar_salida_garantia_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/garantia/retorno/',
        views.registrar_retorno_garantia,
        name='registrar_retorno_garantia_equipos'
    ),

    # Catalogo operativo de marcas y modelos. El formulario de equipos solo
    # permite elegir entre los registros existentes.
    path(
        'catalogo/marcas/',
        views.catalogo_marcas_modelos,
        name='catalogo_marcas_equipos'
    ),
    # La marca y el modelo viven dentro de un tipo: la ruta lo lleva para que
    # no se pueda colar una marca en otro tipo manipulando el POST.
    path(
        'catalogo/tipos/<int:tipo_id>/marcas/agregar/',
        views.agregar_marca_catalogo,
        name='agregar_marca_equipos'
    ),
    path(
        'catalogo/tipos/<int:tipo_id>/marcas/<int:marca_id>/quitar/',
        views.quitar_marca_tipo,
        name='quitar_marca_tipo_equipos'
    ),
    path(
        'catalogo/marcas/<int:marca_id>/estado/',
        views.cambiar_estado_marca,
        name='cambiar_estado_marca_equipos'
    ),
    path(
        'catalogo/tipos/<int:tipo_id>/marcas/<int:marca_id>/modelos/agregar/',
        views.agregar_modelo_catalogo,
        name='agregar_modelo_equipos'
    ),
    # Renombrar en el sitio: responden a fetch y devuelven JSON, para que la
    # fila se actualice sin recargar la pantalla entera.
    path(
        'catalogo/marcas/<int:marca_id>/renombrar/',
        views.renombrar_marca_catalogo,
        name='renombrar_marca_equipos'
    ),
    path(
        'catalogo/modelos/<int:modelo_id>/renombrar/',
        views.renombrar_modelo_catalogo,
        name='renombrar_modelo_equipos'
    ),

    path(
        'catalogo/modelos/<int:modelo_id>/estado/',
        views.cambiar_estado_modelo,
        name='cambiar_estado_modelo_equipos'
    ),

    # Tipos de equipo: comparten la pantalla de catalogo porque son la misma
    # tarea de mantenimiento. A diferencia de marcas y modelos, se pueden
    # renombrar para corregir erratas sin duplicar el catalogo.
    path(
        'catalogo/tipos/agregar/',
        views.agregar_tipo_catalogo,
        name='agregar_tipo_equipos'
    ),
    path(
        'catalogo/tipos/<int:tipo_id>/editar/',
        views.editar_tipo_catalogo,
        name='editar_tipo_equipos'
    ),
    path(
        'catalogo/tipos/<int:tipo_id>/estado/',
        views.cambiar_estado_tipo,
        name='cambiar_estado_tipo_equipos'
    ),

    # Categorias y tecnologias se dan de alta desde el modal del formulario
    # del tipo, sin salir de la pantalla.
    path(
        'catalogo/categorias/agregar/',
        views.agregar_categoria_catalogo,
        name='agregar_categoria_equipos'
    ),
    path(
        'catalogo/tecnologias/agregar/',
        views.agregar_tecnologia_catalogo,
        name='agregar_tecnologia_equipos'
    ),

    # La procedencia tiene catálogo propio porque incluye datos de contacto,
    # no solo un nombre como los catálogos técnicos del equipo.
    path(
        'catalogo/procedencias/',
        views.catalogo_procedencias,
        name='catalogo_procedencias_equipos'
    ),
    path(
        'catalogo/procedencias/agregar/',
        views.agregar_procedencia_catalogo,
        name='agregar_procedencia_equipos'
    ),
    path(
        'catalogo/procedencias/<int:procedencia_id>/editar/',
        views.editar_procedencia_catalogo,
        name='editar_procedencia_equipos'
    ),
    path(
        'catalogo/procedencias/<int:procedencia_id>/estado/',
        views.cambiar_estado_procedencia,
        name='cambiar_estado_procedencia_equipos'
    ),

    # Autocompletado de los Select2 del formulario de equipos.
    path(
        'buscar-tipos/',
        views.buscar_tipos,
        name='buscar_tipos_equipos'
    ),
    path(
        'buscar-marcas/',
        views.buscar_marcas,
        name='buscar_marcas_equipos'
    ),
    path(
        'buscar-procedencias/',
        views.buscar_procedencias,
        name='buscar_procedencias_equipos'
    ),
    path(
        'buscar-modelos/',
        views.buscar_modelos,
        name='buscar_modelos_equipos'
    ),

    # La categoria del tipo y la ficha del empleado se consultan al vuelo: el
    # formulario las muestra para confirmar, no se las pide al usuario.
    path(
        'datos-tipo/',
        views.datos_tipo,
        name='datos_tipo_equipos'
    ),
    path(
        'datos-empleado/',
        views.datos_empleado,
        name='datos_empleado_equipos'
    ),

    # -----------------------------------------------------------------------
    # MANTENIMIENTO
    #
    # Las pantallas van primero y los puntos JSON despues. Lo que termina en
    # mover/, actividades/ o sugerencias/ responde a fetch desde la propia
    # pagina: la hoja de trabajo se llena de pie junto al aparato y una
    # recarga por linea perderia lo escrito arriba.
    # -----------------------------------------------------------------------
    path(
        'alertas/mantenimiento/',
        views_alertas.alertas_mantenimiento,
        name='alertas_mantenimiento_equipos'
    ),
    path(
        'mantenimiento/',
        views.panel_mantenimiento,
        name='panel_mantenimiento_equipos'
    ),
    path(
        'mantenimiento/calendario/',
        views.calendario_mantenimiento,
        name='calendario_mantenimiento_equipos'
    ),
    path(
        'mantenimiento/calendario/entries/',
        views.calendario_entries,
        name='calendario_entries_equipos'
    ),
    path(
        'dispositivos/<int:dispositivo_id>/programar-mantenimiento/',
        views.programar_mantenimiento,
        name='programar_mantenimiento_equipos'
    ),
    path(
        'mantenimiento/planes/<int:plan_id>/estado/',
        views.cambiar_estado_plan,
        name='cambiar_estado_plan_equipos'
    ),
    path(
        'mantenimiento/visitas/<int:visita_id>/realizar/',
        views.realizar_visita,
        name='realizar_visita_equipos'
    ),
    path(
        'mantenimiento/visitas/<int:visita_id>/mover/',
        views.mover_visita_calendario,
        name='mover_visita_equipos'
    ),
    path(
        'mantenimiento/visitas/<int:visita_id>/omitir/',
        views.omitir_visita_calendario,
        name='omitir_visita_equipos'
    ),
    path(
        'mantenimiento/ordenes/',
        views.listado_ordenes,
        name='listado_ordenes_equipos'
    ),
    path(
        'mantenimiento/ordenes/nueva/',
        views.crear_orden,
        name='crear_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/<int:orden_id>/',
        views.orden_trabajo,
        name='orden_trabajo_equipos'
    ),
    path(
        'mantenimiento/ordenes/<int:orden_id>/equipos/agregar/',
        views.agregar_equipo_orden,
        name='agregar_equipo_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/equipos/<int:fila_id>/quitar/',
        views.quitar_equipo_orden,
        name='quitar_equipo_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/<int:orden_id>/actividades/agregar/',
        views.agregar_actividad_orden,
        name='agregar_actividad_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/actividades/<int:linea_id>/quitar/',
        views.quitar_actividad_orden,
        name='quitar_actividad_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/<int:orden_id>/cerrar/',
        views.cerrar_orden,
        name='cerrar_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/<int:orden_id>/anular/',
        views.anular_orden,
        name='anular_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/<int:orden_id>/imprimir/',
        views.imprimir_orden,
        name='imprimir_orden_equipos'
    ),
    path(
        'mantenimiento/ordenes/<int:orden_id>/pdf/',
        views.orden_pdf,
        name='orden_pdf_equipos'
    ),
    path(
        'mantenimiento/sugerir-actividades/',
        views.sugerir_actividades,
        name='sugerir_actividades_equipos'
    ),
    # Zona del solicitante: fuera del permiso del inventario a proposito.
    path(
        'mis-equipos/',
        views.mis_equipos,
        name='mis_equipos_equipos'
    ),
    path(
        'mis-tickets/',
        views.mis_tickets,
        name='mis_tickets_equipos'
    ),
    # Retirar es del solicitante: cuelga de su zona y no de la cola.
    path(
        'mis-tickets/<int:ticket_id>/retirar/',
        views.retirar_ticket_vista,
        name='retirar_ticket_equipos'
    ),
    path(
        'pedir-ayuda/',
        views.pedir_ayuda,
        name='pedir_ayuda_equipos'
    ),
    # La cola de encargos: del otro lado del mostrador, con el permiso de
    # mantenimiento encima del candado de pertenencia.
    path(
        'tickets/',
        views.cola_tickets,
        name='cola_tickets_equipos'
    ),
    # Cuantos encargos por dia, semana, mes, trimestre, semestre y anio.
    path(
        'tickets/reporte/',
        views.reporte_tickets,
        name='reporte_tickets_equipos'
    ),
    # Papel y telefono: lo digita quien recibe, no quien pide.
    path(
        'tickets/papel/',
        views.ticket_papel,
        name='ticket_papel_equipos'
    ),
    path(
        'tickets/<int:ticket_id>/',
        views.detalle_ticket,
        name='detalle_ticket_equipos'
    ),
    path(
        'tickets/<int:ticket_id>/aceptar/',
        views.aceptar_ticket_vista,
        name='aceptar_ticket_equipos'
    ),
    path(
        'tickets/<int:ticket_id>/reasignar/',
        views.reasignar_ticket_vista,
        name='reasignar_ticket_equipos'
    ),
    path(
        'tickets/<int:ticket_id>/rechazar/',
        views.rechazar_ticket_vista,
        name='rechazar_ticket_equipos'
    ),
]

# Alta, consulta, edicion y fotografias de los equipos: el nucleo del
# inventario. Incluye el listado, la busqueda y el detalle.


from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from servicio.models import Unidad
from core.services.server_image.media_service import MediaService
from .forms import DispositivoCreateForm, ImagenDispositivoForm
from .models import (
    AsignacionDispositivo,
    CategoriaEquipo,
    Dispositivo,
    EstadoDispositivo,
    MarcaDispositivo,
    ModeloDispositivo,
    PlanMantenimiento,
    TipoDispositivo,
)
from .decorators import exige_editar_equipos, exige_ver_equipos
from .permisos import (
    puede_actuar_sobre_dispositivo,
    puede_gestionar_mantenimiento_equipos,
    puede_visualizar_equipos,
)
from .services.area_service import (
    AREAS_DE_MANTENIMIENTO,
    areas_del_usuario,
    unidad_de,
)
from .services.calendario_service import crear_plan
from .services.garantia_service import calcular_estado_garantia
from .services.ticket_service import enlazar_equipo_al_ticket
from .views_tickets import TICKET_PENDIENTE
from .view_helpers import (
    contexto_de_pagina,
    tamano_de_pagina,
    _obtener_asignacion_actual,
    _obtener_baja_dispositivo,
    _obtener_contexto_imagenes_dispositivo,
    _obtener_orden_trabajo_baja,
    registrar_errores_vista,
)
from .view_constants import (
    CSS_CRITICIDAD_DISPOSITIVO,
    CSS_ESTADO_DISPOSITIVO,
    CSS_ESTADO_GARANTIA,
    ETIQUETAS_ESTADO_DISPOSITIVO,
)


def _precarga_del_encargo(request):
    """Lo que el solicitante escribio del equipo, para no teclearlo otra vez.

    El nombre escrito a mano no es un campo del inventario -el equipo se
    arma de catalogos-, asi que va a observaciones, que es donde se puede
    leer. El numero pegado al aparato si tiene donde ir: como ficha cuando
    viene en el formato de ficha (solo digitos, con o sin F/) y como
    inventario de bienes nacionales en cualquier otro caso, que es lo unico
    que se puede afirmar sin inventar.
    """
    descrito = (request.GET.get("equipo_descrito") or "").strip()
    numero = (request.GET.get("ficha_o_inventario") or "").strip()

    if not descrito and not numero:
        return None

    inicial = {}

    if descrito:
        inicial["observaciones"] = f"Reportado por el solicitante como: {descrito}."

    if numero:
        solo_numero = numero[2:].strip() if numero.upper().startswith("F/") else numero

        if solo_numero.isdigit():
            inicial["inventario_numero_ficha"] = f"F/{solo_numero}"
        else:
            inicial["inventario_bienes_nacionales"] = numero

    return inicial


def _cerrar_la_vuelta_del_encargo(request, dispositivo):
    """Engancha el equipo recien registrado al encargo que esperaba, si lo hay.

    El id viaja en la sesion y se saca siempre, haya enlace o no: un encargo
    olvidado ahi reapareceria en el proximo alta y enlazaria el equipo
    equivocado. Quien decide si corresponde enlazarlo es el servicio, que
    vuelve a preguntar por el permiso.
    """
    ticket_id = request.session.pop(TICKET_PENDIENTE, None)

    if not ticket_id:
        return None

    return enlazar_equipo_al_ticket(ticket_id, dispositivo, request.user)


CAMPOS_UNICOS_DISPOSITIVO = {
    "numero_serie": "Ya existe un equipo con este número de serie.",
    "inventario_bienes_nacionales": (
        "Ya existe un equipo con este inventario de bienes nacionales."
    ),
    "inventario_numero_ficha": (
        "Ya existe un equipo con este número de ficha."
    ),
}


def _asignar_error_de_duplicado(form, error):
    """Convierte un choque al guardar en un error legible del formulario.

    Llegan por dos caminos. El modelo revalida en save(), asi que un duplicado
    aparece como ValidationError con sus campos ya identificados. Si el choque
    ocurre entre esa comprobacion y la insercion, lo detecta la base y llega
    como IntegrityError, del que solo se puede leer el nombre de la columna en
    el mensaje del motor.

    En ambos casos se responde con el formulario y su error. Cuando no se
    reconoce el campo se deja un aviso general en lugar de callar: es preferible
    decir que no se guardo a insinuar que si.
    """
    if isinstance(error, ValidationError):
        for campo, mensajes in getattr(error, "message_dict", {}).items():
            for mensaje in mensajes:
                form.add_error(
                    campo if campo in form.fields else None, mensaje
                )
        if form.errors:
            return
    else:
        detalle = str(error)
        for campo, mensaje in CAMPOS_UNICOS_DISPOSITIVO.items():
            if campo in detalle:
                form.add_error(campo, mensaje)
                return

    form.add_error(
        None,
        "No se pudo guardar el equipo porque otro registro usa los mismos "
        "datos. Revise el número de serie y los inventarios.",
    )


@exige_ver_equipos
def inicio(request):
    # Pantalla de entrada del modulo. Solo renderiza el menu interno de Equipos.
    return render(
        request,
        'equipos/equipos_inicio.html'
    )


@exige_editar_equipos
@registrar_errores_vista("Error al registrar equipo")
def registrar_dispositivo(request):
    # GET: muestra formulario vacio.
    # POST valido: crea equipo, asignacion y foto GENERAL. Si SIWIH Images no
    # confirma la foto, la transaccion local se revierte y no queda un equipo
    # incompleto en el inventario.
    form = DispositivoCreateForm(
        request.POST or None,
        request.FILES or None,
        usuario=request.user,
        initial=_precarga_del_encargo(request),
    )

    if (
        request.method == "POST"
        and form.is_valid()
        and _puede_programar_el_alta(request.user, form)
    ):
        registro_completo = False
        dispositivo = None
        try:
            with transaction.atomic():
                dispositivo = form.save(commit=False)
                dispositivo.creado_por = request.user
                # El area no se pregunta: es la de quien registra.
                dispositivo.area = unidad_de(request.user)
                dispositivo.modificado_por = request.user
                dispositivo.save()
                # Los colores van en su propia tabla y con su orden, asi que
                # no los guarda ni form.save_m2m(): se escriben aparte.
                dispositivo.definir_colores(form.cleaned_data["colores"])

                _crear_asignacion_dispositivo(
                    dispositivo,
                    form,
                    request.user,
                    "Asignación inicial del equipo.",
                )

                # Dentro de la misma transaccion: si algo falla despues (la foto,
                # por ejemplo), el rollback se lleva tambien el plan y no queda ni
                # equipo sin calendario ni calendario sin equipo.
                if form.requiere_plan:
                    crear_plan(
                        dispositivo=dispositivo,
                        responsable=form.cleaned_data["responsable_plan"],
                        frecuencia_meses=form.frecuencia_efectiva,
                        fecha_inicio=form.cleaned_data["fecha_primera_visita"],
                        trabaja_fines_de_semana=False,
                        creado_por=request.user,
                    )

                foto_general = form.cleaned_data["foto_general"]
                foto_general.seek(0)
                resultado_media = MediaService.subir_imagen_dispositivo(
                    dispositivo_id=dispositivo.id,
                    archivo=foto_general,
                    tipo_imagen="GENERAL",
                    usuario=request.user,
                )

                if resultado_media.get("ok"):
                    registro_completo = True
                else:
                    # El error tecnico ya queda en el log de MediaService. Al
                    # usuario se le muestra un mensaje estable sin datos internos.
                    transaction.set_rollback(True)
                    form.add_error(
                        "foto_general",
                        "No se pudo guardar la foto. Intente nuevamente.",
                    )
        except (IntegrityError, ValidationError) as error:
            # El formulario ya comprueba los duplicados, pero entre esa consulta
            # y la insercion se sube la foto al servidor de imagenes, que tarda.
            # Si el usuario vuelve a enviar en ese rato, la segunda peticion ya
            # habia pasado la validacion y choca aqui contra el UNIQUE.
            # La restriccion de base es la ultima linea de defensa y no debe
            # llegarle al usuario como pagina de error.
            _asignar_error_de_duplicado(form, error)

        if registro_completo:
            messages.success(
                request,
                f"Equipo {dispositivo.codigo} registrado correctamente.",
            )

            # Si se vino desde un encargo cuyo equipo no estaba registrado, se
            # vuelve a el con el equipo ya enlazado: ese es el camino de ida y
            # vuelta, y dejar al tecnico en la ficha del equipo lo obligaria a
            # buscar otra vez su encargo.
            ticket = _cerrar_la_vuelta_del_encargo(request, dispositivo)

            if ticket is not None:
                messages.info(
                    request,
                    f"El equipo quedó enlazado al encargo {ticket.numero_ticket}.",
                )
                return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

            return redirect(
                "detalle_dispositivo_equipos",
                dispositivo_id=dispositivo.id,
            )

        # La instancia conserva su PK en memoria aunque la base haya hecho
        # rollback; se restablece para que el formulario siga siendo de alta.
        if dispositivo is not None:
            dispositivo.pk = None
            dispositivo._state.adding = True

    return render(
        request,
        "equipos/registrar_dispositivo_equipos.html",
        {
            "form": form,
            "titulo_pagina": "Registrar equipo",
            "titulo_formulario": "Registrar equipo",
            "icono_formulario": "bi bi-clipboard2-plus",
            "texto_boton_guardar": "Guardar equipo",
            "url_regresar": reverse("inicio_equipos"),
            "texto_regresar": "Equipos",
            "estado_label": "Estado inicial *",
        },
    )


def _puede_programar_el_alta(usuario, form):
    # El area del equipo es la de quien lo registra, y solo quien es de esa area
    # (o ve todas) puede programarle mantenimiento. Quien no tiene area dejaria
    # un equipo con preventivo exigido que nadie puede programar ni ver en su
    # calendario, y sin avisar. Se rechaza el alta en vez de crear ese huerfano.
    if not form.requiere_plan:
        return True

    # Quien ve todas las areas pasa la comprobacion de permisos aunque el
    # equipo no tenga area, y justo ese es el caso que se quiere impedir: el
    # plan nace con area NULL y ningun filtro del calendario lo alcanza. Por
    # eso el area propia se exige siempre, sin excepcion para admin ni
    # superusuario. Invariante: ningun equipo se crea con area NULL y plan.
    unidad = unidad_de(usuario)

    if unidad is not None and puede_actuar_sobre_dispositivo(
        usuario, Dispositivo(area=unidad)
    ):
        return True

    form.add_error(
        None,
        "Este equipo requiere mantenimiento preventivo, pero su usuario no "
        "pertenece a un área de mantenimiento (Soporte Tecnológico, Biomédico "
        "o Mantenimiento) y el equipo quedaría sin nadie que pueda programarlo. "
        "Pida que lo registre una persona de esa área.",
    )
    return False


def _crear_asignacion_dispositivo(dispositivo, form, usuario, observaciones):
    # Crea una fila en el historial de asignaciones con los datos ya validados
    # por DispositivoCreateForm.clean().
    return AsignacionDispositivo.objects.create(
        dispositivo=dispositivo,
        ubicacion=form.cleaned_data["ubicacion"],
        ubicacion_fisica=form.cleaned_data.get("ubicacion_fisica"),
        responsable=form.cleaned_data["responsable"],
        observaciones=observaciones,
        creado_por=usuario,
        modificado_por=usuario,
    )


def _datos_asignacion_cambiaron(asignacion_actual, form):
    # Si ubicacion o responsable no cambiaron, editar el equipo no crea una
    # asignacion duplicada. La zona fisica tambien cuenta: mover el aparato de
    # sala es un traslado y merece quedar en el historial.
    if not asignacion_actual:
        return True

    ubicacion = form.cleaned_data["ubicacion"]
    ubicacion_fisica = form.cleaned_data.get("ubicacion_fisica")
    responsable = form.cleaned_data["responsable"]

    return (
        asignacion_actual.ubicacion_id != ubicacion.pk
        or asignacion_actual.ubicacion_fisica_id
        != getattr(ubicacion_fisica, "pk", None)
        or asignacion_actual.responsable_id != responsable.pk
    )


def _actualizar_asignacion_dispositivo(dispositivo, form, usuario, asignacion_actual):
    # Cuando cambia la asignacion, cerramos la anterior y abrimos una nueva.
    # Asi queda historial sin perder quien tuvo el equipo antes.
    if not _datos_asignacion_cambiaron(asignacion_actual, form):
        return asignacion_actual

    if asignacion_actual:
        asignacion_actual.fecha_fin = timezone.now()
        asignacion_actual.modificado_por = usuario
        asignacion_actual.save()

    return _crear_asignacion_dispositivo(
        dispositivo,
        form,
        usuario,
        "Asignación actualizada desde edición del equipo.",
    )


def _parametro_entero(valor):
    # Convierte parametros GET a enteros seguros antes de filtrar.
    if valor and valor.isdigit():
        return int(valor)
    return None


def _prefetch_asignacion_activa():
    # Prefetch evita consultar la asignacion activa una vez por cada fila de tabla.
    return Prefetch(
        "asignaciones",
        queryset=AsignacionDispositivo.objects.filter(
            fecha_fin__isnull=True
        ).select_related(
            "ubicacion__unidad_clinica__area_atencion__servicio",
            "ubicacion__unidad_no_clinica",
            "ubicacion_fisica",
            "responsable",
        ),
        to_attr="asignacion_activa_lista",
    )


def _areas_para_filtro():
    # Solo las unidades que hacen mantenimiento: son las unicas que pueden
    # tener equipos, y el filtro no debe ofrecer el resto del hospital.
    return Unidad.objects.filter(
        nombre_unidad__in=AREAS_DE_MANTENIMIENTO
    ).order_by("nombre_unidad")


def _acotar_al_area(dispositivos, user):
    """Deja solo los equipos del area del usuario, y los que no tienen area.

    El inventario se veia entero desde cualquier cuenta: quien es de Soporte
    Tecnologico tenia delante los rayos X de Biomedico y las lavadoras de
    Mantenimiento. El area de un equipo sale de la categoria de su tipo, asi
    que la regla ya estaba escrita; lo que faltaba era aplicarla aqui.

    El equipo sin area lo ve todo el mundo a proposito. No es de nadie, y si
    solo lo viera su area -que no tiene- no lo veria nadie: se quedaria
    invisible para siempre y sin forma de clasificarlo. Verlo es justo lo que
    permite arreglarlo.
    """
    areas = areas_del_usuario(user)
    return dispositivos.filter(
        Q(area__nombre_unidad__in=areas) | Q(area__isnull=True)
    )


def _obtener_dispositivos_base():
    # Query base compartida por listado y busqueda.
    return Dispositivo.objects.select_related(
        "tipo",
        "marca",
        "modelo",
        "area",
        "procedencia",
    ).prefetch_related("colores_asignados__color", _prefetch_asignacion_activa())


def _aplicar_busqueda_dispositivos(dispositivos, consulta):
    # Busqueda base por identificadores y catalogos principales.
    if not consulta:
        return dispositivos

    filtro_busqueda = (
        Q(tipo__nombre__icontains=consulta)
        | Q(marca__nombre__icontains=consulta)
        | Q(colores__nombre__icontains=consulta)
        | Q(inventario_bienes_nacionales__icontains=consulta)
        | Q(inventario_numero_ficha__icontains=consulta)
    )

    codigo_numerico = "".join(caracter for caracter in consulta if caracter.isdigit())

    if codigo_numerico:
        filtro_busqueda |= Q(pk=int(codigo_numerico))

    return dispositivos.filter(filtro_busqueda)


def _ordenar_dispositivos(dispositivos):
    # Los registros recientes encabezan listado y busqueda. El id resuelve
    # empates si varios equipos comparten la misma fecha de creacion.
    return dispositivos.order_by(
        "-fecha_creado",
        "-pk",
    ).distinct()


def _preparar_dispositivos_para_tabla(dispositivos):
    # Agrega atributos temporales a cada objeto para simplificar el template.
    for dispositivo in dispositivos:
        dispositivo.asignacion_actual = (
            dispositivo.asignacion_activa_lista[0]
            if dispositivo.asignacion_activa_lista
            else None
        )
        dispositivo.estado_css = CSS_ESTADO_DISPOSITIVO.get(
            dispositivo.estado, ""
        )
        dispositivo.estado_etiqueta = ETIQUETAS_ESTADO_DISPOSITIVO.get(
            dispositivo.estado,
            dispositivo.get_estado_display(),
        )
        dispositivo.criticidad_css = CSS_CRITICIDAD_DISPOSITIVO.get(
            dispositivo.criticidad, ""
        )


@exige_ver_equipos
@registrar_errores_vista("Error en listado de equipos")
def listado_dispositivos(request):
    # Vista principal de inventario. Lee filtros GET, aplica consultas,
    # pagina resultados y renderiza la tabla.
    consulta = request.GET.get("q", "").strip()
    filtro_estado = request.GET.get("estado", "").strip()
    filtro_categoria = request.GET.get("categoria", "").strip()
    filtro_tipo = request.GET.get("tipo", "").strip()
    filtro_marca = request.GET.get("marca", "").strip()
    filtro_modelo = request.GET.get("modelo", "").strip()
    filtro_area = request.GET.get("area", "").strip()

    dispositivos = _aplicar_busqueda_dispositivos(
        _acotar_al_area(_obtener_dispositivos_base(), request.user),
        consulta,
    )

    estado_id = _parametro_entero(filtro_estado)
    if estado_id:
        dispositivos = dispositivos.filter(estado=estado_id)
    else:
        dispositivos = dispositivos.exclude(estado=EstadoDispositivo.DADO_DE_BAJA)


    # Filtra por categoria del tipo, contando tambien los hibridos: un
    # ecografo con estacion de trabajo debe salir al pedir INFORMATICA aunque
    # su categoria principal sea MEDICO.
    categoria_id = _parametro_entero(filtro_categoria)
    if categoria_id:
        dispositivos = dispositivos.filter(
            Q(tipo__categoria_id=categoria_id)
            | Q(tipo__categorias_secundarias=categoria_id)
        )

    tipo_id = _parametro_entero(filtro_tipo)
    if tipo_id:
        dispositivos = dispositivos.filter(tipo_id=tipo_id)

    marca_id = _parametro_entero(filtro_marca)
    if marca_id:
        dispositivos = dispositivos.filter(marca_id=marca_id)

    modelo_id = _parametro_entero(filtro_modelo)
    if modelo_id:
        dispositivos = dispositivos.filter(modelo_id=modelo_id)

    area_id = _parametro_entero(filtro_area)
    if area_id:
        dispositivos = dispositivos.filter(area_id=area_id)


    dispositivos = _ordenar_dispositivos(dispositivos)
    paginador = Paginator(dispositivos, tamano_de_pagina(request))
    page_obj = paginador.get_page(request.GET.get("page"))
    _preparar_dispositivos_para_tabla(page_obj.object_list)

    query_params = request.GET.copy()
    query_params.pop("page", None)

    return render(
        request,
        'equipos/listado_dispositivos_equipos.html',
        {
            "dispositivos": page_obj.object_list,
            "page_obj": page_obj,
            "rango_paginas": paginador.get_elided_page_range(
                page_obj.number,
                on_each_side=1,
                on_ends=1,
            ),
            "total_dispositivos": paginador.count,
            "querystring": query_params.urlencode(),
            "filtros": {
                "q": consulta,
                "estado": filtro_estado,
                "categoria": filtro_categoria,
                "tipo": filtro_tipo,
                "marca": filtro_marca,
                "modelo": filtro_modelo,
                "area": filtro_area,
            },
            "estado_choices": [
                {"value": str(valor), "label": etiqueta}
                for valor, etiqueta in EstadoDispositivo.choices
            ],
            "categoria_choices": CategoriaEquipo.objects.filter(
                activo=True
            ).order_by("nombre"),
            "tipo_choices": TipoDispositivo.objects.filter(activo=True).order_by(
                "nombre"
            ),
            "marca_choices": MarcaDispositivo.objects.filter(activo=True).order_by(
                "nombre"
            ),
            "modelo_choices": ModeloDispositivo.objects.filter(activo=True).order_by(
                "nombre"
            ),
            "area_choices": _areas_para_filtro(),
            **contexto_de_pagina(request, parametro_pagina="page"),
        },
    )


def _contexto_detalle_reducido(dispositivo):
    """Lista blanca de lo que ve quien no pertenece a Equipos.

    Se enumera campo por campo a proposito. Si manana el formulario crece
    (proveedor, procedencia, lo que sea), el campo nuevo no aparece aqui salvo
    que alguien lo agregue con intencion. Al reves se filtraria solo.

    Queda fuera todo lo administrativo: costo de adquisicion, inventario de
    bienes nacionales, numero de ficha, constancia firmada, garantia, quien lo
    registro y los datos de baja.
    """
    asignacion = _obtener_asignacion_actual(dispositivo)
    imagenes, _ = MediaService.obtener_imagenes_dispositivo(dispositivo.id)
    imagen_general = next(
        (img for img in imagenes if img.get("tipo_imagen") == "GENERAL"), None
    )

    return {
        "dispositivo": dispositivo,
        "asignacion_actual": asignacion,
        "imagen_general": imagen_general,
    }


@login_required
@registrar_errores_vista("Error al abrir detalle de equipo")
def detalle_dispositivo(request, dispositivo_id):
    # Unico detalle del equipo, con dos caras. Es la URL que llevan los codigos
    # QR pegados a los aparatos, asi que cualquiera del hospital debe poder
    # abrirla: el tecnico ve la ficha completa y el resto una version reducida
    # para identificar el equipo y saber a quien avisar.
    dispositivo = get_object_or_404(
        Dispositivo.objects.select_related(
            "tipo",
            "marca",
            "modelo",
            "area",
            "procedencia",
            "tipo__categoria",
            "baja__registrado_por",
            "orden_trabajo_baja__creado_por",
        ).prefetch_related("colores_asignados__color", "tipo__categorias_secundarias"),
        pk=dispositivo_id,
    )

    if not puede_visualizar_equipos(request.user):
        return render(
            request,
            "equipos/detalle_dispositivo_reducido_equipos.html",
            _contexto_detalle_reducido(dispositivo),
        )

    asignacion_actual = _obtener_asignacion_actual(dispositivo)
    baja_dispositivo = _obtener_baja_dispositivo(dispositivo)
    orden_trabajo_baja = _obtener_orden_trabajo_baja(dispositivo)
    # La ficha sigue disponible aunque el servidor de imagenes no responda.
    contexto_imagenes = _obtener_contexto_imagenes_dispositivo(dispositivo.id)
    ficha_baja_firmada = None
    ficha_baja_server_offline = False
    if baja_dispositivo:
        # La constancia legal se consulta aparte de las seis fotos del equipo.
        (
            ficha_baja_firmada,
            ficha_baja_server_offline,
        ) = MediaService.obtener_ficha_baja_dispositivo(dispositivo.id)
    # La ficha solo informa de la garantia vigente. Pausar, renovar y terminar
    # se manejan desde Garantias, asi que aqui no viaja nada para operar.
    garantia = calcular_estado_garantia(dispositivo)
    # Las pausas colgaban del equipo y ahora cuelgan de la garantia, porque un
    # equipo puede tener varias a lo largo de su vida y cada una responde por
    # las suyas. La ficha muestra las de la vigente, que son las que explican
    # por que esa garantia vence mas tarde de lo que dice el contrato.
    pausas = list(garantia.garantia.pausas.all()) if garantia.tiene_garantia else []

    # El preventivo de este equipo, si alguien lo programo. La ficha dice las
    # dos fechas que de verdad importan -cuando se hizo la ultima y cuando
    # toca la siguiente- porque es lo primero que se pregunta al mirar un
    # aparato, y no estaba en ninguna pantalla.
    plan = (
        PlanMantenimiento.objects.filter(dispositivo=dispositivo)
        .select_related("responsable")
        .first()
    )

    ultima_realizada = plan.ultima_realizada if plan else None
    proxima_visita = plan.proxima_visita if plan else None

    # Las ultimas hojas de trabajo donde aparece este aparato. Se limita a
    # diez: el historial completo vive en el listado de ordenes, y una ficha
    # con doscientas filas deja de ser una ficha.
    atenciones = (
        dispositivo.atenciones_mantenimiento.select_related(
            "orden", "orden__tipo", "orden__operario"
        )
        .order_by("-orden__fecha", "-id")[:10]
    )

    return render(
        request,
        'equipos/detalle_dispositivo_equipos.html',
        {
            "dispositivo": dispositivo,
            "asignacion_actual": asignacion_actual,
            "baja_dispositivo": baja_dispositivo,
            "orden_trabajo_baja": orden_trabajo_baja,
            "ficha_baja_firmada": ficha_baja_firmada,
            "ficha_baja_server_offline": ficha_baja_server_offline,
            "estado_css": CSS_ESTADO_DISPOSITIVO.get(dispositivo.estado, ""),
            "criticidad_css": CSS_CRITICIDAD_DISPOSITIVO.get(
                dispositivo.criticidad, ""
            ),
            "garantia": garantia,
            "garantia_css": CSS_ESTADO_GARANTIA.get(garantia.estado, ""),
            "pausas": pausas,
            "plan_mantenimiento": plan,
            "ultima_realizada": ultima_realizada,
            "proxima_visita": proxima_visita,
            "atenciones": atenciones,
            # El boton lleva a una ruta que exige permiso y area del equipo;
            # ofrecerlo a quien no cumple solo lo manda a "acceso denegado".
            "puede_programar_mantenimiento": (
                puede_gestionar_mantenimiento_equipos(request.user)
                and puede_actuar_sobre_dispositivo(request.user, dispositivo)
            ),
            **contexto_imagenes,
        }
    )

@exige_editar_equipos
@registrar_errores_vista("Error al editar equipo")
def editar_dispositivo(request, dispositivo_id):
    # Reutiliza DispositivoCreateForm y el template de registro.
    # Si el equipo esta dado de baja, se bloquea la edicion.
    dispositivo = get_object_or_404(
        Dispositivo.objects.select_related(
            "tipo",
            "marca",
            "modelo",
            "area",
            "procedencia",
        ).prefetch_related("colores_asignados__color"),
        pk=dispositivo_id,
    )

    if (
        _obtener_baja_dispositivo(dispositivo)
        or dispositivo.estado == EstadoDispositivo.DADO_DE_BAJA
    ):
        messages.warning(
            request,
            "El equipo ya fue dado de baja y no puede editarse desde esta vista.",
        )
        return redirect("detalle_dispositivo_equipos", dispositivo_id=dispositivo.id)

    asignacion_actual = _obtener_asignacion_actual(dispositivo)
    form = DispositivoCreateForm(
        request.POST or None,
        request.FILES or None,
        instance=dispositivo,
        asignacion_actual=asignacion_actual,
    )

    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            dispositivo = form.save(commit=False)
            dispositivo.modificado_por = request.user
            dispositivo.save()
            dispositivo.definir_colores(form.cleaned_data["colores"])

            _actualizar_asignacion_dispositivo(
                dispositivo,
                form,
                request.user,
                asignacion_actual,
            )

        messages.success(
            request,
            f"Equipo {dispositivo.codigo} actualizado correctamente.",
        )
        return redirect("detalle_dispositivo_equipos", dispositivo_id=dispositivo.id)

    contexto_imagenes = _obtener_contexto_imagenes_dispositivo(dispositivo.id)
    imagen_form = ImagenDispositivoForm(
        tipos_ocupados=contexto_imagenes["tipos_imagen_ocupados"],
    )

    return render(
        request,
        "equipos/registrar_dispositivo_equipos.html",
        {
            "form": form,
            "dispositivo": dispositivo,
            "titulo_pagina": f"Editar {dispositivo.codigo}",
            "titulo_formulario": "Editar equipo",
            "icono_formulario": "bi bi-pencil-square",
            "texto_boton_guardar": "Actualizar equipo",
            "url_regresar": reverse("listado_dispositivos_equipos"),
            "estado_label": "Estado *",
            "texto_regresar": "Listado de equipos",
            "imagen_form": imagen_form,
            "url_agregar_imagen": reverse(
                "agregar_imagen_dispositivo_equipos",
                kwargs={"dispositivo_id": dispositivo.id},
            ),
            **contexto_imagenes,
        },
    )


@exige_editar_equipos
@registrar_errores_vista("Error al agregar fotografía de equipo")
@require_POST
def agregar_imagen_dispositivo(request, dispositivo_id):
    # La fotografía se envía por separado para que un fallo de SIWIH Images no
    # deshaga ni mezcle cambios del formulario de datos del equipo.
    dispositivo = get_object_or_404(Dispositivo, pk=dispositivo_id)
    url_edicion = reverse(
        "editar_dispositivo_equipos",
        kwargs={"dispositivo_id": dispositivo.id},
    )

    if (
        _obtener_baja_dispositivo(dispositivo)
        or dispositivo.estado == EstadoDispositivo.DADO_DE_BAJA
    ):
        messages.warning(
            request,
            "El equipo dado de baja no admite nuevas fotografías.",
        )
        return redirect("detalle_dispositivo_equipos", dispositivo_id=dispositivo.id)

    contexto_imagenes = _obtener_contexto_imagenes_dispositivo(dispositivo.id)
    if contexto_imagenes["media_server_offline"]:
        messages.error(
            request,
            "El servidor de imágenes no está disponible. Intente nuevamente.",
        )
        return redirect(url_edicion)

    if not contexto_imagenes["tipos_imagen_disponibles"]:
        messages.info(request, "El equipo ya tiene sus seis fotografías.")
        return redirect(url_edicion)

    form = ImagenDispositivoForm(
        request.POST,
        request.FILES,
        tipos_ocupados=contexto_imagenes["tipos_imagen_ocupados"],
    )
    if not form.is_valid():
        primer_error = next(
            (
                str(error)
                for errores in form.errors.values()
                for error in errores
            ),
            "Revise la fotografía seleccionada.",
        )
        messages.error(request, primer_error)
        return redirect(url_edicion)

    archivo = form.cleaned_data["archivo"]
    archivo.seek(0)
    resultado_media = MediaService.subir_imagen_dispositivo(
        dispositivo_id=dispositivo.id,
        archivo=archivo,
        tipo_imagen=form.cleaned_data["tipo_imagen"],
        usuario=request.user,
    )

    if resultado_media.get("ok"):
        messages.success(request, "Fotografía agregada correctamente.")
    else:
        messages.error(
            request,
            "No se pudo guardar la fotografía. Intente nuevamente.",
        )

    return redirect(url_edicion)
@exige_ver_equipos
@registrar_errores_vista("Error en busqueda de equipos")
def buscar_dispositivo(request):
    # Busqueda rapida. Muestra resultados cuando hay texto o filtro de area.
    consulta = request.GET.get("q", "").strip()
    filtro_area = request.GET.get("area", "").strip()
    dispositivos = Dispositivo.objects.none()
    page_obj = None
    rango_paginas = []
    total_dispositivos = 0

    if consulta or filtro_area:
        dispositivos = _aplicar_busqueda_dispositivos(
            _acotar_al_area(_obtener_dispositivos_base(), request.user),
            consulta,
        )

        area_id = _parametro_entero(filtro_area)
        if area_id:
            dispositivos = dispositivos.filter(area_id=area_id)

        dispositivos = _ordenar_dispositivos(dispositivos)
        paginador = Paginator(dispositivos, 10)
        page_obj = paginador.get_page(request.GET.get("page"))
        _preparar_dispositivos_para_tabla(page_obj.object_list)
        rango_paginas = paginador.get_elided_page_range(
            page_obj.number,
            on_each_side=1,
            on_ends=1,
        )
        total_dispositivos = paginador.count

    query_params = request.GET.copy()
    query_params.pop("page", None)

    return render(
        request,
        'equipos/buscar_dispositivo_equipos.html',
        {
            "consulta": consulta,
            "dispositivos": page_obj.object_list if page_obj else [],
            "page_obj": page_obj,
            "rango_paginas": rango_paginas,
            "total_dispositivos": total_dispositivos,
            "querystring": query_params.urlencode(),
            "filtros": {
                "area": filtro_area,
            },
            "area_choices": _areas_para_filtro(),
        },
    )

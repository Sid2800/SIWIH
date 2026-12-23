# Los dos lados del mostrador de los encargos: la zona del solicitante (sus
# equipos, sus encargos y el formulario con que los pide) y la cola de quien
# atiende (lo que le toca, aceptarlo y con ello abrir la orden de trabajo).
#
# La zona del solicitante es una puerta aparte y no una version recortada del
# inventario. Un auxiliar que entra a reportar una computadora rota no ve -ni
# puede llegar a- el inventario del hospital: sus vistas piden
# `exige_pedir_ayuda`, que solo comprueba que haya iniciado sesion, y por eso
# no pueden mostrar nada que el permiso del modulo protege.
#
# La cola es lo contrario: pide `exige_atender_tickets`, y donde hay un objeto
# de por medio ese permiso va ENCIMA del candado de pertenencia. El de
# pertenencia deja pasar el objeto que no existe para que la vista responda su
# 404, de modo que por si solo no comprueba nada, ni siquiera que haya sesion.
#
# Los candados de pertenencia del encargo son tres y cada uno dice una sola
# cosa: ver (abrir el detalle: el asignado o cualquiera del area), actuar
# (aceptar o rechazar: solo el asignado) y reasignar (el area entera, porque
# la persona elegida puede no estar de turno). Retirar no lleva ninguno de los
# tres: es del solicitante, y que la solicitud sea suya lo comprueba el
# servicio.
#
# El reporte por periodo es de quien atiende y solo cuenta lo de su area:
# `areas_de_encargos` es la unica nocion de visibilidad de los encargos, la
# misma de la cola, y se aplica en el servicio ademas de cualquier area que
# pida el filtro. Nadie se la salta, superusuario incluido.
#
# El papel y el telefono entran por el lado de quien atiende: quien digita no
# es el solicitante, asi que la pantalla pide `exige_atender_tickets`.


import datetime
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .decorators import (
    exige_atender_tickets,
    exige_pedir_ayuda,
    exige_pertenencia_al_ticket,
    exige_poder_reasignar_el_ticket,
    exige_poder_ver_el_ticket,
)
from .forms import (
    AceptarTicketForm,
    PedirAyudaForm,
    ReasignarTicketForm,
    TicketDePapelForm,
)
from .models import CriticidadDispositivo, EstadoTicket, TicketMantenimiento
from .permisos import (
    areas_de_encargos,
    puede_actuar_sobre_ticket,
    puede_editar_equipos,
    puede_reasignar_ticket,
    puede_ver_el_ticket,
)
from servicio.models import Unidad

from .services.area_service import AREAS_DE_MANTENIMIENTO
from .services.ticket_reporte_service import (
    PERIODOS,
    SIN_CRITICIDAD,
    contar_tickets,
    resumen_tickets,
)
from .services.ticket_service import (
    aceptar_ticket,
    apartar_equipo_sin_encargo,
    cola_de,
    crear_ticket,
    crear_ticket_de_papel,
    equipos_a_cargo_de,
    equipos_con_encargo_abierto,
    reasignar_ticket,
    rechazar_ticket,
    retirar_ticket,
    turno_de,
)
from .view_helpers import (
    contexto_de_pagina,
    registrar_errores_vista,
    tamano_de_pagina,
)


@exige_pedir_ayuda
@registrar_errores_vista("Error al abrir los equipos a cargo")
def mis_equipos(request):
    """Los equipos por los que responde quien entra, y solo esos.

    Es la pantalla con que arranca todo: la gente reconoce su aparato antes de
    saber como se llama la falla. No lleva enlace a la ficha del inventario
    porque quien entra aqui no tiene permiso para abrirla; de cada equipo se
    muestra lo que sirve para reconocerlo y el boton de pedir ayuda.

    Se pagina de a diez como el resto del sistema. La mayoria responde por dos
    o tres aparatos y nunca vera una segunda pagina, pero el encargado de una
    bodega responde por decenas, y una lista de cien filas no es una lista.
    """
    paginador = Paginator(equipos_a_cargo_de(request.user), tamano_de_pagina(request))
    pagina = paginador.get_page(request.GET.get("page"))

    # Se marca el equipo que ya tiene solicitud en pie para que no se pida
    # dos veces. Se calcula aqui y no por fila: una consulta para la pagina
    # entera en vez de una por equipo.
    ya_pedidos = equipos_con_encargo_abierto(request.user)

    for equipo in pagina.object_list:
        equipo.ya_tiene_encargo = equipo.pk in ya_pedidos

    return render(
        request,
        "equipos/mis_equipos_equipos.html",
        {
            "equipos": pagina.object_list,
            "page_obj": pagina,
            "rango_paginas": paginador.get_elided_page_range(
                pagina.number,
                on_each_side=1,
                on_ends=1,
            ),
            "total_equipos": paginador.count,
            **contexto_de_pagina(request, parametro_pagina="page"),
        },
    )


@exige_pedir_ayuda
@registrar_errores_vista("Error al abrir las solicitudes del usuario")
def mis_tickets(request):
    """Los encargos que esa persona pidio, con el turno que le toco.

    Se filtra por solicitante y no por el equipo: el aparato puede cambiar de
    responsable despues de pedido el encargo, y quien lo pidio tiene que poder
    seguir viendo en que va. Esa es justamente la pregunta que esta zona
    existe para contestar, porque hoy se contesta por telefono o no se
    contesta.

    El turno solo se calcula para lo que sigue esperando: un encargo aceptado
    o cerrado ya no tiene a nadie delante, y mostrarle un numero seria
    inventar una espera.
    """
    tickets = list(
        TicketMantenimiento.objects.filter(solicitante=request.user)
        .select_related("dispositivo__tipo", "dispositivo__marca", "area_destino", "asignado_a")
    )
    turnos = {
        ticket.pk: turno_de(ticket)
        for ticket in tickets
        if ticket.estado == EstadoTicket.PEDIDO
    }

    # La plantilla no puede indexar un diccionario con una variable: el turno
    # viaja tambien en el ticket para poder escribirlo en su propia fila. Lo
    # mismo con si se puede retirar: comparar estados en el template es como
    # acaba pasando que el boton se muestra y la accion responde que no.
    for ticket in tickets:
        ticket.turno = turnos.get(ticket.pk)
        ticket.puede_retirar = ticket.estado == EstadoTicket.PEDIDO

    return render(
        request,
        "equipos/mis_tickets_equipos.html",
        {"tickets": tickets, "turnos": turnos},
    )


@exige_pedir_ayuda
@registrar_errores_vista("Error al pedir ayuda por un equipo")
def pedir_ayuda(request):
    """Saca el turno: valida la solicitud y la deja pedida a nombre de alguien.

    Al guardar se redirige a "mis solicitudes" en vez de volver al formulario,
    porque lo primero que quiere ver quien acaba de pedir es su numero de
    turno. Si la solicitud no vale se repinta con lo escrito: perder la
    descripcion de la falla es lo que devuelve a la gente al telefono.

    El formulario ya frena la categoria sin area responsable; el `ValueError`
    del servicio queda como segunda red -la misma que tiene la digitacion del
    papel- para que quitar el area desde el admin entre el render y el submit
    no le reviente la pantalla en la cara a quien solo queria reportar algo.
    """
    # "Mis equipos" enlaza con el equipo ya elegido: se llega desde el aparato
    # reconocido, no desde una lista en blanco. El id no concede nada, porque
    # el formulario solo acepta los equipos a cargo de quien entra.
    formulario = PedirAyudaForm(
        request.POST or None,
        usuario=request.user,
        initial={"dispositivo": request.GET.get("dispositivo") or None},
    )

    if request.method == "POST" and formulario.is_valid():
        datos = formulario.cleaned_data

        try:
            with transaction.atomic():
                apartar_equipo_sin_encargo(datos.get("dispositivo"))
                ticket = crear_ticket(
                    request.user,
                    dispositivo=datos.get("dispositivo"),
                    equipo_descrito=datos.get("equipo_descrito", ""),
                    ficha_o_inventario=datos.get("ficha_o_inventario", ""),
                    sin_equipo=datos.get("sin_equipo", False),
                    area_destino=datos.get("area_destino"),
                    asignado_a=datos["asignado_a"],
                    problema=datos["problema"],
                )
        except ValueError as error:
            formulario.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Su solicitud quedó pedida con el número {ticket.numero_ticket}.",
            )
            return redirect("mis_tickets_equipos")

    return render(
        request,
        "equipos/pedir_ayuda_equipos.html",
        {"formulario": formulario},
    )


# Donde viaja el encargo mientras su dueno va a registrar el equipo. Va en la
# sesion y no en la URL del alta porque el alta no es una pantalla del
# encargo: se entra, se registra y se vuelve. Aun asi no autoriza nada: al
# volver se pregunta otra vez por el permiso (ver `enlazar_equipo_al_ticket`).
TICKET_PENDIENTE = "equipos_ticket_pendiente"


@exige_atender_tickets
@registrar_errores_vista("Error al abrir la cola de encargos")
def cola_tickets(request):
    """Lo que le toca atender a quien entra, en tres bloques.

    Los sin clasificar van arriba y en su propio bloque: no se pueden ordenar
    contra los demas hasta que alguien les ponga criticidad, y repartirlos
    entre los otros bloques los dejaria al fondo, que es como se quedan sin
    atender.

    Cada fila dice si quien mira puede aceptarla. Aceptar es del asignado -el
    solicitante eligio a una persona y quitarsela en silencio seria otra
    cosa-, mientras que el bloque del area esta para verlo y, desde la
    reasignacion, moverlo.
    """
    cola = cola_de(request.user)
    bloques = {
        nombre: _con_permiso_de_actuar(request.user, tickets)
        for nombre, tickets in cola.items()
    }

    return render(request, "equipos/cola_tickets_equipos.html", bloques)


def _con_permiso_de_actuar(user, tickets):
    """Marca cada fila con si quien mira puede aceptarla.

    La plantilla no puede llamar a una funcion con dos argumentos, y repetir
    la regla en el template es como acaba pasando que el boton se oculta pero
    la URL escrita a mano sigue funcionando.
    """
    filas = list(tickets)

    for ticket in filas:
        ticket.puede_actuar = puede_actuar_sobre_ticket(user, ticket)

    return filas


@exige_atender_tickets
@exige_poder_ver_el_ticket
@registrar_errores_vista("Error al abrir el encargo")
def detalle_ticket(request, ticket_id):
    """El encargo visto por quien lo va a atender, con lo que hace falta para aceptarlo.

    El permiso de atender encargos va encima del candado de pertenencia a
    proposito: el de pertenencia deja pasar el objeto que no existe para que
    la vista responda su 404, asi que por si solo no comprueba nada.

    El candado de aqui es el de ver -actuar o reasignar- y no el de actuar: el
    companero del area tiene que poder abrir el encargo que ve en el bloque
    "de su area", porque si no, no puede reasignarlo, que es justo lo que hay
    que hacer cuando la persona elegida no esta de turno. Lo que cada quien
    puede hacer una vez dentro lo dicen los dos permisos del contexto, y cada
    accion lo vuelve a preguntar en su propia ruta.
    """
    ticket = get_object_or_404(
        TicketMantenimiento.objects.select_related(
            "dispositivo__tipo",
            "dispositivo__marca",
            "dispositivo__modelo",
            "area_destino",
            "asignado_a",
            "solicitante",
            "orden",
        ),
        pk=ticket_id,
    )
    formulario = AceptarTicketForm(ticket=ticket, usuario=request.user)

    # Aceptar y rechazar son del asignado; reasignar es del area. Los tres
    # solo mientras el encargo siga esperando: una vez aceptado, la hoja de
    # trabajo es la que manda, y lo que se deshace es la orden.
    espera = ticket.estado == EstadoTicket.PEDIDO
    es_suyo = espera and puede_actuar_sobre_ticket(request.user, ticket)
    puede_reasignar = espera and puede_reasignar_ticket(request.user, ticket)

    return render(
        request,
        "equipos/detalle_ticket_equipos.html",
        {
            "ticket": ticket,
            "formulario": formulario,
            "propuestas": formulario.propuestas,
            "movimientos": ticket.movimientos.select_related("hecho_por"),
            "puede_aceptar": es_suyo,
            "puede_rechazar": es_suyo,
            "puede_reasignar": puede_reasignar,
            # El desplegable de personas cuesta una consulta: no se arma para
            # quien no va a ver el formulario.
            "formulario_reasignar": (
                ReasignarTicketForm(ticket=ticket, usuario=request.user)
                if puede_reasignar
                else None
            ),
        },
    )


@exige_atender_tickets
@exige_pertenencia_al_ticket
@registrar_errores_vista("Error al aceptar el encargo")
def aceptar_ticket_vista(request, ticket_id):
    """Toma el encargo: abre la orden de trabajo o la engancha a la de la misma salida.

    Solo por POST, porque abre una hoja de trabajo. Si el equipo no esta
    registrado no hay orden que abrir, y en vez de dejar al tecnico con un
    error se le lleva al alta con lo que escribio el solicitante; el encargo
    espera en la sesion y al volver queda enlazado.
    """
    ticket = get_object_or_404(
        TicketMantenimiento.objects.select_related("dispositivo__tipo"),
        pk=ticket_id,
    )

    if request.method != "POST":
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    if ticket.estado != EstadoTicket.PEDIDO:
        messages.error(
            request,
            f"El encargo {ticket.numero_ticket} ya no está pedido: "
            f"está {ticket.get_estado_display().lower()}.",
        )
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    formulario = AceptarTicketForm(
        request.POST, ticket=ticket, usuario=request.user
    )

    if not formulario.is_valid():
        for error in formulario.errors.values():
            messages.error(request, error.as_text())

        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    try:
        orden = aceptar_ticket(
            ticket,
            request.user,
            criticidad=formulario.cleaned_data.get("criticidad"),
            orden=formulario.cleaned_data.get("orden"),
        )
    except ValueError as error:
        # El equipo sin registrar no es un error del tecnico sino un paso que
        # falta, y tiene su propio camino. Se distingue por el dato y no por
        # el texto del error.
        if ticket.dispositivo_id is None and not ticket.sin_equipo:
            return _ir_a_registrar_el_equipo(request, ticket)

        messages.error(request, str(error))
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    messages.success(
        request,
        f"Encargo {ticket.numero_ticket} aceptado. Esta es su orden, con los "
        "datos de la solicitud ya puestos.",
    )

    # A la hoja y no de vuelta al ticket: lo que sigue es trabajar en ella.
    return redirect("orden_trabajo_equipos", orden_id=orden.pk)


def _ir_a_registrar_el_equipo(request, ticket):
    """Manda al alta con lo que escribio el solicitante, si puede darla de alta.

    `puede_editar_equipos` se comprueba aparte de `puede_atender_tickets` a
    proposito, aunque hoy coincidan: registrar equipos es otro oficio, y el
    docstring del modulo dice que al tecnico de taller no hace falta
    concederle el alta. Si no lo tiene se le dice cual es el permiso que falta
    y que lo pida, en vez de mandarlo a una pantalla que le negara la entrada.
    """
    if not puede_editar_equipos(request.user):
        messages.error(
            request,
            f"El equipo del encargo {ticket.numero_ticket} no está registrado "
            "en el inventario y no se puede abrir una orden sin él. Registrar "
            "equipos necesita el permiso de edición del inventario, que usted "
            "no tiene: pida a Equipos que registre el equipo y vuelva a "
            "aceptar el encargo.",
        )
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    request.session[TICKET_PENDIENTE] = ticket.pk
    messages.info(
        request,
        f"El equipo del encargo {ticket.numero_ticket} todavía no está "
        "registrado. Regístrelo y el encargo queda enlazado para aceptarlo.",
    )

    datos = urlencode(
        {
            "equipo_descrito": ticket.equipo_descrito,
            "ficha_o_inventario": ticket.ficha_o_inventario,
        }
    )

    return redirect(f"{reverse('registrar_dispositivo_equipos')}?{datos}")


@exige_atender_tickets
@exige_poder_reasignar_el_ticket
@registrar_errores_vista("Error al reasignar el encargo")
def reasignar_ticket_vista(request, ticket_id):
    """Pasa el encargo a otra persona, aunque sea de otra area.

    Es la valvula del diseno: quien pide elige a una persona, pero en
    mantenimiento rotan por turno y el sistema no sabe quien esta de guardia.
    Por eso el candado es el del area entera y no el del asignado -si solo el
    asignado pudiera moverlo, el encargo quedaria atascado justo cuando esa
    persona no esta- y por eso la lista incluye a las tres areas.
    """
    ticket = get_object_or_404(TicketMantenimiento, pk=ticket_id)

    if request.method != "POST":
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    formulario = ReasignarTicketForm(
        request.POST, ticket=ticket, usuario=request.user
    )

    if not formulario.is_valid():
        for errores in formulario.errors.values():
            for error in errores:
                messages.error(request, error)

        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    try:
        reasignado = reasignar_ticket(
            ticket,
            formulario.cleaned_data["asignado_a"],
            request.user,
            motivo=formulario.cleaned_data.get("motivo", ""),
        )
    except ValueError as error:
        messages.error(request, str(error))
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    messages.success(
        request,
        f"El encargo {reasignado.numero_ticket} quedó a nombre de "
        f"{reasignado.asignado_a.get_full_name() or reasignado.asignado_a.username}, "
        f"área de {reasignado.area_destino.nombre_unidad}.",
    )

    # Pasarlo a otra area puede dejar fuera a quien lo acaba de pasar: el
    # area destino se va con la persona, asi que quien reasigno a alguien de
    # otro grupo de areas ya no es el asignado ni pertenece al nuevo destino,
    # y volver al detalle lo mandaria a "acceso denegado" -perdiendo de paso
    # el aviso de que salio bien-. Es justamente el caso que la reasignacion
    # existe para resolver (soporte le pasa a mantenimiento), asi que se
    # vuelve a la cola, que es la pantalla que si le pertenece.
    if not puede_ver_el_ticket(request.user, reasignado):
        return redirect("cola_tickets_equipos")

    return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)


@exige_atender_tickets
@exige_pertenencia_al_ticket
@registrar_errores_vista("Error al rechazar el encargo")
def rechazar_ticket_vista(request, ticket_id):
    """Descarta el encargo diciendo por que.

    Es del asignado y no del area: el area puede mover un encargo, pero
    descartarlo es decidir sobre lo que a uno le encargaron. El motivo es
    obligatorio porque quien pidio va a leerlo en su pantalla, y un encargo
    que desaparece sin explicacion lo devuelve al telefono.
    """
    ticket = get_object_or_404(TicketMantenimiento, pk=ticket_id)

    if request.method != "POST":
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    try:
        rechazado = rechazar_ticket(
            ticket, request.user, request.POST.get("motivo", "")
        )
    except ValueError as error:
        messages.error(request, str(error))
        return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)

    messages.success(request, f"Encargo {rechazado.numero_ticket} rechazado.")

    return redirect("detalle_ticket_equipos", ticket_id=ticket.pk)


@exige_pedir_ayuda
@registrar_errores_vista("Error al retirar la solicitud")
def retirar_ticket_vista(request, ticket_id):
    """Quien pidio retira su propia solicitud, mientras nadie la haya aceptado.

    Esta del lado del solicitante y por eso lleva `exige_pedir_ayuda` y no el
    permiso del modulo: es su solicitud. Que sea suya lo comprueba el
    servicio, no la sesion. El caso es el del cable suelto -se arreglo solo, o
    era otra cosa-, y sin esta salida el encargo ocupa un turno para siempre y
    alguien baja a revisar un equipo que no tiene nada.
    """
    ticket = get_object_or_404(TicketMantenimiento, pk=ticket_id)

    if request.method != "POST":
        return redirect("mis_tickets_equipos")

    try:
        retirado = retirar_ticket(ticket, request.user)
    except ValueError as error:
        messages.error(request, str(error))
        return redirect("mis_tickets_equipos")

    messages.success(
        request,
        f"Su solicitud {retirado.numero_ticket} quedó retirada.",
    )

    return redirect("mis_tickets_equipos")


@exige_atender_tickets
@registrar_errores_vista("Error al digitar la solicitud en papel")
def ticket_papel(request):
    """Digita una solicitud que llego en papel o por telefono.

    Cuelga de la cola y no de la zona del solicitante porque quien la usa es
    quien recibe el papel: el solicitante no tiene usuario, y es quien digita
    el que elige a la persona que lo hara. Al guardar vuelve a la cola, donde
    el encargo ya figura con su numero en la misma serie que los digitales.

    La categoria sin area responsable ya la frena el formulario; el
    `ValueError` del servicio queda como segunda red, para que ninguna de las
    dos rutas llegue a la base con el area vacia.
    """
    formulario = TicketDePapelForm(request.POST or None, usuario=request.user)

    if request.method == "POST" and formulario.is_valid():
        datos = formulario.cleaned_data

        try:
            with transaction.atomic():
                apartar_equipo_sin_encargo(datos.get("dispositivo"))
                ticket = crear_ticket_de_papel(
                    request.user,
                    datos["solicitado_por"],
                    datos["fecha_solicitud"],
                    datos["asignado_a"],
                    dispositivo=datos.get("dispositivo"),
                    equipo_descrito=datos.get("equipo_descrito", ""),
                    ficha_o_inventario=datos.get("ficha_o_inventario", ""),
                    problema=datos["problema"],
                )
        except ValueError as error:
            formulario.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"La solicitud de {ticket.solicitado_por} quedó pedida con el "
                f"número {ticket.numero_ticket}.",
            )
            return redirect("cola_tickets_equipos")

    return render(
        request,
        "equipos/ticket_papel_equipos.html",
        {"formulario": formulario},
    )


ETIQUETAS_DE_PERIODO = {
    "dia": "Día",
    "semana": "Semana",
    "mes": "Mes",
    "trimestre": "Trimestre",
    "semestre": "Semestre",
    "anio": "Año",
}


def _fecha_o_none(texto):
    try:
        return datetime.date.fromisoformat(texto) if texto else None
    except ValueError:
        return None


def _entero_o_none(texto):
    try:
        return int(texto) if texto not in (None, "") else None
    except ValueError:
        return None


@exige_atender_tickets
@registrar_errores_vista("Error al abrir el reporte de encargos")
def reporte_tickets(request):
    """Cuantos encargos hubo por periodo, dentro de lo que el usuario ve.

    Sin fechas muestra lo que va del anio: la ventana abierta de toda la
    historia seria la pagina mas lenta del modulo con el tiempo. Un periodo
    sin encargos es una respuesta normal y se muestra en cero. Un valor de
    filtro que no se entiende se ignora en vez de romper la pantalla.
    """
    hoy = timezone.localdate()
    periodo = request.GET.get("periodo")
    if periodo not in PERIODOS:
        periodo = "mes"

    desde = _fecha_o_none(request.GET.get("desde")) or hoy.replace(month=1, day=1)
    hasta = _fecha_o_none(request.GET.get("hasta")) or hoy

    # El selector de area solo ofrece la suya: un reporte del area de otro no
    # se puede pedir ni por error ni escribiendo el id en la direccion.
    visibles = areas_de_encargos(request.user)
    areas = Unidad.objects.filter(nombre_unidad__in=visibles)

    area = areas.filter(pk=_entero_o_none(request.GET.get("area"))).first()
    criticidad = _entero_o_none(request.GET.get("criticidad"))
    if criticidad is not None and criticidad not in (
        SIN_CRITICIDAD,
        *CriticidadDispositivo.values,
    ):
        criticidad = None
    estado = _entero_o_none(request.GET.get("estado"))
    if estado not in EstadoTicket.values:
        estado = None

    cortes = dict(
        desde=desde,
        hasta=hasta,
        area=area,
        criticidad=criticidad,
        estado=estado,
        visibles=visibles,
    )

    return render(
        request,
        "equipos/reporte_tickets_equipos.html",
        {
            "filas": contar_tickets(periodo, **cortes),
            "resumen": resumen_tickets(**cortes),
            "periodo": periodo,
            "periodos": [(p, ETIQUETAS_DE_PERIODO[p]) for p in PERIODOS],
            "desde": desde,
            "hasta": hasta,
            "areas": areas.order_by("nombre_unidad"),
            "area_elegida": area,
            "criticidades": CriticidadDispositivo.choices,
            "criticidad_elegida": criticidad,
            "sin_criticidad": SIN_CRITICIDAD,
            "estados": EstadoTicket.choices,
            "estado_elegido": estado,
        },
    )


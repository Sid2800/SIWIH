# La zona del solicitante: los equipos que alguien tiene a cargo, los encargos
# que ha pedido y el formulario con que los pide.
#
# Es una puerta aparte y no una version recortada del inventario. Un auxiliar
# que entra a reportar una computadora rota no ve -ni puede llegar a- el
# inventario del hospital: estas vistas piden `exige_pedir_ayuda`, que solo
# comprueba que haya iniciado sesion, y por eso no pueden mostrar nada que el
# permiso del modulo protege.


from django.contrib import messages
from django.shortcuts import redirect, render

from .decorators import exige_pedir_ayuda
from .forms import PedirAyudaForm
from .models import EstadoTicket, TicketMantenimiento
from .services.ticket_service import crear_ticket, equipos_a_cargo_de, turno_de
from .view_helpers import registrar_errores_vista


@exige_pedir_ayuda
@registrar_errores_vista("Error al abrir los equipos a cargo")
def mis_equipos(request):
    """Los equipos por los que responde quien entra, y solo esos.

    Es la pantalla con que arranca todo: la gente reconoce su aparato antes de
    saber como se llama la falla. No lleva enlace a la ficha del inventario
    porque quien entra aqui no tiene permiso para abrirla; de cada equipo se
    muestra lo que sirve para reconocerlo y el boton de pedir ayuda.
    """
    return render(
        request,
        "equipos/mis_equipos_equipos.html",
        {"equipos": equipos_a_cargo_de(request.user)},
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
    # viaja tambien en el ticket para poder escribirlo en su propia fila.
    for ticket in tickets:
        ticket.turno = turnos.get(ticket.pk)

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
        ticket = crear_ticket(
            request.user,
            dispositivo=datos.get("dispositivo"),
            equipo_descrito=datos.get("equipo_descrito", ""),
            ficha_o_inventario=datos.get("ficha_o_inventario", ""),
            area_destino=datos.get("area_destino"),
            asignado_a=datos["asignado_a"],
            problema=datos["problema"],
        )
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

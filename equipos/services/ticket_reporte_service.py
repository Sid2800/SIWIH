# Conteo de encargos por periodo: la razon de que el correlativo reinicie cada
# anio es que el departamento pueda rendir cuentas de su carga de trabajo por
# dia, semana, mes, trimestre, semestre y anio.
#
# Se cuenta por `fecha_solicitud`, no por `fecha_creado`: es la fecha que
# muestran la lista, el detalle y el papel, de modo que un encargo nunca cae
# en un periodo distinto del que se ve en pantalla. Cuando una solicitud en
# papel se digita dias despues, cuenta el dia en que se pidio la ayuda, que es
# el dia en que el trabajo existio para el solicitante. Tampoco se cuenta por
# el correlativo: reinicia cada enero y no dice nada de fechas.
#
# Todo el conteo ocurre en la base con `Count`. La tabla de movimientos nunca
# se une: un encargo con diez lineas de bitacora debe contar una vez.

from django.db.models import Count
from django.db.models.fields import DateField
from django.db.models.functions import (
    TruncDay,
    TruncMonth,
    TruncQuarter,
    TruncWeek,
    TruncYear,
)

from equipos.models import (
    CriticidadDispositivo,
    EstadoTicket,
    TicketMantenimiento,
)

PERIODOS = ("dia", "semana", "mes", "trimestre", "semestre", "anio")

# Valor del filtro de criticidad para pedir los encargos todavia sin
# clasificar. Es real y comun (nadie los clasifica hasta aceptarlos); sin un
# valor propio el filtro los dejaria fuera de toda consulta.
SIN_CRITICIDAD = 0

_TRUNC = {
    "dia": TruncDay,
    "semana": TruncWeek,
    "mes": TruncMonth,
    # El semestre se arma sobre el trimestre: Django no tiene Trunc propio.
    "trimestre": TruncQuarter,
    "semestre": TruncQuarter,
    "anio": TruncYear,
}


def _filtrar(desde, hasta, area, criticidad, estado, visibles):
    """Los encargos que entran al reporte; todos los cortes comparten esto.

    Los desgloses y la serie por periodo pasan por aqui, de modo que no pueden
    discrepar en el total del mismo periodo. `visibles` son las areas que puede
    ver quien pide el reporte. None es "sin limite" y una lista, aunque sea
    vacia, es un limite; por eso se compara con None y no se pregunta por su
    valor de verdad. Ninguna pantalla pasa None -`areas_visibles` ya no
    exime a nadie-, pero se conserva para quien llame al servicio desde un
    comando o una prueba y quiera el total del hospital. Se aplica ademas del
    filtro por area, no en su lugar: pedir el area de otro da cero y no la
    suya.
    """
    tickets = TicketMantenimiento.objects.all()

    if visibles is not None:
        tickets = tickets.filter(area_destino__nombre_unidad__in=visibles)
    if desde:
        tickets = tickets.filter(fecha_solicitud__gte=desde)
    if hasta:
        tickets = tickets.filter(fecha_solicitud__lte=hasta)
    if area is not None:
        tickets = tickets.filter(area_destino=area)
    if criticidad == SIN_CRITICIDAD:
        tickets = tickets.filter(criticidad__isnull=True)
    elif criticidad is not None:
        tickets = tickets.filter(criticidad=criticidad)
    if estado is not None:
        tickets = tickets.filter(estado=estado)

    return tickets


def _inicio_de_semestre(fecha):
    """Primer dia del semestre de una fecha ya truncada al trimestre."""
    return fecha.replace(month=1 if fecha.month <= 6 else 7, day=1)


def contar_tickets(
    periodo,
    desde=None,
    hasta=None,
    area=None,
    criticidad=None,
    estado=None,
    visibles=None,
):
    """Encargos por periodo: [{"periodo": date, "total": int}], del mas antiguo.

    `periodo` es la fecha en que empieza el periodo (el lunes de la semana, el
    1 del mes, del trimestre, del semestre o del anio). Solo salen los periodos
    con encargos: rellenar los vacios depende de la ventana que muestre cada
    pantalla, y esta funcion no la conoce.
    """
    if periodo not in PERIODOS:
        raise ValueError(f"Periodo desconocido: {periodo!r}")

    filas = (
        _filtrar(desde, hasta, area, criticidad, estado, visibles)
        .annotate(
            _inicio=_TRUNC[periodo]("fecha_solicitud", output_field=DateField())
        )
        .values("_inicio")
        .annotate(total=Count("pk"))
        .order_by("_inicio")
    )

    if periodo != "semestre":
        return [{"periodo": f["_inicio"], "total": f["total"]} for f in filas]

    # Dos trimestres por semestre como maximo y una fila por trimestre: lo
    # que se junta aqui son sumas ya hechas por la base, no encargos.
    semestres = {}
    for fila in filas:
        inicio = _inicio_de_semestre(fila["_inicio"])
        semestres[inicio] = semestres.get(inicio, 0) + fila["total"]

    return [{"periodo": p, "total": t} for p, t in sorted(semestres.items())]


def _desglose(tickets, campo, etiqueta_de):
    """Cuenta por un campo; el nulo sale como una fila mas, no se descarta."""
    filas = tickets.values(campo).annotate(total=Count("pk")).order_by(campo)
    return [{"nombre": etiqueta_de(f[campo]), "total": f["total"]} for f in filas]


def resumen_tickets(
    desde=None, hasta=None, area=None, criticidad=None, estado=None, visibles=None
):
    """Total del periodo y su reparto por estado, area y criticidad.

    Cada reparto suma el total: los encargos sin criticidad salen como "Sin
    clasificar" en vez de quedar fuera, que es como un reporte pierde justo
    los que nadie ha mirado.

    Por lo mismo hay un reparto por objeto. Los trabajos que no son de ningun
    aparato -cableado, una puerta, cielo falso- ya cuentan en el total y en
    los demas repartos, pero mezclados con las averias no se pueden medir: el
    area de mantenimiento dedica a eso una parte de su tiempo y sin esta fila
    no hay forma de decir cuanta.
    """
    tickets = _filtrar(desde, hasta, area, criticidad, estado, visibles)

    return {
        "total": tickets.count(),
        "por_estado": _desglose(
            tickets, "estado", lambda v: EstadoTicket(v).label
        ),
        "por_area": _desglose(
            tickets, "area_destino__nombre_unidad", lambda v: v
        ),
        "por_objeto": _desglose(
            tickets,
            "sin_equipo",
            lambda v: "Trabajo sin equipo" if v else "Equipos",
        ),
        "por_criticidad": _desglose(
            tickets,
            "criticidad",
            lambda v: "Sin clasificar" if v is None else CriticidadDispositivo(v).label,
        ),
    }

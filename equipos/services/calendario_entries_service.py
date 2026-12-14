"""Las visitas de mantenimiento vistas como entradas de TimeGrid.

TimeGrid es la libreria de calendario que ya usa el sistema y no se toca, asi
que aqui se adapta el modulo a lo que ella acepta, no al reves. Tres de sus
reglas condicionan todo lo de abajo:

- Dos entradas que se traslapan lanzan un error y el calendario no pinta. Como
  un dia puede llevar quince equipos, cada visita recibe su propio hueco de
  10 minutos dentro del dia. La hora no significa nada: es solo la manera de
  que quepan todas.
- Titulo, subtitulo y descripcion se vuelcan con innerHTML. Lo que escribe
  una persona (codigo, tipo) se escapa aqui.
- El tooltip lo compone la libreria con titulo, subtitulo, fechas y
  descripcion, y descarta el que se le pase. Lo que debe verse al pasar el
  raton va, por tanto, en la descripcion.
"""

from datetime import datetime, time, timedelta

from django.urls import reverse
from django.utils.html import escape

from ..models import EstadoVisitaPreventiva
from .calendario_service import calendario_de

# Colores por situacion. Lo arrastrado es rojo y nada mas lo usa: debe poder
# distinguirse de un vistazo, porque arrastrar no borra el incumplimiento.
COLOR_AL_DIA = "#1565c0"
COLOR_ARRASTRADA = "#c62828"
COLOR_REALIZADA = "#2e7d32"
COLOR_OMITIDA = "#757575"
COLOR_TEXTO = "#ffffff"

# La ventana horaria es la misma con que calendarioMantenimiento.js crea la
# rejilla (startHour 7, endHour 17). Un hueco fuera de ella cuenta como
# colocado pero no se ve, y nunca llegaria a la lista de "sin lugar".
_HORA_INICIO = 7
_HORA_FIN = 17
_PRIMER_HUECO = time(_HORA_INICIO, 0)
_MINUTOS_POR_HUECO = 10
_HUECOS_POR_DIA = (_HORA_FIN - _HORA_INICIO) * 60 // _MINUTOS_POR_HUECO


def _formato(momento):
    return momento.strftime("%Y-%m-%dT%H:%M:%S")


def _nombre_equipo(dispositivo):
    return f"{dispositivo.tipo.nombre} {dispositivo.codigo}"


def _entrada(visita, hueco):
    dispositivo = visita.plan.dispositivo
    equipo = _nombre_equipo(dispositivo)
    arrastrada = visita.esta_atrasada

    inicio = datetime.combine(visita.fecha_programada, _PRIMER_HUECO) + timedelta(
        minutes=hueco * _MINUTOS_POR_HUECO
    )
    fin = inicio + timedelta(minutes=_MINUTOS_POR_HUECO)

    if arrastrada:
        dias = visita.dias_arrastrada
        origen = visita.fecha_original.strftime("%d/%m/%Y")
        plural = "dia" if dias == 1 else "dias"
        # El titulo es lo unico que la vista de mes escribe en la celda: si el
        # atraso no va aqui, en el mes una arrastrada se ve como cualquiera.
        titulo = f"Atrasada {dias}d · {equipo}"
        subtitulo = f"Desde {origen}, {dias} {plural}"
        descripcion = (
            f"Debia hacerse el {origen} y sigue pendiente ({dias} {plural})."
        )
        color = COLOR_ARRASTRADA
        icono = "triangle"
    else:
        titulo = equipo
        subtitulo = visita.get_estado_display()
        descripcion = visita.get_estado_display()
        icono = None
        color = {
            EstadoVisitaPreventiva.REALIZADA: COLOR_REALIZADA,
            EstadoVisitaPreventiva.OMITIDA: COLOR_OMITIDA,
        }.get(visita.estado, COLOR_AL_DIA)

    return {
        "id": visita.pk,
        "title": escape(titulo),
        "subtitle": escape(subtitulo),
        "description": escape(descripcion),
        "start": _formato(inicio),
        "end": _formato(fin),
        "color": color,
        "borderColor": color,
        "textColor": COLOR_TEXTO,
        "icon": icono,
        "iconColor": COLOR_TEXTO if icono else None,
        "data": _datos(visita, equipo),
    }


def _datos(visita, equipo):
    """Lo que la lista de pendientes necesita, haya o no hueco en la rejilla."""
    dispositivo = visita.plan.dispositivo
    return {
        "visita": visita.pk,
        # Sin escapar: lo usa el JavaScript con textContent, que no
        # interpreta HTML. Escapado se veria &amp; en pantalla.
        "equipo": equipo,
        "dispositivo": dispositivo.pk,
        "estado": visita.estado,
        "pendiente": visita.esta_pendiente,
        "fecha_programada": visita.fecha_programada.isoformat(),
        "fecha_original": (
            visita.fecha_original.isoformat() if visita.fecha_original else None
        ),
        "dias_arrastrada": visita.dias_arrastrada,
        "url_realizar": (
            reverse("realizar_visita_equipos", args=[visita.pk])
            if visita.esta_pendiente
            else None
        ),
        "url_equipo": reverse("detalle_dispositivo_equipos", args=[dispositivo.pk]),
    }


def entradas_del_calendario(responsable, desde, hasta, areas=None):
    """Devuelve (entradas, sin_lugar) de una persona entre dos fechas.

    `sin_lugar` es la lista de `data` de las visitas pendientes que no caben
    en la rejilla.

    `areas` se pasa tal cual a calendario_de, que ya decide el aislamiento:
    None no filtra y una tupla vacia no deja pasar nada. Esas visitas no
    son entradas, pero se devuelven para que la lista de pendientes las muestre:
    una visita escondida es trabajo que nadie ve.
    """
    entradas = []
    sin_lugar = []

    for dia in calendario_de(
        responsable, desde, hasta, solo_pendientes=False, areas=areas
    ):
        # Lo arrastrado primero: en la vista de mes la celda recorta las
        # entradas sobrantes y lo vencido no debe ser lo que se recorte.
        ordenadas = sorted(
            dia.visitas,
            key=lambda v: (not v.esta_atrasada, v.fecha_original or v.fecha_programada),
        )

        for hueco, visita in enumerate(ordenadas):
            if hueco >= _HUECOS_POR_DIA:
                # Las ya realizadas u omitidas no hay que accionarlas.
                if visita.esta_pendiente:
                    sin_lugar.append(
                        _datos(visita, _nombre_equipo(visita.plan.dispositivo))
                    )
                continue
            entradas.append(_entrada(visita, hueco))

    return entradas, sin_lugar

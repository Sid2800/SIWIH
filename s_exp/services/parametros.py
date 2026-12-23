"""Lectura segura de lo que manda el navegador a las tablas."""

# Ninguna pantalla ofrece ver más de cien filas. Sin este techo, un parámetro
# escrito a mano en la dirección descarga la base completa en una petición.
MAXIMO_DE_FILAS = 100


def entero(valor, por_defecto=0):
    """El número recibido, o `por_defecto` si no es un número."""
    try:
        return int(valor)
    except (TypeError, ValueError):
        return por_defecto


def parametros_tabla(request, filas=10):
    """(draw, start, length) de DataTables, ya acotados."""
    return (
        entero(request.GET.get("draw")),
        max(0, entero(request.GET.get("start"))),
        min(max(1, entero(request.GET.get("length"), filas)), MAXIMO_DE_FILAS),
    )

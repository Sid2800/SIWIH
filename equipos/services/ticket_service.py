"""Reglas de los tickets de mantenimiento y soporte.

Por ahora solo el ruteo: a que area va un encargo segun el equipo. Las
transiciones, la numeracion y el enganche a la orden de trabajo llegan en las
tareas siguientes de este mismo modulo.
"""

# Correspondencia que siembra la migracion 0048. Es solo el punto de partida:
# la verdad vive en `CategoriaEquipo.area_responsable`, que se corrige desde el
# catalogo sin tocar codigo.
AREA_POR_CATEGORIA = {
    "INFORMATICA": "SOPORTE TECNOLOGICO",
    "MEDICO": "BIOMEDICO",
    "ELECTRICO": "MANTENIMIENTO",
    "INDUSTRIAL": "MANTENIMIENTO",
    "INFRAESTRUCTURA": "MANTENIMIENTO",
    "MOBILIARIO CLINICO": "MANTENIMIENTO",
}

AREAS_DE_MANTENIMIENTO = tuple(dict.fromkeys(AREA_POR_CATEGORIA.values()))


def area_que_atiende(dispositivo):
    """Unidad que da servicio al equipo, o None si nadie lo ha definido.

    Es un dato y no un if por categoria: quien pide ayuda nunca debe saber
    quien arregla que, y cuando alguien agregue una categoria nueva al
    catalogo el ruteo se le configura ahi, no en el codigo. None significa
    "categoria sin clasificar": quien llama debe avisarlo en vez de crear un
    ticket que ningun area veria.
    """
    categoria = getattr(dispositivo.tipo, "categoria", None)
    if categoria is None:
        return None
    return categoria.area_responsable

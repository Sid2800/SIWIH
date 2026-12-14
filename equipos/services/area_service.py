"""Area de trabajo del usuario dentro del modulo de equipos.

El area no se guarda en ningun campo propio: es la unidad del usuario en
`PerfilUnidad`, siempre que sea una de las tres que hacen mantenimiento. Aqui
solo se responde "a que area pertenece"; que puede hacer cada quien sigue en
`permisos.py`, y el area no concede nada.

La agrupacion de areas que comparten numeracion de ordenes vive solo en
`GRUPOS_DE_NUMERACION`, porque no esta cerrada y asi se cambia en un sitio.
"""

from usuario.models import PerfilUnidad

AREAS_DE_MANTENIMIENTO = ("SOPORTE TECNOLOGICO", "BIOMEDICO", "MANTENIMIENTO")

#: Nombre del grupo -> areas que numeran juntas. Las areas que no aparezcan
#: aqui llevan numeracion propia, con su nombre como grupo.
GRUPOS_DE_NUMERACION = {
    "SERVICIOS GENERALES": ("BIOMEDICO", "MANTENIMIENTO"),
}


def area_de(user):
    """Nombre de la unidad del usuario si es un area de mantenimiento.

    El modelo permite varios perfiles por usuario. Se ordena por nombre de
    unidad para que la eleccion no dependa del orden en que los devuelva la
    base. Sin perfil, o con perfiles solo en unidades ajenas, devuelve None:
    quien no tiene area ve una cola vacia, no toda la cola.
    """
    nombres = (
        PerfilUnidad.objects.filter(
            usuario=user,
            servicio_unidad__nombre_unidad__in=AREAS_DE_MANTENIMIENTO,
        )
        .order_by("servicio_unidad__nombre_unidad")
        .values_list("servicio_unidad__nombre_unidad", flat=True)
    )
    return nombres.first()


def grupo_de(area):
    """Grupo de numeracion del area; el area misma si no esta agrupada."""
    if area is None:
        return None
    for grupo, miembros in GRUPOS_DE_NUMERACION.items():
        if area in miembros:
            return grupo
    return area


def areas_hermanas(user):
    """Todas las areas que numeran junto con la del usuario; vacio si no tiene."""
    area = area_de(user)
    if area is None:
        return ()
    return GRUPOS_DE_NUMERACION.get(grupo_de(area), (area,))

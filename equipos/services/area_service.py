"""Area de trabajo del usuario dentro del modulo de equipos.

El area no se guarda en ningun campo propio: es la unidad del usuario en
`PerfilUnidad`, siempre que sea una de las tres que hacen mantenimiento. Aqui
solo se responde "a que area pertenece"; que puede hacer cada quien sigue en
`permisos.py`, y el area no concede nada.

La agrupacion de areas que comparten numeracion de ordenes vive solo en
`GRUPOS_DE_NUMERACION`, porque no esta cerrada y asi se cambia en un sitio.
"""

from servicio.models import Unidad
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

    Un usuario anonimo tampoco tiene area: se descarta aqui para que ningun
    llamador tenga que acordarse, y la regla siga en un solo modulo.
    """
    if user is None or not user.is_authenticated:
        return None

    nombres = (
        PerfilUnidad.objects.filter(
            usuario=user,
            servicio_unidad__nombre_unidad__in=AREAS_DE_MANTENIMIENTO,
        )
        .order_by("servicio_unidad__nombre_unidad")
        .values_list("servicio_unidad__nombre_unidad", flat=True)
    )
    return nombres.first()


def unidad_de(user):
    """La `Unidad` del area del usuario, o None si no tiene area.

    `area_de` devuelve el nombre; quien necesita guardar el area en una llave
    foranea (el alta del equipo) la pide aqui, para que la regla de cual es
    el area siga en un solo modulo.
    """
    nombre = area_de(user)
    if nombre is None:
        return None
    return Unidad.objects.filter(nombre_unidad=nombre).order_by("pk").first()


def usuarios_en_areas(areas):
    """Ids de los usuarios con perfil en alguna de las areas dadas.

    Sirve para acotar el selector de responsables del calendario. Se mira el
    perfil y no `area_de` usuario por usuario para no hacer una consulta por
    persona; el filtro real de lo que se ve sigue siendo el area del equipo.
    """
    return PerfilUnidad.objects.filter(
        servicio_unidad__nombre_unidad__in=areas
    ).values_list("usuario_id", flat=True)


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

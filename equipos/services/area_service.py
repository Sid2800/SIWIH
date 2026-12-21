"""Area de trabajo del usuario dentro del modulo de equipos.

El area no se guarda en ningun campo propio: es la unidad de la ficha de
personal del usuario en RRHH, siempre que sea una de las tres que hacen
mantenimiento. Aqui solo se responde "a que area pertenece"; que puede hacer
cada quien sigue en `permisos.py`, y el area no concede nada.

Las tres areas estan separadas: cada una ve y numera solo lo suyo. No hay
agrupacion, y por eso `areas_del_usuario` nunca devuelve mas de un area.
"""

from django.db.models import Q

from core.constants.choices_constants import EstadoRegistro
from rrhh.models import Empleado
from servicio.models import Unidad
from usuario.models import PerfilUnidad

AREAS_DE_MANTENIMIENTO = ("SOPORTE TECNOLOGICO", "BIOMEDICO", "MANTENIMIENTO")

#: Prefijo del area en el numero del encargo. Cada area numera por su cuenta,
#: asi que el numero tiene que decir de cual es: dos encargos distintos pueden
#: llevar el mismo correlativo si son de areas distintas.
PREFIJO_POR_AREA = {
    "SOPORTE TECNOLOGICO": "ST",
    "MANTENIMIENTO": "M",
    "BIOMEDICO": "B",
}


def prefijo_de_area(nombre):
    """Las dos o tres letras del area en el numero del encargo.

    Un area que nadie puso en el mapa no rompe la numeracion: se queda sin
    prefijo y sus encargos salen como TK-2026-0001. Es preferible a reventar
    el alta, porque el area la administra el hospital y puede aparecer una
    que este codigo no conoce.
    """
    return PREFIJO_POR_AREA.get(nombre or "", "")


def areas_de(user):
    """Nombres de las areas de mantenimiento a las que pertenece el usuario.

    A que area pertenece alguien lo dice RRHH: la unidad de su ficha de
    personal, clinico o no. Es la misma fuente que usa `usuarios_en_areas`
    para armar la lista de a quien se le puede encargar algo, y tiene que
    serlo: cuando las dos mitades de esa pregunta leen tablas distintas, el
    sistema ofrece a una persona como responsable y acto seguido le niega el
    area, de modo que ve su cola vacia y no puede reasignar nada.

    El perfil de unidad se sigue contando, unido a lo anterior, por lo mismo
    que en `usuarios_en_areas`: quitarlo dejaria fuera a quien hoy tiene area
    por esa via y no por ficha.

    Solo personal activo. Un usuario anonimo no tiene area: se descarta aqui
    para que ningun llamador tenga que acordarse.
    """
    if user is None or not user.is_authenticated:
        return ()

    filas = Empleado.objects.filter(
        usuario=user, estado=EstadoRegistro.ACTIVO
    ).values_list(
        "personal_no_clinico__servicio_unidad__nombre_unidad",
        "personal_salud_empleado__servicio_unidad__nombre_unidad",
    )

    nombres = {
        nombre
        for fila in filas
        for nombre in fila
        if nombre in AREAS_DE_MANTENIMIENTO
    }

    nombres.update(
        PerfilUnidad.objects.filter(
            usuario=user,
            servicio_unidad__nombre_unidad__in=AREAS_DE_MANTENIMIENTO,
        ).values_list("servicio_unidad__nombre_unidad", flat=True)
    )

    return tuple(sorted(nombres))


def area_de(user):
    """El area del usuario, o None si no tiene ninguna.

    Se ordena por nombre para que, en el caso raro de alguien con ficha en
    dos areas, la eleccion no dependa del orden en que lo devuelva la base.
    Sin area devuelve None: quien no tiene area ve una cola vacia, no toda la
    cola.
    """
    areas = areas_de(user)
    return areas[0] if areas else None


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
    """Ids de los usuarios que pertenecen a alguna de las areas dadas.

    A que area pertenece alguien lo dice RRHH: la unidad de su ficha de
    personal, clinico o no. Esa es la tabla donde el hospital registra a su
    gente, y donde el administrador la mueve de un area a otra; mirar solo
    `PerfilUnidad` dejaba vacias las tres areas de mantenimiento aunque el
    personal estuviera dado de alta, y con ellas los selectores de
    responsable.

    El perfil se sigue contando, unido a lo anterior: es como se resolvia
    antes, y quitarlo sacaria de los selectores a quien hoy aparece por esa
    via sin tener ficha en la unidad.

    Solo personal activo y con usuario: a quien no puede iniciar sesion no se
    le puede dirigir un encargo.

    Devuelve un conjunto de ids y no una consulta porque sale de tres tablas.
    Quien pregunte por una persona concreta usa `in`.
    """
    de_rrhh = Empleado.objects.filter(
        Q(personal_no_clinico__servicio_unidad__nombre_unidad__in=areas)
        | Q(personal_salud_empleado__servicio_unidad__nombre_unidad__in=areas),
        estado=EstadoRegistro.ACTIVO,
        usuario__isnull=False,
    ).values_list("usuario_id", flat=True)

    del_perfil = PerfilUnidad.objects.filter(
        servicio_unidad__nombre_unidad__in=areas
    ).values_list("usuario_id", flat=True)

    return set(de_rrhh) | set(del_perfil)


def areas_del_usuario(user):
    """Las areas cuyo trabajo es del usuario. Una, o ninguna.

    Devuelve una tupla y no un nombre suelto porque todos los llamadores
    filtran con `in`, y porque antes dos areas compartian cola: si alguna vez
    vuelven a compartirla, el cambio queda aqui y no en cada filtro.
    """
    area = area_de(user)
    return () if area is None else (area,)

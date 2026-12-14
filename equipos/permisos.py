"""Fuente unica de los permisos del modulo de Equipos.

Todo lo que decida si alguien puede hacer algo con el inventario pasa por
aqui: las vistas, los decoradores y los filtros de plantilla. Duplicar la
regla en el template es como acaba ocurriendo que un boton se oculta pero la
URL escrita a mano sigue funcionando.

El modelo de autorizacion es el del resto del sistema: rol mas unidad, via
PerfilUnidad. La unidad es EQ, que no es un area fisica del hospital sino el
grupo de quienes mantienen los equipos.

is_staff no concede acceso: abre el admin de Django, que es otra cosa. Solo
cuentan el rol con su unidad y ser superusuario.
"""

from core.constants import permisos as constantes
from usuario.permisos import verificar_permisos_usuario

from .services.area_service import areas_hermanas, usuarios_en_areas

# Quien ve el trabajo de todas las areas. El area no concede permisos: esto
# no abre el modulo a nadie, solo dice a quien no se le acota la cola.
ROLES_QUE_VEN_TODAS_LAS_AREAS = ["admin"]


def _tiene(user, roles, unidades):
    # verificar_permisos_usuario ya resuelve superusuario y alcance GLOBAL:
    # un admin o un directivo global pasan sin pertenecer a EQ, mientras que
    # a un digitador se le exige la unidad.
    if not user or not user.is_authenticated:
        return False

    return verificar_permisos_usuario(user, roles, unidades)


def puede_visualizar_equipos(user):
    """Consultar el inventario sin modificarlo.

    Es el permiso de entrada al modulo y el techo del directivo: listado,
    busqueda, detalle, fotografias, QR y ficha de activo fijo.
    """
    return _tiene(
        user,
        constantes.EQUIPOS_VISUALIZACION_ROLES,
        constantes.EQUIPOS_VISUALIZACION_UNIDADES,
    )


def puede_editar_equipos(user):
    """Registrar y editar equipos, y subir sus fotografias."""
    return _tiene(
        user,
        constantes.EQUIPOS_EDICION_ROLES,
        constantes.EQUIPOS_EDICION_UNIDADES,
    )


def puede_administrar_catalogos_equipos(user):
    """Mantener los catalogos de tipos, marcas y modelos."""
    return _tiene(
        user,
        constantes.EQUIPOS_CATALOGO_ROLES,
        constantes.EQUIPOS_CATALOGO_UNIDADES,
    )


def puede_dar_baja_equipos(user):
    """Tramitar la baja de un equipo.

    Va aparte de la edicion porque no tiene vuelta atras: crea el registro,
    deja el equipo dado de baja y bloquea su edicion para siempre.
    """
    return _tiene(
        user,
        constantes.EQUIPOS_BAJA_ROLES,
        constantes.EQUIPOS_BAJA_UNIDADES,
    )


def puede_gestionar_mantenimiento_equipos(user):
    """Programar preventivos y levantar ordenes de trabajo.

    Va aparte de la edicion del inventario porque es otro oficio. Quien da de
    alta un aparato nuevo no es necesariamente quien lo repara, y al tecnico
    de taller no hace falta concederle el alta de equipos para que cierre sus
    ordenes.
    """
    return _tiene(
        user,
        constantes.EQUIPOS_MANTENIMIENTO_ROLES,
        constantes.EQUIPOS_MANTENIMIENTO_UNIDADES,
    )


def puede_usar_formularios_equipos(user):
    """Permiso de los buscadores que alimentan los formularios.

    Los Select2 de tipo, marca, modelo, procedencia y empleado los usan tanto
    el alta como la edicion, asi que basta con cualquiera de las dos
    capacidades. Se resuelve aqui para que las vistas no repitan la disyuncion.
    """
    return (
        puede_editar_equipos(user)
        or puede_administrar_catalogos_equipos(user)
        or puede_gestionar_mantenimiento_equipos(user)
    )


def puede_ver_todas_las_areas(user):
    """Superusuario y rol admin ven y operan el trabajo de cualquier area."""
    return _tiene(
        user,
        ROLES_QUE_VEN_TODAS_LAS_AREAS,
        constantes.EQUIPOS_MANTENIMIENTO_UNIDADES,
    )


def areas_visibles(user):
    """Areas cuyo trabajo puede ver el usuario; None si puede ver todas.

    None y () significan cosas opuestas a proposito: None es "sin filtro" y
    solo lo recibe quien ve todas las areas, mientras que () es "ninguna" y es
    lo que recibe quien no tiene area, para que vea una cola vacia.
    """
    if puede_ver_todas_las_areas(user):
        return None

    return areas_hermanas(user)


def _area_es_de_su_grupo(user, area):
    """Decide si un equipo de esa area es trabajo del usuario.

    Es la unica comparacion de area contra grupo: la visita, el plan y el
    equipo la usan, para que no haya tres versiones de la misma regla. Un
    equipo sin area no es de nadie, y por eso solo lo toca quien ve todas las
    areas. Si no se tratara asi, el equipo sin area seria el hueco por donde
    cualquiera opera sobre cualquier cosa.
    """
    areas = areas_visibles(user)

    if areas is None:
        return True

    return area is not None and area.nombre_unidad in areas


def puede_actuar_sobre_visita(user, visita):
    """Mover, realizar u omitir una visita: solo las de su grupo de areas."""
    return _area_es_de_su_grupo(user, visita.plan.dispositivo.area)


def puede_actuar_sobre_plan(user, plan):
    """Activar, desactivar o corregir un plan: solo los de su grupo de areas.

    Tocar el plan reescribe todas las visitas futuras del equipo, asi que es
    actuar sobre ellas en bloque.
    """
    return _area_es_de_su_grupo(user, plan.dispositivo.area)


def puede_actuar_sobre_dispositivo(user, dispositivo):
    """Programar el mantenimiento de un equipo: solo los de su grupo de areas."""
    return _area_es_de_su_grupo(user, dispositivo.area)


def puede_ver_calendario_de(user, otro):
    """El calendario de otra persona: de su grupo de areas, o cualquiera si ve todas."""
    if otro.pk == user.pk or puede_ver_todas_las_areas(user):
        return True

    # Se pregunta lo mismo que usa el selector para armar su lista (perfil en
    # alguna area del grupo). Con area_de, quien tiene perfiles en dos areas
    # saldria en el desplegable y luego no se podria elegir.
    return (
        usuarios_en_areas(areas_hermanas(user)).filter(usuario_id=otro.pk).exists()
    )


def puede_actuar_sobre_orden(user, orden):
    """Abrir o tocar una orden: la de su grupo de areas, o la que abrio.

    Es la misma regla con que el listado decide que ordenes mostrar, para que
    nadie reciba un 403 sobre una orden que ve en su propia lista. La orden
    recien creada no tiene equipos y por tanto no tiene area; por eso quien la
    abrio entra, o quedaria fuera de la pantalla a la que se le redirige.
    """
    areas = areas_visibles(user)

    if areas is None:
        return True

    if orden.creado_por_id == user.pk:
        return True

    return orden.equipos.filter(
        dispositivo__area__nombre_unidad__in=areas
    ).exists()

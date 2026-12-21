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

from .services.area_service import areas_del_usuario, usuarios_en_areas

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


# Quien supervisa el inventario de las tres areas. El area no concede
# permisos: esto no abre el modulo a nadie, solo dice a quien no se le acota
# el inventario. No alcanza a los encargos: ver `areas_de_encargos`.
ROLES_QUE_VEN_TODAS_LAS_AREAS = ["admin"]


def puede_ver_todas_las_areas(user):
    """Superusuario y rol admin supervisan el inventario de cualquier area.

    Es el permiso del inventario y del mantenimiento programado, no el de los
    encargos. Existe sobre todo por el equipo sin area: nadie mas puede
    programarlo, y sin esta salida un aparato al que nadie clasifico se
    queda sin mantenimiento para siempre, que es peor que el riesgo de que
    alguien vea de mas.
    """
    return _tiene(
        user,
        ROLES_QUE_VEN_TODAS_LAS_AREAS,
        constantes.EQUIPOS_MANTENIMIENTO_UNIDADES,
    )


def areas_visibles(user):
    """Areas cuyo inventario puede ver el usuario; None si puede ver todas.

    None y () significan cosas opuestas a proposito: None es "sin filtro" y
    solo lo recibe quien ve todas las areas, mientras que () es "ninguna" y es
    lo que recibe quien no tiene area.
    """
    if puede_ver_todas_las_areas(user):
        return None

    return areas_del_usuario(user)


def areas_de_encargos(user):
    """Areas cuyos encargos puede ver el usuario. La suya, y solo la suya.

    Aqui no hay excepcion ninguna, tampoco para el superusuario: lo que a un
    area le solicitan es asunto de esa area. Mientras la hubo, la unica
    cuenta desde la que se administra el sistema veia la cola de las tres y
    el aislamiento no se podia comprobar desde ninguna parte.

    Va aparte de `areas_visibles` y no la reemplaza porque las dos preguntas
    son distintas. El inventario conserva su salida para el supervisor por un
    motivo concreto -el equipo sin area, que si no no lo programa nadie- y
    ese motivo no se da en los encargos: un encargo siempre nace con area,
    asi que ninguno puede quedar sin dueno por no tenerla.

    Devuelve siempre una tupla, nunca None. Que no exista un valor que
    signifique "sin filtro" es lo que impide que un llamador se olvide.
    """
    return areas_del_usuario(user)


def _area_es_de_su_grupo(user, area):
    """Decide si un equipo de esa area es trabajo del usuario.

    Es la unica comparacion de area contra area: la visita, el plan y el
    equipo la usan, para que no haya tres versiones de la misma regla. Un
    equipo sin area no es de nadie, y por eso solo lo toca quien ve todas las
    areas. Si no se tratara asi, el equipo sin area seria el hueco por donde
    cualquiera opera sobre cualquier cosa; y si nadie pudiera tocarlo, seria
    un aparato sin mantenimiento posible.
    """
    areas = areas_visibles(user)

    if areas is None:
        return True

    return area is not None and area.nombre_unidad in areas


def puede_actuar_sobre_visita(user, visita):
    """Mover, realizar u omitir una visita: solo las de su area."""
    return _area_es_de_su_grupo(user, visita.plan.dispositivo.area)


def puede_actuar_sobre_plan(user, plan):
    """Activar, desactivar o corregir un plan: solo los de su area.

    Tocar el plan reescribe todas las visitas futuras del equipo, asi que es
    actuar sobre ellas en bloque.
    """
    return _area_es_de_su_grupo(user, plan.dispositivo.area)


def puede_actuar_sobre_dispositivo(user, dispositivo):
    """Programar el mantenimiento de un equipo: solo los de su area."""
    return _area_es_de_su_grupo(user, dispositivo.area)


def puede_ver_calendario_de(user, otro):
    """El calendario de otra persona: solo si es de su area."""
    if otro.pk == user.pk or puede_ver_todas_las_areas(user):
        return True

    # Se pregunta lo mismo que usa el selector para armar su lista
    # (pertenecer al area). Con area_de, quien pertenece a dos areas saldria
    # en el desplegable y luego no se podria elegir.
    return otro.pk in usuarios_en_areas(areas_del_usuario(user))


def puede_actuar_sobre_orden(user, orden):
    """Abrir o tocar una orden: la de su area, o la que abrio.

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


def puede_pedir_ayuda(user):
    """Entrar a la zona del solicitante: basta con haber iniciado sesion.

    No se pide rol, ni unidad, ni Empleado enlazado. Quien no tiene equipos a
    cargo entra igual y ve la zona vacia con el boton suelto, porque aun puede
    reportar un aparato que no esta registrado; negarle la entrada lo devuelve
    al telefono, que es lo que esta funcion existe para quitar. Esto tampoco
    abre el inventario: ese sigue detras de puede_visualizar_equipos.
    """
    return bool(user and user.is_authenticated)


def puede_atender_tickets(user):
    """Ver la cola de encargos y aceptarlos: es el oficio de mantenimiento.

    Es el mismo permiso que programar y levantar ordenes, con otro nombre para
    que las vistas de la cola no dependan del de mantenimiento y puedan
    separarse si algun dia dejan de coincidir.
    """
    return puede_gestionar_mantenimiento_equipos(user)


def puede_actuar_sobre_ticket(user, ticket):
    """Aceptar o trabajar un ticket: solo la persona a la que se le encargo.

    Quien lo pidio eligio a una persona; que otro lo acepte seria quitarle el
    encargo en silencio. Para eso esta la reasignacion, que deja linea en la
    bitacora. El anonimo se descarta antes de comparar ids: su pk es None y
    no debe poder igualar a nadie.
    """
    if not user or not user.is_authenticated:
        return False

    return ticket.asignado_a_id == user.pk


def puede_ver_el_ticket(user, ticket):
    """Abrir el encargo: quien puede actuar sobre el o quien puede reasignarlo.

    Es el mas holgado de los tres candados del ticket, y existe aparte en vez
    de ensanchar `puede_actuar_sobre_ticket` -que sigue siendo el de aceptar y
    rechazar- porque un permiso que quiere decir dos cosas acaba concediendo
    la mas holgada en toda ruta que lo lleve.

    Sin el, el companero del area ve el encargo en el bloque "de su area" y no
    puede abrirlo, de modo que tampoco puede reasignarlo: la valvula del
    diseno quedaria desactivada justo cuando hace falta, que es cuando la
    persona elegida no esta de turno.
    """
    return puede_actuar_sobre_ticket(user, ticket) or puede_reasignar_ticket(
        user, ticket
    )


def puede_reasignar_ticket(user, ticket):
    """Pasar el ticket a otra persona: cualquiera del area destino.

    Es la valvula del diseno: el solicitante elige a quien le pide ayuda, pero
    en mantenimiento rotan y la persona elegida puede no estar. Si solo el
    asignado pudiera moverlo, el ticket quedaria atascado justo cuando esa
    persona no esta. Se compara con el area destino del ticket y no con la del
    equipo, porque el equipo puede ser un texto libre sin area.
    """
    if not user or not user.is_authenticated:
        return False

    area = ticket.area_destino

    return area is not None and area.nombre_unidad in areas_de_encargos(user)

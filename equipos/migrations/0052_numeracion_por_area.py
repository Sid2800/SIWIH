"""Cada area numera sus encargos por su cuenta.

Antes habia una sola serie anual para las tres areas, de modo que el numero
de un encargo no decia de quien era. Ahora la serie es por area y anio, y el
numero lleva el prefijo del area: TK-ST-2026-0001.

Los encargos que ya existen se renumeran: se reparten en una serie por area,
respetando el orden en que se pidieron, y los contadores quedan apuntando al
ultimo de cada serie. Se renumera y no se deja conviviendo dos formatos
porque el numero es lo que la gente canta y apunta en un papel; dos reglas de
numeracion a la vez convierten cada busqueda en una pregunta sobre cuando se
creo el encargo.
"""

from django.conf import settings
from django.db import migrations, models


def renumerar_por_area(apps, schema_editor):
    """Reparte los encargos existentes en una serie por area y anio.

    El orden es el del correlativo viejo, que es el orden en que se pidieron:
    asi el encargo mas antiguo de cada area sigue siendo el de numero mas
    bajo. Se escribe con `update` fila por fila y no con `save` porque el
    modelo historico de una migracion no trae `full_clean`, y porque aqui no
    se valida nada: solo se reordena una numeracion.
    """
    Ticket = apps.get_model("equipos", "TicketMantenimiento")
    Correlativo = apps.get_model("equipos", "CorrelativoTicket")

    contadores = {}
    orden = Ticket.objects.order_by("anio", "correlativo", "pk").values_list(
        "pk", "anio", "area_destino__nombre_unidad"
    )
    for pk, anio, area in orden:
        clave = (anio, area or "")
        contadores[clave] = contadores.get(clave, 0) + 1
        Ticket.objects.filter(pk=pk).update(correlativo=contadores[clave])

    # Los contadores viejos eran por anio; ahora son por anio y area. Se
    # rehacen enteros en vez de corregirlos: entregar un numero ya usado
    # chocaria contra el constraint y el alta fallaria con un error crudo.
    Correlativo.objects.all().delete()
    Correlativo.objects.bulk_create([
        Correlativo(anio=anio, area=area, ultimo=ultimo)
        for (anio, area), ultimo in contadores.items()
    ])


def devolver_a_una_sola_serie(apps, schema_editor):
    """Vuelve a una serie anual unica, por si hay que deshacer esto."""
    Ticket = apps.get_model("equipos", "TicketMantenimiento")
    Correlativo = apps.get_model("equipos", "CorrelativoTicket")

    contadores = {}
    orden = Ticket.objects.order_by("anio", "pk").values_list("pk", "anio")
    for pk, anio in orden:
        contadores[anio] = contadores.get(anio, 0) + 1
        Ticket.objects.filter(pk=pk).update(correlativo=contadores[anio])

    Correlativo.objects.all().delete()
    Correlativo.objects.bulk_create([
        Correlativo(anio=anio, area="", ultimo=ultimo)
        for anio, ultimo in contadores.items()
    ])


class Migration(migrations.Migration):

    dependencies = [
        ('equipos', '0051_ticket_fecha_aceptado'),
        ('servicio', '0018_alter_cama_estado_alter_unidad_tipo'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='ticketmantenimiento',
            name='equipo_ticket_correlativo_unico',
        ),
        migrations.AddField(
            model_name='correlativoticket',
            name='area',
            field=models.CharField(default='', max_length=100),
        ),
        migrations.AlterField(
            model_name='correlativoticket',
            name='anio',
            field=models.PositiveIntegerField(),
        ),
        migrations.AddConstraint(
            model_name='correlativoticket',
            constraint=models.UniqueConstraint(fields=('anio', 'area'), name='equipo_correlativo_anio_area_unico'),
        ),
        # Va despues de reformar la tabla de contadores y antes de volver a
        # poner el constraint: el renumerado pasa por estados en que dos
        # encargos comparten numero, y con el constraint puesto no cabria.
        migrations.RunPython(renumerar_por_area, devolver_a_una_sola_serie),
        migrations.AddConstraint(
            model_name='ticketmantenimiento',
            constraint=models.UniqueConstraint(fields=('anio', 'area_destino', 'correlativo'), name='equipo_ticket_correlativo_unico'),
        ),
    ]

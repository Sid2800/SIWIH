"""El area del equipo deja de elegirse: se deriva de quien lo registra.

`Dispositivo.area_gestora` (llave a `AreaGestora`) se sustituye por
`Dispositivo.area` (llave a `servicio.Unidad`) y el modelo `AreaGestora`
desaparece. Todo va en un solo paso para que no quede un estado intermedio
con dos campos de area.

Los equipos existentes se enlazan por nombre: la `Unidad` cuyo
`nombre_unidad` coincide con el `AreaGestora.nombre` que tenian. Si no hay
unidad con ese nombre el area queda en nulo y la migracion lo imprime, porque
inventar una unidad aqui ensuciaria un modelo compartido por todo el sistema.

Es reversible: al volver atras se recrean las gestoras a partir del nombre de
la unidad, y los equipos sin area vuelven con INDEFINIDO, que es lo que la
columna obligatoria exigia antes.
"""

import django.db.models.deletion
from django.db import migrations, models


def enlazar_area_por_nombre(apps, schema_editor):
    Dispositivo = apps.get_model("equipos", "Dispositivo")
    Unidad = apps.get_model("servicio", "Unidad")

    sin_unidad = []
    for dispositivo in Dispositivo.objects.select_related("area_gestora"):
        nombre = dispositivo.area_gestora.nombre
        unidad = Unidad.objects.filter(nombre_unidad=nombre).first()
        if unidad is None:
            # El codigo es una propiedad del modelo real, no del historico.
            sin_unidad.append((f"DISP-{dispositivo.pk:05d}", nombre))
            continue
        dispositivo.area = unidad
        dispositivo.save(update_fields=["area"])

    for codigo, nombre in sin_unidad:
        print(
            f"\n  AVISO: {codigo} queda sin area: no hay una unidad "
            f"llamada {nombre!r}.",
            end="",
        )


def devolver_gestora_por_nombre(apps, schema_editor):
    Dispositivo = apps.get_model("equipos", "Dispositivo")
    AreaGestora = apps.get_model("equipos", "AreaGestora")

    indefinida, _ = AreaGestora.objects.get_or_create(
        nombre="INDEFINIDO", defaults={"activo": False}
    )
    for dispositivo in Dispositivo.objects.select_related("area"):
        if dispositivo.area_id:
            gestora, _ = AreaGestora.objects.get_or_create(
                nombre=dispositivo.area.nombre_unidad
            )
        else:
            gestora = indefinida
        dispositivo.area_gestora = gestora
        dispositivo.save(update_fields=["area_gestora"])


class Migration(migrations.Migration):

    dependencies = [
        ("equipos", "0045_mantenimiento_preventivo_y_ordenes"),
        ("servicio", "0018_alter_cama_estado_alter_unidad_tipo"),
    ]

    operations = [
        # Nulo mientras dura la migracion: al revertir, la columna se recrea
        # vacia y se rellena en el RunPython antes de volver a ser obligatoria.
        migrations.AlterField(
            model_name="dispositivo",
            name="area_gestora",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="dispositivos",
                to="equipos.areagestora",
            ),
        ),
        migrations.AddField(
            model_name="dispositivo",
            name="area",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="equipos_gestionados",
                to="servicio.unidad",
            ),
        ),
        migrations.RunPython(
            enlazar_area_por_nombre, devolver_gestora_por_nombre
        ),
        migrations.RemoveField(model_name="dispositivo", name="area_gestora"),
        migrations.DeleteModel(name="AreaGestora"),
    ]

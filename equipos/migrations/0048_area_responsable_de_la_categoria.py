"""El area que atiende cada categoria pasa a ser un dato del catalogo.

Se siembra por nombre de unidad. Si alguna unidad todavia no existe (la base
de pruebas se arma solo con migraciones) la categoria queda sin area, y el
ticket lo avisara en vez de adivinar.
"""

import django.db.models.deletion
from django.db import migrations, models


AREA_POR_CATEGORIA = {
    "INFORMATICA": "SOPORTE TECNOLOGICO",
    "MEDICO": "BIOMEDICO",
    "ELECTRICO": "MANTENIMIENTO",
    "INDUSTRIAL": "MANTENIMIENTO",
    "INFRAESTRUCTURA": "MANTENIMIENTO",
    "MOBILIARIO CLINICO": "MANTENIMIENTO",
}


def sembrar_areas(apps, schema_editor):
    CategoriaEquipo = apps.get_model("equipos", "CategoriaEquipo")
    Unidad = apps.get_model("servicio", "Unidad")

    for categoria, nombre_unidad in AREA_POR_CATEGORIA.items():
        unidad = Unidad.objects.filter(nombre_unidad=nombre_unidad).first()
        if unidad is None:
            continue
        CategoriaEquipo.objects.filter(nombre=categoria).update(
            area_responsable=unidad
        )


def limpiar_areas(apps, schema_editor):
    CategoriaEquipo = apps.get_model("equipos", "CategoriaEquipo")
    CategoriaEquipo.objects.update(area_responsable=None)


class Migration(migrations.Migration):

    dependencies = [
        ("equipos", "0047_visita_fecha_original"),
        ("servicio", "0018_alter_cama_estado_alter_unidad_tipo"),
    ]

    operations = [
        migrations.AddField(
            model_name="categoriaequipo",
            name="area_responsable",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Area a la que llegan los tickets de los equipos de esta "
                    "categoria. Sin area, el ticket no puede crearse."
                ),
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="categorias_que_atiende",
                to="servicio.unidad",
                verbose_name="Área que atiende",
            ),
        ),
        migrations.RunPython(sembrar_areas, limpiar_areas),
    ]

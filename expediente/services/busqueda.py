"""Búsqueda de expedientes por los datos de su dueño actual."""

from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Concat

from expediente.models import PacienteAsignacion

SIN_DUENO = "No asignado"


def expedientes_del_dueno(columna, texto):
    """Ids de los expedientes cuyo dueño actual coincide, como subconsulta.

    Parte del paciente y llega al expediente. Hacerlo al revés, calculando el
    dueño de cada expediente para compararlo después, obligaba a resolver los
    casi 150 mil expedientes en cada búsqueda.

    El dueño es el de la última asignación. Si esa última es histórica el
    expediente está liberado y la tabla lo muestra como "No asignado", así que
    también se encuentra por ese texto.
    """
    posterior = PacienteAsignacion.objects.filter(
        expediente=OuterRef("expediente"), pk__gt=OuterRef("pk")
    )
    asignaciones = PacienteAsignacion.objects.all()

    if columna == "dni":
        coincide = Q(paciente__dni=texto)
        por_texto_fijo = texto.lower() == SIN_DUENO.lower()
    else:
        campos = {
            "nombres": ("paciente__primer_nombre", "paciente__segundo_nombre"),
            "apellidos": ("paciente__primer_apellido", "paciente__segundo_apellido"),
        }[columna]
        asignaciones = asignaciones.annotate(
            buscado=Concat(campos[0], Value(" "), campos[1])
        )
        coincide = Q(buscado__icontains=texto)
        por_texto_fijo = texto.lower() in SIN_DUENO.lower()

    condicion = coincide & ~Q(estado="0")

    if por_texto_fijo:
        condicion |= Q(estado="0")

    return (
        asignaciones.filter(condicion)
        .filter(~Exists(posterior))
        .values("expediente_id")
    )

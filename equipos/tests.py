"""Pruebas de las reglas que el modulo no puede permitirse equivocar.

Se cubren las que tienen una respuesta exacta y verificable: el calculo del
vencimiento de garantia, la clasificacion por categoria incluyendo hibridos, y
que la ubicacion fisica se reutilice en lugar de duplicarse. Lo demas (colores
multiples, permisos, pantallas) ya lo sostienen las restricciones de base y
los decoradores.
"""

import datetime
import importlib
import io
import json
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import QuerySet
from django.db.models import ProtectedError
from django.db.utils import IntegrityError
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.constants.choices_constants import EstadoRegistro
from expediente.models import ExpedienteUbicacion
from rrhh.models import Empleado
from servicio.models import Unidad

from .services import actividades_service
from .services.calendario_service import (
    arrastrar_pendientes,
    crear_plan,
    mover_visita,
    omitir_visita,
    regenerar_visitas,
    registrar_realizacion,
    visitas_atrasadas,
)
from .services.calendario_entries_service import (
    COLOR_AL_DIA as CALENDARIO_COLOR_AL_DIA,
)
from .services.area_service import (
    AREAS_DE_MANTENIMIENTO,
    area_de,
    areas_del_usuario,
    prefijo_de_area,
    usuarios_en_areas,
)
from .templatetags.permisos_equipos import encargos_pendientes
from .permisos import (
    puede_actuar_sobre_ticket,
    puede_editar_equipos,
    puede_atender_tickets,
    puede_pedir_ayuda,
    puede_reasignar_ticket,
    puede_ver_el_ticket,
    puede_visualizar_equipos,
)
from .services.garantia_service import calcular_estado_garantia
from .services.ticket_reporte_service import (
    PERIODOS,
    SIN_CRITICIDAD,
    contar_tickets,
    resumen_tickets,
)
from .services.ticket_service import (
    AREA_POR_CATEGORIA,
    aceptar_ticket,
    anotar_movimiento,
    area_que_atiende,
    cola_de,
    crear_ticket,
    crear_ticket_de_papel,
    enlazar_equipo_al_ticket,
    equipos_a_cargo_de,
    equipos_con_encargo_abierto,
    ordenes_enganchables,
    reasignar_ticket,
    rechazar_ticket,
    retirar_ticket,
    siguiente_correlativo,
    sincronizar_con_la_orden,
    turno_de,
)
from .forms import (
    AceptarTicketForm,
    ReasignarTicketForm,
    ColoresOrdenadosField,
    DispositivoCreateForm,
    EquipoEnOrdenForm,
    MarcaEnTipoForm,
    PedirAyudaForm,
    TicketDePapelForm,
    TipoCatalogoForm,
)
from .models import (
    ActividadEnOrdenTrabajo,
    ActividadMantenimiento,
    ActividadTipoDispositivo,
    AsignacionDispositivo,
    CategoriaEquipo,
    ColorDispositivo,
    CriticidadDispositivo,
    Dispositivo,
    EstadoDispositivo,
    EstadoGarantiaDispositivo,
    GarantiaDispositivo,
    MarcaDispositivo,
    ModalidadProcedencia,
    EquipoEnOrdenTrabajo,
    EstadoOrdenTrabajo,
    CorrelativoTicket,
    EstadoTicket,
    EstadoVisitaPreventiva,
    ClaseMantenimiento,
    VisitaPreventiva,
    ModeloDispositivo,
    MovimientoTicket,
    OrdenTrabajoBajaDispositivo,
    OrdenTrabajoMantenimiento,
    OrigenOrdenTrabajo,
    PlanMantenimiento,
    MotivoCierreGarantia,
    PausaGarantia,
    Procedencia,
    TipoDispositivo,
    TecnologiaEquipo,
    TicketMantenimiento,
    TipoMovimientoTicket,
    TipoProcedencia,
    UbicacionFisica,
    corresponde_dia_habil,
    normalizar_actividad,
    sumar_meses,
)


def _dispositivo_de_prueba(usuario, categoria="MEDICO"):
    """Equipo minimo, con lo justo para colgarle asignaciones y ordenes."""
    categoria = CategoriaEquipo.objects.get(nombre=categoria)
    tecnologia = TecnologiaEquipo.objects.get(nombre="ELECTRONICO")
    tipo = TipoDispositivo.objects.create(
        nombre="EQUIPO DE PRUEBA %s" % usuario.pk,
        categoria=categoria,
        tecnologia=tecnologia,
    )
    marca = MarcaDispositivo.objects.create(nombre="MARCA DE PRUEBA %s" % usuario.pk)
    tipo.marcas.add(marca)
    modelo = ModeloDispositivo.objects.create(
        nombre="MODELO DE PRUEBA",
        tipo=tipo,
        marca=marca,
    )

    procedencia = Procedencia.objects.create(
        nombre="PROVEEDOR DE PRUEBA %s" % usuario.pk,
        tipo=TipoProcedencia.EMPRESA,
    )

    # Con area por defecto: crear_plan no programa equipos sin area. Las
    # pruebas del equipo huerfano (fila heredada) la quitan a proposito.
    area, _ = Unidad.objects.get_or_create(
        nombre_unidad="BIOMEDICO",
        defaults={
            "nombre_corto_unidad": "BIO",
            "creado_por": usuario,
            "modificado_por": usuario,
        },
    )

    return Dispositivo.objects.create(
        tipo=tipo,
        marca=marca,
        modelo=modelo,
        modalidad_procedencia=ModalidadProcedencia.COMPRA,
        procedencia=procedencia,
        area=area,
        creado_por=usuario,
        modificado_por=usuario,
    )


def _dar_area(usuario, nombre="BIOMEDICO"):
    """Pone al usuario en un area. El superusuario tambien la necesita."""
    from usuario.models import PerfilUnidad

    unidad, _ = Unidad.objects.get_or_create(
        nombre_unidad=nombre,
        defaults={
            "nombre_corto_unidad": nombre[:3],
            "creado_por": usuario,
            "modificado_por": usuario,
        },
    )
    PerfilUnidad.objects.create(
        usuario=usuario, servicio_unidad=unidad, rol="digitador"
    )


def _plan_en(dispositivo, **datos):
    """Crea el plan por `crear_plan`, o a mano si el equipo no tiene area.

    `crear_plan` rechaza el equipo sin area; las pruebas del equipo huerfano
    reproducen la fila heredada (migracion 0046) construyendo el plan directo.
    """
    if dispositivo.area_id is not None:
        return crear_plan(dispositivo=dispositivo, **datos)

    plan = PlanMantenimiento.objects.create(dispositivo=dispositivo, **datos)
    regenerar_visitas(plan)
    return plan


class GarantiaCalculadaTests(TestCase):
    """El vencimiento se cuenta en meses de calendario, no en dias."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("tecnico", password="x")
        cls.categoria = CategoriaEquipo.objects.get(nombre="MEDICO")
        cls.tipo = TipoDispositivo.objects.create(
            nombre="MONITOR",
            categoria=cls.categoria,
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.procedencia = Procedencia.objects.create(
            nombre="PROVEEDOR",
            tipo=TipoProcedencia.EMPRESA,
        )

    def _crear_equipo(self):
        return Dispositivo.objects.create(
            tipo=self.tipo,
            modalidad_procedencia=ModalidadProcedencia.COMPRA,
            procedencia=self.procedencia,
            creado_por=self.usuario,
            modificado_por=self.usuario,
        )

    def _crear_garantia(self, **extra):
        datos = {
            "dispositivo": self._crear_equipo(),
            "registrado_por": self.usuario,
        }
        datos.update(extra)
        return GarantiaDispositivo.objects.create(**datos)

    def test_duracion_en_meses_define_el_vencimiento(self):
        # Un anio desde el 1 de marzo cubre hasta la vispera: el 1 de marzo
        # siguiente ya esta fuera de garantia.
        garantia = self._crear_garantia(
            fecha_inicio=datetime.date(2024, 3, 1),
            meses=12,
        )

        self.assertEqual(garantia.fecha_fin, datetime.date(2025, 2, 28))

    def test_vencimiento_respeta_el_ultimo_dia_del_mes(self):
        # 31 de enero mas un mes no puede caer en un 31 de febrero.
        garantia = self._crear_garantia(
            fecha_inicio=datetime.date(2024, 1, 31),
            meses=1,
        )

        self.assertEqual(garantia.fecha_fin, datetime.date(2024, 2, 28))

    def test_se_acepta_una_garantia_ya_vencida(self):
        # Se registran equipos viejos: que la garantia haya vencido es un dato
        # del expediente, no un error de captura.
        garantia = self._crear_garantia(
            fecha_inicio=datetime.date(2019, 6, 1),
            meses=24,
        )

        self.assertEqual(garantia.fecha_fin, datetime.date(2021, 5, 31))

    def test_fecha_suelta_del_contrato_se_conserva(self):
        # Sin duracion pactada manda la fecha que escribio el usuario.
        garantia = self._crear_garantia(
            fecha_inicio=datetime.date(2030, 1, 1),
            fecha_fin=datetime.date(2030, 7, 15),
        )

        self.assertEqual(garantia.fecha_fin, datetime.date(2030, 7, 15))

    def test_vencimiento_anterior_al_inicio_se_rechaza(self):
        with self.assertRaises(ValidationError) as error:
            self._crear_garantia(
                fecha_inicio=datetime.date(2025, 1, 1),
                fecha_fin=datetime.date(2024, 1, 1),
            )

        self.assertIn("fecha_fin", error.exception.message_dict)

    def test_el_equipo_expone_su_garantia_vigente(self):
        equipo = self._crear_equipo()
        garantia = GarantiaDispositivo.objects.create(
            dispositivo=equipo,
            fecha_inicio=datetime.date(2026, 1, 1),
            meses=12,
            registrado_por=self.usuario,
        )

        self.assertEqual(equipo.garantia_vigente, garantia)

    def test_sin_garantia_el_estado_lo_dice(self):
        estado = calcular_estado_garantia(self._crear_equipo())

        self.assertFalse(estado.tiene_garantia)
        self.assertEqual(
            estado.estado,
            EstadoGarantiaDispositivo.SIN_GARANTIA,
        )


class HistorialGarantiasTests(TestCase):
    """Un equipo puede tener varias garantias: una vigente y las anteriores."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("tecnico", password="x")
        cls.tipo = TipoDispositivo.objects.create(
            nombre="MONITOR",
            categoria=CategoriaEquipo.objects.get(nombre="MEDICO"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.procedencia = Procedencia.objects.create(
            nombre="PROVEEDOR",
            tipo=TipoProcedencia.EMPRESA,
        )

    def setUp(self):
        self.equipo = Dispositivo.objects.create(
            tipo=self.tipo,
            modalidad_procedencia=ModalidadProcedencia.COMPRA,
            procedencia=self.procedencia,
            creado_por=self.usuario,
            modificado_por=self.usuario,
        )

    def _garantia(self, anio, **extra):
        datos = {
            "dispositivo": self.equipo,
            "fecha_inicio": datetime.date(anio, 1, 1),
            "meses": 12,
            "registrado_por": self.usuario,
        }
        datos.update(extra)
        return GarantiaDispositivo.objects.create(**datos)

    def test_no_se_admiten_dos_vigentes_a_la_vez(self):
        self._garantia(2024)

        with self.assertRaises(ValidationError) as error:
            self._garantia(2025)

        self.assertIn("dispositivo", error.exception.message_dict)

    def test_al_cerrar_una_cabe_la_siguiente(self):
        primera = self._garantia(2024)
        primera.cerrar(MotivoCierreGarantia.RENOVACION)

        segunda = self._garantia(2025)

        self.assertEqual(self.equipo.garantias.count(), 2)
        self.assertEqual(self.equipo.garantia_vigente, segunda)
        self.assertFalse(primera.esta_vigente)

    def test_una_garantia_cerrada_queda_en_el_historial(self):
        garantia = self._garantia(2024)
        garantia.cerrar(
            MotivoCierreGarantia.INCUMPLIMIENTO,
            "El proveedor no atendio el reclamo 123.",
        )

        garantia.refresh_from_db()

        self.assertEqual(garantia.fecha_cierre, timezone.localdate())
        self.assertEqual(
            garantia.etiqueta_cierre,
            "Incumplimiento del proveedor",
        )
        self.assertIsNone(self.equipo.garantia_vigente)

    def test_cerrar_sin_motivo_se_rechaza(self):
        garantia = self._garantia(2024)
        garantia.fecha_cierre = timezone.localdate()

        with self.assertRaises(ValidationError) as error:
            garantia.save()

        self.assertIn("motivo_cierre", error.exception.message_dict)

    def test_las_pausas_pertenecen_a_su_garantia(self):
        primera = self._garantia(2024)
        PausaGarantia.objects.create(
            garantia=primera,
            fecha_salida=datetime.date(2024, 3, 1),
            fecha_retorno=datetime.date(2024, 3, 11),
            motivo="Enviado al proveedor.",
            observaciones_retorno="Cambio de fuente.",
            registrado_por=self.usuario,
        )
        primera.cerrar(MotivoCierreGarantia.RENOVACION)

        segunda = self._garantia(2025)

        # Los diez dias de la primera no alargan la segunda: cada cobertura
        # lleva la cuenta de sus propias paradas.
        self.assertEqual(primera.dias_pausados, 10)
        self.assertEqual(segunda.dias_pausados, 0)
        self.assertEqual(
            primera.fin_real,
            datetime.date(2025, 1, 10),
        )

    def test_una_pausa_alarga_el_vencimiento_de_su_garantia(self):
        garantia = self._garantia(2026)
        PausaGarantia.objects.create(
            garantia=garantia,
            fecha_salida=datetime.date(2026, 2, 1),
            fecha_retorno=datetime.date(2026, 2, 16),
            motivo="Reparacion en garantia.",
            observaciones_retorno="Devuelto funcionando.",
            registrado_por=self.usuario,
        )

        estado = calcular_estado_garantia(
            self.equipo,
            hoy=datetime.date(2026, 6, 1),
        )

        self.assertEqual(estado.dias_pausados, 15)
        self.assertEqual(estado.fin_contrato, datetime.date(2026, 12, 31))
        self.assertEqual(estado.fin_real, datetime.date(2027, 1, 15))

    def test_una_pausa_abierta_no_suma_todavia(self):
        garantia = self._garantia(2026)
        PausaGarantia.objects.create(
            garantia=garantia,
            fecha_salida=datetime.date(2026, 2, 1),
            motivo="Sigue con el proveedor.",
            registrado_por=self.usuario,
        )

        estado = calcular_estado_garantia(
            self.equipo,
            hoy=datetime.date(2026, 6, 1),
        )

        self.assertEqual(estado.dias_pausados, 0)
        self.assertTrue(estado.esta_pausada)
        self.assertEqual(estado.estado, EstadoGarantiaDispositivo.PAUSADA)

    def test_solo_una_pausa_abierta_por_garantia(self):
        garantia = self._garantia(2026)
        PausaGarantia.objects.create(
            garantia=garantia,
            fecha_salida=datetime.date(2026, 2, 1),
            motivo="Primera salida.",
            registrado_por=self.usuario,
        )

        with self.assertRaises(ValidationError) as error:
            PausaGarantia.objects.create(
                garantia=garantia,
                fecha_salida=datetime.date(2026, 3, 1),
                motivo="Segunda salida.",
                registrado_por=self.usuario,
            )

        self.assertIn("garantia", error.exception.message_dict)


class CategoriaEquipoTests(TestCase):
    """La categoria vive en el tipo y admite equipos hibridos."""

    @classmethod
    def setUpTestData(cls):
        cls.medico = CategoriaEquipo.objects.get(nombre="MEDICO")
        cls.informatica = CategoriaEquipo.objects.get(nombre="INFORMATICA")

    def test_el_tipo_expone_principal_y_secundarias(self):
        tipo = TipoDispositivo.objects.create(
            nombre="ECOGRAFO CON ESTACION",
            categoria=self.medico,
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        tipo.categorias_secundarias.add(self.informatica)

        self.assertEqual(
            [categoria.nombre for categoria in tipo.categorias],
            ["MEDICO", "INFORMATICA"],
        )

    def test_el_formulario_exige_al_menos_una_categoria(self):
        # La primera de la lista es la principal, y es columna obligatoria.
        formulario = TipoCatalogoForm(data={
            "nombre": "COMPUTADORA",
            "tecnologia": TecnologiaEquipo.objects.get(nombre="ELECTRONICO").pk,
            "categorias": "",
        })

        self.assertFalse(formulario.is_valid())
        self.assertIn("categorias", formulario.errors)

    def test_el_nombre_se_normaliza_a_mayusculas(self):
        tipo = TipoDispositivo.objects.create(
            nombre="  camilla de traslado ",
            categoria=self.medico,
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )

        self.assertEqual(tipo.nombre, "CAMILLA DE TRASLADO")


class UbicacionAsignacionTests(TestCase):
    """Una sola FK de ubicacion y una zona fisica que no se duplica."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("tecnico", password="x")
        cls.categoria = CategoriaEquipo.objects.get(nombre="MEDICO")
        cls.tipo = TipoDispositivo.objects.create(
            nombre="MONITOR",
            categoria=cls.categoria,
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.procedencia = Procedencia.objects.create(
            nombre="PROVEEDOR",
            tipo=TipoProcedencia.EMPRESA,
        )
        cls.unidad = Unidad.objects.create(
            nombre_unidad="BODEGA CENTRAL",
            nombre_corto_unidad="BOD",
            creado_por=cls.usuario,
            modificado_por=cls.usuario,
        )
        cls.ubicacion = ExpedienteUbicacion.objects.create(
            unidad_no_clinica=cls.unidad,
            tipo=ExpedienteUbicacion.TIPO_NO_CLINICA,
        )

    def test_la_ubicacion_dice_si_es_clinica(self):
        equipo = Dispositivo.objects.create(
            tipo=self.tipo,
            modalidad_procedencia=ModalidadProcedencia.COMPRA,
            procedencia=self.procedencia,
            creado_por=self.usuario,
            modificado_por=self.usuario,
        )
        asignacion = AsignacionDispositivo(
            dispositivo=equipo,
            ubicacion=self.ubicacion,
            responsable=None,
        )

        self.assertFalse(asignacion.es_clinica)

    def test_la_zona_fisica_se_normaliza_y_se_reutiliza(self):
        primera = UbicacionFisica.objects.create(nombre=" sala 3 - cama 12 ")

        self.assertEqual(primera.nombre, "SALA 3 - CAMA 12")

        # El nombre es unico: escribirla de otra forma no crea una segunda.
        with self.assertRaises(ValidationError):
            UbicacionFisica.objects.create(nombre="Sala 3 - Cama 12")


class ColoresEquipoTests(TestCase):
    """Lista ordenada: el primero es el principal y los demas lo acompanan."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("tecnico", password="x")
        cls.tipo = TipoDispositivo.objects.create(
            nombre="CAMILLA",
            categoria=CategoriaEquipo.objects.get(nombre="MOBILIARIO CLINICO"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="NO ELECTRONICO"),
        )
        cls.procedencia = Procedencia.objects.create(
            nombre="DONANTE",
            tipo=TipoProcedencia.PERSONA,
        )

    def _crear_equipo(self):
        return Dispositivo.objects.create(
            tipo=self.tipo,
            modalidad_procedencia=ModalidadProcedencia.DONACION,
            procedencia=self.procedencia,
            creado_por=self.usuario,
            modificado_por=self.usuario,
        )

    def test_se_conserva_el_orden_en_que_se_agregaron(self):
        equipo = self._crear_equipo()
        # El catalogo de colores ya viene sembrado por la migracion 0014.
        por_nombre = {
            color.nombre: color
            for color in ColorDispositivo.objects.filter(
                nombre__in=["BLANCO", "GRIS", "AZUL"]
            )
        }

        # Se agregan en un orden distinto al alfabetico a proposito: lo que
        # manda es el orden en que los eligio el usuario.
        equipo.definir_colores([
            por_nombre["GRIS"],
            por_nombre["AZUL"],
            por_nombre["BLANCO"],
        ])

        self.assertEqual(
            [color.nombre for color in equipo.colores_ordenados],
            ["GRIS", "AZUL", "BLANCO"],
        )
        self.assertEqual(equipo.color_principal.nombre, "GRIS")

    def test_redefinir_los_colores_reemplaza_la_lista(self):
        equipo = self._crear_equipo()
        colores = list(ColorDispositivo.objects.exclude(nombre="INDEFINIDO")[:3])

        equipo.definir_colores(colores)
        equipo.definir_colores([colores[2]])

        self.assertEqual(equipo.colores.count(), 1)
        self.assertEqual(equipo.color_principal, colores[2])

    def test_sin_colores_no_hay_principal(self):
        equipo = self._crear_equipo()

        self.assertIsNone(equipo.color_principal)
        self.assertEqual(equipo.colores_ordenados, [])


class ColoresOrdenadosFieldTests(TestCase):
    """El campo recibe los identificadores en el orden del navegador."""

    def test_conserva_el_orden_recibido_y_descarta_repetidos(self):
        campo = ColoresOrdenadosField(required=False)
        colores = list(ColorDispositivo.objects.exclude(nombre="INDEFINIDO")[:3])
        primero, segundo, tercero = colores

        entrada = f"{tercero.pk},{primero.pk},{tercero.pk},{segundo.pk}"

        self.assertEqual(
            campo.clean(entrada),
            [tercero, primero, segundo],
        )

    def test_vacio_devuelve_lista_vacia(self):
        campo = ColoresOrdenadosField(required=False)

        self.assertEqual(campo.clean(""), [])

    def test_rechaza_un_color_inexistente(self):
        campo = ColoresOrdenadosField(required=False)

        with self.assertRaises(ValidationError):
            campo.clean("999999")


class CascadaTipoMarcaModeloTests(TestCase):
    """El catalogo es una cadena: tipo -> marcas del tipo -> modelos.

    Es la regla que sostiene los tres desplegables del formulario, asi que
    tambien se comprueba desde el modelo: si se pudiera saltar por codigo, un
    POST manipulado podria dejar un equipo con un modelo de otro aparato.
    """

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("tecnico", password="x")
        cls.impresora = TipoDispositivo.objects.create(
            nombre="IMPRESORA",
            categoria=CategoriaEquipo.objects.get(nombre="INFORMATICA"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.camilla = TipoDispositivo.objects.create(
            nombre="CAMILLA",
            categoria=CategoriaEquipo.objects.get(nombre="MOBILIARIO CLINICO"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="NO ELECTRONICO"),
        )
        cls.epson = MarcaDispositivo.objects.create(nombre="EPSON")
        cls.impresora.marcas.add(cls.epson)
        cls.modelo = ModeloDispositivo.objects.create(
            tipo=cls.impresora,
            marca=cls.epson,
            nombre="L3250",
        )
        cls.procedencia = Procedencia.objects.create(
            nombre="PROVEEDOR",
            tipo=TipoProcedencia.EMPRESA,
        )

    def _equipo(self, **extra):
        return Dispositivo(
            tipo=self.impresora,
            modalidad_procedencia=ModalidadProcedencia.COMPRA,
            procedencia=self.procedencia,
            creado_por=self.usuario,
            modificado_por=self.usuario,
            **extra,
        )

    def test_la_tecnologia_la_trae_el_tipo(self):
        equipo = self._equipo()

        self.assertEqual(equipo.tecnologia, self.impresora.tecnologia)
        self.assertEqual(equipo.tecnologia.nombre, "ELECTRONICO")

    def test_un_modelo_exige_que_la_marca_este_en_el_tipo(self):
        # Epson no esta declarada en camillas, asi que no puede tener modelos
        # de camilla aunque la marca exista.
        with self.assertRaises(ValidationError) as error:
            ModeloDispositivo.objects.create(
                tipo=self.camilla,
                marca=self.epson,
                nombre="CUALQUIERA",
            )

        self.assertIn("marca", error.exception.message_dict)

    def test_el_mismo_nombre_vale_en_tipos_distintos(self):
        self.camilla.marcas.add(self.epson)

        gemelo = ModeloDispositivo.objects.create(
            tipo=self.camilla,
            marca=self.epson,
            nombre="L3250",
        )

        self.assertNotEqual(gemelo.pk, self.modelo.pk)

    def test_un_equipo_rechaza_marca_ajena_al_tipo(self):
        otra = MarcaDispositivo.objects.create(nombre="MINDRAY")

        with self.assertRaises(ValidationError) as error:
            self._equipo(marca=otra).save()

        self.assertIn("marca", error.exception.message_dict)

    def test_un_equipo_rechaza_modelo_de_otro_tipo(self):
        self.camilla.marcas.add(self.epson)
        modelo_camilla = ModeloDispositivo.objects.create(
            tipo=self.camilla,
            marca=self.epson,
            nombre="RODABLE",
        )

        equipo = self._equipo(marca=self.epson, modelo=modelo_camilla)

        with self.assertRaises(ValidationError) as error:
            equipo.save()

        self.assertIn("modelo", error.exception.message_dict)

    def test_la_combinacion_correcta_se_guarda(self):
        equipo = self._equipo(marca=self.epson, modelo=self.modelo)
        equipo.save()

        self.assertEqual(equipo.modelo.nombre, "L3250")


class MarcaEnTipoFormTests(TestCase):
    """Un solo campo para crear la marca o reutilizar la que ya existe."""

    @classmethod
    def setUpTestData(cls):
        cls.impresora = TipoDispositivo.objects.create(
            nombre="IMPRESORA",
            categoria=CategoriaEquipo.objects.get(nombre="INFORMATICA"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.escaner = TipoDispositivo.objects.create(
            nombre="ESCANER",
            categoria=CategoriaEquipo.objects.get(nombre="INFORMATICA"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )

    def test_crea_la_marca_si_no_existia(self):
        formulario = MarcaEnTipoForm(
            data={"nombre": "brother"},
            tipo=self.impresora,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        marca, creada = formulario.guardar()

        self.assertTrue(creada)
        self.assertEqual(marca.nombre, "BROTHER")
        self.assertIn(marca, self.impresora.marcas.all())

    def test_reutiliza_la_marca_de_otro_tipo(self):
        existente = MarcaDispositivo.objects.create(nombre="EPSON")
        self.impresora.marcas.add(existente)

        formulario = MarcaEnTipoForm(
            data={"nombre": "Epson"},
            tipo=self.escaner,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        marca, creada = formulario.guardar()

        self.assertFalse(creada)
        self.assertEqual(marca.pk, existente.pk)
        # El catalogo trae un INDEFINIDO sembrado de antes: lo que importa
        # es que no se haya creado una segunda Epson.
        self.assertEqual(
            MarcaDispositivo.objects.filter(nombre="EPSON").count(),
            1,
        )

    def test_rechaza_repetirla_en_el_mismo_tipo(self):
        marca = MarcaDispositivo.objects.create(nombre="EPSON")
        self.impresora.marcas.add(marca)

        formulario = MarcaEnTipoForm(
            data={"nombre": "EPSON"},
            tipo=self.impresora,
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("nombre", formulario.errors)


class FichaDelEquipoAbreTests(TestCase):
    """La ficha tiene que abrir, con y sin garantia.

    No habia ninguna prueba que la pidiera, y asi se quedo un buen rato
    devolviendo error 500: al mover las pausas del equipo a la garantia se
    quito la linea que las buscaba, pero no la que las mandaba a la plantilla.
    Una peticion de verdad lo habria dicho en el acto.
    """

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_ficha",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)

    def setUp(self):
        self.client.force_login(self.usuario)

    def _abrir(self):
        return self.client.get(
            reverse("detalle_dispositivo_equipos", args=[self.dispositivo.pk])
        )

    def test_abre_sin_garantia(self):
        respuesta = self._abrir()

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, self.dispositivo.codigo)

    def test_abre_con_garantia_y_muestra_sus_pausas(self):
        garantia = GarantiaDispositivo.objects.create(
            dispositivo=self.dispositivo,
            fecha_inicio=datetime.date(2026, 1, 1),
            meses=12,
            registrado_por=self.usuario,
        )
        PausaGarantia.objects.create(
            garantia=garantia,
            fecha_salida=datetime.date(2026, 2, 1),
            fecha_retorno=datetime.date(2026, 2, 11),
            motivo="Enviado al proveedor.",
            observaciones_retorno="Regresó reparado.",
            registrado_por=self.usuario,
        )

        respuesta = self._abrir()

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Historial de pausas")
        self.assertContains(respuesta, "Enviado al proveedor.")

    def test_muestra_la_frecuencia_y_de_donde_sale(self):
        self.dispositivo.tipo.frecuencia_mantenimiento_meses = 6
        self.dispositivo.tipo.save()

        respuesta = self._abrir()

        self.assertContains(respuesta, "Cada 6 meses")
        self.assertContains(respuesta, "del tipo")


class AsignacionUnicaAbiertaTests(TestCase):
    """Un equipo no puede quedar con dos responsables a la vez.

    La regla estaba en clean(), pero preguntar y despues insertar deja una
    rendija: dos ediciones del mismo equipo a la vez pasan las dos la
    comprobacion. Ahora la impone tambien el motor, con una columna unica que
    vale el id del equipo mientras la asignacion sigue abierta.
    """

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_asignacion",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)
        cls.empleado = Empleado.objects.create(
            dni="0801199012345",
            primer_nombre="ANA",
            primer_apellido="LOPEZ",
            estado=EstadoRegistro.ACTIVO,
            creado_por=cls.usuario,
            modificado_por=cls.usuario,
        )
        unidad = Unidad.objects.create(
            nombre_unidad="TALLER DE PRUEBA",
            nombre_corto_unidad="TAL",
            creado_por=cls.usuario,
            modificado_por=cls.usuario,
        )
        cls.ubicacion = ExpedienteUbicacion.objects.create(
            unidad_no_clinica=unidad,
            tipo=ExpedienteUbicacion.TIPO_NO_CLINICA,
        )

    def _asignacion(self, **extra):
        datos = {
            "dispositivo": self.dispositivo,
            "ubicacion": self.ubicacion,
            "responsable": self.empleado,
            "creado_por": self.usuario,
            "modificado_por": self.usuario,
        }
        datos.update(extra)
        return AsignacionDispositivo(**datos)

    def test_la_abierta_lleva_el_id_del_equipo_en_el_candado(self):
        abierta = self._asignacion()
        abierta.save()

        self.assertEqual(
            abierta.equipo_con_asignacion_abierta,
            self.dispositivo.pk,
        )

    def test_al_cerrarla_el_candado_se_suelta(self):
        asignacion = self._asignacion()
        asignacion.save()

        asignacion.fecha_fin = timezone.now()
        asignacion.save()

        self.assertIsNone(asignacion.equipo_con_asignacion_abierta)

    def test_el_motor_rechaza_una_segunda_abierta(self):
        """Saltandose clean(), que es justo lo que haria una carrera."""
        self._asignacion().save()
        intrusa = self._asignacion()
        intrusa.equipo_con_asignacion_abierta = self.dispositivo.pk

        with self.assertRaises(IntegrityError):
            # bulk_create no pasa por save() ni por full_clean(), asi que lo
            # unico que puede pararlo es la base.
            AsignacionDispositivo.objects.bulk_create([intrusa])

    def test_cerrada_la_primera_se_puede_abrir_otra(self):
        primera = self._asignacion()
        primera.save()
        primera.fecha_fin = timezone.now()
        primera.save()

        segunda = self._asignacion()
        segunda.save()

        self.assertEqual(
            AsignacionDispositivo.objects.filter(
                dispositivo=self.dispositivo,
                fecha_fin__isnull=True,
            ).count(),
            1,
        )


class FrecuenciaDeMantenimientoTests(TestCase):
    """La frecuencia se declara en el tipo; el equipo solo la excepciona."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_frecuencia",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)

    def test_sin_nada_en_el_equipo_manda_la_del_tipo(self):
        self.dispositivo.tipo.frecuencia_mantenimiento_meses = 6
        self.dispositivo.tipo.save()
        self.dispositivo.frecuencia_mantenimiento_meses = None

        self.assertEqual(self.dispositivo.frecuencia_mantenimiento, 6)
        self.assertFalse(self.dispositivo.frecuencia_es_excepcion)

    def test_la_del_equipo_gana_cuando_la_tiene(self):
        self.dispositivo.tipo.frecuencia_mantenimiento_meses = 6
        self.dispositivo.tipo.save()
        self.dispositivo.frecuencia_mantenimiento_meses = 3

        self.assertEqual(self.dispositivo.frecuencia_mantenimiento, 3)
        self.assertTrue(self.dispositivo.frecuencia_es_excepcion)

    def test_sin_ninguna_de_las_dos_no_hay_frecuencia(self):
        """Ese equipo no entra al calendario de preventivos."""
        self.dispositivo.tipo.frecuencia_mantenimiento_meses = None
        self.dispositivo.tipo.save()
        self.dispositivo.frecuencia_mantenimiento_meses = None

        self.assertIsNone(self.dispositivo.frecuencia_mantenimiento)

    def test_el_tipo_la_guarda_desde_su_formulario(self):
        formulario = TipoCatalogoForm(data={
            "nombre": "AUTOCLAVE DE PRUEBA",
            "tecnologia": TecnologiaEquipo.objects.get(nombre="ELECTRONICO").pk,
            "categorias": str(CategoriaEquipo.objects.get(nombre="MEDICO").pk),
            "frecuencia_mantenimiento_meses": 6,
        })

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.save().frecuencia_mantenimiento_meses, 6)

    def test_el_tipo_puede_no_llevar_mantenimiento_programado(self):
        formulario = TipoCatalogoForm(data={
            "nombre": "MUEBLE DE PRUEBA",
            "tecnologia": TecnologiaEquipo.objects.get(nombre="ELECTRONICO").pk,
            "categorias": str(CategoriaEquipo.objects.get(nombre="MEDICO").pk),
            "frecuencia_mantenimiento_meses": "",
        })

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertIsNone(formulario.save().frecuencia_mantenimiento_meses)


class SeriesDeOrdenDeTrabajoTests(TestCase):
    """Baja y mantenimiento son tramites distintos y no comparten numero."""

    def test_la_orden_de_baja_lleva_su_prefijo(self):
        usuario = User.objects.create_superuser(
            username="zz_orden",
            password="clave-de-prueba",
        )
        orden = OrdenTrabajoBajaDispositivo.objects.create(
            dispositivo=_dispositivo_de_prueba(usuario),
            creado_por=usuario,
        )

        self.assertTrue(
            orden.numero_orden.startswith("OTB-"),
            orden.numero_orden,
        )
        self.assertEqual(OrdenTrabajoBajaDispositivo.PREFIJO, "OTB")


class CategoriasDelTipoTests(TestCase):
    """Todas las categorias del tipo llegan en una sola lista ordenada.

    El navegador las va agregando de una en una y las manda en un campo
    oculto -"3,7"-. La primera es la principal, que en la base es una clave
    propia porque ordena listados y reportes; las demas son secundarias.
    """

    @classmethod
    def setUpTestData(cls):
        cls.medico = CategoriaEquipo.objects.get(nombre="MEDICO")
        cls.informatica = CategoriaEquipo.objects.get(nombre="INFORMATICA")
        cls.electronico = TecnologiaEquipo.objects.get(nombre="ELECTRONICO")

    def _datos(self, categorias, nombre="ECOGRAFO CON ESTACION"):
        return {
            "nombre": nombre,
            "tecnologia": self.electronico.pk,
            "categorias": categorias,
        }

    def test_la_primera_es_la_principal_y_el_resto_secundarias(self):
        formulario = TipoCatalogoForm(data=self._datos(
            "{0},{1}".format(self.medico.pk, self.informatica.pk)
        ))

        self.assertTrue(formulario.is_valid(), formulario.errors)
        tipo = formulario.save()

        self.assertEqual(tipo.categoria, self.medico)
        self.assertEqual(
            list(tipo.categorias_secundarias.values_list("nombre", flat=True)),
            ["INFORMATICA"],
        )

    def test_el_orden_de_la_lista_decide_cual_es_la_principal(self):
        # La misma pareja al reves da la otra principal: el orden es el dato.
        formulario = TipoCatalogoForm(data=self._datos(
            "{0},{1}".format(self.informatica.pk, self.medico.pk)
        ))

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.save().categoria, self.informatica)

    def test_una_sola_categoria_deja_el_tipo_sin_secundarias(self):
        formulario = TipoCatalogoForm(data=self._datos(
            str(self.medico.pk), nombre="CAMILLA"
        ))

        self.assertTrue(formulario.is_valid(), formulario.errors)
        tipo = formulario.save()

        self.assertEqual(tipo.categoria, self.medico)
        self.assertEqual(tipo.categorias_secundarias.count(), 0)

    def test_una_repetida_no_se_guarda_dos_veces(self):
        formulario = TipoCatalogoForm(data=self._datos(
            "{0},{0}".format(self.medico.pk)
        ))

        self.assertTrue(formulario.is_valid(), formulario.errors)
        tipo = formulario.save()

        self.assertEqual(tipo.categoria, self.medico)
        self.assertEqual(tipo.categorias_secundarias.count(), 0)

    def test_sin_ninguna_no_es_valido(self):
        formulario = TipoCatalogoForm(data=self._datos(""))

        self.assertFalse(formulario.is_valid())
        self.assertIn("categorias", formulario.errors)

    def test_el_campo_oculto_se_dibuja_con_las_ya_guardadas(self):
        """Al editar, el valor tiene que volver en el mismo formato y orden.

        Si el widget pintara la lista de Python tal cual -"[3, 7]"- al
        guardar de nuevo esos corchetes no serian identificadores y el tipo
        perderia sus categorias.
        """
        tipo = TipoDispositivo.objects.create(
            nombre="ECOGRAFO CON ESTACION",
            categoria=self.medico,
            tecnologia=self.electronico,
        )
        tipo.categorias_secundarias.add(self.informatica)

        formulario = TipoCatalogoForm(instance=tipo)

        self.assertEqual(
            [categoria.pk for categoria in formulario.categorias_elegidas],
            [self.medico.pk, self.informatica.pk],
        )
        self.assertIn(
            'value="%s,%s"' % (self.medico.pk, self.informatica.pk),
            str(formulario["categorias"]),
        )

    def test_editar_puede_cambiar_cual_es_la_principal(self):
        tipo = TipoDispositivo.objects.create(
            nombre="ECOGRAFO CON ESTACION",
            categoria=self.medico,
            tecnologia=self.electronico,
        )
        tipo.categorias_secundarias.add(self.informatica)

        formulario = TipoCatalogoForm(
            data=self._datos("{0},{1}".format(self.informatica.pk, self.medico.pk)),
            instance=tipo,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        tipo = formulario.save()

        self.assertEqual(tipo.categoria, self.informatica)
        self.assertEqual(
            list(tipo.categorias_secundarias.values_list("nombre", flat=True)),
            ["MEDICO"],
        )

    def test_cada_categoria_viaja_con_las_tecnologias_en_que_se_usa(self):
        """Es lo que permite acercar las que corresponden a la tecnologia.

        La relacion no es un dato aparte que alguien deba mantener: sale de
        los tipos ya registrados.
        """
        TipoDispositivo.objects.create(
            nombre="TOMOGRAFO",
            categoria=self.medico,
            tecnologia=self.electronico,
        )

        disponibles = {
            categoria["nombre"]: categoria["tecnologias"]
            for categoria in TipoCatalogoForm().categorias_disponibles
        }

        self.assertEqual(disponibles["MEDICO"], str(self.electronico.pk))


class RenombrarEnElSitioTests(TestCase):
    """Marcas y modelos se renombran sin recargar la pantalla.

    Responden JSON porque el navegador cambia solo la fila. El nombre se
    normaliza igual que en los formularios, asi que "  epson " y "EPSON" son
    el mismo nombre y los duplicados se detectan.
    """

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_renombrar",
            password="clave-de-prueba",
        )
        cls.impresora = TipoDispositivo.objects.create(
            nombre="IMPRESORA",
            categoria=CategoriaEquipo.objects.get(nombre="INFORMATICA"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.epson = MarcaDispositivo.objects.create(nombre="EPSOM")
        cls.hp = MarcaDispositivo.objects.create(nombre="HP")
        cls.impresora.marcas.add(cls.epson, cls.hp)
        cls.modelo = ModeloDispositivo.objects.create(
            nombre="L3250",
            tipo=cls.impresora,
            marca=cls.epson,
        )

    def setUp(self):
        self.client.force_login(self.usuario)

    def _renombrar_marca(self, marca, nombre):
        return self.client.post(
            reverse("renombrar_marca_equipos", args=[marca.pk]),
            {"nombre": nombre},
        )

    def _renombrar_modelo(self, modelo, nombre):
        return self.client.post(
            reverse("renombrar_modelo_equipos", args=[modelo.pk]),
            {"nombre": nombre},
        )

    def test_corrige_el_nombre_de_la_marca(self):
        respuesta = self._renombrar_marca(self.epson, "  epson ")

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()["nombre"], "EPSON")
        self.epson.refresh_from_db()
        self.assertEqual(self.epson.nombre, "EPSON")

    def test_los_modelos_de_la_marca_no_se_tocan(self):
        """Apuntan por identificador, no por texto."""
        self._renombrar_marca(self.epson, "EPSON")

        self.modelo.refresh_from_db()
        self.assertEqual(self.modelo.marca_id, self.epson.pk)
        self.assertEqual(self.modelo.nombre, "L3250")

    def test_rechaza_el_nombre_de_otra_marca(self):
        respuesta = self._renombrar_marca(self.epson, "hp")

        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("HP", respuesta.json()["error"])
        self.epson.refresh_from_db()
        self.assertEqual(self.epson.nombre, "EPSOM")

    def test_rechaza_dejarlo_vacio(self):
        respuesta = self._renombrar_marca(self.epson, "   ")

        self.assertEqual(respuesta.status_code, 400)
        self.epson.refresh_from_db()
        self.assertEqual(self.epson.nombre, "EPSOM")

    def test_corrige_el_nombre_del_modelo(self):
        respuesta = self._renombrar_modelo(self.modelo, "l3251")

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()["nombre"], "L3251")

    def test_el_modelo_solo_choca_dentro_de_su_tipo_y_marca(self):
        """La L3250 de otra marca no estorba: el nombre es unico ahi dentro."""
        ModeloDispositivo.objects.create(
            nombre="L3250",
            tipo=self.impresora,
            marca=self.hp,
        )
        otro = ModeloDispositivo.objects.create(
            nombre="L5290",
            tipo=self.impresora,
            marca=self.epson,
        )

        # Contra el de otra marca no hay conflicto...
        self.assertEqual(self._renombrar_modelo(otro, "L3251").status_code, 200)

        # ...pero contra el de la misma marca y tipo, si.
        respuesta = self._renombrar_modelo(otro, "L3250")
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("L3250", respuesta.json()["error"])

    def test_sin_permiso_responde_403_y_no_una_pagina(self):
        """El navegador espera JSON: un redirect llegaria como HTML."""
        self.client.logout()
        sin_permiso = User.objects.create_user(
            username="zz_sin_permiso",
            password="clave-de-prueba",
        )
        self.client.force_login(sin_permiso)

        respuesta = self._renombrar_marca(self.epson, "EPSON")

        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta["Content-Type"], "application/json")
        self.epson.refresh_from_db()
        self.assertEqual(self.epson.nombre, "EPSOM")


class FormularioDelTipoEnLaRespuestaParcialTests(TestCase):
    """El formulario de arriba solo viaja cuando se pidio editar un tipo.

    Es lo que permite filtrar y elegir sin borrarle al usuario lo que lleva
    escrito, y a la vez abrir un tipo para editarlo sin recargar la pantalla.
    """

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_form_parcial",
            password="clave-de-prueba",
        )
        cls.tipo = TipoDispositivo.objects.create(
            nombre="CAMILLA DE TRASLADO",
            categoria=CategoriaEquipo.objects.get(nombre="MEDICO"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )

    def setUp(self):
        self.client.force_login(self.usuario)

    def _parcial(self, **parametros):
        parametros["parcial"] = "1"
        respuesta = self.client.get("/equipos/catalogo/marcas/", parametros)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()

    def test_al_filtrar_no_viaja(self):
        html = self._parcial(q="CAMILLA")

        self.assertNotIn('id="equipos_form_tipo"', html)
        self.assertNotIn('id="nombre_tipo_catalogo"', html)

    def test_al_pedir_editar_si_viaja_y_con_el_tipo_puesto(self):
        html = self._parcial(editar=self.tipo.pk, form="1")

        self.assertIn('id="equipos_form_tipo"', html)
        self.assertIn("Editar tipo", html)
        self.assertIn("CAMILLA DE TRASLADO", html)

    def test_cancelar_la_edicion_devuelve_el_formulario_en_blanco(self):
        html = self._parcial(form="1")

        self.assertIn('id="equipos_form_tipo"', html)
        self.assertIn("Nuevo tipo de equipo", html)

    def test_la_senal_del_formulario_no_se_cuela_en_los_enlaces(self):
        html = self._parcial(editar=self.tipo.pk, form="1", q="CAMILLA")

        self.assertNotIn("form=1&", html.replace("&form=1", ""))
        self.assertNotIn("parcial=1", html)


class CatalogoParcialTests(TestCase):
    """La pantalla pide solo los trozos que cambian.

    Filtrar la lista o elegir un tipo no toca el formulario de alta de
    arriba, y recargar la pagina entera por eso borraba lo que el usuario
    llevaba escrito ahi.
    """

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="catalogo_parcial",
            password="clave-de-prueba",
        )
        cls.medico = CategoriaEquipo.objects.get(nombre="MEDICO")
        cls.informatica = CategoriaEquipo.objects.get(nombre="INFORMATICA")
        cls.electronico = TecnologiaEquipo.objects.get(nombre="ELECTRONICO")

        cls.monitor = TipoDispositivo.objects.create(
            nombre="MONITOR DE SIGNOS",
            categoria=cls.medico,
            tecnologia=cls.electronico,
        )
        cls.laptop = TipoDispositivo.objects.create(
            nombre="COMPUTADORA PORTATIL",
            categoria=cls.informatica,
            tecnologia=cls.electronico,
        )
        cls.hp = MarcaDispositivo.objects.create(nombre="HP")
        cls.laptop.marcas.add(cls.hp)

    def setUp(self):
        self.client.force_login(self.usuario)

    def _parcial(self, **parametros):
        parametros["parcial"] = "1"
        respuesta = self.client.get("/equipos/catalogo/marcas/", parametros)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()

    def test_devuelve_los_trozos_y_no_la_pagina_entera(self):
        html = self._parcial()

        for identificador in (
            "equipos_migas",
            "equipos_tipos_cuerpo",
            "equipos_paso_marcas",
            "equipos_paso_modelos",
        ):
            self.assertIn('id="%s"' % identificador, html)

        # Ni la plantilla base ni el formulario de alta: la base volveria a
        # mandar el menu en cada peticion, y el formulario es justo lo que
        # hay que dejar intacto.
        self.assertNotIn("<html", html)
        self.assertNotIn('id="nombre_tipo_catalogo"', html)

    def test_el_filtro_de_categoria_recorta_la_lista(self):
        html = self._parcial(categoria=self.informatica.pk)

        self.assertIn("COMPUTADORA PORTATIL", html)
        self.assertNotIn("MONITOR DE SIGNOS", html)

    def test_elegir_un_tipo_trae_sus_marcas(self):
        html = self._parcial(tipo=self.laptop.pk)

        self.assertIn("Fabricantes de COMPUTADORA PORTATIL", html)
        self.assertIn("HP", html)

    def test_los_enlaces_no_arrastran_el_parametro_parcial(self):
        """Un enlace del trozo tiene que llevar a la pantalla completa.

        Si conservara parcial=1, pulsarlo sin JavaScript abriria un pedazo de
        HTML suelto, sin menu ni estilos.
        """
        html = self._parcial(q="COMPUTADORA")

        self.assertNotIn("parcial=1", html)
        self.assertNotIn("parcial%3D1", html)


# ===========================================================================
# MANTENIMIENTO
# ===========================================================================


class FechasDelCalendarioTests(TestCase):
    """Las dos funciones de las que depende todo el calendario.

    Van primero y por separado porque son las que, si se equivocan, equivocan
    todas las fechas del sistema sin que ninguna pantalla lo delate.
    """

    def test_el_fin_de_semana_se_pasa_al_lunes(self):
        # 2026-03-07 es sabado y 2026-03-08 domingo.
        self.assertEqual(
            corresponde_dia_habil(datetime.date(2026, 3, 7)),
            datetime.date(2026, 3, 9),
        )
        self.assertEqual(
            corresponde_dia_habil(datetime.date(2026, 3, 8)),
            datetime.date(2026, 3, 9),
        )

    def test_un_dia_habil_no_se_toca(self):
        viernes = datetime.date(2026, 3, 6)
        self.assertEqual(corresponde_dia_habil(viernes), viernes)

    def test_quien_trabaja_fin_de_semana_conserva_su_sabado(self):
        sabado = datetime.date(2026, 3, 7)

        self.assertEqual(
            corresponde_dia_habil(sabado, incluye_fin_de_semana=True),
            sabado,
        )

    def test_se_mueve_hacia_adelante_y_no_hacia_atras(self):
        """Adelantar acortaria el intervalo, que es lo que la frecuencia cuida."""
        sabado = datetime.date(2026, 3, 7)
        resultado = corresponde_dia_habil(sabado)

        self.assertGreater(resultado, sabado)

    def test_los_meses_se_cuentan_en_calendario(self):
        # Seis meses desde el 15 de enero es el 15 de julio, no 180 dias.
        self.assertEqual(
            sumar_meses(datetime.date(2026, 1, 15), 6),
            datetime.date(2026, 7, 15),
        )

    def test_el_31_de_enero_mas_un_mes_no_inventa_un_31_de_febrero(self):
        self.assertEqual(
            sumar_meses(datetime.date(2026, 1, 31), 1),
            datetime.date(2026, 2, 28),
        )

    def test_cruza_el_anio(self):
        self.assertEqual(
            sumar_meses(datetime.date(2026, 11, 10), 6),
            datetime.date(2027, 5, 10),
        )


class CalendarioPreventivoTests(TestCase):
    """La cadena de visitas: como nace, como se mueve y que nunca cambia."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_calendario",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)

    def _plan(self, **extra):
        datos = {
            "dispositivo": self.dispositivo,
            "responsable": self.usuario,
            "frecuencia_meses": 6,
            # Un lunes, para que las fechas calculadas no tropiecen con el
            # fin de semana y la prueba diga lo que quiere decir.
            "fecha_inicio": timezone.localdate() + datetime.timedelta(days=30),
            "trabaja_fines_de_semana": True,
            "creado_por": self.usuario,
        }
        datos.update(extra)

        return crear_plan(**datos)

    def test_crear_plan_rechaza_un_equipo_sin_area(self):
        # El plan existiria pero ningun calendario lo mostraria: se pinta el
        # invariante en el punto por el que pasan todos los llamadores.
        Dispositivo.objects.filter(pk=self.dispositivo.pk).update(area=None)
        self.dispositivo.refresh_from_db()

        with self.assertRaises(ValueError):
            self._plan()

        self.assertEqual(PlanMantenimiento.objects.count(), 0)

    def test_el_plan_nace_con_su_calendario_lleno(self):
        plan = self._plan()
        visitas = list(plan.visitas.order_by("fecha_programada"))

        # Dos anios de horizonte con frecuencia semestral: la primera mas las
        # que caben hasta el limite.
        self.assertGreaterEqual(len(visitas), 4)
        self.assertEqual(visitas[0].fecha_programada, plan.fecha_inicio)

    def test_las_visitas_van_separadas_por_la_frecuencia(self):
        plan = self._plan()
        visitas = list(plan.visitas.order_by("fecha_programada"))

        self.assertEqual(
            visitas[1].fecha_programada,
            sumar_meses(visitas[0].fecha_programada, 6),
        )

    def test_mover_una_visita_arrastra_a_las_siguientes(self):
        """Si marzo se corre dos semanas, septiembre se corre las mismas dos."""
        plan = self._plan()
        visitas = list(plan.visitas.order_by("fecha_programada"))
        primera, segunda = visitas[0], visitas[1]

        fecha_segunda_antes = segunda.fecha_programada
        nueva = primera.fecha_programada + datetime.timedelta(days=14)

        mover_visita(primera, nueva)
        segunda.refresh_from_db()

        self.assertEqual(
            segunda.fecha_programada,
            fecha_segunda_antes + datetime.timedelta(days=14),
        )

    def test_mover_marca_la_visita_para_que_el_calculo_no_la_devuelva(self):
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()

        mover_visita(primera, primera.fecha_programada + datetime.timedelta(days=7))
        primera.refresh_from_db()

        self.assertTrue(primera.movida_a_mano)

    def test_una_visita_realizada_no_se_mueve(self):
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()
        registrar_realizacion(primera, timezone.localdate())

        with self.assertRaises(ValueError):
            mover_visita(primera, timezone.localdate() + datetime.timedelta(days=5))

    def test_la_siguiente_se_cuenta_desde_la_fecha_en_que_se_hizo(self):
        """El preventivo de marzo hecho en abril corre el de septiembre a octubre."""
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()

        # Se hizo hoy, un mes antes de lo programado.
        hecha_el = timezone.localdate()
        registrar_realizacion(primera, hecha_el)

        siguiente = plan.proxima_visita

        self.assertEqual(
            siguiente.fecha_programada,
            corresponde_dia_habil(sumar_meses(hecha_el, 6), True),
        )

    def test_lo_realizado_sobrevive_a_la_regeneracion(self):
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()
        hecha_el = timezone.localdate()

        registrar_realizacion(primera, hecha_el)
        regenerar_visitas(plan)
        primera.refresh_from_db()

        self.assertEqual(primera.estado, EstadoVisitaPreventiva.REALIZADA)
        self.assertEqual(primera.fecha_realizada, hecha_el)

    def test_lo_movido_a_mano_sobrevive_a_la_regeneracion(self):
        """Se movio por un motivo que el calculo no conoce: no se le devuelve."""
        plan = self._plan()
        visitas = list(plan.visitas.order_by("fecha_programada"))
        segunda = visitas[1]

        nueva = segunda.fecha_programada + datetime.timedelta(days=21)
        mover_visita(segunda, nueva)

        registrar_realizacion(visitas[0], timezone.localdate())
        segunda.refresh_from_db()

        self.assertEqual(segunda.fecha_programada, nueva)
        self.assertTrue(segunda.movida_a_mano)

    def test_mover_una_visita_lejana_no_se_come_las_de_en_medio(self):
        """Lo movido a mano no es ancla del calculo, aunque sea posterior.

        Pasaba: se corria a mano la visita de 2028, se registraba la de 2026 y
        las de 2027 desaparecian del calendario. El calculo arrancaba despues
        de la fecha movida y se saltaba dos anios de preventivos, sin que nada
        lo dijera: el aparato simplemente dejaba de aparecer.
        """
        plan = self._plan()
        visitas = list(plan.visitas.order_by("fecha_programada"))
        self.assertGreaterEqual(len(visitas), 4)

        lejana = visitas[3]
        mover_visita(lejana, lejana.fecha_programada + datetime.timedelta(days=20))
        registrar_realizacion(visitas[0], timezone.localdate())

        quedan = plan.visitas.filter(
            estado=EstadoVisitaPreventiva.PROGRAMADA
        ).count()

        self.assertGreaterEqual(
            quedan, 3, "la visita movida se comió las intermedias"
        )

    def test_no_se_duplica_la_visita_que_ocupa_el_hueco_de_una_movida(self):
        """Si no, el tecnico tiene dos visitas al mismo aparato a pocos dias."""
        plan = self._plan()
        visitas = list(plan.visitas.order_by("fecha_programada"))
        segunda = visitas[1]

        # Se corre tres dias: sigue siendo la misma visita, no otra.
        mover_visita(segunda, segunda.fecha_programada + datetime.timedelta(days=3))
        registrar_realizacion(visitas[0], timezone.localdate())

        cerca = plan.visitas.filter(
            estado=EstadoVisitaPreventiva.PROGRAMADA,
            fecha_programada__gte=segunda.fecha_programada
            - datetime.timedelta(days=20),
            fecha_programada__lte=segunda.fecha_programada
            + datetime.timedelta(days=20),
        ).count()

        self.assertEqual(cerca, 1)

    def test_no_se_puede_registrar_dos_veces_la_misma_visita(self):
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()
        registrar_realizacion(primera, timezone.localdate())

        with self.assertRaises(ValueError):
            registrar_realizacion(primera, timezone.localdate())

    def test_omitir_exige_motivo(self):
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()

        with self.assertRaises(ValueError):
            omitir_visita(primera, "   ")

    def test_omitir_deja_dicho_por_que(self):
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()

        omitir_visita(primera, "La sala estaba cerrada por obra.")
        primera.refresh_from_db()

        self.assertEqual(primera.estado, EstadoVisitaPreventiva.OMITIDA)
        self.assertIn("obra", primera.observaciones)

    def test_desactivar_el_plan_vacia_el_calendario_pero_no_el_historial(self):
        plan = self._plan()
        primera = plan.visitas.order_by("fecha_programada").first()
        registrar_realizacion(primera, timezone.localdate())

        plan.activo = False
        plan.save()
        regenerar_visitas(plan)

        self.assertEqual(
            plan.visitas.filter(estado=EstadoVisitaPreventiva.PROGRAMADA).count(),
            0,
        )
        self.assertEqual(
            plan.visitas.filter(estado=EstadoVisitaPreventiva.REALIZADA).count(),
            1,
        )

    def test_sin_trabajar_fin_de_semana_ninguna_visita_cae_en_sabado(self):
        plan = self._plan(trabaja_fines_de_semana=False)

        for visita in plan.visitas.all():
            self.assertLess(
                visita.fecha_programada.weekday(),
                5,
                "quedó una visita en fin de semana: %s" % visita.fecha_programada,
            )

    def test_una_visita_realizada_necesita_su_fecha(self):
        plan = self._plan()
        visita = plan.visitas.first()
        visita.estado = EstadoVisitaPreventiva.REALIZADA

        with self.assertRaises(ValidationError):
            visita.save()


class CatalogoDeActividadesTests(TestCase):
    """El catalogo que se llena con el uso, no con una importacion."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_actividades",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)
        cls.tipo = cls.dispositivo.tipo

    def test_la_misma_linea_escrita_distinto_es_una_sola(self):
        """Sin esto el catalogo se llena de variantes y la sugerencia no sirve."""
        primera = actividades_service.registrar_actividad("Limpieza general")
        segunda = actividades_service.registrar_actividad("limpieza general.")
        tercera = actividades_service.registrar_actividad("  LIMPIEZA GENERAL  ")

        self.assertEqual(primera.pk, segunda.pk)
        self.assertEqual(primera.pk, tercera.pk)
        self.assertEqual(ActividadMantenimiento.objects.count(), 1)

    def test_las_tildes_no_crean_una_actividad_nueva(self):
        primera = actividades_service.registrar_actividad("Inspección de housing")
        segunda = actividades_service.registrar_actividad("Inspeccion de housing")

        self.assertEqual(primera.pk, segunda.pk)

    def test_se_guarda_el_texto_tal_como_se_escribio(self):
        """La clave normaliza para comparar; lo que se imprime es lo escrito."""
        actividad = actividades_service.registrar_actividad(
            "Calibración del equipo"
        )

        self.assertEqual(actividad.nombre, "Calibración del equipo")

    def test_cada_uso_suma(self):
        actividades_service.registrar_actividad("Revision de baterias")
        actividad = actividades_service.registrar_actividad("Revision de baterias")

        self.assertEqual(actividad.veces_usada, 2)

    def test_el_uso_queda_ligado_al_tipo_de_equipo(self):
        actividad = actividades_service.registrar_actividad(
            "Revision de cintas", tipo=self.tipo
        )

        self.assertTrue(
            ActividadTipoDispositivo.objects.filter(
                actividad=actividad, tipo=self.tipo
            ).exists()
        )

    def test_el_catalogo_nace_vacio(self):
        """No se importa nada: la hoja de calculo traia tareas contaminadas."""
        self.assertEqual(ActividadMantenimiento.objects.count(), 0)

    def test_no_se_sugiere_con_dos_letras(self):
        actividades_service.registrar_actividad("Limpieza general", tipo=self.tipo)

        self.assertEqual(actividades_service.sugerir("li", tipo=self.tipo), [])

    def test_sugiere_lo_que_ya_se_escribio(self):
        actividades_service.registrar_actividad("Limpieza general", tipo=self.tipo)

        sugerencias = actividades_service.sugerir("limp", tipo=self.tipo)

        self.assertEqual(len(sugerencias), 1)
        self.assertEqual(sugerencias[0].nombre, "Limpieza general")

    def test_sugiere_buscando_sin_tildes(self):
        actividades_service.registrar_actividad(
            "Inspección externa del equipo", tipo=self.tipo
        )

        self.assertTrue(actividades_service.sugerir("inspeccion", tipo=self.tipo))

    def test_lo_mas_usado_sale_primero(self):
        actividades_service.registrar_actividad("Revision de pantalla", tipo=self.tipo)
        for _ in range(3):
            actividades_service.registrar_actividad(
                "Revision de baterias", tipo=self.tipo
            )

        sugerencias = actividades_service.sugerir("revision", tipo=self.tipo)

        self.assertEqual(sugerencias[0].nombre, "Revision de baterias")

    def test_una_actividad_vacia_no_entra(self):
        with self.assertRaises(ValueError):
            actividades_service.registrar_actividad("   ")

    def test_una_actividad_de_tres_letras_no_entra(self):
        """Una linea que no se entiende despues no documenta nada."""
        with self.assertRaises(ValidationError):
            ActividadMantenimiento(nombre="abc").save()


class OrdenDeTrabajoTests(TestCase):
    """La hoja: su numero, que admite y que no."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_orden",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)
        cls.tipo = cls.dispositivo.tipo

    def _orden(self, **extra):
        datos = {
            "tipo": self.tipo,
            "fecha": timezone.localdate(),
            "operario": self.usuario,
            "creado_por": self.usuario,
        }
        datos.update(extra)
        orden = OrdenTrabajoMantenimiento(**datos)
        orden.save()

        return orden

    def test_el_numero_lleva_el_prefijo_de_su_serie(self):
        """Sin prefijo, el 7 de mantenimiento y el 7 de baja se escriben igual."""
        orden = self._orden()

        self.assertTrue(orden.numero_orden.startswith("OTM-"))
        self.assertNotEqual(
            OrdenTrabajoMantenimiento.PREFIJO,
            OrdenTrabajoBajaDispositivo.PREFIJO,
        )

    def test_el_anio_del_numero_es_el_del_cierre(self):
        """El numero se entrega al cerrar: es de la serie de ese anio."""
        orden = self._orden(fecha=datetime.date(2025, 12, 20))
        self.assertNotIn("-2025-", orden.numero_orden)

        orden.estado = EstadoOrdenTrabajo.CERRADA
        orden.fecha_cierre = timezone.make_aware(datetime.datetime(2026, 1, 8, 9, 0))
        orden.save()

        self.assertIn("-2026-", orden.numero_orden)

    def test_la_fecha_del_trabajo_no_puede_ser_futura(self):
        with self.assertRaises(ValidationError):
            self._orden(fecha=timezone.localdate() + datetime.timedelta(days=1))

    def test_la_solicitud_en_papel_exige_quien_la_pidio(self):
        """Si no, no hay a quien volver cuando falte un dato de la hoja."""
        with self.assertRaises(ValidationError):
            self._orden(origen=OrigenOrdenTrabajo.PAPEL)

    def test_la_solicitud_no_puede_ser_posterior_al_trabajo(self):
        with self.assertRaises(ValidationError):
            self._orden(
                origen=OrigenOrdenTrabajo.PAPEL,
                solicitado_por="Jefa de laboratorio",
                fecha=timezone.localdate() - datetime.timedelta(days=3),
                fecha_solicitud=timezone.localdate(),
            )

    def test_el_equipo_tiene_que_ser_del_tipo_de_la_hoja(self):
        """La lista de actividades es comun: mezclar tipos la vuelve mentira."""
        otro_usuario = User.objects.create_user(
            username="zz_orden_otro", password="x"
        )
        otro = _dispositivo_de_prueba(otro_usuario)
        orden = self._orden()

        with self.assertRaises(ValidationError):
            EquipoEnOrdenTrabajo(orden=orden, dispositivo=otro).save()

    def test_el_motor_rechaza_el_mismo_equipo_dos_veces(self):
        """Dos personas llenando la hoja a la vez pasan las dos el clean()."""
        orden = self._orden()
        EquipoEnOrdenTrabajo.objects.create(
            orden=orden, dispositivo=self.dispositivo
        )

        with self.assertRaises(IntegrityError):
            EquipoEnOrdenTrabajo.objects.bulk_create(
                [EquipoEnOrdenTrabajo(orden=orden, dispositivo=self.dispositivo)]
            )

    def test_la_hora_final_va_despues_de_la_de_inicio(self):
        orden = self._orden()

        with self.assertRaises(ValidationError):
            EquipoEnOrdenTrabajo(
                orden=orden,
                dispositivo=self.dispositivo,
                hora_inicio=datetime.time(10, 0),
                hora_final=datetime.time(9, 0),
            ).save()

    def test_los_minutos_salen_de_las_horas(self):
        orden = self._orden()
        fila = EquipoEnOrdenTrabajo.objects.create(
            orden=orden,
            dispositivo=self.dispositivo,
            hora_inicio=datetime.time(9, 15),
            hora_final=datetime.time(10, 0),
        )

        self.assertEqual(fila.minutos, 45)

    def test_la_linea_impresa_incluye_el_detalle(self):
        orden = self._orden()
        actividad = actividades_service.registrar_actividad("Cambio de filtro")
        linea = ActividadEnOrdenTrabajo.objects.create(
            orden=orden,
            actividad=actividad,
            detalle="filtro de entrada, estaba saturado",
            registrado_por=self.usuario,
        )

        self.assertIn("Cambio de filtro", linea.texto)
        self.assertIn("saturado", linea.texto)


class PantallasDeMantenimientoTests(TestCase):
    """Que las pantallas abran. Una pantalla sin prueba se rompe sin aviso."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_pantallas_mant",
            password="clave-de-prueba",
        )
        _dar_area(cls.usuario)
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)

    def setUp(self):
        self.client.force_login(self.usuario)

    def test_el_panel_abre(self):
        respuesta = self.client.get(reverse("panel_mantenimiento_equipos"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Preventivos atrasados")

    def test_el_calendario_abre(self):
        respuesta = self.client.get(reverse("calendario_mantenimiento_equipos"))

        self.assertEqual(respuesta.status_code, 200)

    def test_un_mes_ilegible_no_rompe_el_calendario(self):
        """Se muestra el mes en curso, que es lo que se queria ver."""
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"), {"mes": "marzo"}
        )

        self.assertEqual(respuesta.status_code, 200)

    def test_la_pantalla_de_programar_abre(self):
        respuesta = self.client.get(
            reverse("programar_mantenimiento_equipos", args=[self.dispositivo.pk])
        )

        self.assertEqual(respuesta.status_code, 200)

    def test_el_listado_de_ordenes_abre(self):
        respuesta = self.client.get(reverse("listado_ordenes_equipos"))

        self.assertEqual(respuesta.status_code, 200)

    def test_la_hoja_de_trabajo_abre(self):
        orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=self.dispositivo.tipo,
            fecha=timezone.localdate(),
            operario=self.usuario,
            creado_por=self.usuario,
        )

        respuesta = self.client.get(
            reverse("orden_trabajo_equipos", args=[orden.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, orden.numero_orden)

    def test_la_hoja_imprimible_abre(self):
        orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=self.dispositivo.tipo,
            fecha=timezone.localdate(),
            operario=self.usuario,
            creado_por=self.usuario,
        )

        respuesta = self.client.get(
            reverse("imprimir_orden_equipos", args=[orden.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Relación de equipos")

    def test_programar_crea_el_plan_y_su_calendario(self):
        respuesta = self.client.post(
            reverse("programar_mantenimiento_equipos", args=[self.dispositivo.pk]),
            {
                "responsable": self.usuario.pk,
                "frecuencia_meses": 6,
                "fecha_inicio": (
                    timezone.localdate() + datetime.timedelta(days=10)
                ).isoformat(),
                "trabaja_fines_de_semana": "",
                "observaciones": "",
            },
        )

        self.assertEqual(respuesta.status_code, 302)

        plan = PlanMantenimiento.objects.get(dispositivo=self.dispositivo)
        self.assertGreaterEqual(plan.visitas.count(), 4)

    def test_la_primera_visita_no_puede_quedar_en_el_pasado(self):
        respuesta = self.client.post(
            reverse("programar_mantenimiento_equipos", args=[self.dispositivo.pk]),
            {
                "responsable": self.usuario.pk,
                "frecuencia_meses": 6,
                "fecha_inicio": (
                    timezone.localdate() - datetime.timedelta(days=1)
                ).isoformat(),
                "trabaja_fines_de_semana": "",
                "observaciones": "",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(
            PlanMantenimiento.objects.filter(dispositivo=self.dispositivo).exists()
        )

    def test_la_ficha_del_equipo_dice_que_no_tiene_plan(self):
        respuesta = self.client.get(
            reverse("detalle_dispositivo_equipos", args=[self.dispositivo.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Sin plan de mantenimiento")


class ActividadesEnLaHojaTests(TestCase):
    """Escribir lo que se hizo, linea por linea y sin recargar."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_hoja",
            password="clave-de-prueba",
        )
        _dar_area(cls.usuario)
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)

    def setUp(self):
        self.client.force_login(self.usuario)
        self.orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=self.dispositivo.tipo,
            fecha=timezone.localdate(),
            operario=self.usuario,
            creado_por=self.usuario,
        )

    def _agregar(self, nombre, detalle=""):
        return self.client.post(
            reverse("agregar_actividad_orden_equipos", args=[self.orden.pk]),
            data=json.dumps({"nombre": nombre, "detalle": detalle}),
            content_type="application/json",
        )

    def test_escribir_una_actividad_la_agrega_a_la_hoja(self):
        respuesta = self._agregar("Limpieza general del equipo")

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(self.orden.actividades.count(), 1)

    def test_escribir_una_actividad_la_guarda_en_el_catalogo(self):
        """Es lo que hace que la proxima vez se pueda sugerir."""
        self._agregar("Revision del cable de alimentacion")

        self.assertTrue(
            ActividadMantenimiento.objects.filter(
                clave=normalizar_actividad("Revision del cable de alimentacion")
            ).exists()
        )

    def test_la_respuesta_avisa_de_que_la_linea_es_nueva(self):
        datos = self._agregar("Verificacion de la valvula de seguridad").json()

        self.assertTrue(datos["linea"]["nueva_en_catalogo"])

    def test_la_segunda_vez_ya_no_es_nueva(self):
        self._agregar("Limpieza general del equipo")

        otra_orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=self.dispositivo.tipo,
            fecha=timezone.localdate(),
            operario=self.usuario,
            creado_por=self.usuario,
        )
        respuesta = self.client.post(
            reverse("agregar_actividad_orden_equipos", args=[otra_orden.pk]),
            data=json.dumps({"nombre": "limpieza general del equipo"}),
            content_type="application/json",
        )

        self.assertFalse(respuesta.json()["linea"]["nueva_en_catalogo"])

    def test_la_misma_linea_dos_veces_en_la_hoja_se_rechaza_con_un_motivo(self):
        self._agregar("Limpieza general del equipo")
        respuesta = self._agregar("Limpieza general del equipo")

        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("último paso", respuesta.json()["error"])

    def test_las_lineas_conservan_el_orden_en_que_se_trabajo(self):
        self._agregar("Inspeccion externa del equipo")
        self._agregar("Revision del cable de alimentacion")
        self._agregar("Limpieza general del equipo")

        posiciones = list(
            self.orden.actividades.order_by("posicion").values_list(
                "posicion", flat=True
            )
        )

        self.assertEqual(posiciones, [1, 2, 3])

    def test_una_linea_demasiado_corta_se_rechaza(self):
        respuesta = self._agregar("ok")

        self.assertEqual(respuesta.status_code, 400)

    def test_quitar_una_linea_no_la_borra_del_catalogo(self):
        """La palabra ya forma parte del vocabulario del taller."""
        self._agregar("Limpieza general del equipo")
        linea = self.orden.actividades.first()

        respuesta = self.client.post(
            reverse("quitar_actividad_orden_equipos", args=[linea.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(self.orden.actividades.count(), 0)
        self.assertEqual(ActividadMantenimiento.objects.count(), 1)

    def test_el_autocompletado_responde(self):
        self._agregar("Limpieza general del equipo")

        respuesta = self.client.get(
            reverse("sugerir_actividades_equipos"),
            {"q": "limpieza", "tipo": self.dispositivo.tipo_id},
        )

        self.assertEqual(respuesta.status_code, 200)
        nombres = [s["nombre"] for s in respuesta.json()["sugerencias"]]
        self.assertIn("Limpieza general del equipo", nombres)

    def test_agregar_un_equipo_a_la_hoja(self):
        respuesta = self.client.post(
            reverse("agregar_equipo_orden_equipos", args=[self.orden.pk]),
            {
                "dispositivo": self.dispositivo.pk,
                "ambiente": "SALA 3",
                "hora_inicio": "09:00",
                "hora_final": "09:40",
                "observaciones": "",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()["fila"]["minutos"], 40)

    def test_no_se_puede_cerrar_una_hoja_sin_equipos(self):
        self._agregar("Limpieza general del equipo")

        self.client.post(reverse("cerrar_orden_equipos", args=[self.orden.pk]))
        self.orden.refresh_from_db()

        self.assertEqual(self.orden.estado, EstadoOrdenTrabajo.ABIERTA)

    def test_no_se_puede_cerrar_una_hoja_que_no_dice_que_se_hizo(self):
        EquipoEnOrdenTrabajo.objects.create(
            orden=self.orden, dispositivo=self.dispositivo
        )

        self.client.post(reverse("cerrar_orden_equipos", args=[self.orden.pk]))
        self.orden.refresh_from_db()

        self.assertEqual(self.orden.estado, EstadoOrdenTrabajo.ABIERTA)

    def test_una_hoja_completa_se_cierra(self):
        EquipoEnOrdenTrabajo.objects.create(
            orden=self.orden, dispositivo=self.dispositivo
        )
        self._agregar("Limpieza general del equipo")

        self.client.post(reverse("cerrar_orden_equipos", args=[self.orden.pk]))
        self.orden.refresh_from_db()

        self.assertEqual(self.orden.estado, EstadoOrdenTrabajo.CERRADA)
        self.assertEqual(self.orden.cerrada_por, self.usuario)

    def test_una_hoja_cerrada_ya_no_admite_lineas(self):
        EquipoEnOrdenTrabajo.objects.create(
            orden=self.orden, dispositivo=self.dispositivo
        )
        self._agregar("Limpieza general del equipo")
        self.client.post(reverse("cerrar_orden_equipos", args=[self.orden.pk]))

        respuesta = self._agregar("Revision del cable de alimentacion")

        self.assertEqual(respuesta.status_code, 400)


class RegistrarVisitaDesdeElCalendarioTests(TestCase):
    """Registrar una visita abre la hoja, y varias visitas comparten hoja."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_registrar",
            password="clave-de-prueba",
        )
        _dar_area(cls.usuario)
        cls.primero = _dispositivo_de_prueba(cls.usuario)

        # Un segundo equipo del mismo tipo: es el caso de la salida a revisar
        # cinco monitores de la misma sala.
        cls.segundo = Dispositivo.objects.create(
            tipo=cls.primero.tipo,
            marca=cls.primero.marca,
            modelo=cls.primero.modelo,
            modalidad_procedencia=cls.primero.modalidad_procedencia,
            procedencia=cls.primero.procedencia,
            area=cls.primero.area,
            creado_por=cls.usuario,
            modificado_por=cls.usuario,
        )

    def setUp(self):
        self.client.force_login(self.usuario)

    def _plan_de(self, dispositivo):
        return crear_plan(
            dispositivo=dispositivo,
            responsable=self.usuario,
            frecuencia_meses=6,
            fecha_inicio=timezone.localdate() + datetime.timedelta(days=10),
            trabaja_fines_de_semana=True,
            creado_por=self.usuario,
        )

    def test_registrar_una_visita_abre_la_hoja(self):
        plan = self._plan_de(self.primero)
        visita = plan.proxima_visita

        respuesta = self.client.post(
            reverse("realizar_visita_equipos", args=[visita.pk]),
            {
                "fecha_realizada": timezone.localdate().isoformat(),
                "observaciones": "",
            },
        )

        self.assertEqual(respuesta.status_code, 302)

        visita.refresh_from_db()
        self.assertEqual(visita.estado, EstadoVisitaPreventiva.REALIZADA)
        self.assertIsNotNone(visita.orden_id)
        self.assertIn(str(visita.orden_id), respuesta["Location"])

    def test_dos_equipos_del_mismo_tipo_el_mismo_dia_comparten_hoja(self):
        """Una salida a revisar cinco monitores es una hoja, no cinco."""
        hoy = timezone.localdate().isoformat()

        for dispositivo in (self.primero, self.segundo):
            plan = self._plan_de(dispositivo)
            self.client.post(
                reverse("realizar_visita_equipos", args=[plan.proxima_visita.pk]),
                {"fecha_realizada": hoy, "observaciones": ""},
            )

        self.assertEqual(OrdenTrabajoMantenimiento.objects.count(), 1)
        self.assertEqual(
            OrdenTrabajoMantenimiento.objects.first().equipos.count(), 2
        )

    def test_mover_una_visita_desde_el_calendario(self):
        plan = self._plan_de(self.primero)
        visita = plan.proxima_visita
        nueva = visita.fecha_programada + datetime.timedelta(days=7)

        respuesta = self.client.post(
            reverse("mover_visita_equipos", args=[visita.pk]),
            data=json.dumps({"fecha": nueva.isoformat()}),
            content_type="application/json",
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()["fecha"], nueva.isoformat())

    def test_no_se_puede_mover_una_visita_al_pasado(self):
        """Seria registrarla como hecha por la puerta de atras."""
        plan = self._plan_de(self.primero)
        visita = plan.proxima_visita

        respuesta = self.client.post(
            reverse("mover_visita_equipos", args=[visita.pk]),
            data=json.dumps(
                {
                    "fecha": (
                        timezone.localdate() - datetime.timedelta(days=1)
                    ).isoformat()
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(respuesta.status_code, 400)

    def test_un_equipo_que_entro_por_el_calendario_no_se_quita_de_la_hoja(self):
        plan = self._plan_de(self.primero)
        visita = plan.proxima_visita
        self.client.post(
            reverse("realizar_visita_equipos", args=[visita.pk]),
            {
                "fecha_realizada": timezone.localdate().isoformat(),
                "observaciones": "",
            },
        )

        visita.refresh_from_db()
        fila = visita.orden.equipos.first()

        respuesta = self.client.post(
            reverse("quitar_equipo_orden_equipos", args=[fila.pk])
        )

        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(visita.orden.equipos.count(), 1)


class PermisosDeMantenimientoTests(TestCase):
    """Quien no tiene el permiso no pasa, y los puntos JSON lo dicen en JSON."""

    @classmethod
    def setUpTestData(cls):
        cls.con_permiso = User.objects.create_superuser(
            username="zz_permiso_si",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.con_permiso)

        # Un usuario sin rol ni unidad: existe, inicia sesion, y no tiene
        # ningun permiso del modulo.
        cls.sin_permiso = User.objects.create_user(
            username="zz_permiso_no",
            password="clave-de-prueba",
        )
        cls.orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=cls.dispositivo.tipo,
            fecha=timezone.localdate(),
            operario=cls.con_permiso,
            creado_por=cls.con_permiso,
        )

    def test_sin_permiso_el_punto_json_responde_403_en_json(self):
        """Un redirect a HTML llegaria como un trozo que el JavaScript no lee."""
        self.client.force_login(self.sin_permiso)

        respuesta = self.client.post(
            reverse("agregar_actividad_orden_equipos", args=[self.orden.pk]),
            data=json.dumps({"nombre": "Limpieza general del equipo"}),
            content_type="application/json",
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertIn("error", respuesta.json())

    def test_sin_permiso_la_pantalla_lleva_a_acceso_denegado(self):
        self.client.force_login(self.sin_permiso)

        respuesta = self.client.get(reverse("panel_mantenimiento_equipos"))

        self.assertEqual(respuesta.status_code, 302)

    def test_el_get_no_cambia_nada_en_un_punto_json(self):
        """Un GET que modificara dejaria la hoja a merced de un enlace."""
        self.client.force_login(self.con_permiso)

        respuesta = self.client.get(
            reverse("agregar_actividad_orden_equipos", args=[self.orden.pk])
        )

        self.assertEqual(respuesta.status_code, 405)


class AreaDelUsuarioTests(TestCase):
    """El area sale del perfil de unidad; nunca concede permisos."""

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        admin = User.objects.create_user("area_admin", password="x")

        def unidad(nombre):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={"creado_por": admin, "modificado_por": admin},
            )[0]

        def usuario(nombre, *unidades):
            u = User.objects.create_user(nombre, password="x")
            for un in unidades:
                PerfilUnidad.objects.create(
                    usuario=u, servicio_unidad=unidad(un), rol="digitador"
                )
            return u

        cls.usuario_biomedico = usuario("area_bio", "BIOMEDICO")
        cls.usuario_sin_perfil = usuario("area_nada")
        cls.usuario_de_admision = usuario("area_adm", "ADMISION")
        # Se crea primero la ajena y luego la de mantenimiento: el resultado
        # no puede depender del orden de insercion.
        cls.usuario_con_dos_perfiles = usuario(
            "area_dos", "SOPORTE TECNOLOGICO", "BIOMEDICO"
        )

    def test_usuario_de_biomedico_tiene_su_area(self):
        self.assertEqual(area_de(self.usuario_biomedico), "BIOMEDICO")

    def test_cada_area_va_sola(self):
        """Las tres estan separadas: ninguna arrastra a otra.

        Antes biomedico y mantenimiento compartian cola y numeracion. Ya no:
        cada area ve y numera solo lo suyo.
        """
        from usuario.models import PerfilUnidad

        for nombre in ("BIOMEDICO", "MANTENIMIENTO", "SOPORTE TECNOLOGICO"):
            with self.subTest(area=nombre):
                cuenta = User.objects.create_user(f"solo_{nombre[:5]}", password="x")
                unidad, _ = Unidad.objects.get_or_create(
                    nombre_unidad=nombre,
                    defaults={
                        "creado_por": cuenta,
                        "modificado_por": cuenta,
                    },
                )
                PerfilUnidad.objects.create(
                    usuario=cuenta, servicio_unidad=unidad, rol="digitador"
                )
                self.assertEqual(areas_del_usuario(cuenta), (nombre,))

    def test_cada_area_lleva_su_propio_prefijo(self):
        prefijos = {
            prefijo_de_area(nombre)
            for nombre in ("BIOMEDICO", "MANTENIMIENTO", "SOPORTE TECNOLOGICO")
        }
        self.assertEqual(len(prefijos), 3)
        self.assertEqual(prefijo_de_area("BIOMEDICO"), "B")

    def test_usuario_sin_perfil_no_tiene_area(self):
        # Review Focus 1: no revienta y no ve todo.
        self.assertIsNone(area_de(self.usuario_sin_perfil))
        self.assertEqual(areas_del_usuario(self.usuario_sin_perfil), ())

    def test_usuario_de_unidad_ajena_no_tiene_area(self):
        # Review Focus 1: ADMISION no es area de mantenimiento.
        self.assertIsNone(area_de(self.usuario_de_admision))

    def test_con_varios_perfiles_gana_el_de_mantenimiento(self):
        # Review Focus 2: determinista, no el primero que devuelva la base.
        self.assertEqual(area_de(self.usuario_con_dos_perfiles), "BIOMEDICO")


class AreaDelEquipoTests(TestCase):
    """El area del equipo sale de quien lo registra; nadie la elige."""

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.admin = User.objects.create_superuser("zz_area_admin", password="x")
        cls.unidad_biomedico = Unidad.objects.create(
            nombre_unidad="BIOMEDICO",
            nombre_corto_unidad="BIO",
            creado_por=cls.admin,
            modificado_por=cls.admin,
        )
        # Superusuario para pasar el permiso de edicion; lo que se prueba es
        # el area, que viene del perfil y no del permiso.
        cls.usuario_biomedico = User.objects.create_superuser(
            "zz_area_bio", password="x"
        )
        PerfilUnidad.objects.create(
            usuario=cls.usuario_biomedico,
            servicio_unidad=cls.unidad_biomedico,
            rol="digitador",
        )
        cls.tipo = TipoDispositivo.objects.create(
            nombre="MONITOR",
            categoria=CategoriaEquipo.objects.get(nombre="MEDICO"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.procedencia = Procedencia.objects.create(
            nombre="PROVEEDOR",
            tipo=TipoProcedencia.EMPRESA,
        )
        cls.empleado = Empleado.objects.create(
            dni="0801199099999",
            primer_nombre="ANA",
            primer_apellido="LOPEZ",
            estado=EstadoRegistro.ACTIVO,
            creado_por=cls.admin,
            modificado_por=cls.admin,
        )
        cls.ubicacion = ExpedienteUbicacion.objects.create(
            unidad_no_clinica=cls.unidad_biomedico,
            tipo=ExpedienteUbicacion.TIPO_NO_CLINICA,
        )

    def _alta(self, usuario):
        """Registra un equipo por la vista, como lo haria el usuario."""
        from io import BytesIO
        from unittest import mock

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        imagen = BytesIO()
        Image.new("RGB", (4, 4)).save(imagen, "WEBP")
        datos = {
            "tipo": self.tipo.pk,
            "modalidad_procedencia": ModalidadProcedencia.COMPRA,
            "procedencia": self.procedencia.pk,
            "estado": EstadoDispositivo.OPERATIVO,
            "criticidad": CriticidadDispositivo.MEDIA,
            "ubicacion": self.ubicacion.pk,
            "responsable": self.empleado.pk,
            "foto_general": SimpleUploadedFile(
                "foto.webp", imagen.getvalue(), content_type="image/webp"
            ),
        }
        self.client.force_login(usuario)
        # La foto va a otro servidor; aqui solo importa que el alta termine.
        with mock.patch(
            "equipos.views_inventario.MediaService.subir_imagen_dispositivo",
            return_value={"ok": True},
        ):
            respuesta = self.client.post(
                reverse("registrar_dispositivo_equipos"), datos
            )
        self.assertEqual(respuesta.status_code, 302, getattr(respuesta, "context", None) and respuesta.context["form"].errors)
        return Dispositivo.objects.get()

    def test_el_alta_toma_el_area_de_quien_registra(self):
        dispositivo = self._alta(usuario=self.usuario_biomedico)
        self.assertEqual(dispositivo.area, self.unidad_biomedico)

    def test_no_se_puede_borrar_una_unidad_con_equipos(self):
        self._alta(usuario=self.usuario_biomedico)
        with self.assertRaises(ProtectedError):
            self.unidad_biomedico.delete()

    def test_el_formulario_ya_no_pide_el_area(self):
        self.assertNotIn("area_gestora", DispositivoCreateForm().fields)
        self.assertNotIn("area", DispositivoCreateForm().fields)


class AislamientoPorAreaTests(TestCase):
    """Cada area ve y opera lo suyo; el area no concede permisos.

    Los usuarios llevan dos perfiles, como en produccion: EQ (que es lo que
    abre el modulo) y su area (que dice de quien es el trabajo).
    """

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.root = User.objects.create_superuser("zz_aisl_root", password="x")

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.root,
                    "modificado_por": cls.root,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")
        cls.u_bio = unidad("BIOMEDICO", "BIO")
        cls.u_mant = unidad("MANTENIMIENTO", "MAN")

        def usuario(nombre, rol, area=None):
            u = User.objects.create_user(nombre, password="x")
            PerfilUnidad.objects.create(
                usuario=u, servicio_unidad=cls.eq, rol=rol
            )
            if area is not None:
                PerfilUnidad.objects.create(
                    usuario=u, servicio_unidad=area, rol=rol
                )
            return u

        cls.usuario_soporte = usuario("zz_aisl_soporte", "digitador", cls.u_soporte)
        cls.usuario_biomedico = usuario("zz_aisl_bio", "digitador", cls.u_bio)
        cls.usuario_mantenimiento = usuario("zz_aisl_man", "digitador", cls.u_mant)
        cls.usuario_sin_area = usuario("zz_aisl_sin", "digitador")
        cls.usuario_admin = usuario("zz_aisl_admin", "admin")

        hoy = timezone.localdate()

        def visita_en(area, creador):
            dispositivo = _dispositivo_de_prueba(creador)
            dispositivo.area = area
            dispositivo.save()
            plan = _plan_en(
                dispositivo,
                responsable=creador,
                frecuencia_meses=6,
                fecha_inicio=hoy + datetime.timedelta(days=30),
                trabaja_fines_de_semana=True,
                creado_por=creador,
            )
            visita = plan.visitas.order_by("fecha_programada").first()
            # Vencida, para que cuente como atrasada en el panel.
            VisitaPreventiva.objects.filter(pk=visita.pk).update(
                fecha_programada=hoy - datetime.timedelta(days=3)
            )
            visita.refresh_from_db()
            return visita

        cls.visita_de_biomedico = visita_en(cls.u_bio, cls.usuario_biomedico)
        cls.visita_de_soporte = visita_en(cls.u_soporte, cls.usuario_soporte)
        cls.visita_sin_area = visita_en(None, cls.usuario_sin_area)

    def _estado_de(self, visita):
        visita.refresh_from_db()
        return visita.estado, visita.fecha_programada

    def test_no_puede_realizar_la_visita_de_otra_area(self):
        # Review Focus 5: URL escrita a mano.
        self.client.force_login(self.usuario_soporte)
        antes = self._estado_de(self.visita_de_biomedico)
        respuesta = self.client.post(
            reverse("realizar_visita_equipos", args=[self.visita_de_biomedico.pk]),
            {"fecha_realizada": timezone.localdate().isoformat()},
        )
        self.assertIn(respuesta.status_code, (302, 403))
        self.assertEqual(self._estado_de(self.visita_de_biomedico), antes)
        self.assertEqual(
            self.visita_de_biomedico.estado, EstadoVisitaPreventiva.PROGRAMADA
        )
        self.assertFalse(
            OrdenTrabajoMantenimiento.objects.filter(
                equipos__dispositivo=self.visita_de_biomedico.plan.dispositivo
            ).exists()
        )

    def test_no_puede_mover_la_visita_de_otra_area(self):
        self.client.force_login(self.usuario_soporte)
        antes = self._estado_de(self.visita_de_biomedico)
        respuesta = self.client.post(
            reverse("mover_visita_equipos", args=[self.visita_de_biomedico.pk]),
            data=json.dumps({"fecha": "2027-01-15"}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(self._estado_de(self.visita_de_biomedico), antes)

    def test_no_puede_omitir_la_visita_de_otra_area(self):
        self.client.force_login(self.usuario_soporte)
        antes = self._estado_de(self.visita_de_biomedico)
        respuesta = self.client.post(
            reverse("omitir_visita_equipos", args=[self.visita_de_biomedico.pk]),
            data=json.dumps({"motivo": "no se pudo"}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(self._estado_de(self.visita_de_biomedico), antes)

    def test_si_puede_omitir_la_de_su_area(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.post(
            reverse("omitir_visita_equipos", args=[self.visita_de_soporte.pk]),
            data=json.dumps({"motivo": "equipo en reparacion"}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 200)
        self.visita_de_soporte.refresh_from_db()
        self.assertEqual(
            self.visita_de_soporte.estado, EstadoVisitaPreventiva.OMITIDA
        )

    def test_la_visita_de_un_equipo_sin_area_no_es_de_nadie(self):
        # Un equipo sin area no pertenece a ningun grupo: solo quien ve todas
        # las areas puede tocarlo.
        self.client.force_login(self.usuario_sin_area)
        antes = self._estado_de(self.visita_sin_area)
        respuesta = self.client.post(
            reverse("mover_visita_equipos", args=[self.visita_sin_area.pk]),
            data=json.dumps({"fecha": "2027-01-15"}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(self._estado_de(self.visita_sin_area), antes)

        self.client.force_login(self.usuario_admin)
        respuesta = self.client.post(
            reverse("omitir_visita_equipos", args=[self.visita_sin_area.pk]),
            data=json.dumps({"motivo": "admin"}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 200)

    def test_el_calendario_de_otro_responsable_exige_ser_admin(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"),
            {"responsable": self.usuario_biomedico.pk},
        )
        self.assertEqual(respuesta.context["responsable_elegido"], self.usuario_soporte)

    def test_el_admin_tampoco_ve_el_de_otra_area(self):
        self.client.force_login(self.usuario_admin)
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"),
            {"responsable": self.usuario_biomedico.pk},
        )
        self.assertEqual(respuesta.context["responsable_elegido"], self.usuario_admin)

    def test_mantenimiento_no_ve_el_calendario_de_biomedico(self):
        """Las tres areas estan separadas, tambien estas dos.

        Compartian cola y numeracion; ya no. Pedir el calendario de alguien
        de otra area no da error: da su propio calendario, que es lo que se
        le puede mostrar.
        """
        self.client.force_login(self.usuario_mantenimiento)
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"),
            {"responsable": self.usuario_biomedico.pk},
        )
        self.assertNotEqual(
            respuesta.context["responsable_elegido"], self.usuario_biomedico
        )

    def test_el_selector_de_responsables_solo_lista_su_grupo(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("calendario_mantenimiento_equipos"))
        self.assertEqual(
            [u.pk for u in respuesta.context["responsables"]],
            [self.usuario_soporte.pk],
        )

    def test_el_panel_solo_cuenta_lo_de_su_grupo(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("panel_mantenimiento_equipos"))
        self.assertNotIn(self.visita_de_biomedico, respuesta.context["atrasadas"])
        self.assertNotIn(self.visita_sin_area, respuesta.context["atrasadas"])
        self.assertIn(self.visita_de_soporte, respuesta.context["atrasadas"])

    def test_el_panel_de_mantenimiento_no_cuenta_lo_de_biomedico(self):
        """Cada area cuenta lo suyo: ni biomedico ni soporte entran aqui."""
        self.client.force_login(self.usuario_mantenimiento)
        respuesta = self.client.get(reverse("panel_mantenimiento_equipos"))
        self.assertNotIn(self.visita_de_biomedico, respuesta.context["atrasadas"])
        self.assertNotIn(self.visita_de_soporte, respuesta.context["atrasadas"])

    def test_quien_no_tiene_area_ve_el_panel_vacio(self):
        self.client.force_login(self.usuario_sin_area)
        respuesta = self.client.get(reverse("panel_mantenimiento_equipos"))
        self.assertEqual(list(respuesta.context["atrasadas"]), [])

    def test_ni_el_superusuario_ve_otras_areas_en_mantenimiento(self):
        """Una cuenta de Soporte con superusuario veia lo de Biomedico."""
        _dar_area(self.root, "SOPORTE TECNOLOGICO")
        ajeno = self.visita_de_biomedico.plan.dispositivo
        self.client.force_login(self.root)

        panel = self.client.get(reverse("panel_mantenimiento_equipos")).context
        self.assertEqual(list(panel["atrasadas"]), [self.visita_de_soporte])

        # Sin plan, el mismo equipo caeria en «Equipos sin programar».
        ajeno.plan_mantenimiento.visitas.all().delete()
        ajeno.plan_mantenimiento.delete()
        Dispositivo.objects.filter(pk=ajeno.pk).update(
            frecuencia_mantenimiento_meses=6
        )
        panel = self.client.get(reverse("panel_mantenimiento_equipos")).context
        self.assertNotIn(ajeno, list(panel["sin_plan"]))

    def test_las_garantias_son_solo_las_del_area(self):
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(
            reverse("panel_garantias_equipos"), {"estado": "sin_garantia"}
        )
        areas = {equipo.area for equipo in respuesta.context["equipos"]}
        self.assertIn(self.u_soporte, areas)
        self.assertNotIn(self.u_bio, areas)

    def test_el_listado_de_ordenes_solo_trae_las_de_su_area(self):
        def orden_para(visita, creador):
            orden = OrdenTrabajoMantenimiento.objects.create(
                tipo=visita.plan.dispositivo.tipo,
                clase=ClaseMantenimiento.PREVENTIVO,
                fecha=timezone.localdate(),
                operario=creador,
                creado_por=creador,
            )
            EquipoEnOrdenTrabajo.objects.create(
                orden=orden, dispositivo=visita.plan.dispositivo
            )
            return orden

        orden_bio = orden_para(self.visita_de_biomedico, self.usuario_biomedico)
        orden_sop = orden_para(self.visita_de_soporte, self.usuario_soporte)

        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("listado_ordenes_equipos"))
        ids = [o.pk for o in respuesta.context["ordenes"]]
        self.assertIn(orden_sop.pk, ids)
        self.assertNotIn(orden_bio.pk, ids)

        self.client.force_login(self.usuario_admin)
        ids = [
            o.pk
            for o in self.client.get(reverse("listado_ordenes_equipos")).context[
                "ordenes"
            ]
        ]
        self.assertNotIn(orden_bio.pk, ids)
        self.assertNotIn(orden_sop.pk, ids)

    def _linea(self, orden):
        return ActividadEnOrdenTrabajo.objects.create(
            orden=orden,
            actividad=actividades_service.registrar_actividad("Limpieza general"),
            registrado_por=self.usuario_biomedico,
        )

    def _orden(self, creador, visita=None):
        orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=(visita or self.visita_de_biomedico).plan.dispositivo.tipo,
            clase=ClaseMantenimiento.PREVENTIVO,
            fecha=timezone.localdate(),
            operario=creador,
            creado_por=creador,
        )
        if visita is not None:
            EquipoEnOrdenTrabajo.objects.create(
                orden=orden, dispositivo=visita.plan.dispositivo
            )
        return orden

    def test_no_abre_ni_imprime_la_orden_de_otra_area(self):
        orden = self._orden(self.usuario_biomedico, self.visita_de_biomedico)
        self.client.force_login(self.usuario_soporte)
        for nombre in ("orden_trabajo_equipos", "imprimir_orden_equipos"):
            respuesta = self.client.get(reverse(nombre, args=[orden.pk]))
            self.assertEqual(respuesta.status_code, 302, nombre)
            self.assertIn("denegado", respuesta.url, nombre)

        self.client.force_login(self.usuario_biomedico)
        self.assertEqual(
            self.client.get(reverse("orden_trabajo_equipos", args=[orden.pk])).status_code,
            200,
        )

    def test_no_cierra_la_orden_de_otra_area(self):
        orden = self._orden(self.usuario_biomedico, self.visita_de_biomedico)
        self.client.force_login(self.usuario_soporte)
        # Con una linea escrita la orden se podria cerrar: lo unico que lo
        # impide es el area.
        self._linea(orden)
        respuesta = self.client.post(reverse("cerrar_orden_equipos", args=[orden.pk]))
        self.assertEqual(respuesta.status_code, 302)
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrdenTrabajo.ABIERTA)

    def test_no_agrega_ni_quita_equipos_de_la_orden_de_otra_area(self):
        orden = self._orden(self.usuario_biomedico, self.visita_de_biomedico)
        fila = orden.equipos.get()
        otro_equipo = self.visita_de_soporte.plan.dispositivo
        self.client.force_login(self.usuario_soporte)

        respuesta = self.client.post(
            reverse("agregar_equipo_orden_equipos", args=[orden.pk]),
            {"dispositivo": otro_equipo.pk},
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(orden.equipos.count(), 1)

        respuesta = self.client.post(
            reverse("quitar_equipo_orden_equipos", args=[fila.pk])
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertTrue(EquipoEnOrdenTrabajo.objects.filter(pk=fila.pk).exists())

    def test_no_puede_poner_en_su_hoja_el_equipo_de_otra_area(self):
        # Poner el equipo en la hoja es actuar sobre el: arrastraria la orden
        # al listado del otro grupo y escribiria un registro en su equipo.
        propio = self.visita_de_soporte.plan.dispositivo
        ajeno = self.visita_de_biomedico.plan.dispositivo
        orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=propio.tipo,
            clase=ClaseMantenimiento.PREVENTIVO,
            fecha=timezone.localdate(),
            operario=self.usuario_soporte,
            creado_por=self.usuario_soporte,
        )
        # Mismo tipo que la orden, para que solo el area lo distinga.
        mismo_tipo_otra_area = Dispositivo.objects.create(
            tipo=propio.tipo,
            marca=propio.marca,
            modelo=propio.modelo,
            modalidad_procedencia=propio.modalidad_procedencia,
            procedencia=propio.procedencia,
            area=self.u_bio,
            creado_por=self.usuario_soporte,
            modificado_por=self.usuario_soporte,
        )
        self.assertNotEqual(ajeno.pk, mismo_tipo_otra_area.pk)

        formulario = EquipoEnOrdenForm(
            {"dispositivo": mismo_tipo_otra_area.pk},
            orden=orden,
            usuario=self.usuario_soporte,
        )
        self.assertNotIn(
            mismo_tipo_otra_area, formulario.fields["dispositivo"].queryset
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("dispositivo", formulario.errors)

        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.post(
            reverse("agregar_equipo_orden_equipos", args=[orden.pk]),
            {"dispositivo": mismo_tipo_otra_area.pk},
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(orden.equipos.count(), 0)

        # El propio si se acepta.
        respuesta = self.client.post(
            reverse("agregar_equipo_orden_equipos", args=[orden.pk]),
            {"dispositivo": propio.pk},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(orden.equipos.count(), 1)

    def test_un_superusuario_no_programa_un_equipo_sin_area(self):
        # Quien ve todas las areas pasa el filtro de pertenencia aunque el
        # equipo no tenga area; el plan resultante no lo veria nadie.
        dispositivo = self.visita_sin_area.plan.dispositivo
        PlanMantenimiento.objects.filter(dispositivo=dispositivo).delete()
        self.assertIsNone(dispositivo.area_id)
        self.client.force_login(self.root)

        respuesta = self.client.post(
            reverse("programar_mantenimiento_equipos", args=[dispositivo.pk]),
            {
                "responsable": self.root.pk,
                "frecuencia_meses": 6,
                "fecha_inicio": (
                    timezone.localdate() + datetime.timedelta(days=10)
                ).isoformat(),
                "trabaja_fines_de_semana": "on",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(
            PlanMantenimiento.objects.filter(dispositivo=dispositivo).exists()
        )
        self.assertContains(respuesta, "no tiene área de mantenimiento")

    def test_la_ficha_ofrece_programar_solo_a_quien_puede(self):
        from unittest import mock

        ajeno = self.visita_de_biomedico.plan.dispositivo
        propio = self.visita_de_soporte.plan.dispositivo
        enlace = reverse("programar_mantenimiento_equipos", args=[ajeno.pk])
        enlace_propio = reverse("programar_mantenimiento_equipos", args=[propio.pk])
        self.client.force_login(self.usuario_soporte)

        with mock.patch(
            "equipos.views_inventario.MediaService.obtener_imagenes_dispositivo",
            return_value=([], None),
        ):
            respuesta = self.client.get(
                reverse("detalle_dispositivo_equipos", args=[ajeno.pk])
            )
            self.assertEqual(respuesta.status_code, 200)
            self.assertNotContains(respuesta, enlace)

            respuesta = self.client.get(
                reverse("detalle_dispositivo_equipos", args=[propio.pk])
            )
            self.assertContains(respuesta, enlace_propio)

    def test_no_agrega_ni_quita_actividades_de_la_orden_de_otra_area(self):
        orden = self._orden(self.usuario_biomedico, self.visita_de_biomedico)
        linea = self._linea(orden)
        self.client.force_login(self.usuario_soporte)

        respuesta = self.client.post(
            reverse("agregar_actividad_orden_equipos", args=[orden.pk]),
            data=json.dumps({"nombre": "Otra"}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(orden.actividades.count(), 1)

        respuesta = self.client.post(
            reverse("quitar_actividad_orden_equipos", args=[linea.pk])
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertTrue(ActividadEnOrdenTrabajo.objects.filter(pk=linea.pk).exists())

    def test_quien_abrio_una_orden_vacia_puede_abrirla(self):
        orden = self._orden(self.usuario_soporte)
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("orden_trabajo_equipos", args=[orden.pk]))
        self.assertEqual(respuesta.status_code, 200)

        # Otra area, sin ser quien la abrio, no entra a una orden vacia.
        self.client.force_login(self.usuario_biomedico)
        respuesta = self.client.get(reverse("orden_trabajo_equipos", args=[orden.pk]))
        self.assertEqual(respuesta.status_code, 302)

    def test_el_admin_tampoco_abre_la_orden_de_otra_area(self):
        orden = self._orden(self.usuario_biomedico, self.visita_de_biomedico)
        self.client.force_login(self.usuario_admin)
        respuesta = self.client.get(reverse("orden_trabajo_equipos", args=[orden.pk]))
        self.assertRedirects(
            respuesta, reverse("acceso_denegado"), fetch_redirect_response=False
        )

    def test_no_desactiva_el_plan_de_otra_area(self):
        plan = self.visita_de_biomedico.plan
        visitas_antes = list(plan.visitas.values_list("pk", "fecha_programada"))
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.post(
            reverse("cambiar_estado_plan_equipos", args=[plan.pk])
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("denegado", respuesta.url)
        plan.refresh_from_db()
        self.assertTrue(plan.activo)
        self.assertEqual(
            list(plan.visitas.values_list("pk", "fecha_programada")), visitas_antes
        )

    def test_si_desactiva_el_plan_de_su_area(self):
        plan = self.visita_de_soporte.plan
        self.client.force_login(self.usuario_soporte)
        self.client.post(reverse("cambiar_estado_plan_equipos", args=[plan.pk]))
        plan.refresh_from_db()
        self.assertFalse(plan.activo)

    def test_no_programa_ni_ve_el_plan_de_un_equipo_de_otra_area(self):
        plan = self.visita_de_biomedico.plan
        dispositivo = plan.dispositivo
        url = reverse("programar_mantenimiento_equipos", args=[dispositivo.pk])
        antes = (plan.responsable_id, plan.frecuencia_meses)
        visitas_antes = list(plan.visitas.values_list("pk", "fecha_programada"))

        self.client.force_login(self.usuario_soporte)
        # La lectura tambien se niega: la pantalla lista las visitas del plan.
        self.assertEqual(self.client.get(url).status_code, 302)
        respuesta = self.client.post(
            url,
            {
                "responsable": self.usuario_soporte.pk,
                "frecuencia_meses": 3,
                "fecha_inicio": (
                    timezone.localdate() + datetime.timedelta(days=10)
                ).isoformat(),
                "trabaja_fines_de_semana": "on",
            },
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("denegado", respuesta.url)
        plan.refresh_from_db()
        self.assertEqual((plan.responsable_id, plan.frecuencia_meses), antes)
        self.assertEqual(
            list(plan.visitas.values_list("pk", "fecha_programada")), visitas_antes
        )

        self.client.force_login(self.usuario_biomedico)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_un_equipo_sin_area_solo_lo_programa_quien_ve_todas(self):
        dispositivo = self.visita_sin_area.plan.dispositivo
        url = reverse("programar_mantenimiento_equipos", args=[dispositivo.pk])
        self.client.force_login(self.usuario_sin_area)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.usuario_admin)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_una_ruta_sin_el_parametro_esperado_no_pasa_en_silencio(self):
        from django.core.exceptions import ImproperlyConfigured
        from django.test import RequestFactory

        from .decorators import exige_pertenencia_a_la_orden

        @exige_pertenencia_a_la_orden
        def vista(request, hoja_id):
            return None

        peticion = RequestFactory().get("/")
        peticion.user = self.usuario_soporte
        with self.assertRaises(ImproperlyConfigured):
            vista(peticion, hoja_id=1)

    def test_el_selector_y_la_revalidacion_coinciden_con_dos_perfiles(self):
        from usuario.models import PerfilUnidad

        doble = User.objects.create_user("zz_aisl_doble", password="x")
        for unidad in (self.eq, self.u_soporte, self.u_mant):
            PerfilUnidad.objects.create(
                usuario=doble, servicio_unidad=unidad, rol="digitador"
            )
        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(
            reverse("calendario_mantenimiento_equipos"), {"responsable": doble.pk}
        )
        self.assertIn(doble, respuesta.context["responsables"])
        self.assertEqual(respuesta.context["responsable_elegido"], doble)

    def test_el_inventario_tampoco_muestra_los_equipos_de_otra_area(self):
        """El listado se veia entero desde cualquier cuenta.

        Quien es de Soporte Tecnologico tenia delante los rayos X de
        Biomedico y las lavadoras de Mantenimiento. El area del equipo sale
        de la categoria de su tipo, asi que la regla ya existia: lo que
        faltaba era aplicarla al inventario.
        """
        # Cuentas nuevas: el tipo de equipo que crea el ayudante lleva el pk
        # de quien lo pide en el nombre, y el nombre es unico.
        duenio_a = User.objects.create_user("zz_inv_a", password="x")
        duenio_b = User.objects.create_user("zz_inv_b", password="x")

        medico = _dispositivo_de_prueba(duenio_a, categoria="MEDICO")
        medico.area = self.u_bio
        medico.save()

        informatico = _dispositivo_de_prueba(duenio_b, categoria="INFORMATICA")
        informatico.area = self.u_soporte
        informatico.save()

        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("listado_dispositivos_equipos"))
        vistos = list(respuesta.context["dispositivos"])

        self.assertIn(informatico, vistos)
        self.assertNotIn(medico, vistos)

    def test_el_equipo_sin_area_lo_ve_todo_el_mundo(self):
        """Si solo lo viera su area, que no tiene, no lo veria nadie.

        Un aparato que nadie clasifico se quedaria invisible para siempre y
        sin forma de arreglarlo. Verlo es justo lo que permite clasificarlo.
        """
        duenio = User.objects.create_user("zz_inv_huerfano", password="x")
        huerfano = _dispositivo_de_prueba(duenio, categoria="MEDICO")
        huerfano.area = None
        huerfano.save()

        self.client.force_login(self.usuario_soporte)
        respuesta = self.client.get(reverse("listado_dispositivos_equipos"))

        self.assertIn(huerfano, list(respuesta.context["dispositivos"]))


class ArrastreDeVisitasTests(TestCase):
    """Lo no realizado pasa al dia siguiente sin perder de donde venia."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser(
            username="zz_arrastre",
            password="clave-de-prueba",
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)

    def _visita(self, fecha, fines_de_semana=True, realizada=False):
        plan = PlanMantenimiento.objects.create(
            dispositivo=self.dispositivo,
            responsable=self.usuario,
            frecuencia_meses=6,
            fecha_inicio=fecha,
            trabaja_fines_de_semana=fines_de_semana,
            creado_por=self.usuario,
        )
        # Se crea la fila a mano y no con crear_plan: lo que se prueba es el
        # arrastre, no el calendario que el plan dibuja alrededor.
        if realizada:
            return VisitaPreventiva.objects.create(
                plan=plan,
                fecha_programada=fecha,
                estado=EstadoVisitaPreventiva.REALIZADA,
                fecha_realizada=fecha,
            )
        return VisitaPreventiva.objects.create(plan=plan, fecha_programada=fecha)

    def test_lo_no_realizado_pasa_al_dia_siguiente(self):
        visita = self._visita(fecha=datetime.date(2026, 12, 1))
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 2))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, datetime.date(2026, 12, 2))

    def test_la_fecha_original_no_cambia_al_arrastrar_dos_veces(self):
        # Review Focus 3.
        visita = self._visita(fecha=datetime.date(2026, 12, 1))
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 2))
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 3))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_original, datetime.date(2026, 12, 1))
        self.assertEqual(visita.dias_arrastrada, 2)

    def test_varios_dias_sin_abrir_llegan_a_hoy_de_una_vez(self):
        visita = self._visita(fecha=datetime.date(2026, 12, 1))
        movidas = arrastrar_pendientes(hoy=datetime.date(2026, 12, 4))
        visita.refresh_from_db()
        self.assertEqual(movidas, 1)
        self.assertEqual(visita.fecha_programada, datetime.date(2026, 12, 4))
        self.assertEqual(visita.fecha_original, datetime.date(2026, 12, 1))
        self.assertEqual(visita.dias_arrastrada, 3)

    def test_salta_el_fin_de_semana_si_el_plan_no_trabaja_sabados(self):
        # Review Focus 4: viernes 4 dic 2026 -> lunes 7, no sabado 5.
        visita = self._visita(
            fecha=datetime.date(2026, 12, 4), fines_de_semana=False
        )
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 5))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, datetime.date(2026, 12, 7))

    def test_no_toca_las_realizadas(self):
        visita = self._visita(fecha=datetime.date(2026, 12, 1), realizada=True)
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 10))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, datetime.date(2026, 12, 1))
        self.assertIsNone(visita.fecha_original)

    def test_no_adelanta_las_futuras(self):
        visita = self._visita(fecha=datetime.date(2027, 3, 1))
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 2))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_programada, datetime.date(2027, 3, 1))
        self.assertEqual(visita.dias_arrastrada, 0)

    def test_una_visita_movida_a_mano_conserva_la_marca(self):
        visita = self._visita(fecha=datetime.date(2026, 12, 1))
        mover_visita(visita, datetime.date(2026, 12, 3))
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 8))
        visita.refresh_from_db()
        self.assertTrue(visita.movida_a_mano)
        self.assertEqual(visita.fecha_programada, datetime.date(2026, 12, 8))
        # Lo que cuenta es el dia que le toco por primera vez en esta ronda.
        self.assertEqual(visita.fecha_original, datetime.date(2026, 12, 3))

    def test_regenerar_no_borra_una_visita_arrastrada(self):
        """Realizar otra visita del plan no puede borrar el rastro del atraso."""
        visita = self._visita(fecha=datetime.date(2026, 12, 1))
        plan = visita.plan
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 5))
        otra = VisitaPreventiva.objects.create(
            plan=plan, fecha_programada=datetime.date(2027, 6, 1)
        )

        registrar_realizacion(otra, datetime.date(2026, 12, 5))
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_original, datetime.date(2026, 12, 1))
        self.assertEqual(visita.dias_arrastrada, 4)

        omitir_visita(visita, "sin repuesto")
        visita.refresh_from_db()
        self.assertEqual(visita.fecha_original, datetime.date(2026, 12, 1))

    def test_la_lista_de_atrasadas_sigue_el_arrastre(self):
        arrastrada = self._visita(fecha=datetime.date(2026, 12, 1))
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 5))
        al_dia = VisitaPreventiva.objects.create(
            plan=arrastrada.plan, fecha_programada=datetime.date(2026, 12, 20)
        )
        self.assertEqual(list(visitas_atrasadas()), [arrastrada])
        self.assertNotIn(al_dia, visitas_atrasadas())

    def test_reprogramada_a_futuro_deja_de_estar_atrasada_pero_conserva_el_rastro(self):
        # Una arrastrada que alguien movio a mano al mes siguiente no es un
        # atraso de hoy: ni cuenta dias de mas ni sale en la lista de atrasadas.
        hoy = timezone.localdate()
        visita = self._visita(fecha=hoy - datetime.timedelta(days=10))
        arrastrar_pendientes(hoy=hoy)
        visita.refresh_from_db()
        self.assertTrue(visita.esta_atrasada)
        self.assertIn(visita, visitas_atrasadas())

        mover_visita(visita, hoy + datetime.timedelta(days=40))
        visita.refresh_from_db()

        self.assertEqual(
            visita.fecha_original, hoy - datetime.timedelta(days=10)
        )
        # Tope en hoy: no cuenta los 40 dias que faltan.
        self.assertEqual(visita.dias_arrastrada, 10)
        self.assertFalse(visita.esta_atrasada)
        self.assertNotIn(visita, visitas_atrasadas())

    def test_un_plan_desactivado_no_se_arrastra(self):
        visita = self._visita(fecha=datetime.date(2026, 12, 1))
        PlanMantenimiento.objects.filter(pk=visita.plan_id).update(activo=False)

        movidas = arrastrar_pendientes(hoy=datetime.date(2026, 12, 10))
        visita.refresh_from_db()

        self.assertEqual(movidas, 0)
        self.assertEqual(visita.fecha_programada, datetime.date(2026, 12, 1))
        self.assertIsNone(visita.fecha_original)

    def test_una_visita_que_no_valida_no_detiene_el_arrastre_de_las_demas(self):
        # Una fila rota por un motivo ajeno no puede tumbar el panel de todos:
        # el arrastre no pasa por clean().
        rota = self._visita(fecha=datetime.date(2026, 12, 1))
        VisitaPreventiva.objects.filter(pk=rota.pk).update(
            fecha_realizada=datetime.date(2026, 12, 1)
        )
        sana = VisitaPreventiva.objects.create(
            plan=rota.plan, fecha_programada=datetime.date(2026, 12, 2)
        )

        movidas = arrastrar_pendientes(hoy=datetime.date(2026, 12, 5))
        sana.refresh_from_db()
        rota.refresh_from_db()

        self.assertEqual(movidas, 2)
        self.assertEqual(sana.fecha_programada, datetime.date(2026, 12, 5))
        self.assertEqual(sana.fecha_original, datetime.date(2026, 12, 2))
        self.assertEqual(rota.fecha_original, datetime.date(2026, 12, 1))

    def test_una_visita_arrastrada_esta_atrasada_y_se_ve_en_el_detalle(self):
        visita = self._visita(fecha=datetime.date(2026, 12, 1))
        self.assertFalse(visita.esta_atrasada)
        arrastrar_pendientes(hoy=datetime.date(2026, 12, 5))
        visita.refresh_from_db()
        self.assertTrue(visita.esta_atrasada)

        self.client.force_login(self.usuario)
        # El detalle consulta el servidor de imagenes, que en pruebas no existe.
        from unittest import mock

        with mock.patch(
            "equipos.views_inventario.MediaService.obtener_imagenes_dispositivo",
            return_value=([], None),
        ):
            respuesta = self.client.get(
                reverse("detalle_dispositivo_equipos", args=[self.dispositivo.pk])
            )
        self.assertContains(respuesta, "venía del 01/12/2026")


class AlertaDelDiaTests(TestCase):
    """El tecnico es avisado de lo suyo al abrir el modulo, sin buscarlo."""

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.root = User.objects.create_superuser("zz_alerta_root", password="x")

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.root,
                    "modificado_por": cls.root,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")
        cls.u_bio = unidad("BIOMEDICO", "BIO")

        def usuario(nombre, area=None):
            u = User.objects.create_user(nombre, password="x")
            PerfilUnidad.objects.create(
                usuario=u, servicio_unidad=cls.eq, rol="digitador"
            )
            if area is not None:
                PerfilUnidad.objects.create(
                    usuario=u, servicio_unidad=area, rol="digitador"
                )
            return u

        cls.usuario_biomedico = usuario("zz_alerta_bio", cls.u_bio)
        cls.usuario_soporte = usuario("zz_alerta_sop", cls.u_soporte)
        cls.usuario_sin_area = usuario("zz_alerta_sin")

        cls.hoy = timezone.localdate()

        # Una sola visita de biomedico, programada para hoy. Las demas pruebas
        # parten de aqui y la modifican.
        dispositivo = _dispositivo_de_prueba(cls.usuario_biomedico)
        dispositivo.area = cls.u_bio
        dispositivo.save()
        plan = PlanMantenimiento.objects.create(
            dispositivo=dispositivo,
            responsable=cls.usuario_biomedico,
            frecuencia_meses=6,
            fecha_inicio=cls.hoy,
            trabaja_fines_de_semana=True,
            creado_por=cls.usuario_biomedico,
        )
        cls.visita = VisitaPreventiva.objects.create(
            plan=plan, fecha_programada=cls.hoy
        )

    def _alertas(self, usuario):
        self.client.force_login(usuario)
        return self.client.get(reverse("alertas_mantenimiento_equipos")).json()

    def test_devuelve_lo_que_me_toca_hoy(self):
        datos = self._alertas(self.usuario_biomedico)
        self.assertEqual(datos["total"], 1)
        self.assertEqual(len(datos["hoy"]), 1)
        self.assertEqual(datos["arrastradas"], [])

    def test_no_devuelve_lo_de_otra_area(self):
        datos = self._alertas(self.usuario_soporte)
        self.assertEqual(datos["total"], 0)

    def test_no_devuelve_lo_del_area_si_el_responsable_es_otro(self):
        # Mismo area, otro responsable: la alerta es de quien pregunta.
        otro = User.objects.create_user("zz_alerta_otro", password="x")
        from usuario.models import PerfilUnidad

        PerfilUnidad.objects.create(
            usuario=otro, servicio_unidad=self.eq, rol="digitador"
        )
        PerfilUnidad.objects.create(
            usuario=otro, servicio_unidad=self.u_bio, rol="digitador"
        )
        self.assertEqual(self._alertas(otro)["total"], 0)

    def test_responsable_fuera_de_su_area_no_recibe_el_equipo_ajeno(self):
        # El soporte figura como responsable de un equipo de biomedico (dato
        # mal cargado): el area manda y no lo ve.
        PlanMantenimiento.objects.filter(pk=self.visita.plan_id).update(
            responsable=self.usuario_soporte
        )
        self.assertEqual(self._alertas(self.usuario_soporte)["total"], 0)

    def test_usuario_sin_area_recibe_una_lista_vacia_no_un_error(self):
        self.client.force_login(self.usuario_sin_area)
        respuesta = self.client.get(reverse("alertas_mantenimiento_equipos"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            respuesta.json(), {"hoy": [], "arrastradas": [], "total": 0}
        )

    def test_una_visita_arrastrada_no_se_cuenta_como_trabajo_de_hoy(self):
        VisitaPreventiva.objects.filter(pk=self.visita.pk).update(
            fecha_programada=self.hoy - datetime.timedelta(days=3)
        )
        datos = self._alertas(self.usuario_biomedico)
        self.assertEqual(datos["hoy"], [])
        self.assertEqual(len(datos["arrastradas"]), 1)
        arrastrada = datos["arrastradas"][0]
        self.assertEqual(arrastrada["dias_arrastrada"], 3)
        self.assertEqual(
            arrastrada["fecha_original"],
            (self.hoy - datetime.timedelta(days=3)).isoformat(),
        )
        self.assertEqual(datos["total"], 1)

    def test_lo_realizado_no_avisa(self):
        VisitaPreventiva.objects.filter(pk=self.visita.pk).update(
            estado=EstadoVisitaPreventiva.REALIZADA
        )
        self.assertEqual(self._alertas(self.usuario_biomedico)["total"], 0)

    def test_anonimo_recibe_403_o_redirect(self):
        respuesta = self.client.get(reverse("alertas_mantenimiento_equipos"))
        self.assertIn(respuesta.status_code, (302, 403))


class CalendarioEntriesTests(TestCase):
    """Lo que el calendario TimeGrid recibe: entradas por area, sin fugas."""

    COLOR_AL_DIA = CALENDARIO_COLOR_AL_DIA

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.root = User.objects.create_superuser("zz_ent_root", password="x")

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.root,
                    "modificado_por": cls.root,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")
        cls.u_bio = unidad("BIOMEDICO", "BIO")

        def usuario(nombre, area=None, con_eq=True):
            u = User.objects.create_user(nombre, password="x")
            if con_eq:
                PerfilUnidad.objects.create(
                    usuario=u, servicio_unidad=cls.eq, rol="digitador"
                )
            if area is not None:
                PerfilUnidad.objects.create(
                    usuario=u, servicio_unidad=area, rol="digitador"
                )
            return u

        cls.usuario_biomedico = usuario("zz_ent_bio", cls.u_bio)
        cls.usuario_soporte = usuario("zz_ent_soporte", cls.u_soporte)
        cls.usuario_sin_area = usuario("zz_ent_sin")
        cls.usuario_sin_modulo = usuario("zz_ent_fuera", cls.u_bio, con_eq=False)

        cls.hoy = timezone.localdate()

    def _visita(self, responsable, area, fecha, **extra):
        # El ayudante crea un equipo por usuario, asi que cada equipo lo
        # registra alguien distinto; el responsable del plan es el mismo.
        registrador = User.objects.create_user(
            "zz_ent_reg%d" % User.objects.count(), password="x"
        )
        dispositivo = _dispositivo_de_prueba(registrador)
        dispositivo.area = area
        dispositivo.save()
        plan = _plan_en(
            dispositivo,
            responsable=responsable,
            frecuencia_meses=6,
            fecha_inicio=self.hoy + datetime.timedelta(days=400),
            trabaja_fines_de_semana=True,
            creado_por=responsable,
        )
        visita = plan.visitas.order_by("fecha_programada").first()
        VisitaPreventiva.objects.filter(pk=visita.pk).update(
            fecha_programada=fecha, **extra
        )
        visita.refresh_from_db()
        return visita

    def _entries(self, usuario, **params):
        self.client.force_login(usuario)
        respuesta = self.client.get(reverse("calendario_entries_equipos"), params)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.json()["entries"]

    def _vencida_de_biomedico(self, dias=21):
        return self._visita(
            self.usuario_biomedico, self.u_bio, self.hoy - datetime.timedelta(days=dias)
        )

    def test_las_entries_traen_lo_que_timegrid_necesita(self):
        self._vencida_de_biomedico()
        entry = self._entries(self.usuario_biomedico)[0]
        for clave in ("id", "title", "start", "end", "color", "data"):
            self.assertIn(clave, entry)
        # TimeGrid exige id entero, titulo de 5 o mas caracteres y fechas con
        # hora (o ambas sin ella) para que end sea posterior a start.
        self.assertIsInstance(entry["id"], int)
        self.assertGreaterEqual(len(entry["title"]), 5)
        self.assertLess(entry["start"], entry["end"])

    def test_las_entries_no_traen_lo_de_otra_area(self):
        self._vencida_de_biomedico()
        self.assertEqual(self._entries(self.usuario_soporte), [])

    def test_un_responsable_de_otra_area_pedido_a_mano_no_se_filtra(self):
        self._vencida_de_biomedico()
        entries = self._entries(
            self.usuario_soporte, responsable=self.usuario_biomedico.pk
        )
        self.assertEqual(entries, [])

    def test_quien_no_tiene_area_recibe_una_lista_vacia(self):
        self._vencida_de_biomedico()
        self.assertEqual(self._entries(self.usuario_sin_area), [])

    def test_el_equipo_sin_area_no_rompe_ni_aparece(self):
        self._visita(
            self.usuario_biomedico, None, self.hoy + datetime.timedelta(days=2)
        )
        self.assertEqual(self._entries(self.usuario_biomedico), [])

    def test_quien_no_entra_al_modulo_recibe_403_json(self):
        self.client.force_login(self.usuario_sin_modulo)
        respuesta = self.client.get(reverse("calendario_entries_equipos"))
        self.assertEqual(respuesta.status_code, 403)
        self.assertIn("error", respuesta.json())

    def test_la_visita_arrastrada_se_distingue_por_color(self):
        self._vencida_de_biomedico()
        entry = self._entries(self.usuario_biomedico)[0]
        self.assertNotEqual(entry["color"], self.COLOR_AL_DIA)

    def test_la_visita_arrastrada_lleva_de_donde_viene(self):
        vencida = self._vencida_de_biomedico(dias=21)
        entry = self._entries(self.usuario_biomedico)[0]
        original = (self.hoy - datetime.timedelta(days=21)).isoformat()
        original_legible = (self.hoy - datetime.timedelta(days=21)).strftime(
            "%d/%m/%Y"
        )

        self.assertEqual(entry["id"], vencida.pk)
        self.assertEqual(entry["data"]["dias_arrastrada"], 21)
        self.assertEqual(entry["data"]["fecha_original"], original)
        # El subtitulo y la descripcion son lo que TimeGrid vuelca en su tooltip.
        self.assertIn("21", entry["subtitle"])
        self.assertIn(original_legible, entry["description"])
        self.assertIn(original_legible, entry["subtitle"])
        self.assertTrue(entry["title"].startswith("Atrasada"))

    def test_la_visita_al_dia_no_se_confunde_con_una_arrastrada(self):
        self._visita(
            self.usuario_biomedico, self.u_bio, self.hoy + datetime.timedelta(days=1)
        )
        entry = self._entries(self.usuario_biomedico)[0]
        self.assertEqual(entry["color"], self.COLOR_AL_DIA)
        self.assertEqual(entry["data"]["dias_arrastrada"], 0)
        self.assertFalse(entry["title"].startswith("Atrasada"))

    def test_varias_visitas_del_mismo_dia_no_se_traslapan(self):
        # TimeGrid lanza RangeError si dos entradas se traslapan, y quince
        # equipos el mismo dia es el caso normal.
        dia = self.hoy + datetime.timedelta(days=3)
        for _ in range(15):
            self._visita(self.usuario_biomedico, self.u_bio, dia)

        entries = sorted(self._entries(self.usuario_biomedico), key=lambda e: e["start"])

        self.assertEqual(len(entries), 15)
        for anterior, siguiente in zip(entries, entries[1:]):
            self.assertLessEqual(anterior["end"], siguiente["start"])
        self.assertTrue(all(e["start"][:10] == dia.isoformat() for e in entries))

    def test_el_rango_pedido_acota_las_entries(self):
        self._visita(
            self.usuario_biomedico, self.u_bio, self.hoy + datetime.timedelta(days=2)
        )
        lejos = self.hoy + datetime.timedelta(days=60)
        self.assertEqual(
            self._entries(
                self.usuario_biomedico,
                desde=lejos.isoformat(),
                hasta=(lejos + datetime.timedelta(days=5)).isoformat(),
            ),
            [],
        )

    def test_un_rango_ilegible_no_rompe(self):
        self.client.force_login(self.usuario_biomedico)
        respuesta = self.client.get(
            reverse("calendario_entries_equipos"), {"desde": "ayer", "hasta": "x"}
        )
        self.assertEqual(respuesta.status_code, 200)

    def test_el_texto_del_equipo_no_inyecta_html(self):
        # TimeGrid pinta titulo, subtitulo y tooltip con innerHTML.
        visita = self._visita(
            self.usuario_biomedico, self.u_bio, self.hoy + datetime.timedelta(days=1)
        )
        tipo = visita.plan.dispositivo.tipo
        tipo.nombre = '"><img src=x onerror=alert(1)>'
        tipo.save()

        entry = self._entries(self.usuario_biomedico)[0]
        for campo in ("title", "subtitle", "description"):
            self.assertNotIn("<img", entry[campo])
            self.assertNotIn('"><', entry[campo])

    def test_los_huecos_caben_en_las_horas_visibles_de_la_rejilla(self):
        # La rejilla se crea con startHour 7 y endHour 17: un hueco mas alla
        # contaria como colocado sin verse nunca.
        from .services.calendario_entries_service import (
            _HUECOS_POR_DIA,
            _MINUTOS_POR_HUECO,
        )

        self.assertEqual(_HUECOS_POR_DIA * _MINUTOS_POR_HUECO, (17 - 7) * 60)

    def test_las_visitas_sin_hueco_llegan_para_la_lista_de_pendientes(self):
        # Pasado el tope de huecos de un dia, la visita no es una entrada de
        # la rejilla, pero la lista de pendientes tiene que poder mostrarla.
        from .services.calendario_entries_service import _HUECOS_POR_DIA

        dia = self.hoy + datetime.timedelta(days=3)
        total = _HUECOS_POR_DIA + 2
        visitas = [
            self._visita(self.usuario_biomedico, self.u_bio, dia)
            for _ in range(total)
        ]

        self.client.force_login(self.usuario_biomedico)
        datos = self.client.get(
            reverse("calendario_entries_equipos"),
            {"desde": dia.isoformat(), "hasta": dia.isoformat()},
        ).json()

        self.assertEqual(len(datos["entries"]), _HUECOS_POR_DIA)
        self.assertEqual(datos["total_sin_lugar"], 2)
        self.assertEqual(len(datos["sin_lugar"]), 2)

        # Entre rejilla y lista no se pierde ninguna.
        vistas = {e["id"] for e in datos["entries"]} | {
            d["visita"] for d in datos["sin_lugar"]
        }
        self.assertEqual(vistas, {v.pk for v in visitas})

        extra = datos["sin_lugar"][0]
        self.assertTrue(extra["pendiente"])
        self.assertIn("/", extra["url_realizar"])


class OrdenPdfTests(TestCase):
    """La orden en PDF para firmar a mano, y que no se filtre entre areas."""

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.root = User.objects.create_superuser("zz_pdf_root", password="x")

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.root,
                    "modificado_por": cls.root,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_bio = unidad("BIOMEDICO", "BIO")
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")

        def usuario(nombre, area):
            u = User.objects.create_user(nombre, password="x")
            for unidad_perfil in (cls.eq, area):
                PerfilUnidad.objects.create(
                    usuario=u, servicio_unidad=unidad_perfil, rol="digitador"
                )
            return u

        cls.usuario_biomedico = usuario("zz_pdf_bio", cls.u_bio)
        cls.usuario_soporte = usuario("zz_pdf_soporte", cls.u_soporte)

        cls.dispositivo = _dispositivo_de_prueba(cls.usuario_biomedico)
        cls.dispositivo.area = cls.u_bio
        cls.dispositivo.save()
        cls.orden = cls._orden(cls.dispositivo)

    @classmethod
    def _orden(cls, dispositivo, **extra):
        orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=dispositivo.tipo,
            clase=ClaseMantenimiento.PREVENTIVO,
            fecha=timezone.localdate(),
            operario=cls.usuario_biomedico,
            creado_por=cls.usuario_biomedico,
            **extra,
        )
        EquipoEnOrdenTrabajo.objects.create(
            orden=orden, dispositivo=dispositivo, ambiente="Quirofano 1"
        )
        return orden

    def _agregar_actividades(self, orden, cuantas, desde=0):
        for n in range(desde, desde + cuantas):
            ActividadEnOrdenTrabajo.objects.create(
                orden=orden,
                actividad=actividades_service.registrar_actividad(
                    f"Revision numero {n}"
                ),
                posicion=n + 1,
                registrado_por=self.usuario_biomedico,
            )

    def _pdf(self, orden, usuario=None):
        self.client.force_login(usuario or self.usuario_biomedico)
        return self.client.get(reverse("orden_pdf_equipos", args=[orden.pk]))

    @staticmethod
    def _paginas(respuesta):
        import re

        return len(re.findall(rb"/Type /Page\b(?!s)", respuesta.content))

    def test_devuelve_un_pdf(self):
        respuesta = self._pdf(self.orden)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertTrue(respuesta.content.startswith(b"%PDF"))
        self.assertTrue(respuesta.content.rstrip().endswith(b"%%EOF"))

    def test_no_entrega_la_orden_de_otra_area(self):
        respuesta = self._pdf(self.orden, self.usuario_soporte)
        self.assertIn(respuesta.status_code, (302, 403, 404))
        self.assertNotEqual(respuesta.get("Content-Type"), "application/pdf")
        self.assertNotIn(b"%PDF", respuesta.content)

    def test_una_orden_sin_actividades_ni_area_en_el_equipo_se_genera(self):
        sin_area = _dispositivo_de_prueba(self.usuario_soporte)
        orden = self._orden(sin_area)
        # La orden sobre un equipo sin area la abre quien la levanto.
        sin_area.area = None
        sin_area.save()
        respuesta = self._pdf(orden)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.content.startswith(b"%PDF"))

    def test_una_lista_larga_de_actividades_pasa_a_otra_pagina(self):
        corta = self._pdf(self.orden)
        self.assertEqual(self._paginas(corta), 1)

        self._agregar_actividades(self.orden, 80)
        larga = self._pdf(self.orden)

        self.assertEqual(larga.status_code, 200)
        self.assertGreater(self._paginas(larga), 1)

    def test_el_marcado_en_los_textos_no_rompe_la_hoja(self):
        orden = self._orden(
            self.dispositivo, observaciones="Cambio de <fusible> & cable"
        )
        respuesta = self._pdf(orden)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.content.startswith(b"%PDF"))

    def test_no_hace_consultas_por_cada_fila(self):
        self._agregar_actividades(self.orden, 3)
        self.client.force_login(self.usuario_biomedico)
        url = reverse("orden_pdf_equipos", args=[self.orden.pk])
        self.client.get(url)  # calienta cache de permisos/contenttypes

        with CaptureQueriesContext(connection) as pocas:
            self.client.get(url)

        for n in range(3):
            dispositivo = _dispositivo_de_prueba(
                User.objects.create_user(f"zz_pdf_extra{n}", password="x")
            )
            # bulk_create: lo que importa es el numero de filas, no la
            # validacion de tipo que hace save().
            EquipoEnOrdenTrabajo.objects.bulk_create(
                [EquipoEnOrdenTrabajo(orden=self.orden, dispositivo=dispositivo)]
            )
        self._agregar_actividades(self.orden, 20, desde=100)

        with CaptureQueriesContext(connection) as muchas:
            self.client.get(url)

        self.assertEqual(len(muchas), len(pocas))


class PlanEnElAltaTests(TestCase):
    """Dar de alta el equipo deja configurado su preventivo."""

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.admin = User.objects.create_superuser("zz_alta_admin", password="x")
        cls.unidad_bio = Unidad.objects.create(
            nombre_unidad="BIOMEDICO",
            nombre_corto_unidad="BIO",
            creado_por=cls.admin,
            modificado_por=cls.admin,
        )
        cls.unidad_eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or (
            Unidad.objects.create(
                nombre_unidad="EQUIPOS",
                nombre_corto_unidad="EQ",
                creado_por=cls.admin,
                modificado_por=cls.admin,
            )
        )
        cls.registrante = User.objects.create_superuser("zz_alta_bio", password="x")
        PerfilUnidad.objects.create(
            usuario=cls.registrante,
            servicio_unidad=cls.unidad_bio,
            rol="digitador",
        )
        # Puede editar equipos (EQ) pero no pertenece a ningun area de taller.
        cls.registrante_sin_area = User.objects.create_user(
            "zz_alta_sin_area", password="x"
        )
        PerfilUnidad.objects.create(
            usuario=cls.registrante_sin_area,
            servicio_unidad=cls.unidad_eq,
            rol="digitador",
        )
        cls.tipo = TipoDispositivo.objects.create(
            nombre="MONITOR",
            categoria=CategoriaEquipo.objects.get(nombre="MEDICO"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
        )
        cls.tipo_con_frecuencia = TipoDispositivo.objects.create(
            nombre="AUTOCLAVE",
            categoria=CategoriaEquipo.objects.get(nombre="MEDICO"),
            tecnologia=TecnologiaEquipo.objects.get(nombre="ELECTRONICO"),
            frecuencia_mantenimiento_meses=3,
        )
        cls.procedencia = Procedencia.objects.create(
            nombre="PROVEEDOR", tipo=TipoProcedencia.EMPRESA
        )
        cls.empleado = Empleado.objects.create(
            dni="0801199088888",
            primer_nombre="ANA",
            primer_apellido="LOPEZ",
            estado=EstadoRegistro.ACTIVO,
            creado_por=cls.admin,
            modificado_por=cls.admin,
        )
        cls.ubicacion = ExpedienteUbicacion.objects.create(
            unidad_no_clinica=cls.unidad_bio,
            tipo=ExpedienteUbicacion.TIPO_NO_CLINICA,
        )

    def _datos(self, frecuencia=None, primera_visita=None, responsable=True, tipo=None):
        datos = {
            "tipo": (tipo or self.tipo).pk,
            "modalidad_procedencia": ModalidadProcedencia.COMPRA,
            "procedencia": self.procedencia.pk,
            "estado": EstadoDispositivo.OPERATIVO,
            "criticidad": CriticidadDispositivo.MEDIA,
            "ubicacion": self.ubicacion.pk,
            "responsable": self.empleado.pk,
            "frecuencia_mantenimiento_meses": frecuencia if frecuencia else "",
            "fecha_primera_visita": (
                primera_visita.isoformat() if primera_visita else ""
            ),
            "responsable_plan": self.registrante.pk if responsable else "",
        }
        return datos

    def _post(self, datos, usuario=None, foto_ok=True):
        from io import BytesIO
        from unittest import mock

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        imagen = BytesIO()
        Image.new("RGB", (4, 4)).save(imagen, "WEBP")
        datos["foto_general"] = SimpleUploadedFile(
            "foto.webp", imagen.getvalue(), content_type="image/webp"
        )
        self.client.force_login(usuario or self.registrante)
        with mock.patch(
            "equipos.views_inventario.MediaService.subir_imagen_dispositivo",
            return_value={"ok": foto_ok},
        ):
            return self.client.post(reverse("registrar_dispositivo_equipos"), datos)

    def _alta(self, **kwargs):
        respuesta = self._post(self._datos(**kwargs))
        self.assertEqual(
            respuesta.status_code,
            302,
            respuesta.context["form"].errors if respuesta.context else None,
        )
        return Dispositivo.objects.get()

    def test_con_frecuencia_el_alta_deja_el_plan_creado(self):
        dispositivo = self._alta(
            frecuencia=6, primera_visita=datetime.date(2027, 1, 15)
        )
        plan = dispositivo.plan_mantenimiento
        self.assertTrue(plan.activo)
        self.assertEqual(plan.frecuencia_meses, 6)
        self.assertEqual(plan.fecha_inicio, datetime.date(2027, 1, 15))
        self.assertEqual(plan.responsable, self.registrante)
        self.assertEqual(plan.creado_por, self.registrante)
        self.assertTrue(plan.visitas.exists())
        self.assertEqual(
            plan.visitas.order_by("fecha_programada").first().fecha_programada,
            datetime.date(2027, 1, 15),
        )

    def test_sin_frecuencia_no_se_crea_plan_ni_se_exige_fecha(self):
        dispositivo = self._alta(frecuencia=None)
        self.assertFalse(hasattr(dispositivo, "plan_mantenimiento"))
        self.assertEqual(PlanMantenimiento.objects.count(), 0)

    def test_con_frecuencia_y_sin_fecha_el_formulario_no_valida(self):
        formulario = DispositivoCreateForm(
            data=self._datos(frecuencia=6, primera_visita=None)
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("fecha_primera_visita", formulario.errors)

    def test_con_frecuencia_y_sin_responsable_el_formulario_no_valida(self):
        formulario = DispositivoCreateForm(
            data=self._datos(
                frecuencia=6,
                primera_visita=datetime.date(2027, 1, 15),
                responsable=False,
            )
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("responsable_plan", formulario.errors)

    def test_la_frecuencia_del_tipo_tambien_exige_la_fecha(self):
        # Frecuencia propia en blanco: hereda la del tipo y el equipo igual
        # queda sujeto a preventivo.
        formulario = DispositivoCreateForm(
            data=self._datos(tipo=self.tipo_con_frecuencia)
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("fecha_primera_visita", formulario.errors)

    def test_la_primera_visita_no_puede_estar_en_el_pasado(self):
        formulario = DispositivoCreateForm(
            data=self._datos(
                frecuencia=6,
                primera_visita=timezone.localdate() - datetime.timedelta(days=1),
            )
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("fecha_primera_visita", formulario.errors)

    def test_si_la_foto_falla_no_queda_ni_equipo_ni_plan(self):
        respuesta = self._post(
            self._datos(frecuencia=6, primera_visita=datetime.date(2027, 1, 15)),
            foto_ok=False,
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Dispositivo.objects.count(), 0)
        self.assertEqual(PlanMantenimiento.objects.count(), 0)
        self.assertEqual(VisitaPreventiva.objects.count(), 0)

    def test_sin_area_y_con_frecuencia_el_alta_se_rechaza_con_mensaje(self):
        # Un equipo sin area no lo puede programar nadie de un area: se rechaza
        # en vez de crear un huerfano en silencio.
        datos = self._datos(frecuencia=6, primera_visita=datetime.date(2027, 1, 15))
        respuesta = self._post(datos, usuario=self.registrante_sin_area)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(
            "no pertenece a un área de mantenimiento",
            str(respuesta.context["form"].non_field_errors()),
        )
        self.assertEqual(Dispositivo.objects.count(), 0)
        self.assertEqual(PlanMantenimiento.objects.count(), 0)

    def test_un_superusuario_sin_area_no_puede_crear_un_plan_huerfano(self):
        # Quien ve todas las areas pasaba la comprobacion aunque el equipo
        # quedara con area NULL, y entonces el plan no aparecia en ningun
        # calendario. Invariante: ningun equipo nace sin area y con plan.
        sin_perfil = User.objects.create_superuser("zz_alta_root", password="x")
        datos = self._datos(frecuencia=6, primera_visita=datetime.date(2027, 1, 15))
        respuesta = self._post(datos, usuario=sin_perfil)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(
            "no pertenece a un área de mantenimiento",
            str(respuesta.context["form"].non_field_errors()),
        )
        self.assertEqual(Dispositivo.objects.count(), 0)
        self.assertEqual(PlanMantenimiento.objects.count(), 0)

    def test_sin_responsables_en_su_area_el_error_lo_dice(self):
        # Un usuario con perfil solo en BIOMEDICO no entra en la lista de
        # mantenimiento (eso lo da EQ): con nadie mas en el grupo el selector
        # queda vacio, y el mensaje no debe culpar a quien registra.
        from usuario.models import PerfilUnidad

        PerfilUnidad.objects.filter(usuario=self.registrante).delete()
        solo_bio = User.objects.create_user("zz_alta_solo_bio", password="x")
        PerfilUnidad.objects.create(
            usuario=solo_bio, servicio_unidad=self.unidad_bio, rol="digitador"
        )
        datos = self._datos(frecuencia=6, primera_visita=datetime.date(2027, 1, 15))
        datos["responsable_plan"] = ""
        formulario = DispositivoCreateForm(data=datos, usuario=solo_bio)
        self.assertFalse(formulario.is_valid())
        self.assertFalse(formulario.fields["responsable_plan"].queryset.exists())
        self.assertIn(
            "No hay responsables de mantenimiento registrados en su área",
            str(formulario.non_field_errors()),
        )

    def test_sin_area_y_sin_frecuencia_el_alta_sigue_siendo_inventario(self):
        respuesta = self._post(self._datos(), usuario=self.registrante_sin_area)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIsNone(Dispositivo.objects.get().area)

    def test_la_edicion_no_pide_los_campos_del_plan(self):
        dispositivo = _dispositivo_de_prueba(self.admin)
        formulario = DispositivoCreateForm(instance=dispositivo)
        self.assertNotIn("fecha_primera_visita", formulario.fields)
        self.assertNotIn("responsable_plan", formulario.fields)

    def _usuario_en(self, nombre, unidad, corto):
        from usuario.models import PerfilUnidad

        unidad = Unidad.objects.get_or_create(
            nombre_unidad=unidad,
            defaults={
                "nombre_corto_unidad": corto,
                "creado_por": self.admin,
                "modificado_por": self.admin,
            },
        )[0]
        usuario = User.objects.create_superuser(nombre, password="x")
        PerfilUnidad.objects.create(
            usuario=usuario, servicio_unidad=unidad, rol="digitador"
        )
        return usuario

    def test_el_responsable_del_plan_no_puede_ser_de_otro_grupo(self):
        # El calendario exige responsable Y area: alguien de otro grupo
        # dejaria la visita en el calendario de nadie.
        ajeno = self._usuario_en("zz_alta_soporte", "SOPORTE TECNOLOGICO", "ST")
        formulario = DispositivoCreateForm(usuario=self.registrante)
        queryset = formulario.fields["responsable_plan"].queryset
        self.assertNotIn(ajeno, queryset)
        self.assertIn(self.registrante, queryset)

        datos = self._datos(frecuencia=6, primera_visita=datetime.date(2027, 1, 15))
        datos["responsable_plan"] = ajeno.pk
        formulario = DispositivoCreateForm(data=datos, usuario=self.registrante)
        self.assertFalse(formulario.is_valid())
        self.assertIn("responsable_plan", formulario.errors)

    def test_el_responsable_del_plan_no_puede_ser_de_otra_area(self):
        """Las tres areas estan separadas: mantenimiento no entra aqui.

        Antes biomedico y mantenimiento compartian cola y esta persona si
        aparecia en el selector.
        """
        de_otra_area = self._usuario_en("zz_alta_mant", "MANTENIMIENTO", "MAN")
        formulario = DispositivoCreateForm(usuario=self.registrante)
        self.assertNotIn(
            de_otra_area, formulario.fields["responsable_plan"].queryset
        )


class AreaQueAtiendeTests(TestCase):
    """El destino de un encargo sale de la categoria del equipo."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("zz_area_atiende", password="x")
        # La base de pruebas nace de migraciones y no trae las unidades de
        # mantenimiento: se crean y se aplica el mismo mapa que siembra 0048.
        for nombre in set(AREA_POR_CATEGORIA.values()):
            unidad, _ = Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": nombre[:3],
                    "creado_por": cls.usuario,
                    "modificado_por": cls.usuario,
                },
            )
            CategoriaEquipo.objects.filter(
                nombre__in=[c for c, u in AREA_POR_CATEGORIA.items() if u == nombre]
            ).update(area_responsable=unidad)

    def _dispositivo_de_prueba(self, categoria):
        return _dispositivo_de_prueba(self.usuario, categoria=categoria)

    def test_la_categoria_informatica_la_atiende_soporte_tecnologico(self):
        dispositivo = self._dispositivo_de_prueba(categoria="INFORMATICA")
        self.assertEqual(area_que_atiende(dispositivo).nombre_unidad, "SOPORTE TECNOLOGICO")

    def test_la_categoria_medico_la_atiende_biomedico(self):
        dispositivo = self._dispositivo_de_prueba(categoria="MEDICO")
        self.assertEqual(area_que_atiende(dispositivo).nombre_unidad, "BIOMEDICO")

    def test_mobiliario_clinico_lo_atiende_mantenimiento(self):
        dispositivo = self._dispositivo_de_prueba(categoria="MOBILIARIO CLINICO")
        self.assertEqual(area_que_atiende(dispositivo).nombre_unidad, "MANTENIMIENTO")

    def test_una_categoria_sin_area_responsable_no_tiene_quien_la_atienda(self):
        # Una categoria nueva que nadie clasifico.
        CategoriaEquipo.objects.create(nombre="NUEVA")
        dispositivo = self._dispositivo_de_prueba(categoria="NUEVA")
        self.assertIsNone(area_que_atiende(dispositivo))

    def test_el_mapa_de_la_migracion_y_el_del_servicio_no_se_separan(self):
        # La migracion guarda su propia copia congelada del mapa; esta
        # prueba avisa si una se corrige y la otra no.
        migracion_0048 = importlib.import_module(
            "equipos.migrations.0048_area_responsable_de_la_categoria"
        )
        self.assertEqual(migracion_0048.AREA_POR_CATEGORIA, AREA_POR_CATEGORIA)

    def test_las_areas_del_mapa_son_las_areas_de_mantenimiento(self):
        self.assertEqual(set(AREA_POR_CATEGORIA.values()), set(AREAS_DE_MANTENIMIENTO))

    def test_la_migracion_siembra_el_area_de_cada_categoria_por_nombre(self):
        # Ejecuta el sembrado real de 0048 (el unico codigo que escribe en la
        # base de produccion) contra categorias que parten sin area. Corre
        # dentro de la transaccion de la prueba: nada queda mutado.
        from django.apps import apps

        migracion_0048 = importlib.import_module(
            "equipos.migrations.0048_area_responsable_de_la_categoria"
        )
        CategoriaEquipo.objects.update(area_responsable=None)

        migracion_0048.sembrar_areas(apps, None)

        def area_de_categoria(nombre):
            return CategoriaEquipo.objects.get(nombre=nombre).area_responsable.nombre_unidad

        self.assertEqual(area_de_categoria("INFORMATICA"), "SOPORTE TECNOLOGICO")
        self.assertEqual(area_de_categoria("MEDICO"), "BIOMEDICO")
        self.assertEqual(area_de_categoria("MOBILIARIO CLINICO"), "MANTENIMIENTO")


class TicketMantenimientoTests(TestCase):
    """El ticket es un turno: su numero no se repite y su equipo es uno u otro."""

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("zz_ticket_modelo", password="x")
        cls.area, _ = Unidad.objects.get_or_create(
            nombre_unidad="BIOMEDICO",
            defaults={
                "nombre_corto_unidad": "BIO",
                "creado_por": cls.usuario,
                "modificado_por": cls.usuario,
            },
        )
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)

        # Quienes intervienen en los permisos del ticket. El auxiliar y el
        # suelto no tienen perfil alguno: son quienes piden ayuda.
        from usuario.models import PerfilUnidad

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.usuario,
                    "modificado_por": cls.usuario,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_mant = unidad("MANTENIMIENTO", "MAN")
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")

        def tecnico(nombre, rol, area):
            u = User.objects.create_user(nombre, password="x")
            PerfilUnidad.objects.create(usuario=u, servicio_unidad=cls.eq, rol=rol)
            PerfilUnidad.objects.create(usuario=u, servicio_unidad=area, rol=rol)
            return u

        cls.auxiliar = User.objects.create_user("zz_tk_auxiliar", password="x")
        cls.usuario_suelto = User.objects.create_user("zz_tk_suelto", password="x")
        cls.tecnico_asignado = tecnico("zz_tk_asignado", "digitador", cls.area)
        cls.otro_tecnico = tecnico("zz_tk_otro", "digitador", cls.area)
        cls.hermano_de_area = tecnico("zz_tk_hermano", "digitador", cls.u_mant)
        cls.tecnico_ajeno = tecnico("zz_tk_ajeno", "digitador", cls.u_soporte)
        cls.administrador = tecnico("zz_tk_admin", "admin", cls.area)

    def _armar_ticket(self, **cambios):
        datos = {
            "dispositivo": self.dispositivo,
            "area_destino": self.area,
            "asignado_a": self.usuario,
            "problema": "No enciende.",
            "solicitante": self.usuario,
            "creado_por": self.usuario,
            "fecha_solicitud": timezone.localdate(),
        }
        datos.update(cambios)
        if "anio" not in datos:
            datos["anio"] = timezone.localdate().year
        if "correlativo" not in datos:
            datos["correlativo"] = siguiente_correlativo(
                datos["anio"], datos["area_destino"].nombre_unidad
            )
        return TicketMantenimiento(**datos)

    def _ticket_de_prueba(self, **cambios):
        ticket = self._armar_ticket(**cambios)
        ticket.save()
        return ticket

    def test_el_numero_del_ticket_lleva_el_area_el_anio_y_cuatro_digitos(self):
        ticket = self._ticket_de_prueba()
        self.assertEqual(ticket.numero_ticket, f"TK-B-{ticket.anio}-0001")

    def test_dos_areas_pueden_tener_el_mismo_correlativo(self):
        """El prefijo es lo unico que los distingue, y por eso tiene que ir.

        Cada area numera por su cuenta: dos encargos distintos llevan el
        correlativo 1 el mismo anio y no chocan.
        """
        de_biomedico = self._ticket_de_prueba()
        de_soporte = self._ticket_de_prueba(area_destino=self.u_soporte)

        self.assertEqual(de_biomedico.correlativo, de_soporte.correlativo)
        self.assertNotEqual(de_biomedico.numero_ticket, de_soporte.numero_ticket)
        self.assertTrue(de_soporte.numero_ticket.startswith("TK-ST-"))

    def test_un_ticket_sin_guardar_no_tiene_numero(self):
        self.assertEqual(self._armar_ticket(correlativo=1).numero_ticket, "SIN ASIGNAR")

    def test_el_correlativo_reinicia_cada_anio(self):
        self.assertEqual(siguiente_correlativo(2026, "BIOMEDICO"), 1)
        self.assertEqual(siguiente_correlativo(2026, "BIOMEDICO"), 2)
        self.assertEqual(siguiente_correlativo(2027, "BIOMEDICO"), 1)

    def test_cada_area_lleva_su_propia_serie(self):
        """Pedir un numero en un area no mueve el contador de las otras."""
        self.assertEqual(siguiente_correlativo(2026, "BIOMEDICO"), 1)
        self.assertEqual(siguiente_correlativo(2026, "MANTENIMIENTO"), 1)
        self.assertEqual(siguiente_correlativo(2026, "SOPORTE TECNOLOGICO"), 1)
        self.assertEqual(siguiente_correlativo(2026, "BIOMEDICO"), 2)

    def test_los_numeros_no_se_repiten_al_pedirlos_en_serie(self):
        numeros = [siguiente_correlativo(2030, "BIOMEDICO") for _ in range(5)]
        self.assertEqual(numeros, [1, 2, 3, 4, 5])

    def test_el_correlativo_se_pide_con_la_fila_bloqueada(self):
        # En SQLite Django descarta FOR UPDATE sin avisar, asi que el SQL
        # capturado no sirve: se fija la llamada. Si un refactor quita el
        # bloqueo, esta prueba falla aunque la serie siga saliendo correcta.
        real = QuerySet.select_for_update
        pedidos = []

        def espia(queryset, *args, **kwargs):
            pedidos.append(queryset.model)
            return real(queryset, *args, **kwargs)

        with mock.patch.object(QuerySet, "select_for_update", espia):
            siguiente_correlativo(2031, "BIOMEDICO")
        self.assertIn(CorrelativoTicket, pedidos)

    def test_dos_tickets_no_pueden_compartir_numero(self):
        # La garantia real es el constraint de la base, no el bloqueo.
        primero = self._ticket_de_prueba()
        # bulk_create se salta save() y con el su full_clean: asi la prueba
        # llega a la base, que es lo que importa cuando dos peticiones
        # validan a la vez y ambas creen que el numero esta libre.
        duplicado = self._armar_ticket(
            anio=primero.anio, correlativo=primero.correlativo
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                TicketMantenimiento.objects.bulk_create([duplicado])

    def test_un_ticket_sin_equipo_necesita_el_nombre_escrito(self):
        with self.assertRaises(ValidationError) as ctx:
            self._armar_ticket(dispositivo=None, equipo_descrito="").full_clean()
        self.assertIn("equipo_descrito", ctx.exception.message_dict)

    def test_un_ticket_con_equipo_no_admite_nombre_escrito(self):
        # Los dos a la vez significa que alguien describio a mano un equipo
        # que si existe.
        with self.assertRaises(ValidationError):
            self._armar_ticket(equipo_descrito="Monitor").full_clean()

    def test_un_ticket_sin_equipo_registrado_se_guarda_con_su_nombre(self):
        ticket = self._ticket_de_prueba(dispositivo=None, equipo_descrito="Monitor")
        self.assertIsNone(ticket.dispositivo)

    def test_la_fecha_de_solicitud_no_puede_ser_futura(self):
        manana = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaises(ValidationError) as ctx:
            self._armar_ticket(fecha_solicitud=manana).full_clean()
        self.assertIn("fecha_solicitud", ctx.exception.message_dict)

    def test_rechazar_exige_el_motivo(self):
        with self.assertRaises(ValidationError) as ctx:
            self._armar_ticket(estado=EstadoTicket.RECHAZADO).full_clean()
        self.assertIn("motivo_rechazo", ctx.exception.message_dict)

    def test_un_ticket_nuevo_nace_pedido_digital_y_sin_criticidad(self):
        ticket = self._ticket_de_prueba()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)
        self.assertEqual(ticket.origen, OrigenOrdenTrabajo.DIGITAL)
        self.assertIsNone(ticket.criticidad)

    def test_cambiar_la_criticidad_deja_de_que_valor_a_cual(self):
        ticket = self._ticket_de_prueba()
        anotar_movimiento(
            ticket,
            TipoMovimientoTicket.CRITICIDAD,
            "Baja",
            "Alta",
            self.usuario,
            motivo="Detiene la consulta.",
        )
        movimiento = ticket.movimientos.get()
        self.assertEqual(
            (movimiento.valor_anterior, movimiento.valor_nuevo), ("Baja", "Alta")
        )
        self.assertEqual(movimiento.tipo, TipoMovimientoTicket.CRITICIDAD)
        self.assertEqual(movimiento.motivo, "Detiene la consulta.")
        self.assertEqual(movimiento.hecho_por, self.usuario)
        self.assertIsNotNone(movimiento.fecha)

    def test_dos_reasignaciones_dejan_dos_lineas_y_no_se_pisan(self):
        # El motivo de que esto sea tabla y no columnas: con columnas, el
        # traspaso intermedio (Ana -> Beto) se perderia al llegar a Carla.
        ana = User.objects.create_user("zz_ana_bitacora", password="x")
        beto = User.objects.create_user("zz_beto_bitacora", password="x")
        ticket = self._ticket_de_prueba(asignado_a=ana)
        anotar_movimiento(ticket, TipoMovimientoTicket.ASIGNACION, "Ana", "Beto", ana)
        anotar_movimiento(
            ticket, TipoMovimientoTicket.ASIGNACION, "Beto", "Carla", beto
        )
        lineas = list(ticket.movimientos.all())
        self.assertEqual(len(lineas), 2)
        self.assertNotEqual(lineas[0].pk, lineas[1].pk)
        self.assertEqual(
            [(m.valor_anterior, m.valor_nuevo) for m in lineas],
            [("Ana", "Beto"), ("Beto", "Carla")],
        )
        self.assertEqual([m.hecho_por for m in lineas], [ana, beto])

    # ---- Quien puede que ----------------------------------------------

    def test_un_empleado_cualquiera_puede_pedir_ayuda(self):
        self.assertTrue(puede_pedir_ayuda(self.auxiliar))  # sin perfil en EQ

    def test_un_usuario_sin_empleado_tambien_puede_pedir_ayuda(self):
        self.assertTrue(puede_pedir_ayuda(self.usuario_suelto))

    def test_un_anonimo_no_puede_pedir_ayuda(self):
        self.assertFalse(puede_pedir_ayuda(AnonymousUser()))

    def test_pedir_ayuda_no_abre_el_inventario(self):
        # El anti objetivo: el mismo usuario que puede pedir no ve el listado.
        self.assertTrue(puede_pedir_ayuda(self.auxiliar))
        self.assertFalse(puede_visualizar_equipos(self.auxiliar))

    def test_atender_tickets_es_el_permiso_de_mantenimiento(self):
        self.assertTrue(puede_atender_tickets(self.tecnico_asignado))
        self.assertFalse(puede_atender_tickets(self.auxiliar))
        self.assertFalse(puede_atender_tickets(AnonymousUser()))

    def test_solo_el_asignado_actua_sobre_el_ticket(self):
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertTrue(puede_actuar_sobre_ticket(self.tecnico_asignado, ticket))
        self.assertFalse(puede_actuar_sobre_ticket(self.otro_tecnico, ticket))
        self.assertFalse(puede_actuar_sobre_ticket(self.auxiliar, ticket))

    def test_ni_el_administrador_actua_sobre_un_ticket_ajeno(self):
        """Los encargos no tienen excepcion: solo actua la persona asignada.

        El inventario si conserva la salida del supervisor -por el equipo sin
        area, que si no no lo programa nadie-, pero aqui no hace falta:
        un encargo siempre nace con area y con persona.
        """
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertFalse(puede_actuar_sobre_ticket(self.administrador, ticket))

    def test_un_anonimo_no_actua_ni_reasigna(self):
        # Un anonimo tiene pk None: ningun cruce de ids debe igualarlo a nadie.
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertFalse(puede_actuar_sobre_ticket(AnonymousUser(), ticket))
        self.assertFalse(puede_reasignar_ticket(AnonymousUser(), ticket))

    def test_otro_del_area_no_acepta_pero_si_reasigna(self):
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertFalse(puede_actuar_sobre_ticket(self.otro_tecnico, ticket))
        self.assertTrue(puede_reasignar_ticket(self.otro_tecnico, ticket))

    def test_no_reasigna_quien_es_de_otra_area(self):
        """Ninguna de las tres areas toca los encargos de otra."""
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertFalse(puede_reasignar_ticket(self.hermano_de_area, ticket))

    def test_reasigna_el_companero_de_la_misma_area(self):
        """La valvula del diseno sigue abierta dentro del area."""
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertTrue(puede_reasignar_ticket(self.otro_tecnico, ticket))

    def test_quien_es_de_otra_area_no_reasigna(self):
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertFalse(puede_reasignar_ticket(self.tecnico_ajeno, ticket))
        self.assertFalse(puede_reasignar_ticket(self.auxiliar, ticket))

    def test_quien_ve_todas_las_areas_reasigna(self):
        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        self.assertTrue(puede_reasignar_ticket(self.administrador, ticket))

    def _vista_con_el_candado(self, decorador):
        @decorador
        def vista(request, **kwargs):
            return "paso"

        return vista

    def _peticion_de(self, usuario):
        from django.test import RequestFactory

        peticion = RequestFactory().get("/")
        peticion.user = usuario
        return peticion

    def test_el_decorador_falla_cerrado_si_la_ruta_no_trae_el_ticket(self):
        from django.core.exceptions import ImproperlyConfigured

        from .decorators import (
            exige_pertenencia_al_ticket,
            exige_pertenencia_al_ticket_json,
        )

        for decorador in (exige_pertenencia_al_ticket, exige_pertenencia_al_ticket_json):
            vista = self._vista_con_el_candado(decorador)
            with self.assertRaises(ImproperlyConfigured):
                vista(self._peticion_de(self.tecnico_asignado), hoja_id=1)

    def test_el_decorador_niega_al_que_no_es_del_area(self):
        from .decorators import (
            exige_pertenencia_al_ticket,
            exige_pertenencia_al_ticket_json,
        )

        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        peticion = self._peticion_de(self.tecnico_ajeno)

        respuesta = self._vista_con_el_candado(exige_pertenencia_al_ticket)(
            peticion, ticket_id=ticket.pk
        )
        self.assertEqual(respuesta.status_code, 302)

        respuesta = self._vista_con_el_candado(exige_pertenencia_al_ticket_json)(
            peticion, ticket_id=ticket.pk
        )
        self.assertEqual(respuesta.status_code, 403)

    def test_el_decorador_solo_deja_pasar_a_la_persona_asignada(self):
        """El candado de actuar es el mas estrecho: ni el companero ni el admin.

        Que el companero no pase no lo deja fuera del encargo: tiene su
        propio candado, el de reasignar, que es un derecho de otro tamano.
        """
        from .decorators import exige_pertenencia_al_ticket

        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        vista = self._vista_con_el_candado(exige_pertenencia_al_ticket)

        self.assertEqual(
            vista(self._peticion_de(self.tecnico_asignado), ticket_id=ticket.pk),
            "paso",
        )
        for usuario in (self.otro_tecnico, self.administrador):
            with self.subTest(usuario=usuario.username):
                self.assertNotEqual(
                    vista(self._peticion_de(usuario), ticket_id=ticket.pk), "paso"
                )

    def test_el_candado_de_actuar_no_deja_pasar_a_quien_solo_puede_reasignar(self):
        # Actuar (aceptar) y reasignar son derechos de distinto tamano. Si un
        # dia se funden en un candado, el mas holgado ganaria en toda ruta que
        # lo lleve y esta prueba tiene que fallar.
        from .decorators import (
            exige_pertenencia_al_ticket,
            exige_pertenencia_al_ticket_json,
            exige_poder_reasignar_el_ticket,
            exige_poder_reasignar_el_ticket_json,
        )

        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        peticion = self._peticion_de(self.otro_tecnico)

        self.assertTrue(puede_reasignar_ticket(self.otro_tecnico, ticket))
        self.assertFalse(puede_actuar_sobre_ticket(self.otro_tecnico, ticket))

        estricto = self._vista_con_el_candado(exige_pertenencia_al_ticket)
        self.assertEqual(estricto(peticion, ticket_id=ticket.pk).status_code, 302)
        estricto_json = self._vista_con_el_candado(exige_pertenencia_al_ticket_json)
        self.assertEqual(estricto_json(peticion, ticket_id=ticket.pk).status_code, 403)

        holgado = self._vista_con_el_candado(exige_poder_reasignar_el_ticket)
        self.assertEqual(holgado(peticion, ticket_id=ticket.pk), "paso")
        holgado_json = self._vista_con_el_candado(exige_poder_reasignar_el_ticket_json)
        self.assertEqual(holgado_json(peticion, ticket_id=ticket.pk), "paso")

    def test_el_candado_de_reasignar_niega_al_de_otra_area(self):
        from .decorators import (
            exige_poder_reasignar_el_ticket,
            exige_poder_reasignar_el_ticket_json,
        )

        ticket = self._ticket_de_prueba(asignado_a=self.tecnico_asignado)
        peticion = self._peticion_de(self.tecnico_ajeno)
        vista = self._vista_con_el_candado(exige_poder_reasignar_el_ticket)
        self.assertEqual(vista(peticion, ticket_id=ticket.pk).status_code, 302)
        vista = self._vista_con_el_candado(exige_poder_reasignar_el_ticket_json)
        self.assertEqual(vista(peticion, ticket_id=ticket.pk).status_code, 403)

    def test_el_candado_de_reasignar_tambien_falla_cerrado_sin_ticket_en_la_ruta(self):
        from django.core.exceptions import ImproperlyConfigured

        from .decorators import (
            exige_poder_reasignar_el_ticket,
            exige_poder_reasignar_el_ticket_json,
        )

        for decorador in (
            exige_poder_reasignar_el_ticket,
            exige_poder_reasignar_el_ticket_json,
        ):
            vista = self._vista_con_el_candado(decorador)
            with self.assertRaises(ImproperlyConfigured):
                vista(self._peticion_de(self.otro_tecnico), hoja_id=1)

    def test_el_decorador_deja_al_404_de_la_vista_un_ticket_inexistente(self):
        from .decorators import exige_pertenencia_al_ticket

        vista = self._vista_con_el_candado(exige_pertenencia_al_ticket)
        self.assertEqual(
            vista(self._peticion_de(self.tecnico_ajeno), ticket_id=999999), "paso"
        )

    def test_exige_pedir_ayuda_deja_entrar_al_auxiliar_y_no_al_anonimo(self):
        from .decorators import exige_pedir_ayuda

        vista = self._vista_con_el_candado(exige_pedir_ayuda)
        self.assertEqual(vista(self._peticion_de(self.auxiliar)), "paso")
        self.assertEqual(vista(self._peticion_de(AnonymousUser())).status_code, 302)

    def test_exige_atender_tickets_cierra_la_cola_al_auxiliar(self):
        from .decorators import exige_atender_tickets, exige_atender_tickets_json

        peticion = self._peticion_de(self.auxiliar)
        self.assertEqual(
            self._vista_con_el_candado(exige_atender_tickets)(peticion).status_code,
            302,
        )
        self.assertEqual(
            self._vista_con_el_candado(exige_atender_tickets_json)(peticion).status_code,
            403,
        )


class ZonaDelSolicitanteTests(TestCase):
    """La puerta de quien pide ayuda: sus equipos, sus tickets y la solicitud.

    El anti objetivo del diseno manda aqui: pedir ayuda no abre el inventario.
    Por eso quien protagoniza estas pruebas es un auxiliar sin perfil en EQ.
    """

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.registrador = User.objects.create_user("zz_zona_reg", password="x")

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.registrador,
                    "modificado_por": cls.registrador,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_biomedico = unidad("BIOMEDICO", "BIO")
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")
        cls.u_mantenimiento = unidad("MANTENIMIENTO", "MAN")

        # La base de pruebas nace de migraciones y no trae las unidades de
        # mantenimiento: se aplica el mismo mapa que siembra 0048.
        for categoria, area in AREA_POR_CATEGORIA.items():
            CategoriaEquipo.objects.filter(nombre=categoria).update(
                area_responsable=unidad(area, area[:3])
            )

        cls.auxiliar = User.objects.create_user("zz_zona_aux", password="x")
        cls.otro_usuario = User.objects.create_user("zz_zona_otro", password="x")

        def empleado(dni, nombre, usuario):
            return Empleado.objects.create(
                dni=dni,
                primer_nombre=nombre,
                primer_apellido="PRUEBA",
                estado=EstadoRegistro.ACTIVO,
                usuario=usuario,
                creado_por=cls.registrador,
                modificado_por=cls.registrador,
            )

        cls.empleado_auxiliar = empleado("0801199000001", "ANA", cls.auxiliar)
        cls.empleado_otro = empleado("0801199000002", "BETO", cls.otro_usuario)

        def tecnico(nombre, area):
            usuario = User.objects.create_user(nombre, password="x")
            PerfilUnidad.objects.create(
                usuario=usuario, servicio_unidad=cls.eq, rol="digitador"
            )
            PerfilUnidad.objects.create(
                usuario=usuario, servicio_unidad=area, rol="digitador"
            )
            return usuario

        cls.tecnico_biomedico = tecnico("zz_zona_bio", cls.u_biomedico)
        cls.tecnico_soporte = tecnico("zz_zona_sop", cls.u_soporte)
        # Un companero del mismo turno y un tecnico de otra area: la
        # reasignacion es justamente lo que cruza de un area a la otra.
        cls.otro_biomedico = tecnico("zz_zona_bio2", cls.u_biomedico)
        cls.tecnico_mantenimiento = tecnico("zz_zona_man", cls.u_mantenimiento)

        cls.ubicacion = ExpedienteUbicacion.objects.create(
            unidad_no_clinica=unidad("BODEGA ZONA DE PRUEBA", "BZP"),
            tipo=ExpedienteUbicacion.TIPO_NO_CLINICA,
        )

        # Un equipo por usuario registrador: el tipo y la procedencia que arma
        # el ayudante llevan su pk en el nombre, y los dos son unicos.
        cls.monitor_critico = _dispositivo_de_prueba(cls.auxiliar, categoria="MEDICO")
        cls.monitor_critico.criticidad = CriticidadDispositivo.ALTA
        cls.monitor_critico.save(update_fields=["criticidad"])
        cls._asignar(cls.monitor_critico, cls.empleado_auxiliar)

        cls.equipo_ajeno = _dispositivo_de_prueba(cls.otro_usuario, categoria="MEDICO")
        cls._asignar(cls.equipo_ajeno, cls.empleado_otro)

        # Una categoria que nadie clasifico: no tiene area responsable.
        CategoriaEquipo.objects.create(nombre="SIN CLASIFICAR ZONA")
        cls.equipo_sin_area = _dispositivo_de_prueba(
            cls.registrador, categoria="SIN CLASIFICAR ZONA"
        )
        cls._asignar(cls.equipo_sin_area, cls.empleado_auxiliar)

    @classmethod
    def _asignar(cls, dispositivo, empleado):
        return AsignacionDispositivo.objects.create(
            dispositivo=dispositivo,
            ubicacion=cls.ubicacion,
            responsable=empleado,
            creado_por=cls.registrador,
            modificado_por=cls.registrador,
        )

    def _datos(self, **cambios):
        datos = {
            "problema": "No enciende.",
            "asignado_a": str(self.tecnico_biomedico.pk),
        }
        datos.update(cambios)
        return datos

    def _equipo_electrico_a_mi_cargo(self):
        """Un equipo cuya categoria enruta a MANTENIMIENTO, el area de uno solo.

        El tipo que arma el ayudante lleva en el nombre la pk de quien lo
        registra, y ese nombre es unico: hace falta un usuario nuevo cada vez.
        """
        registrador = User.objects.create_user(
            "zz_zona_elec_%s" % Dispositivo.objects.count(), password="x"
        )
        equipo = _dispositivo_de_prueba(registrador, categoria="ELECTRICO")
        self._asignar(equipo, self.empleado_auxiliar)
        return equipo

    def test_ningun_comentario_de_plantilla_se_imprime_en_pantalla(self):
        """Un {# #} de varias lineas no es un comentario: es texto.

        Django reconoce esa forma solo dentro de una linea. Partida en dos,
        el lexer no la ve y la plantilla la escupe tal cual en medio de la
        pagina, corchetes y numeral incluidos. Paso en el formulario de
        asistencia y se vio en produccion.

        Se revisan los archivos y no el HTML servido porque el comentario que
        esta fuera de un bloque no se imprime, y manana puede entrar en uno.
        """
        import pathlib
        import re

        carpeta = pathlib.Path(__file__).resolve().parent / "templates"
        patron = re.compile(r"\{#.*?#\}", re.S)
        culpables = [
            plantilla.name
            for plantilla in carpeta.rglob("*.html")
            for comentario in patron.findall(plantilla.read_text(encoding="utf-8"))
            if "\n" in comentario
        ]

        self.assertEqual(culpables, [])

    # ---- Lo que no se vuelve a preguntar -------------------------------

    def test_la_ficha_del_equipo_registrado_viene_cargada(self):
        # El numero esta en el inventario: hacer que quien reporta vaya a
        # leer la etiqueta pegada al aparato es pedirle que copie un dato que
        # el sistema ya tiene.
        self.monitor_critico.inventario_numero_ficha = "F/345398"
        self.monitor_critico.save(update_fields=["inventario_numero_ficha"])

        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            initial={"dispositivo": self.monitor_critico.pk},
        )

        self.assertEqual(formulario.initial["ficha_o_inventario"], "F/345398")

    def test_la_ficha_cargada_no_pisa_lo_que_la_persona_escribio(self):
        self.monitor_critico.inventario_numero_ficha = "F/345398"
        self.monitor_critico.save(update_fields=["inventario_numero_ficha"])

        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(
                dispositivo=str(self.monitor_critico.pk),
                ficha_o_inventario="ESCRITO A MANO",
            ),
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(
            formulario.cleaned_data["ficha_o_inventario"], "ESCRITO A MANO"
        )

    def test_con_un_solo_responsable_en_el_area_viene_marcado(self):
        electrico = self._equipo_electrico_a_mi_cargo()

        formulario = PedirAyudaForm(
            usuario=self.auxiliar, initial={"dispositivo": electrico.pk}
        )

        self.assertEqual(
            formulario.initial["asignado_a"], self.tecnico_mantenimiento.pk
        )

    def test_con_varios_responsables_no_se_marca_a_ninguno(self):
        # Biomedico tiene dos. Marcar a uno seria dirigir el encargo a quien
        # quiza no esta de turno, que es justo lo que el diseno evita.
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            initial={"dispositivo": self.monitor_critico.pk},
        )

        self.assertIsNone(formulario.initial.get("asignado_a"))

    def test_el_aviso_de_la_rotacion_solo_sale_en_mantenimiento(self):
        # Con dos en el area: el aviso acompana a la eleccion, y donde hay
        # una sola persona no hay eleccion ni desplegable donde ponerlo.
        from usuario.models import PerfilUnidad

        PerfilUnidad.objects.create(
            usuario=User.objects.create_user("zz_zona_man2", password="x"),
            servicio_unidad=self.u_mantenimiento,
            rol="digitador",
        )
        electrico = self._equipo_electrico_a_mi_cargo()

        en_mantenimiento = PedirAyudaForm(
            usuario=self.auxiliar, initial={"dispositivo": electrico.pk}
        )
        en_biomedico = PedirAyudaForm(
            usuario=self.auxiliar,
            initial={"dispositivo": self.monitor_critico.pk},
        )

        self.assertIn(
            "rotan", en_mantenimiento.fields["asignado_a"].help_text
        )
        self.assertEqual(en_biomedico.fields["asignado_a"].help_text, "")

    def test_la_descripcion_de_la_falla_es_obligatoria(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.monitor_critico.pk), problema=""),
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("problema", formulario.errors)

    def test_con_un_solo_responsable_no_hay_desplegable(self):
        # Un desplegable de un solo elemento no es una eleccion: es un paso
        # de mas y una forma de equivocarse, porque se puede dejar sin tocar.
        electrico = self._equipo_electrico_a_mi_cargo()

        formulario = PedirAyudaForm(
            usuario=self.auxiliar, initial={"dispositivo": electrico.pk}
        )

        self.assertEqual(formulario.responsable_unico, self.tecnico_mantenimiento)
        self.assertTrue(formulario.fields["asignado_a"].widget.is_hidden)

    def test_con_varios_responsables_el_desplegable_se_queda(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            initial={"dispositivo": self.monitor_critico.pk},
        )

        self.assertIsNone(formulario.responsable_unico)
        self.assertFalse(formulario.fields["asignado_a"].widget.is_hidden)

    def test_el_campo_oculto_sigue_sin_aceptar_a_otra_persona(self):
        # Oculto no es confiado: el valor se valida contra el mismo queryset
        # de una sola persona, asi que un POST a mano no puede dirigir el
        # encargo a otra.
        electrico = self._equipo_electrico_a_mi_cargo()

        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(
                dispositivo=str(electrico.pk),
                asignado_a=str(self.tecnico_soporte.pk),
            ),
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("asignado_a", formulario.errors)

    def test_el_desplegable_de_personas_se_marca_para_buscarse(self):
        # La clase y el atributo son el contrato con el script que enciende
        # el buscador; sin ellos el campo queda como un desplegable pelado.
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            initial={"dispositivo": self.monitor_critico.pk},
        )

        self.assertEqual(
            formulario.fields["asignado_a"].widget.attrs["data-buscador"],
            "personas",
        )

    def test_un_area_sin_personal_lo_dice_en_vez_de_callarse(self):
        """El desplegable vacio es un callejon sin salida sin explicacion.

        Quien reporta cree que hizo algo mal y vuelve al telefono, que es
        justo lo que esta zona existe para evitar. Se nombra el area y se
        dice a donde ir, igual que con la categoria sin area responsable.
        """
        from usuario.models import PerfilUnidad

        PerfilUnidad.objects.filter(
            servicio_unidad=self.u_biomedico
        ).delete()

        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(
                dispositivo=str(self.monitor_critico.pk), asignado_a=""
            ),
        )

        self.assertTrue(formulario.area_sin_personal)
        self.assertFalse(formulario.is_valid())
        self.assertIn(
            "BIOMEDICO",
            " ".join(formulario.errors["__all__"]),
        )

    def test_con_personal_en_el_area_no_sale_ese_aviso(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            initial={"dispositivo": self.monitor_critico.pk},
        )

        self.assertFalse(formulario.area_sin_personal)

    # ---- No pedir dos veces lo mismo -----------------------------------

    def test_el_equipo_con_solicitud_en_pie_sale_marcado(self):
        """La impresora sigue sin funcionar y quien la reporto vuelve a pedir.

        Dos encargos por la misma averia son dos turnos en la cola y dos
        salidas del tecnico para una sola falla.
        """
        crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )

        self.client.force_login(self.auxiliar)
        respuesta = self.client.get(reverse("mis_equipos_equipos"))

        marcados = {
            equipo.pk
            for equipo in respuesta.context["equipos"]
            if equipo.ya_tiene_encargo
        }
        self.assertEqual(marcados, {self.monitor_critico.pk})
        self.assertContains(respuesta, "Ya solicitado")

    def test_el_formulario_rechaza_pedir_dos_veces_el_mismo_equipo(self):
        # El boton bloqueado es presentacion: a la pantalla se llega tambien
        # por la URL con el equipo en la direccion.
        crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )

        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.monitor_critico.pk)),
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("dispositivo", formulario.errors)

    def test_un_encargo_cerrado_deja_volver_a_pedir(self):
        # Resuelto, rechazado y retirado no cuentan: entonces si hace falta
        # volver a pedir.
        ticket = crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )
        rechazar_ticket(ticket, self.tecnico_biomedico, motivo="No es nuestra.")

        self.assertEqual(equipos_con_encargo_abierto(self.auxiliar), set())

        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.monitor_critico.pk)),
        )
        self.assertTrue(formulario.is_valid(), formulario.errors)

    # ---- A que area pertenece alguien ---------------------------------

    def _personal_no_clinico(self, usuario, unidad, estado=EstadoRegistro.ACTIVO):
        from rrhh.models import PersonalNoClinico

        empleado = Empleado.objects.create(
            dni="08011990%05d" % usuario.pk,
            primer_nombre="RRHH",
            primer_apellido="PRUEBA",
            estado=estado,
            usuario=usuario,
            creado_por=self.registrador,
            modificado_por=self.registrador,
        )
        PersonalNoClinico.objects.create(
            empleado=empleado,
            servicio_unidad=unidad,
            creado_por=self.registrador,
            modificado_por=self.registrador,
        )
        return empleado

    def test_pertenece_al_area_quien_la_tiene_en_su_ficha_de_rrhh(self):
        """RRHH es donde el hospital registra a su gente, y donde la mueve.

        Mirar solo el perfil dejaba vacias las tres areas de mantenimiento
        aunque el personal estuviera dado de alta, y con ellas los
        selectores de responsable.
        """
        tecnico = User.objects.create_user("zz_rrhh_sop", password="x")
        self._personal_no_clinico(tecnico, self.u_soporte)

        self.assertIn(tecnico.pk, usuarios_en_areas(["SOPORTE TECNOLOGICO"]))

    def test_el_personal_inactivo_no_pertenece_a_ninguna_area(self):
        retirado = User.objects.create_user("zz_rrhh_ret", password="x")
        self._personal_no_clinico(
            retirado, self.u_soporte, estado=EstadoRegistro.INACTIVO
        )

        self.assertNotIn(retirado.pk, usuarios_en_areas(["SOPORTE TECNOLOGICO"]))

    def test_el_perfil_de_unidad_se_sigue_contando(self):
        # Quitarlo sacaria de los selectores a quien hoy aparece por esa via
        # sin tener ficha en la unidad.
        self.assertIn(
            self.tecnico_biomedico.pk, usuarios_en_areas(["BIOMEDICO"])
        )

    def test_la_ficha_de_rrhh_llena_el_desplegable_de_personas(self):
        # La prueba de punta a punta: alguien dado de alta en RRHH aparece
        # como posible responsable sin tocarle el perfil.
        tecnico = User.objects.create_user("zz_rrhh_elec", password="x")
        self._personal_no_clinico(tecnico, self.u_mantenimiento)
        electrico = self._equipo_electrico_a_mi_cargo()

        formulario = PedirAyudaForm(
            usuario=self.auxiliar, initial={"dispositivo": electrico.pk}
        )

        self.assertIn(
            tecnico.pk,
            {u.pk for u in formulario.fields["asignado_a"].queryset},
        )

    # ---- El aviso de lo que espera a su nombre -------------------------

    def test_el_contador_cuenta_solo_lo_pedido_y_a_su_nombre(self):
        pedido = crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )
        crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.otro_biomedico,
            problema="Tampoco enciende.",
        )

        self.assertEqual(encargos_pendientes(self.tecnico_biomedico), 1)

        aceptar_ticket(
            pedido, self.tecnico_biomedico, criticidad=CriticidadDispositivo.ALTA
        )

        # Aceptado ya esta en manos de alguien: seguir avisando seria ruido.
        self.assertEqual(encargos_pendientes(self.tecnico_biomedico), 0)

    def test_quien_no_atiende_encargos_no_consulta_la_base(self):
        self.assertEqual(encargos_pendientes(self.auxiliar), 0)
        self.assertEqual(encargos_pendientes(AnonymousUser()), 0)

    # ---- Mis equipos ---------------------------------------------------

    def test_mis_equipos_pagina_de_a_diez(self):
        for _ in range(11):
            self._asignar(
                _dispositivo_de_prueba(
                    User.objects.create_user("zz_pag_%s" % _, password="x")
                ),
                self.empleado_auxiliar,
            )

        self.client.force_login(self.auxiliar)
        respuesta = self.client.get(reverse("mis_equipos_equipos"))

        self.assertEqual(len(respuesta.context["equipos"]), 10)
        self.assertTrue(respuesta.context["page_obj"].has_next())

        segunda = self.client.get(reverse("mis_equipos_equipos"), {"page": 2})
        self.assertEqual(segunda.context["page_obj"].number, 2)

    def test_mis_equipos_solo_muestra_los_que_tengo_a_cargo(self):
        self.client.force_login(self.auxiliar)
        respuesta = self.client.get(reverse("mis_equipos_equipos"))

        self.assertEqual(respuesta.status_code, 200)
        vistos = {equipo.pk for equipo in respuesta.context["equipos"]}
        self.assertIn(self.monitor_critico.pk, vistos)
        self.assertNotIn(self.equipo_ajeno.pk, vistos)

    def test_equipos_a_cargo_de_mira_la_asignacion_abierta(self):
        self.assertEqual(
            {equipo.pk for equipo in equipos_a_cargo_de(self.otro_usuario)},
            {self.equipo_ajeno.pk},
        )

    def test_quien_no_tiene_empleado_enlazado_no_tiene_equipos_a_cargo(self):
        suelto = User.objects.create_user("zz_zona_suelto", password="x")
        self.assertEqual(list(equipos_a_cargo_de(suelto)), [])
        self.assertEqual(list(equipos_a_cargo_de(AnonymousUser())), [])

    def test_la_zona_del_solicitante_no_abre_el_inventario(self):
        # El anti objetivo, por el lado de las pantallas: ni un enlace al
        # inventario, al alta o a la ficha del equipo.
        self.client.force_login(self.auxiliar)
        prohibidos = (
            reverse("listado_dispositivos_equipos"),
            reverse("registrar_dispositivo_equipos"),
            reverse(
                "detalle_dispositivo_equipos", args=[self.monitor_critico.pk]
            ),
        )

        for ruta in (
            "mis_equipos_equipos",
            "mis_tickets_equipos",
            "pedir_ayuda_equipos",
        ):
            respuesta = self.client.get(reverse(ruta))
            self.assertEqual(respuesta.status_code, 200)
            for enlace in prohibidos:
                self.assertNotContains(respuesta, enlace)

    def test_un_anonimo_no_entra_a_la_zona_del_solicitante(self):
        for ruta in (
            "mis_equipos_equipos",
            "mis_tickets_equipos",
            "pedir_ayuda_equipos",
        ):
            self.assertEqual(self.client.get(reverse(ruta)).status_code, 302)

    # ---- El formulario -------------------------------------------------

    def test_pedir_ayuda_de_un_equipo_registrado_no_pregunta_el_area(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.monitor_critico.pk)),
        )
        self.assertNotIn("area_destino", formulario.fields)
        self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_el_ticket_sin_equipo_exige_elegir_area(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(equipo_descrito="Impresora de recepción"),
        )
        self.assertIn("area_destino", formulario.fields)
        self.assertFalse(formulario.is_valid())
        self.assertIn("area_destino", formulario.errors)

    def test_el_ticket_sin_equipo_se_pide_al_area_elegida(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(
                equipo_descrito="Impresora de recepción",
                ficha_o_inventario="F/123",
                area_destino=str(self.u_biomedico.pk),
            ),
        )
        self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_el_area_que_se_ofrece_son_las_tres_de_mantenimiento(self):
        formulario = PedirAyudaForm(usuario=self.auxiliar)
        ofrecidas = {
            unidad.nombre_unidad
            for unidad in formulario.fields["area_destino"].queryset
        }
        self.assertEqual(ofrecidas, set(AREAS_DE_MANTENIMIENTO))

    def test_quien_pide_no_puede_elegir_la_criticidad(self):
        self.assertNotIn("criticidad", PedirAyudaForm(usuario=self.auxiliar).fields)

    def test_la_persona_asignada_debe_ser_del_area_destino(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(
                dispositivo=str(self.monitor_critico.pk),
                asignado_a=str(self.tecnico_soporte.pk),
            ),
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("asignado_a", formulario.errors)

    def test_elegir_la_persona_es_obligatorio(self):
        # El diseno quito a proposito el "que lo tome quien pueda": un encargo
        # que le aparece al area entera no tiene a nadie que responda por el.
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.monitor_critico.pk), asignado_a=""),
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("asignado_a", formulario.errors)

    def test_no_se_puede_pedir_ayuda_por_el_equipo_de_otro(self):
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.equipo_ajeno.pk)),
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("dispositivo", formulario.errors)

    def test_un_equipo_de_categoria_sin_area_no_se_puede_pedir(self):
        # Review Focus 2, por el lado del formulario: lo dice, no crea un
        # ticket que ningun area veria.
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.equipo_sin_area.pk)),
        )
        self.assertFalse(formulario.is_valid())
        self.assertTrue(formulario.non_field_errors())
        self.assertEqual(TicketMantenimiento.objects.count(), 0)

    # ---- El alta del ticket --------------------------------------------

    def test_el_ticket_de_un_equipo_registrado_nace_con_la_criticidad_del_equipo(self):
        ticket = crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )
        self.assertEqual(ticket.criticidad, CriticidadDispositivo.ALTA)
        self.assertEqual(ticket.area_destino, self.u_biomedico)
        self.assertEqual(ticket.solicitante, self.auxiliar)
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)
        self.assertEqual(
            ticket.numero_ticket, f"TK-B-{timezone.localdate().year}-0001"
        )

    def test_el_ticket_sin_equipo_nace_sin_criticidad(self):
        ticket = crear_ticket(
            self.auxiliar,
            equipo_descrito="Impresora de recepción",
            ficha_o_inventario="F/123",
            area_destino=self.u_soporte,
            asignado_a=self.tecnico_soporte,
            problema="No imprime.",
        )
        self.assertIsNone(ticket.criticidad)
        self.assertEqual(ticket.area_destino, self.u_soporte)
        self.assertEqual(ticket.equipo_descrito, "Impresora de recepción")

    def test_el_numero_se_pide_dentro_de_la_transaccion_que_lo_inserta(self):
        # Si el alta falla, el numero no se quema: el siguiente que pida sigue
        # siendo el 1. Un hueco en la serie lo leen los reportes del periodo
        # como un ticket perdido.
        anio = timezone.localdate().year

        with mock.patch.object(
            TicketMantenimiento, "save", side_effect=ValueError("corte")
        ):
            with self.assertRaises(ValueError):
                crear_ticket(
                    self.auxiliar,
                    dispositivo=self.monitor_critico,
                    asignado_a=self.tecnico_biomedico,
                    problema="No enciende.",
                )

        self.assertEqual(siguiente_correlativo(anio, "BIOMEDICO"), 1)

    def test_pedir_ayuda_crea_el_ticket_y_lleva_a_mis_tickets(self):
        self.client.force_login(self.auxiliar)
        respuesta = self.client.post(
            reverse("pedir_ayuda_equipos"),
            self._datos(dispositivo=str(self.monitor_critico.pk)),
        )

        self.assertRedirects(respuesta, reverse("mis_tickets_equipos"))
        ticket = TicketMantenimiento.objects.get()
        self.assertEqual(ticket.dispositivo, self.monitor_critico)
        self.assertEqual(ticket.solicitante, self.auxiliar)
        self.assertEqual(ticket.creado_por, self.auxiliar)
        self.assertEqual(ticket.asignado_a, self.tecnico_biomedico)
        self.assertEqual(ticket.area_destino, self.u_biomedico)

    def test_pedir_ayuda_dice_el_error_del_servicio_en_vez_de_reventar(self):
        # El formulario ya frena la categoria sin area, pero basta que se la
        # quiten desde el admin entre el render y el submit para que el
        # servicio levante ValueError. Sin esta red, el auxiliar que solo
        # queria reportar una computadora recibe un 500. La misma segunda red
        # que ya tiene la digitacion del papel.
        self.client.force_login(self.auxiliar)

        with mock.patch(
            "equipos.views_tickets.crear_ticket",
            side_effect=ValueError("La categoría no pertenece a ningún área."),
        ):
            respuesta = self.client.post(
                reverse("pedir_ayuda_equipos"),
                self._datos(dispositivo=str(self.monitor_critico.pk)),
            )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(
            "no pertenece a ningún área",
            " ".join(respuesta.context["formulario"].non_field_errors()),
        )

    # ---- Mis tickets ----------------------------------------------------

    def test_mis_tickets_no_muestra_los_de_otros(self):
        mio = crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )
        crear_ticket(
            self.otro_usuario,
            dispositivo=self.equipo_ajeno,
            asignado_a=self.tecnico_biomedico,
            problema="Tampoco enciende.",
        )

        self.client.force_login(self.auxiliar)
        respuesta = self.client.get(reverse("mis_tickets_equipos"))
        self.assertEqual(
            {ticket.pk for ticket in respuesta.context["tickets"]}, {mio.pk}
        )

    def test_sigo_viendo_mi_ticket_aunque_el_equipo_cambie_de_responsable(self):
        # Review Focus 4.
        ticket = crear_ticket(
            self.auxiliar,
            dispositivo=self.monitor_critico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )

        abierta = self.monitor_critico.asignaciones.get(fecha_fin__isnull=True)
        abierta.fecha_fin = timezone.now()
        abierta.save()
        self._asignar(self.monitor_critico, self.empleado_otro)

        self.client.force_login(self.auxiliar)
        equipos = self.client.get(reverse("mis_equipos_equipos")).context["equipos"]
        self.assertNotIn(self.monitor_critico.pk, {e.pk for e in equipos})

        tickets = self.client.get(reverse("mis_tickets_equipos")).context["tickets"]
        self.assertIn(ticket.pk, {t.pk for t in tickets})

    def test_un_id_que_no_es_numero_se_rechaza_sin_reventar(self):
        # Decidir que campos se preguntan obliga a leer el id antes de
        # validar; filtrar por una llave primaria no numerica levanta
        # ValueError, y un POST a mano no debe tumbar la pantalla.
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo="abc", area_destino="xyz"),
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("dispositivo", formulario.errors)

    def test_un_equipo_dado_de_baja_ya_no_aparece_entre_mis_equipos(self):
        # La baja no cierra la asignacion, asi que el aparato retirado seguiria
        # a nombre de alguien. Pedirle mantenimiento abriria una orden -y una
        # hoja firmada- por un equipo que el hospital ya no tiene.
        self.monitor_critico.estado = EstadoDispositivo.DADO_DE_BAJA
        self.monitor_critico.save(update_fields=["estado"])

        self.assertNotIn(
            self.monitor_critico.pk,
            {equipo.pk for equipo in equipos_a_cargo_de(self.auxiliar)},
        )
        formulario = PedirAyudaForm(
            usuario=self.auxiliar,
            data=self._datos(dispositivo=str(self.monitor_critico.pk)),
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("dispositivo", formulario.errors)

    def test_un_equipo_fuera_de_servicio_si_aparece_entre_mis_equipos(self):
        # Lo contrario de la prueba anterior, y el limite del filtro: el equipo
        # averiado es justamente el que alguien necesita reportar. Si algun dia
        # el filtro se aprieta de mas, esto tiene que fallar.
        self.monitor_critico.estado = EstadoDispositivo.FUERA_DE_SERVICIO
        self.monitor_critico.save(update_fields=["estado"])

        self.assertIn(
            self.monitor_critico.pk,
            {equipo.pk for equipo in equipos_a_cargo_de(self.auxiliar)},
        )

    def test_el_formulario_sin_equipo_ofrece_personas_desde_la_primera_carga(self):
        # Sin area todavia elegida la lista no nace vacia: obligar a enviar el
        # formulario una vez solo para descubrir que hay a quien elegir es de
        # lo que devuelve a la gente al telefono.
        ofrecidas = set(
            PedirAyudaForm(usuario=self.auxiliar).fields["asignado_a"].queryset
        )
        self.assertIn(self.tecnico_biomedico, ofrecidas)
        self.assertIn(self.tecnico_soporte, ofrecidas)
        # Quien no es de ninguna de las tres areas no se ofrece nunca.
        self.assertNotIn(self.auxiliar, ofrecidas)

    # ---- El turno -------------------------------------------------------

    def _pedir(self, criticidad, area=None, solicitante=None):
        """Un ticket pedido sin equipo, con la criticidad que le toque.

        Sin equipo la criticidad nace nula, que es justo como la fija despues
        quien acepta; aqui se pone a mano para armar la cola.
        """
        ticket = crear_ticket(
            solicitante or self.auxiliar,
            equipo_descrito="Equipo de prueba",
            area_destino=area or self.u_biomedico,
            asignado_a=self.tecnico_biomedico,
            problema="Falla.",
        )
        TicketMantenimiento.objects.filter(pk=ticket.pk).update(criticidad=criticidad)
        ticket.refresh_from_db()
        return ticket

    def test_el_turno_cuenta_los_pendientes_del_area_que_van_delante(self):
        self._pedir(CriticidadDispositivo.ALTA)
        self._pedir(CriticidadDispositivo.MEDIA)
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        self._pedir(CriticidadDispositivo.MEDIA)  # llego despues: va detras
        self._pedir(CriticidadDispositivo.BAJA)  # menos critico: va detras

        self.assertEqual(turno_de(mio)["delante"], 2)

    def test_el_primero_de_la_cola_no_tiene_a_nadie_delante(self):
        primero = self._pedir(CriticidadDispositivo.ALTA)
        self._pedir(CriticidadDispositivo.BAJA)
        self.assertEqual(turno_de(primero)["delante"], 0)

    def test_un_ticket_mas_critico_me_hace_retroceder(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        antes = turno_de(mio)["delante"]

        self._pedir(CriticidadDispositivo.ALTA, solicitante=self.otro_usuario)

        self.assertGreater(turno_de(mio)["delante"], antes)

    def test_un_ticket_menos_critico_no_me_hace_retroceder(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        antes = turno_de(mio)["delante"]

        self._pedir(CriticidadDispositivo.BAJA, solicitante=self.otro_usuario)

        self.assertEqual(turno_de(mio)["delante"], antes)

    def test_los_tickets_de_otra_area_no_cuentan_en_mi_turno(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        self._pedir(CriticidadDispositivo.ALTA, area=self.u_soporte)

        self.assertEqual(turno_de(mio)["delante"], 0)

    def test_el_turno_no_cuenta_los_resueltos_ni_los_retirados(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        resuelto = self._pedir(CriticidadDispositivo.ALTA)
        retirado = self._pedir(CriticidadDispositivo.ALTA)
        rechazado = self._pedir(CriticidadDispositivo.ALTA)
        TicketMantenimiento.objects.filter(pk=resuelto.pk).update(
            estado=EstadoTicket.RESUELTO
        )
        TicketMantenimiento.objects.filter(pk=retirado.pk).update(
            estado=EstadoTicket.RETIRADO
        )
        TicketMantenimiento.objects.filter(pk=rechazado.pk).update(
            estado=EstadoTicket.RECHAZADO
        )

        self.assertEqual(turno_de(mio)["delante"], 0)

    def _aceptar(self, ticket, hace_minutos):
        """Marca el ticket como aceptado hace tantos minutos (lo que hara Task 7)."""
        TicketMantenimiento.objects.filter(pk=ticket.pk).update(
            estado=EstadoTicket.ACEPTADO,
            fecha_aceptado=timezone.now() - datetime.timedelta(minutes=hace_minutos),
        )

    def test_un_ticket_aceptado_no_va_delante_porque_ya_lo_tomaron(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        aceptado = self._pedir(CriticidadDispositivo.ALTA)
        self._aceptar(aceptado, 5)

        turno = turno_de(mio)
        self.assertEqual(turno["delante"], 0)
        self.assertEqual(turno["atendiendo"], aceptado)

    def test_sin_aceptados_no_hay_ultimo_turno_tomado(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        self.assertIsNone(turno_de(mio)["atendiendo"])

    def test_un_aceptado_sin_fecha_no_se_afirma_como_ultimo_turno(self):
        # Mientras nadie llene la fecha, callar es mas honesto que nombrar
        # un numero que quiza no sea el ultimo.
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        sin_fecha = self._pedir(CriticidadDispositivo.BAJA)
        TicketMantenimiento.objects.filter(pk=sin_fecha.pk).update(
            estado=EstadoTicket.ACEPTADO
        )
        self.assertIsNone(turno_de(mio)["atendiendo"])

    def test_el_ultimo_turno_tomado_es_el_mas_reciente_no_el_de_numero_mas_alto(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        bajo = self._pedir(CriticidadDispositivo.BAJA)
        alto = self._pedir(CriticidadDispositivo.ALTA)
        self.assertGreater(alto.correlativo, bajo.correlativo)
        self._aceptar(alto, 30)  # se acepto primero
        self._aceptar(bajo, 5)  # y despues este, de numero menor

        self.assertEqual(turno_de(mio)["atendiendo"], bajo)

    def test_el_ultimo_turno_tomado_es_solo_de_mi_area(self):
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        de_otra_area = self._pedir(CriticidadDispositivo.BAJA, area=self.u_soporte)
        self._aceptar(de_otra_area, 1)
        self.assertIsNone(turno_de(mio)["atendiendo"])

    def test_un_ticket_del_anio_anterior_va_delante_aunque_su_correlativo_sea_mayor(self):
        # Rama `anio__lt`: el correlativo reinicia cada enero, asi que el
        # numero 00009 de diciembre pasado va antes que el 00001 de este anio.
        viejo = self._pedir(CriticidadDispositivo.MEDIA)
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        TicketMantenimiento.objects.filter(pk=viejo.pk).update(
            anio=mio.anio - 1, correlativo=mio.correlativo + 8
        )
        mio.refresh_from_db()

        self.assertEqual(turno_de(mio)["delante"], 1)
        viejo.refresh_from_db()
        self.assertEqual(turno_de(viejo)["delante"], 0)

    def test_los_sin_criticidad_van_delante_de_los_clasificados(self):
        # Quedan en su propio bloque arriba, como en la cola de quien atiende:
        # necesitan triage antes de poder ordenarse, y esconderlos al fondo
        # los dejaria sin atender.
        sin_clasificar = self._pedir(None)
        mio = self._pedir(CriticidadDispositivo.ALTA)

        self.assertEqual(turno_de(mio)["delante"], 1)
        self.assertEqual(turno_de(sin_clasificar)["delante"], 0)

    def test_entre_los_sin_criticidad_se_va_por_numero(self):
        primero = self._pedir(None)
        segundo = self._pedir(None)
        self._pedir(CriticidadDispositivo.ALTA)  # clasificado: va detras

        self.assertEqual(turno_de(primero)["delante"], 0)
        self.assertEqual(turno_de(segundo)["delante"], 1)

    def test_el_costo_del_turno_no_crece_con_el_tamano_de_la_cola(self):
        # Lo que importa del "un solo COUNT": que la cola de 30 cueste lo
        # mismo que la de 2 y no se recorra en Python.
        mio = self._pedir(CriticidadDispositivo.MEDIA)
        self._pedir(CriticidadDispositivo.ALTA)
        with CaptureQueriesContext(connection) as corta:
            turno_de(mio)

        for _ in range(30):
            self._pedir(CriticidadDispositivo.ALTA)
        with CaptureQueriesContext(connection) as larga:
            turno = turno_de(mio)

        self.assertEqual(turno["delante"], 31)
        self.assertEqual(len(corta), len(larga))
        conteos = [q for q in larga.captured_queries if "COUNT(" in q["sql"]]
        self.assertEqual(len(conteos), 1)

    def test_mis_tickets_dice_el_turno_y_que_puede_retroceder(self):
        self._pedir(CriticidadDispositivo.ALTA, solicitante=self.otro_usuario)
        mio = self._pedir(CriticidadDispositivo.MEDIA)

        self.client.force_login(self.auxiliar)
        respuesta = self.client.get(reverse("mis_tickets_equipos"))

        self.assertEqual(respuesta.context["turnos"][mio.pk]["delante"], 1)
        self.assertContains(respuesta, "puede retroceder")

    def test_mis_tickets_no_ensena_nada_de_los_tickets_ajenos(self):
        self._pedir(CriticidadDispositivo.ALTA, solicitante=self.otro_usuario)
        self._pedir(CriticidadDispositivo.MEDIA)

        self.client.force_login(self.auxiliar)
        respuesta = self.client.get(reverse("mis_tickets_equipos"))

        self.assertNotContains(respuesta, "BETO")
        self.assertNotContains(respuesta, "zz_zona_otro")

    # ---- La cola de encargos y aceptar ---------------------------------

    def _otra_ubicacion(self):
        """Otra sala del hospital, para probar que la salida no es la misma."""
        unidad = Unidad.objects.get_or_create(
            nombre_unidad="SALA LEJANA ZONA DE PRUEBA",
            defaults={
                "nombre_corto_unidad": "SLZ",
                "creado_por": self.registrador,
                "modificado_por": self.registrador,
            },
        )[0]
        return ExpedienteUbicacion.objects.create(
            unidad_no_clinica=unidad,
            tipo=ExpedienteUbicacion.TIPO_NO_CLINICA,
        )

    def _equipo_gemelo(self, criticidad=CriticidadDispositivo.MEDIA, ubicacion=None):
        """Otro aparato del mismo tipo que el monitor, en la sala que se diga.

        El ayudante del modulo crea un tipo nuevo por cada usuario, y aqui
        hace falta lo contrario: dos aparatos del mismo tipo, que es lo unico
        que una hoja de trabajo puede juntar.
        """
        dispositivo = Dispositivo.objects.create(
            tipo=self.monitor_critico.tipo,
            marca=self.monitor_critico.marca,
            modelo=self.monitor_critico.modelo,
            modalidad_procedencia=ModalidadProcedencia.COMPRA,
            procedencia=self.monitor_critico.procedencia,
            area=self.monitor_critico.area,
            criticidad=criticidad,
            creado_por=self.registrador,
            modificado_por=self.registrador,
        )
        AsignacionDispositivo.objects.create(
            dispositivo=dispositivo,
            ubicacion=ubicacion or self.ubicacion,
            responsable=self.empleado_auxiliar,
            creado_por=self.registrador,
            modificado_por=self.registrador,
        )
        return dispositivo

    def _pedir_por(self, dispositivo):
        """Un encargo por un equipo registrado, como lo pide el solicitante."""
        return crear_ticket(
            self.auxiliar,
            dispositivo=dispositivo,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
        )

    def _orden_abierta_de(self, dispositivo):
        """Acepta un encargo de ese aparato: devuelve (ticket, orden)."""
        ticket = self._pedir_por(dispositivo)
        return ticket, aceptar_ticket(ticket, self.tecnico_biomedico)

    def _de_otro_tipo(self):
        """Un aparato de otro tipo, en la misma sala y a cargo de la misma persona."""
        dispositivo = _dispositivo_de_prueba(self.tecnico_soporte, categoria="MEDICO")
        self._asignar(dispositivo, self.empleado_auxiliar)
        return dispositivo

    # ---- El orden de la cola -------------------------------------------

    def test_la_cola_ordena_por_criticidad_y_luego_por_numero(self):
        baja = self._pedir(CriticidadDispositivo.BAJA)
        alta = self._pedir(CriticidadDispositivo.ALTA)
        media_primero = self._pedir(CriticidadDispositivo.MEDIA)
        media_despues = self._pedir(CriticidadDispositivo.MEDIA)

        cola = cola_de(self.tecnico_biomedico)

        self.assertEqual(
            [ticket.pk for ticket in cola["mios"]],
            [alta.pk, media_primero.pk, media_despues.pk, baja.pk],
        )

    def test_los_tickets_sin_criticidad_van_en_su_propio_bloque(self):
        sin_clasificar = self._pedir(None)
        clasificado = self._pedir(CriticidadDispositivo.ALTA)

        cola = cola_de(self.tecnico_biomedico)

        self.assertEqual(
            [ticket.pk for ticket in cola["sin_clasificar"]], [sin_clasificar.pk]
        )
        self.assertEqual([ticket.pk for ticket in cola["mios"]], [clasificado.pk])

    def test_la_cola_separa_lo_mio_de_lo_que_es_del_area(self):
        mio = self._pedir(CriticidadDispositivo.ALTA)
        del_companero = self._pedir(CriticidadDispositivo.ALTA)
        TicketMantenimiento.objects.filter(pk=del_companero.pk).update(
            asignado_a=self.tecnico_soporte
        )

        cola = cola_de(self.tecnico_biomedico)

        self.assertEqual([ticket.pk for ticket in cola["mios"]], [mio.pk])
        self.assertEqual([ticket.pk for ticket in cola["del_area"]], [del_companero.pk])

    def test_la_cola_no_muestra_los_encargos_de_otra_area(self):
        ajeno = self._pedir(CriticidadDispositivo.ALTA, area=self.u_soporte)
        TicketMantenimiento.objects.filter(pk=ajeno.pk).update(
            asignado_a=self.tecnico_soporte
        )
        mio = self._pedir(CriticidadDispositivo.ALTA)

        cola = cola_de(self.tecnico_biomedico)
        vistos = {
            ticket.pk
            for bloque in cola.values()
            for ticket in bloque
        }

        self.assertIn(mio.pk, vistos)
        self.assertNotIn(ajeno.pk, vistos)

    def test_ni_el_superusuario_ve_la_cola_de_otra_area(self):
        """La cola no tiene excepcion: lo que a un area le solicitan es suyo.

        Se comprueba con un superusuario a proposito, que es la cuenta desde
        la que se administra el sistema y la que antes veia las tres colas.
        """
        de_otra_area = self._pedir(CriticidadDispositivo.ALTA, area=self.u_soporte)
        TicketMantenimiento.objects.filter(pk=de_otra_area.pk).update(
            asignado_a=self.tecnico_soporte
        )
        administrador = User.objects.create_superuser("zz_zona_admin", password="x")

        cola = cola_de(administrador)

        self.assertNotIn(
            de_otra_area.pk, {ticket.pk for ticket in cola["del_area"]}
        )

    def test_la_cola_solo_trae_lo_que_sigue_pedido(self):
        pedido = self._pedir(CriticidadDispositivo.ALTA)
        aceptado = self._pedir(CriticidadDispositivo.ALTA)
        self._aceptar(aceptado, 5)

        self.assertEqual(
            [ticket.pk for ticket in cola_de(self.tecnico_biomedico)["mios"]],
            [pedido.pk],
        )

    # ---- Aceptar --------------------------------------------------------

    def test_aceptar_sin_criticidad_un_ticket_sin_equipo_es_un_error(self):
        ticket = self._pedir(None)

        with self.assertRaisesMessage(ValueError, "hay que ponerle la criticidad"):
            aceptar_ticket(ticket, self.tecnico_biomedico, criticidad=None)

    def test_aceptar_un_ticket_sin_equipo_registrado_no_abre_orden(self):
        # Hay que registrar el equipo primero: una hoja de trabajo nombra un
        # aparato del inventario, no un texto escrito a mano.
        ticket = self._pedir(None)
        ordenes_antes = OrdenTrabajoMantenimiento.objects.count()

        with self.assertRaisesMessage(ValueError, "no está registrado"):
            aceptar_ticket(
                ticket,
                self.tecnico_biomedico,
                criticidad=CriticidadDispositivo.ALTA,
            )

        self.assertEqual(OrdenTrabajoMantenimiento.objects.count(), ordenes_antes)
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)
        self.assertIsNone(ticket.criticidad)

    def test_aceptar_abre_una_orden_con_la_fecha_en_que_se_pidio(self):
        ticket = self._pedir_por(self.monitor_critico)

        orden = aceptar_ticket(ticket, self.tecnico_biomedico)

        self.assertEqual(orden.fecha_solicitud, ticket.fecha_solicitud)
        self.assertEqual(orden.tipo_id, self.monitor_critico.tipo_id)
        self.assertEqual(orden.operario, self.tecnico_biomedico)
        self.assertEqual(orden.clase, ClaseMantenimiento.CORRECTIVO)
        self.assertEqual(orden.estado, EstadoOrdenTrabajo.ABIERTA)
        self.assertIn("No enciende", orden.observaciones)

    def test_aceptar_pone_el_equipo_en_la_hoja_y_marca_el_ticket(self):
        ticket = self._pedir_por(self.monitor_critico)

        orden = aceptar_ticket(ticket, self.tecnico_biomedico)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.ACEPTADO)
        self.assertEqual(ticket.orden_id, orden.pk)
        self.assertIsNotNone(ticket.fecha_aceptado)
        self.assertTrue(
            EquipoEnOrdenTrabajo.objects.filter(
                orden=orden, dispositivo=self.monitor_critico
            ).exists()
        )

    def test_aceptar_anota_el_estado_y_la_criticidad_que_se_puso(self):
        ticket = self._pedir_por(self.monitor_critico)
        TicketMantenimiento.objects.filter(pk=ticket.pk).update(criticidad=None)
        ticket.refresh_from_db()

        aceptar_ticket(
            ticket,
            self.tecnico_biomedico,
            criticidad=CriticidadDispositivo.MEDIA,
        )

        tipos = [movimiento.tipo for movimiento in ticket.movimientos.all()]
        self.assertIn(TipoMovimientoTicket.ESTADO, tipos)
        self.assertIn(TipoMovimientoTicket.CRITICIDAD, tipos)
        ticket.refresh_from_db()
        self.assertEqual(ticket.criticidad, CriticidadDispositivo.MEDIA)

    def test_aceptar_sin_tocar_la_criticidad_no_anota_criticidad(self):
        ticket = self._pedir_por(self.monitor_critico)

        aceptar_ticket(ticket, self.tecnico_biomedico)

        # La primera linea es el nacimiento del ticket; la segunda, aceptarlo.
        self.assertEqual(
            [movimiento.tipo for movimiento in ticket.movimientos.all()],
            [TipoMovimientoTicket.ESTADO, TipoMovimientoTicket.ESTADO],
        )

    def test_aceptar_un_ticket_de_papel_copia_quien_lo_pidio_a_la_orden(self):
        # La orden exige el nombre cuando el origen es PAPEL: sin copiarlo,
        # revienta con ValidationError y el encargo no se puede aceptar.
        ticket = self._pedir_por(self.monitor_critico)
        TicketMantenimiento.objects.filter(pk=ticket.pk).update(
            origen=OrigenOrdenTrabajo.PAPEL,
            solicitante=None,
            solicitado_por="JUANA LOPEZ",
        )
        ticket.refresh_from_db()

        orden = aceptar_ticket(ticket, self.tecnico_biomedico)

        self.assertEqual(orden.origen, OrigenOrdenTrabajo.PAPEL)
        self.assertEqual(orden.solicitado_por, ticket.solicitado_por)

    # ---- Enganchar a la orden de la misma salida ------------------------

    def test_se_puede_enganchar_a_una_orden_abierta_de_la_misma_salida(self):
        _, orden_del_primero = self._orden_abierta_de(self.monitor_critico)
        segundo = self._pedir_por(self._equipo_gemelo())

        orden = aceptar_ticket(
            segundo, self.tecnico_biomedico, orden=orden_del_primero
        )

        self.assertEqual(orden.pk, orden_del_primero.pk)
        self.assertEqual(orden.tickets.count(), 2)
        self.assertEqual(orden.equipos.count(), 2)

    def test_la_orden_de_la_misma_salida_si_se_propone(self):
        # El contrapeso de las pruebas que miran una lista vacia: si
        # `ordenes_enganchables` no propusiera nunca nada, pasarian igual.
        _, orden_del_primero = self._orden_abierta_de(self.monitor_critico)
        segundo = self._pedir_por(self._equipo_gemelo())

        self.assertEqual(
            [orden.pk for orden in ordenes_enganchables(segundo)],
            [orden_del_primero.pk],
        )

    def test_no_se_engancha_a_una_orden_de_otro_tipo_de_equipo(self):
        # Review Focus 5: una hoja no mezcla tipos.
        _, orden_de_otro_tipo = self._orden_abierta_de(self._de_otro_tipo())
        ticket = self._pedir_por(self.monitor_critico)

        with self.assertRaisesMessage(ValueError, "otro tipo de equipo"):
            aceptar_ticket(
                ticket, self.tecnico_biomedico, orden=orden_de_otro_tipo
            )

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)
        self.assertNotIn(
            orden_de_otro_tipo.pk,
            [orden.pk for orden in ordenes_enganchables(ticket)],
        )

    def test_no_se_propone_enganchar_a_una_orden_pedida_mas_de_una_hora_antes(self):
        primero, orden = self._orden_abierta_de(self.monitor_critico)
        TicketMantenimiento.objects.filter(pk=primero.pk).update(
            fecha_creado=timezone.now() - datetime.timedelta(hours=2)
        )
        segundo = self._pedir_por(self._equipo_gemelo())

        self.assertNotIn(
            orden.pk, [propuesta.pk for propuesta in ordenes_enganchables(segundo)]
        )

    def test_no_se_propone_enganchar_a_una_orden_de_otra_ubicacion(self):
        _, orden = self._orden_abierta_de(self.monitor_critico)
        segundo = self._pedir_por(
            self._equipo_gemelo(ubicacion=self._otra_ubicacion())
        )

        self.assertNotIn(
            orden.pk, [propuesta.pk for propuesta in ordenes_enganchables(segundo)]
        )

    def test_aceptar_dos_veces_no_abre_una_segunda_orden(self):
        # El doble envio: el segundo POST ya habia leido el ticket cuando
        # todavia estaba PEDIDO. Sin releerlo dentro de la transaccion, los
        # dos pasan y queda una hoja abierta con el aparato dentro que ningun
        # encargo explica -y las ordenes no se borran nunca.
        ticket = self._pedir_por(self.monitor_critico)
        copia = TicketMantenimiento.objects.get(pk=ticket.pk)
        ordenes_antes = OrdenTrabajoMantenimiento.objects.count()

        aceptar_ticket(ticket, self.tecnico_biomedico)

        with self.assertRaisesMessage(ValueError, "ya no está pedido"):
            aceptar_ticket(copia, self.tecnico_biomedico)

        self.assertEqual(
            OrdenTrabajoMantenimiento.objects.count(), ordenes_antes + 1
        )
        self.assertEqual(
            EquipoEnOrdenTrabajo.objects.filter(
                dispositivo=self.monitor_critico
            ).count(),
            1,
        )

    def test_no_se_engancha_a_una_orden_que_ya_se_cerro(self):
        # La pantalla hoy solo ofrece abiertas, pero la regla vive en el
        # servicio: agregar un aparato a una hoja ya firmada y archivada no se
        # puede deshacer.
        _, cerrada = self._orden_abierta_de(self.monitor_critico)
        OrdenTrabajoMantenimiento.objects.filter(pk=cerrada.pk).update(
            estado=EstadoOrdenTrabajo.CERRADA
        )
        cerrada.refresh_from_db()
        ticket = self._pedir_por(self._equipo_gemelo())

        with self.assertRaisesMessage(ValueError, "no está abierta"):
            aceptar_ticket(ticket, self.tecnico_biomedico, orden=cerrada)

        self.assertEqual(cerrada.equipos.count(), 1)
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    def test_la_bitacora_dice_si_se_abrio_la_orden_o_se_engancho(self):
        # Es la linea que el hospital lee para reconstruir lo que paso: tiene
        # que distinguir abrir una hoja de sumarse a una ya abierta.
        primero, orden = self._orden_abierta_de(self.monitor_critico)
        segundo = self._pedir_por(self._equipo_gemelo())

        aceptar_ticket(segundo, self.tecnico_biomedico, orden=orden)

        self.assertIn("abrió", primero.movimientos.last().motivo)
        self.assertIn("enganchó", segundo.movimientos.last().motivo)

    def test_un_equipo_sin_asignacion_abierta_no_propone_ninguna_orden(self):
        # Sin asignacion abierta no se sabe de que sala salio el aparato, y
        # adivinarlo engancharia hojas de dos salidas distintas.
        self._orden_abierta_de(self.monitor_critico)
        suelto = self._equipo_gemelo()
        AsignacionDispositivo.objects.filter(dispositivo=suelto).update(
            fecha_fin=timezone.now()
        )
        segundo = self._pedir_por(suelto)

        self.assertEqual(list(ordenes_enganchables(segundo)), [])

    def test_no_se_propone_una_orden_que_ya_se_cerro(self):
        _, orden = self._orden_abierta_de(self.monitor_critico)
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            estado=EstadoOrdenTrabajo.CERRADA
        )
        segundo = self._pedir_por(self._equipo_gemelo())

        self.assertEqual(list(ordenes_enganchables(segundo)), [])

    def test_un_ticket_sin_equipo_registrado_no_propone_ninguna_orden(self):
        self._orden_abierta_de(self.monitor_critico)

        self.assertEqual(list(ordenes_enganchables(self._pedir(None))), [])

    # ---- El formulario de aceptar ---------------------------------------

    def test_el_formulario_solo_pregunta_la_criticidad_cuando_falta(self):
        con_criticidad = self._pedir_por(self.monitor_critico)
        sin_criticidad = self._pedir(None)

        self.assertNotIn(
            "criticidad",
            AceptarTicketForm(
                ticket=con_criticidad, usuario=self.tecnico_biomedico
            ).fields,
        )
        self.assertTrue(
            AceptarTicketForm(ticket=sin_criticidad, usuario=self.tecnico_biomedico)
            .fields["criticidad"]
            .required
        )

    def test_el_formulario_no_ofrece_ordenes_de_otro_tipo_de_equipo(self):
        _, orden_ajena = self._orden_abierta_de(self._de_otro_tipo())
        _, propia = self._orden_abierta_de(self.monitor_critico)
        ticket = self._pedir_por(self._equipo_gemelo())

        ofrecidas = set(
            AceptarTicketForm(ticket=ticket, usuario=self.tecnico_biomedico)
            .fields["orden"]
            .queryset
        )

        self.assertIn(propia, ofrecidas)
        self.assertNotIn(orden_ajena, ofrecidas)

    # ---- Las pantallas ---------------------------------------------------

    def test_la_cola_pide_el_permiso_de_mantenimiento(self):
        self.client.force_login(self.auxiliar)

        respuesta = self.client.get(reverse("cola_tickets_equipos"))

        self.assertRedirects(
            respuesta, reverse("acceso_denegado"), fetch_redirect_response=False
        )

    def test_quien_no_atiende_encargos_no_llega_al_404_de_uno_que_no_existe(self):
        # El candado de pertenencia deja pasar el objeto inexistente para que
        # la vista responda su 404, asi que por si solo no comprueba nada:
        # encima tiene que ir el permiso de atender encargos.
        self.client.force_login(self.auxiliar)

        respuesta = self.client.get(reverse("detalle_ticket_equipos", args=[9999999]))

        self.assertRedirects(
            respuesta, reverse("acceso_denegado"), fetch_redirect_response=False
        )

    def test_quien_no_es_el_asignado_no_acepta(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.tecnico_soporte)

        respuesta = self.client.post(
            reverse("aceptar_ticket_equipos", args=[ticket.pk])
        )

        self.assertRedirects(
            respuesta, reverse("acceso_denegado"), fetch_redirect_response=False
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    def test_el_detalle_ofrece_la_orden_de_la_misma_salida(self):
        _, orden = self._orden_abierta_de(self.monitor_critico)
        segundo = self._pedir_por(self._equipo_gemelo())
        self.client.force_login(self.tecnico_biomedico)

        respuesta = self.client.get(
            reverse("detalle_ticket_equipos", args=[segundo.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(orden.pk, {o.pk for o in respuesta.context["propuestas"]})
        self.assertContains(respuesta, orden.numero_orden)

    def test_aceptar_desde_la_pantalla_abre_la_orden(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.tecnico_biomedico)

        respuesta = self.client.post(
            reverse("aceptar_ticket_equipos", args=[ticket.pk]), {}
        )

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.ACEPTADO)
        self.assertIsNotNone(ticket.orden_id)
        self.assertRedirects(
            respuesta,
            reverse("orden_trabajo_equipos", args=[ticket.orden_id]),
            fetch_redirect_response=False,
        )

    def test_aceptar_un_ticket_sin_equipo_lleva_al_alta_con_lo_escrito(self):
        ticket = self._pedir(None)
        self.client.force_login(self.tecnico_biomedico)

        respuesta = self.client.post(
            reverse("aceptar_ticket_equipos", args=[ticket.pk]),
            {"criticidad": str(CriticidadDispositivo.ALTA.value)},
        )

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("registrar_dispositivo_equipos"), respuesta.url)
        self.assertIn("Equipo+de+prueba", respuesta.url)
        self.assertEqual(
            self.client.session["equipos_ticket_pendiente"], ticket.pk
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    def test_sin_el_permiso_de_alta_se_dice_que_falta_y_no_se_manda_al_registro(self):
        # Registrar equipos es otro permiso que atender encargos: hoy
        # coinciden, pero el tecnico de taller no tiene por que dar de alta.
        ticket = self._pedir(None)
        self.client.force_login(self.tecnico_biomedico)

        with mock.patch(
            "equipos.views_tickets.puede_editar_equipos", return_value=False
        ):
            respuesta = self.client.post(
                reverse("aceptar_ticket_equipos", args=[ticket.pk]),
                {"criticidad": str(CriticidadDispositivo.ALTA.value)},
                follow=True,
            )

        self.assertNotIn("equipos_ticket_pendiente", self.client.session)
        textos = [str(aviso) for aviso in respuesta.context["messages"]]
        self.assertTrue(any("permiso" in texto for texto in textos), textos)

    # ---- La vuelta del alta ----------------------------------------------

    def test_enlazar_el_equipo_deja_el_ticket_listo_para_aceptar(self):
        ticket = self._pedir(None)

        enlazado = enlazar_equipo_al_ticket(
            ticket.pk, self.monitor_critico, self.tecnico_biomedico
        )

        self.assertIsNotNone(enlazado)
        self.assertEqual(enlazado.dispositivo_id, self.monitor_critico.pk)
        self.assertEqual(enlazado.equipo_descrito, "")

    def test_no_se_enlaza_el_equipo_a_un_encargo_ajeno(self):
        # La vuelta del alta viaja por la sesion; aun asi se vuelve a
        # preguntar, porque quien registra puede no ser el asignado.
        ticket = self._pedir(None)

        self.assertIsNone(
            enlazar_equipo_al_ticket(
                ticket.pk, self.monitor_critico, self.tecnico_soporte
            )
        )
        ticket.refresh_from_db()
        self.assertIsNone(ticket.dispositivo_id)

    def test_el_permiso_de_alta_no_es_el_de_atender_encargos(self):
        # La advertencia del plan: hoy coinciden, y por eso se comprueban por
        # separado en vez de dar por hecho que son el mismo.
        self.assertTrue(puede_atender_tickets(self.tecnico_biomedico))
        self.assertTrue(puede_editar_equipos(self.tecnico_biomedico))
        self.assertFalse(puede_editar_equipos(self.auxiliar))

    # ---- La entrada a la cola --------------------------------------------

    def test_el_inicio_del_modulo_lleva_a_la_cola_de_encargos(self):
        # Una pantalla a la que nadie puede llegar no esta entregada: sin
        # enlace, el tecnico tendria que escribir la URL.
        self.client.force_login(self.tecnico_biomedico)

        respuesta = self.client.get(reverse("inicio_equipos"))

        self.assertContains(respuesta, reverse("cola_tickets_equipos"))

    def test_quien_no_atiende_encargos_no_ve_la_entrada_a_la_cola(self):
        from usuario.models import PerfilUnidad

        # Un directivo ve el inventario pero no hace mantenimiento: el enlace
        # lo llevaria a acceso_denegado.
        directivo = User.objects.create_user("zz_zona_dir", password="x")
        PerfilUnidad.objects.create(
            usuario=directivo, servicio_unidad=self.eq, rol="directivo"
        )
        self.client.force_login(directivo)

        respuesta = self.client.get(reverse("inicio_equipos"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, reverse("cola_tickets_equipos"))

    def test_el_menu_global_lleva_al_solicitante_a_sus_equipos(self):
        # El publico de esta funcion es justamente quien no tiene permiso de
        # inventario: el inicio del modulo esta detras de ese permiso, asi que
        # sin una entrada propia en el menu solo se llega escribiendo la URL.
        self.assertFalse(puede_visualizar_equipos(self.auxiliar))
        self.client.force_login(self.auxiliar)

        respuesta = self.client.get(reverse("home"))

        self.assertContains(respuesta, reverse("mis_equipos_equipos"))

    # ---- Reasignar -------------------------------------------------------

    def test_reasignar_a_otra_area_mueve_el_area_destino(self):
        # El destino sale de lo que el equipo ES, no de lo que se averio: la
        # fuente de poder quemada de una computadora llega a soporte, y
        # soporte tiene que poder pasarsela a mantenimiento.
        ticket = self._pedir_por(self.monitor_critico)

        reasignar_ticket(ticket, self.tecnico_mantenimiento, self.tecnico_biomedico)

        ticket.refresh_from_db()
        self.assertEqual(ticket.asignado_a_id, self.tecnico_mantenimiento.pk)
        self.assertEqual(ticket.area_destino.nombre_unidad, "MANTENIMIENTO")

    def test_reasignar_queda_en_la_bitacora_de_quien_a_quien(self):
        ticket = self._pedir_por(self.monitor_critico)

        reasignar_ticket(
            ticket,
            self.otro_biomedico,
            self.tecnico_biomedico,
            motivo="No está en el turno.",
        )

        movimiento = ticket.movimientos.filter(
            tipo=TipoMovimientoTicket.ASIGNACION
        ).last()
        self.assertIsNotNone(movimiento)
        self.assertIn("zz_zona_bio", movimiento.valor_anterior)
        self.assertIn("zz_zona_bio2", movimiento.valor_nuevo)
        self.assertEqual(movimiento.motivo, "No está en el turno.")
        self.assertEqual(movimiento.hecho_por_id, self.tecnico_biomedico.pk)

    def test_reasignar_a_alguien_de_la_misma_area_no_mueve_el_area_destino(self):
        ticket = self._pedir_por(self.monitor_critico)

        reasignar_ticket(ticket, self.otro_biomedico, self.tecnico_biomedico)

        ticket.refresh_from_db()
        self.assertEqual(ticket.area_destino.nombre_unidad, "BIOMEDICO")

    def test_no_se_reasigna_un_ticket_ya_aceptado(self):
        ticket, _ = self._orden_abierta_de(self.monitor_critico)

        with self.assertRaisesMessage(ValueError, "ya no está pedido"):
            reasignar_ticket(ticket, self.otro_biomedico, self.tecnico_biomedico)

        ticket.refresh_from_db()
        self.assertEqual(ticket.asignado_a_id, self.tecnico_biomedico.pk)

    def test_no_se_reasigna_a_quien_no_es_de_ninguna_area_de_mantenimiento(self):
        # Pasarselo al auxiliar que lo pidio seria perder el encargo: nadie
        # de mantenimiento volveria a verlo en su cola.
        ticket = self._pedir_por(self.monitor_critico)

        with self.assertRaisesMessage(ValueError, "no pertenece a ningún área"):
            reasignar_ticket(ticket, self.auxiliar, self.tecnico_biomedico)

        ticket.refresh_from_db()
        self.assertEqual(ticket.asignado_a_id, self.tecnico_biomedico.pk)

    def test_un_ticket_asignado_a_quien_ya_no_esta_en_el_area_sigue_siendo_reasignable(
        self,
    ):
        # Review Focus 3: le quitaron el perfil del area a la persona elegida
        # entre que se eligio y se acepto. El encargo no puede quedarse en
        # manos de quien ya no esta, asi que el companero del area tiene que
        # poder verlo, abrirlo y moverlo.
        from usuario.models import PerfilUnidad

        ticket = self._pedir_por(self.monitor_critico)
        PerfilUnidad.objects.filter(usuario=self.tecnico_biomedico).delete()

        self.assertTrue(puede_reasignar_ticket(self.otro_biomedico, ticket))
        self.assertIn(
            ticket.pk,
            {suyo.pk for suyo in cola_de(self.otro_biomedico)["del_area"]},
        )

        self.client.force_login(self.otro_biomedico)
        respuesta = self.client.get(
            reverse("detalle_ticket_equipos", args=[ticket.pk])
        )
        self.assertEqual(respuesta.status_code, 200)

        self.client.post(
            reverse("reasignar_ticket_equipos", args=[ticket.pk]),
            {"asignado_a": str(self.otro_biomedico.pk)},
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.asignado_a_id, self.otro_biomedico.pk)

    def test_el_companero_del_area_abre_el_detalle_pero_no_acepta(self):
        # Los dos candados son distintos a proposito: ver para reasignar es
        # del area, aceptar sigue siendo del asignado.
        ticket = self._pedir_por(self.monitor_critico)

        self.assertTrue(puede_ver_el_ticket(self.otro_biomedico, ticket))
        self.assertFalse(puede_actuar_sobre_ticket(self.otro_biomedico, ticket))

        self.client.force_login(self.otro_biomedico)
        respuesta = self.client.post(
            reverse("aceptar_ticket_equipos", args=[ticket.pk])
        )

        self.assertRedirects(
            respuesta, reverse("acceso_denegado"), fetch_redirect_response=False
        )

    def test_quien_es_de_otra_area_no_abre_el_detalle(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.assertFalse(puede_ver_el_ticket(self.tecnico_soporte, ticket))

        self.client.force_login(self.tecnico_soporte)
        respuesta = self.client.get(
            reverse("detalle_ticket_equipos", args=[ticket.pk])
        )

        self.assertRedirects(
            respuesta, reverse("acceso_denegado"), fetch_redirect_response=False
        )

    def test_el_detalle_ofrece_reasignar_a_quien_puede(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.otro_biomedico)

        respuesta = self.client.get(
            reverse("detalle_ticket_equipos", args=[ticket.pk])
        )

        self.assertTrue(respuesta.context["puede_reasignar"])
        self.assertContains(
            respuesta, reverse("reasignar_ticket_equipos", args=[ticket.pk])
        )

    def test_el_formulario_de_reasignar_no_ofrece_al_mismo_asignado(self):
        # Reasignar a quien ya lo tiene no mueve nada y ensucia la bitacora.
        ticket = self._pedir_por(self.monitor_critico)

        formulario = ReasignarTicketForm(
            ticket=ticket, usuario=self.tecnico_biomedico
        )
        ofrecidos = set(formulario.fields["asignado_a"].queryset)

        self.assertNotIn(self.tecnico_biomedico, ofrecidos)
        self.assertIn(self.otro_biomedico, ofrecidos)
        # De otra area si, porque la reasignacion cruza areas.
        self.assertIn(self.tecnico_mantenimiento, ofrecidos)
        self.assertNotIn(self.auxiliar, ofrecidos)

    def test_quien_no_atiende_encargos_no_llega_al_404_al_reasignar(self):
        # El candado de pertenencia deja pasar el objeto inexistente: encima
        # tiene que ir el permiso de atender encargos.
        self.client.force_login(self.auxiliar)

        for ruta in ("reasignar_ticket_equipos", "rechazar_ticket_equipos"):
            respuesta = self.client.post(reverse(ruta, args=[9999999]))
            self.assertRedirects(
                respuesta,
                reverse("acceso_denegado"),
                fetch_redirect_response=False,
                msg_prefix=ruta,
            )

    # ---- Rechazar --------------------------------------------------------

    def test_rechazar_exige_motivo(self):
        ticket = self._pedir_por(self.monitor_critico)

        with self.assertRaisesMessage(ValueError, "por qué se rechaza"):
            rechazar_ticket(ticket, self.tecnico_biomedico, "   ")

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    def test_rechazar_guarda_el_motivo_y_lo_anota(self):
        ticket = self._pedir_por(self.monitor_critico)

        rechazar_ticket(
            ticket, self.tecnico_biomedico, "El equipo es de otro hospital."
        )

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.RECHAZADO)
        self.assertEqual(ticket.motivo_rechazo, "El equipo es de otro hospital.")
        movimiento = ticket.movimientos.filter(tipo=TipoMovimientoTicket.ESTADO).last()
        self.assertEqual(movimiento.valor_nuevo, "Rechazado")
        self.assertEqual(movimiento.motivo, "El equipo es de otro hospital.")

    def test_un_ticket_rechazado_sale_de_la_cola(self):
        ticket = self._pedir_por(self.monitor_critico)

        rechazar_ticket(ticket, self.tecnico_biomedico, "No corresponde.")

        self.assertNotIn(
            ticket.pk, {suyo.pk for suyo in cola_de(self.tecnico_biomedico)["mios"]}
        )

    def test_no_se_rechaza_un_ticket_ya_aceptado(self):
        # Aceptado ya hay una hoja abierta: el camino es anular la orden, no
        # rechazar el encargo por detras.
        ticket, _ = self._orden_abierta_de(self.monitor_critico)

        with self.assertRaisesMessage(ValueError, "ya no está pedido"):
            rechazar_ticket(ticket, self.tecnico_biomedico, "Me equivoqué.")

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.ACEPTADO)

    def test_rechazar_desde_la_pantalla_sin_motivo_no_rechaza(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.tecnico_biomedico)

        self.client.post(
            reverse("rechazar_ticket_equipos", args=[ticket.pk]), {"motivo": ""}
        )

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    def test_rechazar_desde_la_pantalla_con_motivo_lo_rechaza(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.tecnico_biomedico)

        self.client.post(
            reverse("rechazar_ticket_equipos", args=[ticket.pk]),
            {"motivo": "Ese equipo no es del hospital."},
        )

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.RECHAZADO)

    def test_el_companero_del_area_no_rechaza_lo_que_no_le_encargaron(self):
        # Rechazar es del asignado: el area puede moverlo, no descartarlo.
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.otro_biomedico)

        respuesta = self.client.post(
            reverse("rechazar_ticket_equipos", args=[ticket.pk]),
            {"motivo": "No me parece."},
        )

        self.assertRedirects(
            respuesta, reverse("acceso_denegado"), fetch_redirect_response=False
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    # ---- Retirar ---------------------------------------------------------

    def test_el_solicitante_retira_su_ticket_mientras_nadie_lo_acepto(self):
        # El caso del cable suelto: quien pidio se da cuenta de que ya no
        # hace falta. Sin esto el encargo ocupa un turno para siempre.
        ticket = self._pedir_por(self.monitor_critico)

        retirar_ticket(ticket, self.auxiliar)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.RETIRADO)
        movimiento = ticket.movimientos.filter(tipo=TipoMovimientoTicket.ESTADO).last()
        self.assertEqual(movimiento.valor_nuevo, "Retirado")
        self.assertEqual(movimiento.hecho_por_id, self.auxiliar.pk)

    def test_el_solicitante_no_retira_un_ticket_ya_aceptado(self):
        ticket, _ = self._orden_abierta_de(self.monitor_critico)

        with self.assertRaisesMessage(ValueError, "ya no está pedido"):
            retirar_ticket(ticket, self.auxiliar)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.ACEPTADO)

    def test_otro_solicitante_no_retira_un_ticket_ajeno(self):
        ticket = self._pedir_por(self.monitor_critico)

        with self.assertRaisesMessage(ValueError, "solo lo retira quien lo pidió"):
            retirar_ticket(ticket, self.otro_usuario)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    def test_retirar_desde_mis_tickets_lo_retira(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.auxiliar)

        respuesta = self.client.post(
            reverse("retirar_ticket_equipos", args=[ticket.pk])
        )

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.RETIRADO)
        self.assertRedirects(
            respuesta,
            reverse("mis_tickets_equipos"),
            fetch_redirect_response=False,
        )

    def test_mis_tickets_ofrece_retirar_lo_que_todavia_espera(self):
        # Una accion a la que nadie puede llegar no esta entregada.
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.auxiliar)

        respuesta = self.client.get(reverse("mis_tickets_equipos"))

        self.assertContains(
            respuesta, reverse("retirar_ticket_equipos", args=[ticket.pk])
        )

    def test_mis_tickets_no_ofrece_retirar_lo_ya_aceptado(self):
        ticket, _ = self._orden_abierta_de(self.monitor_critico)
        self.client.force_login(self.auxiliar)

        respuesta = self.client.get(reverse("mis_tickets_equipos"))

        self.assertNotContains(
            respuesta, reverse("retirar_ticket_equipos", args=[ticket.pk])
        )

    def test_otro_solicitante_no_retira_desde_la_pantalla(self):
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.otro_usuario)

        self.client.post(reverse("retirar_ticket_equipos", args=[ticket.pk]))

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)

    # ---- La orden cerrada y la orden anulada ------------------------------

    def _con_una_actividad(self, orden):
        """Le pone a la hoja una linea de lo que se hizo, para poder cerrarla."""
        actividad = ActividadMantenimiento.objects.create(
            nombre="Revision del cable de alimentacion"
        )
        ActividadEnOrdenTrabajo.objects.create(
            orden=orden,
            actividad=actividad,
            registrado_por=self.tecnico_biomedico,
        )
        return orden

    def test_cerrar_la_orden_resuelve_sus_tickets(self):
        ticket, orden = self._orden_abierta_de(self.monitor_critico)
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            estado=EstadoOrdenTrabajo.CERRADA
        )
        orden.refresh_from_db()

        self.assertEqual(sincronizar_con_la_orden(orden), 1)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.RESUELTO)
        self.assertEqual(ticket.orden_id, orden.pk)
        movimiento = ticket.movimientos.filter(tipo=TipoMovimientoTicket.ESTADO).last()
        self.assertEqual(movimiento.valor_nuevo, "Resuelto")

    def test_cerrar_la_orden_desde_la_pantalla_resuelve_sus_tickets(self):
        # La sincronizacion tiene que estar enganchada donde la orden cambia
        # de estado de verdad, no solo disponible en el servicio.
        ticket, orden = self._orden_abierta_de(self.monitor_critico)
        self._con_una_actividad(orden)
        self.client.force_login(self.tecnico_biomedico)

        self.client.post(reverse("cerrar_orden_equipos", args=[orden.pk]))

        orden.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrdenTrabajo.CERRADA)
        self.assertEqual(ticket.estado, EstadoTicket.RESUELTO)

    # ---- La carrera entre aceptar y cerrar --------------------------------

    def _espiar_candados(self, accion):
        """Devuelve, en orden, los modelos a los que se les pidio el candado.

        En SQLite Django descarta FOR UPDATE sin avisar, asi que el SQL no
        sirve de prueba: se fija la llamada, como ya hace la prueba del
        correlativo.
        """
        real = QuerySet.select_for_update
        pedidos = []

        def espia(queryset, *args, **kwargs):
            pedidos.append(queryset.model)
            return real(queryset, *args, **kwargs)

        with mock.patch.object(QuerySet, "select_for_update", espia):
            accion()

        return pedidos

    def test_aceptar_no_se_fia_de_la_copia_de_la_orden_de_quien_llama(self):
        # La carrera: la hoja se cerro despues de que la pantalla la leyo. Sin
        # releerla bloqueada, el encargo queda ACEPTADO colgando de una hoja
        # CERRADA, y ese estado no lo arregla ninguna pantalla: no sale en la
        # cola, no se rechaza, no se reasigna y no se retira.
        _, orden = self._orden_abierta_de(self.monitor_critico)
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            estado=EstadoOrdenTrabajo.CERRADA
        )
        # A proposito no se hace refresh_from_db: la copia que trae quien
        # llama sigue diciendo ABIERTA, que es justo lo que pasa en la
        # carrera.
        ticket = self._pedir_por(self._equipo_gemelo())

        with self.assertRaisesMessage(ValueError, "no está abierta"):
            aceptar_ticket(ticket, self.tecnico_biomedico, orden=orden)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)
        self.assertIsNone(ticket.orden_id)

    def test_aceptar_toma_primero_el_encargo_y_despues_la_orden(self):
        _, orden = self._orden_abierta_de(self.monitor_critico)
        segundo = self._pedir_por(self._equipo_gemelo())

        pedidos = self._espiar_candados(
            lambda: aceptar_ticket(segundo, self.tecnico_biomedico, orden=orden)
        )

        self.assertIn(OrdenTrabajoMantenimiento, pedidos)
        self.assertLess(
            pedidos.index(TicketMantenimiento),
            pedidos.index(OrdenTrabajoMantenimiento),
        )

    def test_cerrar_la_orden_toma_los_candados_en_el_mismo_orden(self):
        # El orden importa tanto como el candado: si una funcion toma la hoja
        # antes que el encargo y la otra al reves, se cambia un encargo
        # perdido por un interbloqueo.
        _, orden = self._orden_abierta_de(self.monitor_critico)
        self._con_una_actividad(orden)
        self.client.force_login(self.tecnico_biomedico)

        pedidos = self._espiar_candados(
            lambda: self.client.post(
                reverse("cerrar_orden_equipos", args=[orden.pk])
            )
        )

        self.assertIn(OrdenTrabajoMantenimiento, pedidos)
        self.assertLess(
            pedidos.index(TicketMantenimiento),
            pedidos.index(OrdenTrabajoMantenimiento),
        )

    def test_anular_la_orden_devuelve_sus_tickets_a_la_cola(self):
        # Nunca se resolvieron: dejarlos aceptados los esconde de todos.
        ticket, orden = self._orden_abierta_de(self.monitor_critico)
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            estado=EstadoOrdenTrabajo.ANULADA
        )
        orden.refresh_from_db()

        self.assertEqual(sincronizar_con_la_orden(orden), 1)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)
        # Vuelven a la cola de verdad: sin la hoja anulada colgando y sin la
        # fecha que los haria figurar como el ultimo turno tomado.
        self.assertIsNone(ticket.orden_id)
        self.assertIsNone(ticket.fecha_aceptado)
        self.assertIn(
            ticket.pk, {suyo.pk for suyo in cola_de(self.tecnico_biomedico)["mios"]}
        )

    def test_una_orden_abierta_no_mueve_ninguno_de_sus_tickets(self):
        ticket, orden = self._orden_abierta_de(self.monitor_critico)

        self.assertEqual(sincronizar_con_la_orden(orden), 0)

        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.ACEPTADO)

    def test_sincronizar_no_toca_un_ticket_que_ya_se_resolvio(self):
        # Se llama al cerrar y la pantalla puede repetir el POST: la segunda
        # vez no tiene que escribir otra linea en la bitacora.
        ticket, orden = self._orden_abierta_de(self.monitor_critico)
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            estado=EstadoOrdenTrabajo.CERRADA
        )
        orden.refresh_from_db()
        sincronizar_con_la_orden(orden)
        lineas = ticket.movimientos.count()

        self.assertEqual(sincronizar_con_la_orden(orden), 0)
        self.assertEqual(ticket.movimientos.count(), lineas)

    # ---- El ticket en papel -----------------------------------------------

    def test_un_ticket_de_papel_exige_el_nombre_de_quien_pidio(self):
        # La orden ya lo exige: si el ticket no, aceptarlo revienta desde el
        # fondo de `orden.save()` con un error que no dice que falta.
        ticket = TicketMantenimiento(
            dispositivo=self.monitor_critico,
            area_destino=self.u_biomedico,
            asignado_a=self.tecnico_biomedico,
            problema="No enciende.",
            origen=OrigenOrdenTrabajo.PAPEL,
            creado_por=self.tecnico_biomedico,
            anio=2026,
            correlativo=99001,
        )

        with self.assertRaises(ValidationError) as fallo:
            ticket.full_clean()

        self.assertIn("solicitado_por", fallo.exception.message_dict)

    def _pedido_a_soporte(self):
        """Un encargo a nombre de soporte, que numera aparte de las otras dos.

        BIOMEDICO y MANTENIMIENTO son hermanas: reasignar entre ellas deja a
        quien reasigna dentro del grupo. SOPORTE TECNOLOGICO no, y es el caso
        del diseno -la fuente quemada de una computadora llega a soporte y la
        arregla mantenimiento-, asi que es el unico que prueba de verdad que
        pasa con quien acaba de reasignar.
        """
        return crear_ticket(
            self.auxiliar,
            equipo_descrito="Computadora de admisiones",
            area_destino=self.u_soporte,
            asignado_a=self.tecnico_soporte,
            problema="No enciende.",
        )

    def test_reasignar_a_otro_grupo_de_areas_devuelve_a_la_cola_con_el_aviso(self):
        # El area destino se va con la persona: quien acaba de reasignar deja
        # de ser el asignado y deja de pertenecer al nuevo destino, asi que
        # volver al detalle lo mandaria a "acceso denegado" y perderia el
        # aviso de que salio bien.
        ticket = self._pedido_a_soporte()
        self.client.force_login(self.tecnico_soporte)

        respuesta = self.client.post(
            reverse("reasignar_ticket_equipos", args=[ticket.pk]),
            {"asignado_a": str(self.tecnico_mantenimiento.pk)},
            follow=True,
        )

        ticket.refresh_from_db()
        self.assertEqual(ticket.area_destino.nombre_unidad, "MANTENIMIENTO")
        self.assertEqual(
            respuesta.redirect_chain[0][0], reverse("cola_tickets_equipos")
        )
        self.assertEqual(respuesta.status_code, 200)
        avisos = [str(aviso) for aviso in respuesta.context["messages"]]
        self.assertTrue(
            any(ticket.numero_ticket in aviso for aviso in avisos), avisos
        )

    def test_reasignar_dentro_del_area_se_queda_en_el_detalle(self):
        # El contrario del anterior: dentro del area quien reasigno sigue
        # pudiendo ver el encargo, y no hay por que sacarlo de la pantalla.
        ticket = self._pedir_por(self.monitor_critico)
        self.client.force_login(self.tecnico_biomedico)

        respuesta = self.client.post(
            reverse("reasignar_ticket_equipos", args=[ticket.pk]),
            {"asignado_a": str(self.otro_biomedico.pk)},
        )

        self.assertRedirects(
            respuesta,
            reverse("detalle_ticket_equipos", args=[ticket.pk]),
            fetch_redirect_response=False,
        )

    def test_el_cierre_y_la_sincronizacion_van_juntos_o_no_van(self):
        # Si la sincronizacion falla, la hoja no puede quedarse cerrada con
        # sus encargos aceptados: es el desacuerdo que existe para evitar.
        ticket, orden = self._orden_abierta_de(self.monitor_critico)
        self._con_una_actividad(orden)
        self.client.force_login(self.tecnico_biomedico)

        with mock.patch(
            "equipos.views_mantenimiento.sincronizar_con_la_orden",
            side_effect=RuntimeError("se cayó la base"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("cerrar_orden_equipos", args=[orden.pk]))

        orden.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrdenTrabajo.ABIERTA)
        self.assertEqual(ticket.estado, EstadoTicket.ACEPTADO)


class TicketDePapelTests(TestCase):
    """La solicitud que llega en papel o por telefono entra en la misma cola.

    Quien la recibe la digita y es quien elige a la persona que la hara: el
    solicitante no esta para elegir y ni siquiera tiene usuario. Lo que se
    cuida aqui es que el papel no abra una serie de numeros aparte.
    """

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.registrador = User.objects.create_user("zz_papel_reg", password="x")

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.registrador,
                    "modificado_por": cls.registrador,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_biomedico = unidad("BIOMEDICO", "BIO")
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")

        for categoria, area in AREA_POR_CATEGORIA.items():
            CategoriaEquipo.objects.filter(nombre=categoria).update(
                area_responsable=unidad(area, area[:3])
            )

        def tecnico(nombre, area):
            usuario = User.objects.create_user(nombre, password="x")
            for servicio in (cls.eq, area):
                PerfilUnidad.objects.create(
                    usuario=usuario, servicio_unidad=servicio, rol="digitador"
                )
            return usuario

        cls.recibe = tecnico("zz_papel_recibe", cls.u_biomedico)
        cls.biomedico = tecnico("zz_papel_bio", cls.u_biomedico)
        cls.soporte = tecnico("zz_papel_sop", cls.u_soporte)
        cls.auxiliar = User.objects.create_user("zz_papel_aux", password="x")

        cls.monitor = _dispositivo_de_prueba(cls.registrador, categoria="MEDICO")
        cls.monitor.criticidad = CriticidadDispositivo.ALTA
        cls.monitor.save(update_fields=["criticidad"])

        CategoriaEquipo.objects.create(nombre="SIN CLASIFICAR PAPEL")
        cls.equipo_sin_area = _dispositivo_de_prueba(
            cls.recibe, categoria="SIN CLASIFICAR PAPEL"
        )

    def _papel(self, **cambios):
        datos = {
            "recibido_por": self.recibe,
            "solicitado_por": "Dra. Lopez",
            "fecha_solicitud": timezone.localdate(),
            "asignado_a": self.biomedico,
            "dispositivo": self.monitor,
            "problema": "No enciende.",
        }
        datos.update(cambios)
        return crear_ticket_de_papel(**datos)

    def _datos_del_formulario(self, **cambios):
        datos = {
            "solicitado_por": "Dra. Lopez",
            "fecha_solicitud": timezone.localdate().isoformat(),
            "dispositivo": str(self.monitor.pk),
            "asignado_a": str(self.biomedico.pk),
            "problema": "No enciende.",
        }
        datos.update(cambios)
        return datos

    # ---- Servicio ------------------------------------------------------

    def test_el_ticket_de_papel_toma_numero_de_la_misma_serie(self):
        digital = crear_ticket(
            self.recibe,
            dispositivo=self.monitor,
            asignado_a=self.biomedico,
            problema="Pantalla rota.",
        )
        papel = self._papel()
        siguiente = crear_ticket(
            self.recibe,
            dispositivo=self.monitor,
            asignado_a=self.biomedico,
            problema="Otra falla.",
        )

        self.assertEqual(papel.anio, digital.anio)
        self.assertEqual(papel.correlativo, digital.correlativo + 1)
        self.assertEqual(siguiente.correlativo, papel.correlativo + 1)
        self.assertEqual(CorrelativoTicket.objects.filter(anio=papel.anio).count(), 1)

    def test_el_papel_fechado_en_otro_anio_se_numera_con_el_anio_de_hoy(self):
        # El numero lo da el dia en que se digita: si saliera del papel, el
        # papel de diciembre digitado en enero rompería la serie de ese anio.
        papel = self._papel(
            fecha_solicitud=timezone.localdate() - datetime.timedelta(days=400)
        )
        self.assertEqual(papel.anio, timezone.localdate().year)

    def test_el_ticket_de_papel_queda_a_nombre_de_quien_lo_pidio_sin_usuario(self):
        papel = self._papel()

        self.assertEqual(papel.origen, OrigenOrdenTrabajo.PAPEL)
        self.assertIsNone(papel.solicitante)
        self.assertEqual(papel.solicitado_por, "Dra. Lopez")
        self.assertEqual(papel.creado_por, self.recibe)
        self.assertEqual(papel.estado, EstadoTicket.PEDIDO)

    def test_quien_digita_elige_a_la_persona_que_lo_hara(self):
        papel = self._papel(
            asignado_a=self.soporte, dispositivo=None, equipo_descrito="Impresora"
        )
        self.assertEqual(papel.asignado_a, self.soporte)
        self.assertNotEqual(papel.asignado_a, self.recibe)

    def test_con_equipo_registrado_el_area_y_la_criticidad_salen_del_equipo(self):
        papel = self._papel()
        self.assertEqual(papel.area_destino, self.u_biomedico)
        self.assertEqual(papel.criticidad, CriticidadDispositivo.ALTA)

    def test_sin_equipo_registrado_la_criticidad_nace_nula_y_el_area_es_la_de_la_persona(self):
        papel = self._papel(
            dispositivo=None, equipo_descrito="Impresora", asignado_a=self.soporte
        )
        self.assertIsNone(papel.criticidad)
        self.assertEqual(papel.area_destino, self.u_soporte)

    def test_el_ticket_de_papel_deja_su_linea_en_la_bitacora(self):
        papel = self._papel()
        linea = MovimientoTicket.objects.get(ticket=papel)

        self.assertEqual(linea.tipo, TipoMovimientoTicket.ESTADO)
        self.assertEqual(linea.valor_nuevo, "Pedido")
        self.assertEqual(linea.hecho_por, self.recibe)
        self.assertIn("papel", linea.motivo.lower())
        self.assertIn("Dra. Lopez", linea.motivo)

    def test_el_ticket_de_papel_exige_el_nombre_de_quien_lo_pidio(self):
        for vacio in ("", "   "):
            with self.assertRaises(ValidationError) as contexto:
                self._papel(solicitado_por=vacio)
            self.assertIn("solicitado_por", contexto.exception.message_dict)
        self.assertFalse(TicketMantenimiento.objects.exists())

    def test_el_ticket_de_papel_guarda_la_fecha_en_que_se_pidio_no_la_de_hoy(self):
        antes = timezone.localdate() - datetime.timedelta(days=9)
        papel = self._papel(fecha_solicitud=antes)
        papel.refresh_from_db()
        self.assertEqual(papel.fecha_solicitud, antes)
        self.assertNotEqual(papel.fecha_solicitud, timezone.localdate())

    def test_la_fecha_de_solicitud_no_puede_ser_futura(self):
        manana = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaises(ValidationError) as contexto:
            self._papel(fecha_solicitud=manana)
        self.assertIn("fecha_solicitud", contexto.exception.message_dict)

    def test_un_papel_que_falla_no_quema_el_numero(self):
        # Si el numero se pidiera en una transaccion y el alta en otra, este
        # fallo dejaria el 1 gastado y el siguiente saldria como 2.
        with self.assertRaises(ValidationError):
            self._papel(solicitado_por="")
        self.assertFalse(CorrelativoTicket.objects.filter(ultimo__gt=0).exists())
        self.assertEqual(self._papel().correlativo, 1)

    def test_un_equipo_sin_area_responsable_se_dice_en_vez_de_reventar(self):
        with self.assertRaises(ValueError) as contexto:
            self._papel(dispositivo=self.equipo_sin_area)
        self.assertIn("área", str(contexto.exception))
        self.assertFalse(TicketMantenimiento.objects.exists())
        self.assertFalse(CorrelativoTicket.objects.filter(ultimo__gt=0).exists())

    def test_sin_equipo_y_con_una_persona_sin_area_se_dice_y_no_se_crea(self):
        with self.assertRaises(ValueError):
            self._papel(
                dispositivo=None, equipo_descrito="Impresora", asignado_a=self.auxiliar
            )
        self.assertFalse(TicketMantenimiento.objects.exists())

    def test_quien_no_atiende_tickets_no_los_digita(self):
        with self.assertRaises(PermissionError):
            self._papel(recibido_por=self.auxiliar)
        self.assertFalse(TicketMantenimiento.objects.exists())

    # ---- Formulario ----------------------------------------------------

    def test_el_formulario_pide_el_nombre_y_la_fecha(self):
        formulario = TicketDePapelForm(
            self._datos_del_formulario(solicitado_por=" ", fecha_solicitud=""),
            usuario=self.recibe,
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("solicitado_por", formulario.errors)
        self.assertIn("fecha_solicitud", formulario.errors)

    def test_el_formulario_rechaza_la_fecha_futura(self):
        manana = timezone.localdate() + datetime.timedelta(days=1)
        formulario = TicketDePapelForm(
            self._datos_del_formulario(fecha_solicitud=manana.isoformat()),
            usuario=self.recibe,
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("fecha_solicitud", formulario.errors)

    def test_el_formulario_acepta_un_papel_completo(self):
        formulario = TicketDePapelForm(self._datos_del_formulario(), usuario=self.recibe)
        self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_el_formulario_exige_equipo_registrado_o_descrito(self):
        formulario = TicketDePapelForm(
            self._datos_del_formulario(dispositivo=""), usuario=self.recibe
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("equipo_descrito", formulario.errors)

    def test_el_formulario_no_deja_describir_a_mano_un_equipo_registrado(self):
        formulario = TicketDePapelForm(
            self._datos_del_formulario(equipo_descrito="Monitor"), usuario=self.recibe
        )
        self.assertFalse(formulario.is_valid())

    def test_el_formulario_avisa_del_equipo_sin_area_responsable(self):
        formulario = TicketDePapelForm(
            self._datos_del_formulario(dispositivo=str(self.equipo_sin_area.pk)),
            usuario=self.recibe,
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("categoría", " ".join(formulario.non_field_errors()))

    def test_el_formulario_no_ofrece_a_quien_no_es_de_mantenimiento(self):
        formulario = TicketDePapelForm(
            self._datos_del_formulario(asignado_a=str(self.auxiliar.pk)),
            usuario=self.recibe,
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("asignado_a", formulario.errors)

    def test_con_equipo_la_persona_debe_ser_del_area_que_lo_atiende(self):
        formulario = TicketDePapelForm(
            self._datos_del_formulario(asignado_a=str(self.soporte.pk)),
            usuario=self.recibe,
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("asignado_a", formulario.errors)

    def test_sin_equipo_la_persona_puede_ser_de_cualquier_area(self):
        formulario = TicketDePapelForm(
            self._datos_del_formulario(
                dispositivo="",
                equipo_descrito="Impresora",
                asignado_a=str(self.soporte.pk),
            ),
            usuario=self.recibe,
        )
        self.assertTrue(formulario.is_valid(), formulario.errors)

    # ---- Pantalla ------------------------------------------------------

    def test_quien_atiende_ve_la_pantalla_del_papel(self):
        self.client.force_login(self.recibe)
        respuesta = self.client.get(reverse("ticket_papel_equipos"))
        self.assertEqual(respuesta.status_code, 200)

    def test_un_solicitante_cualquiera_no_levanta_tickets_de_papel(self):
        self.client.force_login(self.auxiliar)
        url = reverse("ticket_papel_equipos")

        self.assertRedirects(
            self.client.get(url),
            reverse("acceso_denegado"),
            fetch_redirect_response=False,
        )
        self.assertRedirects(
            self.client.post(url, self._datos_del_formulario()),
            reverse("acceso_denegado"),
            fetch_redirect_response=False,
        )
        self.assertFalse(TicketMantenimiento.objects.exists())

    def test_un_anonimo_no_levanta_tickets_de_papel(self):
        respuesta = self.client.post(
            reverse("ticket_papel_equipos"), self._datos_del_formulario()
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(TicketMantenimiento.objects.exists())

    def test_la_pantalla_crea_el_ticket_y_vuelve_a_la_cola(self):
        self.client.force_login(self.recibe)
        respuesta = self.client.post(
            reverse("ticket_papel_equipos"), self._datos_del_formulario()
        )
        self.assertRedirects(
            respuesta, reverse("cola_tickets_equipos"), fetch_redirect_response=False
        )
        ticket = TicketMantenimiento.objects.get()
        self.assertEqual(ticket.origen, OrigenOrdenTrabajo.PAPEL)
        self.assertEqual(ticket.creado_por, self.recibe)
        self.assertEqual(ticket.asignado_a, self.biomedico)

    def test_la_pantalla_con_datos_malos_repinta_sin_crear_nada(self):
        self.client.force_login(self.recibe)
        respuesta = self.client.post(
            reverse("ticket_papel_equipos"),
            self._datos_del_formulario(solicitado_por=""),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("solicitado_por", respuesta.context["formulario"].errors)
        self.assertFalse(TicketMantenimiento.objects.exists())

    def test_el_ticket_digital_tambien_deja_su_linea_de_nacimiento(self):
        digital = crear_ticket(
            self.recibe,
            dispositivo=self.monitor,
            asignado_a=self.biomedico,
            problema="Pantalla rota.",
        )
        linea = MovimientoTicket.objects.get(ticket=digital)

        self.assertEqual(linea.tipo, TipoMovimientoTicket.ESTADO)
        self.assertEqual(linea.valor_anterior, "")
        self.assertEqual(linea.valor_nuevo, "Pedido")
        self.assertEqual(linea.hecho_por, self.recibe)

    def test_el_ticket_digital_con_categoria_sin_area_se_dice_en_el_servicio(self):
        with self.assertRaises(ValueError):
            crear_ticket(
                self.recibe,
                dispositivo=self.equipo_sin_area,
                asignado_a=self.biomedico,
                problema="No enciende.",
            )
        self.assertFalse(TicketMantenimiento.objects.exists())
        self.assertFalse(CorrelativoTicket.objects.filter(ultimo__gt=0).exists())

    def test_la_cola_ofrece_el_enlace_a_la_solicitud_en_papel(self):
        self.client.force_login(self.recibe)
        respuesta = self.client.get(reverse("cola_tickets_equipos"))
        self.assertContains(respuesta, reverse("ticket_papel_equipos"))


class ReporteTicketsTests(TestCase):
    """El reporte cuenta por la fecha de solicitud y solo lo que se puede ver.

    Siete encargos repartidos en 2026 y uno en 2025: todo corte debe sumar los
    mismos siete, incluidos los que no tienen criticidad.
    """

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.usuario = User.objects.create_user("zz_rep_base", password="x")

        def unidad(nombre, corto):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={
                    "nombre_corto_unidad": corto,
                    "creado_por": cls.usuario,
                    "modificado_por": cls.usuario,
                },
            )[0]

        cls.eq = Unidad.objects.filter(nombre_corto_unidad="EQ").first() or unidad(
            "EQUIPOS", "EQ"
        )
        cls.u_bio = unidad("BIOMEDICO", "BIO")
        cls.u_soporte = unidad("SOPORTE TECNOLOGICO", "ST")

        def tecnico(nombre, rol, area):
            u = User.objects.create_user(nombre, password="x")
            for servicio in (cls.eq, area):
                PerfilUnidad.objects.create(
                    usuario=u, servicio_unidad=servicio, rol=rol
                )
            return u

        cls.bio = tecnico("zz_rep_bio", "digitador", cls.u_bio)
        cls.soporte = tecnico("zz_rep_sop", "digitador", cls.u_soporte)
        cls.admin = tecnico("zz_rep_admin", "admin", cls.u_bio)
        cls.auxiliar = User.objects.create_user("zz_rep_aux", password="x")
        cls.dispositivo = _dispositivo_de_prueba(cls.usuario)
        cls.orden = OrdenTrabajoMantenimiento.objects.create(
            tipo=cls.dispositivo.tipo,
            operario=cls.usuario,
            creado_por=cls.usuario,
        )

        D = datetime.date
        A, M, B = (
            CriticidadDispositivo.ALTA,
            CriticidadDispositivo.MEDIA,
            CriticidadDispositivo.BAJA,
        )
        P, AC, R = EstadoTicket.PEDIDO, EstadoTicket.ACEPTADO, EstadoTicket.RESUELTO
        # fecha, area, criticidad, estado
        filas = [
            (D(2026, 1, 5), cls.u_bio, A, R),
            (D(2026, 1, 6), cls.u_bio, None, P),
            (D(2026, 2, 10), cls.u_soporte, M, AC),
            (D(2026, 4, 15), cls.u_soporte, None, P),
            (D(2026, 5, 20), cls.u_bio, B, R),
            (D(2026, 8, 3), cls.u_soporte, A, AC),
            (D(2026, 11, 30), cls.u_bio, None, P),
        ]
        cls.tickets = [cls._crear(*f) for f in filas]
        # Fuera del anio: no entra en ningun corte de 2026.
        cls._crear(D(2025, 12, 31), cls.u_bio, A, P)

    @classmethod
    def _crear(cls, fecha, area, criticidad, estado):
        ticket = TicketMantenimiento.objects.create(
            dispositivo=cls.dispositivo,
            area_destino=area,
            asignado_a=cls.usuario,
            problema="Falla.",
            solicitante=cls.usuario,
            creado_por=cls.usuario,
            fecha_solicitud=fecha,
            criticidad=criticidad,
            estado=estado,
            orden=(
                cls.orden
                if estado in (EstadoTicket.ACEPTADO, EstadoTicket.RESUELTO)
                else None
            ),
            anio=fecha.year,
            correlativo=siguiente_correlativo(fecha.year, area.nombre_unidad),
        )
        return ticket

    CORTE_2026 = dict(
        desde=datetime.date(2026, 1, 1), hasta=datetime.date(2026, 12, 31)
    )

    def _totales(self, periodo, **cortes):
        return {
            f["periodo"]: f["total"]
            for f in contar_tickets(periodo, **{**self.CORTE_2026, **cortes})
        }

    # ---- Servicio ------------------------------------------------------

    def test_cuenta_por_dia_semana_mes_trimestre_semestre_y_anio(self):
        for periodo in PERIODOS:
            filas = contar_tickets(periodo, **self.CORTE_2026)
            self.assertEqual(sum(f["total"] for f in filas), 7, periodo)

    def test_el_dia_semana_y_mes_dan_el_numero_de_periodos_esperado(self):
        self.assertEqual(len(self._totales("dia")), 7)
        self.assertEqual(len(self._totales("semana")), 6)
        self.assertEqual(len(self._totales("mes")), 6)

    def test_la_semana_empieza_en_lunes_y_junta_el_5_y_el_6_de_enero(self):
        self.assertEqual(self._totales("semana")[datetime.date(2026, 1, 5)], 2)

    def test_el_trimestre_agrupa_tres_meses(self):
        self.assertEqual(
            self._totales("trimestre"),
            {
                datetime.date(2026, 1, 1): 3,
                datetime.date(2026, 4, 1): 2,
                datetime.date(2026, 7, 1): 1,
                datetime.date(2026, 10, 1): 1,
            },
        )

    def test_el_semestre_agrupa_seis_meses(self):
        self.assertEqual(
            self._totales("semestre"),
            {datetime.date(2026, 1, 1): 5, datetime.date(2026, 7, 1): 2},
        )

    def test_el_anio_cuenta_el_anio_y_el_siguiente_no_se_mezcla(self):
        todos = {
            f["periodo"]: f["total"] for f in contar_tickets("anio")
        }
        self.assertEqual(
            todos, {datetime.date(2025, 1, 1): 1, datetime.date(2026, 1, 1): 7}
        )

    def test_los_extremos_del_rango_entran(self):
        filas = contar_tickets(
            "dia",
            desde=datetime.date(2026, 1, 5),
            hasta=datetime.date(2026, 1, 6),
        )
        self.assertEqual(sum(f["total"] for f in filas), 2)

    def test_se_puede_cortar_por_area_criticidad_y_estado(self):
        def suma(**c):
            return sum(f["total"] for f in contar_tickets("anio", **self.CORTE_2026, **c))

        self.assertEqual(suma(area=self.u_bio), 4)
        self.assertEqual(suma(area=self.u_soporte), 3)
        self.assertEqual(suma(criticidad=CriticidadDispositivo.ALTA), 2)
        self.assertEqual(suma(criticidad=SIN_CRITICIDAD), 3)
        self.assertEqual(suma(estado=EstadoTicket.PEDIDO), 3)
        self.assertEqual(suma(estado=EstadoTicket.RESUELTO), 2)
        self.assertEqual(
            suma(area=self.u_bio, criticidad=SIN_CRITICIDAD, estado=EstadoTicket.PEDIDO),
            2,
        )

    def test_el_reporte_no_cuenta_dos_veces_un_ticket_con_varios_movimientos(self):
        ticket = self.tickets[0]
        for i in range(4):
            anotar_movimiento(
                ticket, TipoMovimientoTicket.ESTADO, str(i), str(i + 1), self.admin
            )
        self.assertEqual(
            sum(f["total"] for f in contar_tickets("anio", **self.CORTE_2026)), 7
        )
        self.assertEqual(resumen_tickets(**self.CORTE_2026)["total"], 7)

    def test_cada_reparto_suma_el_mismo_total(self):
        resumen = resumen_tickets(**self.CORTE_2026)
        self.assertEqual(resumen["total"], 7)
        for reparto in ("por_estado", "por_area", "por_criticidad"):
            self.assertEqual(
                sum(f["total"] for f in resumen[reparto]), 7, reparto
            )

    def test_los_sin_criticidad_salen_como_sin_clasificar_y_no_se_pierden(self):
        por_criticidad = {
            f["nombre"]: f["total"]
            for f in resumen_tickets(**self.CORTE_2026)["por_criticidad"]
        }
        self.assertEqual(por_criticidad["Sin clasificar"], 3)

    def test_los_repartos_suman_el_total_tambien_con_un_corte(self):
        resumen = resumen_tickets(area=self.u_soporte, **self.CORTE_2026)
        self.assertEqual(resumen["total"], 3)
        for reparto in ("por_estado", "por_area", "por_criticidad"):
            self.assertEqual(sum(f["total"] for f in resumen[reparto]), 3)

    def test_un_periodo_sin_encargos_da_cero_y_no_falla(self):
        vacio = dict(desde=datetime.date(2030, 1, 1), hasta=datetime.date(2030, 12, 31))
        for periodo in PERIODOS:
            self.assertEqual(contar_tickets(periodo, **vacio), [])
        resumen = resumen_tickets(**vacio)
        self.assertEqual(resumen["total"], 0)
        self.assertEqual(resumen["por_estado"], [])

    def test_cuenta_por_fecha_de_solicitud_y_no_por_la_de_alta(self):
        # Una solicitud en papel de diciembre digitada hoy cuenta en diciembre.
        # Las pruebas con fecha de hoy no la distinguirian: se fija a mano.
        papel = self.tickets[1]
        TicketMantenimiento.objects.filter(pk=papel.pk).update(
            fecha_creado=timezone.now()
        )
        self.assertEqual(self._totales("mes")[datetime.date(2026, 1, 1)], 2)

    def test_la_visibilidad_limita_a_las_areas_del_usuario(self):
        filas = contar_tickets(
            "anio", visibles=("BIOMEDICO",), **self.CORTE_2026
        )
        self.assertEqual(sum(f["total"] for f in filas), 4)

    def test_sin_areas_visibles_no_cuenta_nada_y_pedir_otra_area_tampoco(self):
        self.assertEqual(contar_tickets("anio", visibles=(), **self.CORTE_2026), [])
        self.assertEqual(
            contar_tickets(
                "anio", area=self.u_soporte, visibles=("BIOMEDICO",), **self.CORTE_2026
            ),
            [],
        )

    def test_un_periodo_desconocido_se_rechaza(self):
        with self.assertRaises(ValueError):
            contar_tickets("lustro")

    def test_el_conteo_no_trae_los_tickets_a_memoria(self):
        with CaptureQueriesContext(connection) as consultas:
            contar_tickets("mes", **self.CORTE_2026)
        self.assertEqual(len(consultas), 1)
        self.assertIn("COUNT", consultas[0]["sql"].upper())
        self.assertIn("GROUP BY", consultas[0]["sql"].upper())

    # ---- Vista ---------------------------------------------------------

    def _pedir(self, usuario, **params):
        self.client.force_login(usuario)
        params.setdefault("desde", "2026-01-01")
        params.setdefault("hasta", "2026-12-31")
        return self.client.get(reverse("reporte_tickets_equipos"), params)

    def test_solo_mantenimiento_y_soporte_ven_el_reporte(self):
        self.assertEqual(self._pedir(self.bio).status_code, 200)
        self.assertEqual(self._pedir(self.soporte).status_code, 200)
        self.assertNotEqual(self._pedir(self.auxiliar).status_code, 200)

        self.client.logout()
        self.assertNotEqual(
            self.client.get(reverse("reporte_tickets_equipos")).status_code, 200
        )

    def test_quien_atiende_un_area_ve_el_total_de_su_area_y_no_el_de_otra(self):
        self.assertEqual(self._pedir(self.bio).context["resumen"]["total"], 4)
        self.assertEqual(self._pedir(self.soporte).context["resumen"]["total"], 3)

    def test_pedir_el_area_ajena_por_url_no_la_abre(self):
        contexto = self._pedir(self.bio, area=str(self.u_soporte.pk)).context
        self.assertEqual(contexto["resumen"]["total"], 4)
        self.assertIsNone(contexto["area_elegida"])
        self.assertNotIn(self.u_soporte, list(contexto["areas"]))

    def test_el_reporte_solo_cuenta_lo_del_area_de_quien_lo_pide(self):
        """Tampoco el reporte tiene excepcion: cada area cuenta lo suyo."""
        respuesta = self._pedir(self.admin)
        total = respuesta.context["resumen"]["total"]

        self.assertLess(total, 7)
        areas = {
            fila["nombre"] for fila in respuesta.context["resumen"]["por_area"]
        }
        self.assertLessEqual(len(areas), 1)

    def test_la_vista_muestra_cero_en_un_periodo_vacio(self):
        # Un periodo sin encargos se dice en cero: es una respuesta, no un
        # error. Se comprueba el dato y no como esta maquetado, que cambia.
        respuesta = self._pedir(self.admin, desde="2030-01-01", hasta="2030-12-31")
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Total del periodo")
        self.assertEqual(respuesta.context["resumen"]["total"], 0)

    def test_filtros_ininteligibles_se_ignoran_en_vez_de_romper(self):
        respuesta = self._pedir(
            self.admin,
            periodo="lustro",
            desde="ayer",
            hasta="x",
            area="a",
            criticidad="99",
            estado="z",
        )
        self.assertEqual(respuesta.status_code, 200)

    def test_el_reporte_agrupa_con_el_periodo_pedido(self):
        respuesta = self._pedir(self.admin, periodo="semestre")
        self.assertEqual(respuesta.context["periodo"], "semestre")
        self.assertEqual(len(respuesta.context["filas"]), 2)

    def test_la_cola_ofrece_el_enlace_al_reporte(self):
        self.client.force_login(self.bio)
        respuesta = self.client.get(reverse("cola_tickets_equipos"))
        self.assertContains(respuesta, reverse("reporte_tickets_equipos"))


class RegistroDeLosTicketsEnElAdminTests(TestCase):
    """Que la bitacora y la numeracion se puedan consultar sin el reporte.

    Son comprobaciones estructurales: el admin es el respaldo administrativo
    del modulo, y lo que no esta registrado ahi no existe para quien tiene que
    reconstruir un trimestre.
    """

    def test_los_tres_modelos_del_encargo_estan_registrados(self):
        from django.contrib import admin as django_admin

        for modelo in (TicketMantenimiento, MovimientoTicket, CorrelativoTicket):
            self.assertIn(modelo, django_admin.site._registry)

    def test_el_encargo_no_se_borra_desde_el_admin(self):
        from django.contrib import admin as django_admin

        registro = django_admin.site._registry[TicketMantenimiento]
        self.assertFalse(registro.has_delete_permission(None))

    def test_la_bitacora_es_registro_y_no_formulario(self):
        from django.contrib import admin as django_admin

        registro = django_admin.site._registry[MovimientoTicket]
        self.assertFalse(registro.has_add_permission(None))
        self.assertFalse(registro.has_change_permission(None))
        self.assertFalse(registro.has_delete_permission(None))

    def test_el_admin_de_categorias_deja_ver_y_filtrar_el_area(self):
        # Al primer despliegue casi todas las categorias quedan sin area: sin
        # esto el hospital no puede ni ver cuales le faltan.
        from django.contrib import admin as django_admin

        registro = django_admin.site._registry[CategoriaEquipo]
        self.assertIn("area_responsable", registro.list_display)
        self.assertIn("area_responsable", registro.list_filter)

    def test_las_vistas_de_encargos_estan_todas_en_all(self):
        # reporte_tickets funcionaba por accidente: urls.py lo alcanza como
        # atributo del modulo aunque no este en la lista publica.
        from equipos import views

        self.assertIn("reporte_tickets", views.__all__)


class SembrarEquiposPruebaTests(TestCase):
    """El comando de siembra escribe en la base: sus guardas importan.

    No se prueba la siembra completa, que necesita el catalogo entero del
    hospital y seria una copia del comando escrita dos veces. Se prueba lo
    que puede hacer dano: que no corra contra una base ajena y que el
    borrado no se lleve por delante una fila que no sembro.
    """

    def _correr(self, *argumentos):
        from django.core.management import call_command

        salida = io.StringIO()
        call_command("sembrar_equipos_prueba", *argumentos, stdout=salida)
        return salida.getvalue()

    def test_se_niega_a_correr_contra_una_base_remota(self):
        from django.core.management.base import CommandError

        with mock.patch.dict(
            settings.DATABASES["default"], {"HOST": "10.0.0.7"}
        ):
            with self.assertRaises(CommandError) as fallo:
                self._correr()

        self.assertIn("10.0.0.7", str(fallo.exception))

    def test_la_guarda_se_puede_levantar_a_proposito(self):
        """Quien insiste puede, pero tiene que decirlo."""
        from django.core.management.base import CommandError

        with mock.patch.dict(
            settings.DATABASES["default"], {"HOST": "10.0.0.7"}
        ):
            # Falla, pero ya no por el host: llega hasta la falta de catalogo.
            with self.assertRaises(CommandError) as fallo:
                self._correr("--aunque-no-sea-local")

        self.assertNotIn("10.0.0.7", str(fallo.exception))

    def test_el_borrado_no_toca_lo_que_no_sembro(self):
        """La marca es lo unico que distingue un equipo falso de uno real."""
        usuario = User.objects.create_user("duenio_real")
        equipo = _dispositivo_de_prueba(usuario)
        equipo.observaciones = "Equipo del hospital"
        equipo.save()

        self._correr("--borrar")

        self.assertTrue(Dispositivo.objects.filter(pk=equipo.pk).exists())
        self.assertTrue(User.objects.filter(pk=usuario.pk).exists())

    def test_el_borrado_sobre_una_base_sin_siembra_no_falla(self):
        salida = self._correr("--borrar")

        self.assertIn("0 equipos", salida)

    def test_el_borrado_respeta_una_marca_que_acabo_en_un_equipo_real(self):
        """Una marca sembrada puede terminar usandose de verdad.

        Si alguien registra un equipo del hospital con una de las marcas que
        puso la siembra, esa marca ya no es nuestra de borrar: borrarla
        dejaria sin marca a un equipo real, o fallaria con la llave.
        """
        from equipos.management.commands.sembrar_equipos_prueba import (
            MARCA_OBSERVACION,
        )

        usuario = User.objects.create_user("duenio_real_2")
        equipo = _dispositivo_de_prueba(usuario)
        marca = MarcaDispositivo.objects.create(
            nombre="MARCA SEMBRADA", descripcion=MARCA_OBSERVACION
        )
        equipo.tipo.marcas.add(marca)
        equipo.marca = marca
        # El modelo que traia es de otra marca, y el modelo valida eso.
        equipo.modelo = None
        equipo.observaciones = "Equipo del hospital"
        equipo.save()

        self._correr("--borrar")

        self.assertTrue(MarcaDispositivo.objects.filter(pk=marca.pk).exists())


class SolicitudSinEquipoTests(TestCase):
    """Mantenimiento tambien atiende lo que no es un aparato.

    Instalaciones, cableado, una puerta, el cielo falso: trabajo real del
    area que antes no se podia registrar sin inventarse un equipo.
    """

    @classmethod
    def setUpTestData(cls):
        from usuario.models import PerfilUnidad

        cls.admin = User.objects.create_user("zz_sineq_admin", password="x")

        def unidad(nombre):
            return Unidad.objects.get_or_create(
                nombre_unidad=nombre,
                defaults={"creado_por": cls.admin, "modificado_por": cls.admin},
            )[0]

        cls.u_mantenimiento = unidad("MANTENIMIENTO")
        cls.u_biomedico = unidad("BIOMEDICO")

        cls.tecnico = User.objects.create_user("zz_sineq_tec", password="x")
        PerfilUnidad.objects.create(
            usuario=cls.tecnico,
            servicio_unidad=cls.u_mantenimiento,
            rol="digitador",
        )
        cls.solicitante = User.objects.create_user("zz_sineq_sol", password="x")

    def _pedir(self, **cambios):
        datos = dict(
            sin_equipo=True,
            area_destino=self.u_mantenimiento,
            asignado_a=self.tecnico,
            problema="Falta cableado en la bodega.",
        )
        datos.update(cambios)
        return crear_ticket(self.solicitante, **datos)

    def test_se_puede_pedir_sin_nombrar_ningun_equipo(self):
        ticket = self._pedir()

        self.assertTrue(ticket.sin_equipo)
        self.assertIsNone(ticket.dispositivo)
        self.assertEqual(ticket.equipo_descrito, "")
        self.assertEqual(ticket.ficha_o_inventario, "")

    def test_lleva_numero_del_area_como_cualquier_otro(self):
        """No es un encargo de segunda: entra en la misma serie."""
        ticket = self._pedir()

        self.assertTrue(ticket.numero_ticket.startswith("TK-M-"))

    def test_la_descripcion_sigue_siendo_obligatoria(self):
        """Sin equipo y sin descripcion, el encargo no dice nada de nada."""
        with self.assertRaises(ValidationError) as fallo:
            self._pedir(problema="")

        self.assertIn("problema", fallo.exception.error_dict)

    def test_no_se_puede_marcar_sin_equipo_y_nombrar_uno(self):
        """Una de las dos cosas: el reporte no sabria en que columna va."""
        with self.assertRaises(ValidationError) as fallo:
            self._pedir(equipo_descrito="Impresora")

        self.assertIn("sin_equipo", fallo.exception.error_dict)

    def test_cuenta_en_el_reporte_y_se_puede_separar(self):
        """Lo que pidio el usuario: que cuenten, sin confundirse con averias."""
        self._pedir()
        self._pedir(problema="Reparar la puerta de bodega.")

        resumen = resumen_tickets()

        self.assertEqual(resumen["total"], 2)
        por_objeto = {f["nombre"]: f["total"] for f in resumen["por_objeto"]}
        self.assertEqual(por_objeto["Trabajo sin equipo"], 2)

    def test_la_casilla_solo_aparece_en_mantenimiento(self):
        """En soporte y en biomedico siempre hay un aparato de por medio."""
        de_mantenimiento = PedirAyudaForm(
            usuario=self.solicitante,
            data={"area_destino": str(self.u_mantenimiento.pk)},
        )
        de_biomedico = PedirAyudaForm(
            usuario=self.solicitante,
            data={"area_destino": str(self.u_biomedico.pk)},
        )

        self.assertIn("sin_equipo", de_mantenimiento.fields)
        self.assertNotIn("sin_equipo", de_biomedico.fields)



from equipos.view_helpers import contexto_de_pagina, tamano_de_pagina

class FilasPorPaginaTests(TestCase):
    """El selector de cuantas filas se ven, y su techo."""

    def setUp(self):
        self.peticion = RequestFactory()

    def test_sin_pedir_nada_son_diez(self):
        self.assertEqual(tamano_de_pagina(self.peticion.get("/")), 10)

    def test_se_respeta_lo_que_el_usuario_elige(self):
        for tamano in (10, 25, 50, 100):
            pedido = self.peticion.get("/", {"por_pagina": str(tamano)})
            self.assertEqual(tamano_de_pagina(pedido), tamano)

    def test_un_numero_inventado_no_abre_el_inventario_entero(self):
        """El techo no es un min/max: es una lista cerrada.

        Escrito a mano en la barra de direcciones, `por_pagina=99999` pediria
        a la base todas las filas de una vez.
        """
        for inventado in ("99999", "101", "0", "-5", "diez", ""):
            pedido = self.peticion.get("/", {"por_pagina": inventado})
            self.assertEqual(tamano_de_pagina(pedido), 10)

    def test_el_selector_conserva_los_filtros(self):
        """Cambiar el tamano no puede borrar la busqueda recien escrita."""
        pedido = self.peticion.get(
            "/", {"q": "impresora", "estado": "1", "pagina": "3", "por_pagina": "25"}
        )
        contexto = contexto_de_pagina(pedido)

        self.assertEqual(contexto["por_pagina"], 25)
        self.assertIn(("q", "impresora"), contexto["parametros_de_pagina"])
        self.assertIn(("estado", "1"), contexto["parametros_de_pagina"])
        # Ni la pagina ni el propio tamano se reenvian: al cambiar el tamano
        # se vuelve a la primera pagina, que es lo que se espera.
        claves = [clave for clave, _ in contexto["parametros_de_pagina"]]
        self.assertNotIn("pagina", claves)
        self.assertNotIn("por_pagina", claves)


class CodigoDeEquipoPorAreaTests(TestCase):
    """El codigo dice de que area es el equipo, con las letras del ticket."""

    @classmethod
    def setUpTestData(cls):
        cls.root = User.objects.create_superuser("zz_cod_root", password="x")

    def _equipo(self, area, n):
        usuario = User.objects.create_user(f"zz_cod_{n}", password="x")
        equipo = _dispositivo_de_prueba(usuario)
        unidad = None
        if area:
            unidad, _ = Unidad.objects.get_or_create(
                nombre_unidad=area,
                defaults={
                    "nombre_corto_unidad": area[:3],
                    "creado_por": self.root,
                    "modificado_por": self.root,
                },
            )
        equipo.area = unidad
        equipo.save()
        return equipo

    def test_cada_area_lleva_sus_letras_y_su_propia_cuenta(self):
        self.assertEqual(self._equipo("SOPORTE TECNOLOGICO", 1).codigo, "DISP-ST-0001")
        self.assertEqual(self._equipo("MANTENIMIENTO", 2).codigo, "DISP-M-0001")
        self.assertEqual(self._equipo("SOPORTE TECNOLOGICO", 3).codigo, "DISP-ST-0002")
        self.assertEqual(self._equipo(None, 4).codigo, "DISP-SA-0001")

    def test_editar_no_cambia_el_codigo_y_cambiar_de_area_si(self):
        equipo = self._equipo("SOPORTE TECNOLOGICO", 1)
        equipo.observaciones = "Revisado"
        equipo.save()
        self.assertEqual(equipo.codigo, "DISP-ST-0001")

        equipo.area = self._equipo("MANTENIMIENTO", 2).area
        equipo.save(update_fields=["area"])
        equipo.refresh_from_db()
        self.assertEqual(equipo.codigo, "DISP-M-0002")

    def test_se_busca_por_el_codigo_nuevo_y_por_la_etiqueta_vieja(self):
        _dar_area(self.root, "SOPORTE TECNOLOGICO")
        equipo = self._equipo("SOPORTE TECNOLOGICO", 1)
        otro = self._equipo("SOPORTE TECNOLOGICO", 2)
        self.client.force_login(self.root)

        for consulta in ("disp-st-0001", f"DISP-{equipo.pk:05d}"):
            respuesta = self.client.get(
                reverse("listado_dispositivos_equipos"), {"q": consulta}
            )
            vistos = list(respuesta.context["dispositivos"])
            self.assertIn(equipo, vistos)
            self.assertNotIn(otro, vistos)


class OrdenDesdeTicketTests(TestCase):
    """Del ticket a la orden y de la orden al numero, por la pantalla."""

    @classmethod
    def setUpTestData(cls):
        cls.tecnico = User.objects.create_superuser("zz_odt_tec", password="x")
        _dar_area(cls.tecnico)
        cls.otro = User.objects.create_superuser("zz_odt_otro", password="x")
        _dar_area(cls.otro, "MANTENIMIENTO")
        cls.solicitante = User.objects.create_user(
            "zz_odt_sol", password="x", first_name="Ana", last_name="Pineda"
        )
        cls.equipo = _dispositivo_de_prueba(cls.tecnico)
        cls.area = cls.equipo.area
        cls.u_mantenimiento = Unidad.objects.get(nombre_unidad="MANTENIMIENTO")

    def setUp(self):
        self.client.force_login(self.tecnico)
        self.anio = timezone.localdate().year

    def _ticket(self, **cambios):
        datos = dict(
            dispositivo=self.equipo,
            area_destino=self.area,
            asignado_a=self.tecnico,
            criticidad=CriticidadDispositivo.ALTA,
            problema="No enciende",
            solicitante=self.solicitante,
            creado_por=self.solicitante,
            anio=self.anio,
            correlativo=siguiente_correlativo(self.anio, "BIOMEDICO"),
        )
        datos.update(cambios)
        return TicketMantenimiento.objects.create(**datos)

    def _orden(self, usuario=None, **cambios):
        usuario = usuario or self.tecnico
        datos = dict(tipo=self.equipo.tipo, operario=usuario, creado_por=usuario)
        datos.update(cambios)
        return OrdenTrabajoMantenimiento.objects.create(**datos)

    def _paso(self, orden, nombre="Se reviso la fuente", detalle=""):
        return self.client.post(
            reverse("agregar_actividad_orden_equipos", args=[orden.pk]),
            {"nombre": nombre, "detalle": detalle},
        )

    def _cerrar(self, orden):
        self.client.post(reverse("cerrar_orden_equipos", args=[orden.pk]))
        orden.refresh_from_db()
        return orden

    def _llena(self, usuario=None):
        orden = self._orden(usuario)
        EquipoEnOrdenTrabajo.objects.create(orden=orden, dispositivo=self.equipo)
        self._paso(orden)
        return orden

    # --- numeracion -------------------------------------------------------

    def test_el_primero_en_cerrar_toma_el_primer_numero(self):
        primera, segunda = self._llena(), self._llena()
        self.assertEqual(primera.numero_orden, f"OTM-B-P{primera.pk}")

        self.assertEqual(
            self._cerrar(segunda).numero_orden, f"OTM-B-{self.anio}-00001"
        )
        self.assertEqual(
            self._cerrar(primera).numero_orden, f"OTM-B-{self.anio}-00002"
        )

    def test_una_anulada_no_gasta_numero(self):
        anulada, buena = self._llena(), self._llena()
        self.client.post(
            reverse("anular_orden_equipos", args=[anulada.pk]), {"motivo": "Duplicada"}
        )
        anulada.refresh_from_db()

        self.assertEqual(anulada.estado, EstadoOrdenTrabajo.ANULADA)
        self.assertFalse(anulada.tiene_numero)
        self.assertEqual(self._cerrar(buena).correlativo, 1)

    def test_cada_area_lleva_su_serie(self):
        de_bio = self._cerrar(self._llena())
        ajena = self._orden(self.otro, estado=EstadoOrdenTrabajo.CERRADA)

        self.assertEqual(de_bio.numero_orden, f"OTM-B-{self.anio}-00001")
        self.assertEqual(ajena.numero_orden, f"OTM-M-{self.anio}-00001")

    def test_volver_a_guardar_una_cerrada_no_le_cambia_el_numero(self):
        orden = self._cerrar(self._llena())
        numero = orden.numero_orden
        orden.observaciones = "Firmada"
        orden.save()

        self.assertEqual(orden.numero_orden, numero)

    def test_se_busca_por_numero_provisional_y_por_equipo(self):
        abierta = self._llena()
        cerrada = self._cerrar(self._llena())
        casos = {
            abierta.numero_orden: [abierta],
            cerrada.numero_orden: [cerrada],
            f"OTM-{self.anio}-00001": [cerrada],
            "00001": [cerrada],
            self.equipo.codigo: [cerrada, abierta],
        }
        for consulta, esperadas in casos.items():
            respuesta = self.client.get(
                reverse("listado_ordenes_equipos"), {"q": consulta}
            )
            self.assertCountEqual(respuesta.context["ordenes"], esperadas, consulta)

    # --- tiempos ----------------------------------------------------------

    def test_guarda_inicio_y_cierre_aunque_dure_dias(self):
        orden = self._llena()
        inicio = timezone.now() - datetime.timedelta(days=2, hours=3)
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            fecha_creado=inicio
        )
        self._cerrar(orden)

        self.assertEqual(orden.inicio, inicio)
        self.assertTrue(orden.duracion_texto.startswith("2 d 3 h"))

    # --- ticket -> orden --------------------------------------------------

    def test_la_orden_nace_con_los_datos_del_ticket(self):
        ticket = self._ticket()
        orden = aceptar_ticket(ticket, self.tecnico)

        self.assertEqual(orden.area, self.area)
        self.assertEqual(orden.operario, self.tecnico)
        self.assertEqual(orden.solicitado_por, "Ana Pineda")
        self.assertEqual(orden.observaciones, "No enciende")
        self.assertEqual(orden.fecha_solicitud, ticket.fecha_solicitud)
        self.assertEqual(orden.equipos.get().dispositivo, self.equipo)

        respuesta = self.client.get(reverse("orden_trabajo_equipos", args=[orden.pk]))
        self.assertContains(respuesta, ticket.numero_ticket)
        self.assertNotContains(respuesta, "data-form-equipo")
        self.assertNotContains(respuesta, "data-quita-equipo")

    def test_a_la_de_un_ticket_no_se_le_tocan_los_equipos(self):
        orden = aceptar_ticket(self._ticket(), self.tecnico)

        for ruta, pk in (
            ("agregar_equipo_orden_equipos", orden.pk),
            ("quitar_equipo_orden_equipos", orden.equipos.get().pk),
        ):
            self.assertEqual(
                self.client.post(reverse(ruta, args=[pk])).status_code, 400
            )
        self.assertEqual(orden.equipos.count(), 1)

    def test_la_abierta_a_mano_si_deja_agregar_equipos(self):
        respuesta = self.client.get(
            reverse("orden_trabajo_equipos", args=[self._orden().pk])
        )
        self.assertContains(respuesta, "data-form-equipo")

    def test_dos_tickets_del_mismo_equipo_van_a_una_sola_orden(self):
        primera = aceptar_ticket(self._ticket(), self.tecnico)
        segunda = aceptar_ticket(self._ticket(), self.tecnico)

        self.assertEqual(primera, segunda)
        self.assertEqual(OrdenTrabajoMantenimiento.objects.count(), 1)
        self.assertEqual(primera.equipos.count(), 1)

    def test_no_se_engancha_a_la_orden_de_otra_area(self):
        ajena = self._orden(self.otro)

        with self.assertRaises(ValueError):
            aceptar_ticket(self._ticket(), self.tecnico, orden=ajena)

    def test_un_ticket_no_puede_contradecir_a_su_orden(self):
        for estado, orden in (
            (EstadoTicket.ACEPTADO, None),
            (EstadoTicket.PEDIDO, self._orden()),
        ):
            with self.assertRaises(ValidationError):
                self._ticket(estado=estado, orden=orden)

    def test_anular_devuelve_el_ticket_y_se_puede_volver_a_aceptar(self):
        ticket = self._ticket()
        orden = aceptar_ticket(ticket, self.tecnico)
        self.client.post(reverse("anular_orden_equipos", args=[orden.pk]), {})
        orden.refresh_from_db()
        self.assertTrue(orden.esta_abierta, "sin motivo no se anula")

        self.client.post(
            reverse("anular_orden_equipos", args=[orden.pk]), {"motivo": "Ya funciona"}
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, EstadoTicket.PEDIDO)
        self.assertIsNone(ticket.orden_id)
        self.assertNotEqual(aceptar_ticket(ticket, self.tecnico), orden)

    def test_un_trabajo_sin_equipo_se_acepta_y_se_cierra(self):
        ticket = self._ticket(dispositivo=None, sin_equipo=True)
        respuesta = self.client.post(
            reverse("aceptar_ticket_equipos", args=[ticket.pk]), {}
        )
        ticket.refresh_from_db()
        orden = ticket.orden
        self.assertRedirects(
            respuesta, reverse("orden_trabajo_equipos", args=[orden.pk])
        )
        self._paso(orden, "Se tendio el cableado")
        self.assertEqual(self._cerrar(orden).correlativo, 1)

        for ruta in ("imprimir_orden_equipos", "orden_pdf_equipos"):
            self.assertEqual(
                self.client.get(reverse(ruta, args=[orden.pk])).status_code, 200
            )

    # --- pasos ------------------------------------------------------------

    def test_los_pasos_se_acumulan_y_se_imprimen_en_orden(self):
        orden = aceptar_ticket(self._ticket(), self.tecnico)
        for paso in ("Prueba de encendido", "Cambio de fuente", "Prueba de encendido"):
            self.assertEqual(self._paso(orden, paso).status_code, 200)
        self._cerrar(orden)

        texto = self.client.get(
            reverse("imprimir_orden_equipos", args=[orden.pk])
        ).content.decode()
        primero = texto.index("Prueba de encendido")
        cambio = texto.index("Cambio de fuente")
        self.assertLess(primero, cambio)
        self.assertGreater(texto.index("Prueba de encendido", cambio), cambio)
        self.assertIn(orden.numero_orden, texto)

    # --- calendario -------------------------------------------------------

    def _correctivos(self, desde, hasta):
        datos = self.client.get(
            reverse("calendario_entries_equipos"),
            {"desde": desde.isoformat(), "hasta": hasta.isoformat()},
        ).json()
        return [e for e in datos["entries"] if e["data"].get("orden")]

    def test_el_correctivo_ocupa_cada_dia_que_estuvo_en_curso(self):
        orden = aceptar_ticket(self._ticket(), self.tecnico)
        hoy = timezone.localdate()
        dia = datetime.timedelta(days=1)
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            fecha_creado=timezone.now() - 2 * dia
        )

        dias = [e["data"]["dia"] for e in self._correctivos(hoy - 9 * dia, hoy + 9 * dia)]
        self.assertEqual(
            dias, [(hoy - n * dia).isoformat() for n in (2, 1, 0)]
        )

        # Cerrada ayer, hoy ya no sale.
        OrdenTrabajoMantenimiento.objects.filter(pk=orden.pk).update(
            estado=EstadoOrdenTrabajo.CERRADA, fecha_cierre=timezone.now() - dia
        )
        self.assertEqual(self._correctivos(hoy, hoy), [])
        self.assertEqual(len(self._correctivos(hoy - 9 * dia, hoy)), 2)

    def test_ni_preventivos_ni_anulados_salen_como_correctivo(self):
        hoy = timezone.localdate()
        self._orden(clase=ClaseMantenimiento.PREVENTIVO)
        self._orden(
            clase=ClaseMantenimiento.CORRECTIVO, estado=EstadoOrdenTrabajo.ANULADA
        )
        self.assertEqual(self._correctivos(hoy, hoy), [])

    def test_el_calendario_abre_en_el_dia_pedido(self):
        url = reverse("calendario_mantenimiento_equipos")
        respuesta = self.client.get(url, {"mes": "2026-03", "dia": "9"})
        self.assertContains(respuesta, 'data-dia="9"')
        self.assertContains(
            self.client.get(url, {"mes": "2026-03", "dia": "99"}), 'data-dia=""'
        )

    # --- filtros del listado ---------------------------------------------

    def test_el_listado_filtra_sin_boton_de_aplicar(self):
        respuesta = self.client.get(reverse("listado_dispositivos_equipos"))

        self.assertContains(respuesta, "data-filtros-reactivos")
        self.assertContains(respuesta, "data-resultados")
        self.assertContains(respuesta, "Limpiar filtros")
        self.assertNotContains(respuesta, "Aplicar filtros")


class ResponsableDelAreaTests(TestCase):
    """A quien se ofrece como responsable, y cuando sale ya elegido."""

    def setUp(self):
        from equipos import forms

        self.forms = forms
        self.root = User.objects.create_superuser("zz_resp_root", password="x")
        self.eq = Unidad.objects.filter(
            nombre_corto_unidad="EQ"
        ).first() or Unidad.objects.create(
            nombre_unidad="EQUIPOS",
            nombre_corto_unidad="EQ",
            creado_por=self.root,
            modificado_por=self.root,
        )
        self.ana = self._tecnico("zz_resp_ana", "BIOMEDICO")
        self.ajeno = self._tecnico("zz_resp_ajeno", "MANTENIMIENTO")
        self.equipo = _dispositivo_de_prueba(self.root)

    def _tecnico(self, nombre, area):
        from usuario.models import PerfilUnidad

        persona = User.objects.create_user(nombre, password="x")
        PerfilUnidad.objects.create(
            usuario=persona, servicio_unidad=self.eq, rol="digitador"
        )
        _dar_area(persona, area)
        return persona

    def _campo_del_plan(self, **extra):
        return self.forms.PlanMantenimientoForm(
            dispositivo=self.equipo, **extra
        )

    def test_con_una_sola_persona_en_el_area_sale_elegida(self):
        formulario = self._campo_del_plan()

        self.assertEqual(
            list(formulario.fields["responsable"].queryset), [self.ana]
        )
        self.assertInHTML(
            f'<option value="{self.ana.pk}" selected>zz_resp_ana</option>',
            str(formulario["responsable"]),
        )

    def test_con_dos_personas_se_busca_y_no_se_elige_por_nadie(self):
        self._tecnico("zz_resp_beto", "BIOMEDICO")

        formulario = self._campo_del_plan()
        campo = formulario.fields["responsable"]

        self.assertEqual(campo.queryset.count(), 2)
        self.assertEqual(campo.widget.attrs["data-buscador"], "personas")
        self.assertNotIn("selected>zz_resp", str(formulario["responsable"]))

    def test_el_responsable_de_un_plan_viejo_no_se_pierde(self):
        plan = _plan_en(
            self.equipo,
            responsable=self.ajeno,
            frecuencia_meses=6,
            fecha_inicio=timezone.localdate(),
            trabaja_fines_de_semana=True,
            creado_por=self.root,
        )

        formulario = self._campo_del_plan(instance=plan)

        self.assertIn(self.ajeno, formulario.fields["responsable"].queryset)
        self.assertIn(
            f'value="{self.ajeno.pk}" selected', str(formulario["responsable"])
        )

    def test_el_area_sin_personal_lo_dice(self):
        self.ana.is_active = False
        self.ana.save()

        self.client.force_login(self.ajeno)
        formulario = self._campo_del_plan()

        self.assertIn(
            "no tiene personal", formulario.fields["responsable"].help_text
        )

    def test_la_orden_solo_ofrece_a_los_del_area_de_quien_la_abre(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse("crear_orden_equipos"))
        campo = respuesta.context["form"].fields["operario"]

        self.assertEqual(list(campo.queryset), [self.ana])

    def test_el_alta_de_equipo_elige_a_la_unica_persona(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse("registrar_dispositivo_equipos"))

        self.assertContains(
            respuesta, f'<option value="{self.ana.pk}" selected>zz_resp_ana'
        )

    def test_la_solicitud_en_papel_sabe_quien_atiende_cada_area(self):
        CategoriaEquipo.objects.filter(pk=self.equipo.tipo.categoria_id).update(
            area_responsable=self.equipo.area
        )
        self.equipo = Dispositivo.objects.get(pk=self.equipo.pk)
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse("ticket_papel_equipos"))
        mapa = respuesta.context["formulario"].personas_por_area()

        self.assertEqual(
            mapa["areas"][str(self.equipo.tipo.categoria.area_responsable_id)],
            [self.ana.pk],
        )
        self.assertEqual(
            mapa["equipos"][str(self.equipo.pk)],
            self.equipo.tipo.categoria.area_responsable_id,
        )

    def test_solicitar_asistencia_carga_el_buscador_de_personas(self):
        """Iba en un bloque que la plantilla base no tiene, y no se cargaba."""
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse("pedir_ayuda_equipos"))

        self.assertContains(respuesta, "scripts/equipos/atencionTecnica.js")

    def test_la_orden_nueva_ofrece_los_tickets_de_su_area(self):
        """Lo que ya viene en el ticket no se vuelve a escribir a mano."""
        from equipos.services.ticket_service import crear_ticket_de_papel

        propio = crear_ticket_de_papel(
            self.ana,
            "Quien pide",
            timezone.localdate(),
            self.ana,
            equipo_descrito="Monitor",
            problema="No enciende",
        )
        de_otros = crear_ticket_de_papel(
            self.ajeno,
            "Quien pide",
            timezone.localdate(),
            self.ajeno,
            equipo_descrito="Puerta",
            problema="No cierra",
        )

        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse("crear_orden_equipos"))

        self.assertContains(
            respuesta, reverse("detalle_ticket_equipos", args=[propio.pk])
        )
        self.assertNotContains(respuesta, de_otros.numero_ticket)


class AbrirDesdeElCalendarioTests(TestCase):
    """A donde lleva el doble clic de cada cosa del calendario."""

    def setUp(self):
        self.usuario = User.objects.create_superuser("zz_abrir", password="x")
        _dar_area(self.usuario)
        self.equipo = _dispositivo_de_prueba(self.usuario)
        self.hoy = timezone.localdate()
        self.plan = _plan_en(
            self.equipo,
            responsable=self.usuario,
            frecuencia_meses=6,
            fecha_inicio=self.hoy,
            trabaja_fines_de_semana=True,
            creado_por=self.usuario,
        )
        self.visita = self.plan.visitas.order_by("fecha_programada").first()
        self.client.force_login(self.usuario)

    def _datos(self):
        entradas = self.client.get(
            reverse("calendario_entries_equipos"),
            {"desde": self.hoy.isoformat(), "hasta": self.hoy.isoformat()},
        ).json()["entries"]
        return entradas[0]["data"]

    def test_la_pendiente_lleva_a_registrarla_que_es_lo_que_abre_su_orden(self):
        datos = self._datos()

        self.assertEqual(
            datos["url_abrir"],
            reverse("realizar_visita_equipos", args=[self.visita.pk]),
        )
        self.assertEqual(datos["clase"], "Preventivo")

    def test_la_realizada_lleva_a_su_orden(self):
        self.client.post(
            reverse("realizar_visita_equipos", args=[self.visita.pk]),
            {"fecha_realizada": self.hoy.isoformat(), "observaciones": ""},
        )
        self.visita.refresh_from_db()

        datos = self._datos()

        self.assertEqual(
            datos["url_abrir"],
            reverse("orden_trabajo_equipos", args=[self.visita.orden_id]),
        )
        self.assertEqual(datos["texto_abrir"], "Abrir la orden")

    def test_la_omitida_no_tiene_orden_que_abrir(self):
        VisitaPreventiva.objects.filter(pk=self.visita.pk).update(
            estado=EstadoVisitaPreventiva.OMITIDA
        )

        self.assertIsNone(self._datos()["url_abrir"])


class ProgramarEquiposDePruebaTests(TestCase):
    """La siembra de planes: cinco equipos, sin repetirse al volver a correr."""

    def setUp(self):
        from equipos.management.commands.sembrar_equipos_prueba import (
            MARCA_OBSERVACION,
        )

        ResponsableDelAreaTests.setUp(self)
        self.beto = ResponsableDelAreaTests._tecnico(
            self, "zz_resp_beto", "BIOMEDICO"
        )
        for numero in range(7):
            copia = Dispositivo.objects.get(pk=self.equipo.pk)
            copia.pk = None
            copia.codigo = None
            copia._state.adding = True
            copia.observaciones = MARCA_OBSERVACION
            copia.save()

    def _tecnico(self, *args):
        return ResponsableDelAreaTests._tecnico(self, *args)

    def _correr(self, *extra):
        from django.core.management import call_command

        call_command(
            "sembrar_equipos_prueba",
            "--programar",
            "BIOMEDICO",
            "--responsable",
            "zz_resp_ana",
            *extra,
            stdout=io.StringIO(),
        )

    def test_programa_cinco_con_cuatro_en_el_mismo_dia(self):
        self._correr()
        self._correr()

        planes = PlanMantenimiento.objects.all()
        self.assertEqual(planes.count(), 5)
        self.assertEqual(planes.filter(responsable=self.ana).count(), 4)
        self.assertEqual(
            planes.filter(responsable=self.ana)
            .values("fecha_inicio")
            .distinct()
            .count(),
            1,
        )
        self.assertFalse(planes.filter(dispositivo=self.equipo).exists())


class EquipoDeOtraAreaTests(TestCase):
    """La ficha del equipo se cambia solo desde su area, tambien por URL."""

    @classmethod
    def setUpTestData(cls):
        AislamientoPorAreaTests.setUpTestData.__func__(cls)
        cls.ajeno = cls.visita_de_biomedico.plan.dispositivo

    RUTAS = (
        "editar_dispositivo_equipos",
        "agregar_imagen_dispositivo_equipos",
        "tramite_baja_dispositivo_equipos",
        "ficha_baja_dispositivo_equipos",
        "registrar_garantia_equipos",
        "terminar_garantia_equipos",
        "registrar_salida_garantia_equipos",
        "registrar_retorno_garantia_equipos",
    )

    def test_ninguna_ruta_que_cambia_el_equipo_admite_a_otra_area(self):
        self.client.force_login(self.usuario_soporte)
        for nombre in self.RUTAS:
            for metodo in (self.client.get, self.client.post):
                with self.subTest(ruta=nombre, metodo=metodo.__name__):
                    respuesta = metodo(reverse(nombre, args=[self.ajeno.pk]))
                    self.assertRedirects(
                        respuesta,
                        reverse("acceso_denegado"),
                        fetch_redirect_response=False,
                    )

    def test_su_propia_area_si_puede_editar_y_ver_la_baja(self):
        self.client.force_login(self.usuario_biomedico)
        for nombre in (
            "editar_dispositivo_equipos",
            "tramite_baja_dispositivo_equipos",
        ):
            with self.subTest(ruta=nombre):
                respuesta = self.client.get(reverse(nombre, args=[self.ajeno.pk]))
                self.assertEqual(respuesta.status_code, 200)

    def test_la_garantia_de_otra_area_se_consulta_sin_formularios(self):
        url = reverse("gestionar_garantia_equipos", args=[self.ajeno.pk])

        self.client.force_login(self.usuario_soporte)
        contexto = self.client.get(url).context
        self.assertIsNone(contexto["form"])
        self.assertIsNone(contexto["form_garantia"])

        self.client.force_login(self.usuario_biomedico)
        self.assertIsNotNone(self.client.get(url).context["form_garantia"])


class SolicitudRepetidaTests(TestCase):
    """Un equipo no lleva dos solicitudes en pie, venga de donde venga."""

    @classmethod
    def setUpTestData(cls):
        TicketDePapelTests.setUpTestData.__func__(cls)

    _datos_del_formulario = TicketDePapelTests._datos_del_formulario
    _papel = TicketDePapelTests._papel

    def _digitar(self):
        self.client.force_login(self.recibe)
        return self.client.post(
            reverse("ticket_papel_equipos"), self._datos_del_formulario()
        )

    def test_el_papel_repetido_se_rechaza_y_dice_cual_esta_en_curso(self):
        self.assertEqual(self._digitar().status_code, 302)
        primero = TicketMantenimiento.objects.get()

        respuesta = self._digitar()

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, primero.numero_ticket)
        self.assertEqual(TicketMantenimiento.objects.count(), 1)

    def test_con_la_anterior_cerrada_si_se_puede_volver_a_pedir(self):
        rechazar_ticket(self._papel(), self.biomedico, "No corresponde.")
        self.assertEqual(self._digitar().status_code, 302)
        self.assertEqual(TicketMantenimiento.objects.count(), 2)

    def test_dos_equipos_descritos_a_mano_no_se_estorban(self):
        self.client.force_login(self.recibe)
        for _ in range(2):
            respuesta = self.client.post(
                reverse("ticket_papel_equipos"),
                self._datos_del_formulario(
                    dispositivo="", equipo_descrito="Ventilador"
                ),
            )
            self.assertEqual(respuesta.status_code, 302)

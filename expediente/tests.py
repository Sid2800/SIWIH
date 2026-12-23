"""Pruebas de Expediente: quién puede consultar y que la búsqueda no cambie."""

from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from expediente.models import Expediente, PacienteAsignacion
from paciente.models import Estado_civil, Nacionalidad, Ocupacion, Paciente, Tipo
from servicio.models import Unidad, Zona
from ubicacion.models import Aldea, Area, Departamento, Municipio, Sector
from usuario.models import PerfilUnidad


class ExpedienteBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.root = User.objects.create_superuser("zz_exp_root", password="x")
        cls.nadie = User.objects.create_user("zz_exp_nadie", password="x")
        cls.admision = cls.usuario("zz_exp_admi", "ADMI")
        cls.referencia = cls.usuario("zz_exp_uau", "UAU")

        municipio = Municipio.objects.create(
            nombre_municipio="M",
            departamento=Departamento.objects.create(nombre_departamento="D"),
        )
        cls.comunes = {
            "sector": Sector.objects.create(
                nombre_sector="S",
                aldea=Aldea.objects.create(nombre_aldea="A", municipio=municipio),
                area=Area.objects.create(nombre_area="ZZ AREA"),
            ),
            "zona": Zona.objects.create(nombre_zona="Z"),
            "estado_civil": cls.catalogo(Estado_civil),
            "ocupacion": cls.catalogo(Ocupacion),
            "nacionalidad": cls.catalogo(Nacionalidad),
            "tipo": cls.catalogo(Tipo),
            "fecha_nacimiento": date(1990, 1, 1),
            "creado_por": cls.root,
            "modificado_por": cls.root,
        }

    @staticmethod
    def catalogo(modelo):
        return modelo.objects.first() or modelo.objects.create()

    @classmethod
    def usuario(cls, nombre, corto):
        unidad = Unidad.objects.filter(
            nombre_corto_unidad=corto
        ).first() or Unidad.objects.create(
            nombre_unidad="ZZ " + corto, nombre_corto_unidad=corto,
            creado_por=cls.root, modificado_por=cls.root,
        )
        usuario = User.objects.create_user(nombre, password="x")
        PerfilUnidad.objects.create(
            usuario=usuario, servicio_unidad=unidad, rol="digitador"
        )
        return usuario

    @classmethod
    def expediente(cls, numero, *historial):
        """Expediente con sus dueños en orden: (dni, nombre, apellido, estado)."""
        exp = Expediente.objects.create(
            numero=numero, creado_por=cls.root, modificado_por=cls.root
        )
        for dni, nombre, apellido, estado in historial:
            paciente, _ = Paciente.objects.get_or_create(
                dni=dni,
                defaults={
                    "primer_nombre": nombre, "primer_apellido": apellido, **cls.comunes
                },
            )
            PacienteAsignacion.objects.create(
                paciente=paciente, expediente=exp, estado=estado
            )
        return exp


class PermisosDeExpedienteTests(ExpedienteBase):

    def _codigo(self, usuario, nombre, *args, **params):
        self.client.force_login(usuario)
        return self.client.get(reverse(nombre, args=args), params).status_code

    def test_sin_rol_ninguna_ruta_entrega_datos(self):
        exp = self.expediente(150001)
        for nombre, args in (
            ("listar_expedientes_API", ()),
            ("listar_expedientes_propietarios_API", ()),
            ("obtener_paciente_ingreso_expediente", ()),
            ("obtener_paciente_registro_expediente", ()),
            ("expediente-libre", ()),
        ):
            with self.subTest(ruta=nombre):
                self.assertEqual(self._codigo(self.nadie, nombre, *args), 403)
        self.client.force_login(self.nadie)
        self.assertRedirects(
            self.client.get(reverse("expediente_ver", args=[exp.pk])),
            reverse("acceso_denegado"), fetch_redirect_response=False,
        )

    def test_admision_conserva_sus_pantallas(self):
        exp = self.expediente(150002)
        for nombre, args, params in (
            ("listar_expedientes_API", (), {}),
            ("listar_expedientes_propietarios_API", (), {"id_expediente": exp.pk}),
            ("obtener_paciente_ingreso_expediente", (), {"numero": 150002}),
            ("expediente-libre", (), {}),
            ("expediente_ver", (exp.pk,), {}),
        ):
            with self.subTest(ruta=nombre):
                self.assertEqual(
                    self._codigo(self.admision, nombre, *args, **params), 200
                )

    def test_referencias_puede_buscar_al_paciente_por_expediente(self):
        self.assertEqual(
            self._codigo(
                self.referencia, "obtener_paciente_registro_expediente", numero=1
            ), 200,
        )
        self.assertEqual(
            self._codigo(self.referencia, "listar_expedientes_API"), 403
        )

    def test_un_numero_invalido_no_da_error_interno(self):
        for nombre in (
            "obtener_paciente_ingreso_expediente",
            "obtener_paciente_registro_expediente",
        ):
            with self.subTest(ruta=nombre):
                self.assertEqual(self._codigo(self.root, nombre, numero="abc"), 400)
        self.assertEqual(
            self._codigo(
                self.root, "listar_expedientes_propietarios_API", id_expediente="abc"
            ), 400,
        )


class BusquedaDeExpedientesTests(ExpedienteBase):
    """La búsqueda parte del paciente, pero encuentra lo mismo que antes."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.expediente(160001, ("0401199000001", "ANA", "LOPEZ", "1"))
        # Cambió de dueño: ANA fue la anterior y ya no debe salir por ella.
        cls.expediente(
            160002,
            ("0401199000001", "ANA", "LOPEZ", "0"),
            ("0401199000002", "BETO", "PEREZ", "1"),
        )
        # Liberado: su última asignación es histórica.
        cls.expediente(160003, ("0401199000003", "ANABEL", "LOPEZ", "0"))
        cls.expediente(160004)

    def _buscar(self, columna, texto, **extra):
        self.client.force_login(self.root)
        r = self.client.get(
            reverse("listar_expedientes_API"),
            {"search[value]": texto, "search_column": columna, **extra},
        )
        self.assertEqual(r.status_code, 200)
        datos = r.json()
        self.assertEqual(datos["recordsFiltered"], len(datos["data"]))
        return sorted(f["numero"] for f in datos["data"])

    def test_por_dni_solo_el_dueno_actual(self):
        self.assertEqual(self._buscar("1", "0401-1990-00001"), [160001])
        self.assertEqual(self._buscar("1", "0401199000002"), [160002])
        self.assertEqual(self._buscar("1", "0401199000003"), [])

    def test_por_nombre_y_apellido_encuentra_en_cualquier_parte(self):
        self.assertEqual(self._buscar("2", "an"), [160001])
        self.assertEqual(self._buscar("3", "ere"), [160002])

    def test_no_asignado_sigue_encontrando_los_liberados(self):
        for columna in ("2", "3"):
            self.assertEqual(self._buscar(columna, "no asignado"), [160003])

    def test_por_numero(self):
        self.assertEqual(self._buscar("0", "0160004"), [160004])
        self.assertEqual(self._buscar("0", "abc"), [])

    def test_parametros_malos_no_dan_error(self):
        self.assertEqual(
            self._buscar(
                "0", "160004", start="-1", length="x", **{"order[0][column]": "-9"}
            ),
            [160004],
        )

from django import forms
from django.contrib.auth.models import User
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.constants import permisos as constantes_permisos
from core.constants.choices_constants import AlcanceUsuario, EstadoRegistro
from core.validators.image_validator import validar_imagen_basica
from expediente.models import ExpedienteUbicacion
from rrhh.models import Empleado
from servicio.models import Unidad
from usuario.models import PerfilUnidad

from .permisos import areas_visibles, puede_actuar_sobre_dispositivo
from .services.area_service import (
    AREAS_DE_MANTENIMIENTO,
    areas_del_usuario,
    usuarios_en_areas,
)
from .services.ticket_service import (
    MENSAJE_CATEGORIA_SIN_AREA,
    area_que_atiende,
    equipos_a_cargo_de,
    equipos_con_encargo_abierto,
    ordenes_enganchables,
)

from .models import (
    ActividadEnOrdenTrabajo,
    BajaDispositivo,
    CategoriaEquipo,
    ColorDispositivo,
    CriticidadDispositivo,
    Dispositivo,
    EstadoDispositivo,
    EstadoOrdenTrabajo,
    GarantiaDispositivo,
    MarcaDispositivo,
    ModalidadProcedencia,
    ModeloDispositivo,
    MotivoCierreGarantia,
    OrdenTrabajoMantenimiento,
    OrigenOrdenTrabajo,
    PlanMantenimiento,
    Procedencia,
    TipoDispositivo,
    TipoProcedencia,
    TecnologiaEquipo,
    UbicacionFisica,
    EquipoEnOrdenTrabajo,
    normalizar_actividad,
    normalizar_inventario_bienes_nacionales,
    normalizar_inventario_numero_ficha,
    normalizar_nombre_catalogo,
)


# Cada cuantos meses toca el preventivo. Son las mismas opciones para el
# tipo y para el equipo: si el tipo dice "semestral" y el equipo dice
# "semestral", tienen que significar lo mismo y poder compararse.
FRECUENCIA_MANTENIMIENTO_CHOICES = [
    (1, "Mensual"),
    (3, "Trimestral"),
    (6, "Semestral"),
    (12, "Anual"),
]


class CostoLempirasField(forms.DecimalField):
    """Costo escrito como se usa en Honduras: L 1,234.56

    Honduras separa los decimales con punto y los miles con coma, al reves que
    España. Como el proyecto usa LANGUAGE_CODE = "es", Django asume el formato
    español: muestra 1234,56 en pantalla pero solo acepta 1234.56 al escribir.
    El usuario ve una coma, escribe una coma y recibe "Introduzca un numero",
    de ahi la impresion de que el campo no admite decimales.

    Este campo acepta las dos convenciones y las normaliza antes de convertir.
    """

    #: Se aplica una sola regla: el ULTIMO separador que aparece es el decimal
    #: y los anteriores son de miles. La unica excepcion es un separador solo
    #: seguido de exactamente tres digitos ("1,500"), que siempre es de miles.
    #: Con dos decimales no existe un importe valido que se escriba asi.
    SEPARADORES = (".", ",")

    def to_python(self, valor):
        if isinstance(valor, str):
            valor = self._normalizar(valor)
        return super().to_python(valor)

    @classmethod
    def _normalizar(cls, texto):
        # Se quitan espacios normales y duros: Django usa el espacio duro como
        # separador de miles en español y puede llegar de un copiar y pegar.
        texto = texto.strip().replace(" ", "").replace("\xa0", "")

        if not texto:
            return texto

        # "L", "L." o "Lps" delante del importe es habitual al copiar de otro
        # documento. Se retira para no romper la conversion.
        sin_moneda = texto.lstrip("LlPpSs.").strip()
        if sin_moneda and sin_moneda[0].isdigit():
            texto = sin_moneda

        posiciones = [
            (texto.rfind(sep), sep) for sep in cls.SEPARADORES if sep in texto
        ]

        if not posiciones:
            return texto

        _, decimal = max(posiciones)
        decimales = texto.rsplit(decimal, 1)[1]

        # Un unico separador con tres digitos detras es de miles, no decimal.
        if len(posiciones) == 1 and len(decimales) == 3:
            return texto.replace(decimal, "")

        entero = texto.rsplit(decimal, 1)[0]
        for sep in cls.SEPARADORES:
            entero = entero.replace(sep, "")

        return f"{entero}.{decimales}"


TIPOS_IMAGEN_DISPOSITIVO = (
    ("GENERAL", "General"),
    ("INVENTARIO", "Inventario"),
    ("PLACA_SERIE", "Placa o serie"),
    ("ESTADO_FISICO", "Estado físico"),
    ("ACCESORIOS", "Accesorios"),
    ("OTRA", "Otra"),
)


class SelectRemoto(forms.Select):
    """Select cuyas opciones las trae Select2 del servidor, no el HTML.

    Django dibuja una <option> por cada elemento del queryset. Con un catalogo
    de cientos de procedencias eso son cientos de lineas en cada carga del
    formulario, y ademas inutiles: Select2 va a pedirlas por AJAX de todos
    modos. Aqui solo se dibuja la opcion vacia y la que este seleccionada, que
    es lo unico que el navegador necesita para mostrar el valor actual.

    El queryset del campo no se toca: sigue completo para que la validacion
    acepte cualquier procedencia activa que el usuario elija en el desplegable.
    """

    def optgroups(self, name, value, attrs=None):
        seleccionados = {str(v) for v in value if v not in (None, "")}
        grupos = []

        for grupo, opciones, indice in super().optgroups(name, value, attrs):
            visibles = [
                opcion
                for opcion in opciones
                if opcion["value"] in ("", None)
                or str(opcion["value"]) in seleccionados
            ]
            if visibles:
                grupos.append((grupo, visibles, indice))

        return grupos


# Personaliza la etiqueta visible del select de empleados.
# Select2 usa este texto cuando ya hay un responsable seleccionado.
class EmpleadoChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, empleado):
        return f"{empleado.dni} - {empleado.nombre_completo}"


class IteradorUbicaciones(forms.models.ModelChoiceIterator):
    """Separa el catalogo de ubicaciones en clinicas y no clinicas.

    Son cuarenta y tantas opciones de dos naturalezas distintas. En una lista
    corrida hay que leerlas todas para encontrar la propia; agrupadas, el
    usuario salta directo a su mitad. El tipo ya viene en la fila, asi que no
    hace falta consultar nada mas para armar los grupos.
    """

    def __iter__(self):
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)

        clinicas = []
        no_clinicas = []

        for ubicacion in self.queryset:
            destino = (
                clinicas
                if ubicacion.tipo == ExpedienteUbicacion.TIPO_CLINICA
                else no_clinicas
            )
            destino.append(self.choice(ubicacion))

        if clinicas:
            yield ("Áreas clínicas", clinicas)

        if no_clinicas:
            yield ("Unidades no clínicas", no_clinicas)


class ColoresOrdenadosField(forms.CharField):
    """Recibe los colores del equipo en el orden en que se agregaron.

    Llega como una lista de identificadores separados por coma ("7,3,12") que
    arma el navegador conforme el usuario los va agregando de uno en uno. No
    se usa un multiple de Django porque esos devuelven el orden del catalogo,
    y aqui el orden es justamente el dato: el primero es el principal.
    """

    def to_python(self, valor):
        texto = (valor or "").strip()

        if not texto:
            return []

        identificadores = []

        for parte in texto.split(","):
            parte = parte.strip()

            if not parte:
                continue

            if not parte.isdigit():
                raise forms.ValidationError("La lista de colores no es válida.")

            numero = int(parte)

            # Un color repetido no aporta nada y romperia la unicidad de la
            # tabla intermedia. Se descarta la repeticion, no la seleccion.
            if numero not in identificadores:
                identificadores.append(numero)

        catalogo = ColorDispositivo.objects.in_bulk(identificadores)

        if len(catalogo) != len(identificadores):
            raise forms.ValidationError(
                "Alguno de los colores elegidos ya no existe."
            )

        # in_bulk devuelve un diccionario sin orden util: se recorre la lista
        # original para conservar el que eligio el usuario.
        return [catalogo[numero] for numero in identificadores]


def _identificadores_de_lista(valor):
    """Separa "3,7" en ["3", "7"], y deja en paz lo que ya es una lista."""
    if not isinstance(valor, str):
        return valor

    return [
        parte
        for parte in (trozo.strip() for trozo in valor.split(","))
        if parte
    ]


class CategoriasOrdenadasField(forms.CharField):
    """Categorias del tipo en el orden en que se agregaron.

    Llegan como una lista de identificadores separados por coma ("3,7") que
    arma el navegador conforme el usuario las va agregando de una en una. El
    orden es el dato: la primera es la principal -la que decide que area da el
    mantenimiento- y las demas son secundarias.

    Antes eran dos controles, un desplegable para la principal y unas casillas
    para las otras. Pero es una sola pregunta -a que familias pertenece este
    aparato- y partirla obligaba a contestarla en dos sitios distintos con
    reglas distintas. Con una lista, la respuesta se lee de arriba abajo.

    No se usa un multiple de Django porque esos devuelven el orden del
    catalogo, y aqui hace falta el del usuario.
    """

    def to_python(self, valor):
        texto = (valor or "").strip()

        if not texto:
            return []

        identificadores = []

        for parte in texto.split(","):
            parte = parte.strip()

            if not parte:
                continue

            if not parte.isdigit():
                raise forms.ValidationError("La lista de categorías no es válida.")

            numero = int(parte)

            # Repetir una categoria no aporta nada: la principal ya clasifica
            # el tipo y volver a ponerla produciria una etiqueta duplicada en
            # las pantallas y en los reportes. Se descarta la repeticion, no
            # la seleccion.
            if numero not in identificadores:
                identificadores.append(numero)

        catalogo = CategoriaEquipo.objects.in_bulk(identificadores)

        if len(catalogo) != len(identificadores):
            raise forms.ValidationError(
                "Alguna de las categorías elegidas ya no existe."
            )

        # in_bulk devuelve un diccionario sin orden util: se recorre la lista
        # original para conservar el que eligio el usuario.
        return [catalogo[numero] for numero in identificadores]


class ListaOcultaWidget(forms.HiddenInput):
    """Campo oculto que lleva varios identificadores en un solo valor.

    Los pinta separados por coma -"3,7"-, que es como los arma el navegador
    conforme el usuario va agregando. Sin esto el widget escribiria la lista
    de Python tal cual, "[3, 7]", y al reenviar el formulario esos corchetes
    no serian identificadores de nada.
    """

    def format_value(self, valor):
        if isinstance(valor, (list, tuple)):
            return ",".join(
                str(getattr(elemento, "pk", elemento))
                for elemento in valor
                if elemento not in (None, "")
            )

        return super().format_value(valor)


class UbicacionChoiceField(forms.ModelChoiceField):
    iterator = IteradorUbicaciones

    def label_from_instance(self, ubicacion):
        # El catalogo antepone "[CLÍNICA]" a su nombre. Dentro de un grupo que
        # ya se llama asi, el prefijo solo alarga cada linea.
        texto = str(ubicacion)
        return texto.split("] ", 1)[-1] if texto.startswith("[") else texto


class BajaDispositivoForm(forms.ModelForm):
    # La fotografia firmada no pertenece a la base principal; el formulario la
    # valida para que la vista pueda enviarla a SIWIH Images antes de confirmar.
    ficha_firmada = forms.ImageField(
        required=True,
        validators=[validar_imagen_basica],
        label="Ficha firmada",
        widget=forms.FileInput(
            attrs={
                "accept": "image/jpeg,image/png,image/webp",
                "id": "ficha_firmada_dispositivo",
                "hidden": True,
            }
        ),
    )

    class Meta:
        model = BajaDispositivo
        fields = [
            "habitacion_estancia",
            "motivo",
        ]
        widgets = {
            "habitacion_estancia": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "habitacion_estancia_baja",
                    "maxlength": 100,
                }
            ),
            "motivo": forms.Textarea(
                attrs={
                    "class": "formularioCampo-text no-resize",
                    "id": "motivo_baja_dispositivo",
                    "rows": 4,
                }
            ),
        }

    def __init__(self, *args, requiere_ficha=True, **kwargs):
        super().__init__(*args, **kwargs)
        # La previsualizacion PDF usa los textos, pero se genera antes de que
        # exista la fotografia firmada.
        self.fields["ficha_firmada"].required = requiere_ficha

        # El input real va oculto porque la interfaz es la zona de arrastre.
        # Un control required + hidden no se puede enfocar, asi que el
        # navegador cancela el envio sin poder mostrar el mensaje y el boton
        # parece muerto. La obligatoriedad se mantiene en el servidor y
        # tramiteBajaEquipo.js avisa antes de enviar.
        self.fields["ficha_firmada"].widget.use_required_attribute = (
            lambda initial: False
        )

    def clean_motivo(self):
        motivo = (self.cleaned_data.get("motivo") or "").strip()
        if not motivo:
            raise forms.ValidationError("Debe ingresar el motivo de baja.")
        return motivo

    def clean_habitacion_estancia(self):
        return (
            self.cleaned_data.get("habitacion_estancia") or ""
        ).strip()

    def clean_ficha_firmada(self):
        archivo = self.cleaned_data.get("ficha_firmada")
        if not archivo:
            return archivo

        if (
            archivo.content_type != "image/webp"
            or not archivo.name.lower().endswith(".webp")
        ):
            raise forms.ValidationError(
                "La ficha debe prepararse en formato WebP antes de guardarse."
            )
        return archivo


class ImagenDispositivoForm(forms.Form):
    # Las imágenes viven en SIWIH Images. Este formulario solo valida el
    # contrato HTTP y limita la selección a categorías que aún no existen.
    tipo_imagen = forms.ChoiceField(
        choices=TIPOS_IMAGEN_DISPOSITIVO,
        label="Tipo de fotografía",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "id": "tipo_imagen_dispositivo",
            }
        ),
    )
    archivo = forms.ImageField(
        validators=[validar_imagen_basica],
        widget=forms.FileInput(
            attrs={
                "accept": "image/jpeg,image/png,image/webp",
                "id": "imagen_archivo_dispositivo",
                "hidden": True,
            }
        ),
    )

    def __init__(self, *args, tipos_ocupados=None, **kwargs):
        super().__init__(*args, **kwargs)
        tipos_ocupados = set(tipos_ocupados or [])
        disponibles = [
            opcion
            for opcion in TIPOS_IMAGEN_DISPOSITIVO
            if opcion[0] not in tipos_ocupados
        ]

        # SIWIH Images exige GENERAL como primera fotografía de un equipo.
        if not tipos_ocupados:
            disponibles = [
                opcion for opcion in disponibles if opcion[0] == "GENERAL"
            ]

        self.fields["tipo_imagen"].choices = disponibles

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if (
            archivo.content_type != "image/webp"
            or not archivo.name.lower().endswith(".webp")
        ):
            raise forms.ValidationError(
                "La fotografía debe convertirse a formato WebP antes de guardarse."
            )
        return archivo


class DispositivoCreateForm(forms.ModelForm):
    # Este mismo formulario se reutiliza para registrar y editar equipos.
    # Ademas de campos de Dispositivo, maneja la asignacion inicial/actual.
    FRECUENCIA_CHOICES = FRECUENCIA_MANTENIMIENTO_CHOICES

    ubicacion = UbicacionChoiceField(
        queryset=ExpedienteUbicacion.objects.none(),
        label="Unidad o área",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "id": "ubicacion_dispositivo",
            }
        ),
    )
    # El navegador mantiene aqui la lista en el orden en que el usuario fue
    # agregando los colores. El campo va oculto: lo que se ve es el selector y
    # la lista, igual que al capturar diagnosticos.
    colores = ColoresOrdenadosField(
        required=False,
        label="Colores",
        widget=forms.HiddenInput(
            attrs={"id": "colores_dispositivo"},
        ),
    )
    # Texto libre con sugerencias: la zona se escribe la primera vez y queda
    # en el catalogo con su identificador, asi la siguiente vez se elige de la
    # lista en lugar de volver a teclearla.
    ubicacion_fisica = forms.CharField(
        required=False,
        max_length=120,
        label="Ubicación física",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "id": "ubicacion_fisica_dispositivo",
                "list": "ubicaciones_fisicas_equipos",
                "placeholder": "Ej. SALA 3 - CAMA 12",
                "autocomplete": "off",
            }
        ),
    )
    responsable = EmpleadoChoiceField(
        queryset=Empleado.objects.none(),
        label="Empleado a cargo",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "id": "responsable_dispositivo",
                "data-placeholder": "Buscar por DNI o nombre",
            }
        ),
    )
    # En blanco manda la del tipo, que es el caso normal. Este campo es para
    # el aparato que se sale de la regla.
    frecuencia_mantenimiento_meses = forms.TypedChoiceField(
        choices=[("", "La que tenga su tipo"), *FRECUENCIA_CHOICES],
        coerce=int,
        empty_value=None,
        required=False,
        label="Frecuencia propia",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "id": "frecuencia_dispositivo",
            }
        ),
    )
    # El plan nace con el equipo: sin esto el preventivo era un paso aparte que
    # alguien tenia que acordarse de hacer, y los equipos quedaban sin calendario.
    # No son obligatorios por si solos sino cuando hay frecuencia (la propia o la
    # de su tipo); ver clean(). No se llama "responsable" porque ese nombre ya es
    # el empleado a cargo del equipo.
    fecha_primera_visita = forms.DateField(
        required=False,
        label="Fecha de la primera visita",
        widget=forms.DateInput(
            attrs={
                "class": "formularioCampo-date",
                "id": "primera_visita_dispositivo",
                "type": "date",
            },
            format="%Y-%m-%d",
        ),
    )
    responsable_plan = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        label="Responsable del mantenimiento",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "id": "responsable_plan_dispositivo",
            }
        ),
    )
    # Se declara aparte para aceptar el importe escrito a la hondureña. Va como
    # texto y no como <input type="number">: ese control depende del idioma del
    # navegador y, con la configuracion en español, llega a rechazar el punto
    # decimal segun el equipo desde el que se registre. inputmode="decimal"
    # conserva el teclado numerico en telefono y tablet.
    costo_adquisicion = CostoLempirasField(
        required=False,
        max_digits=12,
        decimal_places=2,
        min_value=0,
        label="Costo de adquisición",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "id": "costo_dispositivo",
                "inputmode": "decimal",
                "placeholder": "Ej. 1,234.56",
            }
        ),
    )
    # La imagen vive en SIWIH Images, por eso es un campo auxiliar y no forma
    # parte del modelo Dispositivo de la base principal.
    foto_general = forms.ImageField(
        required=False,
        validators=[validar_imagen_basica],
        widget=forms.FileInput(
            attrs={
                "accept": "image/jpeg,image/png,image/webp",
                "id": "foto_general_dispositivo",
                "hidden": True,
            }
        ),
    )

    class Meta:
        model = Dispositivo
        fields = [
            "tipo",
            "marca",
            "modelo",
            "modalidad_procedencia",
            "procedencia",
            "numero_referencia",
            "numero_serie",
            "inventario_bienes_nacionales",
            "inventario_numero_ficha",
            "estado",
            "criticidad",
            "frecuencia_mantenimiento_meses",
            "vida_util_anios",
            "fecha_instalacion",
            "costo_adquisicion",
            "observaciones",
        ]
        widgets = {
            "tipo": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "tipo_dispositivo",
                }
            ),
            "marca": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "marca_dispositivo",
                }
            ),
            "modelo": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "modelo_dispositivo",
                }
            ),
            "modalidad_procedencia": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "modalidad_procedencia_dispositivo",
                }
            ),
            # SelectRemoto en lugar de Select: las opciones las trae Select2 del
            # servidor y no hace falta incrustar el catalogo entero en el HTML.
            "procedencia": SelectRemoto(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "procedencia_dispositivo",
                }
            ),
            "numero_referencia": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "numero_referencia_dispositivo",
                    "placeholder": "Opcional",
                }
            ),
            "numero_serie": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "serie_dispositivo",
                    "placeholder": "Opcional",
                }
            ),
            "inventario_bienes_nacionales": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "inventario_bienes_nacionales",
                    "placeholder": "Opcional",
                }
            ),
            # El campo del modelo sigue llamandose inventario_numero_ficha; solo
            # cambia como se presenta. Renombrarlo obligaria a una migracion sin
            # ninguna ganancia en la base.
            "inventario_numero_ficha": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "inventario_numero_ficha",
                    "placeholder": "212300",
                    "inputmode": "numeric",
                    "maxlength": "15",
                }
            ),
            "estado": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "estado_dispositivo",
                }
            ),
            "criticidad": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "criticidad_dispositivo",
                }
            ),
            "fecha_instalacion": forms.DateInput(
                attrs={
                    "class": "formularioCampo-date",
                    "id": "instalacion_dispositivo",
                    "type": "date",
                },
                format="%Y-%m-%d",
            ),
            "vida_util_anios": forms.NumberInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "vida_util_dispositivo",
                    "min": "1",
                    "max": "60",
                    "inputmode": "numeric",
                    "placeholder": "Opcional",
                }
            ),
            # El widget lo define CostoLempirasField mas abajo; aqui no se
            # declara para no pisarlo.
            "observaciones": forms.Textarea(
                attrs={
                    "class": "formularioCampo-text no-resize",
                    "id": "observaciones_dispositivo",
                    "rows": 4,
                    "placeholder": "Ingrese observaciones",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        # En edicion la vista envia asignacion_actual para precargar ubicacion
        # y responsable. En registro ese valor llega vacio.
        self.asignacion_actual = kwargs.pop("asignacion_actual", None)
        # Quien registra: de el sale el area del equipo y, por tanto, quienes
        # pueden ser responsables del plan.
        self.usuario = kwargs.pop("usuario", None)
        formulario_vinculado = (
            (args and args[0] is not None)
            or kwargs.get("data") is not None
            or kwargs.get("files") is not None
        )

        if self.asignacion_actual and not formulario_vinculado:
            initial = kwargs.get("initial", {}).copy()
            initial.setdefault("ubicacion", self.asignacion_actual.ubicacion_id)
            initial.setdefault("responsable", self.asignacion_actual.responsable_id)

            if self.asignacion_actual.ubicacion_fisica_id:
                initial.setdefault(
                    "ubicacion_fisica",
                    self.asignacion_actual.ubicacion_fisica.nombre,
                )

            kwargs["initial"] = initial

        super().__init__(*args, **kwargs)

        if self.instance and self.instance.pk:
            # El plan se crea solo al dar de alta. En edicion se gestiona desde
            # el calendario; dejar estos campos aqui prometeria un cambio que
            # el guardado no hace.
            del self.fields["fecha_primera_visita"]
            del self.fields["responsable_plan"]
        else:
            responsables = usuarios_de_mantenimiento()
            areas = areas_del_usuario(self.usuario) if self.usuario else ()
            if areas:
                # El calendario filtra por responsable Y por area del equipo:
                # un responsable de otro grupo dejaria la visita en el
                # calendario de nadie. Misma primitiva que el selector del
                # calendario para que no se separen.
                responsables = responsables.filter(
                    pk__in=usuarios_en_areas(areas)
                )
            ofrecer_responsables(self, "responsable_plan", responsables)

        # F/ se muestra como prefijo fijo en el HTML; el usuario solo edita
        # los digitos. Al guardar, el normalizador vuelve a agregarlo.
        if not self.is_bound:
            ficha = str(self.initial.get("inventario_numero_ficha") or "").strip()
            if ficha.upper().startswith("F/"):
                self.initial["inventario_numero_ficha"] = ficha[2:].strip()

        # Los catalogos inactivos no se muestran para nuevos registros, pero si
        # el equipo ya usa uno, se conserva en la edicion para no romper historico.
        filtro_tipo = Q(activo=True)
        filtro_marca = Q(activo=True)
        filtro_modelo = Q(activo=True)
        filtro_color = Q(activo=True)
        filtro_procedencia = Q(activo=True)

        if self.instance and self.instance.pk:
            if self.instance.tipo_id:
                filtro_tipo |= Q(pk=self.instance.tipo_id)
            if self.instance.marca_id:
                filtro_marca |= Q(pk=self.instance.marca_id)
            if self.instance.modelo_id:
                filtro_modelo |= Q(pk=self.instance.modelo_id)
            # Un color desactivado despues del registro sigue apareciendo en la
            # edicion del equipo que lo usa, para no borrarlo sin querer.
            colores_en_uso = list(
                self.instance.colores.values_list("pk", flat=True)
            )
            if colores_en_uso:
                filtro_color |= Q(pk__in=colores_en_uso)
            if self.instance.procedencia_id:
                filtro_procedencia |= Q(pk=self.instance.procedencia_id)

        # El tipo tambien se busca por AJAX: el catalogo pasa del centenar de
        # entradas y volcarlas en el HTML alarga cada carga sin necesidad.
        self.fields["tipo"].queryset = TipoDispositivo.objects.filter(filtro_tipo)
        self.fields["tipo"].empty_label = "Seleccione el tipo de equipo"
        self.fields["tipo"].widget.attrs["data-url-tipos"] = reverse(
            "buscar_tipos_equipos"
        )

        # Los tres selectores van en cascada: el tipo manda, la marca se limita
        # a las que fabrican ese tipo y el modelo a los de esa marca para ese
        # tipo. El queryset no es solo lo que se ofrece en pantalla: es lo que
        # Django acepta al validar, asi que una combinacion imposible se
        # rechaza aunque llegue por un POST que se salte el navegador.
        tipo_en_juego = self._resolver_valor_en_juego("tipo")
        marca_en_juego = self._resolver_valor_en_juego("marca")

        if tipo_en_juego:
            self.fields["marca"].queryset = MarcaDispositivo.objects.filter(
                filtro_marca, tipos__id=tipo_en_juego
            ).distinct()
        else:
            self.fields["marca"].queryset = MarcaDispositivo.objects.none()
            # Sin tipo no hay marcas que ofrecer. El atributo deja el estado
            # explicito en el HTML, sin depender de que el JavaScript cargue.
            self.fields["marca"].widget.attrs["disabled"] = "disabled"

        self.fields["marca"].empty_label = "Sin especificar"
        self.fields["marca"].error_messages["invalid_choice"] = (
            "Esta marca no está registrada en el tipo de equipo elegido."
        )

        if tipo_en_juego and marca_en_juego:
            self.fields["modelo"].queryset = ModeloDispositivo.objects.filter(
                filtro_modelo,
                tipo_id=tipo_en_juego,
                marca_id=marca_en_juego,
            ).select_related("marca")
        else:
            self.fields["modelo"].queryset = ModeloDispositivo.objects.none()
            self.fields["modelo"].widget.attrs["disabled"] = "disabled"

        self.fields["modelo"].empty_label = "INDEFINIDO"
        # Sin esto el rechazo saldria como "Escoja una opcion valida", que no
        # explica que el problema es la combinacion tipo-marca-modelo.
        self.fields["modelo"].error_messages["invalid_choice"] = (
            "El modelo no corresponde al tipo y la marca elegidos."
        )
        self.fields["modelo"].widget.attrs["data-url-modelos"] = reverse(
            "buscar_modelos_equipos"
        )
        self.fields["marca"].widget.attrs["data-url-marcas"] = reverse(
            "buscar_marcas_equipos"
        )
        self.fields["procedencia"].queryset = Procedencia.objects.filter(
            filtro_procedencia
        )
        self.fields["procedencia"].empty_label = "Seleccione la procedencia"
        self.fields["procedencia"].widget.attrs["data-url-procedencias"] = reverse(
            "buscar_procedencias_equipos"
        )
        self.fields["modalidad_procedencia"].choices = [
            ("", "Seleccione la modalidad"),
            *ModalidadProcedencia.choices,
        ]
        # Opciones del selector de colores y lista ya elegida. INDEFINIDO
        # queda fuera: con una lista, "no se sabe" se expresa no agregando
        # ninguno.
        self.colores_disponibles = ColorDispositivo.objects.filter(
            filtro_color
        ).exclude(nombre="INDEFINIDO")
        self.colores_elegidos = self._resolver_colores_elegidos()
        self.fields["estado"].choices = [
            (EstadoDispositivo.OPERATIVO, EstadoDispositivo.OPERATIVO.label),
            (
                EstadoDispositivo.EN_MANTENIMIENTO,
                EstadoDispositivo.EN_MANTENIMIENTO.label,
            ),
            (
                EstadoDispositivo.FUERA_DE_SERVICIO,
                EstadoDispositivo.FUERA_DE_SERVICIO.label,
            ),
            (
                EstadoDispositivo.REPUESTO_PENDIENTE,
                EstadoDispositivo.REPUESTO_PENDIENTE.label,
            ),
        ]
        self.fields["criticidad"].choices = [
            *CriticidadDispositivo.choices,
        ]
        # El catalogo de ubicaciones es compartido: si una fila se desactiva,
        # la que ya usa el equipo se conserva para poder editarlo igual.
        filtro_ubicacion = Q(estado=True)

        if self.asignacion_actual and self.asignacion_actual.ubicacion_id:
            filtro_ubicacion |= Q(pk=self.asignacion_actual.ubicacion_id)

        self.fields["ubicacion"].queryset = (
            ExpedienteUbicacion.objects
            .filter(filtro_ubicacion)
            .select_related(
                "unidad_clinica__area_atencion__servicio",
                "unidad_clinica__sala",
                "unidad_clinica__servicio_aux",
                "unidad_clinica__establecimiento_ext",
                "unidad_no_clinica",
            )
            .order_by("tipo", "id")
        )

        responsable_id = None
        if self.is_bound:
            responsable_id = self.data.get(self.add_prefix("responsable"))
        else:
            responsable_id = self.initial.get("responsable")

        # Para no cargar miles de empleados en el HTML, el select inicia vacio.
        # Select2 consulta buscar_empleados() por AJAX y aqui solo se acepta el
        # empleado seleccionado cuando el formulario se envia.
        if responsable_id and str(responsable_id).isdigit():
            filtro_responsable = Q(pk=responsable_id)

            if self.is_bound:
                filtro_responsable &= Q(estado=EstadoRegistro.ACTIVO)

            self.fields["responsable"].queryset = Empleado.objects.filter(
                filtro_responsable
            )

        self.fields["ubicacion"].empty_label = "Seleccione la unidad o área"
        self.fields["responsable"].empty_label = "Buscar empleado a cargo"
        # El navegador la usa como lista de sugerencias del campo de zona.
        self.ubicaciones_fisicas = UbicacionFisica.objects.filter(
            activo=True
        ).values_list("nombre", flat=True)

    def _resolver_colores_elegidos(self):
        """Colores que el navegador debe pintar ya en la lista, en su orden.

        En un envio con errores manda lo que venia en el POST, para no perder
        lo que el usuario habia agregado. Al abrir la edicion, los del equipo
        guardado.
        """
        if self.is_bound:
            campo = self.fields["colores"]

            try:
                return campo.clean(self.data.get(self.add_prefix("colores")))
            except forms.ValidationError:
                return []

        if self.instance and self.instance.pk:
            return self.instance.colores_ordenados

        return []

    def _resolver_valor_en_juego(self, campo):
        """Identificador vigente de tipo o marca, para acotar la cascada.

        En un envio manda lo que llega en el POST, porque el usuario pudo
        haber cambiado de tipo o de marca. Al abrir la edicion, lo del equipo
        guardado. Si no hay ninguno, no se puede acotar nada.
        """
        if self.is_bound:
            valor = self.data.get(self.add_prefix(campo))
            return int(valor) if str(valor or "").isdigit() else None

        if self.instance and self.instance.pk:
            guardado = getattr(self.instance, f"{campo}_id", None)

            if guardado:
                return guardado

        valor = self.initial.get(campo)
        return int(valor) if str(valor or "").isdigit() else None

    def clean_ubicacion_fisica(self):
        """Convierte lo escrito en una fila del catalogo de zonas.

        El campo se teclea, pero no se guarda como texto: se busca la zona por
        nombre normalizado y, si no existe, se crea. Asi "sala 3" y "SALA 3"
        acaban siendo la misma fila y el siguiente registro la elige de la
        lista de sugerencias en lugar de volver a escribirla.
        """
        nombre = normalizar_nombre_catalogo(
            self.cleaned_data.get("ubicacion_fisica")
        )

        if not nombre:
            return None

        zona, _ = UbicacionFisica.objects.get_or_create(
            nombre=nombre,
            defaults={"activo": True},
        )

        if not zona.activo:
            # Reutilizar una zona desactivada es mas sano que crear un
            # duplicado: el nombre es unico y ya existe.
            zona.activo = True
            zona.save(update_fields=["activo"])

        return zona

    def clean_numero_serie(self):
        # Una cadena vacia se guarda como NULL para permitir varios equipos sin serie.
        return (self.cleaned_data.get("numero_serie") or "").strip() or None

    def clean_foto_general(self):
        # Los equipos nuevos requieren una foto GENERAL. En edicion no se exige
        # porque las imagenes existentes se administran en SIWIH Images.
        archivo = self.cleaned_data.get("foto_general")

        if not self.instance.pk and not archivo:
            raise forms.ValidationError(
                "Debe agregar una foto general del equipo."
            )

        if archivo and not archivo.name.lower().endswith(".webp"):
            raise forms.ValidationError(
                "La foto debe convertirse a formato WebP antes de guardarse."
            )

        return archivo

    def clean_inventario_bienes_nacionales(self):
        return normalizar_inventario_bienes_nacionales(
            self.cleaned_data.get("inventario_bienes_nacionales")
        )

    def clean_inventario_numero_ficha(self):
        return normalizar_inventario_numero_ficha(
            self.cleaned_data.get("inventario_numero_ficha")
        )

    def clean_fecha_primera_visita(self):
        fecha = self.cleaned_data.get("fecha_primera_visita")

        # Misma regla que al programar a mano: una primera visita en el pasado
        # dejaria el equipo naciendo atrasado, con una alerta que nadie causo.
        if fecha and fecha < timezone.localdate():
            raise forms.ValidationError(
                "La primera visita no puede quedar en el pasado."
            )

        return fecha

    @property
    def frecuencia_efectiva(self):
        """Los meses con que se crearia el plan: la propia o la de su tipo.

        Se mira la efectiva y no solo el campo del formulario porque, en blanco,
        el equipo hereda la de su tipo: quien no escribe nada igualmente queda
        sujeto a un preventivo y el alta debe pedirle la fecha.
        """
        if not hasattr(self, "cleaned_data"):
            return None

        propia = self.cleaned_data.get("frecuencia_mantenimiento_meses")
        if propia:
            return propia

        tipo = self.cleaned_data.get("tipo")
        return tipo.frecuencia_mantenimiento_meses if tipo else None

    @property
    def requiere_plan(self):
        return (
            "fecha_primera_visita" in self.fields
            and bool(self.frecuencia_efectiva)
        )

    def clean(self):
        cleaned_data = super().clean()

        if self.requiere_plan:
            # Con frecuencia, las dos piezas son obligatorias: un equipo con
            # frecuencia y sin fecha o sin responsable no tendria calendario.
            if not cleaned_data.get("fecha_primera_visita") and (
                "fecha_primera_visita" not in self.errors
            ):
                self.add_error(
                    "fecha_primera_visita",
                    "Indique la fecha de la primera visita de mantenimiento.",
                )
            if not cleaned_data.get("responsable_plan") and (
                "responsable_plan" not in self.errors
            ):
                self.add_error(
                    "responsable_plan",
                    "Indique quién hará el mantenimiento.",
                )

            # Con la lista vacia el campo obligatorio no tiene salida, y el
            # mensaje de arriba culparia a quien registra de algo que no puede
            # corregir. Se dice la causa real.
            if not self.fields["responsable_plan"].queryset.exists():
                self.add_error(
                    None,
                    "No hay responsables de mantenimiento registrados en su "
                    "área, así que este equipo no puede quedar con preventivo "
                    "programado. Pida que se registre al personal de su área "
                    "o que lo registre otra persona.",
                )

        return cleaned_data



class ProcedenciaCatalogoForm(forms.ModelForm):
    """Alta y edición de personas o empresas que originan equipos."""

    class Meta:
        model = Procedencia
        fields = [
            "nombre", "tipo", "rtn", "telefono", "telefono_alterno",
            "contacto", "correo",
        ]
        labels = {
            "rtn": "RTN",
            "telefono": "Teléfono",
            "telefono_alterno": "Teléfono alterno",
            # "Contacto" a secas se leia como un dato de contacto cualquiera y
            # se rellenaba con un numero. El nombre completo despeja la duda.
            "contacto": "Persona de contacto",
        }
        widgets = {
            "nombre": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "nombre_procedencia_catalogo",
                    "placeholder": "Nombre de la empresa o persona",
                    "maxlength": 150,
                }
            ),
            "tipo": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "tipo_procedencia_catalogo",
                }
            ),
            "rtn": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "rtn_procedencia_catalogo",
                    "placeholder": "Opcional",
                    "maxlength": 20,
                }
            ),
            "telefono": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "telefono_procedencia_catalogo",
                    "placeholder": "Opcional",
                    "maxlength": 30,
                }
            ),
            "telefono_alterno": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "telefono_alterno_procedencia_catalogo",
                    "placeholder": "Opcional",
                    "maxlength": 30,
                }
            ),
            "contacto": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "contacto_procedencia_catalogo",
                    "placeholder": "Opcional",
                    "maxlength": 150,
                }
            ),
            "correo": forms.EmailInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "correo_procedencia_catalogo",
                    "placeholder": "Opcional",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo"].choices = [
            ("", "Seleccione el tipo"),
            *TipoProcedencia.choices,
        ]

    def clean_nombre(self):
        nombre = normalizar_nombre_catalogo(self.cleaned_data.get("nombre"))

        if not nombre:
            raise forms.ValidationError("Debe ingresar la procedencia.")

        duplicada = Procedencia.objects.filter(nombre=nombre).exclude(
            pk=self.instance.pk
        )
        if duplicada.exists():
            raise forms.ValidationError(
                "Ya existe una procedencia con ese nombre."
            )

        return nombre

    def clean_rtn(self):
        rtn = (self.cleaned_data.get("rtn") or "").strip() or None

        if rtn is not None:
            duplicada = Procedencia.objects.filter(rtn=rtn).exclude(
                pk=self.instance.pk
            )
            if duplicada.exists():
                raise forms.ValidationError(
                    "Ya existe una procedencia con este RTN."
                )

        return rtn


class MarcaEnTipoForm(forms.Form):
    """Declara una marca dentro de un tipo de equipo.

    Un solo campo para dos gestos que el usuario no distingue: si la marca ya
    existe en el sistema se reutiliza, y si no, se crea. Antes eran dos pasos
    en dos sitios distintos -crear la marca global y luego encontrarla- y era
    justo donde la gente se perdia.

    Las marcas no se crean desde el formulario de equipos: alli solo se
    eligen. Concentrar el alta aqui evita que un error de tecleo genere
    marcas duplicadas mientras alguien registra un aparato con prisa.
    """

    nombre = forms.CharField(
        max_length=100,
        label="Marca",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "id": "nombre_marca_catalogo",
                "list": "marcas_existentes_equipos",
                "placeholder": "Escriba o elija una marca",
                "autocomplete": "off",
            }
        ),
    )

    def __init__(self, *args, tipo=None, **kwargs):
        self.tipo = tipo
        super().__init__(*args, **kwargs)

    def clean_nombre(self):
        nombre = normalizar_nombre_catalogo(self.cleaned_data.get("nombre"))

        if not nombre:
            raise forms.ValidationError("Debe ingresar el nombre de la marca.")

        if self.tipo and self.tipo.marcas.filter(nombre=nombre).exists():
            raise forms.ValidationError(
                "Esta marca ya está registrada en este tipo de equipo."
            )

        return nombre

    def guardar(self):
        """Devuelve la marca ya vinculada al tipo, creandola si hace falta."""
        nombre = self.cleaned_data["nombre"]
        marca, creada = MarcaDispositivo.objects.get_or_create(nombre=nombre)

        if not marca.activo:
            # Reutilizar una marca desactivada es mas sano que crear un
            # duplicado: el nombre es unico y ya existe.
            marca.activo = True
            marca.save(update_fields=["activo"])

        self.tipo.marcas.add(marca)
        return marca, creada


class CatalogoSimpleForm(forms.Form):
    """Alta de una categoria o una tecnologia desde el modal del formulario.

    Las dos son lo mismo -un nombre y una descripcion opcional- asi que
    comparten formulario. El modelo concreto se pasa al construirlo, y de el
    sale tambien el mensaje del duplicado.
    """

    nombre = forms.CharField(
        max_length=100,
        label="Nombre",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "placeholder": "Ej. NEUMATICO",
                "maxlength": 100,
            }
        ),
    )
    descripcion = forms.CharField(
        required=False,
        max_length=250,
        label="Descripción",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "placeholder": "Opcional",
                "maxlength": 250,
            }
        ),
    )

    def __init__(self, *args, modelo=None, etiqueta="valor", **kwargs):
        self.modelo = modelo
        self.etiqueta = etiqueta
        super().__init__(*args, **kwargs)

    def clean_nombre(self):
        nombre = normalizar_nombre_catalogo(self.cleaned_data.get("nombre"))

        if not nombre:
            raise forms.ValidationError(
                f"Debe ingresar el nombre de la {self.etiqueta}."
            )

        if self.modelo.objects.filter(nombre=nombre).exists():
            raise forms.ValidationError(
                f"Ya existe una {self.etiqueta} con ese nombre."
            )

        return nombre

    def guardar(self):
        return self.modelo.objects.create(
            nombre=self.cleaned_data["nombre"],
            descripcion=self.cleaned_data.get("descripcion", ""),
        )


class TipoCatalogoForm(forms.ModelForm):
    """Alta y edicion de tipos de equipo desde la vista de catalogo.

    Igual que marcas y modelos, los tipos no se crean desde el formulario de
    equipos: alli solo se eligen. Este formulario sirve para las dos cosas
    porque el alta y la edicion piden exactamente los mismos datos; la
    diferencia esta en si llega o no una instancia.
    """

    # Una sola lista para todas las categorias del tipo: la primera es la
    # principal y las demas secundarias. En la base siguen siendo dos cosas
    # distintas -la principal es una clave propia, porque es la que ordena
    # listados y reportes- pero eso es asunto del sistema, no algo que quien
    # llena el catalogo tenga que contestar dos veces.
    categorias = CategoriasOrdenadasField(
        required=False,
        label="Categorías",
        widget=ListaOcultaWidget(attrs={"id": "categorias_tipo_catalogo"}),
    )

    class Meta:
        model = TipoDispositivo
        fields = [
            "nombre",
            "tecnologia",
            "frecuencia_mantenimiento_meses",
            "descripcion",
        ]
        labels = {
            "tecnologia": "Tecnología",
            "frecuencia_mantenimiento_meses": "Mantenimiento preventivo",
        }
        help_texts = {
            "tecnologia": (
                "Igual para todos los equipos de este tipo: no se pregunta "
                "en cada registro."
            ),
        }
        widgets = {
            "nombre": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "nombre_tipo_catalogo",
                    "placeholder": "Ej. MONITOR DE SIGNOS VITALES",
                    "maxlength": 100,
                }
            ),
            "tecnologia": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "tecnologia_tipo_catalogo",
                }
            ),
            "frecuencia_mantenimiento_meses": forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "frecuencia_tipo_catalogo",
                }
            ),
            "descripcion": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "descripcion_tipo_catalogo",
                    "placeholder": "Opcional",
                    "maxlength": 250,
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Una categoria desactivada no se ofrece para clasificar tipos nuevos,
        # pero se conserva en la edicion del tipo que ya la usa.
        filtro = Q(activo=True)

        if self.instance.pk and self.instance.categoria_id:
            filtro |= Q(pk=self.instance.categoria_id)

        # Misma regla para la tecnologia.
        filtro_tecnologia = Q(activo=True)

        if self.instance.pk and self.instance.tecnologia_id:
            filtro_tecnologia |= Q(pk=self.instance.tecnologia_id)

        self.fields["tecnologia"].queryset = TecnologiaEquipo.objects.filter(
            filtro_tecnologia
        )
        self.fields["tecnologia"].empty_label = "Seleccione la tecnología"

        # Cada cuantos meses toca el preventivo a los equipos de este tipo.
        # Sin frecuencia el tipo sigue sirviendo para inventariar, pero sus
        # equipos no entran al calendario de preventivos.
        self.fields["frecuencia_mantenimiento_meses"].widget.choices = [
            ("", "Sin mantenimiento programado"),
            *FRECUENCIA_MANTENIMIENTO_CHOICES,
        ]

        # Lo que el navegador tiene que pintar: el desplegable de categorias y
        # la lista de las ya agregadas, en su orden.
        self.categorias_disponibles = self._catalogo_de_categorias(filtro)
        self.categorias_elegidas = self._resolver_categorias()

        # "categorias" no es un campo del modelo, asi que su valor inicial no
        # lo pone Django: sin esto, al abrir la edicion el campo oculto saldria
        # vacio y guardar dejaria al tipo sin ninguna.
        self.initial.setdefault("categorias", self.categorias_elegidas)

    def _catalogo_de_categorias(self, filtro):
        """Categorias para el desplegable, con la tecnologia en que se usan.

        Cada una viaja con la lista de tecnologias de los tipos que ya la
        tienen, para que el navegador pueda acercar las que corresponden a la
        tecnologia elegida y dejar el resto mas abajo. Es una relacion que ya
        existe -la que dibujan los tipos registrados- y no un dato nuevo que
        alguien tenga que mantener al dia aparte.

        Se acerca, no se esconde: una categoria que todavia no se ha usado con
        esa tecnologia sigue estando a mano, porque la primera vez que se usa
        tiene que poder elegirse.
        """
        usos = {}

        for campo in ("categoria_id", "categorias_secundarias__id"):
            # distinct() es lo que hace esto barato: sin el, la consulta
            # devuelve una fila por tipo registrado -miles- para acabar
            # quedandose con el punado de parejas distintas que existen.
            pares = (
                TipoDispositivo.objects
                .exclude(**{campo: None})
                .values_list(campo, "tecnologia_id")
                .distinct()
            )

            for categoria_id, tecnologia_id in pares:
                usos.setdefault(categoria_id, set()).add(tecnologia_id)

        return [
            {
                "pk": categoria.pk,
                "nombre": categoria.nombre,
                "tecnologias": ",".join(
                    str(identificador)
                    for identificador in sorted(usos.get(categoria.pk, ()))
                ),
            }
            for categoria in CategoriaEquipo.objects.filter(filtro)
        ]

    def _resolver_categorias(self):
        """Categorias que el navegador debe pintar ya en la lista, en su orden.

        En un envio con errores manda lo que venia en el POST, para no perder
        lo que el usuario habia agregado. Al abrir la edicion, las del tipo
        guardado, con la principal primero.
        """
        if self.is_bound:
            campo = self.fields["categorias"]

            try:
                return campo.clean(self.data.get(self.add_prefix("categorias")))
            except forms.ValidationError:
                return []

        if self.instance and self.instance.pk:
            return list(self.instance.categorias)

        return []

    def clean_categorias(self):
        """Al menos una: la primera es la principal y el tipo la necesita."""
        categorias = self.cleaned_data.get("categorias") or []

        if not categorias:
            raise forms.ValidationError(
                "Agregue al menos una categoría. La primera es la principal."
            )

        return categorias

    def _post_clean(self):
        # La principal se pone en la instancia antes de validarla: es una
        # columna obligatoria del modelo, y el formulario ya no tiene un campo
        # que se llame asi.
        categorias = self.cleaned_data.get("categorias")

        if not categorias:
            # Sin principal, el modelo informaria el fallo en "categoria",
            # que aqui no existe como campo. clean_categorias ya lo dijo en
            # "categorias", que es el control que el usuario tiene delante,
            # asi que no hace falta validar ademas la instancia.
            return

        self.instance.categoria = categorias[0]
        super()._post_clean()

    def save(self, commit=True):
        """Guarda el tipo y reparte la lista entre principal y secundarias."""
        tipo = super().save(commit=False)
        secundarias = (self.cleaned_data.get("categorias") or [])[1:]

        def guardar_secundarias():
            tipo.categorias_secundarias.set(secundarias)

        if commit:
            tipo.save()
            self.save_m2m()
            guardar_secundarias()
            return tipo

        # Con commit=False, Django deja el guardado de las relaciones para
        # cuando quien llama pueda: se encadena al suyo en vez de sustituirlo.
        guardar_m2m_original = self.save_m2m

        def save_m2m():
            guardar_m2m_original()
            guardar_secundarias()

        self.save_m2m = save_m2m
        return tipo

    def clean_nombre(self):
        # normalizar_nombre_catalogo recorta espacios y pasa a mayusculas, asi
        # que "  monitor " y "MONITOR" acaban siendo el mismo nombre y la
        # comprobacion de abajo los detecta como duplicados.
        nombre = normalizar_nombre_catalogo(self.cleaned_data.get("nombre"))

        if not nombre:
            raise forms.ValidationError("Debe ingresar el nombre del tipo.")

        duplicado = TipoDispositivo.objects.filter(nombre=nombre).exclude(
            pk=self.instance.pk
        )
        if duplicado.exists():
            raise forms.ValidationError("Ya existe un tipo de equipo con ese nombre.")

        return nombre


class ModeloCatalogoForm(forms.ModelForm):
    """Alta de modelos dentro de una pareja tipo-marca concreta.

    Ni el tipo ni la marca son campos del formulario: vienen de lo que esta
    seleccionado en la pantalla, para que no se pueda colar un modelo bajo
    otro aparato manipulando el POST.
    """

    class Meta:
        model = ModeloDispositivo
        fields = ["nombre", "descripcion"]
        widgets = {
            "nombre": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "nombre_modelo_catalogo",
                    "placeholder": "Ingrese Modelo",
                    "maxlength": 100,
                }
            ),
            "descripcion": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "descripcion_modelo_catalogo",
                    "placeholder": "Opcional",
                    "maxlength": 250,
                }
            ),
        }

    def __init__(self, *args, tipo=None, marca=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tipo = tipo
        self.marca = marca
        # Se asignan ya en la instancia porque _post_clean() valida el modelo
        # antes de llegar a save(), y sin tipo ni marca la validacion fallaria
        # pidiendo campos que este formulario no expone.
        if tipo is not None:
            self.instance.tipo = tipo
        if marca is not None:
            self.instance.marca = marca

    def clean_nombre(self):
        nombre = normalizar_nombre_catalogo(self.cleaned_data.get("nombre"))

        if not nombre:
            raise forms.ValidationError("Debe ingresar el nombre del modelo.")

        if self.tipo is None or self.marca is None:
            raise forms.ValidationError(
                "Seleccione primero el tipo de equipo y la marca."
            )

        # El mismo nombre puede existir en otras marcas, y una marca puede
        # llamar igual a productos de tipos distintos: solo se comprueba
        # dentro de esta pareja. La restriccion de base cubre la carrera entre
        # dos envios simultaneos.
        duplicado = ModeloDispositivo.objects.filter(
            tipo=self.tipo, marca=self.marca, nombre=nombre
        ).exclude(pk=self.instance.pk)

        if duplicado.exists():
            raise forms.ValidationError(
                "Esta marca ya tiene un modelo con ese nombre para este tipo."
            )

        return nombre


class GarantiaForm(forms.ModelForm):
    """Alta de una garantia: la primera del equipo o una renovacion.

    La duracion se elige de una lista y el vencimiento lo calcula el modelo.
    Antes se pedia la fecha final y quien registraba tenia que contar anios de
    cabeza desde la factura, que es justo donde se equivocaba. "Otra" deja
    escribir el vencimiento a mano para los contratos que no caen en meses
    redondos.
    """

    DURACIONES = [
        ("", "Otra (escribir la fecha)"),
        (6, "6 meses"),
        (12, "1 año"),
        (24, "2 años"),
        (36, "3 años"),
        (60, "5 años"),
    ]

    meses = forms.TypedChoiceField(
        choices=DURACIONES,
        coerce=int,
        empty_value=None,
        required=False,
        label="Duración",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "id": "meses_garantia",
            }
        ),
    )

    class Meta:
        model = GarantiaDispositivo
        fields = ["fecha_inicio", "meses", "fecha_fin", "referencia", "observaciones"]
        labels = {
            "referencia": "Contrato o factura",
            "fecha_fin": "Vence el",
        }
        widgets = {
            "fecha_inicio": forms.DateInput(
                attrs={
                    "class": "formularioCampo-date",
                    "id": "inicio_garantia",
                    "type": "date",
                },
                format="%Y-%m-%d",
            ),
            # Solo se escribe cuando el contrato da una fecha suelta. Con
            # inicio y duracion lo calcula el modelo.
            "fecha_fin": forms.DateInput(
                attrs={
                    "class": "formularioCampo-date",
                    "id": "fin_garantia",
                    "type": "date",
                },
                format="%Y-%m-%d",
            ),
            "referencia": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "id": "referencia_garantia",
                    "placeholder": "Opcional",
                    "maxlength": 100,
                }
            ),
            "observaciones": forms.Textarea(
                attrs={
                    "class": "formularioCampo-text no-resize",
                    "id": "observaciones_garantia",
                    "rows": 3,
                    "placeholder": "Opcional",
                }
            ),
        }

    def __init__(self, *args, dispositivo=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.dispositivo = dispositivo
        # El vencimiento solo es obligatorio si no hay duracion que lo
        # calcule; la comprobacion real esta en clean().
        self.fields["fecha_fin"].required = False

        if dispositivo is not None:
            self.instance.dispositivo = dispositivo
            # Renovar es legitimo: la vista cierra la anterior y guarda esta
            # en la misma transaccion. Sin esto, la validacion veria las dos
            # abiertas a la vez y rechazaria la renovacion.
            self.instance.omitir_control_de_vigente = True

    def clean(self):
        cleaned_data = super().clean()
        inicio = cleaned_data.get("fecha_inicio")
        meses = cleaned_data.get("meses")
        fin = cleaned_data.get("fecha_fin")

        if inicio and not meses and not fin:
            self.add_error(
                "fecha_fin",
                "Elija una duración o escriba la fecha de vencimiento.",
            )

        return cleaned_data


class CerrarGarantiaForm(forms.Form):
    """Termina a mano la garantia vigente, sin poner otra en su lugar.

    Pide el motivo porque cerrar una garantia antes de que venza es una
    decision administrativa: dentro de un ano nadie recordara si fue un
    incumplimiento del proveedor o una correccion de un dato mal registrado,
    y en el primer caso hay un reclamo detras.
    """

    motivo = forms.ChoiceField(
        choices=[
            (valor, etiqueta)
            for valor, etiqueta in MotivoCierreGarantia.choices
            # La renovacion no se elige aqui: se produce al registrar la
            # garantia nueva, y ese camino cierra la anterior por su cuenta.
            if valor != MotivoCierreGarantia.RENOVACION
        ],
        label="Motivo",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "id": "motivo_cierre_garantia",
            }
        ),
    )
    detalle = forms.CharField(
        required=False,
        label="Detalle",
        widget=forms.Textarea(
            attrs={
                "class": "formularioCampo-text no-resize",
                "id": "detalle_cierre_garantia",
                "rows": 3,
                "placeholder": "Número de reclamo, acuerdo con el proveedor...",
            }
        ),
    )

    def clean_detalle(self):
        return (self.cleaned_data.get("detalle") or "").strip()

    def clean(self):
        cleaned_data = super().clean()

        # "Otro motivo" sin explicacion no informa de nada: dentro de un ano
        # la fila diria solo "otro" y habria que preguntar a quien la cerro.
        if (
            cleaned_data.get("motivo") == MotivoCierreGarantia.OTRO
            and not cleaned_data.get("detalle")
        ):
            self.add_error("detalle", "Explique el motivo del cierre.")

        return cleaned_data


class SalidaGarantiaForm(forms.Form):
    """Registra que el equipo salio a reparacion.

    No pide la fecha: la pausa se anota el dia que se ejecuta. Se decidio asi
    porque el inventario arranca de cero y no hay historico que reconstruir;
    un campo de fecha solo abriria la puerta a equivocarse al teclearla.
    """

    motivo = forms.CharField(
        label="Motivo",
        widget=forms.Textarea(
            attrs={
                "class": "formularioCampo-text no-resize",
                "rows": 3,
            }
        ),
    )

    def __init__(self, *args, dispositivo=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.dispositivo = dispositivo

    def clean_motivo(self):
        return (self.cleaned_data.get("motivo") or "").strip()


class RetornoGarantiaForm(forms.Form):
    """Cierra la pausa. Los dias fuera se suman aqui al vencimiento.

    Tampoco pide la fecha: el retorno se anota el dia que el equipo vuelve.
    """

    observaciones_retorno = forms.CharField(
        label="Observaciones",
        widget=forms.Textarea(
            attrs={
                "class": "formularioCampo-text no-resize",
                "rows": 3,
            }
        ),
    )

    def __init__(self, *args, pausa=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.pausa = pausa

    def clean_observaciones_retorno(self):
        return (self.cleaned_data.get("observaciones_retorno") or "").strip()


# ---------------------------------------------------------------------------
# Quien puede ser responsable o operario de un mantenimiento
# ---------------------------------------------------------------------------

def usuarios_de_mantenimiento():
    """Los usuarios a los que se les puede asignar una visita o una orden.

    Se resuelve con la misma regla que el permiso: rol de mantenimiento mas
    unidad EQ, o alcance global, o superusuario. Un desplegable con todos los
    usuarios del hospital convertiria asignar una visita en buscar una aguja,
    y -peor- permitiria asignarsela a alguien que no puede abrir el
    calendario, dejando el trabajo en un sitio donde nadie lo ve.

    No se usa el comprobador de permisos usuario por usuario porque aqui hace
    falta un queryset: comprobar uno a uno significaria traer todos los
    usuarios a memoria cada vez que se dibuja el formulario.
    """
    perfiles = PerfilUnidad.objects.filter(
        rol__in=constantes_permisos.EQUIPOS_MANTENIMIENTO_ROLES
    )

    de_la_unidad = perfiles.filter(
        servicio_unidad__nombre_corto_unidad__in=(
            constantes_permisos.EQUIPOS_MANTENIMIENTO_UNIDADES
        )
    ).values_list("usuario_id", flat=True)

    globales = perfiles.filter(alcance=AlcanceUsuario.GLOBAL).values_list(
        "usuario_id", flat=True
    )

    return (
        User.objects.filter(is_active=True)
        .filter(Q(pk__in=de_la_unidad) | Q(pk__in=globales) | Q(is_superuser=True))
        .distinct()
        .order_by("first_name", "last_name", "username")
    )


def ofrecer_responsables(formulario, nombre, personas):
    """Llena un campo de responsable segun cuantas personas haya.

    Con una sola sale ya elegida: un desplegable de un elemento no es una
    eleccion, es un paso de mas. Con dos o mas se deja en blanco, con el
    buscador por nombre encendido, porque aqui no se sabe quien esta de turno.
    Un valor que ya traiga el formulario (el plan que se corrige) manda.
    """
    campo = formulario.fields[nombre]
    campo.queryset = personas
    campo.label_from_instance = _nombre_de_usuario
    candidatos = list(personas[:2])

    if len(candidatos) == 1:
        campo.empty_label = None
        formulario.initial[nombre] = candidatos[0].pk
        return

    campo.empty_label = "Seleccione a la persona"
    if candidatos:
        campo.widget.attrs["data-buscador"] = "personas"
    else:
        campo.help_text = (
            "Esta área todavía no tiene personal de mantenimiento registrado: "
            "avise al administrador del sistema."
        )


def _nombre_de_usuario(usuario):
    """Como se lee un usuario en un desplegable.

    El nombre completo si lo tiene; el usuario si no. Una lista de nombres de
    cuenta -jgarcia, mlopez- obliga a saberse quien es quien de memoria.
    """
    completo = (usuario.get_full_name() or "").strip()
    return completo or usuario.username


def _etiqueta_de_equipo(dispositivo):
    """Como se lee un equipo al agregarlo a la hoja.

    El codigo primero porque es lo que esta pegado en el aparato, y despues
    marca, modelo y serie, que es como se distinguen dos iguales de la misma
    sala.
    """
    partes = [dispositivo.codigo]

    if dispositivo.marca_id:
        partes.append(dispositivo.marca.nombre)

    if dispositivo.modelo_id:
        partes.append(dispositivo.modelo.nombre)

    if dispositivo.numero_serie:
        partes.append(f"s/n {dispositivo.numero_serie}")

    return " - ".join(partes)



# ===========================================================================
# MANTENIMIENTO
# ===========================================================================


class PlanMantenimientoForm(forms.ModelForm):
    """Programa el preventivo de un equipo.

    La frecuencia viene propuesta de su tipo, que es donde se declara el
    criterio, y se puede cambiar aqui si este aparato es una excepcion. La
    pregunta del fin de semana aparece siempre y no solo cuando la fecha cae
    en sabado: lo que se esta preguntando es si esa persona puede trabajar fin
    de semana, no si este dia concreto le toca.
    """

    FRECUENCIA_CHOICES = FRECUENCIA_MANTENIMIENTO_CHOICES

    class Meta:
        model = PlanMantenimiento
        fields = [
            "responsable",
            "frecuencia_meses",
            "fecha_inicio",
            "trabaja_fines_de_semana",
            "observaciones",
        ]
        widgets = {
            "responsable": forms.Select(
                attrs={"class": "formularioCampo-select"},
            ),
            "fecha_inicio": forms.DateInput(
                attrs={"class": "formularioCampo-date", "type": "date"},
                format="%Y-%m-%d",
            ),
            "trabaja_fines_de_semana": forms.CheckboxInput(
                attrs={"class": "formularioCampo-check"},
            ),
            "observaciones": forms.Textarea(
                attrs={
                    "class": "formularioCampo-text no-resize",
                    "rows": 2,
                    "placeholder": "Opcional",
                },
            ),
        }

    def __init__(self, *args, dispositivo=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.dispositivo = dispositivo or getattr(self.instance, "dispositivo", None)

        self.fields["frecuencia_meses"] = forms.TypedChoiceField(
            choices=[("", "Seleccione")] + self.FRECUENCIA_CHOICES,
            coerce=int,
            empty_value=None,
            label="Frecuencia",
            widget=forms.Select(attrs={"class": "formularioCampo-select"}),
            help_text="Propuesta según el tipo de equipo. Cámbiela si este es una excepción.",
        )

        # Solo pueden ser responsables quienes trabajan el mantenimiento. Un
        # desplegable con todos los usuarios del hospital convierte asignar
        # una visita en buscar una aguja, y permite asignarsela a alguien que
        # ni siquiera puede abrir el calendario. Y solo los del area del
        # equipo: el calendario filtra por persona y por area, asi que la
        # visita dada a alguien de otra no la veria nadie.
        personas = usuarios_de_mantenimiento()
        if self.dispositivo is not None and self.dispositivo.area_id:
            del_area = Q(
                pk__in=usuarios_en_areas([self.dispositivo.area.nombre_unidad])
            )
            if self.instance.pk:
                # Quien ya lo lleva sigue saliendo aunque cambiara de area:
                # corregir la fecha no debe cambiar de persona por su cuenta.
                del_area |= Q(pk=self.instance.responsable_id)
            personas = personas.filter(del_area)
        ofrecer_responsables(self, "responsable", personas)

        if self.dispositivo is not None and not self.initial.get("frecuencia_meses"):
            propuesta = self.dispositivo.frecuencia_mantenimiento

            if propuesta:
                self.initial["frecuencia_meses"] = propuesta

        if not self.initial.get("fecha_inicio") and not self.instance.pk:
            self.initial["fecha_inicio"] = timezone.localdate()

    def clean_fecha_inicio(self):
        fecha = self.cleaned_data.get("fecha_inicio")

        # Una primera visita en el pasado dejaria el plan naciendo atrasado y
        # el calendario abriendo con una alerta que nadie provoco.
        if fecha and fecha < timezone.localdate():
            raise forms.ValidationError(
                "La primera visita no puede quedar en el pasado."
            )

        return fecha

    def save(self, commit=True):
        plan = super().save(commit=False)

        if self.dispositivo is not None:
            plan.dispositivo = self.dispositivo

        if commit:
            plan.save()

        return plan


class OrdenTrabajoForm(forms.ModelForm):
    """La cabecera de la hoja de trabajo.

    El tipo se fija al crearla y despues no se cambia: la lista de actividades
    y los equipos ya agregados cuelgan de el, y cambiarlo dejaria la hoja
    diciendo que a un glucometro se le hizo lo de un autoclave.
    """

    class Meta:
        model = OrdenTrabajoMantenimiento
        fields = [
            "tipo",
            "clase",
            "origen",
            "fecha",
            "operario",
            "jefe_servicio",
            "solicitado_por",
            "fecha_solicitud",
            "observaciones",
        ]
        widgets = {
            "tipo": forms.Select(attrs={"class": "formularioCampo-select"}),
            "clase": forms.Select(attrs={"class": "formularioCampo-select"}),
            "origen": forms.Select(attrs={"class": "formularioCampo-select"}),
            "fecha": forms.DateInput(
                attrs={"class": "formularioCampo-date", "type": "date"},
                format="%Y-%m-%d",
            ),
            "operario": forms.Select(attrs={"class": "formularioCampo-select"}),
            "solicitado_por": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "placeholder": "Quién pidió el trabajo",
                    "maxlength": 150,
                },
            ),
            "fecha_solicitud": forms.DateInput(
                attrs={"class": "formularioCampo-date", "type": "date"},
                format="%Y-%m-%d",
            ),
            "observaciones": forms.Textarea(
                attrs={
                    "class": "formularioCampo-text no-resize",
                    "rows": 3,
                    "placeholder": "Opcional",
                },
            ),
        }

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)

        # Los tipos se dibujan completos: son unas decenas y es el campo con
        # el que se empieza la hoja, asi que conviene poder recorrerlo.
        self.fields["tipo"].queryset = TipoDispositivo.objects.filter(
            activo=True
        ).select_related("categoria")
        self.fields["tipo"].empty_label = "Seleccione el tipo de equipo"
        # En la base puede ir vacio, pero solo para un ticket sin equipo.
        self.fields["tipo"].required = True

        # La hoja es del area de quien la abre, y su operario tambien.
        operarios = usuarios_de_mantenimiento()
        areas = areas_del_usuario(usuario) if usuario else ()
        if areas:
            operarios = operarios.filter(pk__in=usuarios_en_areas(areas))
        ofrecer_responsables(self, "operario", operarios)

        # El de empleados sigue el patron del resto del modulo: el queryset
        # nace vacio y Select2 consulta por AJAX. La tabla de empleados es el
        # hospital entero, y dibujarla en cada carga son miles de <option>
        # que el navegador va a tirar de todos modos.
        self.fields["jefe_servicio"] = EmpleadoChoiceField(
            queryset=Empleado.objects.none(),
            required=False,
            label="Jefe de departamento o servicio",
            widget=forms.Select(
                attrs={
                    "class": "formularioCampo-select",
                    "id": "jefe_servicio_orden",
                    "data-placeholder": "Buscar por DNI o nombre",
                },
            ),
            help_text="Opcional: la firma se recoge en papel y puede llegar después.",
        )
        self.fields["jefe_servicio"].empty_label = "Pendiente de firma"

        # Se abre el queryset solo al empleado elegido, para que la validacion
        # lo acepte sin tener que traer la tabla entera.
        elegido = self.data.get("jefe_servicio") or self.initial.get(
            "jefe_servicio"
        )

        if elegido and str(elegido).isdigit():
            filtro = Q(pk=int(elegido))

            if self.is_bound:
                filtro &= Q(estado=EstadoRegistro.ACTIVO)

            self.fields["jefe_servicio"].queryset = Empleado.objects.filter(filtro)
        elif self.instance.pk and self.instance.jefe_servicio_id:
            self.fields["jefe_servicio"].queryset = Empleado.objects.filter(
                pk=self.instance.jefe_servicio_id
            )

        if not self.initial.get("fecha") and not self.instance.pk:
            self.initial["fecha"] = timezone.localdate()

        if self.instance.pk:
            # Ni el tipo ni la clase se cambian con la hoja ya empezada.
            for nombre in ("tipo", "clase"):
                self.fields[nombre].disabled = True

    def clean(self):
        datos = super().clean()

        # La orden en papel exige decir quien la pidio, y la fecha de la
        # solicitud importa ahi: es lo que separa cuanto tardo el taller de
        # cuanto tardo el papel en llegar.
        if datos.get("origen") == OrigenOrdenTrabajo.PAPEL:
            if not (datos.get("solicitado_por") or "").strip():
                self.add_error(
                    "solicitado_por",
                    "Una solicitud en papel necesita el nombre de quien la pidió.",
                )

        return datos


class EquipoEnOrdenForm(forms.ModelForm):
    """Una fila de la hoja: el aparato y las horas que llevo.

    El buscador de equipos se limita al tipo de la orden, porque todos los de
    la hoja comparten la lista de actividades.
    """

    class Meta:
        model = EquipoEnOrdenTrabajo
        fields = ["dispositivo", "ambiente", "hora_inicio", "hora_final", "observaciones"]
        widgets = {
            "ambiente": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "placeholder": "Dónde se atendió",
                    "maxlength": 120,
                },
            ),
            "hora_inicio": forms.TimeInput(
                attrs={"class": "formularioCampo-text", "type": "time"},
                format="%H:%M",
            ),
            "hora_final": forms.TimeInput(
                attrs={"class": "formularioCampo-text", "type": "time"},
                format="%H:%M",
            ),
            "observaciones": forms.TextInput(
                attrs={
                    "class": "formularioCampo-text",
                    "placeholder": "Opcional",
                    "maxlength": 250,
                },
            ),
        }

    def __init__(self, *args, usuario, orden=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.orden = orden or getattr(self.instance, "orden", None)
        self.usuario = usuario

        candidatos = Dispositivo.objects.select_related("tipo", "marca", "modelo")

        # Poner un equipo en la hoja es actuar sobre el: arrastra la orden al
        # listado de su area y escribe un registro de mantenimiento. Solo se
        # ofrecen los del grupo de areas de quien opera.
        self._areas = areas_visibles(usuario)
        candidatos = candidatos.filter(area__nombre_unidad__in=self._areas)

        if self.orden is not None:
            candidatos = candidatos.filter(tipo_id=self.orden.tipo_id)

            # Un equipo ya listado en la hoja no se vuelve a ofrecer: la
            # unicidad lo rechazaria despues con un error que no explica nada.
            ya_estan = self.orden.equipos.values_list("dispositivo_id", flat=True)
            candidatos = candidatos.exclude(pk__in=list(ya_estan))

        # Un equipo dado de baja no se atiende. Aparecer en el desplegable
        # solo permite levantar una orden sobre algo que ya no existe.
        candidatos = candidatos.filter(baja__isnull=True)

        self.fields["dispositivo"].queryset = candidatos
        self.fields["dispositivo"].label_from_instance = _etiqueta_de_equipo
        self.fields["dispositivo"].widget.attrs.update(
            {"class": "formularioCampo-select"}
        )

    def clean_dispositivo(self):
        dispositivo = self.cleaned_data.get("dispositivo")

        # El queryset ya lo impide, pero se comprueba con la misma regla que
        # usan las demas rutas por si el campo cambia de origen algun dia.
        if (
            dispositivo is not None
            and not puede_actuar_sobre_dispositivo(self.usuario, dispositivo)
        ):
            raise forms.ValidationError(
                "Ese equipo es de otra área de mantenimiento."
            )

        return dispositivo

    def save(self, commit=True):
        fila = super().save(commit=False)

        if self.orden is not None:
            fila.orden = self.orden

        # El ambiente se propone desde donde esta el equipo, pero queda
        # escrito en la fila: si manana lo trasladan, la hoja firmada tiene
        # que seguir diciendo donde se atendio.
        if not fila.ambiente and fila.dispositivo_id:
            # activa es una propiedad, no una columna: la asignacion
            # abierta es la que no tiene fecha_fin.
            abierta = (
                fila.dispositivo.asignaciones.filter(fecha_fin__isnull=True)
                .select_related("ubicacion_fisica", "ubicacion")
                .first()
            )
            donde = getattr(abierta, "ubicacion_fisica", None) or getattr(
                abierta, "ubicacion", None
            )

            if donde:
                fila.ambiente = str(donde)[:120]

        if commit:
            fila.save()

        return fila


class ActividadEnOrdenForm(forms.Form):
    """Una linea de lo que se hizo, escrita a mano en el momento.

    Es un Form y no un ModelForm porque lo que llega es texto libre: la
    actividad del catalogo se resuelve despues, y si no existia se crea. Lo
    que el tecnico escribe nunca se rechaza por no estar en una lista.
    """

    nombre = forms.CharField(
        max_length=250,
        label="Actividad realizada",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "placeholder": "Qué se hizo",
                "autocomplete": "off",
                "maxlength": 250,
            },
        ),
    )
    detalle = forms.CharField(
        max_length=250,
        required=False,
        label="Detalle",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "placeholder": "Opcional: qué pieza, qué lectura",
                "maxlength": 250,
            },
        ),
    )

    def clean_nombre(self):
        nombre = (self.cleaned_data.get("nombre") or "").strip()

        if len(normalizar_actividad(nombre)) < 4:
            raise forms.ValidationError(
                "Escriba la actividad completa: así no se entiende después."
            )

        return nombre


class MoverVisitaForm(forms.Form):
    """Cambia la fecha de una visita programada."""

    fecha = forms.DateField(
        label="Nueva fecha",
        widget=forms.DateInput(
            attrs={"class": "formularioCampo-date", "type": "date"},
            format="%Y-%m-%d",
        ),
    )

    def clean_fecha(self):
        fecha = self.cleaned_data.get("fecha")

        # Mover una visita al pasado es registrarla como hecha por la puerta
        # de atras, sin orden de trabajo y sin que conste quien la hizo.
        if fecha and fecha < timezone.localdate():
            raise forms.ValidationError(
                "No se puede programar una visita en el pasado. Si ya se hizo, "
                "regístrela como realizada."
            )

        return fecha


class RealizarVisitaForm(forms.Form):
    """Registra que la visita se hizo, y cuando."""

    fecha_realizada = forms.DateField(
        label="Fecha en que se hizo",
        widget=forms.DateInput(
            attrs={"class": "formularioCampo-date", "type": "date"},
            format="%Y-%m-%d",
        ),
    )
    observaciones = forms.CharField(
        max_length=250,
        required=False,
        widget=forms.TextInput(
            attrs={"class": "formularioCampo-text", "maxlength": 250},
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        if not self.initial.get("fecha_realizada"):
            self.initial["fecha_realizada"] = timezone.localdate()

    def clean_fecha_realizada(self):
        fecha = self.cleaned_data.get("fecha_realizada")

        if fecha and fecha > timezone.localdate():
            raise forms.ValidationError(
                "No se puede registrar como hecho un trabajo que no se ha hecho."
            )

        return fecha


class PedirAyudaForm(forms.Form):
    """La solicitud de ayuda, tal como la ve quien no repara nada.

    Es un formulario suelto y no un ModelForm del ticket porque lo que se
    pregunta no coincide con lo que se guarda: el area y la criticidad del
    ticket no siempre se preguntan, y el turno, el anio y el correlativo no se
    preguntan nunca. El alta la hace `crear_ticket`.

    Tres reglas del diseno viven aqui:

    - El equipo que se puede elegir es solo el que la persona tiene a cargo.
      Esta zona no es un inventario recortado: no hay forma de nombrar desde
      aqui el equipo de otro.
    - El area se pregunta solo cuando no hay equipo registrado. Con equipo
      sale de su categoria, porque quien pide no tiene por que saber quien
      arregla que, y preguntarselo seria dejar que un encargo se rutee mal.
    - La criticidad no aparece. Con equipo se hereda la suya y sin equipo la
      fija quien acepta, que es quien puede juzgar cuanto urge.
    """

    dispositivo = forms.ModelChoiceField(
        queryset=Dispositivo.objects.none(),
        required=False,
        label="Equipo registrado",
        empty_label="No está registrado / no aparece",
        widget=forms.Select(attrs={"class": "formularioCampo-select"}),
    )
    equipo_descrito = forms.CharField(
        max_length=150,
        required=False,
        label="Equipo (escrito)",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "placeholder": "Nombre del equipo, si no está registrado",
                "maxlength": 150,
            },
        ),
    )
    ficha_o_inventario = forms.CharField(
        max_length=60,
        required=False,
        label="Ficha o inventario",
        help_text="Opcional: el número que tenga pegado el equipo.",
        widget=forms.TextInput(
            attrs={"class": "formularioCampo-text", "maxlength": 60},
        ),
    )
    sin_equipo = forms.BooleanField(
        required=False,
        label="No es por un equipo",
        help_text=(
            "Instalaciones, cableado, puertas, ventanas, cielo falso: "
            "trabajo que no pertenece a ningún aparato."
        ),
        widget=forms.CheckboxInput(
            attrs={
                "class": "formularioCampo-check",
                "data-sin-equipo": "1",
            },
        ),
    )
    area_destino = forms.ModelChoiceField(
        queryset=Unidad.objects.none(),
        label="¿A quién le pide ayuda?",
        empty_label="Seleccione el área",
        widget=forms.Select(attrs={"class": "formularioCampo-select"}),
    )
    asignado_a = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="¿Quién le puede ayudar?",
        empty_label="Seleccione a la persona",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select atencion-tecnica__buscador",
                "data-buscador": "personas",
            },
        ),
        help_text="En mantenimiento rotan: si no está, el área puede pasarlo a otra persona.",
    )
    problema = forms.CharField(
        label="¿Qué le pasa al equipo?",
        widget=forms.Textarea(
            attrs={
                "class": "formularioCampo-text no-resize",
                "rows": 4,
                "placeholder": "Describa la falla con sus palabras",
            },
        ),
    )

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)

        self.usuario = usuario
        self.fields["dispositivo"].queryset = equipos_a_cargo_de(usuario)
        self.fields["dispositivo"].label_from_instance = _nombre_de_equipo

        elegido = self._dispositivo_elegido()

        if elegido is not None:
            # Con equipo registrado el area sale de su categoria. El campo no
            # se deja deshabilitado sino fuera: si siguiera en el formulario,
            # un POST a mano podria mandar el encargo al area equivocada.
            del self.fields["area_destino"]
            # Describir a mano un equipo que si existe es contradiccion, y el
            # modelo la rechaza; aqui se quita el campo para no pedir dos
            # veces lo mismo.
            del self.fields["equipo_descrito"]
            area = area_que_atiende(elegido)
        else:
            self.fields["area_destino"].queryset = Unidad.objects.filter(
                nombre_unidad__in=AREAS_DE_MANTENIMIENTO
            ).order_by("nombre_unidad")
            area = self._area_elegida()

        # Un trabajo sin equipo solo lo hay en mantenimiento: cableado,
        # puertas, cielo falso. Soporte tecnologico y biomedico siempre
        # trabajan sobre un aparato, y dejar ahi la casilla solo invita a
        # marcarla por error y a que el encargo llegue sin decir de que es.
        # Con equipo registrado tampoco: ya se nombro el aparato.
        if elegido is not None or area is None or area.nombre_unidad != "MANTENIMIENTO":
            del self.fields["sin_equipo"]

        self.area_destino_efectiva = area

        # La lista de personas depende del area. Sin area todavia elegida se
        # ofrecen las de las tres areas: acotarla a nada obligaria a enviar el
        # formulario una vez solo para descubrir que la lista existe, y hacer
        # llenar dos veces lo mismo es de lo que devuelve a la gente al
        # telefono. Que la persona pertenezca al area elegida lo sigue
        # exigiendo la validacion del campo, que es donde tiene que estar.
        areas = AREAS_DE_MANTENIMIENTO if area is None else [area.nombre_unidad]

        self.fields["asignado_a"].queryset = (
            User.objects.filter(is_active=True, pk__in=usuarios_en_areas(areas))
            .distinct()
            .order_by("first_name", "username")
        )

        self.fields["asignado_a"].label_from_instance = _nombre_de_usuario

        # La advertencia de la rotacion solo tiene sentido donde se rota. En
        # soporte tecnologico y en biomedico la persona no cambia por turno, y
        # dejar el aviso ahi solo siembra la duda de si el encargo llegara.
        if area is None or area.nombre_unidad != "MANTENIMIENTO":
            self.fields["asignado_a"].help_text = ""

        self._resolver_responsable()

        if not self.is_bound:
            self._precargar(elegido)

    def _resolver_responsable(self):
        """Donde hay una sola persona no hay nada que elegir.

        Un desplegable de un solo elemento no es una eleccion: es un paso de
        mas y una forma de equivocarse, porque se puede dejar sin tocar. En
        soporte tecnologico hay una persona y en mantenimiento varias, asi
        que la pantalla no puede decidirlo de antemano: lo decide el area del
        equipo, cada vez.

        El campo no se quita -el servicio necesita a quien va dirigido-, se
        vuelve oculto y la plantilla escribe el nombre como dato. Oculto no
        es lo mismo que confiado: el valor sigue validandose contra el mismo
        queryset de una sola persona, asi que un POST a mano no puede
        dirigir el encargo a otra.
        """
        self.responsable_unico = None
        self.area_sin_personal = False

        candidatos = list(self.fields["asignado_a"].queryset[:2])

        if not candidatos:
            # Nadie tiene perfil en el area. Sin esto, la pantalla ofrece un
            # desplegable vacio que no se puede enviar y no dice por que:
            # quien reporta cree que hizo algo mal y vuelve al telefono, que
            # es justo lo que esta zona existe para evitar.
            self.area_sin_personal = True
            return

        if len(candidatos) != 1:
            return

        self.responsable_unico = candidatos[0]
        self.fields["asignado_a"].widget = forms.HiddenInput()
        self.fields["asignado_a"].help_text = ""

    def _precargar(self, dispositivo):
        """Lo que el sistema ya sabe no se le vuelve a preguntar a nadie.

        Dos precargas, y las dos solo al abrir la pantalla: enviado el
        formulario manda lo enviado, o corregir un dato lo veria reaparecer.

        La ficha sale del inventario porque el equipo ya esta registrado:
        pedirle a quien reporta que vaya a leer la etiqueta pegada al aparato
        es pedirle que copie un dato que esta a un `join` de distancia.

        La persona se marca sola solo cuando el area tiene una sola. Con
        varias no se elige por el sistema a proposito: en mantenimiento rotan
        por turno y aqui no se sabe quien esta de guardia, asi que marcar a
        alguien seria dirigir el encargo a quien quiza no esta.
        """
        if dispositivo is not None and not self.initial.get("ficha_o_inventario"):
            self.initial["ficha_o_inventario"] = (
                dispositivo.inventario_numero_ficha or ""
            )

        if self.initial.get("asignado_a"):
            return

        candidatos = self.fields["asignado_a"].queryset[:2]

        if len(candidatos) == 1:
            self.initial["asignado_a"] = candidatos[0].pk

    def _dispositivo_elegido(self):
        """El equipo que viene en los datos, si es uno de los suyos.

        Se resuelve antes de validar porque de el dependen que campos se
        preguntan. Un id ajeno o inventado se ignora aqui y lo rechaza
        despues la validacion normal del campo.

        Enviado el formulario manda lo enviado y nunca el inicial: la pagina
        se abre con el equipo preseleccionado desde "mis equipos", y si el
        inicial siguiera contando, quien cambie a "no está registrado" veria
        reaparecer el equipo que acaba de descartar.
        """
        valor = self.data.get("dispositivo")

        if not self.is_bound:
            valor = self.initial.get("dispositivo")

        if not str(valor or "").isdigit():
            return None

        return self.fields["dispositivo"].queryset.filter(pk=valor).first()

    def _area_elegida(self):
        valor = self.data.get("area_destino")

        if not self.is_bound:
            valor = self.initial.get("area_destino")

        # Un valor que no es un id se descarta sin consultar: filtrar por una
        # llave primaria no numerica revienta con ValueError, y un POST a mano
        # no debe poder tumbar la pantalla.
        if not str(valor or "").isdigit():
            return None

        return self.fields["area_destino"].queryset.filter(pk=valor).first()

    def clean_equipo_descrito(self):
        return (self.cleaned_data.get("equipo_descrito") or "").strip()

    def clean(self):
        datos = super().clean()
        dispositivo = datos.get("dispositivo")

        sin_equipo = datos.get("sin_equipo", False)

        if sin_equipo and datos.get("equipo_descrito"):
            # Marcar que no hay equipo y escribir uno a la vez deja al
            # reporte sin saber en que columna va el encargo.
            self.add_error(
                "equipo_descrito",
                "Marcó que no es por un equipo: deje este campo vacío.",
            )
        elif not sin_equipo and dispositivo is None and not datos.get(
            "equipo_descrito"
        ):
            self.add_error(
                "equipo_descrito",
                "Escriba el nombre del equipo si no está registrado.",
            )

        # Con la categoria sin clasificar no hay area a donde mandarlo, y la
        # lista de personas queda vacia: culpar a quien pide de no elegir a
        # nadie seria pedirle que arregle algo que no esta en su mano. Se dice
        # la causa real, como en el alta sin responsables del area.
        if dispositivo is not None and self.area_destino_efectiva is None:
            self.add_error(
                None,
                MENSAJE_CATEGORIA_SIN_AREA,
            )

        if self.area_sin_personal:
            self.add_error(None, self.mensaje_area_sin_personal())

        # El boton de "mis equipos" ya sale bloqueado, pero eso es
        # presentacion: a esta pantalla se llega tambien por la URL con el
        # equipo en la direccion, y dos encargos por la misma averia son dos
        # turnos en la cola y dos salidas del tecnico.
        if dispositivo is not None and dispositivo.pk in self._abiertos():
            self.add_error(
                "dispositivo",
                "Ese equipo ya tiene una solicitud en curso. Puede seguirla "
                "en «Mis solicitudes»; no hace falta pedirla otra vez.",
            )

        return datos

    def _abiertos(self):
        if not hasattr(self, "_cache_abiertos"):
            self._cache_abiertos = equipos_con_encargo_abierto(self.usuario)

        return self._cache_abiertos

    def mensaje_area_sin_personal(self):
        """Lo que se le dice a quien no puede elegir porque no hay a quien.

        Se nombra el area y se dice a donde ir, porque culpar a quien pide de
        no elegir a nadie seria pedirle que arregle algo que no esta en su
        mano. Misma regla que la categoria sin area responsable.
        """
        area = self.area_destino_efectiva

        return (
            "El área %s todavía no tiene personal registrado en el sistema, "
            "así que no hay a quién dirigir la solicitud. Avise al "
            "administrador del sistema para que le asigne el perfil de esa "
            "área a su personal."
            % (area.nombre_unidad if area else "que atiende este equipo")
        )


def _nombre_de_equipo(dispositivo):
    """Como se lee un equipo para quien no trabaja en el inventario.

    Tipo, marca y modelo, que es por lo que la gente reconoce su aparato. El
    numero de serie y la ficha no se ponen aqui a proposito: el desplegable es
    para elegir, no para consultar el inventario.
    """
    partes = [dispositivo.tipo.nombre, dispositivo.marca.nombre]

    if dispositivo.modelo_id:
        partes.append(dispositivo.modelo.nombre)

    return " - ".join(partes)


class AceptarTicketForm(forms.Form):
    """Lo que se pregunta al tomar un encargo: la criticidad y a que hoja va.

    Dos campos y ninguno obligatorio por defecto. La criticidad solo aparece
    cuando el encargo no la trae -el equipo registrado la hereda del
    inventario- y entonces es obligatoria: sin ella no hay forma de ordenar
    la cola, y quien acepta es quien puede juzgar cuanto urge.

    La orden se ofrece entre las abiertas del mismo tipo de equipo, y no solo
    entre las propuestas como misma salida: el sistema propone y el tecnico
    decide, porque es quien sabe si de verdad fue un solo viaje. De otro tipo
    no se ofrece ninguna: una hoja no mezcla tipos.
    """

    criticidad = forms.TypedChoiceField(
        choices=CriticidadDispositivo.choices,
        coerce=int,
        label="Criticidad",
        help_text="La fija quien acepta: es quien puede juzgar cuánto urge.",
        widget=forms.Select(attrs={"class": "formularioCampo-select"}),
    )
    orden = forms.ModelChoiceField(
        queryset=OrdenTrabajoMantenimiento.objects.none(),
        required=False,
        label="Orden de trabajo",
        empty_label="Abrir una orden nueva",
        widget=forms.Select(attrs={"class": "formularioCampo-select"}),
        help_text="Si fue la misma salida, se engancha a la hoja ya abierta.",
    )

    def __init__(self, *args, ticket=None, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)

        self.ticket = ticket
        self.usuario = usuario

        if ticket is not None and ticket.criticidad is not None:
            # Ya la tiene: preguntarla de nuevo seria invitar a cambiarla sin
            # motivo, y el campo fuera (no deshabilitado) impide que un POST
            # a mano la reescriba.
            del self.fields["criticidad"]

        if ticket is None or ticket.dispositivo_id is None:
            # Sin equipo registrado no hay tipo, y sin tipo no hay hoja a la
            # que enganchar: primero hay que darlo de alta.
            del self.fields["orden"]
            self.propuestas = []
            return

        self.propuestas = list(ordenes_enganchables(ticket))
        propuestas = {orden.pk for orden in self.propuestas}

        self.fields["orden"].queryset = (
            OrdenTrabajoMantenimiento.objects.filter(
                estado=EstadoOrdenTrabajo.ABIERTA,
                tipo_id=ticket.dispositivo.tipo_id,
                area_id=ticket.area_destino_id,
            )
            .select_related("tipo", "area")
            .order_by("-id")
        )
        self.fields["orden"].label_from_instance = (
            lambda orden: _nombre_de_orden(orden, orden.pk in propuestas)
        )


class ReasignarTicketForm(forms.Form):
    """A quien se le pasa el encargo, y por que.

    Es la valvula del diseno y no un extra: en mantenimiento rotan por turno
    y el sistema no sabe quien esta de guardia, asi que el encargo no puede
    quedarse en manos de quien no esta. Por eso se ofrece a cualquiera de las
    tres areas y no solo a las del area destino: el destino sale de lo que el
    equipo ES y no de lo que se averio, y la fuente quemada de una
    computadora llega a soporte aunque la arregle mantenimiento.

    Quien ya lo tiene queda fuera de la lista: reasignarselo a si mismo no
    mueve nada y deja una linea de bitacora que no dice nada.

    El motivo es opcional. Exigirlo convertiria el traspaso en un tramite, y
    lo que no puede pasar es que no se traspase.
    """

    asignado_a = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="¿A quién se le pasa?",
        empty_label="Seleccione a la persona",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "data-buscador": "personas",
            }
        ),
        help_text="Puede ser de otra área: el área que atiende se va con la persona.",
    )
    motivo = forms.CharField(
        required=False,
        label="Motivo",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "placeholder": "Por ejemplo: no está en el turno",
                "maxlength": 250,
            },
        ),
    )

    def __init__(self, *args, ticket=None, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)

        self.ticket = ticket
        self.usuario = usuario

        personas = User.objects.filter(
            is_active=True,
            pk__in=usuarios_en_areas(AREAS_DE_MANTENIMIENTO),
        )

        if ticket is not None and ticket.asignado_a_id:
            personas = personas.exclude(pk=ticket.asignado_a_id)

        self.fields["asignado_a"].queryset = personas.distinct().order_by(
            "first_name", "username"
        )
        self.fields["asignado_a"].label_from_instance = _nombre_de_usuario


def _nombre_de_orden(orden, es_de_la_misma_salida):
    """Como se lee una hoja en el desplegable, marcando la de la misma salida."""
    texto = f"{orden.numero_orden} · {orden.tipo_nombre} · {orden.fecha:%d/%m/%Y}"

    if es_de_la_misma_salida:
        texto = f"{texto} · misma salida"

    return texto


def _nombre_de_equipo_del_inventario(dispositivo):
    """Como se lee un equipo para quien lo busca entre todos los del hospital.

    A diferencia de `_nombre_de_equipo`, aqui hay que distinguir un aparato de
    otro igual: se agrega la ficha o la serie que tenga.
    """
    marca = (
        dispositivo.inventario_numero_ficha
        or dispositivo.inventario_bienes_nacionales
        or dispositivo.numero_serie
    )
    nombre = _nombre_de_equipo(dispositivo)
    return f"{nombre} ({marca})" if marca else nombre


class TicketDePapelForm(forms.Form):
    """El papel que llego al mostrador, tal como lo digita quien lo recibe.

    Es la otra cara de `PedirAyudaForm`: ahi quien pide se ve a si mismo y
    aqui no esta, asi que se pregunta lo que el usuario no puede dar -su
    nombre, la fecha del papel y quien lo hara-. El equipo ya no se limita a
    los que alguien tiene a cargo: quien digita puede nombrar cualquiera del
    inventario no dado de baja, o describirlo si no esta registrado.

    La persona se ofrece de las tres areas, pero con equipo registrado debe
    ser del area que lo atiende: es la misma regla del pedido digital, donde
    el encargo nunca nace en una cola y en manos de alguien de otra. Si hace
    falta cruzar de area, para eso esta la reasignacion. Sin equipo el area
    sale de la persona elegida, asi que no se pregunta.

    La categoria sin area responsable se dice aqui como error del formulario:
    el servicio tambien la rechaza, pero que llegue hasta alla seria mostrar
    una pantalla de error por algo que la persona puede corregir avisando.
    """

    solicitado_por = forms.CharField(
        max_length=150,
        label="Nombre de quien lo pidió",
        help_text="Como está escrito en el papel, o quien llamó.",
        widget=forms.TextInput(
            attrs={"class": "formularioCampo-text", "maxlength": 150},
        ),
    )
    fecha_solicitud = forms.DateField(
        label="Fecha en que se pidió",
        help_text="La del papel, no la de hoy si esperó.",
        widget=forms.DateInput(
            attrs={"class": "formularioCampo-text", "type": "date"},
            format="%Y-%m-%d",
        ),
    )
    dispositivo = forms.ModelChoiceField(
        queryset=Dispositivo.objects.none(),
        required=False,
        label="Equipo registrado",
        empty_label="No está registrado / no aparece",
        widget=forms.Select(attrs={"class": "formularioCampo-select"}),
    )
    equipo_descrito = forms.CharField(
        max_length=150,
        required=False,
        label="Equipo (escrito)",
        widget=forms.TextInput(
            attrs={
                "class": "formularioCampo-text",
                "placeholder": "Nombre del equipo, si no está registrado",
                "maxlength": 150,
            },
        ),
    )
    ficha_o_inventario = forms.CharField(
        max_length=60,
        required=False,
        label="Ficha o inventario",
        widget=forms.TextInput(
            attrs={"class": "formularioCampo-text", "maxlength": 60},
        ),
    )
    asignado_a = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="¿Quién lo va a atender?",
        empty_label="Seleccione a la persona",
        widget=forms.Select(
            attrs={
                "class": "formularioCampo-select",
                "data-buscador": "personas",
            }
        ),
    )
    problema = forms.CharField(
        label="¿Qué le pasa al equipo?",
        widget=forms.Textarea(
            attrs={"class": "formularioCampo-text no-resize", "rows": 4},
        ),
    )

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)

        self.usuario = usuario
        self.fields["fecha_solicitud"].initial = timezone.localdate
        self.fields["fecha_solicitud"].widget.attrs["max"] = (
            timezone.localdate().isoformat()
        )

        self.fields["dispositivo"].queryset = (
            Dispositivo.objects.exclude(estado=EstadoDispositivo.DADO_DE_BAJA)
            .select_related("tipo", "marca", "modelo")
            .order_by("tipo__nombre", "marca__nombre", "id")
        )
        self.fields["dispositivo"].label_from_instance = _nombre_de_equipo_del_inventario

        self.fields["asignado_a"].queryset = (
            User.objects.filter(
                is_active=True, pk__in=usuarios_en_areas(AREAS_DE_MANTENIMIENTO)
            )
            .distinct()
            .order_by("first_name", "username")
        )
        self.fields["asignado_a"].label_from_instance = _nombre_de_usuario

    def personas_por_area(self):
        """Quien atiende cada area y que area atiende cada equipo.

        La pantalla lo usa para que, elegido el equipo, la lista de personas
        quede en las de su area, y salga ya elegida si es una sola. La regla
        se sigue exigiendo en `clean`: esto solo ahorra buscar.
        """
        ofrecidas = set(
            self.fields["asignado_a"].queryset.values_list("pk", flat=True)
        )
        return {
            "areas": {
                str(unidad.pk): sorted(
                    ofrecidas & usuarios_en_areas([unidad.nombre_unidad])
                )
                for unidad in Unidad.objects.filter(
                    nombre_unidad__in=AREAS_DE_MANTENIMIENTO
                )
            },
            "equipos": {
                str(equipo): area
                for equipo, area in self.fields["dispositivo"].queryset.values_list(
                    "pk", "tipo__categoria__area_responsable_id"
                )
            },
        }

    def clean_solicitado_por(self):
        return (self.cleaned_data.get("solicitado_por") or "").strip()

    def clean_equipo_descrito(self):
        return (self.cleaned_data.get("equipo_descrito") or "").strip()

    def clean_fecha_solicitud(self):
        fecha = self.cleaned_data["fecha_solicitud"]

        if fecha > timezone.localdate():
            raise forms.ValidationError(
                "La fecha de la solicitud no puede ser futura."
            )

        return fecha

    def clean(self):
        datos = super().clean()
        dispositivo = datos.get("dispositivo")
        asignado = datos.get("asignado_a")

        if dispositivo is None:
            if not datos.get("equipo_descrito"):
                self.add_error(
                    "equipo_descrito",
                    "Escriba el nombre del equipo si no está registrado.",
                )
            return datos

        if datos.get("equipo_descrito"):
            self.add_error(
                "equipo_descrito",
                "El equipo ya está registrado: no se describe a mano.",
            )

        area = area_que_atiende(dispositivo)

        if area is None:
            self.add_error(
                None,
                MENSAJE_CATEGORIA_SIN_AREA,
            )
        elif (
            asignado is not None
            and asignado.pk not in usuarios_en_areas([area.nombre_unidad])
        ):
            self.add_error(
                "asignado_a",
                f"Ese equipo lo atiende {area.nombre_unidad}: elija a alguien de "
                "esa área. Si hace falta, el área puede pasarlo después.",
            )

        return datos

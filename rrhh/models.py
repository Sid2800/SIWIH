from django.db import models
from core.constants.choices_constants import EstadoRegistro, TipoPersonalNoClinico,TipoAusencia
from core.constants.domain_constants import EstadoTemporalPeriodo
from django.core.exceptions import ValidationError
from django.contrib.auth.models import User
from paciente.models import Paciente
from servicio.models import Unidad as ServicioUnidad
from clinico.models import Tipo_personal_salud, Especialidad
from core.utils.utilidades_textos import formatear_nombre_completo
from datetime import datetime, date

class Empleado(models.Model):
    dni = models.CharField(max_length=50, unique=True, db_index=True)
    primer_nombre = models.CharField(max_length=100)
    segundo_nombre = models.CharField(max_length=100, blank=True, null=True)
    primer_apellido = models.CharField(max_length=100)
    segundo_apellido = models.CharField(max_length=100, blank=True, null=True)
    telefono = models.CharField(max_length=20, null=True, blank=True)
    correo = models.EmailField(max_length=150, null=True, blank=True)
    estado = models.SmallIntegerField(
        choices=EstadoRegistro.choices,
        default=EstadoRegistro.ACTIVO
    )
    fecha_creado = models.DateTimeField(auto_now_add=True)
    creado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='empleados_creados'
    )
    fecha_modificado = models.DateTimeField(auto_now=True)
    modificado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='empleados_modificados'
    )
    paciente_ref = models.OneToOneField(
        Paciente,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="empleado"
    )
    usuario = models.OneToOneField(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="empleado"
    )

    def __str__(self):
        return f"{self.primer_nombre} {self.primer_apellido}"
    
    
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

        if self.usuario:
            self.usuario.first_name = self.primer_nombre or ""
            self.usuario.last_name = self.primer_apellido or ""
            self.usuario.save(update_fields=["first_name", "last_name"])

    @property
    def nombre_completo(self):
        return formatear_nombre_completo(self.primer_nombre,self.segundo_nombre,self.primer_apellido,self.segundo_apellido)

    class Meta:
        indexes = [
            models.Index(fields=["primer_apellido"]),
            models.Index(fields=["dni"]),
        ]

class PersonalSalud(models.Model):
    empleado = models.OneToOneField(
        Empleado,
        on_delete=models.PROTECT,
        related_name="personal_salud_empleado"
    )
    puede_agendar_citas = models.BooleanField(
        default=False,
        db_index=True
    )
    puede_operar = models.BooleanField(
        default=False,
        db_index=True
    )
    tipo_personal_salud = models.ForeignKey(
        Tipo_personal_salud,
        on_delete=models.PROTECT,
        related_name="personal_salud_tipo"
    )
    especialidad = models.ForeignKey(
        Especialidad,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="personal_salud_especialidad"
    )
    servicio_unidad = models.ForeignKey(
        ServicioUnidad,
        on_delete=models.PROTECT,
        related_name="personal_salud_unidad"
    )
    fecha_creado = models.DateTimeField(auto_now_add=True)
    creado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='personal_salud_creados'
    )
    fecha_modificado = models.DateTimeField(auto_now=True)
    modificado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='personal_salud_modificados'
    )
    estado = models.SmallIntegerField(
        choices=EstadoRegistro.choices,
        default=EstadoRegistro.ACTIVO
    )

    def __str__(self):
        return str(self.empleado)

    @property
    def especialidad_nombre(self):
        return self.especialidad.nombre_especialidad if self.especialidad else ""

    

    class Meta:
        indexes = [
            models.Index(fields=["puede_agendar_citas"]),
            models.Index(fields=["puede_operar"]),
        ]

class PersonalNoClinico(models.Model):
    empleado = models.OneToOneField(
        Empleado,
        on_delete=models.PROTECT,
        related_name="personal_no_clinico"
    )
    tipo = models.PositiveSmallIntegerField(
        choices=TipoPersonalNoClinico.choices,
        default=TipoPersonalNoClinico.ADMINISTRATIVO
    )
    servicio_unidad = models.ForeignKey(
        ServicioUnidad,
        on_delete=models.PROTECT,
        related_name="personal_no_clinico"
    )
    fecha_creado = models.DateTimeField(auto_now_add=True)
    creado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='personal_no_clinico_creados'
    )
    fecha_modificado = models.DateTimeField(auto_now=True)
    modificado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='personal_no_clinico_modificados'
    )

    def __str__(self):
        return str(self.empleado)
    
class Jornada_laboral(models.Model):
    nombre_jornada_laboral = models.CharField(max_length=100, unique=True, verbose_name="Nombre de la jornada")
    hora_inicio = models.TimeField()
    hora_fin = models.TimeField()
    estado = models.SmallIntegerField(
        choices=EstadoRegistro.choices,
        default=EstadoRegistro.ACTIVO
    )

    @property
    def duracion_minutos(self):

        fecha_base = date.today()
        hora_inicio = datetime.combine( fecha_base, self.hora_inicio )
        hora_fin = datetime.combine( fecha_base, self.hora_fin )
        diferencia = hora_fin - hora_inicio

        return int(
            diferencia.total_seconds() / 60
        )

    def clean(self):
        if self.hora_inicio >= self.hora_fin:
            raise ValidationError("La hora de inicio debe ser menor que la hora de fin.")
        
    def __str__(self):
        return f"{self.nombre_jornada_laboral} ({self.hora_inicio.strftime('%H:%M')} - {self.hora_fin.strftime('%H:%M')})"
    

    class Meta:
        verbose_name = "Jornada Laboral"
        verbose_name_plural = "Jornadas Laborales"
        ordering = ['nombre_jornada_laboral']



class FeriadoNacional(models.Model):
    nombre_feriado_nacional= models.CharField(max_length=150, verbose_name="Nombre del feriado nacional")
    fecha_inicio = models.DateField(verbose_name="Fecha inicial")
    fecha_fin = models.DateField(verbose_name="Fecha final")
    observaciones = models.TextField(null=True,blank=True, verbose_name="Observaciones")
    estado = models.SmallIntegerField(
        choices=EstadoRegistro.choices,
        default=EstadoRegistro.ACTIVO
    )
    fecha_creado = models.DateTimeField(
        auto_now_add=True
    )
    creado_por = models.ForeignKey(User, on_delete=models.PROTECT, related_name="feriados_nacionales_creados")
    fecha_modificado = models.DateTimeField(auto_now=True)
    modificado_por = models.ForeignKey(User, on_delete=models.PROTECT,related_name="feriados_nacionales_modificados")

    class Meta:
        verbose_name = "Feriado nacional"
        verbose_name_plural = "Feriados nacionales"
        ordering = ["-fecha_inicio"]
        indexes = [
            models.Index(fields=["estado"]),
            models.Index(fields=["fecha_inicio", "fecha_fin"]),
        ]

    def __str__(self):
        return f"{self.nombre_feriado_nacional} ({self.fecha_inicio} - {self.fecha_fin})"

class Ausencia(models.Model):
    personal_salud = models.ForeignKey(PersonalSalud, on_delete=models.PROTECT, related_name="ausencias")
    feriado_nacional = models.ForeignKey(FeriadoNacional, on_delete=models.PROTECT, related_name="ausencias", null=True,blank=True)
    fecha_inicio = models.DateField(verbose_name="Fecha inicio")
    fecha_fin = models.DateField(verbose_name="Fecha Fin")
    tipo = models.SmallIntegerField(choices=TipoAusencia.choices)
    observaciones = models.TextField(null=True, blank=True)
    estado = models.SmallIntegerField(
        choices=EstadoRegistro.choices,
        default=EstadoRegistro.ACTIVO
    )
    fecha_creado = models.DateTimeField(verbose_name="Fecha Creado", auto_now_add=True)
    creado_por = models.ForeignKey(User, on_delete=models.PROTECT, related_name='ausencias_creadas', null=True, blank=True)
    fecha_modificado = models.DateTimeField(verbose_name="Fecha Editado", auto_now=True )
    modificado_por = models.ForeignKey(User, on_delete=models.PROTECT, related_name='ausencias_modificadas', null=True, blank=True )


    @property
    def estado_temporal(self):
        hoy = date.today()

        if hoy < self.fecha_inicio:
            return EstadoTemporalPeriodo.FUTURO.value
        elif self.fecha_inicio <= hoy <= self.fecha_fin:
            return EstadoTemporalPeriodo.EN_EJECUCION.value
        else:
            return  EstadoTemporalPeriodo.FINALIZADO.value

    
    class Meta:
        verbose_name = "Ausencia"
        verbose_name_plural = "Ausencias"
        ordering = ["-fecha_inicio"]

        indexes = [
            models.Index(fields=["estado"]),
            models.Index(fields=["personal_salud"]),
            models.Index(fields=["fecha_inicio", "fecha_fin"]),
        ]

    def __str__(self):
        return (
            f"{self.personal_salud} "
            f"{self.fecha_inicio} - {self.fecha_fin}"
        )



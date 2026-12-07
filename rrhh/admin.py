from django.contrib import admin
from .models import Empleado, PersonalSalud, PersonalNoClinico, Jornada_laboral, Ausencia, FeriadoNacional


class EmpleadoAdmin(admin.ModelAdmin):
    list_display = ('dni', 'nombre_completo', 'telefono', 'correo', 'estado')
    list_filter = ('estado',)
    search_fields = ('dni', 'primer_nombre', 'primer_apellido', 'usuario__username')
    autocomplete_fields = ['paciente_ref', 'usuario']
    readonly_fields = ('fecha_creado', 'creado_por', 'fecha_modificado', 'modificado_por') 

    def nombre_completo(self, obj):
        return f"{obj.primer_nombre} {obj.primer_apellido}"
    nombre_completo.short_description = "Nombre"


    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.creado_por = request.user
        obj.modificado_por = request.user
        super().save_model(request, obj, form, change)



class PersonalSaludAdmin(admin.ModelAdmin):
    list_display = (
        'empleado_nombre',
        'tipo_personal',
        'servicio_unidad_nombre',
        'puede_agendar_citas'
    )

    list_filter = (
        'tipo_personal_salud',
        'servicio_unidad__nombre_unidad',
        'puede_agendar_citas'
    )

    search_fields = (
        'empleado__primer_nombre',
        'empleado__primer_apellido',
        'empleado__dni',
        'servicio_unidad__nombre_unidad'
    )

    readonly_fields = (
        'fecha_creado',
        'creado_por',
        'fecha_modificado',
        'modificado_por'
    )
    


    autocomplete_fields = (
        'empleado',
        'servicio_unidad',
    )

    def empleado_nombre(self, obj):
        return obj.empleado.nombre_completo
    empleado_nombre.short_description = "Empleado"

    def tipo_personal(self, obj):
        return obj.tipo_personal_salud.nombre_tipo_personal
    tipo_personal.short_description = "Tipo"

    def servicio_unidad_nombre(self, obj):
        return obj.servicio_unidad.nombre_unidad if obj.servicio_unidad else ""
    servicio_unidad_nombre.short_description = "Unidad"


    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.creado_por = request.user
        obj.modificado_por = request.user
        super().save_model(request, obj, form, change)



class PersonalNoClinicoAdmin(admin.ModelAdmin):
    list_display = (
        'empleado_nombre',
        'tipo_display',
        'servicio_unidad_nombre'
    )

    list_filter = (
        'tipo',
        'servicio_unidad__nombre_unidad'
    )

    search_fields = (
        'empleado__primer_nombre',
        'empleado__primer_apellido',
        'empleado__dni',
        'servicio_unidad__nombre_unidad'
    )

    autocomplete_fields = (
        'empleado',
        'servicio_unidad',
        'creado_por',
        'modificado_por',
    )

    def empleado_nombre(self, obj):
        return obj.empleado.nombre_completo
    empleado_nombre.short_description = "Empleado"

    def tipo_display(self, obj):
        return obj.get_tipo_display()
    tipo_display.short_description = "Tipo"

    def servicio_unidad_nombre(self, obj):
        return obj.servicio_unidad.nombre_unidad if obj.servicio_unidad else ""
    servicio_unidad_nombre.short_description = "Unidad"




class JornadaLaboralAdmin(admin.ModelAdmin):
    list_display = ('nombre_jornada_laboral', 'hora_inicio', 'hora_fin', 'estado')
    search_fields = ('nombre_jornada_laboral',)
    list_filter = ('estado',)


    ordering = ('nombre_jornada_laboral',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)



class AusenciaAdmin(admin.ModelAdmin):

    list_display = (
        'id',
        'personal_salud',
        'fecha_inicio',
        'fecha_fin',
        'tipo',
        'estado',
    )

    list_filter = (
        'tipo',
        'estado',
        'fecha_inicio',
        'fecha_fin',
    )

    search_fields = (
        'personal_salud__empleado__primer_nombre',
        'personal_salud__empleado__primer_apellido',
        'personal_salud__especialidad__nombre_especialidad',
        'observaciones',
    )

    autocomplete_fields = (
        'personal_salud',
        'creado_por',
        'modificado_por',
    )

    readonly_fields = (
        'fecha_creado',
        'creado_por',
        'fecha_modificado',
        'modificado_por',
    )

    ordering = (
        '-fecha_inicio',
    )

    def get_queryset(self, request):

        queryset = super().get_queryset(request)

        return queryset.select_related(
            'personal_salud',
            'personal_salud__empleado',
            'personal_salud__especialidad',
            'creado_por',
            'modificado_por',
        )

    def save_model(self, request, obj, form, change):

        if not obj.pk:
            obj.creado_por = request.user

        obj.modificado_por = request.user

        super().save_model(
            request,
            obj,
            form,
            change
        )



class FeriadoNacionalAdmin(admin.ModelAdmin):

    list_display = (
        'nombre_feriado_nacional',
        'fecha_inicio',
        'fecha_fin',
        'estado',
        'fecha_creado',
    )

    list_filter = (
        'estado',
        'fecha_inicio',
        'fecha_fin',
    )

    search_fields = (
        'nombre_feriado_nacional',
        'observaciones',
    )

    ordering = (
        '-fecha_inicio',
        'nombre_feriado_nacional',
    )

    readonly_fields = (
        'nombre_feriado_nacional',
        'fecha_inicio',
        'fecha_fin',
        'observaciones',
        'estado',
        'fecha_creado',
        'creado_por',
        'fecha_modificado',
        'modificado_por',
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'creado_por',
            'modificado_por',
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False



admin.site.register(Empleado, EmpleadoAdmin)
admin.site.register(PersonalSalud, PersonalSaludAdmin)
admin.site.register(PersonalNoClinico, PersonalNoClinicoAdmin)
admin.site.register(Jornada_laboral, JornadaLaboralAdmin)
admin.site.register(Ausencia, AusenciaAdmin)
admin.site.register(FeriadoNacional, FeriadoNacionalAdmin)

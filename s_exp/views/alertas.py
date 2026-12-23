"""
alertas.py - APIs de notificaciones en tiempo real (polling) y alertas de usuario.

Parte del paquete s_exp.views (antes views.py monolitico).
"""



from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_GET
from django.views.decorators.csrf import csrf_protect


from expediente.services.parametros import entero
from s_exp.models import (
    SolicitudPrestamo, Prestamo, LogHistorico,
    EstadoSolicitud, EstadoPrestamo, TipoAccionLog,
)


from .comunes import _leer_cuerpo


from core.utils.utilidades_logging import log_info, log_warning, log_error
from core.constants.domain_constants import LogApp


# ============================================
# APIs - Alertas
# ============================================

@require_GET
def changes_check_api(request):
    """
    Endpoint ULTRA LIGERO usado por el polling inteligente del frontend.

    Devuelve los timestamps del último cambio en cada sección del módulo s_exp.
    El frontend compara estos timestamps con los últimos vistos y solo
    recarga las tablas si hubo un cambio real (preserva el estado de UI
    como tarjetas expandidas, scroll, etc).

    Es deliberadamente ligero: solo hace agregaciones MAX(timestamp) sin
    devolver datos grandes. Se llama cada 3-5s pero su carga es mínima.
    """
    # Validación de seguridad: solo usuarios autenticados (sin sesión = sin polling)
    if not request.user.is_authenticated:
        return JsonResponse({"error": "No autenticado"}, status=401)

    from django.db.models import Max
    from s_exp.models import LogHistorico, SolicitudPrestamo, Prestamo, Devolucion

    # GRANULARIDAD POR TIPO DE ACCIÓN:
    # Cada sección (pantalla del admin) solo se notifica de los eventos que
    # le incumben directamente. Esto evita que el admin reciba un banner en
    # "Gestión Solicitudes" cuando lo que cambió es una devolución, etc.
    user = request.user

    # ----- Eventos por sección (vía LogHistorico) -----
    # Gestión Solicitudes (admin) → nuevas solicitudes creadas por usuarios
    gestion_acciones = ['SOLICITUD_CREADA']

    # Control de Devoluciones (admin) → usuario pide devolver expedientes
    devoluciones_acciones = ['SOLICITUD_DEVOLUCION_INICIADA']

    # Monitoreo Préstamos (admin) → préstamos entregados/devueltos por OTROS admins
    # (no tiene un tipo de log "de usuario", solo cambios de estado por admins)
    monitoreo_acciones = ['PRESTAMO_ENTREGADO', 'DEVOLUCION_PROCESADA']

    # Mis Solicitudes (usuario) → cualquier cambio en sus propias solicitudes
    # hecho por un admin (aprobada, lista, etc).
    mis_solic_acciones = [
        'SOLICITUD_APROBADA', 'SOLICITUD_RECHAZADA', 'SOLICITUD_LISTA',
        'PRESTAMO_ENTREGADO', 'DEVOLUCION_PROCESADA',
    ]

    def _max_log(acciones, excluir_self=True):
        """MAX(timestamp) de logs filtrados por tipo. Opcional: excluir al user actual.

        'acciones' son CÓDIGOS de texto y la FK accion guarda un id entero, así
        que se traducen con ids_de() (cacheado) y se filtra por accion_id__in.
        Filtrar por accion__codigo__in obligaría a un JOIN contra el catálogo y a
        comparar texto en cada fila."""
        qs = LogHistorico.objects.filter(accion_id__in=TipoAccionLog.ids_de(acciones))
        if excluir_self:
            qs = qs.exclude(usuario=user)
        return qs.aggregate(ts=Max('timestamp'))['ts']

    # Gestión y Devoluciones: NO excluir al usuario (acciones de "usuario"
    # siempre deben notificar al admin, incluso si admin = solicitante en pruebas).
    gestion_ts = _max_log(gestion_acciones, excluir_self=False)
    devoluciones_ts = _max_log(devoluciones_acciones, excluir_self=False)

    # Monitoreo: SÍ excluir al usuario (acciones admin no deben auto-notificarse)
    monitoreo_ts = _max_log(monitoreo_acciones, excluir_self=True)

    # Mis Solicitudes: estos son cambios sobre las solicitudes del usuario.
    # No excluir nada (necesita ver TODO cambio que afecte sus solicitudes).
    mis_solic_ts = _max_log(mis_solic_acciones, excluir_self=False)

    # Global: cualquier log (excluyendo los del propio usuario para no spam)
    global_ts = LogHistorico.objects.exclude(usuario=user).aggregate(ts=Max('timestamp'))['ts']

    def _iso(dt):
        return dt.isoformat() if dt else ''

    return JsonResponse({
        # Fallback general (para Dashboard / Reportes)
        'global': _iso(global_ts),

        # Cada sección solo recibe sus eventos específicos:
        'solicitudes': _iso(gestion_ts),       # Gestión Solicitudes (admin)
        'mis_solicitudes': _iso(mis_solic_ts), # Mis Solicitudes (usuario)
        'prestamos': _iso(monitoreo_ts),       # Monitoreo
        'devoluciones': _iso(devoluciones_ts), # Control de Devoluciones
    })


@require_GET
def alertas_usuario_api(request):
    """Retorna alertas para el usuario actual."""
    if not request.user.is_authenticated:
        return JsonResponse({"alertas": []})

    try:
        alertas = []

        # Alertas para solicitantes: préstamos a punto de vencer
        prestamos_usuario = Prestamo.objects.filter(
            solicitud__usuario=request.user,
            estado_id=EstadoPrestamo.id_de('Entregado')
        )

        for p in prestamos_usuario:
            if p.esta_vencido:
                alertas.append({
                    "tipo": "danger",
                    "titulo": "Préstamo Vencido",
                    "mensaje": f"El préstamo #{p.id} ha superado el límite de tiempo. Devuelva los expedientes de inmediato.",
                    "prestamo_id": p.id,
                })
                continue

            # Minutos restantes para alertas de 10 / 5 min
            min_restantes = None
            if p.fecha_limite:
                min_restantes = int((p.fecha_limite - timezone.now()).total_seconds() // 60)

            if min_restantes is not None and 0 < min_restantes <= 5:
                alertas.append({
                    "tipo": "danger",
                    "titulo": "¡5 minutos para vencer!",
                    "mensaje": f"El préstamo #{p.id} vence en {min_restantes} minuto(s). Devuelva los expedientes ahora.",
                    "prestamo_id": p.id,
                    "sticky": True,
                })
            elif min_restantes is not None and 5 < min_restantes <= 10:
                alertas.append({
                    "tipo": "warning",
                    "titulo": "10 minutos para vencer",
                    "mensaje": f"El préstamo #{p.id} vence en {min_restantes} minuto(s). Prepare la devolución.",
                    "prestamo_id": p.id,
                })
            elif p.porcentaje_tiempo_usado >= 90:
                alertas.append({
                    "tipo": "warning",
                    "titulo": "Préstamo por Vencer",
                    "mensaje": f"El préstamo #{p.id} está próximo a vencer. Considere devolver los expedientes.",
                    "prestamo_id": p.id,
                })

        # Alertas de Vencimiento Recurrentes (Sticky cada 5 min)
        prestamos_vencidos = Prestamo.objects.filter(
            solicitud__usuario=request.user,
            estado_id=EstadoPrestamo.id_de('Vencido')
        )
        ahora = timezone.now()
        for p in prestamos_vencidos:
            reaparecer = False
            if not p.alerta_vencimiento_leida_at:
                reaparecer = True
            else:
                diferencia = ahora - p.alerta_vencimiento_leida_at
                if diferencia.total_seconds() > 300:  # 5 min
                    reaparecer = True
            
            if reaparecer:
                alertas.append({
                    "tipo": "danger",
                    "titulo": "¡PRÉSTAMO VENCIDO!",
                    "mensaje": f"El préstamo #{p.id} está vencido. Por favor devuelva los expedientes.",
                    "prestamo_id": p.id,
                    "sticky": True,
                    "tipo_alerta": "vencimiento"
                })

        # Solicitudes aprobadas listas para retirar (Persistentes hasta que el usuario las acepte)
        solicitudes_aprobadas = SolicitudPrestamo.objects.filter(
            usuario=request.user,
            estado_flujo_id=EstadoSolicitud.id_de('SOL_LISTO_RECOGER'),
            notificado_listo=False
        )
        for s in solicitudes_aprobadas:
            alertas.append({
                "tipo": "success",
                "titulo": "¡Listo para recoger!",
                "mensaje": "Sus expedientes ya estan listos para recoger.",
                "solicitud_id": s.id,
                "sticky": True
            })

        # Expedientes RECUPERADOS de urgencia por Admisión.
        # Admisión exigió un expediente que este usuario tenía prestado y ya se
        # devolvió a la fuerza. Se le avisa para que sepa que ya no lo tiene.
        # La alerta es sticky y se repite hasta que la lea (recuperacion_leida),
        # porque es información que no puede pasar por alto.
        from s_exp.models import SolicitudExpedienteDetalle
        recuperados = SolicitudExpedienteDetalle.objects.select_related(
            'expediente_prestamo__expediente'
        ).filter(
            solicitud__usuario=request.user,
            recuperado_admision=True,
            recuperacion_leida=False,
        )
        for d in recuperados:
            numero = d.expediente_prestamo.expediente.numero
            alertas.append({
                "tipo": "danger",
                "titulo": "Expediente requerido por Admisión",
                "mensaje": (
                    f"El expediente #{numero} de su solicitud #{d.solicitud_id} fue "
                    f"requerido de URGENCIA por Admisión y ya fue devuelto al archivo. "
                    f"Motivo: {d.motivo_recuperacion or '—'}"
                ),
                "solicitud_id": d.solicitud_id,
                "detalle_id": d.id,
                "sticky": True,
                "tipo_alerta": "recuperacion",
            })

        # Solicitudes rechazadas recientes
        solicitudes_rechazadas = SolicitudPrestamo.objects.filter(
            usuario=request.user,
            estado_flujo_id=EstadoSolicitud.id_de('SOL_RECHAZADA')
        ).order_by('-fecha_creacion')[:5]
        for s in solicitudes_rechazadas:
            try:
                motivo = s.prestamo.motivo_rechazo or "Sin motivo especificado"
            except Prestamo.DoesNotExist:
                motivo = "Sin motivo especificado"
            alertas.append({
                "tipo": "danger",
                "titulo": "Solicitud Rechazada",
                "mensaje": f"Su solicitud #{s.id} fue rechazada. Motivo: {motivo}",
                "solicitud_id": s.id,
            })

        return JsonResponse({
            "alertas": alertas,
            "proximo_chequeo_seg": _proximo_chequeo_seg(prestamos_usuario, prestamos_vencidos),
        })

    except Exception as e:
        log_error(f"Error en alertas_usuario_api: {e}", app=LogApp.S_EXP)
        return JsonResponse({"alertas": []})


def _proximo_chequeo_seg(prestamos_entregados, prestamos_vencidos):
    """Segundos hasta que alguna alerta por tiempo cambie, o None.

    Los avisos de "vence en 10 / 5 minutos" no los provoca ninguna acción: los
    provoca el reloj. Con el polling aparecían de rebote; con el socket nadie
    avisa, así que el navegador programa una sola espera hasta este momento en
    lugar de preguntar cada pocos segundos.
    """
    from datetime import timedelta

    ahora = timezone.now()
    candidatos = []

    for p in prestamos_entregados:
        if not p.fecha_limite:
            continue
        momentos = [
            p.fecha_limite - timedelta(minutes=10),
            p.fecha_limite - timedelta(minutes=5),
            p.fecha_limite,
        ]
        if p.fecha_entrega:
            momentos.append(p.fecha_entrega + (p.fecha_limite - p.fecha_entrega) * 0.9)
        candidatos += [(m - ahora).total_seconds() for m in momentos]

    # Los vencidos reaparecen cada 5 minutos hasta que se devuelvan.
    if prestamos_vencidos.exists():
        candidatos.append(300)

    futuros = [c for c in candidatos if c > 0]
    if not futuros:
        return None
    # Un segundo de margen para no llegar justo antes del umbral.
    return int(min(futuros)) + 1


@csrf_protect
@require_POST
def marcar_notificacion_leida_api(request):
    """Marca una notificación de 'Listo para recoger' como leída por el usuario."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "No autenticado"}, status=401)

    try:
        body = _leer_cuerpo(request) or {}
        solicitud_id = entero(body.get('solicitud_id'))

        if not solicitud_id:
            return JsonResponse({"error": "Falta ID de solicitud"}, status=400)

        solicitud = SolicitudPrestamo.objects.get(id=solicitud_id, usuario=request.user)
        solicitud.notificado_listo = True
        # Solo su campo: guardar la fila entera pisaría un cambio de estado simultáneo.
        solicitud.save(update_fields=['notificado_listo'])

        return JsonResponse({"success": True})

    except SolicitudPrestamo.DoesNotExist:
        return JsonResponse({"error": "Solicitud no encontrada"}, status=404)
    except Exception as e:
        log_error(f"Error en marcar_notificacion_leida_api: {e}", app=LogApp.S_EXP)
        return JsonResponse({"error": "Error interno"}, status=500)


@csrf_protect
@require_POST
def marcar_recuperacion_leida_api(request):
    """
    Marca como leído el aviso de que Admisión recuperó un expediente de urgencia.

    Solo puede marcarlo el dueño de la solicitud (filtro por solicitud__usuario),
    para que un usuario no pueda silenciar el aviso de otro.
    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "No autenticado"}, status=401)

    try:
        from s_exp.models import SolicitudExpedienteDetalle
        body = _leer_cuerpo(request) or {}
        detalle_id = entero(body.get('detalle_id'))

        if not detalle_id:
            return JsonResponse({"error": "Falta ID de detalle"}, status=400)

        detalle = SolicitudExpedienteDetalle.objects.get(
            id=detalle_id, solicitud__usuario=request.user
        )
        detalle.recuperacion_leida = True
        detalle.save(update_fields=['recuperacion_leida'])

        return JsonResponse({"success": True})

    except SolicitudExpedienteDetalle.DoesNotExist:
        return JsonResponse({"error": "Expediente no encontrado"}, status=404)
    except Exception as e:
        log_error(f"Error en marcar_recuperacion_leida_api: {e}", app=LogApp.S_EXP)
        return JsonResponse({"error": "Error interno"}, status=500)


@csrf_protect
@require_POST
def marcar_vencimiento_leido_api(request):
    """Marca una alerta de vencimiento como aceptada temporalmente (5 min)."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "No autenticado"}, status=401)

    try:
        body = _leer_cuerpo(request) or {}
        prestamo_id = entero(body.get('prestamo_id'))

        if not prestamo_id:
            return JsonResponse({"error": "Falta ID de préstamo"}, status=400)

        prestamo = Prestamo.objects.get(id=prestamo_id, solicitud__usuario=request.user)
        prestamo.alerta_vencimiento_leida_at = timezone.now()
        prestamo.save(update_fields=['alerta_vencimiento_leida_at'])

        return JsonResponse({"success": True})

    except Prestamo.DoesNotExist:
        return JsonResponse({"error": "Préstamo no encontrado"}, status=404)
    except Exception as e:
        log_error(f"Error en marcar_vencimiento_leido_api: {e}", app=LogApp.S_EXP)
        return JsonResponse({"error": "Error interno"}, status=500)

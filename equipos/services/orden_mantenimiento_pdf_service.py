from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from core.services.reporte.PDF.reporte_pdf_base_service import (
    ReportePdfBaseService,
)

from ..models import OrigenOrdenTrabajo


class OrdenMantenimientoPdfService:
    """La hoja de la orden de mantenimiento, para imprimir y firmar a mano.

    Lleva el mismo contenido que imprimir_orden_equipos.html. Las firmas son
    solo lineas en blanco: la firma electronica quedo fuera por decision
    expresa, asi que aqui no se guarda ni se registra quien firmo.
    """

    # Filas minimas de la tabla de equipos: el formato en papel no queda a
    # medias cuando se atendio un solo aparato.
    FILAS_MINIMAS = 8

    # Margenes: el de arriba deja pasar el membrete de la base (que se dibuja
    # en cada pagina) y el de abajo el pie con fecha y usuario.
    MARGEN_SUPERIOR = 125
    MARGEN_INFERIOR = 70

    @staticmethod
    def _seguro(valor):
        # Paragraph interpreta marcado: un "<" o "&" escrito en una
        # observacion romperia la hoja entera.
        return escape(str(valor or ""))

    @staticmethod
    def _momento(valor):
        return timezone.localtime(valor).strftime("%d/%m/%Y %H:%M") if valor else ""

    @classmethod
    def _tiempos(cls, orden):
        """Inicio y cierre de la orden, que puede durar varios dias."""
        texto = f"<b>INICIO:</b> {cls._momento(orden.inicio)}"
        if orden.fecha_cierre:
            texto += f" &nbsp;&nbsp; <b>CIERRE:</b> {cls._momento(orden.fecha_cierre)}"
        if orden.duracion_texto:
            texto += f" &nbsp;&nbsp; <b>DURACIÓN:</b> {orden.duracion_texto}"
        return texto

    @staticmethod
    def _nombre(usuario):
        return usuario.get_full_name() or usuario.username

    @classmethod
    def _estilos(cls):
        base = dict(fontName="Helvetica", fontSize=8.5, leading=11)
        return {
            "texto": ParagraphStyle("OrdenTexto", **base),
            "negrita": ParagraphStyle(
                "OrdenNegrita", **{**base, "fontName": "Helvetica-Bold"}
            ),
            "titulo": ParagraphStyle(
                "OrdenTitulo",
                **{**base, "fontName": "Helvetica-Bold", "fontSize": 12,
                   "leading": 15, "alignment": 1},
            ),
            "firma": ParagraphStyle(
                "OrdenFirma", **{**base, "fontSize": 8, "alignment": 1}
            ),
        }

    @classmethod
    def _tabla_equipos(cls, orden, filas, estilos, ancho):
        cabecera = ["Cant.", "Ambiente", "N.° inv. / equipo", "Inicio",
                    "Final", "Fecha", "Operario"]
        datos = [[Paragraph(c, estilos["negrita"]) for c in cabecera]]
        operario = cls._nombre(orden.operario)
        fecha = orden.fecha.strftime("%d/%m/%Y")

        for fila in filas:
            dispositivo = fila.dispositivo
            equipo = dispositivo.inventario_bienes_nacionales or dispositivo.codigo
            if dispositivo.marca:
                equipo += f" - {dispositivo.marca.nombre}"
            if dispositivo.numero_serie:
                equipo += f" (s/n {dispositivo.numero_serie})"
            datos.append([
                "1",
                Paragraph(cls._seguro(fila.ambiente), estilos["texto"]),
                Paragraph(cls._seguro(equipo), estilos["texto"]),
                Paragraph(fila.inicio_texto.replace(" ", "<br/>"), estilos["texto"]),
                Paragraph(fila.final_texto.replace(" ", "<br/>"), estilos["texto"]),
                fecha,
                Paragraph(cls._seguro(operario), estilos["texto"]),
            ])

        # Filas en blanco para completar a mano lo que falte. En la que viene
        # de un ticket no falta nada: su equipo ya esta puesto.
        if not orden.desde_ticket:
            for _ in range(max(0, cls.FILAS_MINIMAS - len(filas))):
                datos.append([""] * 7)

        proporciones = [0.075, 0.16, 0.22, 0.125, 0.125, 0.12, 0.175]
        tabla = Table(
            datos,
            colWidths=[ancho * p for p in proporciones],
            repeatRows=1,
        )
        tabla.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#777777")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E7EEEE")),
            ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 1), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
        ]))
        return tabla

    @classmethod
    def _bloque_firmas(cls, orden, estilos, ancho):
        jefe = f"<br/>{cls._seguro(orden.jefe_servicio)}" if orden.jefe_servicio else ""
        linea = "______________________________<br/>"
        tabla = Table(
            [[
                Paragraph(
                    linea + "<b>Firma responsable de mantenimiento</b>",
                    estilos["firma"],
                ),
                Paragraph(
                    linea + "<b>Firma jefe de departamento o servicio</b>" + jefe,
                    estilos["firma"],
                ),
            ]],
            colWidths=[ancho / 2, ancho / 2],
            rowHeights=[70],
        )
        tabla.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM")]))
        # Sin esto las firmas pueden quedar solas en una hoja aparte de lo que
        # certifican.
        return KeepTogether([Spacer(1, 30), tabla])

    @classmethod
    def generar(cls, orden, usuario):
        """Devuelve el PDF en linea sin modificar la orden.

        Lee `orden.equipos` y `orden.actividades` con la misma forma de
        consulta que la pantalla de la orden: una por bloque, sin N+1.
        """
        equipos = list(
            orden.equipos.select_related(
                "orden", "dispositivo", "dispositivo__marca"
            ).order_by("id")
        )
        actividades = list(
            orden.actividades.select_related("actividad").order_by("posicion", "id")
        )

        response = HttpResponse(content_type="application/pdf")
        response["Content-Disposition"] = (
            f'inline; filename="orden_{orden.numero_orden}.pdf"'
        )

        ancho_pagina, alto_pagina = letter
        margen_izq = 3 * cm
        margen_der = 1.5 * cm
        ancho = ancho_pagina - margen_izq - margen_der
        estilos = cls._estilos()
        generado = timezone.localtime().strftime("%d/%m/%Y %H:%M")

        def decorar_pagina(pdf, documento):
            # Costura para un membrete propio: cambiar aqui, no en el cuerpo.
            ReportePdfBaseService.dibujar_encabezado(
                pdf, ancho_pagina, alto_pagina - 25
            )
            ReportePdfBaseService.dibujar_pie_pagina_carta(
                pdf,
                alto_pagina,
                ancho_pagina,
                generado,
                usuario.username,
                "",
                documento.page,
                documento.page,
                mostrar_paginacion=False,
                etiqueta_usuario="GENERADO POR: ",
            )

        documento = SimpleDocTemplate(
            response,
            pagesize=letter,
            leftMargin=margen_izq,
            rightMargin=margen_der,
            topMargin=cls.MARGEN_SUPERIOR,
            bottomMargin=cls.MARGEN_INFERIOR,
            title=f"Orden {orden.numero_orden}",
        )

        historia = [
            Paragraph(
                f"ORDEN DE TRABAJO - {orden.get_clase_display().upper()}",
                estilos["titulo"],
            ),
            Paragraph(
                f"N.° O.T.: {orden.numero_orden}"
                + ("" if orden.tiene_numero else " (provisional: el número se asigna al cerrar)"),
                estilos["negrita"],
            ),
            Paragraph(cls._tiempos(orden), estilos["texto"]),
            Spacer(1, 8),
            Paragraph(
                f"RELACIÓN DE EQUIPOS: {cls._seguro(orden.tipo_nombre)}", estilos["negrita"]
            ),
            Spacer(1, 4),
            cls._tabla_equipos(orden, equipos, estilos, ancho),
            Spacer(1, 10),
            Paragraph("TAREAS REALIZADAS", estilos["negrita"]),
            Spacer(1, 3),
        ]

        # Un parrafo por actividad, para que una lista larga fluya a la
        # pagina siguiente en vez de salirse del papel.
        if actividades:
            for numero, linea in enumerate(actividades, start=1):
                historia.append(Paragraph(f"{numero}. {cls._seguro(linea.texto)}", estilos["texto"]))
        else:
            historia.append(Paragraph("-", estilos["texto"]))

        historia += [
            Spacer(1, 10),
            Paragraph(
                f"<b>OBSERVACIONES:</b> {cls._seguro(orden.observaciones)}",
                estilos["texto"],
            ),
        ]

        tickets = list(orden.tickets.select_related("area_destino").order_by("pk"))
        if tickets:
            numeros = ", ".join(ticket.numero_ticket for ticket in tickets)
            historia += [
                Spacer(1, 6),
                Paragraph(f"<b>TICKET:</b> {numeros}", estilos["texto"]),
            ]

        if orden.solicitado_por:
            en_papel = orden.origen == OrigenOrdenTrabajo.PAPEL
            pedido = (
                f"Solicitud {'recibida en papel' if en_papel else ''} de "
                f"{cls._seguro(orden.solicitado_por)}"
            ).replace("  ", " ")
            if orden.fecha_solicitud:
                pedido += f" el {orden.fecha_solicitud.strftime('%d/%m/%Y')}"
            historia += [Spacer(1, 6), Paragraph(pedido + ".", estilos["texto"])]

        historia.append(cls._bloque_firmas(orden, estilos, ancho))
        historia += [
            Spacer(1, 10),
            Paragraph(
                f"{orden.numero_orden} - {orden.get_estado_display()}.",
                estilos["texto"],
            ),
        ]

        documento.build(
            historia, onFirstPage=decorar_pagina, onLaterPages=decorar_pagina
        )
        return response

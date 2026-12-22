// Atencion Tecnica: el buscador del desplegable de personas.
//
// Solo se enciende donde hay a quien buscar. El area con una sola persona no
// trae desplegable -el formulario lo manda oculto y la pantalla escribe el
// nombre-, asi que aqui no hay nada que marcar y el script no hace nada.
//
// Se usa Select2, que el sistema ya carga en todas las paginas, en vez de
// traer otra libreria para lo mismo.

(function () {
    'use strict';

    function encender() {
        if (typeof window.jQuery === 'undefined') {
            return;
        }

        var $ = window.jQuery;
        var selects = $('[data-buscador="personas"]');

        if (!selects.length || !$.fn.select2) {
            return;
        }

        selects.each(function () {
            var select = $(this);

            // Sin esto, volver atras en el navegador reinicia Select2 sobre
            // un campo que ya lo tiene y aparece el buscador duplicado.
            if (select.data('select2')) {
                return;
            }

            select.select2({
                width: '100%',
                placeholder: select.find('option[value=""]').text() || 'Busque a la persona',
                // El buscador es el motivo de todo esto: nunca se esconde.
                minimumResultsForSearch: 0,
                language: {
                    noResults: function () {
                        return 'No hay nadie con ese nombre en el área';
                    },
                    searching: function () {
                        return 'Buscando…';
                    }
                }
            });
        });
    }

    // Solicitud en papel: elegido el equipo, quedan solo las personas del area
    // que lo atiende, y si es una sale ya elegida. Sin equipo, todas.
    function acotarPorEquipo() {
        var mapa = document.getElementById('personas-por-area');
        var equipo = document.getElementById('id_dispositivo');
        var persona = document.getElementById('id_asignado_a');

        if (!mapa || !equipo || !persona) {
            return;
        }

        mapa = JSON.parse(mapa.textContent);
        var todas = Array.prototype.slice.call(persona.options);

        function acotar() {
            var del_area = mapa.areas[mapa.equipos[equipo.value]];
            var elegida = persona.value;
            var quedan = todas.filter(function (opcion) {
                return !opcion.value || !del_area ||
                    del_area.indexOf(Number(opcion.value)) !== -1;
            });

            persona.replaceChildren.apply(persona, quedan);
            persona.value = quedan.some(function (opcion) {
                return opcion.value === elegida;
            }) ? elegida : '';
            if (del_area && del_area.length === 1) {
                persona.value = String(del_area[0]);
            }
            if (window.jQuery) {
                window.jQuery(persona).trigger('change.select2');
            }
        }

        equipo.addEventListener('change', acotar);
        if (equipo.value) {
            acotar();
        }
    }

    acotarPorEquipo();

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', encender);
    } else {
        encender();
    }
})();

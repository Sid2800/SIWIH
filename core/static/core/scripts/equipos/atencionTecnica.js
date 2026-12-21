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

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', encender);
    } else {
        encender();
    }
})();

(function () {
    'use strict';

    let tablaDatos = null;
    let recalculoPendiente = null;

    function prepararTabla() {
        // Django resuelve filtros y paginacion. DataTables solo adapta columnas.
        const tabla = document.querySelector('.equipos-listado__tabla');
        const hayEquipos = tabla && tabla.querySelector('.equipos-listado__fila');

        tablaDatos = null;

        if (!hayEquipos || !window.jQuery || !$.fn || !$.fn.DataTable) {
            return;
        }

        tablaDatos = $(tabla).DataTable({
            responsive: true,
            paging: false,
            searching: false,
            info: false,
            ordering: false,
            autoWidth: false,
            columnDefs: [
                { targets: 0, className: 'dtr-control', orderable: false },
                { targets: 8, className: 'all' },
                { targets: 1, responsivePriority: 1 },
                { targets: 7, responsivePriority: 2 },
                { targets: 2, responsivePriority: 3 },
                { targets: 6, responsivePriority: 4 },
                { targets: 3, responsivePriority: 5 },
                { targets: 4, responsivePriority: 6 },
                { targets: 5, responsivePriority: 7 }
            ],
            language: {
                emptyTable: 'No hay equipos que mostrar',
                zeroRecords: 'No hay equipos que mostrar'
            }
        });
    }

    function recalcularTabla() {
        clearTimeout(recalculoPendiente);
        recalculoPendiente = setTimeout(function () {
            if (tablaDatos) {
                tablaDatos.columns.adjust().responsive.recalc();
            }
        }, 150);
    }

    function cerrarMenus(excepto) {
        document.querySelectorAll('.equipos-listado__acciones-menu').forEach(
            function (menu) {
                if (menu !== excepto) {
                    menu.removeAttribute('open');
                }
            }
        );
    }

    document.addEventListener('DOMContentLoaded', prepararTabla);

    // Al filtrar cambia la tabla entera: la vieja se suelta antes de quitarla
    // y se prepara la que llega. Lo demas se escucha en el documento, que no
    // cambia.
    document.addEventListener('equipos:antes-de-resultados', function () {
        if (tablaDatos) {
            tablaDatos.destroy();
            tablaDatos = null;
        }
    });
    document.addEventListener('equipos:resultados', prepararTabla);

    window.addEventListener('resize', recalcularTabla);
    window.addEventListener('orientationchange', recalcularTabla);

    // "toggle" no burbujea; en captura si llega al documento.
    document.addEventListener('toggle', function (event) {
        const menu = event.target;

        if (menu.matches && menu.matches('.equipos-listado__acciones-menu') && menu.open) {
            cerrarMenus(menu);
        }
    }, true);

    document.addEventListener('click', function (event) {
        if (!event.target.closest('.equipos-listado__acciones-menu')) {
            cerrarMenus();
        }
    });

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
            cerrarMenus();
        }
    });

    document.addEventListener('dblclick', function (event) {
        const fila = event.target.closest(
            '.equipos-listado__fila--editable[data-edit-url]'
        );

        if (!fila || event.target.closest(
            'a, button, input, select, textarea, summary, details, label, '
            + '.equipos-listado__acciones-menu, .equipos-listado__acciones'
        )) {
            return;
        }

        window.location.href = fila.dataset.editUrl;
    });
}());

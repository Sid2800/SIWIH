// Avisa, una sola vez al abrir la pagina, de lo que le toca hoy a quien entra.
// No se repite con temporizador: el trabajo del dia no cambia mientras la
// pagina esta abierta y el servidor ya arrastra lo pendiente en cada consulta.
document.addEventListener('DOMContentLoaded', function () {
    const contenedor = document.querySelector('[data-alertas-url]');
    if (!contenedor || !window.toastr) {
        return;
    }

    fetch(contenedor.dataset.alertasUrl, {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin'
    })
        .then(function (respuesta) {
            // 403 es quien entra al modulo solo a consultar: no es un error.
            return respuesta.ok ? respuesta.json() : null;
        })
        .then(function (datos) {
            if (!datos || !datos.total) {
                return;
            }

            const nuevas = datos.hoy.length;
            const arrastradas = datos.arrastradas;

            // Lo arrastrado va aparte y como advertencia: una visita que venia
            // de dias atras sigue siendo atraso aunque hoy sea su fecha.
            if (nuevas) {
                toastr.info(
                    'Hoy tiene ' + nuevas + ' mantenimiento' +
                    (nuevas === 1 ? '' : 's') + ' programado' +
                    (nuevas === 1 ? '' : 's') + '.',
                    'Mantenimiento de hoy'
                );
            }

            if (arrastradas.length) {
                const masVieja = arrastradas[0];
                toastr.warning(
                    arrastradas.length + ' pendiente' +
                    (arrastradas.length === 1 ? '' : 's') +
                    ' de dias anteriores sin realizar. El mas antiguo viene del ' +
                    masVieja.fecha_original.split('-').reverse().join('/') +
                    ' (' + masVieja.dias_arrastrada + ' dia' +
                    (masVieja.dias_arrastrada === 1 ? '' : 's') + ' de atraso).',
                    'Mantenimiento atrasado',
                    { timeOut: 0, extendedTimeOut: 0, closeButton: true }
                );
            }
        })
        .catch(function () {
            // Un aviso que falla no debe estorbar la pagina.
        });
});

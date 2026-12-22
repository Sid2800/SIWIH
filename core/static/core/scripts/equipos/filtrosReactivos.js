/* Los filtros de un listado se aplican al cambiarlos.
 *
 * Pide la misma pagina con los filtros nuevos y cambia solo el bloque
 * [data-resultados]: recargarla entera quitaria el foco del buscador a mitad
 * de palabra. Al terminar emite "equipos:resultados" para que el listado
 * vuelva a preparar su tabla. Si la peticion falla se envia el formulario,
 * que es lo mismo con recarga.
 */
(function () {
    'use strict';

    const formulario = document.querySelector('form[data-filtros-reactivos]');

    if (!formulario || !window.fetch || !window.DOMParser) {
        return;
    }

    const ESPERA_AL_ESCRIBIR = 350;
    let temporizador = null;
    let peticion = null;

    function direccion() {
        const parametros = new URLSearchParams();

        new FormData(formulario).forEach(function (valor, clave) {
            if (String(valor).trim()) {
                parametros.set(clave, valor);
            }
        });

        // Las filas por pagina viven en otro formulario, y se conservan. La
        // pagina no: con otro filtro se empieza por la primera.
        const filas = document.querySelector('[data-resultados] [name=por_pagina]');

        if (filas) {
            parametros.set('por_pagina', filas.value);
        }

        const cadena = parametros.toString();
        return window.location.pathname + (cadena ? '?' + cadena : '');
    }

    async function aplicar() {
        window.clearTimeout(temporizador);

        // Solo vale la ultima: una respuesta lenta pisaria a la nueva.
        if (peticion) {
            peticion.abort();
        }

        const propia = new AbortController();
        const url = direccion();
        const actual = document.querySelector('[data-resultados]');
        peticion = propia;
        actual.setAttribute('aria-busy', 'true');

        try {
            const respuesta = await fetch(url, {
                credentials: 'same-origin',
                signal: propia.signal
            });
            const pagina = new DOMParser().parseFromString(
                await respuesta.text(), 'text/html'
            );
            const nuevo = pagina.querySelector('[data-resultados]');

            // Sin el bloque es otra pantalla: la sesion vencio o hubo error.
            if (!respuesta.ok || !nuevo) {
                throw new Error('Respuesta inesperada');
            }

            document.dispatchEvent(new CustomEvent('equipos:antes-de-resultados'));
            actual.replaceWith(document.adoptNode(nuevo));
            window.history.replaceState(null, '', url);
            document.dispatchEvent(new CustomEvent('equipos:resultados'));
        } catch (error) {
            if (error.name !== 'AbortError') {
                formulario.submit();
            }
        } finally {
            if (peticion === propia) {
                peticion = null;
            }
        }
    }

    // form.elements incluye el buscador, que esta fuera del formulario y se
    // le une con el atributo form.
    Array.from(formulario.elements).forEach(function (campo) {
        if (campo.type === 'search') {
            campo.addEventListener('input', function () {
                window.clearTimeout(temporizador);
                temporizador = window.setTimeout(aplicar, ESPERA_AL_ESCRIBIR);
            });
        } else if (campo.name) {
            campo.addEventListener('change', aplicar);
        }
    });

    formulario.addEventListener('submit', function (evento) {
        evento.preventDefault();
        aplicar();
    });
}());

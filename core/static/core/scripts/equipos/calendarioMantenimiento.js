/* Calendario de mantenimiento sobre TimeGrid.
 *
 * TimeGrid pinta; las visitas las pide esta pagina a calendario_entries cada
 * vez que cambia el mes. TimeGrid no avisa al hacer clic en una entrada, asi
 * que mover, omitir y registrar viven en la lista "Pendientes del mes" que se
 * arma con las mismas entradas debajo del calendario.
 */

(function () {
    'use strict';

    const pagina = document.querySelector('[data-calendario]');

    // TimeGrid es un const de script, no cuelga de window.
    if (!pagina || typeof TimeGrid === 'undefined') {
        return;
    }

    const aviso = pagina.querySelector('[data-aviso]');
    const lista = pagina.querySelector('[data-pendientes]');
    const URL_ENTRIES = pagina.dataset.urlEntries;
    const PLANTILLA_MOVER = pagina.dataset.urlMover;
    const PLANTILLA_OMITIR = pagina.dataset.urlOmitir;
    const RESPONSABLE = pagina.dataset.responsable;

    let calendario = null;
    let fechaActual = fechaInicial(pagina.dataset.mes);
    let pendiente = 0;

    // Filtros de anio, mes y dia. Sin dia elegido se listan los trabajos de
    // todo el mes.
    const filtroAnio = pagina.querySelector('[data-filtro-anio]');
    const filtroMes = pagina.querySelector('[data-filtro-mes]');
    const filtroDia = pagina.querySelector('[data-filtro-dia]');
    let diaElegido = Number(pagina.dataset.dia) || null;
    let desdeFiltro = false;
    let ultimasEntradas = [];
    let ultimasSinLugar = [];

    function fechaInicial(mes) {
        const partes = String(mes || '').split('-');

        if (partes.length === 2 && Number(partes[0]) && Number(partes[1])) {
            return new Date(
                Number(partes[0]),
                Number(partes[1]) - 1,
                Number(pagina.dataset.dia) || 1
            );
        }

        return new Date();
    }

    function iso(fecha) {
        const mes = String(fecha.getMonth() + 1).padStart(2, '0');
        const dia = String(fecha.getDate()).padStart(2, '0');

        return fecha.getFullYear() + '-' + mes + '-' + dia;
    }

    function rutaDe(plantilla, identificador) {
        // Se sustituye el segmento /0/ completo y no el primer cero que
        // aparezca: una ruta puede llevar ceros en otras partes.
        return plantilla.replace('/0/', '/' + identificador + '/');
    }

    function fechaLegible(isoTexto) {
        const partes = String(isoTexto).split('-');

        return partes.length === 3
            ? partes[2] + '/' + partes[1] + '/' + partes[0]
            : isoTexto;
    }

    function token() {
        const campo = document.querySelector('[name=csrfmiddlewaretoken]');

        if (campo) {
            return campo.value;
        }

        // El calendario no lleva formulario propio, asi que el token sale de
        // la cookie; sin el Django rechazaria cada POST con un 403.
        const cookie = document.cookie
            .split(';')
            .map(function (trozo) { return trozo.trim(); })
            .find(function (trozo) { return trozo.startsWith('csrftoken='); });

        return cookie ? cookie.slice('csrftoken='.length) : '';
    }

    function avisar(texto, esError) {
        if (!aviso) {
            return;
        }

        aviso.textContent = texto;
        aviso.classList.toggle('equipos-orden__aviso--error', Boolean(esError));
    }

    async function leerJson(respuesta) {
        try {
            return await respuesta.json();
        } catch (error) {
            // Una respuesta que no es JSON es casi siempre la pantalla de
            // acceso denegado o un error del servidor.
            throw new Error('El servidor respondió algo que no se entiende.');
        }
    }

    async function pedir(url, cuerpo) {
        const respuesta = await fetch(url, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': token(),
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: JSON.stringify(cuerpo || {})
        });
        const datos = await leerJson(respuesta);

        if (!respuesta.ok) {
            throw new Error(datos.error || 'No se pudo completar la acción.');
        }

        return datos;
    }

    function rangoVisible() {
        // El mes se dibuja con los dias vecinos de la primera y ultima
        // semana; se piden tambien para que no salgan vacios.
        const desde = new Date(fechaActual.getFullYear(), fechaActual.getMonth(), 1);
        const hasta = new Date(fechaActual.getFullYear(), fechaActual.getMonth() + 1, 0);

        desde.setDate(desde.getDate() - 7);
        hasta.setDate(hasta.getDate() + 7);

        return { desde: iso(desde), hasta: iso(hasta) };
    }

    function fila(entrada) {
        const datos = entrada.data;
        const item = document.createElement('li');
        item.className = 'equipos-calendario__visita';
        item.dataset.visita = datos.visita;

        const texto = document.createElement('div');
        texto.className = 'equipos-calendario__visita-datos';

        const enlace = document.createElement('a');
        enlace.href = datos.url_equipo;
        enlace.textContent = datos.equipo;
        texto.appendChild(enlace);

        const fecha = document.createElement('span');
        fecha.textContent = fechaLegible(datos.fecha_programada);
        texto.appendChild(fecha);

        if (datos.dias_arrastrada > 0) {
            // Lo arrastrado conserva de donde viene tambien en la lista.
            const movida = document.createElement('small');
            movida.className = 'equipos-calendario__movida';
            movida.textContent =
                'venía del ' + fechaLegible(datos.fecha_original) +
                ', lleva ' + datos.dias_arrastrada +
                ' día' + (datos.dias_arrastrada === 1 ? '' : 's');
            texto.appendChild(movida);
        }

        item.appendChild(texto);

        const acciones = document.createElement('div');
        acciones.className = 'equipos-calendario__visita-acciones';

        const registrar = document.createElement('a');
        registrar.className = 'equipos-mantenimiento__accion';
        registrar.href = datos.url_realizar;
        registrar.textContent = 'Registrar';
        acciones.appendChild(registrar);

        const mover = document.createElement('input');
        mover.type = 'date';
        mover.className = 'formularioCampo-date equipos-calendario__mover';
        // Atributo y no propiedad: defaultValue (a donde vuelve el campo si
        // el cambio falla) solo lo lee del atributo.
        mover.setAttribute('value', datos.fecha_programada);
        mover.dataset.mueve = datos.visita;
        mover.setAttribute('aria-label', 'Mover esta visita a otra fecha');
        acciones.appendChild(mover);

        const omitir = document.createElement('button');
        omitir.type = 'button';
        omitir.className = 'equipos-calendario__omitir';
        omitir.dataset.omite = datos.visita;
        omitir.textContent = 'Omitir';
        acciones.appendChild(omitir);

        item.appendChild(acciones);

        return item;
    }

    function pintarLista(entradas, sinLugar) {
        if (!lista) {
            return;
        }

        lista.replaceChildren();

        // Las que no caben en la rejilla igual se pueden accionar desde aqui.
        const pendientes = entradas
            .concat((sinLugar || []).map(function (datos) { return { data: datos }; }))
            .filter(function (entrada) {
                return entrada.data.pendiente &&
                    enPeriodo(entrada.data.fecha_programada);
            });

        // El mes viene entero del servidor, de modo que el recorte se hace
        // aqui. Son las mismas filas por pagina que elige el selector: una
        // lista de cincuenta visitas debajo del calendario no se lee.
        const porPagina = Number(lista.dataset.porPagina) || 10;
        const boton = pagina.querySelector('[data-ver-todas]');
        let completa = false;

        function dibujar() {
            lista.replaceChildren();
            const visibles = completa ? pendientes : pendientes.slice(0, porPagina);
            visibles.forEach(function (entrada) {
                lista.appendChild(fila(entrada));
            });

            if (!boton) {
                return;
            }
            boton.hidden = pendientes.length <= porPagina;
            boton.textContent = completa
                ? 'Ver solo las primeras ' + porPagina
                : 'Ver las ' + pendientes.length + ' pendientes';
        }

        if (boton) {
            // Se asigna en vez de escuchar: al cambiar de mes esta funcion
            // corre de nuevo con otra lista, y un escucha anadido se quedaria
            // mirando la lista del mes anterior.
            boton.onclick = function () {
                completa = !completa;
                dibujar();
            };
        }

        dibujar();

        const vacio = pagina.querySelector('[data-pendientes-vacio]');

        if (vacio) {
            vacio.hidden = pendientes.length > 0;
        }
    }

    /* Dice si una fecha ISO cae en el dia elegido o, sin dia, en el mes. */
    function enPeriodo(isoTexto) {
        const delMes = iso(fechaActual).slice(0, 7);

        return diaElegido
            ? isoTexto === delMes + '-' + String(diaElegido).padStart(2, '0')
            : isoTexto.slice(0, 7) === delMes;
    }

    /* Una fila por orden, aunque ocupe varios dias del calendario. */
    function pintarCorrectivos(entradas) {
        const listaCorrectivos = pagina.querySelector('[data-correctivos]');
        const vacio = pagina.querySelector('[data-correctivos-vacio]');
        const vistas = new Set();

        listaCorrectivos.replaceChildren();

        entradas.forEach(function (entrada) {
            const datos = entrada.data;

            if (!datos.orden || vistas.has(datos.orden) || !enPeriodo(datos.dia)) {
                return;
            }

            vistas.add(datos.orden);

            const item = document.createElement('li');
            item.className = 'equipos-calendario__visita';

            const texto = document.createElement('div');
            texto.className = 'equipos-calendario__visita-datos';

            const enlace = document.createElement('a');
            enlace.href = datos.url_orden;
            enlace.textContent = datos.numero;
            texto.appendChild(enlace);

            [datos.equipo, datos.rango].concat(datos.tickets).forEach(function (dato) {
                const trozo = document.createElement('span');
                trozo.textContent = dato;
                texto.appendChild(trozo);
            });
            item.appendChild(texto);

            const estado = document.createElement('span');
            estado.className = 'equipos-calendario__estado';
            estado.textContent = datos.abierta ? 'En curso' : 'Cerrada';
            item.appendChild(estado);

            listaCorrectivos.appendChild(item);
        });

        vacio.hidden = vistas.size > 0;
    }

    function pintarListas() {
        const dia = iso(fechaActual).slice(0, 7) + '-' +
            String(diaElegido || 1).padStart(2, '0');

        pagina.querySelectorAll('[data-periodo]').forEach(function (hueco) {
            hueco.textContent = diaElegido ? 'del ' + fechaLegible(dia) : 'del mes';
        });
        pintarCorrectivos(ultimasEntradas);
        pintarLista(ultimasEntradas, ultimasSinLugar);
    }

    /* Pone los selectores, y lo que viaja al servidor, en el mes que se ve. */
    function reflejarFecha() {
        const anio = String(fechaActual.getFullYear());
        const mes = String(fechaActual.getMonth() + 1);
        const dias = new Date(
            fechaActual.getFullYear(), fechaActual.getMonth() + 1, 0
        ).getDate();

        // Con las flechas se puede llegar a un anio que la lista no trae.
        if (!filtroAnio.querySelector('option[value="' + anio + '"]')) {
            filtroAnio.add(new Option(anio, anio));
        }

        filtroAnio.value = anio;
        filtroMes.value = mes;

        if (diaElegido > dias) {
            diaElegido = null;
        }

        filtroDia.replaceChildren(new Option('Todo el mes', ''));
        for (let dia = 1; dia <= dias; dia += 1) {
            filtroDia.add(new Option(String(dia), String(dia)));
        }
        filtroDia.value = diaElegido ? String(diaElegido) : '';

        const vigentes = {
            mes: iso(fechaActual).slice(0, 7),
            dia: diaElegido ? String(diaElegido) : ''
        };
        const parametros = new URLSearchParams(window.location.search);

        Object.keys(vigentes).forEach(function (clave) {
            if (vigentes[clave]) {
                parametros.set(clave, vigentes[clave]);
            } else {
                parametros.delete(clave);
            }

            // Cambiar de responsable o de filas por pagina recarga la
            // pantalla: tiene que volver a este mismo mes.
            pagina.querySelectorAll('form').forEach(function (formulario) {
                let campo = formulario.querySelector('input[name=' + clave + ']');

                if (!campo) {
                    campo = document.createElement('input');
                    campo.type = 'hidden';
                    campo.name = clave;
                    formulario.appendChild(campo);
                }
                campo.value = vigentes[clave];
            });
        });
        window.history.replaceState(null, '', '?' + parametros);
    }

    function irALaFecha() {
        const anio = Number(filtroAnio.value);
        const mes = Number(filtroMes.value);
        const ultimo = new Date(anio, mes, 0).getDate();

        diaElegido = filtroDia.value
            ? Math.min(Number(filtroDia.value), ultimo)
            : null;
        desdeFiltro = true;
        calendario.cambiarFecha(new Date(anio, mes - 1, diaElegido || 1));
        desdeFiltro = false;
    }

    async function cargar() {
        // Si el usuario cambia de mes antes de que llegue la respuesta, solo
        // vale la ultima: una respuesta tardia pisaria el mes nuevo.
        const turno = ++pendiente;
        const rango = rangoVisible();
        const parametros = new URLSearchParams({
            desde: rango.desde,
            hasta: rango.hasta,
            responsable: RESPONSABLE
        });

        try {
            const respuesta = await fetch(URL_ENTRIES + '?' + parametros, {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            });
            const datos = await leerJson(respuesta);

            if (!respuesta.ok) {
                throw new Error(datos.error || 'No se pudo cargar el calendario.');
            }

            if (turno !== pendiente) {
                return;
            }

            calendario.cambiarEntries(datos.entries);
            calendario.actualizar();
            ultimasEntradas = datos.entries;
            ultimasSinLugar = datos.sin_lugar;
            pintarListas();

            avisar(
                datos.total_sin_lugar
                    ? datos.total_sin_lugar + ' visita' +
                      (datos.total_sin_lugar === 1 ? '' : 's') +
                      ' no caben en el calendario ese día; están en la lista de pendientes.'
                    : '',
                Boolean(datos.total_sin_lugar)
            );
        } catch (error) {
            avisar(error.message, true);
        }
    }

    calendario = TimeGrid.create('#calendario', {
        view: 'month',
        locale: 'es',
        date: fechaActual,
        startHour: 7,
        endHour: 17,
        interval: 60,
        // OJO: 7 y 17 estan duplicados en calendario_entries_service.py
        // (_HORA_INICIO, _HORA_FIN); si cambian aqui, cambian alla.
        // Sin selector de vista: los huecos se reparten dentro de 07:00-17:00
        // (ver calendario_entries_service) y solo el mes los muestra todos.
        views: false,
        // Las visitas caen tambien en fin de semana si el plan lo permite.
        workingDays: [1, 2, 3, 4, 5, 6, 7],
        title: 'Calendario de mantenimiento',
        entries: [],
        onDateChange: function (fecha) {
            const cambioDeMes =
                fecha.getFullYear() !== fechaActual.getFullYear() ||
                fecha.getMonth() !== fechaActual.getMonth();

            fechaActual = fecha;

            // Con las flechas se vuelve a ver el mes entero.
            if (!desdeFiltro) {
                diaElegido = null;
            }

            reflejarFecha();

            if (cambioDeMes) {
                cargar();
            } else {
                pintarListas();
            }
        },
        onRefresh: cargar
    });

    [filtroAnio, filtroMes, filtroDia].forEach(function (filtro) {
        filtro.addEventListener('change', irALaFecha);
    });

    reflejarFecha();
    cargar();

    pagina.addEventListener('change', async function (evento) {
        const campo = evento.target.closest('[data-mueve]');

        if (!campo) {
            return;
        }

        const anterior = campo.defaultValue;

        if (!campo.value) {
            campo.value = anterior;
            return;
        }

        campo.disabled = true;

        try {
            const datos = await pedir(
                rutaDe(PLANTILLA_MOVER, campo.dataset.mueve),
                { fecha: campo.value }
            );
            const cuantas = (datos.siguientes || []).length;

            avisar(
                'Visita movida al ' + fechaLegible(datos.fecha) +
                (cuantas > 1
                    ? '. Se corrieron también las ' + (cuantas - 1) + ' siguientes.'
                    : '.')
            );
            // Mover arrastra a las siguientes: se vuelve a pedir todo y el
            // calendario no dice una fecha que la base ya cambio.
            await cargar();
        } catch (error) {
            // Dejar la fecha nueva haria creer que el cambio se guardo.
            campo.value = anterior;
            avisar(error.message, true);
        } finally {
            campo.disabled = false;
        }
    });

    pagina.addEventListener('click', async function (evento) {
        const boton = evento.target.closest('[data-omite]');

        if (!boton) {
            return;
        }

        const motivo = window.prompt('Omitir esta visita. ¿Por qué no se hizo?');

        if (motivo === null) {
            return;
        }

        if (!motivo.trim()) {
            avisar('Hace falta decir por qué se omite.', true);
            return;
        }

        boton.disabled = true;

        try {
            await pedir(
                rutaDe(PLANTILLA_OMITIR, boton.dataset.omite),
                { motivo: motivo }
            );
            await cargar();
            avisar('Visita omitida.');
        } catch (error) {
            avisar(error.message, true);
        } finally {
            boton.disabled = false;
        }
    });
}());

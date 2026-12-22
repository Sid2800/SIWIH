/* El selector de filas por pagina se aplica al cambiarlo.

   Se escucha en el documento y no en cada formulario: el catalogo redibuja
   su lista por AJAX, y un escucha puesto sobre el selector viejo se perderia
   con el. El evento change burbujea, asi que uno solo basta para siempre.

   El boton "Aplicar" de la plantilla es el camino de quien no tiene
   JavaScript. La clase que se pone aqui es lo que lo esconde desde el CSS. */
(function () {
   "use strict";

   document.documentElement.classList.add("equipos-por-pagina-auto");

   document.addEventListener("change", function (evento) {
      var selector = evento.target;
      if (!selector.matches || !selector.matches(".equipos-listado__por-pagina select")) {
         return;
      }
      selector.form.submit();
   });
})();

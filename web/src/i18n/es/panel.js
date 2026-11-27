// Textos en español: el panel lateral (pestañas, hoja en el móvil), la búsqueda ⌘K y las pantallas de andén.
export default {
  tabs: { home: "Inicio", route: "Ruta", station: "Estación", logger: "Datos", gaps: "Fiabilidad" },
  sheet: { lower: "Bajar el panel", raise: "Subir el panel" },
  palette: {
    dialog: "Buscar",
    placeholder: "Busca estaciones, líneas o direcciones",
    playIntro: "Ver la intro: {name}",
    replay: "Repetir",
    line: "Línea {line}",
    openDiagram: "Abrir su esquema",
    departures: "Próximos trenes en directo",
    routeHere: "Ruta hasta aquí",
    empty: "Ninguna estación o línea coincide. Las direcciones aparecen a partir de 3 letras.",
    enterKey: "Intro",
    foot: "{up}{down} para moverte · {enter} para abrir · {esc} para cerrar",
  },
  board: {
    line: "Línea {line}",
    frozen: "Pantalla congelada desde las {time}. Suele significar que no hay más trenes.",
    noTrain: "La pantalla no muestra ningún tren.",
    live: "En directo desde la pantalla del andén",
    then: "Lo que mostraba la pantalla del andén en ese momento",
  },
};

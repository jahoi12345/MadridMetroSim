// English texts: the side panel (tabs, phone sheet), the ⌘K palette and the platform boards.
export default {
  tabs: { home: "Home", route: "Route", station: "Station", logger: "Data health", gaps: "Reliability" },
  sheet: { lower: "Lower the panel", raise: "Raise the panel" },
  palette: {
    dialog: "Search",
    placeholder: "Search stations, lines or addresses",
    playIntro: "Play intro: {name}",
    replay: "Replay",
    line: "Line {line}",
    openDiagram: "Open its diagram",
    departures: "Live departures",
    routeHere: "Route here",
    empty: "No station or line matches. Addresses appear after 3 letters.",
    enterKey: "Enter",
    foot: "{up}{down} to move · {enter} to open · {esc} to close",
  },
  board: {
    line: "Line {line}",
    frozen: "Display frozen since {time}. Usually means no more trains.",
    noTrain: "The display shows no train.",
    live: "Live from the platform display",
    then: "What the platform display showed then",
  },
};

// Textos en español: autobuses en directo, paradas y líneas de autobús en el mapa.
export default {
  bus: "Autobús {line}",
  nextPolled: "Próxima parada consultada: {stop}, {eta}",
  arriving: "llegando",
  minutes: "{n} min",
  seconds: "{n} s",
  gpsAge: "Posición GPS de EMT de hace {age}",
  notice: "Aviso de EMT: {text}",
  stopId: "(parada EMT {id})",
  noneDue: "No hay autobuses previstos",
  effect: {
    DETOUR: "Desviada", STOP_MOVED: "Parada trasladada", NO_SERVICE: "Sin servicio", REDUCED_SERVICE: "Servicio reducido",
    SIGNIFICANT_DELAYS: "Retrasos", MODIFIED_SERVICE: "Servicio modificado", other: "Aviso",
  },
  until: "(hasta el {date})",
  more: { one: "+{n} aviso más de EMT", other: "+{n} avisos más de EMT" },
};

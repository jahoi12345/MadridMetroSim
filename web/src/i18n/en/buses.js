// English texts: live buses, bus stops and bus lines on the map.
export default {
  bus: "Bus {line}",
  nextPolled: "Next polled stop: {stop}, {eta}",
  arriving: "arriving",
  minutes: "{n} min",
  seconds: "{n} s",
  gpsAge: "EMT GPS position, {age} old",
  notice: "EMT notice: {text}",
  stopId: "(EMT stop {id})",
  noneDue: "No buses predicted",
  effect: {
    DETOUR: "Diverted", STOP_MOVED: "Stop moved", NO_SERVICE: "Not running", REDUCED_SERVICE: "Reduced service",
    SIGNIFICANT_DELAYS: "Delays", MODIFIED_SERVICE: "Modified service", other: "Notice",
  },
  until: "(until {date})",
  more: { one: "+{n} more EMT notice", other: "+{n} more EMT notices" },
};

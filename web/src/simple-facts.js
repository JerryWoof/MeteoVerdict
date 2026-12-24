// The simple view's numbers that are not in the files as they are.

/**
 * The strongest gust still to come today: the first hour that has it, or null. Hours gone by
 * do not count, so the warning agrees with the hours the reader sees. `dayOf` gives the day
 * of an hour from its end.
 */
export function gustAhead(hours, day, dayOf) {
  let top = null;
  for (const hour of hours) {
    if (hour.gust != null && dayOf(hour) === day && (!top || hour.gust > top.gust)) top = hour;
  }
  return top;
}

/**
 * Feels-like temperature in shade: the apparent temperature of the Australian Bureau of
 * Meteorology (Steadman 1984), from the temperature °C, the humidity % and the wind m/s at
 * 10 m. Null when one of them is missing.
 */
export function feelsLike(temperature, humidity, wind) {
  if (temperature == null || humidity == null || wind == null) return null;
  const vapour = (humidity / 100) * 6.105 * Math.exp((17.27 * temperature) / (237.7 + temperature));
  return temperature + 0.33 * vapour - 0.7 * wind - 4;
}

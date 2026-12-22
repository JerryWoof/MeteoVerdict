// Numbers as the pages print them.

/**
 * `v`, or 0 where it rounds to zero at `digits` decimals: toLocaleString and toFixed print
 * -0.3 as "-0" ("-0 °C").
 */
export const noNegativeZero = (v, digits = 0) => (Math.abs(v) < 0.5 / 10 ** digits ? 0 : v);

// Unit conversion helpers. Values are always stored metric (cm, kg); these are for display/input.

export const CM_PER_INCH = 2.54
export const INCHES_PER_FOOT = 12

/** Convert cm to whole feet + inches, rounded to the nearest inch (12 in carries into feet). */
export function cmToFtIn(cm: number): { ft: number; in: number } {
  const totalInches = Math.round(cm / CM_PER_INCH)
  return { ft: Math.floor(totalInches / INCHES_PER_FOOT), in: totalInches % INCHES_PER_FOOT }
}

/** Convert feet + inches to cm, rounded to 1 decimal place. */
export function ftInToCm(ft: number, inches: number): number {
  return Math.round((ft * INCHES_PER_FOOT + inches) * CM_PER_INCH * 10) / 10
}

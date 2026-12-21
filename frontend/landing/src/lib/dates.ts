/** A day as a date input and the API want it (YYYY-MM-DD), on this phone's
 *  own calendar.
 *
 *  Not `toISOString().slice(0, 10)`: that is the day in UTC, which in India is
 *  yesterday until 05:30. A farmer filling a form at dawn could not pick today,
 *  and a sensor reading taken then was filed under the day before. */
export function isoDay(d: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/** True for a YYYY-MM-DD later than today here: a crop sown on a day that has
 *  not come yet has a negative age, and every warning keyed to its stage is wrong. */
export const isFutureDay = (day: string): boolean => day > isoDay()

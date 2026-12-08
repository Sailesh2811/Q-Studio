/**
 * One time format everywhere (project list, recents, history, artifacts):
 * relative up to 7 days ("just now", "5 min ago", "2 h ago", "3 d ago"), a
 * localized date after that, and the exact time for a tooltip.
 */

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export function timeLabel(
  at: Date | string | number,
  now: Date = new Date(),
  locale?: string,
): string {
  const date = at instanceof Date ? at : new Date(at);
  const ms = now.getTime() - date.getTime();
  if (Number.isNaN(ms)) return "";
  if (ms < MINUTE) return "just now";
  if (ms < HOUR) return `${Math.floor(ms / MINUTE)} min ago`;
  if (ms < DAY) return `${Math.floor(ms / HOUR)} h ago`;
  if (ms < 7 * DAY) return `${Math.floor(ms / DAY)} d ago`;
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium" }).format(date);
}

/** The exact timestamp, for the tooltip beside a relative label. */
export function exactTime(at: Date | string | number, locale?: string): string {
  const date = at instanceof Date ? at : new Date(at);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "full",
    timeStyle: "medium",
  }).format(date);
}

/** Seconds since the epoch (the API's timestamps) as a Date. */
export const fromEpoch = (s: number) => new Date(s * 1000);

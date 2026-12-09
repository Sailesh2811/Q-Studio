/**
 * The start screen's greeting, from the clock and, when the server knows it, the person's name:
 * "Good morning." from five until noon, "Good afternoon." until six, "Good evening." after that
 * and through the small hours. The local user has no name, so the greeting stands alone.
 */
export function greeting(now: Date = new Date(), name?: string | null): string {
  const hour = now.getHours();
  const part =
    hour >= 5 && hour < 12
      ? "morning"
      : hour >= 12 && hour < 18
        ? "afternoon"
        : "evening";
  const first = name?.trim().split(/\s+/)[0];
  return first ? `Good ${part}, ${first}.` : `Good ${part}.`;
}

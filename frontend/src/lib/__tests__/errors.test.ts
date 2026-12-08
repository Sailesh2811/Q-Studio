import { explain, explainText } from "@/lib/errors";
import { describe, expect, it } from "vitest";

describe("API errors in the UI's words (what, why, what to do)", () => {
  it.each([
    ["not_in_this_release", 404, /not in this release/i],
    ["not_enabled", 404, /turned off on this server/i],
    ["consent_required", 403, /Terms of Service/],
    ["signups_closed", 403, /Sign-ups are closed/],
    ["byok_required", 409, /provider's API key/],
    ["hardware_disabled", 503, /simulator/],
    ["confirm_drain", 409, /confirm/],
    ["approval_required", 409, /approve/],
  ])("%s says why and what to do", (code, status, text) => {
    const t = explainText({ status, code, message: "Refused." });
    expect(t).toMatch(text);
    expect(t.startsWith("Refused.")).toBe(true);
    expect(explain({ status, code, message: "Refused." }).action).toBeTruthy();
  });

  it("keeps the server's hint as the fix", () => {
    const e = explain({ status: 404, code: "not_in_this_release", message: "Not found.", hint: "Plans are managed in Qaulium Admin." });
    expect(e.action).toBe("Plans are managed in Qaulium Admin.");
    expect(explainText({ status: 404, code: "not_in_this_release", message: "Not found.", hint: "Use Admin." })).toBe(
      "Not found. This feature is not in this release of Qaulium Studio. Fix: Use Admin.",
    );
  });

  it("turns a rate limit into a wait with the number of seconds", () => {
    const t = explainText({ status: 429, message: "too many requests; retry in 12 s" });
    expect(t).toMatch(/^Too many requests\./);
    expect(t).toMatch(/Wait 12 s and try again/);
    expect(explainText({ status: 429, message: "too many requests", retryAfter: 3 })).toMatch(/Wait 3 s/);
  });

  it("turns an open breaker (503) into try again", () => {
    const t = explainText({ status: 503, message: "Supabase Auth is unavailable (circuit open); retry in 30 s" });
    expect(t).toMatch(/not answering/);
    expect(t).toMatch(/Try again in 30 s/);
    expect(explainText({ status: 503 })).toMatch(/Try again in a moment/);
  });

  it("leaves an unknown typed refusal as the server said it", () => {
    expect(explainText({ status: 403, code: "account_suspended", message: "Suspended until 1 May." })).toBe(
      "Suspended until 1 May.",
    );
  });

  it("says something even when the server said nothing", () => {
    expect(explainText({ status: 500 })).toBe("The request failed (500).");
  });
});

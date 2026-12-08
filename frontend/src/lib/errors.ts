/**
 * What the UI says when the API refuses something (Phase 2.5 M9): one place that turns the API's typed error
 * codes and HTTP statuses into text that says what happened, why, and what to do. The server's own message
 * and hint win when it sends them (they name the exact limit, key or feature); this fills in what it leaves out.
 * `request()` (lib/api/client.ts) uses it for every API error, so a new screen gets the same wording without
 * doing anything.
 */

export type ErrorInput = {
  status: number;
  code?: string | null;
  /** The server's message (or the plain `detail` string). */
  message?: string | null;
  /** The server's hint (the fix), when it sent one. */
  hint?: string | null;
  /** Seconds, from the Retry-After header or the message ("retry in 12 s"). */
  retryAfter?: number | null;
};

export type Explained = {
  /** What happened, in one sentence. */
  what: string;
  /** Why, when the code or status says more than the message. */
  why: string | null;
  /** What to do next. */
  action: string | null;
  code: string | null;
  status: number;
};

type Copy = { what?: string; why?: string; action: string };

/** Typed codes the API sends (backend: closed.py, hardware.py, auth.py, batteries, platform). */
const CODES: Record<string, Copy> = {
  not_in_this_release: {
    why: "This feature is not in this release of Qaulium Studio.",
    action: "It is closed on purpose; see the release notes for what this release includes.",
  },
  not_enabled: {
    why: "This feature is turned off on this server.",
    action: "Ask the server's administrator to turn it on, or use a server where it is on.",
  },
  consent_required: {
    what: "Your account needs your consent first.",
    action: "Accept the Terms of Service and Privacy Policy to continue.",
  },
  signups_closed: {
    what: "Sign-ups are closed on this server.",
    action: "If you already have an account, sign in with it; otherwise ask the server's administrator.",
  },
  byok_required: {
    why: "Real hardware runs on your organisation's own provider key; Qaulium Studio does not lend one.",
    action: "An organisation admin stores the provider's API key as an organisation secret, or pick a simulator.",
  },
  hardware_disabled: {
    what: "Real-hardware runs are turned off on this server.",
    action: "Pick a simulator, or ask the server's administrator.",
  },
  confirm_drain: {
    why: "This run uses batteries, so it waits for your confirmation.",
    action: "Check the estimate, then confirm to run it.",
  },
  approval_required: {
    why: "A real-hardware run needs a person to approve its estimate first.",
    action: "Review the estimate and approve it, then run again.",
  },
  token_expired: { what: "Your session has expired.", action: "Sign in again." },
  auth_unavailable: {
    why: "The sign-in service is not answering.",
    action: "Try again in a moment.",
  },
  capacity: {
    why: "The server is at capacity.",
    action: "Try again shortly.",
  },
  store_unavailable: {
    why: "A store this page reads from is not running on this server.",
    action: "Ask the server's administrator.",
  },
  idempotency_in_progress: {
    what: "The same request is still being handled.",
    action: "Wait for it to finish, then refresh.",
  },
};

/** By HTTP status, when there is no code (or the code has no entry above). */
function byStatus(status: number, retry: string): Copy | null {
  switch (status) {
    case 0:
      return {
        what: "The Qaulium Studio server is not reachable.",
        action: "Check your connection; on your own machine, start it with `uv run qstudio serve`.",
      };
    case 401:
      return { what: "You are signed out.", action: "Sign in again." };
    case 402:
      return {
        why: "There are not enough batteries for this.",
        action: "Open Batteries to see your balance and when it refills.",
      };
    case 403:
      return {
        why: "Your role in this organisation does not allow it.",
        action: "Ask an organisation admin.",
      };
    case 413:
      return { why: "The upload is larger than the server accepts.", action: "Use a smaller file." };
    case 429:
      return {
        what: "Too many requests.",
        why: "The server limits how often one account can ask, to keep it fair for everyone.",
        action: `Wait ${retry} and try again.`,
      };
    case 502:
    case 503:
    case 504:
      return {
        what: "A service Qaulium Studio depends on is not answering.",
        why: "The server stops calling it for a short while after repeated failures, instead of making you wait.",
        action: `Try again ${retry === "a moment" ? "in a moment" : `in ${retry}`}.`,
      };
    default:
      return null;
  }
}

function seconds(input: ErrorInput): number | null {
  if (input.retryAfter != null && Number.isFinite(input.retryAfter)) return Math.max(1, Math.round(input.retryAfter));
  const m = /retry in (\d+)\s*s/i.exec(input.message ?? "");
  return m ? Number(m[1]) : null;
}

/** Messages the server sends as bare machine text (the 429 and 503 answers) are replaced, not repeated. */
const MACHINE = /^(too many requests|request failed \(\d+\)|.*\(circuit open\)|.*is unavailable.*retry in \d+ s)/i;

export function explain(input: ErrorInput): Explained {
  const s = seconds(input);
  const retry = s ? `${s} s` : "a moment";
  const code = input.code ?? null;
  // A code the table does not know is the server's own precise refusal (account_suspended, …): its message
  // stands alone, except for the "try again later" statuses, whose advice holds whatever the code.
  const retryable = [0, 429, 502, 503, 504].includes(input.status);
  const copy = (code ? CODES[code] : undefined) ?? (!code || retryable ? byStatus(input.status, retry) : null);
  const server = (input.message ?? "").trim();
  const keepServer = server && !(copy?.what && MACHINE.test(server));
  const what = keepServer ? server : (copy?.what ?? (server || `The request failed (${input.status}).`));
  return {
    what,
    // The table's own "what" becomes the why when the server's message was kept (it says what; this says which case).
    why: ((w) => (w && !what.toLowerCase().includes(w.toLowerCase().replace(/\.$/, "")) ? w : null))(
      copy?.why ?? (keepServer ? copy?.what : undefined),
    ),
    action: input.hint?.trim() || copy?.action || null,
    code,
    status: input.status,
  };
}

/** One line: what, why, then "Fix: …" (the form the run bar and notices already use). */
export function explainText(input: ErrorInput): string {
  const e = explain(input);
  return [e.what, e.why, e.action ? `Fix: ${e.action}` : null].filter(Boolean).join(" ");
}

/** The explained text of a failed fetch Response (for the few calls that read a response themselves). */
export async function responseText(res: Response): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const d = body.detail;
  const o = d && typeof d === "object" ? (d as Record<string, unknown>) : null;
  return explainText({
    status: res.status,
    code: typeof o?.code === "string" ? o.code : null,
    message: typeof d === "string" ? d : typeof o?.message === "string" ? o.message : null,
    hint: typeof o?.hint === "string" ? o.hint : null,
    retryAfter: Number(res.headers.get("retry-after")) || null,
  });
}

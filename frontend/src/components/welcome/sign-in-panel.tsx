import type { Account } from "@/hooks/use-account";
import { Github, Laptop, RefreshCw } from "lucide-react";
import { ChoiceList, ChoiceRow } from "./choice-row";

/**
 * The start screen's sign-in choice: Studio as this computer's single local user, or a person signed
 * in with GitHub when the server offers it. Shown until the choice is made (useAccount "signed-out"),
 * and, with both rows off, while the server cannot be reached: nothing opens without it.
 */
export function SignInPanel({
  account,
  pending,
  onRetry,
}: {
  account: Account;
  /** What the person picked before choosing (an example's name): it opens right after the choice. */
  pending?: string | null;
  onRetry: () => void;
}) {
  const offline = account.status === "offline";
  const github = account.config?.github === true;
  return (
    <section aria-labelledby="sign-in-heading" className="flex flex-col gap-3">
      <div>
        <h2
          id="sign-in-heading"
          className="m-0 text-title font-semibold text-foreground"
        >
          Sign in
        </h2>
        <p className="m-0 mt-1 text-body-sm text-muted-foreground">
          {pending
            ? `${pending} opens as soon as you choose.`
            : "Choose whose projects this window shows."}
        </p>
      </div>

      {offline ? (
        <p
          role="alert"
          className="m-0 flex flex-wrap items-center gap-x-1.5 text-body-sm text-status-error"
        >
          <span>Studio's server did not answer at /api. Start it, then</span>
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center gap-1 underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            Retry
          </button>
        </p>
      ) : null}
      {account.error ? (
        <p role="alert" className="m-0 text-body-sm text-status-error">
          {account.error}
        </p>
      ) : null}

      <ChoiceList>
        <ChoiceRow
          icon={Laptop}
          label="Continue on this computer"
          detail="Projects stay in this install, as its one local user."
          disabled={offline}
          onClick={() => void account.signInLocal()}
        />
        {github || offline ? (
          <ChoiceRow
            icon={Github}
            label="Sign in with GitHub"
            detail="Your projects follow your GitHub account. Studio keeps no GitHub token."
            disabled={offline}
            onClick={account.signInWithGitHub}
          />
        ) : (
          <p className="m-0 flex items-start gap-3 px-4 py-3 text-caption text-faint">
            <Github
              className="mt-0.5 h-4 w-4 shrink-0"
              strokeWidth={1.5}
              aria-hidden="true"
            />
            <span>
              GitHub sign-in is not set up on this server. It needs
              QSTUDIO_GITHUB_CLIENT_ID, QSTUDIO_GITHUB_CLIENT_SECRET and
              QSTUDIO_GITHUB_REDIRECT_URI.
            </span>
          </p>
        )}
      </ChoiceList>
    </section>
  );
}

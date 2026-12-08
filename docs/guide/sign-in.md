# Sign in

> **Status: Shipped.** Sign in at [studio.qauliumai.com](https://studio.qauliumai.com) with your email and a
> password, or Google when it is offered on the sign-in page. Two-step sign-in (an authenticator app) is available.

## Create an account

1. Open Qaulium Studio and choose **Create an account**.
2. Enter your email address and a password, or choose **Continue with Google** when it is shown.
3. Tick the box that accepts the **Terms of Service** and the **Privacy Policy**. The links open the documents in
   force. Without the tick, no account is created.
4. Open the link in the email you receive. Your account is created the first time you sign in with a verified
   address.

What Studio checks, in this order, on your first sign-in:

| Check | If it fails you see | Code |
|---|---|---|
| Your email address is verified | "verify your email first" | `email_unverified` |
| Sign-ups are open | **Sign-ups are closed** | `signups_closed` |
| You accepted the current Terms of Service and Privacy Policy | **Accept the terms to continue** | `consent_required` |
| Your access is approved (when sign-ups need approval) | **Your access is waiting for approval** | — |

With Google, the provider cannot carry your consent, so the consent screen appears after Google returns you
to Qaulium Studio. Your consent is stored with your account together with the two document addresses and the
time.

## Sign in

Choose **Welcome back**, then your email and password, or Google. **Forgot password** sends a reset link. For
privacy, sign-up, "forgot password" and "resend" always answer "check your email", whether or not the address
has an account.

## Two-step sign-in

**Account → Security…** adds an authenticator app (a time-based code). Once it is on, the server accepts only
sessions that passed the second step; a session without it gets `mfa_required` and asks for the code.

**Sign out** (account menu) ends every session of your account, on every device, not only in this browser.

## Other states

| You see | Meaning | What to do |
|---|---|---|
| **Your account is suspended** | An administrator suspended it | Contact support |
| **Your account is scheduled for deletion** | Deletion was requested | Contact support if this is a mistake |

## Organizations

Every account has a personal organization. A team or class is an organization with several members: use
**New team or class…** in the account menu, then add members by email. Runs, projects, the library, datasets
and shares belong to an organization; nothing in one is visible from another. The account menu switches
between your organizations.

/**
 * Whether this build carries the in-Studio admin pages. Development builds only: `vite build` replaces
 * `import.meta.env.DEV` with `false`, so the admin panels and their API module are left out of every
 * production bundle (scripts/check_bundle.mjs fails the build if any of it slips in). Phase 2.5, answer Q4.
 */
export const ADMIN_UI: boolean = import.meta.env.DEV;

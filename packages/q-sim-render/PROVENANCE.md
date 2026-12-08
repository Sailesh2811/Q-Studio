# Provenance

Everything in this package is Qaulium Studio's own work. It ships no
images, fonts or other assets: every pattern is computed.

- **Style reference.** `docs/ui_reference/1bit_isometric_reference.png` (a
  third-party screenshot) was used for style only: two colours, ordered
  dithering, one-pixel outlines, isometric blocks, a vertical compare divider.
  Nothing was traced, sampled or copied from it, and it is never bundled.
- **Patterns.** Block tops use a sparse diagonal hatch (`(x + 2y) mod 6`),
  right faces solid ink, left faces vertical stripes (`x mod 2`); all are
  defined in `src/raster.ts` and mirrored in the shader in `src/webgl.ts`.
- **Dithering.** The ordered (Bayer) matrix comes from the published
  recursive construction (PLAN.md §14, [R1], [R2]); `src/bayer.ts` builds it
  and the tests check it against the closed bit formula the shader uses.
- **Golden images** in `golden/` are rendered by this package's CPU reference
  from analytic test fields (`src/scenes.ts`).

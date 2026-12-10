/**
 * Rows still loading: the panel tone with a band of light, in place of the
 * list that is on its way. Named for assistive technology; never for data
 * that is not coming.
 */
export function SkeletonRows({
  label,
  rows = 3,
  height = 28,
}: {
  label: string;
  rows?: number;
  height?: number;
}) {
  return (
    <ul
      aria-label={label}
      aria-busy="true"
      className="m-0 flex list-none flex-col gap-1.5 p-0"
    >
      {Array.from({ length: rows }, (_, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: the rows are identical
        <li key={i} className="qs-skeleton" style={{ height }}>
          <span className="sr-only">{i === 0 ? label : null}</span>
        </li>
      ))}
    </ul>
  );
}

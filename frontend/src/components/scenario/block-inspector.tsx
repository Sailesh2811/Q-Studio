import { cn } from "@/lib/cn";
import type { ParamSpec } from "@/lib/scenario/api";
import { useEffect, useState } from "react";

const input =
  "h-7 rounded-md bg-background px-2 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring";

type Quantity = { value: number; unit: string };

const isQuantity = (v: unknown): v is Quantity =>
  !!v && typeof v === "object" && "value" in v && "unit" in v;

/**
 * One parameter or block property, edited by its kind: a number
 * (dimensionless), a quantity (value and a unit chosen from the catalog's
 * list; pint checks it on the server), a choice, or an integer. Empty
 * removes it, so a default applies. The inspector pattern of op-inspector.
 */
export function ParamField({
  spec,
  value,
  onChange,
  error,
}: {
  spec: ParamSpec;
  value: unknown;
  onChange: (v: unknown) => void;
  error?: string | null;
}) {
  const id = `param-${spec.name}`;
  const label = (
    <span className="text-[10.5px] text-faint" title={spec.help}>
      {spec.name}
      {spec.help ? <span className="sr-only">: {spec.help}</span> : null}
    </span>
  );
  if (spec.kind === "choice")
    return (
      <label className="flex flex-col gap-1" htmlFor={id}>
        {label}
        <select
          id={id}
          value={value === undefined ? "" : String(value)}
          onChange={(e) => onChange(e.target.value || undefined)}
          className={input}
        >
          <option value="">
            {spec.default !== undefined
              ? `default (${String(spec.default)})`
              : "—"}
          </option>
          {spec.options?.map((o) => (
            <option key={o} value={o}>
              {o}
            </option>
          ))}
        </select>
      </label>
    );
  const units = spec.units ?? (spec.unit ? [spec.unit] : []);
  const quantity = units.length > 0;
  const q = isQuantity(value) ? value : null;
  const number = quantity
    ? q?.value
    : typeof value === "number"
      ? value
      : undefined;
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id}>{label}</label>
      <div className="flex gap-1">
        <NumberInput
          id={id}
          value={number}
          integer={spec.kind === "integer"}
          invalid={!!error}
          placeholder={spec.default !== undefined ? String(spec.default) : ""}
          onChange={(n) => {
            if (n === undefined) onChange(undefined);
            else if (quantity)
              onChange({ value: n, unit: q?.unit ?? units[0] });
            else onChange(n);
          }}
        />
        {quantity ? (
          <select
            aria-label={`${spec.name} unit`}
            value={q?.unit ?? units[0]}
            onChange={(e) =>
              onChange({ value: q?.value ?? 0, unit: e.target.value })
            }
            className={cn(input, "px-1")}
          >
            {[...new Set([...(q ? [q.unit] : []), ...units])].map((u) => (
              <option key={u} value={u}>
                {u}
              </option>
            ))}
          </select>
        ) : null}
      </div>
      {error ? (
        <span className="text-[10.5px] text-port-params">{error}</span>
      ) : null}
    </div>
  );
}

function NumberInput({
  id,
  value,
  integer,
  invalid,
  placeholder,
  onChange,
}: {
  id: string;
  value: number | undefined;
  integer?: boolean;
  invalid?: boolean;
  placeholder?: string;
  onChange: (n: number | undefined) => void;
}) {
  const shown = value === undefined ? "" : String(value);
  const [text, setText] = useState(shown);
  const [bad, setBad] = useState(false);
  useEffect(() => setText(shown), [shown]);
  const commit = () => {
    const t = text.trim();
    if (!t) {
      setBad(false);
      onChange(undefined);
      return;
    }
    const n = Number(t);
    if (!Number.isFinite(n) || (integer && !Number.isInteger(n))) {
      setBad(true);
      return;
    }
    setBad(false);
    if (n !== value) onChange(n);
  };
  return (
    <input
      id={id}
      inputMode="decimal"
      value={text}
      placeholder={placeholder}
      aria-invalid={bad || invalid}
      title={
        bad ? (integer ? "a whole number" : "a number, e.g. 1e-6") : undefined
      }
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") commit();
      }}
      className={cn(input, "w-24", (bad || invalid) && "ring-port-params/70")}
    />
  );
}

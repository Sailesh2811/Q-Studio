import type { NodeDefinition, NodePort, ParamSchema, PortType } from "@/types";
import { ShieldCheck } from "lucide-react";

const PORT_COLOR: Record<PortType, string> = {
  qubits: "#3FC1C9",
  params: "#E0A33B",
  operator: "#B5B6E3",
  classical: "#4B9FE1",
  result: "#C77DBB",
  any: "#8A8A8A",
};

/** "integer · default 3", "array", "one of a, b" — from the JSON Schema. */
function describeParam(schema: ParamSchema): string {
  const kind = schema.enum
    ? `one of ${schema.enum.map(String).join(", ")}`
    : (schema.type ?? (schema.anyOf ? "any of several" : "value"));
  return schema.default === undefined
    ? kind
    : `${kind} · default ${JSON.stringify(schema.default)}`;
}

/**
 * A node as a product object: what it is, what it takes, what it returns,
 * its parameters (from the backend manifest) and where it is implemented.
 */
export function ComponentDetail({ component }: { component: NodeDefinition }) {
  const Icon = component.icon;
  const params = Object.entries(component.params?.properties ?? {});
  const required = new Set(component.params?.required ?? []);

  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background">
      <div className="mx-auto flex max-w-2xl flex-col gap-8 px-8 py-10">
        <header className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-panel text-foreground">
            <Icon className="h-5 w-5" strokeWidth={1.5} aria-hidden="true" />
          </span>
          <div className="flex min-w-0 flex-col gap-1">
            <h1 className="text-heading-3 text-foreground">
              {component.label}
            </h1>
            <p className="text-body-sm leading-relaxed text-muted-foreground">
              {component.description}
            </p>
          </div>
          <span className="ml-auto shrink-0 rounded-md bg-panel px-2 py-1 text-[11px] text-muted-foreground">
            {component.backendType}
          </span>
        </header>

        <div className="grid grid-cols-2 gap-6">
          <PortList title="Inputs" ports={component.inputs} />
          <PortList title="Outputs" ports={component.outputs} />
        </div>

        {params.length ? (
          <section className="flex flex-col gap-3">
            <h2 className="text-[13px] font-semibold text-foreground">
              Parameters
            </h2>
            <div className="flex flex-col">
              {params.map(([key, schema]) => (
                <div
                  key={key}
                  title={schema.description}
                  className="flex h-8 items-center gap-3 border-b border-ink/[0.04] text-[13px] last:border-b-0"
                >
                  <span className="min-w-0 flex-1 truncate text-muted-foreground">
                    {key}
                    {required.has(key) ? (
                      <span className="text-faint"> · required</span>
                    ) : null}
                  </span>
                  <span className="min-w-0 shrink truncate font-mono text-[12px] text-foreground">
                    {describeParam(schema)}
                  </span>
                </div>
              ))}
            </div>
          </section>
        ) : null}

        {component.validation ? (
          <section className="flex items-start gap-2.5 rounded-lg bg-panel px-3 py-2.5">
            <ShieldCheck
              className="mt-px h-3.5 w-3.5 shrink-0 text-port-qubits"
              strokeWidth={1.6}
              aria-hidden="true"
            />
            <p className="text-[12px] leading-relaxed text-muted-foreground">
              {component.validation}
            </p>
          </section>
        ) : null}

        <section className="flex flex-col gap-2">
          <h2 className="text-[13px] font-semibold text-foreground">
            Implementation
          </h2>
          <p className="rounded-lg border border-ink/[0.08] px-3 py-2 font-mono text-[12px] text-muted-foreground">
            {component.implementation}
          </p>
        </section>
      </div>
    </div>
  );
}

function PortList({ title, ports }: { title: string; ports: NodePort[] }) {
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-[13px] font-semibold text-foreground">{title}</h2>
      {ports.length === 0 ? (
        <p className="text-[12px] text-faint">None</p>
      ) : (
        <div className="flex flex-col gap-1.5">
          {ports.map((port) => (
            <div key={port.id} className="flex items-center gap-2 text-[13px]">
              <span
                className="h-2 w-2 shrink-0 rounded-full"
                style={{ backgroundColor: PORT_COLOR[port.type] }}
                aria-hidden="true"
              />
              <span className="min-w-0 truncate text-foreground">
                {port.label}
              </span>
              <span className="ml-auto shrink-0 font-mono text-[11px] text-faint">
                {port.kind ?? port.type}
                {port.arity !== undefined ? `[${port.arity}]` : ""}
                {port.slot ? " · slot" : port.optional ? " · optional" : ""}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

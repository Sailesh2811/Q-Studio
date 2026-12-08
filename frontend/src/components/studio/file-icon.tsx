import { cn } from "@/lib/cn";
import {
  Atom,
  Container,
  FileCode2,
  FileText,
  Folder,
  Workflow,
} from "lucide-react";

/**
 * Coloured per-extension glyphs, mirroring the target's file icons. Config
 * formats use a small bracketed letter badge (the target draws Cargo.toml as a
 * red `[T]`); everything else uses a tinted outline icon.
 */
function Badge({ label, className }: { label: string; className?: string }) {
  return (
    <span
      className={cn(
        "flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-[2px] text-[7px] font-bold leading-none",
        className,
      )}
      aria-hidden="true"
    >
      {label}
    </span>
  );
}

export function FileIcon({
  name,
  kind,
  className,
}: {
  name: string;
  kind: "file" | "folder";
  className?: string;
}) {
  const cls = cn("h-3.5 w-3.5 shrink-0", className);

  if (kind === "folder") {
    return (
      <Folder
        className={cn(cls, "text-filetype-folder")}
        strokeWidth={1.5}
        aria-hidden="true"
      />
    );
  }

  if (name.endsWith(".toml")) {
    return (
      <Badge label="T" className="bg-filetype-toml/20 text-filetype-toml" />
    );
  }
  if (name.endsWith(".qstudio.json")) {
    return (
      <Workflow
        className={cn(cls, "text-port-result")}
        strokeWidth={1.75}
        aria-hidden="true"
      />
    );
  }
  if (name.endsWith(".json")) {
    return (
      <Badge label="{}" className="bg-filetype-json/20 text-filetype-json" />
    );
  }
  if (name.endsWith(".md")) {
    return <Badge label="M" className="bg-filetype-md/20 text-filetype-md" />;
  }
  if (name.endsWith(".qasm")) {
    return (
      <Atom
        className={cn(cls, "text-filetype-qasm")}
        strokeWidth={1.75}
        aria-hidden="true"
      />
    );
  }
  if (name.endsWith(".py")) {
    return (
      <FileCode2
        className={cn(cls, "text-filetype-py")}
        strokeWidth={1.5}
        aria-hidden="true"
      />
    );
  }
  if (
    name.endsWith(".yml") ||
    name.endsWith(".yaml") ||
    name === "Dockerfile"
  ) {
    return (
      <Container
        className={cn(cls, "text-filetype-yml")}
        strokeWidth={1.5}
        aria-hidden="true"
      />
    );
  }
  return (
    <FileText
      className={cn(cls, "text-muted-foreground")}
      strokeWidth={1.5}
      aria-hidden="true"
    />
  );
}

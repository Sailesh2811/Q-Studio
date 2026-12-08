import { EXPORTS, type ExportFormat } from "@/components/studio/studio-top-bar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { MOD } from "@/lib/commands";
import { cn } from "@/lib/cn";
import {
  ChevronDown,
  Copy,
  Play,
  Plus,
  Search,
  Square,
  Type,
} from "lucide-react";
import type { ReactNode } from "react";

export type AddCodeKind = "python" | "qasm" | "library";

export type RunChoice =
  | "all"
  | "selected"
  | "before"
  | "after"
  | "all-no-cache"
  | "interrupt";

/** The Run menu, in order; every item goes through the same run as the green Run. */
export const RUN_ITEMS: {
  id: RunChoice;
  label: string;
  shortcut?: string;
  needsSelection?: boolean;
}[] = [
  { id: "all", label: "Run all", shortcut: `${MOD}+F9` },
  {
    id: "selected",
    label: "Run selected",
    shortcut: `${MOD}+Enter`,
    needsSelection: true,
  },
  {
    id: "before",
    label: "Run before selected",
    shortcut: `${MOD}+F8`,
    needsSelection: true,
  },
  {
    id: "after",
    label: "Run selected and after",
    shortcut: `${MOD}+F10`,
    needsSelection: true,
  },
  { id: "all-no-cache", label: "Run all ignoring cache" },
  { id: "interrupt", label: "Interrupt", shortcut: `${MOD}+M I` },
];

export const ADD_CODE_ITEMS: {
  id: AddCodeKind;
  label: string;
  hint: string;
}[] = [
  { id: "python", label: "Python", hint: "A node, written in the SDK" },
  {
    id: "qasm",
    label: "Circuit block (QASM 3)",
    hint: "A circuit block, edited as OpenQASM 3",
  },
  {
    id: "library",
    label: "From library",
    hint: "An algorithm, a subroutine or a block you saved",
  },
];

/**
 * The Code view's toolbar: Commands, + Code ▾, + Text, Run all ▾ and Save a
 * copy ▾. Every item calls the same function as its command in the palette.
 */
export function NotebookToolbar({
  onCommands,
  onAddCode,
  onAddText,
  onRun,
  running,
  hasSelection,
  empty,
  onDuplicate,
  onExport,
  trailing,
}: {
  onCommands: () => void;
  onAddCode: (kind: AddCodeKind) => void;
  onAddText: () => void;
  onRun: (choice: RunChoice) => void;
  running: boolean;
  hasSelection: boolean;
  empty: boolean;
  onDuplicate?: () => void;
  onExport?: (format: ExportFormat) => void;
  trailing?: ReactNode;
}) {
  const runDisabled = (id: RunChoice, needsSelection?: boolean) =>
    id === "interrupt"
      ? !running
      : running || empty || (needsSelection && !hasSelection);
  /** Why a run choice is disabled (its title). */
  const runWhy = (id: RunChoice, needsSelection?: boolean) =>
    id === "interrupt"
      ? running
        ? undefined
        : "Nothing is running"
      : running
        ? "A run is in progress"
        : empty
          ? "Add a code cell first"
          : needsSelection && !hasSelection
            ? "Select a cell first"
            : undefined;
  return (
    <div
      role="toolbar"
      aria-label="Notebook"
      className="scrollbar-hide flex min-w-0 items-center gap-0.5 overflow-x-auto"
    >
      <ToolButton
        control="nb.toolbar.commands"
        onClick={onCommands}
        label={`Commands (${MOD}+Shift+P)`}
        icon={<Search className="h-3.5 w-3.5" aria-hidden="true" />}
        text="Commands"
      />
      <Split
        control="nb.toolbar.code"
        main={{
          onClick: () => onAddCode("python"),
          label: "Add a code cell",
          icon: <Plus className="h-3.5 w-3.5" aria-hidden="true" />,
          text: "Code",
        }}
        menuLabel="Code cell type"
      >
        {ADD_CODE_ITEMS.map((item) => (
          <DropdownMenuItem
            key={item.id}
            data-control={`nb.toolbar.code.${item.id}`}
            onSelect={() => onAddCode(item.id)}
          >
            <span className="flex flex-col">
              <span>{item.label}</span>
              <span className="text-[11px] text-faint">{item.hint}</span>
            </span>
          </DropdownMenuItem>
        ))}
      </Split>
      <ToolButton
        control="nb.toolbar.text"
        onClick={onAddText}
        label="Add a text cell"
        icon={<Type className="h-3.5 w-3.5" aria-hidden="true" />}
        text="Text"
      />
      <Split
        control="nb.toolbar.run"
        main={
          running
            ? {
                onClick: () => onRun("interrupt"),
                label: "Interrupt the run",
                icon: (
                  <Square className="h-3 w-3 fill-current" aria-hidden="true" />
                ),
                text: "Interrupt",
              }
            : {
                onClick: () => onRun("all"),
                label: "Run all",
                icon: <Play className="h-3.5 w-3.5" aria-hidden="true" />,
                text: "Run all",
                disabled: empty,
              }
        }
        menuLabel="Run options"
      >
        {RUN_ITEMS.map((item) => (
          <DropdownMenuItem
            key={item.id}
            data-control={`nb.toolbar.run.${item.id}`}
            disabled={runDisabled(item.id, item.needsSelection)}
            title={runWhy(item.id, item.needsSelection)}
            onSelect={() => onRun(item.id)}
          >
            {item.label}
            {item.shortcut ? (
              <kbd className="ml-auto pl-4 font-mono text-[10.5px] text-faint">
                {item.shortcut}
              </kbd>
            ) : null}
          </DropdownMenuItem>
        ))}
      </Split>
      {onDuplicate && onExport ? (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              data-control="nb.toolbar.copy"
              className={BUTTON}
              aria-label="Save a copy or export"
              title="Save a copy or export"
            >
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              Save a copy
              <ChevronDown className="h-3 w-3" aria-hidden="true" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="min-w-[15rem]">
            <DropdownMenuItem
              data-control="nb.toolbar.copy.duplicate"
              onSelect={onDuplicate}
            >
              Duplicate this workflow
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>Export</DropdownMenuLabel>
            {EXPORTS.map((x) => (
              <DropdownMenuItem
                key={x.format}
                data-control={`nb.toolbar.copy.${x.format}`}
                onSelect={() => onExport(x.format)}
              >
                {x.label}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
      {trailing}
    </div>
  );
}

const BUTTON = cn(
  "flex h-7 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-2 text-[12px] font-medium text-muted-foreground transition-colors",
  "hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40",
);

function ToolButton({
  control,
  onClick,
  label,
  icon,
  text,
  disabled,
}: {
  control: string;
  onClick: () => void;
  label: string;
  icon: ReactNode;
  text: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      data-control={control}
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className={BUTTON}
    >
      {icon}
      {text}
    </button>
  );
}

/** A button with a ▾ beside it that opens the alternatives. */
function Split({
  control,
  main,
  menuLabel,
  children,
}: {
  control: string;
  main: {
    onClick: () => void;
    label: string;
    icon: ReactNode;
    text: string;
    disabled?: boolean;
  };
  menuLabel: string;
  children: ReactNode;
}) {
  return (
    <div className="flex shrink-0 items-center">
      <button
        type="button"
        data-control={control}
        onClick={main.onClick}
        disabled={main.disabled}
        aria-label={main.label}
        title={main.label}
        className={cn(BUTTON, "rounded-r-none pr-1.5")}
      >
        {main.icon}
        {main.text}
      </button>
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            data-control={`${control}.menu`}
            aria-label={menuLabel}
            title={menuLabel}
            className={cn(BUTTON, "rounded-l-none px-1")}
          >
            <ChevronDown className="h-3 w-3" aria-hidden="true" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="min-w-[15rem]">
          {children}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

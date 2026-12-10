import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useContributions } from "@/lib/contributions";
import { formatChord } from "@/lib/keys";

/** The workspace's areas that can be hidden (VS Code's Appearance). */
export type LayoutPart =
  | "leftRail"
  | "leftPanel"
  | "rightPanel"
  | "aiden"
  | "rightRail";

export type ViewActions = {
  onOpenPalette: () => void;
  onOpenSettings: () => void;
  onToggleBottomPanel: () => void;
  bottomPanelOpen: boolean;
  onOpenAbout: () => void;
  /** Which areas are shown, and a toggle for each. */
  layout?: Record<LayoutPart, boolean> & {
    toggle: (part: LayoutPart) => void;
    /** The right panel needs an open workflow. */
    rightPanelEnabled: boolean;
  };
};

const LAYOUT: { part: LayoutPart; label: string; chord?: string }[] = [
  { part: "leftRail", label: "Left rail" },
  { part: "leftPanel", label: "Left panel", chord: "Mod+B" },
  { part: "rightPanel", label: "Right panel", chord: "Mod+Alt+B" },
  { part: "aiden", label: "Aiden" },
  { part: "rightRail", label: "Right rail" },
];

const TRIGGER =
  "shrink-0 text-[13px] text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

function Key({ chord }: { chord: string }) {
  return (
    <span className="ml-auto pl-6 font-mono text-[11px] text-faint">
      {formatChord(chord)}
    </span>
  );
}

/** View: the palette, Settings, the bottom panel, which areas are shown, and whatever is contributed to "menu:view". About moved to Help. */
export function ViewMenu(view: ViewActions) {
  const contributed = useContributions("menu:view");
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button type="button" className={TRIGGER}>
          View
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-[15rem]">
        <DropdownMenuItem onSelect={view.onOpenPalette}>
          Command palette… <Key chord="Mod+Shift+P" />
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={view.onOpenSettings}>
          Settings <Key chord="Mod+," />
        </DropdownMenuItem>
        <DropdownMenuItem
          checked={view.bottomPanelOpen}
          onSelect={view.onToggleBottomPanel}
        >
          Bottom panel
          {view.bottomPanelOpen ? null : <Key chord="Mod+J" />}
        </DropdownMenuItem>
        {view.layout ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>Appearance</DropdownMenuLabel>
            {LAYOUT.map(({ part, label, chord }) => (
              <DropdownMenuItem
                key={part}
                checked={view.layout?.[part]}
                disabled={
                  part === "rightPanel" && !view.layout?.rightPanelEnabled
                }
                onSelect={() => view.layout?.toggle(part)}
              >
                {label}
                {chord ? <Key chord={chord} /> : null}
              </DropdownMenuItem>
            ))}
          </>
        ) : null}
        {contributed.length ? <DropdownMenuSeparator /> : null}
        {contributed.map((c) => (
          <DropdownMenuItem key={c.id} onSelect={() => c.run?.()}>
            {c.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

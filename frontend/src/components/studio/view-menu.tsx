import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useContributions } from "@/lib/contributions";
import { formatChord } from "@/lib/keys";

export type ViewActions = {
  onOpenPalette: () => void;
  onOpenSettings: () => void;
  onToggleBottomPanel: () => void;
  bottomPanelOpen: boolean;
  onOpenAbout: () => void;
};

const TRIGGER =
  "shrink-0 text-[13px] text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

function Key({ chord }: { chord: string }) {
  return (
    <span className="ml-auto pl-6 font-mono text-[11px] text-faint">
      {formatChord(chord)}
    </span>
  );
}

/** View: the palette, Settings, the bottom panel, whatever is contributed to "menu:view", and About. */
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
        {contributed.length ? <DropdownMenuSeparator /> : null}
        {contributed.map((c) => (
          <DropdownMenuItem key={c.id} onSelect={() => c.run?.()}>
            {c.label}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={view.onOpenAbout}>
          About Qaulium Studio
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

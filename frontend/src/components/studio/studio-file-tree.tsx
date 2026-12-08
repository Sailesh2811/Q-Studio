import { FileIcon } from "@/components/studio/file-icon";
import { cn } from "@/lib/cn";
import type { TreeNode } from "@/types";
import { ChevronRight } from "lucide-react";

const ROW_HEIGHT = 20;
const INDENT = 12;
const BASE_INSET = 8;

/**
 * The project explorer. 20px rows with a 12px indent per level and vertical
 * guide lines, matching the target's tree density.
 */
export function StudioFileTree({
  nodes,
  expanded,
  selectedId,
  onToggle,
  onOpenFile,
}: {
  nodes: TreeNode[];
  expanded: Set<string>;
  selectedId: string | null;
  onToggle: (id: string) => void;
  onOpenFile: (node: TreeNode) => void;
}) {
  return (
    <div role="tree" aria-label="Project files" className="flex flex-col py-1">
      {nodes.map((node) => (
        <TreeRow
          key={node.id}
          node={node}
          depth={0}
          expanded={expanded}
          selectedId={selectedId}
          onToggle={onToggle}
          onOpenFile={onOpenFile}
        />
      ))}
    </div>
  );
}

function TreeRow({
  node,
  depth,
  expanded,
  selectedId,
  onToggle,
  onOpenFile,
}: {
  node: TreeNode;
  depth: number;
  expanded: Set<string>;
  selectedId: string | null;
  onToggle: (id: string) => void;
  onOpenFile: (node: TreeNode) => void;
}) {
  const isFolder = node.kind === "folder";
  const isOpen = isFolder && expanded.has(node.id);
  const selected = selectedId === node.id;
  const activate = () => (isFolder ? onToggle(node.id) : onOpenFile(node));

  return (
    <>
      {/*
        A native button is the right control for a tree row: it is focusable and
        Enter/Space activate it without extra handlers. Biome classifies
        "treeitem" as a non-interactive role and objects — but its alternative,
        a div with tabIndex, trips noNoninteractiveTabindex instead. The button
        keeps real keyboard access, so it wins.
      */}
      {/* biome-ignore lint/a11y/noInteractiveElementToNoninteractiveRole: tree rows are buttons by design */}
      <button
        type="button"
        role="treeitem"
        aria-expanded={isFolder ? isOpen : undefined}
        aria-selected={selected}
        onClick={activate}
        style={{ paddingLeft: BASE_INSET + depth * INDENT, height: ROW_HEIGHT }}
        className={cn(
          "group relative flex w-full shrink-0 cursor-default select-none items-center gap-1.5 pr-2 text-left",
          "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
          selected
            ? "bg-panel-raised text-foreground"
            : "text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground",
        )}
      >
        {/* Indent guides: one hairline per ancestor level. */}
        {Array.from({ length: depth }, (_, level) => level).map((level) => (
          <span
            key={`${node.id}-guide-${level}`}
            aria-hidden="true"
            style={{ left: BASE_INSET + level * INDENT + 5 }}
            className="pointer-events-none absolute top-0 h-full w-px bg-ink/[0.07]"
          />
        ))}

        {isFolder ? (
          <ChevronRight
            className={cn(
              "h-3 w-3 shrink-0 text-faint transition-transform duration-150",
              isOpen && "rotate-90",
            )}
            aria-hidden="true"
          />
        ) : (
          <span className="h-3 w-3 shrink-0" aria-hidden="true" />
        )}

        <FileIcon name={node.name} kind={node.kind} />
        <span className="min-w-0 truncate text-[13px] leading-none">
          {node.name}
        </span>
      </button>

      {isOpen
        ? node.children?.map((child) => (
            <TreeRow
              key={child.id}
              node={child}
              depth={depth + 1}
              expanded={expanded}
              selectedId={selectedId}
              onToggle={onToggle}
              onOpenFile={onOpenFile}
            />
          ))
        : null}
    </>
  );
}

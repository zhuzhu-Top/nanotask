import { useWorkbenchStore } from "../store/useWorkbenchStore";
import { EditorGroupView } from "./EditorGroupView";

interface Props {
  token: string;
  onAttachRange: (att: {
    kind: "file" | "range";
    label: string;
    path: string;
    start_line?: number;
    end_line?: number;
    content?: string;
    line_count?: number;
  }) => void;
  onFileSaved: () => void;
  onOpenChanges: () => void;
}

export function EditorWorkspace({ token, onAttachRange, onFileSaved, onOpenChanges }: Props) {
  const editorGroups = useWorkbenchStore((s) => s.editorGroups);
  const activeGroupId = useWorkbenchStore((s) => s.activeGroupId);

  return (
    <div className="flex h-full min-h-0 flex-1 divide-x divide-line overflow-hidden bg-canvas">
      {editorGroups.map((group) => (
        <EditorGroupView
          key={group.id}
          group={group}
          isActiveGroup={group.id === activeGroupId}
          canSplit={editorGroups.length < 2 && group.tabs.length > 0}
          canCloseGroup={editorGroups.length > 1}
          token={token}
          onAttachRange={onAttachRange}
          onFileSaved={onFileSaved}
          onOpenChanges={onOpenChanges}
        />
      ))}
    </div>
  );
}

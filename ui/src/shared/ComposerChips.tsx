import { useState } from "react";
import { ClipboardList, FileCode, FileDiff, Folder, Image as ImageIcon, Scissors, X } from "lucide-react";
import type { AttachmentKind } from "../generated/protocol";
import { t } from "../i18n";
import { apiUrl } from "../transport/apiClient";

export interface DisplayChip {
  id: string;
  kind: AttachmentKind;
  label: string;
  path?: string;
  preview?: string;
  url?: string;
  line_count?: number;
}

interface Props {
  chips: DisplayChip[];
  token?: string;
  removable?: boolean;
  onRemove?: (id: string) => void;
  onOpenFile?: (path: string) => void;
}

function ChipIcon({ kind }: { kind: AttachmentKind }) {
  if (kind === "folder") return <Folder className="h-3.5 w-3.5 shrink-0 text-accent" />;
  if (kind === "range") return <Scissors className="h-3.5 w-3.5 shrink-0 text-accent" />;
  if (kind === "image") return <ImageIcon className="h-3.5 w-3.5 shrink-0 text-ok" />;
  if (kind === "pasted") return <ClipboardList className="h-3.5 w-3.5 shrink-0 text-warn" />;
  if (kind === "changes") return <FileDiff className="h-3.5 w-3.5 shrink-0 text-ok" />;
  return <FileCode className="h-3.5 w-3.5 shrink-0 text-accent" />;
}

function resolveImageSrc(chip: DisplayChip, token: string): string {
  const raw = chip.url || (chip.path ? `/api/workspace/raw?host_id=local&path=${encodeURIComponent(chip.path)}` : "");
  if (!raw) return "";
  if (!token || raw.includes("token=")) return apiUrl(raw);
  return apiUrl(`${raw}${raw.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`);
}

export function ComposerChips({ chips, token = "", removable = false, onRemove, onOpenFile }: Props) {
  const [lightbox, setLightbox] = useState<{ src: string; label: string } | null>(null);

  if (chips.length === 0) return null;

  return (
    <>
      <div className="flex flex-wrap gap-1.5">
        {chips.map((chip) => {
          const imgSrc = chip.kind === "image" ? resolveImageSrc(chip, token) : "";
          const clickableFile = Boolean(chip.path && onOpenFile && chip.kind !== "image" && chip.kind !== "folder");
          return (
            <div
              key={chip.id}
              title={chip.preview || chip.path || chip.label}
              className="inline-flex max-w-64 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2 py-1 text-xs text-ink"
            >
              {chip.kind === "image" && imgSrc ? (
                <button
                  type="button"
                  onClick={() => setLightbox({ src: imgSrc, label: chip.label })}
                  className="inline-flex min-w-0 cursor-zoom-in items-center gap-1.5 text-left hover:text-accent"
                >
                  <img
                    src={imgSrc}
                    alt={chip.label}
                    className="h-5 w-5 shrink-0 rounded object-cover"
                  />
                  <span className="truncate font-mono text-xs">{chip.label}</span>
                </button>
              ) : (
                <>
                  <ChipIcon kind={chip.kind} />
                  {clickableFile ? (
                    <button
                      type="button"
                      onClick={() => chip.path && onOpenFile?.(chip.path)}
                      className="truncate font-mono text-xs text-ink hover:text-accent hover:underline"
                    >
                      {chip.label}
                    </button>
                  ) : (
                    <span className="truncate font-mono text-xs text-ink">{chip.label}</span>
                  )}
                </>
              )}
              {removable && onRemove && (
                <button
                  type="button"
                  title={t("Remove attachment")}
                  onClick={() => onRemove(chip.id)}
                  className="ml-0.5 rounded p-0.5 text-ink-muted hover:bg-surface-hover hover:text-bad"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          );
        })}
      </div>

      {lightbox && (
        <div
          onClick={() => setLightbox(null)}
          className="fixed inset-0 z-50 flex flex-col items-center justify-center gap-3 bg-black/85 p-6"
        >
          <div className="flex w-full max-w-5xl items-center justify-between text-xs text-white/80">
            <span className="truncate font-mono">{lightbox.label}</span>
            <button
              type="button"
              onClick={() => setLightbox(null)}
              className="rounded-lg bg-surface p-2 text-ink hover:bg-surface-hover"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <img
            src={lightbox.src}
            alt={lightbox.label}
            onClick={(e) => e.stopPropagation()}
            className="max-h-[85vh] max-w-[92vw] rounded-xl border border-line-strong object-contain"
          />
        </div>
      )}
    </>
  );
}

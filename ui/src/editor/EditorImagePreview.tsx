import { useState } from "react";
import { Maximize2, Minimize2, RotateCcw, X, ZoomIn, ZoomOut } from "lucide-react";
import { t } from "../i18n";

interface Props {
  src: string;
  filePath: string;
  hostId: string;
  size: number;
  mimeType?: string;
}

export function EditorImagePreview({ src, filePath, hostId, size, mimeType }: Props) {
  const [zoom, setZoom] = useState<"fit" | number>("fit");
  const [dims, setDims] = useState<{ w: number; h: number } | null>(null);
  const [lightbox, setLightbox] = useState(false);
  const [failed, setFailed] = useState(false);

  const scalePct = zoom === "fit" ? null : Math.round(zoom * 100);

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-canvas">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface/60 px-4 py-1.5 text-xs text-ink-secondary">
        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
          <span>{mimeType || "image"}</span>
          <span>·</span>
          <span>{size.toLocaleString()} B</span>
          {dims && (
            <>
              <span>·</span>
              <span>{dims.w} × {dims.h}</span>
            </>
          )}
          <span>·</span>
          <span>{hostId}</span>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            title={t("Zoom Out")}
            onClick={() => setZoom((z) => Math.max(0.25, (z === "fit" ? 1 : z) - 0.25))}
            className="rounded-md border border-line px-1.5 py-1 hover:bg-surface-hover hover:text-ink"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title={t("Fit")}
            onClick={() => setZoom("fit")}
            className={`rounded-md border px-2 py-0.5 font-mono text-[11px] ${
              zoom === "fit"
                ? "border-accent bg-accent-soft text-accent"
                : "border-line hover:bg-surface-hover hover:text-ink"
            }`}
          >
            {t("Fit")}
          </button>
          <button
            type="button"
            title={t("Actual Size")}
            onClick={() => setZoom(1)}
            className={`rounded-md border px-2 py-0.5 font-mono text-[11px] ${
              zoom !== "fit"
                ? "border-accent bg-accent-soft text-accent"
                : "border-line hover:bg-surface-hover hover:text-ink"
            }`}
          >
            {scalePct !== null ? `${scalePct}%` : "100%"}
          </button>
          <button
            type="button"
            title={t("Zoom In")}
            onClick={() => setZoom((z) => Math.min(4, (z === "fit" ? 1 : z) + 0.25))}
            className="rounded-md border border-line px-1.5 py-1 hover:bg-surface-hover hover:text-ink"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title={t("Reset Zoom")}
            onClick={() => setZoom("fit")}
            className="rounded-md border border-line px-1.5 py-1 hover:bg-surface-hover hover:text-ink"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title={t("Full preview")}
            onClick={() => setLightbox(true)}
            className="rounded-md border border-line px-1.5 py-1 hover:bg-surface-hover hover:text-ink"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-codebg p-4">
        {failed ? (
          <div className="rounded-xl border border-bad/40 bg-bad/10 px-4 py-3 text-xs text-bad">
            {t("Failed to load image preview: {path}", { path: filePath })}
          </div>
        ) : (
          <img
            src={src}
            alt={filePath}
            onLoad={(e) => {
              setFailed(false);
              setDims({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight });
            }}
            onError={() => setFailed(true)}
            onClick={() => setLightbox(true)}
            style={
              zoom === "fit"
                ? undefined
                : { width: dims ? `${Math.round(dims.w * zoom)}px` : `${Math.round(zoom * 100)}%`, maxWidth: "none", maxHeight: "none" }
            }
            className={
              zoom === "fit"
                ? "max-h-full max-w-full cursor-zoom-in rounded-lg border border-line object-contain shadow-sm"
                : "cursor-zoom-in rounded-lg border border-line shadow-sm"
            }
          />
        )}
      </div>

      {lightbox && (
        <div
          onClick={() => setLightbox(false)}
          className="fixed inset-0 z-50 flex flex-col items-center justify-center gap-3 bg-black/85 p-6"
        >
          <div className="flex w-full max-w-5xl items-center justify-between text-xs text-white/80">
            <span className="truncate font-mono">{filePath}{dims ? ` (${dims.w} × ${dims.h})` : ""}</span>
            <button
              type="button"
              onClick={() => setLightbox(false)}
              className="rounded-lg bg-surface p-2 text-ink hover:bg-surface-hover"
            >
              {lightbox ? <X className="h-4 w-4" /> : <Minimize2 className="h-4 w-4" />}
            </button>
          </div>
          <img
            src={src}
            alt={filePath}
            onClick={(e) => e.stopPropagation()}
            className="max-h-[85vh] max-w-[92vw] rounded-xl border border-line-strong object-contain"
          />
        </div>
      )}
    </div>
  );
}

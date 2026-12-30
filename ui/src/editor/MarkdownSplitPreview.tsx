import { MarkdownView } from "../shared/MarkdownView";

export function MarkdownSplitPreview({ content }: { content: string }) {
  return (
    <div className="min-h-0 flex-1 overflow-auto px-5 py-4">
      <MarkdownView content={content} filePreview />
    </div>
  );
}

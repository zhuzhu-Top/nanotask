import { t } from "../i18n";

const windows = [32000, 64000, 128000, 200000, 256000, 512000, 1000000];
export const compactTokens = (n: number) =>
  n === 1000000 ? "1M" : n >= 1000 && n % 1000 === 0 ? `${n / 1000}k` : n.toLocaleString();

const chip =
  "rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink hover:bg-surface-hover aria-pressed:border-accent aria-pressed:text-accent";

export function ContextWindowPresets({
  value,
  onSelect,
}: {
  value: number;
  onSelect: (tokens: number) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1" role="group" aria-label={t("Context window presets")}>
      {windows.map((n) => (
        <button
          key={n}
          type="button"
          className={chip}
          aria-pressed={value === n}
          onClick={() => onSelect(n)}
        >
          {compactTokens(n)}
        </button>
      ))}
    </div>
  );
}

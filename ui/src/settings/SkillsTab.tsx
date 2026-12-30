import { useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import type { SkillItemView } from "../generated/protocol";
import { t } from "../i18n";

interface Props {
  skillPaths: string[];
  skills: SkillItemView[];
  onAddSkillPath: (path: string) => void;
  onRemoveSkillPath: (path: string) => void;
  onToggleSkill: (name: string, patch: { enabled?: boolean; preload?: boolean }) => void;
}

export function SkillsTab({ skillPaths, skills, onAddSkillPath, onRemoveSkillPath, onToggleSkill }: Props) {
  const [skillPathDraft, setSkillPathDraft] = useState("");

  return (
    <div className="mt-4 space-y-4 text-sm">
      <p className="text-xs text-ink-muted">
        {t("Point to any directory containing `SKILL.md` files (e.g. `C:\\Users\\...\\skills`). Enabled skills are searchable via `search_skills`/`load_skill`; Preloaded skills are pinned directly into Block 0.")}
      </p>

      <div className="flex gap-2">
        <input
          value={skillPathDraft}
          onChange={(e) => setSkillPathDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && skillPathDraft.trim()) {
              onAddSkillPath(skillPathDraft.trim());
              setSkillPathDraft("");
            }
          }}
          placeholder={t("Folder or SKILL.md path (e.g. ~/.cursor/skills)")}
          className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
        />
        <button
          type="button"
          onClick={() => {
            if (!skillPathDraft.trim()) return;
            onAddSkillPath(skillPathDraft.trim());
            setSkillPathDraft("");
          }}
          className="inline-flex items-center gap-1 rounded-lg bg-accent px-3.5 py-2 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
        >
          <Plus className="h-3.5 w-3.5" /> {t("Add Path")}
        </button>
      </div>

      {skillPaths.length > 0 && (
        <div className="space-y-1">
          <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
            {t("Registered Directories ({n})", { n: skillPaths.length })}
          </div>
          {skillPaths.map((sp) => (
            <div
              key={sp}
              className="flex items-center justify-between rounded-lg border border-line bg-canvas px-3 py-1.5 font-mono text-xs text-ink-secondary"
            >
              <span className="truncate">{sp}</span>
              <button
                type="button"
                onClick={() => onRemoveSkillPath(sp)}
                className="ml-2 rounded p-1 text-ink-muted hover:text-bad"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="space-y-2">
        <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
          {t("Discovered Skills ({n})", { n: skills.length })}
        </div>
        {skills.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong p-5 text-center text-xs text-ink-muted">
            {t("No skills discovered yet. Add a folder containing `SKILL.md` above.")}
          </div>
        ) : (
          skills.map((sk) => (
            <div
              key={sk.name}
              className="flex items-start justify-between gap-3 rounded-xl border border-line bg-canvas p-3 text-xs"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="font-mono text-sm font-semibold text-ink">{sk.name}</div>
                {sk.description && <div className="line-clamp-2 text-ink-secondary">{sk.description}</div>}
                <div className="truncate font-mono text-[10px] text-ink-muted">{sk.path}</div>
              </div>
              <div className="flex shrink-0 flex-col items-end gap-1.5">
                <label className="inline-flex cursor-pointer items-center gap-1.5 text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={sk.enabled}
                    onChange={(e) => onToggleSkill(sk.name, { enabled: e.target.checked })}
                  />
                  {t("Enabled")}
                </label>
                <label className="inline-flex cursor-pointer items-center gap-1.5 text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={sk.preload}
                    disabled={!sk.enabled}
                    onChange={(e) => onToggleSkill(sk.name, { preload: e.target.checked })}
                  />
                  {t("Preload")}
                </label>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}

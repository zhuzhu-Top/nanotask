import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { getLocale, initLocale, setLocale, t } from "../i18n";
import { DICTIONARIES, translate } from "../i18n/locales";
import { useAppStore } from "../store/useAppStore";
import { NanoTaskWSClient } from "../transport/wsClient";

describe("i18n locale switching & dictionary", () => {
  beforeEach(() => {
    window.localStorage.clear();
    setLocale("en");
    useAppStore.getState().reset();
  });

  afterEach(() => {
    cleanup();
    setLocale("en");
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("translates Chinese entries, interpolates params, and falls back to source string", () => {
    expect(translate("en", "Settings")).toBe("Settings");
    expect(translate("zh", "Settings")).toBe("设置");
    expect(translate("zh", "System Prompt & Active Tools ({n})", { n: 5 })).toBe(
      "系统提示词与活动工具 (5)"
    );
    expect(translate("zh", "Untranslated key fallback")).toBe("Untranslated key fallback");
    for (const [key, value] of Object.entries(DICTIONARIES.zh)) {
      expect(key.length).toBeGreaterThan(0);
      expect(value.trim().length).toBeGreaterThan(0);
    }
  });

  it("switches language reactively in-place via Settings without reloading the page", () => {
    vi.spyOn(NanoTaskWSClient.prototype, "connect").mockImplementation(() => {});
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ entries: [] }));
    useAppStore.getState().applyFixtureJsonl(
      JSON.stringify({ run_id: "run_i18n", seq: 1, kind: "run.started", payload: { turn: 0, prompt: "Hi" } })
    );

    render(<App />);
    expect(getLocale()).toBe("en");
    expect(screen.getByRole("button", { name: /Settings/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Settings/i }));
    fireEvent.click(screen.getByRole("button", { name: /Appearance & Theme/i }));
    expect(screen.getByText("Theme Preset (Extensible Token Registry)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "简体中文" }));

    expect(getLocale()).toBe("zh");
    expect(document.documentElement.lang).toBe("zh-CN");
    expect(window.localStorage.getItem("nanotask_v2_locale")).toBe("zh");

    // Modal stays open on the Appearance tab and re-renders immediately in Chinese!
    expect(screen.getByText("外观与主题")).toBeInTheDocument();
    expect(screen.getByText("主题预设（可扩展 Token 注册表）")).toBeInTheDocument();
    expect(screen.getByText("宽松 (15px)")).toBeInTheDocument();
    expect(screen.getByText("均衡 (920px)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "字体大小与密度" }));
    expect(screen.getByRole("option", { name: "紧凑 (13px)" })).toBeInTheDocument();
    expect(t("Settings")).toBe("设置");

    // Switching back to English works in-place too
    fireEvent.click(screen.getByRole("button", { name: "English" }));
    expect(getLocale()).toBe("en");
    expect(document.documentElement.lang).toBe("en");
    expect(screen.getByText("Appearance & Theme")).toBeInTheDocument();
  });

  it("translates all failed-run actions and interpolates the rewind turn", () => {
    expect(translate("en", "Resume Checkpoint")).toBe("Resume Checkpoint");
    expect(translate("zh", "Resume Checkpoint")).toBe("从检查点重试");
    expect(translate("en", "Restart")).toBe("Restart");
    expect(translate("zh", "Restart")).toBe("从头重跑");
    expect(translate("en", "Fork at Turn {n}", { n: 2 })).toBe("Fork at Turn 2");
    expect(translate("zh", "Fork at Turn {n}", { n: 2 })).toBe("回退到第 2 轮并分叉");
    expect(DICTIONARIES.zh).not.toHaveProperty("Retry");
  });

  it("restores stored locale on initLocale()", () => {
    window.localStorage.setItem("nanotask_v2_locale", "zh");
    initLocale();
    expect(getLocale()).toBe("zh");
    expect(document.documentElement.lang).toBe("zh-CN");
    expect(t("NanoTask V2 Ready")).toBe("NanoTask V2 就绪");
  });
});

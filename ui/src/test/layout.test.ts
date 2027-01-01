import { describe, expect, it } from "vitest";
import {
  ACTIVITY_BAR_WIDTH,
  MIN_CENTER_WIDTH,
  SPLITTER_WIDTH,
  resolvePaneLayout,
} from "../workbench/useWorkbenchResize";

describe("Desktop multi-resolution pane layout solver", () => {
  it("clamps oversized saved left/chat widths on 1280px (1080p @ 150% DPI) to preserve Center >= 380px", () => {
    const res = resolvePaneLayout({
      viewportWidth: 1280,
      layoutMode: "ide",
      sidebarOpen: true,
      chatDockOpen: true,
      savedLeft: 420,
      savedChat: 800,
    });
    expect(res.effectiveIdeSplit).toBe(true);
    expect(res.showSidebar).toBe(true);
    const center = 1280 - ACTIVITY_BAR_WIDTH - res.leftWidth - res.chatWidth - SPLITTER_WIDTH * 2;
    expect(center).toBeGreaterThanOrEqual(MIN_CENTER_WIDTH);
  });

  it("auto-collapses left sidebar on 960px half-screen while keeping Center + Right AI split readable", () => {
    const res = resolvePaneLayout({
      viewportWidth: 960,
      layoutMode: "ide",
      sidebarOpen: true,
      chatDockOpen: true,
      savedLeft: 260,
      savedChat: 520,
    });
    expect(res.effectiveIdeSplit).toBe(true);
    expect(res.showSidebar).toBe(false);
    const center = 960 - ACTIVITY_BAR_WIDTH - res.chatWidth - SPLITTER_WIDTH;
    expect(center).toBeGreaterThanOrEqual(MIN_CENTER_WIDTH);
  });

  it("gives Center full width when Right AI Chat Dock is collapsed", () => {
    const res = resolvePaneLayout({
      viewportWidth: 1440,
      layoutMode: "ide",
      sidebarOpen: true,
      chatDockOpen: false,
      savedLeft: 280,
      savedChat: 540,
    });
    expect(res.effectiveIdeSplit).toBe(false);
    expect(res.showSidebar).toBe(true);
    expect(res.chatWidth).toBe(0);
    expect(res.leftWidth).toBe(280);
  });

  it("preserves user dragged widths on wide 2560px displays", () => {
    const res = resolvePaneLayout({
      viewportWidth: 2560,
      layoutMode: "ide",
      sidebarOpen: true,
      chatDockOpen: true,
      savedLeft: 320,
      savedChat: 640,
    });
    expect(res.effectiveIdeSplit).toBe(true);
    expect(res.showSidebar).toBe(true);
    expect(res.leftWidth).toBe(320);
    expect(res.chatWidth).toBe(640);
  });
});

import { useSyncExternalStore } from "react";
import {
  DEFAULT_LOCALE,
  LOCALES,
  translate,
  type LocaleId,
} from "./locales";

export { LOCALES };
export type { LocaleId };

const STORAGE_KEY = "nanotask_v2_locale";
const listeners = new Set<() => void>();

function loadLocale(): LocaleId {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === "en" || raw === "zh") return raw;
  } catch {
    // ignore storage errors
  }
  return DEFAULT_LOCALE;
}

let currentLocale: LocaleId = loadLocale();

export function getLocale(): LocaleId {
  return currentLocale;
}

export function subscribeLocale(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Subscribe a React component to locale changes so switching languages re-renders in-place. */
export function useLocale(): LocaleId {
  return useSyncExternalStore(subscribeLocale, getLocale, getLocale);
}

/** Apply locale to document + persistence and notify subscribers without reloading the page. */
export function setLocale(locale: LocaleId): void {
  if (currentLocale === locale) return;
  currentLocale = locale;
  try {
    window.localStorage.setItem(STORAGE_KEY, locale);
  } catch {
    // ignore storage errors
  }
  try {
    const bridge = (window as unknown as { nanotaskDesktop?: { savePreferences?: (p: { locale: string }) => Promise<unknown> } }).nanotaskDesktop;
    void bridge?.savePreferences?.({ locale });
  } catch {
    // ignore
  }
  document.documentElement.lang = locale === "zh" ? "zh-CN" : "en";
  for (const listener of listeners) {
    listener();
  }
}

/** Initialize document.lang from stored locale (called once at startup). */
export function initLocale(): void {
  currentLocale = loadLocale();
  document.documentElement.lang = currentLocale === "zh" ? "zh-CN" : "en";
}

/** Translate an English source string into the active locale. */
export function t(source: string, params?: Record<string, string | number>): string {
  return translate(currentLocale, source, params);
}

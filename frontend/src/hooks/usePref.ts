import { useState } from "react";

/** ブラウザーに保存する表示の好み（保存できなくても動く）。 */
export function usePref<T extends string>(key: string, initial: T, allowed: readonly T[]) {
  const [value, setValue] = useState<T>(() => {
    try {
      const v = localStorage.getItem(`dt-${key}`) as T | null;
      return v && allowed.includes(v) ? v : initial;
    } catch {
      return initial;
    }
  });
  const set = (v: T) => {
    setValue(v);
    try {
      localStorage.setItem(`dt-${key}`, v);
    } catch {
      /* 保存できなくても表示は切り替える */
    }
  };
  return [value, set] as const;
}

import { useEffect, useRef } from "react";

type Handlers = Record<string, (data: any) => void>;

/** SSE を購読する。handlers は毎回変わってもよい（最新のものを呼ぶ）。 */
export function useServerEvents(url: string | null, handlers: Handlers) {
  const ref = useRef(handlers);
  ref.current = handlers;
  const types = Object.keys(handlers).sort().join(",");

  useEffect(() => {
    if (!url) return;
    const es = new EventSource(url);
    for (const type of types.split(",").filter(Boolean)) {
      es.addEventListener(type, (e) => {
        try {
          ref.current[type]?.(JSON.parse((e as MessageEvent).data));
        } catch {
          /* 壊れたイベントは無視する */
        }
      });
    }
    return () => es.close();
  }, [url, types]);
}

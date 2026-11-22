import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { EngineInfo, Health } from "../api/types";

/** 翻訳エンジン（LM Studio／MLX）の状態。/api/health を定期的に取り、/api/events の engine.status でも更新する。 */
export function useEngineStatus() {
  const qc = useQueryClient();
  const query = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10_000 });

  useEffect(() => {
    const es = new EventSource("/api/events");
    es.addEventListener("engine.status", (e) => {
      const engine = JSON.parse((e as MessageEvent).data) as EngineInfo;
      qc.setQueryData<Health>(["health"], (old) => (old ? { ...old, engine } : old));
    });
    return () => es.close();
  }, [qc]);

  return query;
}

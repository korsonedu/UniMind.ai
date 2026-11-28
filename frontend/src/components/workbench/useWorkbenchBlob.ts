import { useEffect, useState } from 'react';
import api from '@/lib/api';

export function useWorkbenchBlob(path: string) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ path: string; attempt: number; url: string | null }>();
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl: string | undefined;
    api.get<Blob>(path.replace(/^\/api(?=\/)/, ''), {
      responseType: 'blob', timeout: 120_000, signal: controller.signal,
    }).then(({ data }) => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(data);
      setResult({ path, attempt, url: objectUrl });
    }).catch(() => {
      if (!controller.signal.aborted) setResult({ path, attempt, url: null });
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path, attempt]);
  const current = result?.path === path && result.attempt === attempt ? result : undefined;
  return { url: current?.url, retry: () => setAttempt(value => value + 1) };
}

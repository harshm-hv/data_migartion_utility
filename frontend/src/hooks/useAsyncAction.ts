import { useCallback, useRef, useState } from "react";

export function useAsyncAction<TArgs extends unknown[], TResult>(action: (...args: TArgs) => Promise<TResult>) {
  const [isPending, setIsPending] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const lock = useRef(false);

  const run = useCallback(async (...args: TArgs): Promise<TResult | undefined> => {
    if (lock.current) return undefined;
    lock.current = true;
    setIsPending(true);
    setError(null);
    try {
      return await action(...args);
    } catch (cause) {
      const nextError = cause instanceof Error ? cause : new Error("The action could not be completed.");
      setError(nextError);
      return undefined;
    } finally {
      lock.current = false;
      setIsPending(false);
    }
  }, [action]);

  return { run, isPending, isSubmitting: isPending, error, clearError: () => setError(null) };
}

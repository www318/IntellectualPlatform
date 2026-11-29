import { useCallback, useEffect, useRef, useState } from "react";

export type Notify = (message: string) => void;

/** Single toast surface, mirroring the original `#toast` element. */
export function useToast(): { message: string; notify: Notify } {
  const [message, setMessage] = useState("");
  const timer = useRef<number | null>(null);

  const notify = useCallback<Notify>((text) => {
    setMessage(text);
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMessage(""), 2600);
  }, []);

  useEffect(() => () => {
    if (timer.current) window.clearTimeout(timer.current);
  }, []);

  return { message, notify };
}

export function Toast({ message }: { message: string }) {
  return (
    <div id="toast" role="status" aria-live="polite" className={`toast${message ? " show" : ""}`}>
      {message}
    </div>
  );
}

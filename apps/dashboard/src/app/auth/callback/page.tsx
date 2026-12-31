"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { completeLogin } from "../../../lib/auth";

function Callback() {
  const router = useRouter();
  const search = useSearchParams();
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    // The code can be redeemed once; React may run effects twice in development.
    if (started.current) return;
    started.current = true;
    completeLogin(new URLSearchParams(search.toString()))
      .then((next) => router.replace(next))
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)));
  }, [router, search]);

  return (
    <main className="page">
      {error ? (
        <div role="alert" className="notice error">
          <p>{error}</p>
          <a href="/">Back to the queue</a>
        </div>
      ) : (
        <p>Signing you in…</p>
      )}
    </main>
  );
}

export default function CallbackPage() {
  return (
    <Suspense fallback={<main className="page">Signing you in…</main>}>
      <Callback />
    </Suspense>
  );
}

import { Suspense } from "react";
import { QueuePage } from "./queue-page";

export default function Home() {
  return (
    <Suspense fallback={<main className="page">Loading the queue…</main>}>
      <QueuePage />
    </Suspense>
  );
}

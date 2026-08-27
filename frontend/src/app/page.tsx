import Link from "next/link";

import SystemStatus from "@/components/SystemStatus";

const pipeline = [
  "User intent",
  "Buyer Agent",
  "Merchant Agent",
  "Negotiation",
  "Risk Engine",
  "Policy Engine",
  "Payment Agent",
  "Razorpay test",
  "Order",
];

export default function LandingPage() {
  return (
    <main className="mx-auto max-w-5xl px-6 py-16">
      <header className="flex items-center justify-between">
        <span className="font-mono text-sm font-medium tracking-widest">RAZORIEL</span>
        <span className="rounded-full border border-line bg-surface px-3 py-1 text-xs text-ink-muted">
          Razorpay Buildathon 2026 · test / sandbox only
        </span>
      </header>

      <section className="mt-16">
        <h1 className="max-w-3xl text-4xl font-semibold leading-tight sm:text-5xl">
          AI Agents That Don&apos;t Just Recommend. They Transact.
        </h1>
        <p className="mt-6 max-w-2xl text-lg text-ink-muted">
          An experimental AI-native commerce platform where buyer and merchant agents
          negotiate, assess risk and safely execute transactions.
        </p>

        <div className="mt-8 flex flex-wrap gap-3">
          <Link
            href="/buyer"
            className="rounded-md bg-accent px-5 py-2.5 text-sm font-medium text-white"
          >
            Start AI purchase
          </Link>
          <Link
            href="/demo"
            className="rounded-md border border-line bg-surface px-5 py-2.5 text-sm font-medium"
          >
            Run demo
          </Link>
          <Link
            href="/architecture"
            className="rounded-md border border-line bg-surface px-5 py-2.5 text-sm font-medium"
          >
            View architecture
          </Link>
        </div>
      </section>

      <section className="mt-16 grid gap-6 md:grid-cols-[3fr_2fr]">
        <div className="rounded-lg border border-line bg-surface p-6">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
            Transaction pipeline
          </h2>
          <ol className="mt-4 space-y-2">
            {pipeline.map((step, index) => (
              <li key={step} className="flex items-center gap-3 text-sm">
                <span className="w-6 font-mono text-xs text-ink-muted">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <span>{step}</span>
              </li>
            ))}
          </ol>
        </div>
        <SystemStatus />
      </section>

      <footer className="mt-16 border-t border-line pt-6 text-xs text-ink-muted">
        Razoriel is an independent buildathon project. It is not an official Razorpay
        product and is not affiliated with Razorpay. All payments use Razorpay
        test/sandbox infrastructure or a clearly labelled local simulation.
      </footer>
    </main>
  );
}

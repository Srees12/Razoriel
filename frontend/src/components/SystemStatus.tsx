import { fetchHealth } from "@/lib/api";

function StatusRow({ label, value, tone }: { label: string; value: string; tone: "neutral" | "good" | "warn" }) {
  const toneClass =
    tone === "good"
      ? "text-state-success"
      : tone === "warn"
        ? "text-state-warning"
        : "text-ink";

  return (
    <div className="flex items-center justify-between border-b border-line py-2 last:border-b-0">
      <span className="text-sm text-ink-muted">{label}</span>
      <span className={`font-mono text-sm ${toneClass}`}>{value}</span>
    </div>
  );
}

export default async function SystemStatus() {
  const health = await fetchHealth();

  if (!health) {
    return (
      <div className="rounded-lg border border-line bg-surface p-6">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
          System status
        </h2>
        <p className="mt-3 text-sm text-state-warning">
          Backend API unreachable. Start it with <code className="font-mono">docker compose up --build</code>.
        </p>
      </div>
    );
  }

  return (
    <div className="rounded-lg border border-line bg-surface p-6">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
        System status
      </h2>
      <div className="mt-3">
        <StatusRow label="API" value={health.status} tone="good" />
        <StatusRow label="Environment" value={health.environment} tone="neutral" />
        <StatusRow
          label="Database"
          value={health.database}
          tone={health.database === "connected" ? "good" : "warn"}
        />
        <StatusRow
          label="Payment mode"
          value={health.payment_mode.replace("_", " ")}
          tone={health.payment_mode === "RAZORPAY_TEST" ? "good" : "warn"}
        />
        <StatusRow
          label="LLM"
          value={health.llm_configured ? "configured" : "not configured"}
          tone={health.llm_configured ? "good" : "warn"}
        />
        <StatusRow label="Demo mode" value={String(health.demo_mode)} tone="neutral" />
      </div>
    </div>
  );
}

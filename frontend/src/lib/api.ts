/** URL the browser uses to reach the API. */
export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

/**
 * URL used for server-side fetches. Inside Docker the API is reachable on the
 * compose network rather than on the browser's localhost.
 */
const SERVER_API_BASE_URL = process.env.API_INTERNAL_BASE_URL ?? API_BASE_URL;

export type HealthResponse = {
  status: string;
  environment: string;
  demo_mode: boolean;
  database: string;
  payment_mode: "RAZORPAY_TEST" | "LOCAL_SIMULATION";
  llm_configured: boolean;
};

export async function fetchHealth(): Promise<HealthResponse | null> {
  try {
    const baseUrl = typeof window === "undefined" ? SERVER_API_BASE_URL : API_BASE_URL;
    const response = await fetch(`${baseUrl}/api/health`, {
      cache: "no-store",
    });
    if (!response.ok) {
      return null;
    }
    return (await response.json()) as HealthResponse;
  } catch {
    return null;
  }
}

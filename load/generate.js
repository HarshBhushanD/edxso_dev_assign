import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const generateLatency = new Trend("edxso_generate_latency_ms");
const jobsAccepted = new Counter("edxso_jobs_accepted");
const rateLimited = new Counter("edxso_rate_limited_429");

const BASE_URL = __ENV.TARGET_URL || "http://127.0.0.1:8080";
const USER_PREFIX = __ENV.LOAD_USER_PREFIX || "loaduser";
const USER_DOMAIN = __ENV.LOAD_USER_DOMAIN || "example.com";
const PASSWORD = __ENV.LOAD_USER_PASSWORD || "change_me_loadtest_local_only";

export const options = {
  scenarios: {
    concurrent_50_users: {
      executor: "per-vu-iterations",
      vus: 50,
      iterations: 1,
      maxDuration: "2m",
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<2000"],
    checks: ["rate>0.95"],
  },
};

export function setup() {
  // Pre-authenticate 50 distinct users so each VU exercises its own account & balance row.
  const tokens = [];
  for (let i = 1; i <= 50; i++) {
    const email = `${USER_PREFIX}${i}@${USER_DOMAIN}`;
    const loginRes = http.post(
      `${BASE_URL}/api/auth/login`,
      JSON.stringify({ email, password: PASSWORD }),
      { headers: { "Content-Type": "application/json" } }
    );
    check(loginRes, { "login succeeded": (r) => r.status === 200 });
    tokens.push(loginRes.status === 200 ? loginRes.json().access_token : "");
  }
  return { tokens };
}

export default function (data) {
  const token = data.tokens[(__VU - 1) % data.tokens.length];
  const idemKey = `k6-vu${__VU}-iter${__ITER}-${Date.now()}`;
  const res = http.post(
    `${BASE_URL}/api/generate`,
    JSON.stringify({
      prompt: `Load test request from distinct user VU ${__VU}`,
      style_preset: "fast",
    }),
    {
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        "Idempotency-Key": idemKey,
      },
    }
  );

  generateLatency.add(res.timings.duration);
  if (res.status === 429) {
    rateLimited.add(1);
  }
  if (res.status === 200 || res.status === 202) {
    jobsAccepted.add(1);
  }

  check(res, {
    "generate accepted (200/202)": (r) => r.status === 200 || r.status === 202,
    "response includes job_id": (r) => {
      try {
        return Boolean(r.json().job_id);
      } catch {
        return false;
      }
    },
  });

  sleep(0.2);
}

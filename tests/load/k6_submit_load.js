import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  vus: 20,
  duration: "30s",
  thresholds: {
    http_req_failed: ["rate<0.05"],
    http_req_duration: ["p(95)<2000"],
  },
};

const BASE_URL = __ENV.COORDINATOR_URL || "http://127.0.0.1:8080";

export default function () {
  const res = http.get(`${BASE_URL}/health`);
  check(res, { "health status is 200": (r) => r.status === 200 });
  sleep(0.5);
}

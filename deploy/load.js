import http from 'k6/http';
import { check, sleep } from 'k6';
import { SharedArray } from 'k6/data';
import { Counter, Rate } from 'k6/metrics';

const url = (__ENV.FAHEEM_LOAD_URL || '').replace(/\/$/, '');
const vus = Number(__ENV.FAHEEM_LOAD_VUS || 20);
const thinkSeconds = Number(__ENV.FAHEEM_LOAD_THINK_SECONDS || 3);
const requirePublishedMarks = __ENV.FAHEEM_LOAD_REQUIRE_MARKS === 'true';
const correctionRows = Number(__ENV.FAHEEM_LOAD_CORRECTION_ROWS || 0);
if (!/^https?:\/\/(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?$/.test(url) || !__ENV.FAHEEM_LOAD_TOKENS) {
  throw new Error('Set an authorized staging origin and a synthetic bearer-token fixture.');
}
if (!Number.isSafeInteger(vus) || vus < 1 || !Number.isFinite(thinkSeconds) || thinkSeconds < 0) {
  throw new Error('Set a positive whole-number VU count and a nonnegative think time.');
}
if (!Number.isSafeInteger(correctionRows) || correctionRows < 0 || correctionRows === 1 || correctionRows > 5000) {
  throw new Error('Set the correction row count to match the synthetic PDF fixture.');
}

const correctionConsistency = new Rate('correction_consistency');
const witnessedUpdating = new Counter('correction_updating_reads');
const witnessedChange = new Counter('correction_changed_reads');
const witnessedFallback = new Counter('correction_fallback_reads');
const witnessedStaleEvaluation = new Counter('correction_stale_evaluation_reads');

const tokens = new SharedArray('synthetic sessions', () => {
  const fixtures = JSON.parse(open(__ENV.FAHEEM_LOAD_TOKENS));
  if (!Array.isArray(fixtures) || fixtures.length < vus || new Set(fixtures).size !== fixtures.length ||
      fixtures.some((token) => typeof token !== 'string' || !/^[a-f0-9]{64}$/.test(token))) {
    throw new Error('Supply a distinct synthetic student token for every virtual user.');
  }
  return fixtures;
});

const journeys = [
  { path: '/student/results', name: 'current_results' },
  { path: '/student/record-search', name: 'record_search' },
  { path: '/student/profile', name: 'profile' },
];
if (__ENV.FAHEEM_LOAD_CONTENT === 'true') journeys.push({ path: '/library', name: 'library' });

export const options = {
  scenarios: {
    authorized_reads: {
      executor: 'constant-vus',
      vus,
      duration: __ENV.FAHEEM_LOAD_DURATION || '30s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    checks: ['rate>0.99'],
    'http_req_duration{journey:current_results}': ['p(95)<1000'],
    'http_req_duration{journey:record_search}': ['p(95)<1000'],
    ...(correctionRows ? {
      correction_consistency: ['rate==1'],
      correction_updating_reads: ['count>0'],
      correction_changed_reads: ['count>0'],
      correction_fallback_reads: ['count>0'],
      correction_stale_evaluation_reads: ['count>0'],
    } : {}),
  },
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
};

function checkCorrection(attempts, evaluation, studentIndex) {
  if (!Array.isArray(attempts) || attempts.length !== 6 || new Set(attempts.map((row) => row.scope_id)).size !== 6) {
    return false;
  }
  const affected = studentIndex < correctionRows && studentIndex % 10 !== 0;
  const consistent = attempts.every((row) => {
    if (row.version !== 1 && row.version !== 2) return false;
    const changed = affected && row.version === 2;
    const expected = changed ? 25 + (studentIndex + row.scope_id) % 25 : 55 + (studentIndex + row.scope_id) % 46;
    return row.final_mark === expected && row.publication_version === (changed ? 2 : 1);
  });
  if (!consistent) return false;
  if (attempts.some((row) => row.phase === 'updating' && row.version === 1)) witnessedUpdating.add(1);
  if (affected && attempts.some((row) => row.version === 2)) {
    witnessedChange.add(1);
    if (evaluation?.state === 'pending' && evaluation.previous_result && evaluation.computed_at) {
      witnessedStaleEvaluation.add(1);
    }
  }
  if (studentIndex < correctionRows && !affected && attempts.some((row) => row.version === 2)) witnessedFallback.add(1);
  return true;
}

export default function () {
  const studentIndex = __VU - 1;
  const token = tokens[studentIndex];
  const journey = journeys[(__ITER + studentIndex) % journeys.length];
  const verifyMarks = (requirePublishedMarks || correctionRows) && journey.name === 'current_results';
  if (__ITER === 0 && thinkSeconds > 0) sleep(Math.random() * thinkSeconds);
  const result = http.get(`${url}/api/v1${journey.path}`, {
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/json' },
    tags: { journey: journey.name },
    redirects: 0,
    responseType: verifyMarks ? 'text' : 'none',
  });
  check(result, { 'authorized response': (response) => response.status === 200 });
  if (verifyMarks) {
    let attempts;
    let evaluation;
    if (result.status === 200) {
      try {
        attempts = result.json('attempts');
        if (correctionRows) evaluation = result.json('evaluation');
      } catch (_) {
        // A non-JSON response fails the published-mark check.
      }
    }
    check(attempts, { 'has a published mark': (rows) => Array.isArray(rows) && rows.some((row) => typeof row.final_mark === 'number') });
    if (correctionRows) correctionConsistency.add(checkCorrection(attempts, evaluation, studentIndex));
  }
  if (thinkSeconds > 0) sleep(thinkSeconds * (0.75 + Math.random() * 0.5));
}

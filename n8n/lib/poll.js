// Follows research runs until each has a result, with a cap on the number of status checks.
//
// n8n has no loop construct that can hold this, so the workflow does the waiting (a Wait node)
// and the request (an HTTP node), and these functions decide what each answer means.
//
// `response` is what the HTTP Request node returns with "full response" and "never error" on:
// { statusCode, body }, or { error } when nothing answered at all.
//
// build.js copies this file into the workflows' Code nodes, up to the exports line.

const DEFAULT_MAX_ATTEMPTS = 60;
const FINISHED = ['completed', 'completed_with_warnings', 'failed'];

function describeFailure(response) {
  const code = response && response.statusCode;
  if (code === 401) return 'the service refused the API key (401)';
  if (code === 404) return 'the service does not know this run (404)';
  if (code === 422) return 'the service rejected the ticker (422)';
  if (code === 429) return 'a daily limit is reached; try again tomorrow (429)';
  if (code === 503) return 'too many runs are waiting; try again later (503)';
  if (code) return `the service answered ${code}`;
  return 'the service did not answer';
}

// A run as the loop carries it, made from the answer to POST /research.
function newRun(ticker, response) {
  const body = (response && response.body) || {};
  const accepted = Boolean(response && response.statusCode === 202 && body.run_id);
  return {
    ticker,
    run_id: accepted ? body.run_id : null,
    status: accepted ? body.status : 'failed',
    done: !accepted,
    attempts: 0,
    summary: null,
    thesis: null,
    as_of_date: null,
    error: accepted ? null : `not submitted: ${describeFailure(response)}`,
  };
}

// One status check: the answer to GET /research/{run_id} applied to the run.
function pollStep(run, response, maxAttempts) {
  if (run.done) return run;
  // A missing or silly cap must not mean "no cap".
  const cap = Number(maxAttempts) >= 1 ? Math.floor(Number(maxAttempts)) : DEFAULT_MAX_ATTEMPTS;
  const attempts = run.attempts + 1;
  const code = response && response.statusCode;
  const body = (response && response.body) || {};

  if (code === 200 && FINISHED.includes(body.status)) {
    const errors = body.errors || [];
    return {
      ...run,
      attempts,
      done: true,
      status: body.status,
      summary: body.summary || null,
      thesis: body.thesis || null,
      as_of_date: body.as_of_date || null,
      error: body.status === 'failed' ? errors[0] || 'the run failed' : null,
    };
  }
  // These will not get better by asking again.
  if ([401, 404, 422].includes(code)) {
    return { ...run, attempts, done: true, status: 'failed', error: describeFailure(response) };
  }
  const waiting = code === 200;
  if (attempts >= cap) {
    const last = waiting ? `still ${body.status}` : describeFailure(response);
    return {
      ...run,
      attempts,
      done: true,
      status: 'timed_out',
      error: `no result after ${cap} checks (${last})`,
    };
  }
  // Queued, running, or a passing fault (tunnel hiccup, 502).
  return { ...run, attempts, status: waiting ? body.status : run.status };
}

// --- exports (not copied into n8n) ---
module.exports = { DEFAULT_MAX_ATTEMPTS, newRun, pollStep };

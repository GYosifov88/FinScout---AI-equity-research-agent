const test = require('node:test');
const assert = require('node:assert/strict');

const { DEFAULT_MAX_ATTEMPTS, newRun, pollStep } = require('../lib/poll');
const {
  TELEGRAM_LIMIT,
  DISCLAIMER,
  formatRun,
  formatDigest,
  formatThesis,
  sheetRows,
} = require('../lib/digest');
const { parseWatchlist, parseRequest } = require('../lib/tickers');

const ACCEPTED = { statusCode: 202, body: { run_id: 'abc', status: 'queued' } };
const RUNNING = { statusCode: 200, body: { status: 'running' } };
const SUMMARY = {
  headline: 'Revenue grew 18.0%.',
  confidence: 0.8,
  top_risk: 'Competition is strong.',
  filing_url: 'https://www.sec.gov/Archives/x.htm',
};
const THESIS = {
  headline: SUMMARY.headline,
  sections: [
    { title: 'What the company does', claims: ['It sells phones.'] },
    { title: 'Recent trend', claims: ['Revenue grew 18.0%.', 'Margins widened.'] },
    { title: 'Bull case', claims: ['Services keep growing.'] },
    { title: 'Bear case', claims: [] },
    { title: 'Key risks', claims: ['Competition is strong.'] },
    { title: 'Valuation in context', claims: ['The P/E is 30.'] },
  ],
};
const FINISHED = {
  statusCode: 200,
  body: {
    status: 'completed',
    summary: SUMMARY,
    thesis: THESIS,
    as_of_date: '2026-12-10',
    errors: [],
  },
};

function poll(responses, maxAttempts) {
  let run = newRun('AAPL', ACCEPTED);
  for (const response of responses) run = pollStep(run, response, maxAttempts);
  return run;
}

test('an accepted request starts a run to poll', () => {
  const run = newRun('AAPL', ACCEPTED);
  assert.deepEqual([run.run_id, run.status, run.done, run.attempts], ['abc', 'queued', false, 0]);
});

test('a refused or unanswered request is a failed run, not polled', () => {
  const cases = [
    [{ statusCode: 401, body: { detail: 'x' } }, /API key/],
    [{ statusCode: 422, body: {} }, /ticker/],
    [{ statusCode: 429, body: { detail: 'x' } }, /daily limit/],
    [{ statusCode: 503, body: { detail: 'x' } }, /try again later/],
    [{ statusCode: 502, body: '<html>' }, /502/],
    [{ error: { message: 'ECONNREFUSED' } }, /did not answer/],
  ];
  for (const [response, reason] of cases) {
    const run = newRun('AAPL', response);
    assert.deepEqual([run.status, run.done, run.run_id], ['failed', true, null]);
    assert.match(run.error, reason);
  }
});

test('polling goes on while the run is queued or running, then keeps the result', () => {
  const waiting = poll([RUNNING, RUNNING], 5);
  assert.deepEqual([waiting.done, waiting.status, waiting.attempts], [false, 'running', 2]);

  const done = poll([RUNNING, RUNNING, FINISHED], 5);
  assert.deepEqual([done.done, done.status, done.attempts], [true, 'completed', 3]);
  assert.deepEqual(done.summary, SUMMARY);
  assert.equal(done.error, null);
});

test('polling stops at the cap', () => {
  assert.equal(poll([RUNNING, RUNNING], 3).done, false);

  const run = poll([RUNNING, RUNNING, RUNNING], 3);
  assert.deepEqual([run.done, run.status, run.attempts], [true, 'timed_out', 3]);
  assert.match(run.error, /3 checks \(still running\)/);
});

test('a result on the last allowed check still counts', () => {
  assert.equal(poll([RUNNING, RUNNING, FINISHED], 3).status, 'completed');
});

test('a missing or nonsensical cap falls back to the default', () => {
  for (const cap of [undefined, null, '', 0, -1, 'many', NaN]) {
    const run = poll(Array(DEFAULT_MAX_ATTEMPTS).fill(RUNNING), cap);
    assert.deepEqual([run.done, run.attempts], [true, DEFAULT_MAX_ATTEMPTS], `cap ${cap}`);
  }
});

test('passing faults are retried, and still count towards the cap', () => {
  const faults = [{ statusCode: 502, body: '' }, { error: {} }];
  assert.equal(poll([...faults, FINISHED], 5).status, 'completed');

  const run = poll(faults, 2);
  assert.equal(run.status, 'timed_out');
  assert.match(run.error, /did not answer/);
});

test('a refused key or unknown run stops at once', () => {
  for (const statusCode of [401, 404]) {
    const run = poll([{ statusCode, body: {} }], 5);
    assert.deepEqual([run.done, run.status, run.attempts], [true, 'failed', 1]);
  }
});

test('a failed run carries its first error', () => {
  const run = poll(
    [{ statusCode: 200, body: { status: 'failed', errors: ['no such ticker', 'more'] } }],
    5,
  );
  assert.deepEqual([run.status, run.error], ['failed', 'no such ticker']);
});

test('a finished run is not changed by later answers', () => {
  const done = poll([FINISHED], 5);
  assert.deepEqual(pollStep(done, { error: {} }, 5), done);
});

test('a ticker block has headline, status, confidence, top risk and link', () => {
  assert.equal(
    formatRun(poll([FINISHED], 5)),
    '<b>AAPL</b> · completed · confidence 80%\n' +
      'Revenue grew 18.0%.\n' +
      'Top risk: Competition is strong.\n' +
      '<a href="https://www.sec.gov/Archives/x.htm">Latest filing</a>',
  );
});

test('missing summary fields are said to be missing', () => {
  const text = formatRun({ ticker: 'KO', status: 'completed_with_warnings', summary: null });
  assert.match(text, /completed with warnings · confidence n\/a/);
  assert.match(text, /No headline passed the checks/);
  assert.match(text, /Top risk: none passed the checks/);
  assert.doesNotMatch(text, /<a /);
});

test('a run without a report says why', () => {
  const failed = formatRun({ ticker: 'XX', status: 'failed', error: 'no such ticker' });
  assert.equal(failed, '<b>XX</b> · failed\nno such ticker');

  const late = formatRun(poll([RUNNING], 1));
  assert.match(late, /no result yet\nno result after 1 checks/);
  assert.match(late, /Ask for it again later/);
});

test('text from the service is escaped, and only https links are used', () => {
  const text = formatRun({
    ticker: 'AAPL',
    status: 'completed',
    summary: { headline: 'R&D <b>up</b>', top_risk: 'a > b', filing_url: 'javascript:alert(1)' },
  });
  assert.match(text, /R&amp;D &lt;b&gt;up&lt;\/b&gt;/);
  assert.match(text, /a &gt; b/);
  assert.doesNotMatch(text, /javascript/);
});

test('a digest has a title, every ticker and the disclaimer', () => {
  const runs = [poll([FINISHED], 5), { ticker: 'KO', status: 'failed', error: 'x' }];
  const messages = formatDigest(runs, 'FinScout digest, 2026-12-10');
  assert.equal(messages.length, 1);
  assert.match(messages[0], /^<b>FinScout digest, 2026-12-10<\/b>/);
  assert.match(messages[0], /<b>AAPL<\/b>[\s\S]*<b>KO<\/b>/);
  assert.ok(messages[0].endsWith(`<i>${DISCLAIMER}</i>`));
});

test('a long digest is split between tickers, within the Telegram limit', () => {
  const long = { ...SUMMARY, headline: 'x'.repeat(2000), top_risk: '&'.repeat(2000) };
  const runs = Array.from({ length: 12 }, (_, i) => ({
    ticker: `T${i}`,
    status: 'completed',
    summary: long,
  }));
  const messages = formatDigest(runs, 'FinScout');
  assert.ok(messages.length > 1);
  for (const message of messages) assert.ok(message.length <= TELEGRAM_LIMIT);
  const all = messages.join('\n\n');
  for (const run of runs) assert.ok(all.includes(`<b>${run.ticker}</b>`));
});

test('the sheet gets one row per ticker, with the same columns', () => {
  const rows = sheetRows(
    [poll([FINISHED], 5), { ticker: 'KO', status: 'failed', error: 'x', run_id: null }],
    '2026-12-10',
  );
  assert.deepEqual(rows[0], {
    date: '2026-12-10',
    ticker: 'AAPL',
    status: 'completed',
    confidence: 0.8,
    headline: SUMMARY.headline,
    top_risk: SUMMARY.top_risk,
    link: SUMMARY.filing_url,
    run_id: 'abc',
    error: '',
  });
  assert.deepEqual(Object.keys(rows[1]), Object.keys(rows[0]));
});

test('the watchlist is split, tidied and checked', () => {
  assert.deepEqual(parseWatchlist(' aapl, MSFT;brk-b  BRK.B\nAAPL, 123 TOOLONG '), {
    tickers: ['AAPL', 'MSFT', 'BRK.B'],
    invalid: ['123', 'TOOLONG'],
  });
  assert.deepEqual(parseWatchlist(undefined), { tickers: [], invalid: [] });
});

test('a message is read as one ticker or not at all', () => {
  for (const text of ['aapl', ' $AAPL ', '/research AAPL', '/research@my_bot aapl']) {
    assert.equal(parseRequest(text), 'AAPL', text);
  }
  for (const text of ['', '/start', 'AAPL MSFT', 'what about apple?', 'ſ', undefined]) {
    assert.equal(parseRequest(text), null, String(text));
  }
});

function thesisRun(sections, headline = 'Headline.') {
  return { ticker: 'AAPL', status: 'completed', summary: SUMMARY, thesis: { headline, sections } };
}

// Every tag that opens in a message closes in it, and no entity is cut.
function assertSendable(messages) {
  for (const message of messages) {
    assert.ok(message.length <= TELEGRAM_LIMIT, `${message.length} characters`);
    for (const tag of ['b', 'i', 'a']) {
      const opened = message.match(new RegExp(`<${tag}[ >]`, 'g')) || [];
      const closed = message.match(new RegExp(`</${tag}>`, 'g')) || [];
      assert.equal(opened.length, closed.length, `<${tag}>`);
    }
    assert.doesNotMatch(message.replace(/&(amp|lt|gt|quot);/g, ''), /&/);
  }
}

test('a reply on demand has every section and the filing link, in one message if it fits', () => {
  assert.deepEqual(formatThesis(poll([FINISHED], 5)), [
    [
      '<b>AAPL</b> · completed · confidence 80% · as of 2026-12-10',
      '<b>Revenue grew 18.0%.</b>',
      '<b>What the company does</b>\n• It sells phones.',
      '<b>Recent trend</b>\n• Revenue grew 18.0%.\n• Margins widened.',
      '<b>Bull case</b>\n• Services keep growing.',
      '<b>Bear case</b>\n<i>No supported claims.</i>',
      '<b>Key risks</b>\n• Competition is strong.',
      '<b>Valuation in context</b>\n• The P/E is 30.',
      '<a href="https://www.sec.gov/Archives/x.htm">Latest filing</a>\n' +
        `<i>${DISCLAIMER}</i>`,
    ].join('\n\n'),
  ]);
});

test('a long thesis is split between sections, and nothing is lost', () => {
  const sections = THESIS.sections.map(({ title }, s) => ({
    title,
    claims: Array.from({ length: 4 }, (_, c) => `Claim ${s}.${c} ${'word '.repeat(80)}end.`),
  }));

  const messages = formatThesis(thesisRun(sections));

  assert.ok(messages.length > 1);
  assertSendable(messages);
  const all = messages.join('\n\n');
  sections.forEach(({ title }, s) => {
    // The heading travels with its claims.
    const home = messages.find((m) => m.includes(`<b>${title}</b>`));
    for (let c = 0; c < 4; c += 1) assert.ok(home.includes(`Claim ${s}.${c} `));
  });
  assert.ok(all.endsWith(`<i>${DISCLAIMER}</i>`));
});

test('a section longer than a message is split between its claims', () => {
  const claims = Array.from({ length: 30 }, (_, i) => `Risk ${i}: ${'x'.repeat(300)}.`);

  const messages = formatThesis(thesisRun([{ title: 'Key risks', claims }]));

  assert.ok(messages.length > 1);
  assertSendable(messages);
  const bullets = messages.join('\n').match(/• Risk \d+:/g);
  assert.deepEqual(
    bullets,
    claims.map((_, i) => `• Risk ${i}:`),
  );
});

test('even a single enormous claim or headline is sent whole, in sendable pieces', () => {
  const awkward = '"&<> '.repeat(1500); // grows a lot when escaped
  const unbroken = 'y'.repeat(9000); // nowhere to cut

  for (const text of [awkward, unbroken]) {
    const messages = formatThesis(thesisRun([{ title: 'Bull case', claims: [text] }], text));
    assertSendable(messages);
    const letters = (s) => (s.match(/y|&quot;|"/g) || []).length;
    const sent = messages.join('').replace(/<a [^>]*>/g, '');
    assert.equal(letters(sent), 2 * letters(text));
  }
});

test('thesis text from the service is escaped', () => {
  const [message] = formatThesis(
    thesisRun([{ title: 'R&D', claims: ['<script> & more'] }], 'a < b'),
  );
  assert.match(message, /<b>a &lt; b<\/b>/);
  assert.match(message, /<b>R&amp;D<\/b>\n• &lt;script&gt; &amp; more/);
});

test('without a thesis the reply is the short form', () => {
  const failed = { ticker: 'XX', status: 'failed', error: 'no such ticker' };
  const stored = { ticker: 'AAPL', status: 'completed', summary: SUMMARY, thesis: null };
  for (const run of [failed, stored, poll([RUNNING], 1)]) {
    assert.deepEqual(formatThesis(run), formatDigest([run], 'FinScout'));
  }
});

test('the digest stays short even when a run carries the whole thesis', () => {
  const [message] = formatDigest([poll([FINISHED], 5)], 'FinScout digest');
  assert.doesNotMatch(message, /Bull case|Services keep growing/);
});

test('warnings are listed after the sections, and only when there are some', () => {
  const run = thesisRun(THESIS.sections);
  for (const warnings of [undefined, []]) {
    run.thesis.warnings = warnings;
    assert.doesNotMatch(formatThesis(run).join(), /Issues/);
  }

  run.thesis.warnings = ['Bull case: 1 claim removed (unsupported)'];
  const [message] = formatThesis(run);
  assert.match(
    message,
    /The P\/E is 30\.\n\n<b>Issues<\/b>\n• Bull case: 1 claim removed \(unsupported\)\n\n<a /,
  );
});

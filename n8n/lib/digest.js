// Turns finished runs (see poll.js) into Telegram messages and Google Sheet rows.
//
// Messages are Telegram HTML, so everything that came from the service is escaped.
//
// build.js copies this file into the workflows' Code nodes, up to the exports line.

const TELEGRAM_LIMIT = 4096;
const MAX_FIELD = 600; // characters of a headline, risk or error, so one ticker fits easily
const DISCLAIMER = 'Educational, not financial advice.';

const STATUS_LABELS = {
  completed: 'completed',
  completed_with_warnings: 'completed with warnings',
  failed: 'failed',
  timed_out: 'no result yet',
};

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// Cut before escaping, so no entity is ever split.
function shorten(text, limit = MAX_FIELD) {
  const flat = String(text).split(/\s+/).join(' ').trim();
  return flat.length <= limit ? flat : `${flat.slice(0, limit - 3)}...`;
}

function hasReport(run) {
  return run.status === 'completed' || run.status === 'completed_with_warnings';
}

function formatConfidence(value) {
  return typeof value === 'number' ? `${Math.round(value * 100)}%` : 'n/a';
}

function formatRun(run) {
  const status = STATUS_LABELS[run.status] || run.status;
  const title = `<b>${escapeHtml(run.ticker)}</b> · ${escapeHtml(status)}`;
  if (!hasReport(run)) {
    const lines = [title, escapeHtml(shorten(run.error || 'no report'))];
    if (run.status === 'timed_out') lines.push('Ask for it again later; the run may still finish.');
    return lines.join('\n');
  }
  const summary = run.summary || {};
  const lines = [
    `${title} · confidence ${formatConfidence(summary.confidence)}`,
    escapeHtml(shorten(summary.headline || 'No headline passed the checks.')),
    `Top risk: ${escapeHtml(shorten(summary.top_risk || 'none passed the checks'))}`,
  ];
  if (/^https:\/\//.test(summary.filing_url || '')) {
    lines.push(`<a href="${escapeHtml(summary.filing_url)}">Latest filing</a>`);
  }
  return lines.join('\n');
}

// One or more messages, split between tickers to stay within Telegram's limit.
function formatDigest(runs, title) {
  const blocks = [
    `<b>${escapeHtml(title)}</b>`,
    ...runs.map(formatRun),
    `<i>${DISCLAIMER}</i>`,
  ];
  const messages = [];
  for (const block of blocks) {
    const last = messages.length - 1;
    if (last >= 0 && messages[last].length + 2 + block.length <= TELEGRAM_LIMIT) {
      messages[last] += `\n\n${block}`;
    } else {
      messages.push(block);
    }
  }
  return messages;
}

// One row per ticker. The keys are the sheet's column headers.
function sheetRows(runs, date) {
  return runs.map((run) => {
    const summary = run.summary || {};
    return {
      date,
      ticker: run.ticker,
      status: run.status,
      confidence: typeof summary.confidence === 'number' ? summary.confidence : '',
      headline: summary.headline || '',
      top_risk: summary.top_risk || '',
      link: summary.filing_url || '',
      run_id: run.run_id || '',
      error: run.error || '',
    };
  });
}

// --- exports (not copied into n8n) ---
module.exports = { TELEGRAM_LIMIT, DISCLAIMER, formatRun, formatDigest, sheetRows };

// Turns finished runs (see poll.js) into Telegram messages and Google Sheet rows:
// a short block per ticker for the digest, the whole thesis for a reply on demand.
//
// Messages are Telegram HTML, so everything that came from the service is escaped.
//
// build.js copies this file into the workflows' Code nodes, up to the exports line.

const TELEGRAM_LIMIT = 4096;
const MAX_FIELD = 600; // characters of a headline, risk or error, so one ticker fits easily
// A longer claim is split. Escaping can make text six times longer, and this still fits.
const MAX_PIECE = 600;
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

function formatTitle(run) {
  const status = STATUS_LABELS[run.status] || run.status;
  return `<b>${escapeHtml(run.ticker)}</b> · ${escapeHtml(status)}`;
}

function filingLink(run) {
  const url = (run.summary && run.summary.filing_url) || '';
  return /^https:\/\//.test(url) ? `<a href="${escapeHtml(url)}">Latest filing</a>` : null;
}

function formatRun(run) {
  const title = formatTitle(run);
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
  const link = filingLink(run);
  if (link) lines.push(link);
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

// Text cut into pieces of at most `limit` characters, between words where possible.
function pieces(text, limit = MAX_PIECE) {
  let rest = String(text).split(/\s+/).join(' ').trim();
  const parts = [];
  while (rest.length > limit) {
    const space = rest.lastIndexOf(' ', limit);
    const cut = space > 0 ? space : limit;
    parts.push(rest.slice(0, cut));
    rest = rest.slice(cut).trim();
  }
  parts.push(rest);
  return parts;
}

// A section as lines that may be put in separate messages. The heading stays with the first.
function sectionLines(section) {
  const lines = section.claims.length
    ? section.claims.flatMap((claim) =>
        pieces(claim).map((part, i) => `${i ? '' : '• '}${escapeHtml(part)}`),
      )
    : ['<i>No supported claims.</i>'];
  lines[0] = `<b>${escapeHtml(section.title)}</b>\n${lines[0]}`;
  return lines;
}

// Blocks (lists of lines) packed into as few messages as the limit allows. A block that fits
// in one message is never split; a longer one is split between its lines.
function pack(blocks) {
  const messages = [];
  let current = '';
  const add = (text, separator) => {
    if (current && current.length + separator.length + text.length > TELEGRAM_LIMIT) {
      messages.push(current);
      current = '';
    }
    current = current ? `${current}${separator}${text}` : text;
  };
  for (const lines of blocks) {
    const whole = lines.join('\n');
    if (whole.length <= TELEGRAM_LIMIT) add(whole, '\n\n');
    else lines.forEach((line, i) => add(line, i ? '\n' : '\n\n'));
  }
  if (current) messages.push(current);
  return messages;
}

// The reply to a request for one ticker: every section of the thesis, over as many messages
// as it takes. Without a thesis (a failed run, or one stored before the service returned it)
// it is the short form.
function formatThesis(run) {
  const thesis = hasReport(run) ? run.thesis : null;
  if (!thesis) return formatDigest([run], 'FinScout');
  const summary = run.summary || {};
  const asOf = run.as_of_date ? ` · as of ${escapeHtml(run.as_of_date)}` : '';
  const headline = pieces(thesis.headline || 'No headline passed the checks.');
  const link = filingLink(run);
  const warnings = thesis.warnings || [];
  return pack([
    [`${formatTitle(run)} · confidence ${formatConfidence(summary.confidence)}${asOf}`],
    headline.map((part) => `<b>${escapeHtml(part)}</b>`),
    ...thesis.sections.map(sectionLines),
    ...(warnings.length ? [sectionLines({ title: 'Issues', claims: warnings })] : []),
    [...(link ? [link] : []), `<i>${DISCLAIMER}</i>`],
  ]);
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
module.exports = {
  TELEGRAM_LIMIT,
  DISCLAIMER,
  formatRun,
  formatDigest,
  formatThesis,
  sheetRows,
};

// Reads tickers from the watchlist setting and from a Telegram message.
//
// build.js copies this file into the workflows' Code nodes, up to the exports line.

// The same shape the API accepts.
const TICKER = /^[A-Z]{1,5}([.-][A-Z])?$/;

function normalise(text) {
  const raw = String(text).trim();
  // ASCII first: toUpperCase() turns some other letters into A-Z.
  if (!/^[A-Za-z.-]+$/.test(raw)) return null;
  const ticker = raw.toUpperCase();
  return TICKER.test(ticker) ? ticker.replace('-', '.') : null;
}

// "AAPL, MSFT KO" -> tickers without repeats, and whatever was not one.
function parseWatchlist(text) {
  const tickers = [];
  const invalid = [];
  for (const word of String(text || '').split(/[\s,;]+/).filter(Boolean)) {
    const ticker = normalise(word);
    if (!ticker) invalid.push(word);
    else if (!tickers.includes(ticker)) tickers.push(ticker);
  }
  return { tickers, invalid };
}

// "AAPL", "$AAPL", "/research AAPL" -> "AAPL"; anything else -> null.
function parseRequest(text) {
  const rest = String(text || '')
    .trim()
    .replace(/^\/research(@\w+)?\s+/i, '')
    .replace(/^\$/, '');
  return normalise(rest);
}

// --- exports (not copied into n8n) ---
module.exports = { parseWatchlist, parseRequest };

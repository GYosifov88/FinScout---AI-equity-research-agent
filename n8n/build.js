// Writes the two importable workflows to workflows/, with the code from lib/ inside them.
//
//   node n8n/build.js           rewrite the JSON
//   node n8n/build.js --check   fail if the JSON does not match the sources
//
// Edit this file or lib/, not the JSON. The templates hold no secrets: credentials are
// referenced by a placeholder ID and settings are the REPLACE_... values in the Config node.

const fs = require('node:fs');
const path = require('node:path');

const OUT = path.join(__dirname, 'workflows');
const TIMEZONE = 'Europe/Sofia';

const CREDENTIALS = {
  api: { httpHeaderAuth: { id: 'REPLACE_ME', name: 'FinScout API key' } },
  telegram: { telegramApi: { id: 'REPLACE_ME', name: 'FinScout Telegram bot' } },
  sheets: { googleSheetsOAuth2Api: { id: 'REPLACE_ME', name: 'FinScout Google Sheets' } },
};

function library(name) {
  const source = fs.readFileSync(path.join(__dirname, 'lib', name), 'utf8').replace(/\r\n/g, '\n');
  return source.split('// --- exports')[0].trim();
}

// An expression reading a setting from the Config node.
const config = (key) => `$('Config').first().json.${key}`;

function node(name, type, typeVersion, position, parameters, extra = {}) {
  const id = name.toLowerCase().replace(/[^a-z0-9]+/g, '-');
  return { parameters, id, name, type: `n8n-nodes-base.${type}`, typeVersion, position, ...extra };
}

function code(name, position, libs, body) {
  const jsCode = [...libs.map(library), body.trim()].join('\n\n');
  return node(name, 'code', 2, position, { jsCode });
}

function settings(position, values, includeOtherFields = false) {
  const assignments = Object.entries(values).map(([name, value]) => ({
    id: name,
    name,
    value,
    type: typeof value === 'number' ? 'number' : 'string',
  }));
  return node('Config', 'set', 3.4, position, {
    assignments: { assignments },
    includeOtherFields,
    options: {},
  });
}

// True goes to the first output, false to the second.
function condition(name, position, expression) {
  return node(name, 'if', 2.2, position, {
    conditions: {
      options: { caseSensitive: true, leftValue: '', typeValidation: 'strict', version: 2 },
      conditions: [
        {
          id: 'condition',
          leftValue: `={{ ${expression} }}`,
          rightValue: '',
          operator: { type: 'boolean', operation: 'true', singleValue: true },
        },
      ],
      combinator: 'and',
    },
    options: {},
  });
}

// Answers { statusCode, body } for any status, and { error } if nothing answered.
function request(name, position, parameters, extra = {}) {
  return node(
    name,
    'httpRequest',
    4.2,
    position,
    {
      ...parameters,
      options: {
        timeout: 20000,
        response: { response: { fullResponse: true, neverError: true } },
      },
    },
    { onError: 'continueRegularOutput', ...extra },
  );
}

const withKey = { authentication: 'genericCredentialType', genericAuthType: 'httpHeaderAuth' };

function healthCheck(position) {
  return request(
    'Health check',
    position,
    { url: `={{ ${config('baseUrl')} }}/health` },
    { retryOnFail: true, maxTries: 3, waitBetweenTries: 5000 },
  );
}

function online(position) {
  return condition(
    'Online?',
    position,
    "$json.statusCode === 200 && !!$json.body && $json.body.status === 'ok'",
  );
}

function telegram(name, position, text) {
  return node(
    name,
    'telegram',
    1.2,
    position,
    {
      chatId: `={{ ${config('chatId')} }}`,
      text,
      additionalFields: {
        appendAttribution: false,
        parse_mode: 'HTML',
        disable_web_page_preview: true,
      },
    },
    { credentials: CREDENTIALS.telegram, retryOnFail: true, maxTries: 3, waitBetweenTries: 5000 },
  );
}

const OFFLINE =
  'FinScout offline: the research service did not answer. ' +
  'Check that the PC is awake, the service is running and the tunnel is up.';

// From a list of tickers (the Tickers node) to a finished run for each:
// submit them all, then wait and check until every one is done or has used up its attempts.
// The service queues the runs and works through them one at a time.
function researchChain([x, y]) {
  const nodes = [
    request(
      'Submit',
      [x, y],
      {
        method: 'POST',
        url: `={{ ${config('baseUrl')} }}/research`,
        ...withKey,
        sendBody: true,
        specifyBody: 'json',
        jsonBody: '={{ JSON.stringify({ ticker: $json.ticker }) }}',
      },
      { credentials: CREDENTIALS.api },
    ),
    code(
      'Start runs',
      [x + 220, y],
      ['poll.js'],
      `
const tickers = $('Tickers').all();
return $input.all().map((item, i) => ({ json: newRun(tickers[i].json.ticker, item.json) }));
`,
    ),
    node(
      'Wait',
      'wait',
      1.1,
      [x + 440, y],
      { amount: `={{ ${config('pollSeconds')} }}`, unit: 'seconds' },
      { webhookId: 'finscout-poll-wait' },
    ),
    // Finished runs are asked about again too; pollStep ignores the answer.
    request(
      'Get status',
      [x + 660, y],
      { url: `={{ ${config('baseUrl')} }}/research/{{ $json.run_id || 'none' }}`, ...withKey },
      { credentials: CREDENTIALS.api },
    ),
    code(
      'Poll step',
      [x + 880, y],
      ['poll.js'],
      `
const runs = $('Wait').all(0, $runIndex);
const cap = ${config('maxAttempts')};
return $input.all().map((item, i) => ({ json: pollStep(runs[i].json, item.json, cap) }));
`,
    ),
    condition('All done?', [x + 1100, y], '$input.all().every((item) => item.json.done)'),
  ];
  const links = [
    ['Submit', 'Start runs'],
    ['Start runs', 'Wait'],
    ['Wait', 'Get status'],
    ['Get status', 'Poll step'],
    ['Poll step', 'All done?'],
    ['All done?', 'Wait', 1],
  ];
  return { nodes, links };
}

// links: [from, to, output of `from` (default 0)]
function workflow(name, nodes, links) {
  const connections = {};
  for (const [from, to, output = 0] of links) {
    connections[from] ??= { main: [] };
    const outputs = connections[from].main;
    while (outputs.length <= output) outputs.push([]);
    outputs[output].push({ node: to, type: 'main', index: 0 });
  }
  return {
    name,
    nodes,
    connections,
    active: false,
    settings: { executionOrder: 'v1', timezone: TIMEZONE },
    pinData: {},
  };
}

function dailyDigest() {
  const chain = researchChain([1320, 300]);
  const nodes = [
    node('Weekdays 08:00', 'scheduleTrigger', 1.2, [0, 300], {
      rule: { interval: [{ field: 'cronExpression', expression: '0 8 * * 1-5' }] },
    }),
    settings([220, 300], {
      baseUrl: 'https://REPLACE_WITH_TUNNEL_HOSTNAME',
      chatId: 'REPLACE_WITH_TELEGRAM_CHAT_ID',
      sheetId: 'REPLACE_WITH_GOOGLE_SHEET_ID',
      watchlist: 'AAPL, MSFT, KO',
      pollSeconds: 30,
      maxAttempts: 60,
    }),
    healthCheck([440, 300]),
    online([660, 300]),
    telegram('Send offline notice', [880, 480], OFFLINE),
    code(
      'Tickers',
      [1100, 300],
      ['tickers.js'],
      `
const { tickers, invalid } = parseWatchlist(${config('watchlist')});
if (invalid.length || !tickers.length) {
  throw new Error(\`Fix the watchlist in the Config node: \${invalid.join(', ') || 'it is empty'}\`);
}
return tickers.map((ticker) => ({ json: { ticker } }));
`,
    ),
    ...chain.nodes,
    code(
      'Format digest',
      [2640, 200],
      ['digest.js'],
      `
const runs = $input.all().map((item) => item.json);
const title = \`FinScout digest, \${$now.toFormat('yyyy-MM-dd')}\`;
return formatDigest(runs, title).map((text) => ({ json: { text } }));
`,
    ),
    telegram('Send digest', [2860, 200], '={{ $json.text }}'),
    code(
      'Sheet rows',
      [2640, 420],
      ['digest.js'],
      `
const runs = $input.all().map((item) => item.json);
return sheetRows(runs, $now.toFormat('yyyy-MM-dd')).map((json) => ({ json }));
`,
    ),
    node(
      'Append to sheet',
      'googleSheets',
      4.5,
      [2860, 420],
      {
        operation: 'append',
        documentId: { __rl: true, mode: 'id', value: `={{ ${config('sheetId')} }}` },
        sheetName: { __rl: true, mode: 'name', value: 'Runs' },
        columns: { mappingMode: 'autoMapInputData', value: {}, matchingColumns: [], schema: [] },
        // RAW: text written by a model must never be read as a formula.
        options: { cellFormat: 'RAW' },
      },
      { credentials: CREDENTIALS.sheets, retryOnFail: true, maxTries: 3, waitBetweenTries: 5000 },
    ),
  ];
  const links = [
    ['Weekdays 08:00', 'Config'],
    ['Config', 'Health check'],
    ['Health check', 'Online?'],
    ['Online?', 'Tickers', 0],
    ['Online?', 'Send offline notice', 1],
    ['Tickers', 'Submit'],
    ...chain.links,
    // Two branches, so a Telegram failure does not decide what gets logged.
    ['All done?', 'Format digest', 0],
    ['All done?', 'Sheet rows', 0],
    ['Format digest', 'Send digest'],
    ['Sheet rows', 'Append to sheet'],
  ];
  return workflow('FinScout A - weekday digest', nodes, links);
}

function onDemand() {
  const chain = researchChain([1540, 300]);
  const nodes = [
    node(
      'Telegram message',
      'telegramTrigger',
      1.1,
      [0, 300],
      { updates: ['message'], additionalFields: {} },
      { credentials: CREDENTIALS.telegram, webhookId: 'finscout-telegram' },
    ),
    settings(
      [220, 300],
      {
        baseUrl: 'https://REPLACE_WITH_TUNNEL_HOSTNAME',
        chatId: 'REPLACE_WITH_TELEGRAM_CHAT_ID',
        pollSeconds: 15,
        maxAttempts: 80,
      },
      true,
    ),
    // Anyone can message a bot, and a run costs money: other chats get no answer at all.
    code(
      'Read request',
      [440, 300],
      ['tickers.js'],
      `
const { message } = $input.first().json;
if (!message || String(message.chat.id) !== String(${config('chatId')})) return [];
return [{ json: { ticker: parseRequest(message.text) } }];
`,
    ),
    condition('Is a ticker?', [660, 300], '!!$json.ticker'),
    telegram('Send usage', [880, 480], 'Send one ticker, for example AAPL or /research AAPL.'),
    healthCheck([880, 300]),
    online([1100, 300]),
    telegram('Send offline notice', [1320, 480], OFFLINE),
    code(
      'Tickers',
      [1320, 300],
      [],
      `return [{ json: { ticker: $('Read request').first().json.ticker } }];`,
    ),
    ...chain.nodes,
    code(
      'Format reply',
      [2860, 300],
      ['digest.js'],
      `
const runs = $input.all().map((item) => item.json);
return formatDigest(runs, 'FinScout').map((text) => ({ json: { text } }));
`,
    ),
    telegram('Send reply', [3080, 300], '={{ $json.text }}'),
  ];
  const links = [
    ['Telegram message', 'Config'],
    ['Config', 'Read request'],
    ['Read request', 'Is a ticker?'],
    ['Is a ticker?', 'Health check', 0],
    ['Is a ticker?', 'Send usage', 1],
    ['Health check', 'Online?'],
    ['Online?', 'Tickers', 0],
    ['Online?', 'Send offline notice', 1],
    ['Tickers', 'Submit'],
    ...chain.links,
    ['All done?', 'Format reply', 0],
    ['Format reply', 'Send reply'],
  ];
  return workflow('FinScout B - on demand from Telegram', nodes, links);
}

const FILES = {
  'a-weekday-digest.json': dailyDigest,
  'b-on-demand.json': onDemand,
};

function main(check) {
  fs.mkdirSync(OUT, { recursive: true });
  const stale = [];
  for (const [file, build] of Object.entries(FILES)) {
    const target = path.join(OUT, file);
    const json = `${JSON.stringify(build(), null, 2)}\n`;
    if (!check) fs.writeFileSync(target, json);
    else if (!fs.existsSync(target) || fs.readFileSync(target, 'utf8').replace(/\r\n/g, '\n') !== json) {
      stale.push(file);
    }
  }
  if (stale.length) {
    console.error(`Out of date, run "node n8n/build.js": ${stale.join(', ')}`);
    process.exitCode = 1;
  }
}

main(process.argv.includes('--check'));

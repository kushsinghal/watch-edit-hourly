const accounts = document.querySelector('#accounts');
const providers = document.querySelector('#providers');
const template = document.querySelector('#account-template');
const notice = document.querySelector('#notice');
const stats = document.querySelector('#stats');
const save = document.querySelector('#save');
const run = document.querySelector('#run');
const form = document.querySelector('#settings');
const tabs = [...document.querySelectorAll('[role=tab]')];
const primary = document.querySelector('#primary-provider');
const convert = document.querySelector('#convert');
const replace = document.querySelector('#replace');
const singleConvert = document.querySelector('#single-convert');
const singleUrl = document.querySelector('#single-url');
const singleResult = document.querySelector('#single-result');
const checkIssue = document.querySelector('#check-issue');
const affiliateStatus = document.querySelector('#affiliate-status');
const stop = document.querySelector('#stop');
const jobState = document.querySelector('#job-state');
const conversionProgress = document.querySelector('#conversion-progress');
const saveStatus = document.querySelector('#save-status');
const importButton = document.querySelector('#import-watches');
const deallootImport = document.querySelector('#dealloot-import');
const deallootSections = {'personal-care': 'Personal Care', electronics: 'Electronics', grocery: 'Grocery', other: 'Other Deals'};
let importingDealLoot = false;
const importLinks = document.querySelector('#import-links');
const importResult = document.querySelector('#import-result');
const importRejected = document.querySelector('#import-rejected');
let revision;
let latest;
let actionBusy = false;
let importing = false;
const timestamp = value => value ? new Date(value).toLocaleString('en-IN', {
  dateStyle: 'medium', timeStyle: 'medium', timeZone: 'Asia/Kolkata',
}) + ' IST' : 'Pending';
const credentials = {
  'DealLoot API': 'X-API-Key',
  Sankmo: 'Session token or Cookie header',
  ExtraPe: 'accessToken or Cookie header',
  EarnKaro: 'API token',
};

function selectTab(tab, focus = false) {
  for (const item of tabs) {
    item.setAttribute('aria-selected', String(item === tab));
    item.tabIndex = item === tab ? 0 : -1;
    document.getElementById(item.getAttribute('aria-controls')).hidden = item !== tab;
  }
  if (focus) tab.focus();
}
for (const tab of tabs) {
  tab.addEventListener('click', () => selectTab(tab));
  tab.addEventListener('keydown', (event) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    selectTab(event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs.at(-1) : tabs.find(item => item !== tab), true);
  });
}

async function request(path, options) {
  const response = await fetch('/api/admin/' + path, {
    ...options, cache: 'no-store', headers: {'Content-Type': 'application/json', 'X-Watch-Admin': 'control-room'},
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || 'Could not finish the request');
  return result;
}

function announce(text, state = 'idle') {
  notice.hidden = !text;
  notice.textContent = text;
  notice.dataset.state = state;
}

function accountRow(account, index) {
  const row = template.content.firstElementChild.cloneNode(true);
  row.index = index;
  row.querySelector('.label').value = account?.label || '';
  row.querySelector('.cookie').placeholder = account ? 'Session saved' : 'Paste a signed-in Flipkart request';
  row.querySelector('.cookie').required = !account;
  row.querySelector('.proxy').placeholder = account?.proxySet ? 'Proxy saved' : 'Optional';
  row.querySelector('.clear').hidden = !account?.proxySet;
  row.querySelector('.remove').addEventListener('click', () => row.remove());
  accounts.append(row);
}

function providerRow(name, existing) {
  const block = document.createElement('div');
  const toggle = document.createElement('input');
  toggle.type = 'checkbox';
  toggle.checked = existing;
  const checkLabel = document.createElement('label');
  checkLabel.className = 'checkbox';
  checkLabel.append(toggle, name);
  const tokenLabel = document.createElement('label');
  tokenLabel.textContent = credentials[name];
  const token = document.createElement('input');
  token.type = 'password';
  token.autocomplete = 'off';
  token.placeholder = existing ? 'Saved credential · leave blank to keep' : 'Paste credential';
  tokenLabel.append(token);
  const state = document.createElement('span');
  state.className = 'badge';
  const result = document.createElement('p');
  result.className = 'help provider-result';
  const test = document.createElement('button');
  test.type = 'button';
  test.className = 'secondary test-provider';
  test.textContent = 'Test saved credential';
  test.setAttribute('aria-label', 'Test ' + name + ' credential');
  test.addEventListener('click', () => testProvider(name));
  const update = () => {
    tokenLabel.hidden = !toggle.checked;
    token.required = toggle.checked && !existing;
  };
  toggle.addEventListener('change', () => {
    update();
    updatePrimary(primary.value);
    if (latest) renderProvider(block, latest);
  });
  token.addEventListener('input', () => { if (latest) renderProvider(block, latest); });
  update();
  block.append(checkLabel, state, tokenLabel, result, test);
  block.provider = name;
  providers.append(block);
}

function updatePrimary(preferred) {
  const enabled = [...providers.children].filter(row => row.querySelector('input').checked).map(row => row.provider);
  primary.replaceChildren(...(enabled.length ? enabled.map(name => new Option(name, name)) : [new Option('Enable a converter', '')]));
  primary.disabled = enabled.length === 0;
  if (enabled.includes(preferred)) primary.value = preferred;
}

function renderProvider(block, settings) {
  const enabled = block.querySelector('input[type=checkbox]').checked;
  const edited = !!block.querySelector('input[type=password]').value;
  const saved = settings.providers.includes(block.provider);
  const check = settings.providerChecks?.[block.provider];
  const state = !enabled ? 'idle' : edited || !saved ? 'edited' : check?.state || 'saved';
  const badge = block.querySelector('.badge');
  badge.dataset.state = state;
  badge.textContent = {idle: 'Off', edited: 'Unsaved', saved: 'Saved · untested', verified: 'Connection verified', failed: 'Test failed'}[state];
  const note = block.querySelector('.provider-result');
  note.hidden = !enabled;
  note.textContent = state === 'edited' ? 'Save settings to test this credential.' :
    check ? check.message + ' ' + timestamp(check.at) : 'Run a sample conversion to check this credential.';
  if (state === 'verified' && check.sample) {
    const link = document.createElement('a');
    link.href = check.sample;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = 'Open tested link ↗';
    note.append(' ', link);
  }
  const button = block.querySelector('.test-provider');
  button.hidden = !enabled;
  button.disabled = edited || !saved || actionBusy || settings.affiliateRunning || !settings.storageReady;
}

async function testProvider(name) {
  actionBusy = true;
  showStatus(latest);
  announce('Testing ' + name + ' with a sample watch…');
  try {
    const result = await request('affiliate', {method: 'POST', body: JSON.stringify({mode: 'test', provider: name})});
    announce(name + (result.state === 'verified' ? ' verified. The sample link opens the exact listing.' : ' test failed. ' + result.message),
      result.state);
    return result;
  } catch (error) {
    announce(error.message, 'failed');
  } finally {
    actionBusy = false;
    request('settings').then(showStatus).catch(() => {});
  }
}

function showStatus(settings) {
  importButton.disabled = importing || !settings.catalogImportReady;
  deallootImport.disabled = importingDealLoot || !settings.catalogImportReady;
  latest = settings;
  const check = settings.running ? settings.progress : settings.lastRun;
  const state = settings.running ? 'Checking' : settings.paused ? 'Paused' : (settings.lastRun.status || 'Ready');
  const counts = settings.availableOffers || {};
  const speed = check.checksPerMinute ?? (check.seconds > 0 ? (check.checked || 0) * 60 / check.seconds : null);
  const sections = check.sections || {};
  const checkedCount = name => sections[name] ? `${sections[name].checked} / ${sections[name].total}` : '—';
  const extraStats = {};
  for (const [name, label] of Object.entries(deallootSections)) {
    if (!sections[name] && !counts[name]) continue;
    extraStats[`${label} checked`] = checkedCount(name);
    extraStats[`${label} available`] = counts[name] ?? '—';
  }
  stats.replaceChildren();
  for (const [label, value] of Object.entries({
    Status: state, Checked: (check.checked ?? 0) + ' / ' + (check.total ?? settings.total),
    'Checks per minute': speed == null ? '—' : speed.toLocaleString('en-IN', {maximumFractionDigits: 1}),
    'Watches checked': checkedCount('watches'), 'Home Essentials checked': checkedCount('home'),
    'Watches available': counts.watches ?? '—', 'Home Essentials available': counts.home ?? '—',
    ...extraStats,
    'Eligible this scan': check.eligible ?? 0,
    'Check errors': check.errors ?? 0, 'Last check finished': timestamp(settings.lastRun.finishedAt || settings.lastCheckedAt),
    'Last offer update': timestamp(settings.lastCheckedAt),
    'Next check due': settings.paused ? 'Paused' :
      (settings.nextEligibleAt && Date.parse(settings.nextEligibleAt) < Date.now() && !settings.running ? 'Overdue · ' : '') +
      timestamp(settings.nextEligibleAt),
  })) {
    const term = document.createElement('dt');
    const details = document.createElement('dd');
    const group = document.createElement('div');
    term.textContent = label;
    details.textContent = value;
    group.append(term, details);
    stats.append(group);
  }
  run.disabled = !settings.configured || settings.running;
  checkIssue.hidden = !settings.checkIssue;
  checkIssue.textContent = settings.checkIssue || '';
  const links = settings.affiliate;
  const linkCount = links.converted + ' of ' + settings.total + ' affiliate links live';
  const progress = links.total ? ' · ' + (links.checked ?? 0) + '/' + links.total + ' checked · ' +
    (links.replaced ?? 0) + ' replaced · ' + (links.failed ?? 0) + ' failed' : '';
  const blocked = links.unavailable?.length ? '. Unavailable this run: ' + links.unavailable.join(', ') : '';
  const issues = Object.entries(links.providerIssues || {}).map(([name, message]) => name + ' — ' + message).join(' ');
  affiliateStatus.textContent = !settings.providers.length ? 'Save a provider credential to begin.' :
    (settings.affiliateRunning ? 'Converting · ' : '') + linkCount + progress + blocked +
    (links.finishedAt ? ' · Last run ' + timestamp(links.finishedAt) : '') + (links.issue ? '. ' + links.issue : '') + (issues ? ' ' + issues : '');
  const job = settings.affiliateRunning ? 'running' : links.status || 'idle';
  jobState.dataset.state = job;
  jobState.textContent = {running: 'In progress', partial: 'Needs attention', complete: 'Complete', stopped: 'Stopped',
    storage_error: 'Storage issue', settings_changed: 'Settings changed', idle: 'Ready'}[job] || 'Ready';
  stop.hidden = !settings.bulkRunning;
  conversionProgress.hidden = !links.total;
  conversionProgress.max = links.total || 1;
  conversionProgress.value = links.checked || 0;
  for (const block of providers.children) renderProvider(block, settings);
  const blockedAction = !settings.storageReady || !settings.providers.length || settings.affiliateRunning || actionBusy;
  convert.disabled = blockedAction || links.current === settings.total;
  replace.disabled = blockedAction;
  singleConvert.disabled = blockedAction;
}

function populate(settings) {
  revision = settings.revision;
  document.querySelector('#interval').value = settings.intervalMinutes;
  document.querySelector('#conversion-interval').value = settings.conversionMinutes;
  document.querySelector('#conversion-enabled').checked = settings.conversionEnabled;
  document.querySelector('#pin').value = settings.pincode;
  document.querySelector('#pause').checked = settings.paused;
  document.querySelector('#show-unverified').checked = settings.showUnverified;
  document.querySelector('#telegram-url').value = settings.telegramUrl || '';
  document.querySelector('#whatsapp-url').value = settings.whatsappUrl || '';
  accounts.replaceChildren();
  settings.accounts.forEach(accountRow);
  document.querySelector('#migration').hidden = !settings.environmentAccounts || settings.accounts.length === 0;
  providers.replaceChildren();
  Object.keys(credentials).forEach(name => providerRow(name, settings.providers.includes(name)));
  updatePrimary(settings.primaryProvider);
  save.disabled = !settings.storageReady;
  saveStatus.textContent = settings.storageReady ? 'Settings loaded' : settings.checkIssue || 'Connect persistent storage in Render to save settings.';
  showStatus(settings);
}

document.querySelector('#add').addEventListener('click', () => {
  if (accounts.children.length >= 50) return;
  accountRow();
  accounts.lastElementChild.querySelector('.label').focus();
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  const invalid = [...form.querySelectorAll('input:invalid,textarea:invalid,select:invalid')].find(input => input !== singleUrl);
  if (invalid) {
    const tab = tabs.find(item => item.getAttribute('aria-controls') === invalid.closest('[role=tabpanel]')?.id);
    if (tab) selectTab(tab);
    invalid.reportValidity();
    return;
  }
  save.disabled = true;
  saveStatus.textContent = 'Saving…';
  const body = {
    revision, intervalMinutes: Number(document.querySelector('#interval').value), pincode: document.querySelector('#pin').value.trim(),
    conversionMinutes: Number(document.querySelector('#conversion-interval').value),
    conversionEnabled: document.querySelector('#conversion-enabled').checked,
    paused: document.querySelector('#pause').checked, primaryProvider: primary.value || null,
    showUnverified: document.querySelector('#show-unverified').checked,
    telegramUrl: document.querySelector('#telegram-url').value.trim(),
    whatsappUrl: document.querySelector('#whatsapp-url').value.trim(),
    accounts: [...accounts.children].map(row => ({
      index: row.index, label: row.querySelector('.label').value, cookie: row.querySelector('.cookie').value,
      proxy: row.querySelector('.proxy').value, clearProxy: row.querySelector('.clear-proxy').checked,
    })),
    providers: Object.fromEntries([...providers.children].filter(row => row.querySelector('input').checked)
      .map(row => [row.provider, row.querySelector('input[type=password]').value])),
  };
  try {
    const saved = await request('settings', {method: 'PUT', body: JSON.stringify(body)});
    populate(saved);
    const changed = Object.entries(body.providers).filter(([, value]) => value.trim()).map(([name]) => name);
    saveStatus.textContent = 'Settings saved.';
    saveStatus.dataset.state = 'verified';
    if (changed.length && !saved.affiliateRunning) {
      let verified = 0;
      for (const name of changed) if ((await testProvider(name))?.state === 'verified') verified += 1;
      saveStatus.textContent = 'Settings saved · ' + verified + '/' + changed.length + ' new credentials verified';
      saveStatus.dataset.state = verified === changed.length ? 'verified' : 'failed';
    } else if (changed.length) {
      saveStatus.textContent = 'Settings saved · test the new credential after the current run';
    }
  } catch (error) {
    saveStatus.textContent = error.message;
    saveStatus.dataset.state = 'failed';
    save.disabled = false;
  }
});

async function startConversion(mode) {
  convert.disabled = replace.disabled = singleConvert.disabled = true;
  try {
    const result = await request('affiliate', {method: 'POST', body: JSON.stringify({
      mode, primaryOnly: document.querySelector('#primary-only').checked,
    })});
    announce(result.status === 'already_converted' ? 'All catalog links are current.' : 'Catalog conversion is running.');
    showStatus(await request('settings'));
  } catch (error) {
    announce(error.message, 'failed');
    request('settings').then(showStatus).catch(() => {});
  }
}
convert.addEventListener('click', () => startConversion('pending'));
replace.addEventListener('click', () => startConversion('all'));
stop.addEventListener('click', async () => {
  try {
    await request('affiliate', {method: 'POST', body: JSON.stringify({mode: 'stop'})});
    announce('Stopping after the current request.');
  } catch (error) { announce(error.message, 'failed'); }
});
singleConvert.addEventListener('click', async () => {
  if (!singleUrl.value.trim() || !singleUrl.reportValidity()) {
    singleUrl.focus();
    return;
  }
  convert.disabled = replace.disabled = singleConvert.disabled = true;
  singleResult.hidden = false;
  singleResult.textContent = 'Resolving and converting the link…';
  try {
    const result = await request('affiliate', {method: 'POST', body: JSON.stringify({mode: 'single', source: singleUrl.value.trim()})});
    const link = document.createElement('a');
    link.textContent = result.url;
    link.href = result.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    singleResult.replaceChildren('Saved using ' + result.provider + '. Clean source: ' + result.source + '. New link: ', link);
  } catch (error) {
    singleResult.textContent = error.message;
  } finally {
    request('settings').then(showStatus).catch(() => {});
  }
});

run.addEventListener('click', async () => {
  run.disabled = true;
  try {
    await request('scan', {method: 'POST'});
    announce('Watch check started.');
    showStatus(await request('settings'));
  } catch (error) {
    announce(error.message, 'failed');
    run.disabled = false;
  }
});

deallootImport.addEventListener('click', async () => {
  const user = document.querySelector('#dealloot-user');
  const password = document.querySelector('#dealloot-password');
  const result = document.querySelector('#dealloot-import-result');
  result.hidden = false;
  if (!user.value.trim() || !password.value) {
    result.textContent = 'Enter your DealLoot username and password.';
    return;
  }
  importingDealLoot = true;
  deallootImport.disabled = true;
  result.textContent = 'Reading the DealLoot catalog…';
  try {
    const requestBody = JSON.stringify({username: user.value.trim(), password: password.value});
    password.value = '';
    const imported = await request('dealloot-import', {method: 'POST', body: requestBody});
    const titles = {watches: 'Watches', home: 'Home Essentials', ...deallootSections};
    const groups = Object.entries(imported.sections).map(([name, count]) => `${titles[name]} ${count}`).join(', ');
    result.textContent = `${imported.added} added${groups ? ` (${groups})` : ''} · ${imported.duplicates} already tracked · ${imported.priority} priority skipped · ${imported.missingDetails} missing listing details.`;
    request('settings').then(showStatus).catch(() => {});
  } catch (error) {
    result.textContent = error.message;
  } finally {
    importingDealLoot = false;
    deallootImport.disabled = !latest?.catalogImportReady;
  }
});

importButton.addEventListener('click', async () => {
  const links = importLinks.value;
  if (!links.trim()) {
    importResult.textContent = 'Paste at least one Flipkart watch link.';
    importLinks.focus();
    return;
  }
  importing = true;
  importButton.disabled = true;
  importLinks.readOnly = true;
  importResult.textContent = 'Checking links…';
  importRejected.replaceChildren();
  importRejected.hidden = true;
  try {
    const result = await request('catalog-import', {method: 'POST', body: JSON.stringify({links})});
    const rows = links.split(/\r\n|[\n\r]/);
    importResult.textContent = `${result.added} added · ${result.duplicates.length} duplicates skipped · ${result.rejected.length} rejected · ${result.total} in catalog`;
    for (const {line, reason} of result.rejected) {
      const item = document.createElement('li');
      item.textContent = `Line ${line}: ${reason}`;
      importRejected.append(item);
    }
    importRejected.hidden = !result.rejected.length;
    importLinks.value = result.rejected.map(({line}) => rows[line - 1]).join('\n');
    request('settings').then(showStatus).catch(() => {});
  } catch (error) {
    importResult.textContent = error.message;
  } finally {
    importing = false;
    importLinks.readOnly = false;
    importButton.disabled = !latest?.catalogImportReady;
  }
});

request('settings').then(populate).catch(error => { saveStatus.textContent = error.message; });
form.addEventListener('input', () => {
  saveStatus.textContent = 'Unsaved changes';
  saveStatus.dataset.state = 'edited';
});
setInterval(() => {
  if (!document.hidden) request('settings').then(showStatus).catch(() => {});
}, 5000);

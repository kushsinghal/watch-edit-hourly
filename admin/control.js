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
const checkIssue = document.querySelector('#check-issue');
const affiliateStatus = document.querySelector('#affiliate-status');
let revision;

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
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Could not finish the request');
  return result;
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
  tokenLabel.textContent = name + ' token';
  const token = document.createElement('input');
  token.type = 'password';
  token.autocomplete = 'off';
  token.placeholder = existing ? 'Token saved' : 'Enter token';
  tokenLabel.append(token);
  const update = () => {
    tokenLabel.hidden = !toggle.checked;
    token.required = toggle.checked && !existing;
  };
  toggle.addEventListener('change', () => {
    update();
    updatePrimary(primary.value);
  });
  update();
  block.append(checkLabel, tokenLabel);
  block.provider = name;
  providers.append(block);
}

function updatePrimary(preferred) {
  const enabled = [...providers.children].filter(row => row.querySelector('input').checked).map(row => row.provider);
  primary.replaceChildren(...(enabled.length ? enabled.map(name => new Option(name, name)) : [new Option('Enable a converter', '')]));
  primary.disabled = enabled.length === 0;
  if (enabled.includes(preferred)) primary.value = preferred;
}

function showStatus(settings) {
  const check = settings.running ? settings.progress : settings.lastRun;
  const state = settings.running ? 'Checking' : settings.paused ? 'Paused' : (settings.lastRun.status || 'Ready');
  const timestamp = value => value ? new Date(value).toLocaleString() : 'Pending';
  stats.replaceChildren();
  for (const [label, value] of Object.entries({
    Status: state, Checked: (check.checked ?? 0) + ' / ' + settings.total, 'Eligible offers': check.eligible ?? 0,
    'Check errors': check.errors ?? 0, 'Last checked': timestamp(settings.lastCheckedAt),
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
  const linkCount = links.converted + ' of ' + settings.total + ' links verified';
  const blocked = links.unavailable?.length ? '. Unavailable this run: ' + links.unavailable.join(', ') : '';
  affiliateStatus.textContent = !settings.providers.length ? 'Save a network to begin conversion.' :
    (settings.affiliateRunning ? 'Converting · ' : '') + linkCount + blocked + (links.issue ? '. ' + links.issue : '');
  convert.disabled = !settings.storageReady || !settings.providers.length || settings.affiliateRunning || links.converted === settings.total;
}

function populate(settings) {
  revision = settings.revision;
  document.querySelector('#interval').value = settings.intervalHours;
  document.querySelector('#pin').value = settings.pincode;
  document.querySelector('#pause').checked = settings.paused;
  document.querySelector('#show-unverified').checked = settings.showUnverified;
  accounts.replaceChildren();
  settings.accounts.forEach(accountRow);
  document.querySelector('#migration').hidden = !settings.environmentAccounts || settings.accounts.length === 0;
  providers.replaceChildren();
  ['Sankmo', 'ExtraPe', 'EarnKaro'].forEach(name => providerRow(name, settings.providers.includes(name)));
  updatePrimary(settings.primaryProvider);
  save.disabled = !settings.storageReady;
  notice.textContent = settings.storageReady ? '' : settings.checkIssue || 'Connect persistent storage in Render to save settings.';
  showStatus(settings);
}

document.querySelector('#add').addEventListener('click', () => {
  if (accounts.children.length >= 50) return;
  accountRow();
  accounts.lastElementChild.querySelector('.label').focus();
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  const invalid = form.querySelector('input:invalid,textarea:invalid,select:invalid');
  if (invalid) {
    const tab = tabs.find(item => item.getAttribute('aria-controls') === invalid.closest('[role=tabpanel]')?.id);
    if (tab) selectTab(tab);
    invalid.reportValidity();
    return;
  }
  save.disabled = true;
  const body = {
    revision, intervalHours: Number(document.querySelector('#interval').value), pincode: document.querySelector('#pin').value.trim(),
    paused: document.querySelector('#pause').checked, primaryProvider: primary.value || null,
    showUnverified: document.querySelector('#show-unverified').checked,
    accounts: [...accounts.children].map(row => ({
      index: row.index, label: row.querySelector('.label').value, cookie: row.querySelector('.cookie').value,
      proxy: row.querySelector('.proxy').value, clearProxy: row.querySelector('.clear-proxy').checked,
    })),
    providers: Object.fromEntries([...providers.children].filter(row => row.querySelector('input').checked)
      .map(row => [row.provider, row.querySelector('input[type=password]').value])),
  };
  try {
    populate(await request('settings', {method: 'PUT', body: JSON.stringify(body)}));
    notice.textContent = 'Settings saved.';
  } catch (error) {
    notice.textContent = error.message;
    save.disabled = false;
  }
});

convert.addEventListener('click', async () => {
  convert.disabled = true;
  try {
    const result = await request('affiliate', {method: 'POST'});
    notice.textContent = result.status === 'already_converted' ? 'All catalog links are verified.' : 'Catalog conversion started.';
    showStatus(await request('settings'));
  } catch (error) {
    notice.textContent = error.message;
    convert.disabled = false;
  }
});

run.addEventListener('click', async () => {
  run.disabled = true;
  try {
    await request('scan', {method: 'POST'});
    notice.textContent = 'Watch check started.';
    showStatus(await request('settings'));
  } catch (error) {
    notice.textContent = error.message;
    run.disabled = false;
  }
});

request('settings').then(populate).catch(error => { notice.textContent = error.message; });
setInterval(() => {
  if (!document.hidden) request('settings').then(showStatus).catch(() => {});
}, 5000);

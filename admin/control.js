const accounts = document.querySelector('#accounts');
const providers = document.querySelector('#providers');
const template = document.querySelector('#account-template');
const notice = document.querySelector('#notice');
const stats = document.querySelector('#stats');
const save = document.querySelector('#save');
const run = document.querySelector('#run');
const form = document.querySelector('#settings');
let revision;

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
  toggle.addEventListener('change', update);
  update();
  block.append(checkLabel, tokenLabel);
  block.provider = name;
  providers.append(block);
}

function showStatus(settings) {
  const check = settings.running ? settings.progress : settings.lastRun;
  const state = settings.running ? 'Checking' : settings.paused ? 'Paused' : (settings.lastRun.status || 'Ready');
  const timestamp = value => value ? new Date(value).toLocaleString() : 'Pending';
  stats.replaceChildren();
  for (const [label, value] of Object.entries({
    Status: state, Checked: (check.checked ?? 0) + ' / ' + settings.total, 'Eligible offers': check.eligible ?? 0,
    'Check errors': check.errors ?? 0, 'Link errors': check.affiliateErrors ?? 0, 'Last checked': timestamp(settings.lastCheckedAt),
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
}

function populate(settings) {
  revision = settings.revision;
  document.querySelector('#interval').value = settings.intervalHours;
  document.querySelector('#pin').value = settings.pincode;
  document.querySelector('#pause').checked = settings.paused;
  accounts.replaceChildren();
  settings.accounts.forEach(accountRow);
  document.querySelector('#migration').hidden = !settings.environmentAccounts || settings.accounts.length === 0;
  providers.replaceChildren();
  ['Sankmo', 'ExtraPe', 'EarnKaro'].forEach(name => providerRow(name, settings.providers.includes(name)));
  save.disabled = !settings.storageReady;
  notice.textContent = settings.storageReady ? '' : 'Connect persistent storage in Render to save settings.';
  showStatus(settings);
}

document.querySelector('#add').addEventListener('click', () => {
  if (accounts.children.length >= 50) return;
  accountRow();
  accounts.lastElementChild.querySelector('.label').focus();
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  save.disabled = true;
  const body = {
    revision, intervalHours: Number(document.querySelector('#interval').value), pincode: document.querySelector('#pin').value.trim(),
    paused: document.querySelector('#pause').checked,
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

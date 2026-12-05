const $ = (selector, root = document) => root.querySelector(selector);
const size = 24;
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 2 });
const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const checkTime = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', second: '2-digit', timeZone: 'Asia/Kolkata',
});
const tiers = {
  all: { label: 'All Watches', matches: () => true },
  '50': { label: '50% Back', range: '45–60%', matches: item => item.verified && item.pct >= 45 && item.pct <= 60 },
  '90': { label: '90% Jackpot', range: '80%+', matches: item => item.verified && item.pct >= 80 },
};
const tierOrder = ['all', '50', '90'];
const groups = [
  { men: ['Men', /\b(?:men|men['’]s)\b/i], women: ['Women', /\b(?:women|women['’]s|ladies)\b/i] },
  { analog: ['Analog', /\banalog(?:ue)?\b/i], digital: ['Digital', /\bdigital\b/i], chronograph: ['Chronograph', /\bchronograph\b/i] },
  { leather: ['Leather strap', /\bleather\b/i], metal: ['Metal bracelet', /\b(?:metal\s?(?:strap|bracelet|band)|stainless steel|ss strap|titanium strap|bracelet)\b/i] },
];
const categoryLabels = Object.fromEntries(groups.flatMap(group => Object.entries(group).map(([key, [label]]) => [key, label])));
const retailers = new Set(['flipkart.com', 'www.flipkart.com', 'dl.flipkart.com', 'm.flipkart.com', '1.www.flipkart.com',
  'fkrt.site', 'fkrt.co', 'extp.in', 'fktr.in', 'ekaro.in', 'fkrt.it', 'fkrt.in', 'fkrtt.in', 'fkrt.cc', 'earnly.in', 'bitli.in']);
const search = $('#search');
const brandSearch = $('#brand-search');
const brandMenu = $('#brand-menu');
const sort = $('#sort');
const products = $('#products');
const template = $('#deal-template');
const filters = { tier: 'all', categories: new Set(), brand: '', search: '', sort: 'effective', batches: 1 };
let catalog = [];
let brands = [];
let phase = 'loading';
let checkedAt = null;
let serverStatus = '';
let pending = false;
let lastPayload = '';
let searchTimer;
let adminVisible = false;
const coinChoice = $('#coin-value');
try {
  const saved = localStorage.getItem('watch-edit-coin-value');
  if ([...coinChoice.options].some(option => option.value === saved)) coinChoice.value = saved;
} catch { /* Use the displayed default when storage is unavailable. */ }
let coinValue = Number(coinChoice.value);

function effectivePrice(item) {
  return Math.max(0, Math.round((item.price - item.coins * coinValue) * 100) / 100);
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, action, className) {
  const node = element('button', text, className);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}

function safeUrl(value, type) {
  if (!value) return null;
  try {
    const url = new URL(value);
    const allowedHost = type === 'image' ? url.hostname.endsWith('.flixcart.com') : retailers.has(url.hostname);
    return url.protocol === 'https:' && !url.username && !url.password && !url.port && allowedHost ? url.href : null;
  } catch { return null; }
}

function normalize(row) {
  if (!row || typeof row.title !== 'string' || !/^LSTWAT[A-Z0-9]+$/.test(row.id)) return null;
  const specs = row.specs || {};
  const title = row.title.trim();
  const brand = (row.brand || title.split(' ')[0]).trim();
  const verified = row.offerStatus === 'verified' && [row.price, row.coins, row.pct].every(value => Number.isFinite(value) && value > 0);
  const primary = safeUrl(row.image, 'image');
  const photos = [primary, ...(Array.isArray(row.gallery) ? row.gallery.map(src => safeUrl(src, 'image')) : [])].filter(Boolean);
  const hint = [title, specs.type, specs.strap].filter(Boolean).join(' ');
  const dial = title.match(/\b(?:black|white|silver|blue|green|gold|champagne|brown|grey|gray|red|pink|purple|cream|beige)\s+dial\b/i)?.[0];
  const strap = specs.strap || title.match(/\b(?:leather|stainless steel|silicone|metal|titanium|resin|nylon|ceramic)\s?(?:strap|band|bracelet)\b/i)?.[0];
  const movement = specs.movement || title.match(/\b(?:quartz|automatic|mechanical|solar|digital|analog)\b/i)?.[0];
  const subtitle = [dial, strap, !(dial && strap) && movement].filter(Boolean).slice(0, 2).map(value => value[0].toUpperCase() + value.slice(1));
  const model = title.toLowerCase().startsWith(brand.toLowerCase() + ' ') ? title.slice(brand.length).trim() : title;
  const affiliate = row.affiliate === true ? safeUrl(row.url, 'retailer') : null;
  return {
    id: row.id, title, model, brand, verified, image: photos[0], spec: subtitle.join(' · '),
    search: [brand, title, dial, strap, movement].filter(Boolean).join(' ').toLowerCase(),
    categories: new Set(groups.flatMap(group => Object.entries(group).filter(([, [, pattern]]) => pattern.test(hint)).map(([key]) => key))),
    price: row.price, mrp: row.mrp, coins: row.coins, pct: row.pct, at: row.verifiedAt || '',
    discount: verified && row.mrp > row.price ? Math.floor(100 * (1 - row.price / row.mrp) + 1e-8) : 0,
    url: affiliate || safeUrl(row.directUrl, 'retailer'), affiliate: Boolean(affiliate),
  };
}

function watchImage(node, src, alt, high = false) {
  if (!src) { node.hidden = true; return; }
  node.hidden = false;
  node.alt = alt;
  const large = src.replace(/\/(?:400|416)\/(?:400|416)\//, '/832/832/');
  node.onerror = () => {
    node.onerror = () => { node.hidden = true; };
    node.removeAttribute('srcset');
    node.src = src;
  };
  if (!high && src !== large) {
    node.sizes = '(max-width: 700px) 45vw, (max-width: 1360px) 22vw, 300px';
    node.srcset = src + ' 400w, ' + large + ' 832w';
  }
  node.src = high ? large : src;
}

function dealBadges(container, item) {
  const discount = $('.discount', container);
  discount.hidden = !item.discount;
  discount.textContent = item.discount ? item.discount + '% OFF' : '';
  const reward = $('.reward', container);
  reward.hidden = !item.verified;
  $('span:last-child', reward).textContent = item.verified ? number.format(item.pct) + '% SC back' : '';
}

function showChecked(time, value) {
  const stamp = new Date(value);
  time.hidden = !Number.isFinite(stamp.getTime());
  if (!time.hidden) {
    time.dateTime = stamp.toISOString();
    time.textContent = 'Checked ' + checkTime.format(stamp) + ' IST';
  }
}

function linkPhoto(photo, item) {
  if (item?.url) {
    photo.href = item.url;
    photo.setAttribute('aria-label', 'Open ' + item.title + ' on Flipkart (new tab)');
  } else {
    photo.removeAttribute('href');
    photo.removeAttribute('aria-label');
  }
}

function showMath(box, item) {
  box.hidden = false;
  $('.price-row strong', box).textContent = currency.format(item.price);
  const mrp = $('.price-row del', box);
  mrp.hidden = !(item.mrp > item.price);
  mrp.textContent = mrp.hidden ? '' : 'MRP ' + currency.format(item.mrp);
  $('.earned', box).textContent = '+' + number.format(item.coins) + ' SuperCoins earned';
  $('.estimate strong', box).textContent = currency.format(effectivePrice(item));
  $('.basis', box).textContent = 'At ' + coinChoice.selectedOptions[0].textContent + ' per coin';
}

function dealCard(item) {
  const node = template.content.firstElementChild.cloneNode(true);
  const link = $('.deal-link', node);
  if (item.url) link.href = item.url;
  else $('.deal-cta', node).hidden = true;
  watchImage($('img', node), item.image, item.title);
  dealBadges(node, item);
  $('.brand-name', node).textContent = item.brand;
  $('h3', node).textContent = item.model;
  $('h3', node).title = item.title;
  $('.spec', node).textContent = item.spec;
  $('.spec', node).hidden = !item.spec;
  $('.unverified', node).hidden = item.verified;
  if (item.verified) {
    showMath($('.math', node), item);
    showChecked($('.checked-at', node), item.at);
  }
  $('.link-pending', node).hidden = !adminVisible || item.affiliate || !item.verified;
  return node;
}

function spotlight() {
  const item = catalog.filter(item => item.verified && item.image).sort((a, b) =>
    Number(Boolean(b.url)) - Number(Boolean(a.url)) || b.pct - a.pct || b.discount - a.discount || a.price - b.price)[0];
  const feature = $('#spotlight');
  const box = $('#spotlight-value');
  const photo = $('#spotlight-image');
  linkPhoto($('.spotlight-photo', feature), item);
  $('.feature-badges', feature).hidden = !item;
  box.hidden = !item;
  $('#spotlight-label').textContent = item ? 'Verified spotlight' : 'From the collection';
  $('#spotlight-brand').textContent = item?.brand || 'Titan';
  $('#spotlight-title').textContent = item?.model || 'Edge';
  $('#spotlight-spec').textContent = item ? item.spec : 'Black dial · Leather strap';
  $('#spotlight-spec').hidden = !$('#spotlight-spec').textContent;
  watchImage(photo, item?.image || photo.dataset.fallback, item?.title || 'Titan Edge black dial watch', true);
  if (item) {
    dealBadges(feature, item);
    showMath(box, item);
    showChecked($('.checked-at', box), item.at);
  }
}

function readUrl() {
  const params = new URLSearchParams(location.search);
  const requestedTier = params.get('tier') || params.get('reward');
  filters.tier = Object.hasOwn(tiers, requestedTier) ? requestedTier : 'all';
  filters.categories = new Set(params.getAll('category').filter(key => Object.hasOwn(categoryLabels, key)));
  filters.brand = params.get('brand') || '';
  filters.search = params.get('q') || '';
  filters.sort = [...sort.options].some(option => option.value === params.get('sort')) ? params.get('sort') : 'effective';
  filters.batches = Math.max(1, Math.min(10000, Number.parseInt(params.get('show') || params.get('page'), 10) || 1));
  search.value = filters.search;
  sort.value = filters.sort;
}

function writeUrl(push = false, hash = location.hash) {
  const url = new URL(location.href);
  for (const key of ['tier', 'category', 'brand', 'q', 'sort', 'page', 'show', 'watch', 'reward']) url.searchParams.delete(key);
  if (filters.tier !== 'all') url.searchParams.set('tier', filters.tier);
  for (const category of filters.categories) url.searchParams.append('category', category);
  if (filters.brand) url.searchParams.set('brand', filters.brand);
  if (filters.search) url.searchParams.set('q', filters.search);
  if (filters.sort !== 'effective') url.searchParams.set('sort', filters.sort);
  if (filters.batches > 1) url.searchParams.set('show', filters.batches);
  url.hash = hash;
  if (url.href !== location.href) history[push ? 'pushState' : 'replaceState'](null, '', url);
}

function jumpToCollection() {
  const heading = $('#collection-title');
  heading.focus({ preventScroll: true });
  $('#collection').scrollIntoView();
}

function change(update, { push = true } = {}) {
  update();
  filters.batches = 1;
  writeUrl(push);
  render();
}

function reset() {
  change(() => {
    filters.tier = 'all';
    filters.categories.clear();
    filters.brand = '';
    search.value = filters.search = '';
    sort.value = filters.sort = 'effective';
  });
}

function chip(label, active, update, className) {
  const node = button(label, update, className);
  node.setAttribute('aria-pressed', String(active));
  return node;
}

function updateTiers() {
  const list = $('#tiers');
  const matching = catalog.filter(matchesOtherFilters);
  const counts = Object.fromEntries(tierOrder.map(key => [key, matching.filter(tiers[key].matches).length]));
  if (!list.children.length) {
    for (const key of tierOrder) {
      const definition = tiers[key];
      const node = chip('', false, () => change(() => { filters.tier = key; }), 'tier tier-' + key);
      node.dataset.tier = key;
      node.append(element('span', definition.label, 'tier-label'), element('span', '', 'tier-count'));
      if (definition.range) node.append(element('small', '(' + definition.range + ')', 'tier-range'));
      list.append(node);
    }
  }
  for (const node of list.children) {
    node.setAttribute('aria-pressed', String(node.dataset.tier === filters.tier));
    $('.tier-count', node).textContent = phase === 'loading' ? '–' : number.format(counts[node.dataset.tier]);
  }
}

function updateCategories() {
  const container = $('#categories');
  if (!container.children.length) {
    for (const [key, label] of [['all', 'All'], ...Object.entries(categoryLabels)]) {
      const node = chip(label, false, () => change(() => {
        if (key === 'all') filters.categories.clear();
        else if (filters.categories.has(key)) filters.categories.delete(key);
        else filters.categories.add(key);
      }), 'category');
      node.dataset.category = key;
      container.append(node);
    }
  }
  for (const node of container.children) {
    const category = node.dataset.category;
    node.setAttribute('aria-pressed', String(category === 'all' ? !filters.categories.size : filters.categories.has(category)));
  }
}

function renderBrandOptions() {
  const value = brandSearch.value.trim().toLowerCase();
  const visible = brands.filter(brand => brand.toLowerCase().includes(value));
  const options = [['', 'All brands'], ...visible.map(brand => [brand, brand])];
  $('#brand-options').replaceChildren(...options.map(([brand, label]) => chip(label, filters.brand === brand, () => {
    brandMenu.open = false;
    change(() => { filters.brand = brand; });
    $('#brand-label').focus();
  }, 'brand-option')));
  if (value && !visible.length) $('#brand-options').append(element('p', 'No brands match.', 'brand-empty'));
}

function activeFilters() {
  const filtersBar = $('#active-filters');
  const tags = [];
  if (filters.tier !== 'all') tags.push([tiers[filters.tier].label, () => { filters.tier = 'all'; }]);
  for (const key of filters.categories) tags.push([categoryLabels[key], () => filters.categories.delete(key)]);
  if (filters.brand) tags.push([filters.brand, () => { filters.brand = ''; }]);
  if (filters.search) tags.push(['“' + filters.search + '”', () => { search.value = filters.search = ''; }]);
  filtersBar.hidden = tags.length === 0;
  filtersBar.replaceChildren(...tags.map(([label, remove]) => {
    const node = button(label + ' ×', () => change(remove), 'remove-filter');
    node.setAttribute('aria-label', 'Remove filter: ' + label);
    return node;
  }));
  if (tags.length) filtersBar.append(button('Clear filters', reset, 'clear-filters'));
}

function matchesOtherFilters(item) {
  if (filters.brand && filters.brand !== item.brand) return false;
  if (!filters.search.toLowerCase().split(/\s+/).every(word => item.search.includes(word))) return false;
  return groups.every(group => {
    const groupFilters = Object.keys(group).filter(key => filters.categories.has(key));
    return !groupFilters.length || groupFilters.some(key => item.categories.has(key));
  });
}

const compare = {
  effective: (a, b) => a.verified && b.verified ? effectivePrice(a) - effectivePrice(b) || a.price - b.price : 0,
  price: (a, b) => (a.price ?? Infinity) - (b.price ?? Infinity),
  reward: (a, b) => (b.pct || 0) - (a.pct || 0),
  discount: (a, b) => b.discount - a.discount,
  latest: (a, b) => b.at.localeCompare(a.at),
};

function matchingWatches() {
  return catalog.filter(item => tiers[filters.tier].matches(item) && matchesOtherFilters(item))
    .sort((a, b) => Number(b.verified) - Number(a.verified) || compare[filters.sort](a, b) || a.model.localeCompare(b.model));
}

function showProgress(total, visible) {
  $('#load-area').hidden = total === 0;
  $('#page-count').textContent = 'Showing ' + number.format(visible) + ' of ' + number.format(total) + (total === 1 ? ' watch' : ' watches');
  const remaining = total - visible;
  $('#load-more').hidden = remaining <= 0;
  $('#load-more').textContent = 'Load ' + Math.min(size, remaining) + ' More';
}

$('#load-more').addEventListener('click', () => {
  const matches = matchingWatches();
  const previous = products.children.length;
  const more = matches.slice(previous, previous + size).map(dealCard);
  if (!more.length) return;
  products.append(...more);
  filters.batches += 1;
  writeUrl();
  showProgress(matches.length, previous + more.length);
  const firstLink = more[0].querySelector('a[href]');
  if (firstLink) firstLink.focus({ preventScroll: true });
});

function drawSkeletons() {
  const placeholders = Array.from({ length: 8 }, () => {
    const card = element('div', '', 'placeholder');
    card.setAttribute('aria-hidden', 'true');
    card.append(element('div', '', 'shimmer placeholder-photo'), element('div', '', 'shimmer placeholder-line'),
      element('div', '', 'shimmer placeholder-line short'), element('div', '', 'shimmer placeholder-math'));
    return card;
  });
  products.replaceChildren(...placeholders);
  products.setAttribute('aria-busy', 'true');
}

function render() {
  updateTiers();
  updateCategories();
  $('#brand-label').textContent = filters.brand || 'All brands';
  activeFilters();
  if (phase === 'loading') {
    drawSkeletons();
    return;
  }
  const shown = matchingWatches();
  const maxBatches = Math.max(1, Math.ceil(shown.length / size));
  if (phase === 'ready' && filters.batches > maxBatches) {
    filters.batches = maxBatches;
    writeUrl();
  }
  const visible = shown.slice(0, filters.batches * size);
  products.replaceChildren(...visible.map(dealCard));
  products.setAttribute('aria-busy', 'false');
  $('#result-count').textContent = number.format(shown.length) +
    (shown.length && shown.every(item => item.verified) ? ' verified ' : ' ') + (shown.length === 1 ? 'watch' : 'watches');
  showProgress(shown.length, visible.length);

  const empty = $('#empty');
  const hasFilters = filters.tier !== 'all' || filters.categories.size || filters.brand || filters.search;
  empty.hidden = shown.length > 0;
  $('h3', empty).textContent = phase === 'error' ? 'The collection is temporarily unavailable' :
    hasFilters ? 'No watches match these filters' : 'No verified offers right now';
  $('p', empty).textContent = phase === 'error' ? 'Try loading the latest offers again.' :
    hasFilters ? 'Clear your filters or try a different brand or SuperCoin tier.' :
    serverStatus === 'refreshing' ? 'The next check is in progress. Offers will appear here as soon as the scan finishes.' :
      'Fresh prices and rewards appear after the next successful check.';
  const resetButton = $('#empty-reset');
  resetButton.hidden = phase !== 'error' && !hasFilters;
  resetButton.textContent = phase === 'error' ? 'Try again' : 'Clear filters';
  const status = $('#offer-status');
  const timestamp = checkedAt && new Date(checkedAt);
  status.hidden = !timestamp || !Number.isFinite(timestamp.getTime()) || !catalog.some(item => item.verified);
  if (!status.hidden) {
    status.textContent = 'Verified ' + timestamp.toLocaleString('en-IN', {
      day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata',
    }) + ' IST';
  }
}

async function refresh() {
  if (pending || document.hidden) return;
  pending = true;
  try {
    const response = await fetch('/api/deals', { signal: AbortSignal.timeout(30000) });
    if (!response.ok) throw new Error('Catalog unavailable');
    const result = await response.json();
    if (!Array.isArray(result.items)) throw new Error('Catalog unavailable');
    const signature = JSON.stringify(result);
    if (phase === 'ready' && signature === lastPayload) return;
    lastPayload = signature;
    phase = 'ready';
    catalog = result.items.map(normalize).filter(item => item && (item.verified || result.showUnverified === true));
    brands = [...new Set(catalog.map(item => item.brand))].sort((a, b) => a.localeCompare(b));
    checkedAt = result.updatedAt;
    serverStatus = result.status;
    renderBrandOptions();
    spotlight();
    render();
  } catch {
    if (phase !== 'ready' || !catalog.length) {
      phase = 'error';
      render();
    }
  } finally {
    pending = false;
  }
}

search.addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => change(() => { filters.search = search.value.trim(); }, { push: false }), 100);
});
coinChoice.addEventListener('change', () => {
  coinValue = Number(coinChoice.value);
  try { localStorage.setItem('watch-edit-coin-value', coinChoice.value); } catch { /* Keep this visit's selection. */ }
  spotlight();
  filters.batches = 1;
  writeUrl();
  render();
});
$('#back-top').addEventListener('click', jumpToCollection);
new IntersectionObserver(([entry]) => {
  $('#back-top').hidden = entry.isIntersecting || entry.boundingClientRect.bottom >= 0;
}).observe($('.section-head'));
sort.addEventListener('change', () => change(() => { filters.sort = sort.value; }));
brandSearch.addEventListener('input', renderBrandOptions);
brandMenu.addEventListener('toggle', () => {
  if (brandMenu.open) {
    brandSearch.value = '';
    renderBrandOptions();
    brandSearch.focus();
  }
});
document.addEventListener('click', event => {
  if (brandMenu.open && !brandMenu.contains(event.target)) brandMenu.open = false;
});
brandMenu.addEventListener('keydown', event => {
  if (event.key === 'Escape') { brandMenu.open = false; $('#brand-label').focus(); }
});
$('#empty-reset').addEventListener('click', () => {
  if (phase === 'error') {
    phase = 'loading';
    $('#empty').hidden = true;
    render();
    refresh();
  } else reset();
});
window.addEventListener('popstate', () => { readUrl(); render(); });
window.addEventListener('pageshow', async () => {
  try {
    const response = await fetch('/api/admin/visibility', { cache: 'no-store' });
    adminVisible = response.ok && (await response.json()).visible;
  } catch { adminVisible = false; }
  $('#control-room').hidden = !adminVisible;
  if (phase === 'ready') render();
});
document.addEventListener('visibilitychange', refresh);
setInterval(refresh, 5 * 60000);
$('#spotlight-image').dataset.fallback = $('#spotlight-image').getAttribute('src');
readUrl();
render();
refresh();

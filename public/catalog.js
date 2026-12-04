const search = document.querySelector('#search');
const reward = document.querySelector('#reward');
const brandSelect = document.querySelector('#brand');
const sort = document.querySelector('#sort');
const products = document.querySelector('#products');
const template = document.querySelector('#product-template');
const message = document.querySelector('#message');
const resultCount = document.querySelector('#result-count');
const updatedAt = document.querySelector('#updated-at');
const catalogStatus = document.querySelector('#catalog-status');
const pageCount = document.querySelector('#page-count');
const pagination = document.querySelector('.pagination');
const pageButtons = document.querySelector('#page-buttons');
const controlRoom = document.querySelector('#control-room');
const pageSize = 24;

const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 });
const numbers = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const knownBrands = ['Tommy Hilfiger', 'Kenneth Cole', 'French Connection', 'Daniel Klein', 'Michael Kors', 'Peter England', 'Louis Philippe', 'Anne Klein', 'Van Heusen', 'Allen Solly', 'Emporio Armani', 'Hugo Boss', 'Titan', 'Fastrack', 'Sonata', 'Casio', 'Fossil', 'Skechers', 'Timex', 'Slazenger', 'MVMT', 'Nautica', 'Maserati', 'Zoop'];
const featuredBrands = ['Titan', 'Casio', 'Fossil', 'Tommy Hilfiger', 'Anne Klein', 'Kenneth Cole', 'Timex', 'Sonata', 'Skechers', 'Daniel Klein'];
const affiliateHosts = ['fkrt.site', 'fkrt.co', 'extp.in', 'fktr.in', 'ekaro.in'];
let items = [];
let state = 'loading';
let checkedAt = null;
let refreshing = false;
let signature = '';
let page = 1;

function safeUrl(value, image = false, affiliate = false) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password) return null;
    const allowed = affiliate ? affiliateHosts : ['www.flipkart.com', 'flipkart.com'];
    if (image ? !url.hostname.endsWith('.flixcart.com') : !allowed.includes(url.hostname)) return null;
    return url.href;
  } catch {
    return null;
  }
}

function normalize(item) {
  if (!item || typeof item.title !== 'string' || typeof item.id !== 'string') return null;
  if (!/^LSTWAT[A-Z0-9]+$/.test(item.id) && !/^WAT[A-Z0-9]{13}$/.test(item.id)) return null;
  const url = safeUrl(item.url, false, item.affiliate === true);
  const title = item.title.trim();
  const brand = knownBrands.find(name => title.toLowerCase().includes(name.toLowerCase())) || item.brand || title.split(/\s+/)[0];
  const verified = item.offerStatus === 'verified' && [item.price, item.coins, item.pct].every(value => typeof value === 'number' && Number.isFinite(value) && value > 0) && item.pct >= 45;
  return { ...item, title, brand, url, verified, image: safeUrl(item.image, true) };
}

function collectionOrder(list) {
  const groups = new Map();
  for (const item of list) {
    if (!groups.has(item.brand)) groups.set(item.brand, []);
    groups.get(item.brand).push(item);
  }
  const brands = [...featuredBrands.filter(name => groups.has(name)), ...[...groups.keys()].filter(name => !featuredBrands.includes(name)).sort()];
  const ordered = [];
  for (let index = 0; ordered.length < list.length; index += 1) {
    for (const brand of brands) {
      if (groups.get(brand)[index]) ordered.push(groups.get(brand)[index]);
    }
  }
  return ordered;
}

function updateBrands() {
  const current = brandSelect.value;
  const brands = [...new Set(items.map(item => item.brand))].sort((a, b) => a.localeCompare(b));
  if (current && !brands.includes(current)) brands.push(current);
  brandSelect.replaceChildren(new Option('All brands', ''), ...brands.map(name => new Option(name, name)));
  brandSelect.value = current;
}

function card(item) {
  const element = template.content.firstElementChild.cloneNode(true);
  const image = element.querySelector('img');
  function hideImage() {
    image.hidden = true;
    image.parentElement.classList.add('image-fallback');
  }
  image.addEventListener('error', hideImage, { once: true });
  if (item.image) {
    image.src = item.image.replace('/1500/1500/', '/416/416/');
    image.alt = item.title;
  } else hideImage();
  element.querySelector('.product-brand').textContent = item.brand;
  const heading = element.querySelector('h3');
  heading.textContent = item.title;
  heading.title = item.title;
  if (item.verified) {
    const badge = element.querySelector('.reward-badge');
    badge.hidden = false;
    badge.textContent = numbers.format(item.pct) + '% back';
    element.querySelector('.offer-details').hidden = false;
    element.querySelector('.price').textContent = rupees.format(item.price);
    if (typeof item.mrp === 'number' && Number.isFinite(item.mrp) && item.mrp > item.price) {
      const mrp = element.querySelector('.mrp');
      mrp.textContent = rupees.format(item.mrp);
      mrp.hidden = false;
      const discount = element.querySelector('.discount');
      discount.textContent = numbers.format(Math.round((1 - item.price / item.mrp) * 100)) + '% off';
      discount.hidden = false;
    }
    element.querySelector('.coins').textContent = numbers.format(item.coins) + ' SuperCoins';
  } else element.querySelector('.offer-pending').hidden = false;
  const link = element.querySelector('.product-link');
  if (item.url) link.href = item.url;
  else {
    link.hidden = true;
    if (item.verified) element.querySelector('.link-pending').hidden = false;
  }
  link.dataset.id = item.id;
  link.textContent = item.verified ? 'View offer on Flipkart ↗' : 'View on Flipkart ↗';
  link.setAttribute('aria-label', 'View ' + item.title + ' on Flipkart');
  return element;
}

function refreshAge() {
  const stamp = checkedAt && new Date(checkedAt);
  if (!stamp || !Number.isFinite(stamp.getTime())) {
    updatedAt.textContent = 'Live offers appear after verification';
    return;
  }
  const minutes = Math.max(0, Math.floor((Date.now() - stamp.getTime()) / 60000));
  const age = minutes < 1 ? 'just now' : minutes < 60 ? minutes + ' min ago' : Math.floor(minutes / 60) + 'h ' + minutes % 60 + 'm ago';
  updatedAt.textContent = 'Offers checked ' + age;
  updatedAt.title = stamp.toLocaleString('en-IN');
}

function readLocation() {
  const params = new URLSearchParams(location.search);
  const requestedPage = Number(params.get('page'));
  page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
  search.value = params.get('q') || '';
  reward.value = ['50', '90'].includes(params.get('reward')) ? params.get('reward') : '';
  sort.value = [...sort.options].some(option => option.value === params.get('sort')) ? params.get('sort') : 'collection';
  const brand = params.get('brand') || '';
  if (brand && ![...brandSelect.options].some(option => option.value === brand)) brandSelect.add(new Option(brand, brand));
  brandSelect.value = brand;
}

function syncLocation(push = false) {
  const url = new URL(location.href);
  for (const [key, value] of Object.entries({
    page: page > 1 ? page : '', q: search.value.trim(), brand: brandSelect.value,
    reward: reward.value, sort: sort.value === 'collection' ? '' : sort.value,
  })) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  if (url.href !== location.href) history[push ? 'pushState' : 'replaceState'](null, '', url);
}

function renderPages(total, first, last, count) {
  pagination.hidden = total < 2;
  pageCount.textContent = 'Page ' + page + ' of ' + total + ' · ' + (first + 1) + '–' + last + ' of ' + count;
  function button(label, target, description, current = false) {
    const control = document.createElement('button');
    control.type = 'button';
    control.textContent = label;
    control.setAttribute('aria-label', description);
    if (current) control.setAttribute('aria-current', 'page');
    control.disabled = target < 1 || target > total || current;
    control.addEventListener('click', () => {
      page = target;
      syncLocation(true);
      render();
      document.querySelector('#collection-title').focus({ preventScroll: true });
      document.querySelector('#collection').scrollIntoView();
    });
    return control;
  }
  const controls = [button('Previous', page - 1, 'Previous page')];
  let previous = 0;
  const windowed = total <= 5 ? Array.from({ length: total }, (_, index) => index + 1) :
    [...new Set([1, page - 1, page, page + 1, total])].filter(value => value >= 1 && value <= total).sort((a, b) => a - b);
  for (const value of windowed) {
    if (value > previous + 1) {
      const spacer = document.createElement('span');
      spacer.textContent = '…';
      spacer.setAttribute('aria-hidden', 'true');
      controls.push(spacer);
    }
    controls.push(button(String(value), value, 'Page ' + value, page === value));
    previous = value;
  }
  controls.push(button('Next', page + 1, 'Next page'));
  pageButtons.replaceChildren(...controls);
}

function render() {
  const terms = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const shown = items.filter(item => {
    const matchesReward = reward.value === '50' ? item.verified && item.pct >= 45 && item.pct <= 60 : reward.value === '90' ? item.verified && item.pct > 80 : true;
    const text = [item.title, item.brand, item.seller || ''].join(' ').toLowerCase();
    return matchesReward && (!brandSelect.value || brandSelect.value === item.brand) && terms.every(term => text.includes(term));
  });
  if (sort.value === 'price') shown.sort((a, b) => (a.verified ? a.price : Infinity) - (b.verified ? b.price : Infinity));
  else if (sort.value === 'latest') shown.sort((a, b) => String(b.verifiedAt || '').localeCompare(String(a.verifiedAt || '')));
  else if (sort.value === 'reward') shown.sort((a, b) => (b.verified ? b.pct : -1) - (a.verified ? a.pct : -1));
  else shown.sort((a, b) => Number(b.verified) - Number(a.verified));
  const totalPages = Math.max(1, Math.ceil(shown.length / pageSize));
  if (state !== 'loading' && state !== 'error') {
    page = Math.min(page, totalPages);
    syncLocation();
  }
  const first = (page - 1) * pageSize;
  const visible = shown.slice(first, first + pageSize);
  const focused = document.activeElement?.dataset.id;
  products.replaceChildren(...visible.map(card));
  if (focused) [...products.querySelectorAll('a')].find(link => link.dataset.id === focused)?.focus({ preventScroll: true });
  resultCount.textContent = state === 'loading' ? 'Loading watches' : shown.length + (shown.length === 1 ? ' watch' : ' watches');
  renderPages(totalPages, first, first + visible.length, shown.length);
  message.hidden = shown.length > 0;
  let text = 'No watches match these filters. Try another brand or search.';
  if (state === 'loading') text = 'Loading the watch collection…';
  else if (state === 'error') text = 'The collection is temporarily unavailable. Please try again shortly.';
  else if (reward.value && !items.some(item => item.verified)) text = 'Live reward checks are pending. Choose All watches to browse the collection.';
  else if (!items.length) text = 'The watch collection is being prepared. Please check back soon.';
  message.firstElementChild.textContent = text;
  const verifiedCount = items.filter(item => item.verified).length;
  catalogStatus.textContent = state === 'error' ? 'Collection temporarily unavailable' : verifiedCount ? verifiedCount + ' verified SuperCoin offers in the collection' : 'Browse the collection. Live offers are awaiting verification.';
  refreshAge();
}

async function refresh() {
  if (refreshing || document.hidden) return;
  refreshing = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch('/api/deals', { signal: controller.signal });
    if (!response.ok) throw new Error('Collection unavailable');
    const payload = await response.json();
    if (!Array.isArray(payload.items)) throw new Error('Invalid collection');
    const next = JSON.stringify(payload);
    if (signature !== next || state === 'error') {
      signature = next;
      items = collectionOrder(payload.items.map(normalize).filter(Boolean));
      state = ['ready', 'not_configured', 'refreshing'].includes(payload.status) ? payload.status : 'ready';
      checkedAt = payload.updatedAt;
      updateBrands();
      render();
    } else refreshAge();
  } catch {
    items = [];
    state = 'error';
    render();
  } finally {
    clearTimeout(timeout);
    refreshing = false;
  }
}

function filterChanged() {
  page = 1;
  syncLocation();
  render();
}

async function showAdminLink() {
  try {
    const response = await fetch('/api/admin/visibility', { cache: 'no-store' });
    controlRoom.hidden = !response.ok || !(await response.json()).visible;
  } catch {
    controlRoom.hidden = true;
  }
}

document.querySelector('.filters').addEventListener('submit', event => event.preventDefault());
search.addEventListener('input', filterChanged);
for (const select of [reward, brandSelect, sort]) select.addEventListener('change', filterChanged);
readLocation();
window.addEventListener('popstate', () => { readLocation(); render(); });
window.addEventListener('pageshow', showAdminLink);
document.addEventListener('visibilitychange', refresh);
setInterval(refresh, 5 * 60000);
setInterval(() => { if (!document.hidden) refreshAge(); }, 60000);
refresh();

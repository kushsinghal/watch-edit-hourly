const search = document.querySelector('#search');
const reward = document.querySelector('#reward');
const brandSelect = document.querySelector('#brand');
const sort = document.querySelector('#sort');
const products = document.querySelector('#products');
const template = document.querySelector('#product-template');
const message = document.querySelector('#message');
const resultCount = document.querySelector('#result-count');
const updatedAt = document.querySelector('#updated-at');

const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 });
const numbers = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const knownBrands = ['Tommy Hilfiger', 'Kenneth Cole', 'French Connection', 'Daniel Klein', 'Michael Kors', 'Peter England', 'Louis Philippe', 'Anne Klein', 'Van Heusen', 'Allen Solly', 'Titan', 'Fastrack', 'Sonata', 'Casio', 'Fossil', 'Skechers', 'Timex', 'Slazenger', 'MVMT', 'Nautica', 'Maserati', 'Zoop'];
let items = [];
let state = 'loading';
let checkedAt = null;
let refreshing = false;
let signature = '';

function safeUrl(value, image = false) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password) return null;
    if (image && !url.hostname.endsWith('.flixcart.com')) return null;
    return url.href;
  } catch {
    return null;
  }
}

function normalize(item) {
  if (!item || typeof item.title !== 'string' || typeof item.id !== 'string') return null;
  if (!/^LSTWAT[A-Z0-9]+$/.test(item.id) && !/^WAT[A-Z0-9]{13}$/.test(item.id)) return null;
  if (![item.price, item.coins, item.pct].every(value => typeof value === 'number' && Number.isFinite(value) && value > 0)) return null;
  if (item.pct < 45) return null;
  const url = safeUrl(item.url);
  if (!url) return null;
  const title = item.title.trim();
  const brand = knownBrands.find(name => title.toLowerCase().includes(name.toLowerCase())) || title.split(/\s+/)[0];
  return { ...item, title, brand, url, image: safeUrl(item.image, true) };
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
    image.src = item.image;
    image.alt = item.title;
  } else hideImage();
  element.querySelector('.reward-badge').textContent = numbers.format(item.pct) + '% back';
  element.querySelector('.product-brand').textContent = item.brand;
  const heading = element.querySelector('h2');
  heading.textContent = item.title;
  heading.title = item.title;
  element.querySelector('.price').textContent = rupees.format(item.price);
  if (typeof item.mrp === 'number' && Number.isFinite(item.mrp) && item.mrp > item.price) {
    const mrp = element.querySelector('.mrp');
    mrp.textContent = rupees.format(item.mrp);
    mrp.hidden = false;
  }
  element.querySelector('.coins').textContent = numbers.format(item.coins) + ' SuperCoins';
  element.querySelector('.seller').textContent = item.seller ? 'Seller · ' + item.seller : '';
  const link = element.querySelector('.product-link');
  link.href = item.url;
  link.dataset.id = item.id;
  link.setAttribute('aria-label', 'View ' + item.title + ' on Flipkart');
  return element;
}

function refreshAge() {
  const stamp = checkedAt && new Date(checkedAt);
  if (!stamp || !Number.isFinite(stamp.getTime())) {
    updatedAt.textContent = 'Checked hourly';
    return;
  }
  const minutes = Math.max(0, Math.floor((Date.now() - stamp.getTime()) / 60000));
  const age = minutes < 1 ? 'just now' : minutes < 60 ? minutes + ' min ago' : Math.floor(minutes / 60) + 'h ' + minutes % 60 + 'm ago';
  updatedAt.textContent = 'Updated ' + age;
  updatedAt.title = stamp.toLocaleString('en-IN');
}

function render() {
  const terms = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const shown = items.filter(item => {
    const bandMatches = reward.value === '50' ? item.pct <= 60 : reward.value === '90' ? item.pct > 80 : true;
    const text = (item.title + ' ' + item.brand + ' ' + (item.seller || '')).toLowerCase();
    return bandMatches && (!brandSelect.value || brandSelect.value === item.brand) && terms.every(term => text.includes(term));
  });
  if (sort.value === 'price') shown.sort((a, b) => a.price - b.price);
  else if (sort.value === 'latest') shown.sort((a, b) => String(b.verifiedAt || '').localeCompare(String(a.verifiedAt || '')));
  else shown.sort((a, b) => b.pct - a.pct || a.price - b.price);

  const focused = document.activeElement?.dataset.id;
  products.replaceChildren(...shown.map(card));
  if (focused) [...products.querySelectorAll('a')].find(link => link.dataset.id === focused)?.focus({ preventScroll: true });
  resultCount.textContent = state === 'loading' ? 'Loading the collection' : shown.length + (shown.length === 1 ? ' watch' : ' watches');
  message.hidden = shown.length > 0;
  let text = 'No watches match these filters.';
  if (state === 'loading') text = 'Finding the latest watches…';
  else if (state === 'not_configured') text = 'The collection is being prepared. Please check back soon.';
  else if (state === 'error') text = 'The collection is temporarily unavailable. Please try again shortly.';
  else if (state === 'refreshing' && !items.length) text = 'The hourly collection update is in progress. Please check back shortly.';
  else if (!items.length) text = 'There are no qualifying watch offers in this update. Check back after the next hourly refresh.';
  message.firstElementChild.textContent = text;
  refreshAge();
}

async function refresh() {
  if (refreshing || document.hidden) return;
  refreshing = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch('/api/deals', { signal: controller.signal });
    if (!response.ok) throw new Error('Collection unavailable');
    const payload = await response.json();
    if (!Array.isArray(payload.items)) throw new Error('Invalid collection');
    const next = JSON.stringify(payload);
    if (signature !== next || state === 'error') {
      signature = next;
      items = payload.items.map(normalize).filter(Boolean);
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

document.querySelector('.filters').addEventListener('submit', event => event.preventDefault());
search.addEventListener('input', render);
for (const select of [reward, brandSelect, sort]) select.addEventListener('change', render);
document.addEventListener('visibilitychange', refresh);
setInterval(refresh, 5 * 60000);
setInterval(() => { if (!document.hidden) refreshAge(); }, 60000);
refresh();

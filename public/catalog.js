const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const search = $('#search'), detail = $('#detail'), rail = $('#deal-rail');
const cartDialog = $('#collection-dialog'), balanceDialog = $('#balance-dialog');
const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 });
const types = ['Dress', 'Dive', 'Chronograph', 'Pilot', 'Field', 'Digital', 'Smart'];
const shapes = ['Round', 'Square', 'Tonneau', 'Rectangular', 'Oval'];
const straps = ['Leather', 'Stainless steel', 'Metal', 'Titanium', 'Silicone', 'Resin', 'Ceramic', 'Fabric'];
const facets = { type: types, shape: shapes, strap: straps };
const patterns = {
  type: [/\bdress\b/i, /\b(dive|divers?)\b/i, /\bchronograph\b/i, /\bpilot\b/i, /\bfield watch\b/i, /\bdigital\b/i, /\bsmart\s?watch\b/i],
  shape: shapes.map(shape => new RegExp('\\b' + shape + '\\b', 'i')),
  strap: [/\bleather\b/i, /\bstainless steel\b|\bss strap\b/i, /\bmetal\s?strap\b|\bmetal bracelet\b/i, /\btitanium strap\b/i, /\bsilicone\b/i, /\bresin\b/i, /\bceramic strap\b/i, /\bfabric\b|\bnylon\b/i],
};
const control = { brand: $('#brand'), reward: $('#reward'), discount: $('#discount'), sort: $('#sort'), min: $('#min-price'), max: $('#max-price'), redeemable: $('#redeemable') };
const chosen = { type: new Set(), shape: new Set(), strap: new Set() };
const hosts = new Set(['fkrt.site', 'fkrt.co', 'extp.in', 'fktr.in', 'ekaro.in']);
let rows = [], index = new Map(), catalogState = 'loading', lastCheck, requestActive = false, fingerprint = '';
let page = 1, watch = '', query = '', activeOption = -1, previewItems = [];
let balance = read('watch-edit-balance', null), favorites = new Set(read('watch-edit-wishlist', [])), cart = new Map(read('watch-edit-cart', []));
let drawerMode, toastTimeout;

function read(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
  catch { return fallback; }
}

function save(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* Keep this session usable. */ }
}

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function btn(text, onClick, cls, label) {
  const node = el('button', text, cls);
  node.type = 'button';
  if (label) node.setAttribute('aria-label', label);
  node.addEventListener('click', onClick);
  return node;
}

function announce(text) {
  const toast = $('#announcement');
  toast.hidden = false;
  toast.textContent = text;
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => { toast.hidden = true; }, 2200);
}

function safeUrl(input, photo = false) {
  try {
    const url = new URL(input);
    if (url.protocol === 'https:' && !url.username && !url.password && !url.port &&
        (photo ? url.hostname.endsWith('.flixcart.com') : hosts.has(url.hostname))) return url.href;
  } catch { /* Malformed or absent value. */ }
  return null;
}

function normalize(item) {
  if (typeof item.title !== 'string' || !/^LSTWAT[A-Z0-9]+$/.test(item.id)) return null;
  const specs = item.specs || {};
  const known = item.offerStatus === 'verified' && [item.price, item.coins, item.pct].every(value => Number.isFinite(value) && value > 0);
  const gallery = [...new Set([item.image, ...(item.gallery || [])].map(src => safeUrl(src, true)).filter(Boolean))];
  const movement = specs.movement || item.title.match(/\b(quartz|automatic|mechanical|solar|kinetic)\b/i)?.[0] || '';
  const values = Object.fromEntries(Object.entries(facets).map(([key, names]) => [
    key, names.filter((_, i) => patterns[key][i].test((specs[key] || '') + ' ' + item.title)),
  ]));
  return {
    ...item, ...values, known, specs, gallery, movement, brand: item.brand || item.title.split(' ')[0],
    discount: known && item.mrp > item.price ? Math.floor((1 - item.price / item.mrp) * 100) : 0,
    redeemMax: known && Number.isSafeInteger(item.redemption?.maxCoins) && item.redemption.maxCoins > 0 ? item.redemption.maxCoins : null,
    url: item.affiliate ? safeUrl(item.url) : null,
  };
}

function productLink(link, item) {
  const url = new URL(location.href);
  url.searchParams.set('watch', item.id);
  link.href = url.pathname + url.search;
  link.dataset.watch = item.id;
}

function picture(img, src, alt = '') {
  img.hidden = !src;
  if (!src) return;
  img.alt = alt;
  img.src = src;
  img.onerror = () => { img.hidden = true; };
}

function priceBlock(node, item) {
  $('strong', node).textContent = item.known ? money.format(item.price) : 'Price pending';
  const original = $('del', node);
  original.hidden = !item.known || !(item.mrp > item.price);
  if (!original.hidden) original.textContent = money.format(item.mrp);
}

function discountBadge(node, amount) {
  node.hidden = !amount;
  if (amount) node.textContent = amount + '% off';
}

function limit(item) {
  return Math.max(0, Math.min(balance ?? 0, item.redeemMax ?? Math.min(100, Math.floor(item.price / 20)), Math.floor(item.price)));
}

function refreshFavorite(btn) {
  const item = index.get(btn.dataset.save);
  const saved = favorites.has(btn.dataset.save);
  btn.textContent = saved ? '♥' : '♡';
  btn.setAttribute('aria-pressed', String(saved));
  btn.setAttribute('aria-label', (saved ? 'Remove from wishlist: ' : 'Save to wishlist: ') + item.title);
}

function bindFavorite(node, item) {
  node.dataset.save = item.id;
  refreshFavorite(node);
  node.onclick = () => {
    if (favorites.has(item.id)) favorites.delete(item.id);
    else favorites.add(item.id);
    save('watch-edit-wishlist', [...favorites]);
    updateHeader();
    for (const itemButton of $$('button[data-save]')) refreshFavorite(itemButton);
    announce(favorites.has(item.id) ? 'Saved to wishlist' : 'Removed from wishlist');
  };
}

function updateHeader() {
  $('#balance-value').textContent = balance === null ? 'Set balance' : number.format(balance) + ' SC';
  $('#balance-button').setAttribute('aria-label', balance === null ? 'Set SuperCoin balance' : 'SuperCoin balance: ' + number.format(balance));
  $('#cart-count').textContent = [...cart.values()].reduce((sum, qty) => sum + qty, 0);
  $('#wishlist-count').textContent = favorites.size;
  $('#wishlist-count').hidden = !favorites.size;
}

function changeCart(id, by) {
  const old = cart.get(id) || 0;
  const quantity = Math.min(9, Math.max(0, old + by));
  if (quantity) cart.set(id, quantity);
  else cart.delete(id);
  save('watch-edit-cart', [...cart]);
  updateHeader();
  if (cartDialog.open && drawerMode === 'cart') drawDrawer();
  if (by > 0) announce(quantity === old ? 'Maximum 9 per watch' : 'Added to cart');
}

function card(item) {
  const node = $('#product-template').content.firstElementChild.cloneNode(true);
  picture($('.product-image', node), item.gallery[0], item.title);
  const alt = $('.product-alternate', node);
  alt.setAttribute('aria-hidden', 'true');
  picture(alt, item.gallery[1]);
  if (item.gallery[1]) alt.addEventListener('load', () => $('.product-media', node).classList.add('has-alternate'), { once: true });
  const title = $('.product-title', node), media = $('.product-media', node);
  title.textContent = item.title;
  title.title = item.title;
  media.setAttribute('aria-label', 'View ' + item.title);
  productLink(title, item);
  productLink(media, item);
  $('.product-brand', node).textContent = item.brand;
  $('.movement', node).textContent = item.movement || 'Movement not listed';
  discountBadge($('.discount', node), item.discount);
  $('.reward', node).hidden = !item.known;
  if (item.known) {
    $('.earn-value', node).textContent = '+' + number.format(item.coins) + ' SC';
    $('.reward', node).setAttribute('aria-label', 'Earn ' + number.format(item.coins) + ' SuperCoins');
  }
  priceBlock($('.price-line', node), item);
  const coins = item.known ? limit(item) : 0;
  $('.redeem-line', node).textContent = coins ? 'Est. ' + money.format(item.price - coins) + ' + ' + number.format(coins) + ' SC' :
    item.known ? 'Cash + coins estimate on details' : 'Offer awaiting verification';
  bindFavorite($('.favorite', node), item);
  $('.add', node).onclick = () => changeCart(item.id, 1);
  return node;
}

function drawDrawer() {
  const shopping = drawerMode === 'cart';
  $('#drawer-title').textContent = shopping ? 'Shopping cart' : 'Wishlist';
  $('#drawer-help').textContent = shopping ? 'Review your picks. Checkout happens on Flipkart.' : 'Your saved watches stay on this device.';
  const list = [...(shopping ? cart.keys() : favorites)].map(id => index.get(id)).filter(Boolean);
  const target = $('#drawer-items');
  target.replaceChildren(...list.map(item => {
    const row = el('article', '', 'drawer-item');
    const photo = el('img');
    picture(photo, item.gallery[0]);
    const name = el('a', item.title);
    productLink(name, item);
    const info = el('div', '', 'drawer-info');
    info.append(name, el('p', item.known ? money.format(item.price) : 'Price pending', 'muted'));
    const actions = el('div', '', 'drawer-actions');
    if (shopping) {
      const quantity = el('div', '', 'quantity');
      quantity.append(btn('−', () => changeCart(item.id, -1), '', 'Remove one ' + item.title),
        el('span', String(cart.get(item.id))), btn('+', () => changeCart(item.id, 1), '', 'Add one ' + item.title));
      actions.append(quantity);
      if (item.url) {
        const link = el('a', 'Buy on Flipkart ↗');
        link.href = item.url;
        link.target = '_blank';
        link.rel = 'nofollow noopener noreferrer sponsored';
        actions.append(link);
      } else actions.append(el('p', 'Shopping link pending', 'micro'));
    } else {
      actions.append(btn('Add to cart', () => changeCart(item.id, 1), 'primary'));
      actions.append(btn('Remove', () => {
        favorites.delete(item.id);
        save('watch-edit-wishlist', [...favorites]);
        updateHeader();
        for (const itemButton of $$('button[data-save]')) refreshFavorite(itemButton);
        drawDrawer();
      }, 'text-button'));
    }
    row.append(photo, info, actions);
    return row;
  }));
  if (!list.length) target.append(el('p', shopping ? 'Your cart is empty.' : 'Your wishlist is empty.', 'message'));
  if (shopping && list.some(item => item.known)) {
    const subtotal = list.reduce((sum, item) => sum + (item.known ? item.price * cart.get(item.id) : 0), 0);
    target.append(el('p', 'Verified subtotal ' + money.format(subtotal), 'cart-total'));
  }
}


function drawDetail(item) {
  const node = $('#detail-template').content.cloneNode(true);
  const back = $('.back-link', node), url = new URL(location.href);
  url.searchParams.delete('watch');
  back.href = url.pathname + url.search + '#collection';
  back.dataset.back = 'true';
  if (!item) {
    detail.replaceChildren(back, el('p', catalogState === 'loading' ? 'Loading this watch…' : 'This watch could not be found.', 'message'));
    return;
  }
  $('.product-brand', node).textContent = item.brand;
  const title = $('h1', node);
  title.textContent = item.title;
  title.tabIndex = -1;
  $('.detail-movement', node).textContent = item.movement || 'Movement details on Flipkart';
  const photo = $('.detail-photo img', node);
  function displayImage(src) {
    picture(photo, src?.replace(/\/400\/400\//, '/832/832/'), item.title);
    if (src) photo.onerror = () => picture(photo, src, item.title);
  }
  displayImage(item.gallery[0]);
  const thumbnails = $('.thumbnails', node);
  thumbnails.hidden = item.gallery.length < 2;
  for (const [i, src] of item.gallery.entries()) {
    const choice = btn('', () => {
      displayImage(src);
      for (const thumb of $$('button', thumbnails)) thumb.setAttribute('aria-pressed', String(thumb === choice));
    }, '', 'Show photo ' + (i + 1));
    choice.setAttribute('aria-pressed', String(i === 0));
    const img = el('img');
    picture(img, src);
    choice.append(img);
    thumbnails.append(choice);
  }
  discountBadge($('.discount', node), item.discount);
  priceBlock($('.price-line', node), item);
  const redemption = $('.redemption', node);
  if (item.known) {
    $('.detail-earned', node).hidden = false;
    $('.detail-earned span:last-child', node).textContent = '+' + number.format(item.coins) + ' SuperCoins on the verified offer';
    redemption.hidden = false;
    $('.redemption-help', node).textContent = item.redeemMax
      ? 'Estimated payment. Confirm redemption and earnings at checkout.'
      : 'Estimate for eligible Flipkart Plus orders at ₹1 per coin, up to 5% and capped at 100 coins. Flipkart confirms eligibility at checkout.';
    const toggle = $('.apply-coins', node), section = $('.redemption-controls', node), slider = $('.coins-range', node);
    const maximum = limit(item);
    slider.max = maximum;
    slider.disabled = maximum === 0;
    const used = $('.used-coins', node), amount = $('.estimated-price', node), earnings = $('.earn-after', node);
    function compute() {
      const value = Number(slider.value);
      used.textContent = number.format(value);
      amount.textContent = money.format(item.price - value) + (value ? ' + ' + number.format(value) + ' SC' : '');
      earnings.textContent = value ? 'Original reward: +' + number.format(item.coins) + ' SC. Earnings with redemption are confirmed at checkout.' :
        'Verified offer: +' + number.format(item.coins) + ' SuperCoins.';
    }
    toggle.onchange = () => { section.hidden = !toggle.checked; slider.value = toggle.checked ? maximum : 0; compute(); };
    slider.oninput = compute;
    if (balance === null) redemption.append(btn('Set your balance', () => balanceDialog.showModal(), 'text-button'));
  }
  const retailer = $('.retailer', node);
  retailer.hidden = !item.url;
  if (item.url) retailer.href = item.url;
  $('.retailer-pending', node).hidden = Boolean(item.url);
  bindFavorite($('.favorite', node), item);
  $('.add', node).onclick = () => changeCart(item.id, 1);
  const specs = $('.specs', node);
  for (const [label, symbol, value] of [
    ['Water resistance', '◌', item.specs.water || item.title.match(/\b\d{2,3}\s*m\s+water resistance\b/i)?.[0]],
    ['Case diameter', '↔', item.specs.diameter || item.title.match(/\b\d{2}(?:\.\d)?\s*mm\s+(?:case|dial)\b/i)?.[0]],
    ['Glass type', '◇', item.specs.glass],
    ['Movement', '⌁', item.movement],
  ]) {
    const entry = el('div'), icon = el('span', symbol, 'spec-icon');
    icon.setAttribute('aria-hidden', 'true');
    entry.append(icon, el('dt', label), el('dd', value || 'Check on Flipkart'));
    specs.append(entry);
  }
  detail.replaceChildren(node);
}

function matchQuery(item, value) {
  const searchable = (item.title + ' ' + item.brand + ' ' + item.type.join(' ')).toLowerCase();
  return value.toLowerCase().trim().split(/\s+/).every(term => searchable.includes(term));
}

function readLocation() {
  const params = new URLSearchParams(location.search);
  watch = params.get('watch') || '';
  page = Math.max(1, Math.min(10000, Number.parseInt(params.get('page'), 10) || 1));
  search.value = query = params.get('q') || '';
  for (const [key, names] of Object.entries(facets)) chosen[key] = new Set(params.getAll(key).filter(name => names.includes(name)));
  for (const [key, field] of Object.entries(control)) {
    const value = params.get(key) || '';
    if (key === 'redeemable') field.checked = value === '1';
    else {
      if (key === 'brand' && value && ![...field.options].some(option => option.value === value)) field.add(new Option(value, value));
      field.value = value;
    }
  }
}

function syncLocation(push = false, hash = location.hash) {
  const url = new URL(location.href);
  for (const key of ['page', 'watch', 'q', ...Object.keys(facets), ...Object.keys(control)]) url.searchParams.delete(key);
  for (const [key, value] of Object.entries({ page: page > 1 && page, watch, q: query })) {
    if (value) url.searchParams.set(key, value);
  }
  for (const [key, values] of Object.entries(chosen)) for (const value of values) url.searchParams.append(key, value);
  for (const [key, field] of Object.entries(control)) {
    const value = key === 'redeemable' ? (field.checked ? '1' : '') : field.value;
    if (value) url.searchParams.set(key, value);
  }
  url.hash = hash;
  if (url.href !== location.href) history[push ? 'pushState' : 'replaceState'](null, '', url);
}

function facetCount(key, value) {
  return rows.filter(item => item[key].includes(value)).length;
}

function drawFacets() {
  for (const [key, names] of Object.entries(facets)) {
    $('#' + key + '-options').replaceChildren(...names.map(name => {
      const count = facetCount(key, name);
      const label = el('label'), field = el('input');
      field.type = 'checkbox';
      field.checked = chosen[key].has(name);
      field.disabled = !count && !field.checked;
      field.onchange = () => {
        if (field.checked) chosen[key].add(name);
        else chosen[key].delete(name);
        filter();
      };
      label.append(field, el('span', name), el('small', String(count)));
      return label;
    }));
  }
}

function filter(scroll = false) {
  watch = '';
  page = 1;
  syncLocation(true, scroll ? '#collection' : location.hash);
  render();
  if (scroll) $('#collection').scrollIntoView();
}

function clearFilters() {
  search.value = query = '';
  for (const selected of Object.values(chosen)) selected.clear();
  for (const field of Object.values(control)) {
    if (field.type === 'checkbox') field.checked = false;
    else field.value = '';
  }
}

function choose(key, value) {
  clearFilters();
  if (key === 'reward') control.reward.value = value;
  else if (chosen[key]) chosen[key].add(value);
  toggleMega(false);
  drawFacets();
  filter(true);
}

function drawMerchandising() {
  const offers = rows.filter(item => item.known);
  const best = offers.toSorted((a, b) => b.pct - a.pct || b.coins - a.coins).slice(0, 12);
  const discount = offers.reduce((max, item) => Math.max(max, item.discount), 0);
  const month = Number(new Date().toLocaleString('en-IN', {month: 'numeric', timeZone: 'Asia/Kolkata'}));
  $('#season-label').textContent = discount ? (month === 12 || month <= 2 ? 'Winter watch deals' :
    month <= 5 ? 'Summer watch deals' : 'Seasonal watch deals') : 'The watch collection';
  $('#hero-discount').hidden = !discount;
  $('#hero-discount').textContent = 'Up to ' + discount + '% off';
  for (const id of ['#hero-reward', '#hero-deals', '#top-deals']) $(id).hidden = !best.length;
  if (best.length) $('#hero-reward-value').textContent = 'Up to ' + number.format(best[0].pct) + '% SuperCoins back';
  rail.replaceChildren(...best.map(card));
  updateRail();
  const styles = ['Dress', 'Chronograph', 'Dive', 'Digital'];
  $('#quick-filters').replaceChildren(
    btn('All watches', () => choose('all', ''), 'pill'),
    ...styles.map(value => btn(value, () => choose('type', value), 'pill')),
    btn('45–60% SC', () => choose('reward', '50'), 'pill coin-filter'),
    btn('Above 80% SC', () => choose('reward', '90'), 'pill coin-filter'),
  );
  $('#styles').replaceChildren(...styles.flatMap(name => {
    const watch = rows.find(item => item.type.includes(name) && item.gallery[0]);
    if (!watch) return [];
    const tile = btn('', () => choose('type', name), 'style', 'Shop ' + name + ' watches');
    const photo = el('img');
    photo.loading = 'lazy';
    picture(photo, watch.gallery[0]);
    tile.append(photo, el('span', name + ' ↗'));
    return [tile];
  }));
  $('#mega').replaceChildren(...[['Watch type', 'type', types], ['Case shape', 'shape', shapes]].map(([title, key, options]) => {
    const section = el('section');
    section.append(el('h2', title));
    for (const value of options) {
      const link = btn(value, () => choose(key, value));
      link.disabled = !facetCount(key, value);
      section.append(link);
    }
    return section;
  }));
}

function matches(item) {
  if (!matchQuery(item, query) || (control.brand.value && control.brand.value !== item.brand)) return false;
  if (control.reward.value === '50' && (!item.known || item.pct < 45 || item.pct > 60)) return false;
  if (control.reward.value === '90' && (!item.known || item.pct <= 80)) return false;
  if (control.redeemable.checked && !item.redeemMax) return false;
  if (control.min.value && (!item.known || item.price < Number(control.min.value))) return false;
  if (control.max.value && (!item.known || item.price > Number(control.max.value))) return false;
  if (control.discount.value && item.discount < Number(control.discount.value)) return false;
  return Object.keys(facets).every(key => !chosen[key].size || item[key].some(value => chosen[key].has(value)));
}

function render() {
  detail.hidden = !watch;
  $('#browse-view').hidden = Boolean(watch);
  const active = index.get(watch);
  document.title = (active ? active.title : 'Watch deals and SuperCoins') + ' | The Watch Edit';
  if (watch) { drawDetail(active); return; }
  const shown = rows.filter(matches);
  shown.sort({
    reward: (a, b) => (b.pct || 0) - (a.pct || 0),
    discount: (a, b) => b.discount - a.discount,
    price: (a, b) => (a.known ? a.price : Infinity) - (b.known ? b.price : Infinity),
    latest: (a, b) => String(b.verifiedAt || '').localeCompare(String(a.verifiedAt || '')),
  }[control.sort.value] || ((a, b) => Number(b.known) - Number(a.known) || b.discount - a.discount));
  const count = shown.length, pages = Math.max(1, Math.ceil(count / 24));
  if (rows.length && page > pages) { page = pages; syncLocation(); }
  $('#products').replaceChildren(...shown.slice((page - 1) * 24, page * 24).map(card));
  $('#result-count').textContent = catalogState === 'loading' ? 'Loading watches' : number.format(count) + (count === 1 ? ' watch' : ' watches');
  const message = $('#message');
  message.hidden = !!count;
  message.textContent = catalogState === 'loading' ? 'Loading the watch collection…' :
    catalogState === 'error' ? 'The collection is temporarily unavailable. Please try again.' :
    control.redeemable.checked ? 'No watches match confirmed SuperCoin redemption under these filters.' : 'No watches match these filters.';
  const verified = rows.filter(item => item.known).length;
  $('#catalog-status').textContent = verified ? number.format(verified) + ' verified offers' +
    (lastCheck ? ' · Updated ' + new Date(lastCheck).toLocaleTimeString('en-IN', {hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata'}) + ' IST' : '') :
    catalogState === 'loading' ? 'Loading the collection…' : 'Live offers appear after the next successful check.';
  const tags = [query && 'Search: ' + query, ...Object.values(chosen).flatMap(values => [...values]), control.brand.value,
    control.reward.value && control.reward.selectedOptions[0].textContent, control.discount.value && control.discount.selectedOptions[0].textContent,
    control.min.value && 'Min ' + money.format(control.min.value), control.max.value && 'Max ' + money.format(control.max.value),
    control.redeemable.checked && 'Confirmed redemption'].filter(Boolean);
  const summary = $('#filter-summary');
  summary.hidden = !tags.length;
  summary.replaceChildren(...tags.map(tag => el('span', tag)));
  drawPages(pages, count);
}

function drawPages(pages, count) {
  $('.pagination').hidden = pages < 2;
  $('#page-count').textContent = 'Page ' + page + ' of ' + pages + ' · ' + number.format(count) + ' watches';
  function link(target, label, aria) {
    const node = btn(label, () => {
      page = target;
      syncLocation(true, '#collection');
      render();
      $('#collection-title').focus({ preventScroll: true });
      $('#collection').scrollIntoView();
    }, '', aria);
    node.disabled = target < 1 || target > pages || target === page;
    if (target === page) node.setAttribute('aria-current', 'page');
    return node;
  }
  const buttons = [link(page - 1, 'Prev', 'Previous page')];
  const visible = [...new Set([1, page - 1, page, page + 1, pages])].filter(value => value >= 1 && value <= pages).sort((a, b) => a - b);
  visible.forEach((target, i) => {
    if (i && target > visible[i - 1] + 1) buttons.push(el('span', '…'));
    buttons.push(link(target, String(target), 'Page ' + target));
  });
  buttons.push(link(page + 1, 'Next', 'Next page'));
  $('#page-buttons').replaceChildren(...buttons);
}


function toggleMega(open) {
  $('#mega').hidden = !open;
  $('#nav-button').setAttribute('aria-expanded', String(open));
}

function toggleFilters(open) {
  $('#filters').hidden = !open;
  $('#catalog-layout').classList.toggle('filters-closed', !open);
  $('#filter-button').setAttribute('aria-expanded', String(open));
  $('#filter-button').textContent = open ? 'Hide filters' : 'Show filters';
}

function updateRail() {
  $('#rail-prev').disabled = rail.scrollLeft < 2;
  $('#rail-next').disabled = rail.scrollLeft + rail.clientWidth >= rail.scrollWidth - 2;
}

function closePreview() {
  $('#search-preview').hidden = true;
  activeOption = -1;
  search.setAttribute('aria-expanded', 'false');
  search.removeAttribute('aria-activedescendant');
}

function suggest() {
  const input = search.value.trim(), panel = $('#search-preview');
  if (input.length < 2) { closePreview(); return; }
  previewItems = rows.filter(item => matchQuery(item, input)).toSorted((a, b) => Number(b.known) - Number(a.known)).slice(0, 6);
  activeOption = -1;
  panel.replaceChildren(...previewItems.map((item, i) => {
    const option = el('a', '', 'search-item');
    option.id = 'suggestion-' + i;
    option.setAttribute('role', 'option');
    option.setAttribute('aria-selected', 'false');
    option.tabIndex = -1;
    productLink(option, item);
    const photo = el('img');
    picture(photo, item.gallery[0]);
    option.append(photo, el('span', item.title), el('strong', item.known ? money.format(item.price) : ''));
    return option;
  }));
  if (!previewItems.length) panel.append(el('p', 'No matching watches', 'search-empty'));
  panel.hidden = false;
  search.setAttribute('aria-expanded', 'true');
  search.removeAttribute('aria-activedescendant');
}

function openWatch(id) {
  if (!index.has(id)) return;
  watch = id;
  closePreview();
  toggleMega(false);
  if (cartDialog.open) cartDialog.close();
  syncLocation(true, '');
  render();
  window.scrollTo(0, 0);
  $('h1', detail)?.focus({ preventScroll: true });
}

async function reload() {
  if (requestActive || document.hidden) return;
  requestActive = true;
  try {
    const resp = await fetch('/api/deals', { signal: AbortSignal.timeout(15000) });
    if (!resp.ok) throw new Error('Collection unavailable');
    const payload = await resp.json();
    if (!Array.isArray(payload.items)) throw new Error('Collection unavailable');
    const next = JSON.stringify(payload);
    if (fingerprint !== next || catalogState === 'error') {
      fingerprint = next;
      catalogState = payload.status;
      rows = payload.items.filter(item => item && typeof item === 'object').map(normalize).filter(Boolean);
      index = new Map(rows.map(item => [item.id, item]));
      lastCheck = payload.updatedAt;
      const previous = control.brand.value, brands = [...new Set(rows.map(item => item.brand))].sort();
      if (previous && !brands.includes(previous)) brands.push(previous);
      control.brand.replaceChildren(new Option('All brands', ''), ...brands.map(brand => new Option(brand, brand)));
      control.brand.value = previous;
      drawFacets();
      drawMerchandising();
      render();
      if (cartDialog.open) drawDrawer();
    }
  } catch {
    if (!rows.length) { catalogState = 'error'; render(); }
  } finally { requestActive = false; }
}

async function showAdmin() {
  const link = $('#control-room');
  try {
    const response = await fetch('/api/admin/visibility', { cache: 'no-store' });
    link.hidden = !response.ok || !(await response.json()).visible;
  } catch { link.hidden = true; }
}

$('#nav-button').onclick = () => toggleMega($('#mega').hidden);
$('#filter-button').onclick = () => toggleFilters($('#filters').hidden);
$('#reset-filters').onclick = () => { clearFilters(); drawFacets(); filter(); };
for (const field of Object.values(control)) field.onchange = () => filter();
$('#rail-prev').onclick = () => rail.scrollBy({ left: -rail.clientWidth * .8, behavior: 'smooth' });
$('#rail-next').onclick = () => rail.scrollBy({ left: rail.clientWidth * .8, behavior: 'smooth' });
rail.addEventListener('scroll', updateRail, { passive: true });
window.addEventListener('resize', updateRail);
$('#cart-button').onclick = () => { drawerMode = 'cart'; drawDrawer(); cartDialog.showModal(); };
$('#wishlist-button').onclick = () => { drawerMode = 'wishlist'; drawDrawer(); cartDialog.showModal(); };
$('#balance-button').onclick = () => { $('#balance-input').value = balance ?? ''; balanceDialog.showModal(); };
for (const close of $$('[data-close]')) close.onclick = () => close.closest('dialog').close();
$('#balance-form').onsubmit = event => {
  event.preventDefault();
  balance = Number($('#balance-input').value);
  save('watch-edit-balance', balance);
  balanceDialog.close();
  updateHeader();
  drawMerchandising();
  render();
  announce('SuperCoin balance saved on this device');
};
$('#search-form').onsubmit = event => {
  event.preventDefault();
  if (activeOption >= 0) { openWatch(previewItems[activeOption].id); return; }
  closePreview();
  query = search.value.trim();
  filter(true);
};
search.oninput = suggest;
search.onfocus = suggest;
search.onkeydown = event => {
  if (event.key === 'Escape') { closePreview(); return; }
  if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
  if ($('#search-preview').hidden) suggest();
  if (!previewItems.length || $('#search-preview').hidden) return;
  event.preventDefault();
  activeOption = Math.max(0, Math.min(previewItems.length - 1, activeOption + (event.key === 'ArrowDown' ? 1 : -1)));
  const activeId = 'suggestion-' + activeOption;
  for (const node of $$('[role=option]', $('#search-preview'))) node.setAttribute('aria-selected', String(node.id === activeId));
  search.setAttribute('aria-activedescendant', activeId);
};
document.addEventListener('click', event => {
  if (!event.target.closest('#search-form')) closePreview();
  if (!event.target.closest('#mega, #nav-button')) toggleMega(false);
  const link = event.target.closest('a');
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  if (link.dataset.watch) {
    event.preventDefault();
    openWatch(link.dataset.watch);
  } else if (link.dataset.back) {
    event.preventDefault();
    watch = '';
    syncLocation(true, '#collection');
    render();
    $('#collection').scrollIntoView();
    $('#collection-title').focus({ preventScroll: true });
  }
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('#mega').hidden) { toggleMega(false); $('#nav-button').focus(); }
});
window.addEventListener('popstate', () => { readLocation(); drawFacets(); render(); });
window.addEventListener('pageshow', showAdmin);
document.addEventListener('visibilitychange', reload);
setInterval(reload, 5 * 60000);
readLocation();
toggleFilters(!matchMedia('(max-width: 780px)').matches);
updateHeader();
render();
reload();

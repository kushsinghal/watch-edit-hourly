const $ = (selector, root = document) => root.querySelector(selector);
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 2 });
const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const checkTime = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', second: '2-digit', timeZone: 'Asia/Kolkata',
});
const PAGE_SIZE = 24;
const sectionNames = {
  watches: 'Watches', home: 'Home Essentials', 'personal-care': 'Personal Care',
  electronics: 'Electronics', grocery: 'Grocery', other: 'Other Deals',
};
const requestedSection = new URLSearchParams(location.search).get('section');
const section = Object.hasOwn(sectionNames, requestedSection) ? requestedSection : 'watches';
const watchesSection = section === 'watches';
const tiers = {
  all: { label: watchesSection ? 'All Watches' : 'All Deals', matches: () => true },
  '50': { label: '50% Back', matches: item => item.verified && item.pct >= 45 && item.pct <= 70 },
  '90': { label: '90% Jackpot', matches: item => item.verified && item.pct >= 70.01 && item.pct <= 110 },
};
const tierOrder = ['all', '50', '90'];
const priceRanges = {
  all: { label: 'All prices', matches: () => true },
  ...(!watchesSection ? {
    under500: { label: 'Under ₹500', matches: item => Number.isFinite(item.price) && item.price < 500 },
    '500-1k': { label: '₹500–₹1,000', matches: item => item.price >= 500 && item.price <= 1000 },
    '1k+': { label: 'Over ₹1,000', matches: item => item.price > 1000 },
  } : {
    under2k: { label: 'Under ₹2k', matches: item => Number.isFinite(item.price) && item.price < 2000 },
    '2k-5k': { label: '₹2k–₹5k', matches: item => Number.isFinite(item.price) && item.price >= 2000 && item.price <= 5000 },
    '5k+': { label: '₹5k+', matches: item => Number.isFinite(item.price) && item.price > 5000 },
  }),
};
const priceOrder = Object.keys(priceRanges);
const homeTypes = {
  towel: ['Towels'], bedsheet: ['Bedsheets'], curtain: ['Curtains'], 'sofa cover': ['Sofa covers'],
  'chair cover': ['Chair covers'], blanket: ['Blankets'], dohar: ['Dohars'], comforter: ['Comforters'],
  'mattress protector': ['Mattress protectors'], household: ['Household'],
};
const productTypes = {
  home: homeTypes,
  'personal-care': {
    'bath & body': ['Bath & Body'], 'hair care': ['Hair Care'], 'skin care': ['Skin Care'],
    'baby care': ['Baby Care'], 'fragrance & grooming': ['Fragrance & Grooming'], wellness: ['Wellness'],
  },
};
const groups = !watchesSection ? [productTypes[section] || {}] : [
  { men: ['Men', /\b(?:men|men['’]s)\b/i], women: ['Women', /\b(?:women|women['’]s|ladies)\b/i] },
  { analog: ['Analog', /\banalog(?:ue)?\b/i], digital: ['Digital', /\bdigital\b/i], chronograph: ['Chronograph', /\bchronograph\b/i] },
  { leather: ['Leather strap', /\bleather\b/i], metal: ['Metal bracelet', /\b(?:metal\s?(?:strap|bracelet|band)|stainless steel|ss strap|titanium strap|bracelet)\b/i] },
];
const categoryLabels = Object.fromEntries(groups.flatMap(group => Object.entries(group).map(([key, [label]]) => [key, label])));
const retailers = new Set(['flipkart.com', 'www.flipkart.com', 'dl.flipkart.com', 'm.flipkart.com', '1.www.flipkart.com',
  'fkrt.site', 'fkrt.co', 'extp.in', 'fktr.in', 'ekaro.in', 'fkrt.it', 'fkrt.in', 'fkrtt.in', 'fkrt.cc', 'earnly.in', 'bitli.in']);
const alertHosts = {
  telegram: new Set(['t.me', 'telegram.me', 'telegram.dog']),
  whatsapp: new Set(['chat.whatsapp.com', 'whatsapp.com', 'wa.me']),
};
const search = $('#search');
const brandSearch = $('#brand-search');
const brandMenu = $('#brand-menu');
const sellerSelect = $('#seller-filter');
const sellerWrap = $('#seller-wrap');
const sort = $('#sort');
const products = $('#products');
const pagination = $('#pagination');
const template = $('#deal-template');
const filters = { tier: 'all', price: 'all', categories: new Set(), brand: '', seller: '', search: '', sort: 'price', page: 1 };
let catalog = [];
let brands = [];
let sellers = [];
let alertLinks = {};
let phase = 'loading';
let checkedAt = null;
let serverStatus = '';
let pending = false;
let lastPayload = '';
let searchTimer;
let toastTimer;
let adminVisible = false;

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
    const allowedHost = type === 'image' ? url.hostname.endsWith('.flixcart.com')
      : alertHosts[type] ? alertHosts[type].has(url.hostname.toLowerCase())
      : retailers.has(url.hostname);
    return url.protocol === 'https:' && !url.username && !url.password && !url.port && allowedHost ? url.href : null;
  } catch { return null; }
}

function cleanText(text) {
  return text.replace(/\b([A-Za-z]{3,})\s+\1\b/gi, '$1').replace(/\s{2,}/g, ' ').trim();
}

function extractCategories(hint) {
  const matched = new Set(groups.flatMap(group => Object.entries(group).filter(([, [, pattern]]) => pattern.test(hint)).map(([key]) => key)));
  if (/\b(?:analog[- ]digital|digi[- ]analog)\b/i.test(hint)) {
    matched.add('analog');
    matched.add('digital');
  }
  return matched;
}

function extractDisplayType(title, specs) {
  const raw = [specs.type, specs.movement, title].filter(Boolean).join(' ');
  if (/\b(?:analog[- ]digital|digi[- ]analog)\b/i.test(raw)) return 'Analog-Digital';
  if (/\bchronograph\b/i.test(raw)) return 'Chronograph';
  if (/\bautomatic\b/i.test(raw)) return 'Automatic';
  if (/\bmechanical\b/i.test(raw)) return 'Mechanical';
  if (/\bsolar\b/i.test(raw)) return 'Solar';
  if (/\bdigital\b/i.test(raw)) return 'Digital';
  if (specs.movement) return specs.movement;
  if (/\bquartz\b/i.test(raw)) return 'Quartz';
  if (/\banalog(?:ue)?\b/i.test(raw)) return 'Analog';
  return '';
}

function normalize(row) {
  if (!row || typeof row.title !== 'string') return null;
  const specs = row.specs || {};
  const title = cleanText(row.title);
  const brand = (row.brand || title.split(' ')[0]).trim();
  const seller = typeof row.seller === 'string' ? row.seller.trim() : '';
  const verified = row.offerStatus === 'verified' && [row.price, row.coins, row.pct].every(value => Number.isFinite(value) && value > 0);
  const primary = safeUrl(row.image, 'image');
  const photos = [primary, ...(Array.isArray(row.gallery) ? row.gallery.map(src => safeUrl(src, 'image')) : [])].filter(Boolean);
  const hint = [title, specs.type, specs.strap].filter(Boolean).join(' ');
  const dial = title.match(/\b(?:black|white|silver|blue|green|gold|champagne|brown|grey|gray|red|pink|purple|cream|beige)\s+dial\b/i)?.[0];
  const strap = specs.strap || title.match(/\b(?:leather|stainless steel|silicone|metal|titanium|resin|nylon|ceramic)\s?(?:strap|band|bracelet)\b/i)?.[0];
  const displayType = extractDisplayType(title, specs);
  const subtitle = [dial, strap, !(dial && strap) && displayType].filter(Boolean).slice(0, 2).map(value => value[0].toUpperCase() + value.slice(1));
  const rawModel = title.toLowerCase().startsWith(brand.toLowerCase() + ' ') ? title.slice(brand.length).trim() : title;
  const model = cleanText(rawModel) || title;
  const affiliate = row.affiliate === true ? safeUrl(row.url, 'retailer') : null;
  return {
    title, model, brand, seller, verified, image: photos[0],
    spec: watchesSection ? subtitle.join(' · ') : productTypes[section]?.[row.productType]?.[0] || '',
    search: [brand, title, dial, strap, displayType, seller, row.productType].filter(Boolean).join(' ').toLowerCase(),
    categories: watchesSection ? extractCategories(hint) : new Set([row.productType]),
    price: row.price, mrp: row.mrp, coins: row.coins, pct: row.pct, at: row.verifiedAt || '',
    discount: verified && row.mrp > row.price ? Math.floor(100 * (1 - row.price / row.mrp) + 1e-8) : 0,
    url: affiliate || safeUrl(row.url, 'retailer'), affiliate: Boolean(affiliate),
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
  if (item.discount) {
    discount.hidden = false;
    discount.classList.remove('badge-verified');
    discount.textContent = item.discount + '% OFF';
  } else if (item.verified) {
    discount.hidden = false;
    discount.classList.add('badge-verified');
    discount.textContent = 'Verified';
  } else {
    discount.hidden = true;
    discount.classList.remove('badge-verified');
    discount.textContent = '';
  }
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
}

function notifyShare(message) {
  const toast = $('#share-toast');
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 2200);
}

async function copyDeal(item, trigger) {
  if (!item.url) return;
  const summary = `${item.brand} ${item.model} — ${currency.format(item.price)} (+${number.format(item.coins)} SuperCoins · ${number.format(item.pct)}% SC back)\n${item.url}`;
  let copied = false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(summary);
      copied = true;
    }
  } catch { copied = false; }
  if (!copied) {
    const helper = document.createElement('textarea');
    helper.value = summary;
    helper.setAttribute('readonly', '');
    helper.className = 'sr-only';
    document.body.append(helper);
    helper.select();
    try { copied = document.execCommand('copy'); } catch { copied = false; }
    helper.remove();
  }
  if (copied) {
    trigger.dataset.copied = 'true';
    trigger.textContent = 'Copied ✓';
    notifyShare('Deal link copied to clipboard');
    setTimeout(() => {
      trigger.dataset.copied = 'false';
      trigger.textContent = 'Share';
    }, 1800);
  } else {
    notifyShare('Copy unavailable — use the Flipkart link directly');
  }
}

function dealCard(item) {
  const node = template.content.firstElementChild.cloneNode(true);
  const link = $('.deal-link', node);
  const share = $('.deal-share', node);
  if (item.url) {
    link.href = item.url;
    share.hidden = false;
    share.setAttribute('aria-label', 'Copy deal link for ' + item.brand + ' ' + item.model);
    share.addEventListener('click', event => {
      event.preventDefault();
      event.stopPropagation();
      copyDeal(item, share);
    });
  } else {
    $('.deal-cta', node).hidden = true;
    share.hidden = true;
  }
  watchImage($('img', node), item.image, item.title);
  dealBadges(node, item);
  $('.brand-name', node).textContent = item.brand;
  link.textContent = item.model;
  link.title = item.title;
  $('.spec', node).textContent = item.spec;
  $('.spec', node).hidden = !item.spec;
  const sellerMeta = $('.seller-meta', node);
  if (item.seller) {
    sellerMeta.hidden = false;
    $('.seller-name', sellerMeta).textContent = item.seller;
  } else {
    sellerMeta.hidden = true;
  }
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

function updateHeroAndAlerts() {
  const verifiedItems = catalog.filter(item => item.verified);
  const metrics = $('#hero-metrics');
  if (verifiedItems.length) {
    metrics.hidden = false;
    $('#metric-count').textContent = number.format(verifiedItems.length);
    const maxPct = Math.max(...verifiedItems.map(item => item.pct || 0));
    $('#metric-max-pct').textContent = number.format(maxPct);
  } else {
    metrics.hidden = true;
  }
  $('#editorial-strip').hidden = !verifiedItems.length;

  const primaryAlert = alertLinks.telegram || alertLinks.whatsapp || '';
  const primaryLabel = alertLinks.telegram ? 'Telegram Alerts' : 'WhatsApp Alerts';
  const headerAlert = $('#header-alerts');
  const heroAlert = $('#hero-alert');
  if (primaryAlert) {
    headerAlert.hidden = false;
    headerAlert.href = primaryAlert;
    headerAlert.textContent = primaryLabel + ' ↗';
    heroAlert.hidden = false;
    heroAlert.href = primaryAlert;
    heroAlert.textContent = 'Join ' + primaryLabel + ' ↗';
  } else {
    headerAlert.hidden = true;
    heroAlert.hidden = true;
  }

  const footerAlerts = $('#footer-alerts');
  footerAlerts.replaceChildren();
  const entries = [
    alertLinks.telegram && ['Telegram Alerts ↗', alertLinks.telegram],
    alertLinks.whatsapp && ['WhatsApp Alerts ↗', alertLinks.whatsapp],
  ].filter(Boolean);
  footerAlerts.hidden = entries.length === 0;
  for (const [label, href] of entries) {
    const a = element('a', label, 'footer-alert-link');
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    footerAlerts.append(a);
  }
}

function readUrl() {
  const params = new URLSearchParams(location.search);
  const requestedTier = params.get('tier') || params.get('reward');
  filters.tier = Object.hasOwn(tiers, requestedTier) ? requestedTier : 'all';
  const requestedPrice = params.get('price');
  filters.price = Object.hasOwn(priceRanges, requestedPrice) ? requestedPrice : 'all';
  filters.categories = new Set(params.getAll('category').filter(key => Object.hasOwn(categoryLabels, key)));
  filters.brand = params.get('brand') || '';
  filters.seller = params.get('seller') || '';
  filters.search = params.get('q') || '';
  filters.sort = [...sort.options].some(option => option.value === params.get('sort')) ? params.get('sort') : 'price';
  const parsedPage = Number.parseInt(params.get('page') || '1', 10);
  filters.page = Number.isFinite(parsedPage) && parsedPage >= 1 ? parsedPage : 1;
  search.value = filters.search;
  sort.value = filters.sort;
  sellerSelect.value = filters.seller;
}

function writeUrl(push = false, hash = location.hash) {
  const url = new URL(location.href);
  for (const key of ['tier', 'price', 'category', 'brand', 'seller', 'q', 'sort', 'page', 'show', 'watch', 'reward']) url.searchParams.delete(key);
  if (filters.tier !== 'all') url.searchParams.set('tier', filters.tier);
  if (filters.price !== 'all') url.searchParams.set('price', filters.price);
  for (const category of filters.categories) url.searchParams.append('category', category);
  if (filters.brand) url.searchParams.set('brand', filters.brand);
  if (filters.seller) url.searchParams.set('seller', filters.seller);
  if (filters.search) url.searchParams.set('q', filters.search);
  if (filters.sort !== 'price') url.searchParams.set('sort', filters.sort);
  if (filters.page > 1) url.searchParams.set('page', String(filters.page));
  url.hash = hash;
  if (url.href !== location.href) history[push ? 'pushState' : 'replaceState'](null, '', url);
}

function jumpToCollection() {
  const heading = $('#collection-title');
  heading.focus({ preventScroll: true });
  $('#collection').scrollIntoView({ behavior: 'smooth' });
}

function change(update, { push = true, keepPage = false } = {}) {
  update();
  if (!keepPage) filters.page = 1;
  writeUrl(push);
  render();
}

function reset() {
  change(() => {
    filters.tier = 'all';
    filters.price = 'all';
    filters.categories.clear();
    filters.brand = '';
    filters.seller = '';
    search.value = filters.search = '';
    sellerSelect.value = '';
    sort.value = filters.sort = 'price';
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
      list.append(node);
    }
  }
  for (const node of list.children) {
    node.setAttribute('aria-pressed', String(node.dataset.tier === filters.tier));
    $('.tier-count', node).textContent = phase === 'loading' ? '–' : number.format(counts[node.dataset.tier]);
  }
}

function updatePriceRanges() {
  const container = $('#price-ranges');
  if (!container.children.length) {
    for (const key of priceOrder) {
      const node = chip(priceRanges[key].label, false, () => change(() => { filters.price = key; }), 'category price-pill');
      node.dataset.price = key;
      container.append(node);
    }
  }
  for (const node of container.children) {
    node.setAttribute('aria-pressed', String(node.dataset.price === filters.price));
  }
}

function updateCategories() {
  const container = $('#categories');
  if (!container.children.length) {
    for (const [key, label] of [['all', watchesSection ? 'All styles' : 'All types'], ...Object.entries(categoryLabels)]) {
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

function renderSellerOptions() {
  const current = filters.seller;
  sellerSelect.replaceChildren(new Option('All sellers', ''), ...sellers.map(s => new Option(s, s)));
  if (current && sellers.includes(current)) sellerSelect.value = current;
  else {
    sellerSelect.value = '';
    if (filters.seller && phase === 'ready') filters.seller = '';
  }
  sellerWrap.hidden = sellers.length < 2;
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
  if (filters.price !== 'all') tags.push([priceRanges[filters.price].label, () => { filters.price = 'all'; }]);
  for (const key of filters.categories) tags.push([categoryLabels[key], () => filters.categories.delete(key)]);
  if (filters.brand) tags.push([filters.brand, () => { filters.brand = ''; }]);
  if (filters.seller) tags.push(['Seller: ' + filters.seller, () => { filters.seller = ''; sellerSelect.value = ''; }]);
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
  if (filters.seller && filters.seller !== item.seller) return false;
  if (!priceRanges[filters.price].matches(item)) return false;
  if (!filters.search.toLowerCase().split(/\s+/).every(word => item.search.includes(word))) return false;
  return groups.every(group => {
    const groupFilters = Object.keys(group).filter(key => filters.categories.has(key));
    return !groupFilters.length || groupFilters.some(key => item.categories.has(key));
  });
}

const compare = {
  price: (a, b) => (a.price ?? Infinity) - (b.price ?? Infinity),
  reward: (a, b) => (b.pct || 0) - (a.pct || 0),
  discount: (a, b) => b.discount - a.discount,
  latest: (a, b) => b.at.localeCompare(a.at),
};

function matchingProducts() {
  return catalog.filter(item => tiers[filters.tier].matches(item) && matchesOtherFilters(item))
    .sort((a, b) => Number(b.verified) - Number(a.verified) || compare[filters.sort](a, b) || a.model.localeCompare(b.model));
}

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
  pagination.hidden = true;
}

function renderPagination(totalItems) {
  const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
  if (filters.page > totalPages) {
    filters.page = totalPages;
    writeUrl(false);
  }
  if (totalPages <= 1) {
    pagination.hidden = true;
    pagination.replaceChildren();
    return;
  }
  pagination.hidden = false;
  const goToPage = page => {
    change(() => { filters.page = page; }, { keepPage: true });
    jumpToCollection();
  };
  const nodes = [];
  const prev = button('← Prev', () => goToPage(filters.page - 1), 'page-btn page-nav');
  prev.disabled = filters.page <= 1;
  nodes.push(prev);

  const pages = new Set([1, totalPages, filters.page - 1, filters.page, filters.page + 1].filter(p => p >= 1 && p <= totalPages));
  const ordered = [...pages].sort((a, b) => a - b);
  let last = 0;
  for (const p of ordered) {
    if (p - last > 1) nodes.push(element('span', '…', 'page-ellipsis'));
    const pageBtn = button(String(p), () => goToPage(p), 'page-btn');
    if (p === filters.page) {
      pageBtn.setAttribute('aria-current', 'page');
      pageBtn.classList.add('is-active');
    }
    nodes.push(pageBtn);
    last = p;
  }

  const next = button('Next →', () => goToPage(filters.page + 1), 'page-btn page-nav');
  next.disabled = filters.page >= totalPages;
  nodes.push(next);
  pagination.replaceChildren(...nodes);
}

function render() {
  updateTiers();
  updatePriceRanges();
  updateCategories();
  $('#brand-label').textContent = filters.brand || 'All brands';
  activeFilters();
  if (phase === 'loading') {
    drawSkeletons();
    return;
  }
  const shown = matchingProducts();
  const totalPages = Math.max(1, Math.ceil(shown.length / PAGE_SIZE));
  if (filters.page > totalPages) filters.page = totalPages;
  const startIdx = (filters.page - 1) * PAGE_SIZE;
  const pageItems = shown.slice(startIdx, startIdx + PAGE_SIZE);

  products.replaceChildren(...pageItems.map(dealCard));
  products.setAttribute('aria-busy', 'false');
  renderPagination(shown.length);

  const verifiedSuffix = shown.length && shown.every(item => item.verified) ? ' verified ' : ' ';
  const unit = watchesSection ? (shown.length === 1 ? 'watch' : 'watches') : (shown.length === 1 ? 'deal' : 'deals');
  $('#result-count').textContent = shown.length > PAGE_SIZE
    ? `Showing ${startIdx + 1}–${startIdx + pageItems.length} of ${number.format(shown.length)}${verifiedSuffix}${unit}`
    : `${number.format(shown.length)}${verifiedSuffix}${unit}`;

  const empty = $('#empty');
  const hasFilters = filters.tier !== 'all' || filters.price !== 'all' || filters.categories.size || filters.brand || filters.seller || filters.search;
  const isJackpotEmpty = phase === 'ready' && shown.length === 0 && filters.tier === '90';
  empty.hidden = shown.length > 0;
  $('h3', empty).textContent = phase === 'error' ? 'The collection is temporarily unavailable' :
    isJackpotEmpty ? 'No 90% Jackpots live right now' :
    hasFilters ? 'No ' + (watchesSection ? 'watches' : 'deals') + ' match these filters' : 'No verified offers right now';
  $('p', empty).textContent = phase === 'error' ? 'Try loading the latest offers again.' :
    isJackpotEmpty ? 'High-reward offers can change between checks. Browse the other reward tiers or come back after the next check.' :
    hasFilters ? 'Clear your filters or try a different brand, price range, or SuperCoin tier.' :
    serverStatus === 'refreshing' ? 'The next check is in progress. Offers will appear here as soon as the scan finishes.' :
      'Fresh prices and rewards appear after the next successful check.';
  const resetButton = $('#empty-reset');
  resetButton.hidden = phase !== 'error' && !hasFilters;
  resetButton.textContent = phase === 'error' ? 'Try again' : 'Clear filters';
  const fallbackButton = $('#empty-fallback');
  fallbackButton.hidden = !isJackpotEmpty;
  const emptyAlert = $('#empty-alert');
  const alertUrl = alertLinks.telegram || alertLinks.whatsapp || '';
  emptyAlert.hidden = !isJackpotEmpty || !alertUrl;
  if (!emptyAlert.hidden) emptyAlert.href = alertUrl;

  const status = $('#offer-status');
  const timestamp = checkedAt && new Date(checkedAt);
  status.hidden = !timestamp || !Number.isFinite(timestamp.getTime()) || !catalog.some(item => item.verified);
  if (!status.hidden) {
    status.textContent = 'Verified ' + timestamp.toLocaleString('en-IN', {
      day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata',
    }) + ' IST';
  }
}

const hostedShop = location.origin === 'https://dialfolio-india.onrender.com';
const catalogPage = hostedShop ? 'https://watch-edit-hourly.onrender.com/' : '/';
let embedded = document.getElementById('shop-data');

async function refresh() {
  if (pending || document.hidden) return;
  pending = true;
  try {
    let data = embedded?.textContent;
    embedded = null;
    if (!data) {
      const response = await fetch(catalogPage, { credentials: 'omit', signal: AbortSignal.timeout(60000) });
      if (!response.ok) throw new Error('Catalog unavailable');
      const html = await response.text();
      const match = html.match(/<script type="application\/json" id="shop-data">([^<]*)<\/script>/);
      if (!match) throw new Error('Catalog unavailable');
      data = match[1];
    }
    const result = JSON.parse(data);
    if (!Array.isArray(result.items)) throw new Error('Catalog unavailable');
    const homeRows = Array.isArray(result.homeItems) ? result.homeItems : [];
    const moreSections = result.sections || {};
    if (section === 'other' && !moreSections.other?.length && moreSections['personal-care']?.length) {
      location.replace('/?section=personal-care#collection');
      return;
    }
    const signature = JSON.stringify(result);
    if (phase === 'ready' && signature === lastPayload) return;
    lastPayload = signature;
    phase = 'ready';
    for (const [selector, rows] of [['#watch-count', result.items], ['#home-count', homeRows]]) {
      const badge = $(selector);
      if (badge) {
        badge.textContent = number.format(rows.filter(row => row.offerStatus === 'verified').length);
        badge.hidden = false;
      }
    }
    const sectionLinks = $('#more-sections');
    const links = Object.entries(sectionNames).flatMap(([name, label]) => {
      const items = moreSections[name];
      if (!Array.isArray(items) || !items.length) return [];
      const link = element('a', `${label} (${number.format(items.length)})`, 'category');
      link.href = `/?section=${name}#collection`;
      if (name === section) link.setAttribute('aria-current', 'page');
      return [link];
    });
    sectionLinks.replaceChildren(...links);
    sectionLinks.hidden = !links.length;
    const rows = watchesSection ? result.items : section === 'home' ? homeRows : moreSections[section] || [];
    catalog = rows.map(normalize).filter(item => item && (item.verified || (watchesSection && result.showUnverified === true)));
    brands = [...new Set(catalog.map(item => item.brand))].sort((a, b) => a.localeCompare(b));
    sellers = [...new Set(catalog.map(item => item.seller).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    alertLinks = {
      telegram: watchesSection ? safeUrl(result.alerts?.telegram, 'telegram') : '',
      whatsapp: watchesSection ? safeUrl(result.alerts?.whatsapp, 'whatsapp') : '',
    };
    checkedAt = result.updatedAt;
    serverStatus = result.status;
    renderBrandOptions();
    renderSellerOptions();
    updateHeroAndAlerts();
    if (watchesSection) spotlight();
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
$('#back-top').addEventListener('click', jumpToCollection);
new IntersectionObserver(([entry]) => {
  $('#back-top').hidden = entry.isIntersecting || entry.boundingClientRect.bottom >= 0;
}).observe($('.section-head'));
sort.addEventListener('change', () => change(() => { filters.sort = sort.value; }));
sellerSelect.addEventListener('change', () => change(() => { filters.seller = sellerSelect.value; }));
$('#strip-top-sc').addEventListener('click', () => {
  sort.value = 'reward';
  change(() => { filters.sort = 'reward'; });
  $('#collection-title').scrollIntoView({ behavior: 'smooth' });
});
$('#empty-fallback').addEventListener('click', () => change(() => { filters.tier = '50'; }));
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
  if (hostedShop) return;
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
if (watchesSection || section === 'home') $(watchesSection ? '#nav-watches' : '#nav-home').setAttribute('aria-current', 'page');
if (!watchesSection) {
  document.title = sectionNames[section] + ' | Dialfolio';
  $('.hero').hidden = true;
  $('#faq').hidden = true;
  $('.masthead a[href="#faq"]').hidden = true;
  $('#collection-title').textContent = sectionNames[section];
  $('#strip-heading').textContent = 'SuperCoins back on ' + sectionNames[section].toLowerCase();
  search.placeholder = 'Brand, product or seller';
  $('.search .sr-only').textContent = 'Search ' + sectionNames[section].toLowerCase();
  $('#categories').setAttribute('aria-label', 'Product type');
  $('#categories').hidden = !Object.keys(categoryLabels).length;
  $('#empty-fallback').textContent = 'Browse 50% Back deals';
}
readUrl();
render();
refresh();

/* Exchange-Accounting — مكوّنات Alpine.js الخفيفة
   (الصفحات نفسها مبنية بالسيرفر بـ Jinja؛ هون بس التفاعل) */
'use strict';

const csrfToken = () => document.querySelector('meta[name="csrf-token"]').content;
const readJSON = (id, fallback) => {
  const el = document.getElementById(id);
  try { return el ? JSON.parse(el.textContent) : fallback; } catch (_) { return fallback; }
};
const parseNum = (v) => {
  const n = parseFloat(String(v ?? '').replace(/,/g, '').replace(/[٠-٩]/g, (d) => '٠١٢٣٤٥٦٧٨٩'.indexOf(d)));
  return Number.isFinite(n) ? n : 0;
};
const trim = (n, d) => (n ? String(Number(Number(n).toFixed(d))) : '');
const fmt = (n, d = 3) => new Intl.NumberFormat('en-US', { maximumFractionDigits: d }).format(n || 0);

document.addEventListener('alpine:init', () => {
  // رسائل التنبيه بتختفي لحالها
  Alpine.data('flashes', () => ({
    show: true,
    init() { setTimeout(() => { this.show = false; }, 4500); },
  }));

  // ─── اختيار العميل مع البحث ────────────────────────────────────────
  Alpine.data('clientPicker', (selected = null, optional = false) => ({
    clients: readJSON('clients-data', []),
    selectedId: selected,
    query: '',
    open: false,
    hl: 0,
    init() {
      const c = this.clients.find((x) => x.id === this.selectedId);
      if (c) this.query = c.name;
    },
    get results() {
      const q = this.query.trim().toLowerCase();
      const sel = this.clients.find((x) => x.id === this.selectedId);
      if (sel && sel.name === this.query) return this.clients.slice(0, 60);
      return this.clients.filter((c) => !q || c.name.toLowerCase().includes(q) || (c.phone || '').includes(q)).slice(0, 60);
    },
    get selectedValue() { return this.selectedId == null ? '' : this.selectedId; },
    get exact() {
      const q = this.query.trim().toLowerCase();
      return this.clients.some((c) => c.name.trim().toLowerCase() === q);
    },
    openList() { this.open = true; this.hl = 0; },
    onInput() { this.selectedId = null; this.open = true; this.hl = 0; },
    move(d) { this.open = true; this.hl = Math.max(0, Math.min(this.results.length - 1, this.hl + d)); },
    pick(i) {
      const c = this.results[i];
      if (!c) return;
      this.selectedId = c.id;
      this.query = c.name;
      this.open = false;
    },
    close() {
      this.open = false;
      if (!this.selectedId) this.query = '';
    },
    newClientUrl() {
      const back = location.pathname + location.search.replace(/([?&])pick=\d+&?/, '$1').replace(/[?&]$/, '');
      return `/settings/clients/new?name=${encodeURIComponent(this.query.trim())}&next=${encodeURIComponent(back)}`;
    },
  }));

  // ─── نماذج العمليات: (للصرافة) اقتراح السعر والحساب بالاتجاهين ──────
  // كل العملات المعرّفة متاحة بكل الخزائن تلقائياً.
  Alpine.data('opForm', (initial = {}) => ({
    allCurrencies: readJSON('currencies-data', []),
    local: readJSON('local-currency', 'LYD'),
    rates: readJSON('rates-data', {}),
    kind: initial.kind || 'buy',
    vaultId: String(initial.vault_id || ''),
    toVaultId: String(initial.to_vault_id || ''),
    commVaultId: String(initial.commission_vault_id || ''),
    currency: initial.currency || '',
    commCurrency: initial.commission_currency || '',
    ctype: initial.commission_type === 'لنا' ? 'لنا' : 'علينا',
    submitting: false, // بيعطّل الزر بعد أول ضغطة
    amount: initial.amount || '',
    rate: initial.rate || '',
    equiv: initial.equiv || '',
    autoRate: !initial.rate,
    init() {
      // الخزائن الافتراضية: الأولى للخروج، الثانية للدخول، والعمولة على خزينة الخروج
      const ids = Array.from(this.$el.querySelectorAll('select[name=vault_id] option')).map((o) => o.value);
      if (!this.vaultId) this.vaultId = ids[0] || '';
      if (!this.toVaultId) this.toVaultId = ids.find((id) => id !== this.vaultId) || this.vaultId;
      if (!this.commVaultId) this.commVaultId = this.vaultId;
      this.fixCurrency();
      this.$watch('vaultId', () => { this.commVaultId = this.vaultId; });
      this.$watch('kind', () => { this.autoRate = true; this.suggest(); });
      this.$watch('currency', () => { this.autoRate = true; this.suggest(); });
      this.suggest();
    },
    // الصرافة: كل العملات ما عدا المحلية (هي المقابل) | باقي النماذج: كل العملات
    get fxOptions() { return this.allCurrencies.filter((c) => c.code !== this.local); },
    get allOptions() { return this.allCurrencies; },
    fixCurrency() {
      const list = (this.$el.dataset.mode === 'exchange' ? this.fxOptions : this.allOptions).map((c) => c.code);
      if (!list.includes(this.currency)) this.currency = list[0] || '';
      if (!this.commCurrency) this.commCurrency = this.currency;
    },
    get suggested() {
      const c = this.rates[this.currency];
      const l = this.rates[this.local];
      if (!c || !l) return 0;
      const side = this.kind === 'buy' ? 'buy' : 'sell';
      return l[side] ? c[side] / l[side] : 0;
    },
    suggest() {
      if (this.autoRate && this.suggested) { this.rate = trim(this.suggested, 6); this.calc('rate'); }
    },
    calc(src) {
      const a = parseNum(this.amount); const r = parseNum(this.rate); const e = parseNum(this.equiv);
      if (src === 'rate' && r) this.autoRate = false;
      if (src === 'equiv') { this.autoRate = false; if (a > 0 && e > 0) this.rate = trim(e / a, 6); return; }
      if (a > 0 && r > 0) this.equiv = trim(a * r, 3);
      else if (src === 'amount' && a > 0 && e > 0) this.rate = trim(e / a, 6);
    },
    get preview() {
      const a = parseNum(this.amount); const r = parseNum(this.rate); const e = parseNum(this.equiv);
      if (!(a > 0 && r > 0 && e > 0)) return '';
      return `${fmt(a)} ${this.currency} × ${fmt(r, 6)}`;
    },
    get previewTotal() { return fmt(parseNum(this.equiv)); },
  }));

  // ─── مشاركة PDF عبر واتساب ─────────────────────────────────────────
  // موبايل: Web Share API بيشارك ملف الـ PDF نفسه.
  // كمبيوتر: رابط wa.me فيه رابط موقّع للكشف صالح لمدة محددة.
  Alpine.data('shareDoc', (endpoint) => ({
    busy: false,
    note: '',
    canShareFiles() {
      try {
        return !!(navigator.canShare && navigator.canShare({ files: [new File(['x'], 'x.pdf', { type: 'application/pdf' })] }));
      } catch (_) { return false; }
    },
    async share() {
      const mobile = this.canShareFiles() && matchMedia('(pointer: coarse)').matches;
      const win = mobile ? null : window.open('', '_blank'); // نفتح النافذة فوراً حتى ما يمنعها المتصفح
      this.busy = true;
      this.note = '';
      try {
        const res = await fetch(endpoint, { method: 'POST', headers: { 'X-CSRFToken': csrfToken(), Accept: 'application/json' } });
        if (!res.ok) throw new Error('تعذر إنشاء رابط المشاركة');
        const data = await res.json();
        if (mobile) {
          const pdf = await fetch(data.pdf_url, { credentials: 'same-origin' });
          const blob = await pdf.blob();
          if (blob.type === 'application/pdf') {
            await navigator.share({ files: [new File([blob], data.filename, { type: 'application/pdf' })], text: data.text });
            return;
          }
          location.href = data.wa_url; // PDF غير متوفر على السيرفر → نشارك الرابط
          return;
        }
        if (win) win.location = data.wa_url; else location.href = data.wa_url;
        this.note = `تم فتح واتساب — الرابط صالح لمدة ${data.hours} ساعة.`;
      } catch (e) {
        if (win) win.close();
        if (e.name !== 'AbortError') this.note = e.message || 'تعذرت المشاركة';
      } finally {
        this.busy = false;
      }
    },
  }));
});

// تأكيد قبل الحذف: <form data-confirm="...">
document.addEventListener('submit', (e) => {
  const msg = e.target.getAttribute('data-confirm');
  if (msg && !window.confirm(msg)) e.preventDefault();
});

// طباعة: <button data-print>
document.addEventListener('click', (e) => {
  if (e.target.closest('[data-print]')) window.print();
});

// تفعيل الـ PWA
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {}));
}

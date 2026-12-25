/** الألوان معرّفة كمتغيرات CSS بـ input.css حتى يشتغل الوضع الفاتح والداكن بنفس الأسماء */
const v = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

module.exports = {
  content: ['./app/templates/**/*.html', './app/static/js/app.js'],
  darkMode: 'class',
  // كلاسات بتنبني ديناميكياً بالقوالب (tag-{{ kind }}) — لازم تنحفظ بالبناء
  safelist: ['dark', 'tag-buy', 'tag-sell', 'tag-deposit', 'tag-withdraw', 'tag-transfer', 'tag-opening', 'tag-neutral', 'tag-ok', 'pos', 'neg'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"IBM Plex Sans Arabic"', 'system-ui', 'sans-serif'],
        mono: ['"IBM Plex Mono"', 'ui-monospace', 'monospace'],
      },
      colors: {
        bg: v('bg'), bg2: v('bg2'), surface: v('surface'), surface2: v('surface2'),
        line: v('line'), line2: v('line2'), ink: v('ink'), ink2: v('ink2'), muted: v('muted'),
        accent: v('accent'), 'accent-ink': v('accent-ink'), brass: v('brass'),
        buy: v('buy'), sell: v('sell'), dep: v('dep'), wd: v('wd'), trf: v('trf'),
      },
      borderRadius: { xl: '14px', '2xl': '18px' },
      boxShadow: {
        card: '0 1px 2px rgb(0 0 0 / .04), 0 4px 18px rgb(0 0 0 / .05)',
        pop: '0 18px 50px rgb(0 0 0 / .2)',
      },
    },
  },
  plugins: [],
};

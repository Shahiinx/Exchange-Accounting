// يُحمَّل بالـ <head> قبل الرسم حتى ما يصير وميض بالوضع الداكن
(function () {
  var KEY = 'exchange-accounting-theme';
  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  var dark = saved ? saved === 'dark' : window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  document.documentElement.classList.toggle('dark', dark);
  document.addEventListener('click', function (e) {
    if (!e.target.closest('[data-theme-toggle]')) return;
    var on = document.documentElement.classList.toggle('dark');
    try { localStorage.setItem(KEY, on ? 'dark' : 'light'); } catch (e) {}
  });
})();

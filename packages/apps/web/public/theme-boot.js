// The theme before the first paint (lib/theme.ts keeps it after): the person's choice,
// else the system's. A file of its own: the site's policy runs no inline script.
(function () {
  var theme = 'dark';
  try {
    var chosen = localStorage.getItem('knoria:theme');
    theme =
      chosen === 'light' || chosen === 'dark'
        ? chosen
        : window.matchMedia('(prefers-color-scheme: light)').matches
          ? 'light'
          : 'dark';
  } catch (e) {
    /* no storage: the system's, else dark */
  }
  document.documentElement.dataset.theme = theme;
})();

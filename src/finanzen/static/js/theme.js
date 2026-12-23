// Läuft vor dem ersten Zeichnen, damit die Seite nicht kurz in der falschen Farbe aufblitzt.
(function () {
  var theme = localStorage.getItem("finanzen-theme");
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
})();

// Applies the saved theme before the page draws, so there's no white flash.
// "auto" follows the computer's light/dark setting.
(function () {
  var pref = "auto";
  try { pref = localStorage.getItem("mm-theme") || "auto"; } catch (error) { /* private mode */ }
  var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function apply() {
    var dark = pref === "dark" || (pref === "auto" && media && media.matches);
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
    document.documentElement.setAttribute("data-theme-pref", pref);
  }
  apply();
  if (media && media.addEventListener) media.addEventListener("change", apply);
  window.mediaManagerTheme = {
    get: function () { return pref; },
    set: function (value) {
      pref = value;
      try { localStorage.setItem("mm-theme", value); } catch (error) { /* not saved, still applied */ }
      apply();
    },
  };
})();

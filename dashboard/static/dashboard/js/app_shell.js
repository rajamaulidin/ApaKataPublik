(function () {
  var toggle = document.getElementById("mobile-nav-toggle");
  var panel = document.getElementById("primary-nav-panel");
  if (toggle && panel) {
    toggle.addEventListener("click", function () {
      var expanded = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", expanded ? "false" : "true");
      panel.classList.toggle("is-open", !expanded);
    });
    document.addEventListener("keydown", function (evt) {
      if (evt.key === "Escape" && panel.classList.contains("is-open")) {
        panel.classList.remove("is-open");
        toggle.setAttribute("aria-expanded", "false");
        toggle.focus();
      }
    });
  }

  document.body.addEventListener("htmx:beforeSwap", function (evt) {
    if (evt.detail.xhr.status === 429 || evt.detail.xhr.status === 403) {
      evt.detail.shouldSwap = true;
      evt.detail.isError = false;
    }
  });
})();

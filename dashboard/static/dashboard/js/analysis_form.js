(function () {
  var form = document.getElementById("analysis-form");
  var submitBtn = document.getElementById("submit-analysis-btn");
  if (!form || !submitBtn) return;

  var defaultLabel = submitBtn.textContent.trim();
  var submitted = false;

  form.addEventListener("submit", function (evt) {
    if (submitted) {
      evt.preventDefault();
      return;
    }
    submitted = true;
    submitBtn.disabled = true;
    submitBtn.setAttribute("aria-busy", "true");
    submitBtn.textContent = "Memvalidasi & memulai analisis...";
  });

  window.addEventListener("pageshow", function () {
    submitted = false;
    submitBtn.disabled = false;
    submitBtn.removeAttribute("aria-busy");
    submitBtn.textContent = defaultLabel;
  });
})();

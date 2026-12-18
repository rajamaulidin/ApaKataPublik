/* Shared report tabs (keyboard roving tabindex), clipboard copy, and Chart.js setup for job_detail and demo. */
document.addEventListener("DOMContentLoaded", function () {
  var tabButtons = Array.prototype.slice.call(document.querySelectorAll(".report-tab[data-tab-target]"));
  var feedbackEl = document.getElementById("copy-bab4-feedback");
  var copyBtn = document.getElementById("copy-bab4-btn");
  var activeCopyLabel = "Ringkasan";

  function getActiveCopyElement() {
    var activePanel = document.querySelector(".report-panel:not([hidden])");
    if (activePanel) {
      var src = activePanel.querySelector("[data-copy-source]");
      if (src) return src;
    }
    return document.getElementById("bab4-summary-text");
  }

  function activateTab(btn, moveFocus) {
    activeCopyLabel = btn.getAttribute("data-copy-label") || "Ringkasan";
    if (copyBtn) copyBtn.textContent = "Salin " + activeCopyLabel;
    tabButtons.forEach(function (other) {
      var isSelected = other === btn;
      other.classList.toggle("is-active", isSelected);
      other.setAttribute("aria-selected", isSelected ? "true" : "false");
      other.setAttribute("tabindex", isSelected ? "0" : "-1");
      var panel = document.getElementById(other.getAttribute("data-tab-target"));
      if (panel) panel.hidden = !isSelected;
    });
    if (moveFocus) btn.focus();
    if (feedbackEl) feedbackEl.textContent = "";
  }

  if (tabButtons.length > 0) {
    tabButtons.forEach(function (btn, idx) {
      btn.setAttribute("tabindex", idx === 0 ? "0" : "-1");
      btn.addEventListener("click", function () {
        activateTab(btn, false);
      });
      btn.addEventListener("keydown", function (evt) {
        var nextIndex = null;
        if (evt.key === "ArrowRight") nextIndex = (idx + 1) % tabButtons.length;
        else if (evt.key === "ArrowLeft") nextIndex = (idx - 1 + tabButtons.length) % tabButtons.length;
        else if (evt.key === "Home") nextIndex = 0;
        else if (evt.key === "End") nextIndex = tabButtons.length - 1;
        if (nextIndex !== null) {
          evt.preventDefault();
          activateTab(tabButtons[nextIndex], true);
        }
      });
    });
  }

  if (copyBtn) {
    function fallbackCopy(text) {
      var tmp = document.createElement("textarea");
      tmp.value = text;
      tmp.setAttribute("readonly", "");
      tmp.style.position = "fixed";
      tmp.style.opacity = "0";
      document.body.appendChild(tmp);
      tmp.select();
      document.execCommand("copy");
      document.body.removeChild(tmp);
    }

    copyBtn.addEventListener("click", function () {
      var sourceEl = getActiveCopyElement();
      if (!sourceEl) return;
      var text = (sourceEl.value !== undefined ? sourceEl.value : sourceEl.textContent || "").trim();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () {
          if (feedbackEl) feedbackEl.textContent = activeCopyLabel + " berhasil disalin.";
        }).catch(function () {
          fallbackCopy(text);
          if (feedbackEl) feedbackEl.textContent = activeCopyLabel + " disalin.";
        });
      } else {
        fallbackCopy(text);
        if (feedbackEl) feedbackEl.textContent = activeCopyLabel + " disalin.";
      }
    });
  }

  var dataEl = document.getElementById("sentiment-chart-data");
  if (dataEl && typeof Chart === "undefined") {
    ["sentiment-bar-chart", "sentiment-doughnut-chart"].forEach(function (cid) {
      var canvas = document.getElementById(cid);
      if (canvas && canvas.parentElement) {
        var note = document.createElement("p");
        note.className = "m-0 text-sm";
        note.style.color = "var(--text-secondary)";
        note.textContent = "Grafik interaktif tidak dapat dimuat. Gunakan pratinjau & unduhan PNG 300 DPI di bawah.";
        canvas.parentElement.replaceChild(note, canvas);
      }
    });
  }

  if (dataEl && typeof Chart !== "undefined") {
    var payload = JSON.parse(dataEl.textContent);
    var barCanvas = document.getElementById("sentiment-bar-chart");
    if (barCanvas) {
      new Chart(barCanvas, {
        type: "bar",
        data: {
          labels: payload.labels,
          datasets: [{
            label: "Jumlah Komentar",
            data: payload.counts,
            backgroundColor: payload.colors,
            borderRadius: 6
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: { y: { beginAtZero: true, ticks: { precision: 0 } } }
        }
      });
    }

    var doughnutCanvas = document.getElementById("sentiment-doughnut-chart");
    if (doughnutCanvas) {
      new Chart(doughnutCanvas, {
        type: "doughnut",
        data: {
          labels: payload.labels,
          datasets: [{
            data: payload.percentages,
            backgroundColor: payload.colors,
            borderWidth: 2,
            borderColor: "#FFFFFF"
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: "bottom" }
          }
        }
      });
    }
  }
});

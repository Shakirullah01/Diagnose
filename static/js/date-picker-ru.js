(function () {
  function initRuDatePickers() {
    if (typeof flatpickr === 'undefined') return;
    var locale = flatpickr.l10ns && flatpickr.l10ns.ru ? flatpickr.l10ns.ru : 'ru';
    document.querySelectorAll('input.date-picker-ru').forEach(function (el) {
      if (el._flatpickr) return;
      var opts = {
        locale: locale,
        dateFormat: 'd.m.Y',
        allowInput: true,
        disableMobile: true,
      };
      if (el.dataset.maxDate === 'today') {
        opts.maxDate = 'today';
      }
      flatpickr(el, opts);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initRuDatePickers);
  } else {
    initRuDatePickers();
  }
  window.initRuDatePickers = initRuDatePickers;
})();

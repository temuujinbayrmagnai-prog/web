// Гар утасны цэс
(function () {
    var nav = document.getElementById('navbar'), btn = document.getElementById('navToggle');
    if (nav && btn) {
        btn.addEventListener('click', function () {
            var open = nav.classList.toggle('open');
            btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        });
    }
    // Устгахын өмнө баталгаажуулах
    document.querySelectorAll('form[data-confirm]').forEach(function (f) {
        f.addEventListener('submit', function (e) {
            if (!window.confirm(f.getAttribute('data-confirm'))) e.preventDefault();
        });
    });
    // Тестийн явц
    var prog = document.getElementById('progress');
    if (prog) {
        var radios = document.querySelectorAll('.q-card input[type=radio]');
        var total = new Set(Array.from(radios).map(function (r) { return r.name; })).size;
        var update = function () {
            var done = new Set(Array.from(radios).filter(function (r) { return r.checked; }).map(function (r) { return r.name; })).size;
            prog.textContent = done + ' / ' + total + ' хариулсан';
        };
        radios.forEach(function (r) { r.addEventListener('change', update); });
    }
})();

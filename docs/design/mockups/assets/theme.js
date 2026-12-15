/* Mockup-only: theme toggle. Default light; ?theme=dark overrides; the choice is remembered. */
(function () {
    var root = document.documentElement;
    var script = document.currentScript;
    var params = new URLSearchParams(location.search);
    var key = 'omni-mock-theme';
    var theme = params.get('theme');
    if (theme !== 'light' && theme !== 'dark') {
        try { theme = localStorage.getItem(key); } catch (e) { theme = null; }
    }
    root.setAttribute('data-theme', theme === 'dark' ? 'dark' : 'light');
    if (params.has('shot')) root.setAttribute('data-shot', '');

    document.addEventListener('DOMContentLoaded', function () {
        var bar = document.createElement('div');
        bar.className = 'mock-bar';
        var index = document.createElement('a');
        index.href = (script.getAttribute('data-root') || '') + 'index.html';
        index.textContent = 'Mockups';
        var toggle = document.createElement('button');
        toggle.type = 'button';
        function label() { toggle.textContent = root.getAttribute('data-theme') === 'dark' ? 'Light' : 'Dark'; }
        toggle.addEventListener('click', function () {
            var next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
            root.setAttribute('data-theme', next);
            try { localStorage.setItem(key, next); } catch (e) {}
            if (params.has('theme')) { params.set('theme', next); history.replaceState(null, '', '?' + params.toString()); }
            label();
        });
        label();
        bar.appendChild(index);
        bar.appendChild(toggle);
        document.body.appendChild(bar);
    });
})();

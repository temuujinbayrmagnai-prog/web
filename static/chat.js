(function () {
    var log = document.getElementById('log'), form = document.getElementById('chatForm');
    var input = document.getElementById('msg'), send = document.getElementById('send');
    var suggest = document.getElementById('suggest');
    var csrf = document.querySelector('meta[name="csrf-token"]').content;
    var history = [];

    function add(text, who, links) {
        var d = document.createElement('div');
        d.className = 'msg ' + who;
        d.textContent = text;                       // textContent: XSS-ээс хамгаална
        if (links && links.length) {
            var s = document.createElement('div'); s.className = 'srcs';
            links.forEach(function (l) {
                var a = document.createElement('a'); a.href = l.url; a.textContent = '📘 ' + l.title; s.appendChild(a);
            });
            d.appendChild(s);
        }
        log.appendChild(d); log.scrollTop = log.scrollHeight;
        return d;
    }

    async function ask(text) {
        add(text, 'me');
        if (suggest) suggest.remove(), suggest = null;
        input.value = ''; send.disabled = true; input.disabled = true;
        var typing = document.createElement('div');
        typing.className = 'msg bot typing'; typing.innerHTML = '<span></span><span></span><span></span>';
        log.appendChild(typing); log.scrollTop = log.scrollHeight;
        try {
            var res = await fetch('/api/ai', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
                body: JSON.stringify({ message: text, history: history })
            });
            var data = await res.json();
            typing.remove();
            if (!res.ok) { add(data.error || 'Алдаа гарлаа. Дахин оролдоно уу.', 'bot'); }
            else {
                add(data.reply, 'bot', data.links);
                history.push({ role: 'user', content: text }, { role: 'assistant', content: data.reply });
                history = history.slice(-8);
            }
        } catch (e) {
            typing.remove(); add('Сүлжээний алдаа гарлаа. Дахин оролдоно уу.', 'bot');
        }
        send.disabled = false; input.disabled = false; input.focus();
    }

    form.addEventListener('submit', function (e) {
        e.preventDefault();
        var t = input.value.trim(); if (t) ask(t);
    });
    if (suggest) suggest.addEventListener('click', function (e) {
        if (e.target.tagName === 'BUTTON') ask(e.target.textContent);
    });
})();

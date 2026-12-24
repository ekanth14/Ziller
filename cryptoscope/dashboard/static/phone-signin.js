/* "Use phone" in every sign-in box. This PC and the phone show the same two digits; the fingerprint signs you in here. */
(() => {
'use strict';
const box = document.getElementById('login') || document.getElementById('dlg-login');
if (!box) return;
const row = box.querySelector('.row'), err = box.querySelector('.err'), fields = [...box.querySelectorAll('label')];
const submit = row.querySelector('.btn.primary');
const use = Object.assign(document.createElement('button'), {type: 'button', className: 'btn use-phone', textContent: 'Use phone', hidden: true});
const wait = Object.assign(document.createElement('div'), {className: 'phone-wait', hidden: true});
const num = document.createElement('output'), say = document.createElement('p');
say.textContent = 'Open ZILLERS on your phone. If it shows this number, touch the sensor.';
wait.append(num, say);
row.prepend(use);
err.before(wait);
let asking = 0;

const post = async (path, body) => {
  const res = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.error || `Request failed (${res.status})`);
  return out;
};
function show(waiting) {
  wait.hidden = !waiting;
  fields.forEach(f => { f.hidden = waiting; });
  submit.hidden = use.hidden = waiting;
}
function stop() { asking++; show(false); }

use.addEventListener('click', async () => {
  const mine = ++asking;
  err.textContent = '';
  try {
    const ask = await post('/api/phone/signin');
    if (mine !== asking) return;
    num.textContent = ask.number;
    show(true);
    while (mine === asking) {
      await new Promise(r => setTimeout(r, 1500));
      if (mine !== asking) return;
      if (!(await post('/api/phone/signin/collect', {ticket: ask.ticket})).waiting) return location.reload();
    }
  } catch (e) {
    if (mine === asking) { stop(); err.textContent = e.message; }
  }
});
box.addEventListener('close', stop);
new MutationObserver(async () => {
  if (!box.open) return;
  try { use.hidden = !(await (await fetch('/api/phone/status')).json()).paired || !wait.hidden; } catch { use.hidden = true; }
}).observe(box, {attributes: true, attributeFilter: ['open']});
})();

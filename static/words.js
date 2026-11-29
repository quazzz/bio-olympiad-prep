/*
 * "Minu sõnad" — select a word or phrase in any question and add it to the
 * personal list of unknown terms (stored server-side in data/vocabulary.json).
 *
 * Works on every element with class "word-scope" (question cards on the quiz
 * and results pages). Each scope carries data-set and data-qid so the word
 * remembers which question it came from.
 *
 * Also highlights terms that are already on the list (including inflected
 * Estonian forms, e.g. "eukromatiin" also marks "eukromatiinina").
 */
(function () {
  const scopes = document.querySelectorAll('.word-scope');
  if (!scopes.length) return;

  // ---------- floating "add" button ----------
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'word-add-btn';
  btn.textContent = '＋ Lisa „Minu sõnadesse"';
  btn.hidden = true;
  document.body.appendChild(btn);

  const toast = document.createElement('div');
  toast.className = 'word-toast';
  toast.hidden = true;
  document.body.appendChild(toast);

  let pending = null; // {term, context, setId, qid}

  function scopeOf(node) {
    const el = node && (node.nodeType === 1 ? node : node.parentElement);
    return el ? el.closest('.word-scope') : null;
  }

  function sentenceAround(text, term) {
    const i = text.toLowerCase().indexOf(term.toLowerCase());
    if (i < 0) return text.slice(0, 200);
    const start = Math.max(text.lastIndexOf('.', i) + 1, i - 160, 0);
    let end = text.indexOf('.', i + term.length);
    end = end < 0 ? Math.min(text.length, i + term.length + 160) : Math.min(end + 1, i + term.length + 160);
    return (start > 0 ? '… ' : '') + text.slice(start, end).trim() + (end < text.length ? ' …' : '');
  }

  function onSelection() {
    const sel = window.getSelection();
    const text = sel ? sel.toString().replace(/\s+/g, ' ').trim() : '';
    if (!text || text.length > 120 || sel.rangeCount === 0) {
      btn.hidden = true;
      pending = null;
      return;
    }
    const scope = scopeOf(sel.anchorNode);
    if (!scope || scope !== scopeOf(sel.focusNode)) {
      btn.hidden = true;
      return;
    }
    const container = sel.anchorNode.parentElement.closest('.question-text, .option-text, li, p') || scope;
    pending = {
      term: text,
      context: sentenceAround(container.textContent.replace(/\s+/g, ' '), text),
      setId: scope.dataset.set,
      qid: parseInt(scope.dataset.qid, 10),
    };
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    btn.hidden = false;
    const top = window.scrollY + rect.top - btn.offsetHeight - 8;
    btn.style.top = Math.max(top, window.scrollY + 4) + 'px';
    btn.style.left = Math.max(8, Math.min(window.scrollX + rect.left, window.scrollX + document.documentElement.clientWidth - btn.offsetWidth - 8)) + 'px';
  }

  document.addEventListener('mouseup', () => setTimeout(onSelection, 0));
  document.addEventListener('keyup', (e) => { if (e.shiftKey) onSelection(); });
  document.addEventListener('selectionchange', () => {
    // touch devices: there is no mouseup after a long-press selection
    if (matchMedia('(pointer: coarse)').matches) setTimeout(onSelection, 50);
    else if (!window.getSelection().toString()) btn.hidden = true;
  });

  // Selecting text inside an answer option must not tick the radio button
  document.querySelectorAll('label.option').forEach((label) => {
    label.addEventListener('click', (e) => {
      if (window.getSelection().toString().trim() && e.target.tagName !== 'INPUT') e.preventDefault();
    });
  });

  btn.addEventListener('mousedown', (e) => e.preventDefault()); // keep selection
  btn.addEventListener('click', async () => {
    if (!pending) return;
    const payload = {
      term: pending.term,
      context: pending.context,
      set_id: pending.setId,
      question_id: pending.qid,
    };
    btn.hidden = true;
    try {
      const res = await fetch(window.WORDS_API || '/api/words', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || res.statusText);
      showToast(data.existed
        ? `„${data.word.term}" oli juba listis — lisasin selle küsimuse viite.`
        : `Lisatud: „${data.word.term}"`);
      window.getSelection().removeAllRanges();
      if (!data.existed) bumpCounter(1);
      await refreshHighlights();
    } catch (err) {
      showToast('Ei õnnestunud lisada: ' + err.message, true);
    }
  });

  function showToast(msg, isError) {
    toast.textContent = msg;
    toast.classList.toggle('word-toast-error', !!isError);
    toast.hidden = false;
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => (toast.hidden = true), 2600);
  }

  function bumpCounter(delta) {
    const c = document.getElementById('vocab-count');
    if (!c) return;
    const n = (parseInt(c.textContent, 10) || 0) + delta;
    c.textContent = n;
    c.hidden = n <= 0;
  }

  // ---------- highlight words already on the list ----------
  const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

  function clearMarks() {
    document.querySelectorAll('mark.vocab-mark').forEach((m) => {
      m.replaceWith(document.createTextNode(m.textContent));
    });
    scopes.forEach((s) => s.normalize());
  }

  async function refreshHighlights() {
    let words;
    try {
      const res = await fetch(window.WORDS_API || '/api/words');
      words = await res.json();
    } catch (e) {
      return;
    }
    clearMarks();
    words = words.filter((w) => !w.learned && w.term.length >= 2);
    if (!words.length) return;
    words.sort((a, b) => b.term.length - a.term.length);
    const notes = new Map(words.map((w) => [w.term.toLowerCase(), w.note]));
    // Short terms must match exactly; longer ones also match inflected forms
    const parts = words.map((w) => escapeRe(w.term) + (w.term.length > 3 ? '\\p{L}*' : ''));
    const re = new RegExp('(?<!\\p{L})(?:' + parts.join('|') + ')(?!\\p{L})', 'giu');

    const targets = document.querySelectorAll('.word-scope .question-text, .word-scope .option-text, .word-scope .review-options li');
    targets.forEach((el) => {
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      const nodes = [];
      while (walker.nextNode()) nodes.push(walker.currentNode);
      nodes.forEach((node) => {
        const text = node.nodeValue;
        re.lastIndex = 0;
        if (!re.test(text)) return;
        re.lastIndex = 0;
        const frag = document.createDocumentFragment();
        let last = 0;
        let m;
        while ((m = re.exec(text))) {
          frag.appendChild(document.createTextNode(text.slice(last, m.index)));
          const mark = document.createElement('mark');
          mark.className = 'vocab-mark';
          mark.textContent = m[0];
          const lower = m[0].toLowerCase();
          let note = '';
          for (const [term, n] of notes) if (lower.startsWith(term)) { note = n; break; }
          mark.title = note ? note : 'Sinu sõnalistis — selgitus veel puudub';
          frag.appendChild(mark);
          last = m.index + m[0].length;
        }
        frag.appendChild(document.createTextNode(text.slice(last)));
        node.replaceWith(frag);
      });
    });
  }

  refreshHighlights();
})();

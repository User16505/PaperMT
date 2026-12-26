/* Markdown + TeX preview and self-contained HTML export. Load before tex-svg.js. */
(() => {
  'use strict';
  const cssURL = new URL('paper.css', document.currentScript?.src || document.baseURI);
  const md = window.markdownit({html: true, linkify: false, typographer: false});
  const escape = md.utils.escapeHtml;
  const jobs = new WeakMap();
  const maxTex = 16384;

  // Only use bundled TeX packages. No autoload, \require, user macros, URL or HTML commands.
  window.MathJax = {
    startup: {typeset: false},
    options: {enableMenu: false},
    tex: {
      packages: ['base', 'ams', 'configmacros', 'boldsymbol', 'cases', 'mathtools', 'textmacros',
                 'upgreek', 'cancel', 'braket'],
      macros: {bm: ['\\boldsymbol{#1}', 1]},
      maxBuffer: maxTex, maxMacros: 2000
    },
    svg: {fontCache: 'none'}
  };

  const pairs = {'$': '$', '$$': '$$', '\\(': '\\)', '\\[': '\\]'};
  // A formula recognizer can return a complete LaTeX environment without
  // outer dollar signs. Preserve its alignment, row breaks and nested arrays.
  const environment = /^\\begin\{(?:(?:equation|align|alignat|gather|multline|eqnarray)\*?|aligned|alignedat|gathered|split|array|cases|[pbBvV]?matrix)\}/;
  const terminator = open => pairs[open] || open.replace('\\begin', '\\end');
  const isDisplay = open => open !== '$' && open !== '\\(';
  function texBody(raw, open) {
    return pairs[open] ? raw.slice(open.length, -open.length).trim() : raw;
  }
  function opening(source, pos) {
    const two = source.slice(pos, pos + 2);
    if (Object.hasOwn(pairs, two)) return two;
    if (two === '\\b') return environment.exec(source.slice(pos, pos + 32))?.[0] || null;
    return source[pos] === '$' ? '$' : null;
  }
  function closing(source, from, open, until) {
    const end = terminator(open);
    const limit = Math.min(until, from + maxTex + end.length);
    let depth = 1;
    for (let i = from; i <= limit - end.length; i++) {
      // An isolated currency symbol or missing delimiter in one OCR cell
      // must never absorb the cell markup and the next cell's expression.
      if (source[i] === '<' && /^<\/?(?:table|caption|thead|tbody|tfoot|tr|th|td|pre|code)(?=[\s/>])/i.test(source.slice(i,i+16))) return -1;
      if (source.startsWith(end, i)) {
        // A price ("$3.50 per unit ... $P_i$") is not an opening delimiter.
        if (open === '$' && /[\d/]/.test(source[from]) &&
            /[a-z]{2,}\s+$/i.test(source.slice(from, i)) && /[a-z\\{]/i.test(source[i+1] || '')) return -1;
        if (--depth === 0) return i;
      } else if (source[i] === '\\' && source.startsWith(open, i)) {
        if (pairs[open]) return -1;
        depth++;
      }
      if (source[i] === '\\') i++;
    }
    return -1;
  }

  // Intercept math before Markdown interprets backslashes, <, *, or _.
  // The built-in backtick and fence rules still protect code examples.
  md.inline.ruler.before('escape', 'paper_math', (state, silent) => {
    const start = state.pos;
    const open = opening(state.src, start);
    if (!open) return false;
    const from = start + open.length;
    const last = closing(state.src, from, open, state.posMax);
    if (last <= from || !state.src.slice(from, last).trim()) return false;
    state.pos = last + terminator(open).length;
    if (!silent) state.push('paper_math', 'span', 0).content = state.src.slice(start, state.pos);
    return true;
  });

  md.block.ruler.before('fence', 'paper_display', (state, line, end, silent) => {
    if (state.sCount[line] - state.blkIndent >= 4) return false;
    const pos = state.bMarks[line] + state.tShift[line];
    const open = opening(state.src, pos);
    if (!open || !isDisplay(open)) return false;
    const last = closing(state.src, pos + open.length, open, state.eMarks[end - 1]);
    if (last <= pos + open.length) return false;
    const after = last + terminator(open).length;
    let next = line;
    while (next < end && state.eMarks[next] < after) next++;
    if (next >= end) return false;
    const raw = state.src.slice(pos, after);
    const suffix = state.src.slice(after, state.eMarks[next]).trim();
    // A right-hand equation number after the closing delimiter belongs on
    // the expression's line. Leave other trailing text in ordinary Markdown.
    const label = /^[（(]\s*(\d+(?:[.-]\d+)*[a-z]?)\s*[）)]$/i.exec(suffix);
    if (suffix && (!label || /\\tag\b/.test(raw))) return false;
    if (!silent) {
      const token = state.push('paper_math', 'span', 0);
      token.content = label ? '$$' + texBody(raw,open) + '\\tag{' + label[1] + '}$$' : raw;
      token.map = [line, next + 1];
      state.line = next + 1;
    }
    return true;
  }, {alt: ['paragraph', 'reference', 'blockquote', 'list']});

  md.renderer.rules.paper_math = (tokens, i) =>
    '<span data-eq="1">' + escape(tokens[i].content) + '</span>';
  // PaddleOCR uses raw HTML tables, including math in headers and data cells.
  // Keep raw <pre> code blocks and HTML comments out of inline Markdown/TeX parsing.
  md.renderer.rules.html_block = (tokens, i, options, env) => {
    const raw = tokens[i].content;
    if (/^\s*<pre(?=[>\s])/i.test(raw)) return raw;
    if (/^\s*<!--[\s\S]*?-->\s*$/.test(raw)) return '';
    return md.renderInline(raw, env);
  };

  const allowedHTML = {
    ALLOWED_TAGS: ('p div span br hr h1 h2 h3 h4 h5 h6 b i u em strong s del ins small mark ' +
      'sub sup ol ul li blockquote pre code kbd table caption thead tbody tfoot tr th td ' +
      'img figure figcaption dl dt dd').split(' '),
    ALLOWED_ATTR: ['data-eq', 'align', 'alt', 'src', 'rowspan', 'colspan', 'start', 'title'],
    ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false, RETURN_DOM_FRAGMENT: true
  };
  const imageURL = /^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$/i;
  function safeBody(markdown) {
    if (!window.DOMPurify?.isSupported) throw new Error('当前浏览器无法安全显示预览');
    // Parse into a template's inert document first. Even local file paths and localhost
    // URLs are stripped before any nodes are adopted into the viewer.
    const template = document.createElement('template');
    template.innerHTML = md.render(markdown);
    for (const el of template.content.querySelectorAll('[src]')) {
      if (el.localName !== 'img' || !imageURL.test(el.getAttribute('src'))) {
        el.removeAttribute('src');
      }
    }
    for (const el of template.content.querySelectorAll('[style]')) {
      const match = /(?:^|;)\s*text-align\s*:\s*(left|center|right)\s*(?:;|$)/i.exec(el.getAttribute('style'));
      if (match) el.setAttribute('align', match[1].toLowerCase());
      el.removeAttribute('style');
    }
    const fragment = DOMPurify.sanitize(template.content, allowedHTML);
    for (const el of fragment.querySelectorAll('[src], img')) {
      if (el.localName !== 'img') el.removeAttribute('src');
      else if (!imageURL.test(el.getAttribute('src') || '')) el.replaceWith(el.alt || '');
    }
    for (const el of fragment.querySelectorAll('[align]')) {
      const align = el.getAttribute('align').toLowerCase();
      if (/^(left|right|center)$/.test(align)) el.classList.add('paper-' + align);
      el.removeAttribute('align');
    }
    const capNumPat = '(?:[A-Za-z]?\\d+(?:[.-]\\d+)*[a-zA-Z]?|XX|XIX|XVIII|XVII|XVI|XV|XIV|XIII|XII|XI|IX|X|VIII|VII|VI|IV|V|III|II|I)';
    const proseRefRe = new RegExp('^(?:Table|Tab\\.?|Fig\\.?|Figure|Scheme|Chart|Algorithm)\\s*' + capNumPat + '\\s+(?:shows?|presents?|reports?|compares?|illustrates?|summari[sz]es?|gives?|lists?|plots?|displays?|depicts?|provides?|demonstrates?|confirms?|indicates?|describes?|contains?|reveals?|highlights?|outlines?|details?|evaluates?|quantifies?|is|are|was|were|has|have|can|may|will|also|further|then|respectively)\\b', 'i');
    const tableCapRe = new RegExp('^(?:Table|Tab\\.?|表)\\s*' + capNumPat + '(?:\\b|[.:：\\s])', 'i');
    const figCapRe = new RegExp('^(?:Fig\\.?|Figure|Scheme|Chart|Algorithm|图)\\s*' + capNumPat + '(?:\\b|[.:：\\s])', 'i');
    const tableNoteRe = /^(?:Note[s]?|Source|Abbreviations?|Legend|Annual\s+costs?|All\s+(?:values|costs|figures|results)|Values\s+are|Data\s+are|Costs?\s+(?:columns?\s+)?are|Replacement\s+costs?\s+are|Entries\s+are|Columns?\s+(?:show|report|give|are)|Rows?\s+(?:show|report|give|are)|Units?\s+(?:are|in)|Bold\s+(?:values|entries)|(?:表注|说明|注)[：:]|成本列|更换成本|[A-Z]{1,4}\s*=\s*\S)/i;

    function promoteTableHeader(table) {
      if (table.querySelector('thead')) return;
      const tbody = table.tBodies[0];
      if (!tbody || tbody.rows.length < 2) return;
      const firstRow = tbody.rows[0];
      let headerRows = 1;
      for (const cell of firstRow.cells) {
        headerRows = Math.max(headerRows, Math.min(tbody.rows.length - 1, cell.rowSpan || 1));
      }
      if (headerRows < 1 || headerRows >= tbody.rows.length) return;
      const thead = document.createElement('thead');
      for (let r = 0; r < headerRows; r++) {
        const row = tbody.rows[0];
        for (const cell of Array.from(row.cells)) {
          if (cell.localName === 'td') {
            const th = document.createElement('th');
            for (const attr of cell.attributes) th.setAttribute(attr.name, attr.value);
            th.append(...cell.childNodes);
            cell.replaceWith(th);
          }
        }
        thead.append(row);
      }
      table.insertBefore(thead, tbody);
    }

    function tableColumnCount(table) {
      let maxCols = 0;
      for (const row of table.querySelectorAll('tr')) {
        if (row.closest('table') !== table) continue;
        let cols = 0;
        for (const cell of row.children) {
          if (cell.localName === 'td' || cell.localName === 'th') {
            cols += Math.max(1, parseInt(cell.getAttribute('colspan') || '1', 10) || 1);
          }
        }
        if (cols > maxCols) maxCols = cols;
      }
      return maxCols;
    }

    for (const table of Array.from(fragment.querySelectorAll('table'))) {
      promoteTableHeader(table);
      const cols = tableColumnCount(table);
      const rows = Array.from(table.querySelectorAll('tr')).filter(r => r.closest('table') === table).length;
      const frame = document.createElement('div');
      frame.className = 'paper-table';
      if (cols >= 8) frame.classList.add('paper-wide-table');
      if (cols >= 12) frame.classList.add('paper-very-wide-table');
      const isSmall = rows <= 14;
      if (isSmall) frame.classList.add('paper-table-small');
      table.replaceWith(frame);
      frame.append(table);

      const prev = frame.previousElementSibling;
      let cap = null;
      if (prev && (prev.localName === 'div' || prev.localName === 'p')) {
        const t = prev.textContent.trim();
        if (t && t.length <= 420 && ((tableCapRe.test(t) && !proseRefRe.test(t)) || (prev.classList.contains('paper-center') && t.length <= 160 && !prev.querySelector('img')))) {
          prev.classList.add('paper-caption-above');
          cap = prev;
        }
      }
      const next = frame.nextElementSibling;
      let note = null;
      if (next && (next.localName === 'div' || next.localName === 'p')) {
        const t = next.textContent.trim();
        if (t && t.length <= 240 && tableNoteRe.test(t) && !next.querySelector('img')) {
          next.classList.add('paper-table-note');
          note = next;
        }
      }
      if (isSmall && (cap || note)) {
        const group = document.createElement('figure');
        group.className = 'paper-table-group';
        frame.replaceWith(group);
        if (cap) group.append(cap);
        group.append(frame);
        if (note) group.append(note);
      }
    }

    for (const img of Array.from(fragment.querySelectorAll('img'))) {
      const box = img.closest('div,p');
      if (!box || box.parentNode !== fragment) continue;
      box.classList.add('paper-img-box');
      const next = box.nextElementSibling;
      const prev = box.previousElementSibling;
      // IEEE biography portraits frequently appear between the degree line
      // and the career paragraph in OCR. Keep one person's entry together.
      if (prev?.matches('p,div') && next?.matches('p,div')
          && !prev.querySelector('img,table') && !next.querySelector('img,table')
          && /^[\p{L}.'’\- ]{3,85}(?:\([^)]{1,60}\)\s*)?received (?:the |a |his |her )?.{0,80}\bdegree/iu.test(prev.textContent.trim())
          && /^(?:He|She|His|Her|They|Their|From \d{4}|Since \d{4}|In \d{4})\b/.test(next.textContent.trim())) {
        const bio = document.createElement('div');
        bio.className = 'paper-bio';
        const body = document.createElement('div');
        const interests = next.nextElementSibling;
        prev.before(bio);
        body.append(prev, next);
        if (interests?.matches('p') && /^(?:His|Her|Their) (?:current )?research interests\b/.test(interests.textContent.trim())) {
          body.append(interests);
        }
        bio.append(box, body);
        continue;
      }
      let belowCap = null, aboveCap = null;
      if (next && (next.localName === 'div' || next.localName === 'p') && !next.querySelector('img')) {
        const t = next.textContent.trim();
        if (t && t.length <= 420 && ((figCapRe.test(t) && !proseRefRe.test(t)) || (next.classList.contains('paper-center') && t.length <= 160))) {
          next.classList.add('paper-caption-below');
          belowCap = next;
        }
      } else if (prev && (prev.localName === 'div' || prev.localName === 'p') && !prev.querySelector('img')) {
        const t = prev.textContent.trim();
        if (t && t.length <= 420 && figCapRe.test(t) && !proseRefRe.test(t)) {
          prev.classList.add('paper-caption-above');
          aboveCap = prev;
        }
      }
      if (belowCap || aboveCap) {
        const fig = document.createElement('figure');
        fig.className = 'paper-figure';
        box.replaceWith(fig);
        if (aboveCap) fig.append(aboveCap);
        fig.append(box);
        if (belowCap) fig.append(belowCap);
      }
    }
    return fragment;
  }

  // Keep only geometric SVG emitted by MathJax. No shared IDs or external glyph URLs.
  const allowedSVG = {
    ALLOWED_TAGS: ['svg', 'g', 'path', 'rect', 'line', 'circle', 'polygon', 'polyline', 'text'],
    ALLOWED_ATTR: ('xmlns viewBox preserveAspectRatio width height transform d x y x1 y1 x2 y2 ' +
      'cx cy r points stroke stroke-width stroke-dasharray stroke-linecap fill font-size ' +
      'font-weight font-family font-style text-anchor').split(' '),
    ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false, IN_PLACE: true
  };
  function displayTex(tex) {
    // PDF text extraction stores the printed number as portable TeX, also
    // consumed by Word. In the workbench align that label at the right edge.
    if (!/\\tag\b/.test(tex)) {
      tex = tex.replace(/\\qquad\s*[（(]((?:[A-Za-z]\.?)?\d+(?:[.-]\d+)*[a-zA-Z]?)[)）]\s*$/, '\\tag{$1}');
    }
    // OCR often puts a separate \tag on each line of a single array. TeX
    // allows just one tag for that container. Use a per-line environment
    // only for simple tagged rows; keep their actual expressions untouched.
    if ((tex.match(/\\tag\b/g) || []).length < 2) return tex;
    const rows = /^\\begin\{array\}\s*\{[lcr ]+\}([\s\S]*)\\end\{array\}$/.exec(tex) ||
                 /^\\begin\{aligned\}([\s\S]*)\\end\{aligned\}$/.exec(tex);
    if (!rows || /\\begin\b/.test(rows[1]) || !rows[1].includes('\\\\')) return tex;
    const env = rows[1].includes('&') ? 'align*' : 'gather*';
    return '\\begin{' + env + '}' + rows[1] + '\\end{' + env + '}';
  }
  function equation(node) {
    node.removeAttribute('data-eq');
    const raw = node.textContent;
    const open = opening(raw, 0);
    if (!open || !raw.endsWith(terminator(open)) || node.closest('pre,code,kbd')) return;
    const display = isDisplay(open);
    let tex = texBody(raw,open)
      .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
    // PaddleOCR tables sometimes leave a literal "&" (e.g. O&M) unescaped in math.
    // Outside alignment/matrix environments, bare "&" is always a TeX error.
    if (!/\\(?:begin|matrix|pmatrix|bmatrix|vmatrix|cases|eqalign|bordermatrix)\b/.test(tex)) {
      tex = tex.replace(/(?<!\\)((?:\\\\)*)&/g, '$1\\&');
    }
    node.className = display ? 'paper-block' : 'paper-inline';
    try {
      if (!tex || tex.length > maxTex) throw new Error('公式长度异常');
      const svg = MathJax.tex2svg(display ? displayTex(tex) : tex,
        {display, em: 16, ex: 8, containerWidth: 720}).querySelector('svg');
      if (!svg || svg.querySelector('[data-mjx-error],[data-mml-node="merror"]')) {
        throw new Error('无法解析此公式');
      }
      const baseline = svg.style.verticalAlign;
      const requiredWidth = svg.style.minWidth;
      DOMPurify.sanitize(svg, allowedSVG);
      for (const el of svg.querySelectorAll('[fill],[stroke]')) {
        for (const name of ['fill', 'stroke']) {
          if (el.hasAttribute(name) && !/^(none|currentColor)$/i.test(el.getAttribute(name))) {
            el.setAttribute(name, 'currentColor');
          }
        }
      }
      if (!display && /^-?[\d.]+ex$/.test(baseline)) svg.style.verticalAlign = baseline;
      // Labelled SVGs use a 100%-wide viewport with nested glyphs scaled by
      // height. Recover only MathJax's numeric width hint after sanitization.
      if (display && svg.getAttribute('width') === '100%' && /^\d+(?:\.\d+)?ex$/.test(requiredWidth)) {
        const width = parseFloat(requiredWidth);
        if (width > 0 && Number.isFinite(width)) {
          node.classList.add('paper-numbered');
          svg.style.setProperty('--paper-width-ex', String(width));
        }
      }
      svg.setAttribute('role', 'img');
      svg.setAttribute('aria-label', tex);
      node.replaceChildren(svg);
    } catch {
      node.textContent = raw;
      node.classList.add('paper-fallback');
      node.title = '公式无法渲染，已保留源码';
    }
  }

  async function render(element, markdown) {
    const revision = Symbol();
    jobs.set(element, revision);
    await window.MathJax.startup.promise;
    if (jobs.get(element) !== revision) return;
    const fragment = safeBody(String(markdown ?? ''));
    const formulas = fragment.querySelectorAll('span[data-eq]');
    let i = 0;
    for (const formula of formulas) {
      if (i++ && i % 32 === 0) {
        // Give scrolling, cancellation and newer editor changes a turn.
        await new Promise(resolve => setTimeout(resolve, 0));
        if (jobs.get(element) !== revision) return;
      }
      equation(formula);
    }
    element.classList.add('paper');
    element.replaceChildren(fragment);
  }

  async function exportHTML(markdown, title) {
    const article = document.createElement('article');
    const [stylesheet] = await Promise.all([fetch(cssURL), render(article, markdown)]);
    if (!stylesheet.ok) throw new Error('无法读取本地导出样式');
    const css = await stylesheet.text();
    return '<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; ' +
      'style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">' +
      '<title>' + escape(String(title || '识别结果')) + '</title><style>\n' + css +
      '\nbody{margin:0 auto;max-width:860px;padding:clamp(16px,5vw,64px);background:#fff}' +
      '@media print{body{max-width:none;padding:0}@page{margin:20mm}}' +
      '</style></head><body>' + article.outerHTML + '</body></html>';
  }
  window.Paper = Object.freeze({render, exportHTML});
})();

import {parseMarkdown} from '../vendor/markdown/parser.mjs';

const tags = {paragraph: 'p', strong: 'strong', emphasis: 'em', listItem: 'li', blockquote: 'blockquote'};

function safeLink(url) {
  try {
    const link = new URL(url);
    return ['https:', 'http:', 'mailto:'].includes(link.protocol) ? link.href : null;
  } catch { return null; }
}

function textOffsets(raw, value, start, end) {
  const source = raw.slice(start, end);
  const inside = source.indexOf(value);
  if (inside >= 0) return offset => start + inside + offset;

  // Entities, escapes and multiline indentation can change text length. Keep
  // exact offsets at both ends; quote the smallest containing raw span otherwise.
  let prefix = 0, suffix = 0;
  while (prefix < Math.min(value.length, source.length) && value[prefix] === source[prefix]) prefix++;
  while (suffix < Math.min(value.length, source.length) - prefix &&
      value[value.length - 1 - suffix] === source[source.length - 1 - suffix]) suffix++;
  return (offset, isEnd) => {
    if (isEnd && offset === 0 || offset < prefix || offset === prefix && isEnd) return start + offset;
    if (!isEnd && offset === value.length || offset > value.length - suffix ||
        offset === value.length - suffix && !isEnd) return end - (value.length - offset);
    return isEnd ? end - suffix : start + prefix;
  };
}

// The parser provides positions in the original Markdown. Only our own tags
// and text nodes enter the DOM; quoted course content cannot supply HTML.
export function renderMarkdown(element, raw) {
  const document = element.ownerDocument, fragment = document.createDocumentFragment();
  let root;
  try { root = parseMarkdown(raw); }
  catch {
    element.classList.remove('markdown-body');
    element.textContent = raw;
    return null;
  }

  const leaves = [], definitions = new Map();
  function collect(node) {
    if (node.type === 'definition' && !definitions.has(node.identifier)) definitions.set(node.identifier, node);
    node.children?.forEach(collect);
  }
  collect(root);

  function appendText(parent, node, value) {
    if (!value) return;
    let {start: {offset: start}, end: {offset: end}} = node.position;
    if (node.type === 'inlineCode') {
      const fenceLength = raw.slice(start, end).match(/^\x60+/)?.[0].length || 0;
      start += fenceLength;
      end -= fenceLength;
    } else if (node.type === 'code' && /^(?:\x60{3,}|~{3,})/.test(raw.slice(start, end))) {
      const openingEnd = /[\r\n]/.exec(raw.slice(start, end))?.index;
      if (openingEnd != null) start += openingEnd + (raw.slice(start + openingEnd, start + openingEnd + 2) === '\r\n' ? 2 : 1);
    }
    const text = document.createTextNode(value);
    parent.append(text);
    leaves.push({text, offset: textOffsets(raw, value, start, end)});
  }
  function append(parent, node) {
    if (node.type === 'definition') return;
    if (node.type === 'text' || node.type === 'html') return appendText(parent, node, node.value);
    if (node.type === 'image' || node.type === 'imageReference') return appendText(parent, node, node.alt);
    if (node.type === 'break' || node.type === 'thematicBreak') {
      parent.append(document.createElement(node.type === 'break' ? 'br' : 'hr'));
      return;
    }
    if (node.type === 'code' || node.type === 'inlineCode') {
      const code = document.createElement('code');
      if (node.type === 'code') {
        const pre = document.createElement('pre');
        pre.append(code); parent.append(pre);
      } else parent.append(code);
      return appendText(code, node, node.value);
    }
    if (node.type === 'table') {
      const scroll = document.createElement('div'), table = document.createElement('table');
      scroll.className = 'markdown-table';
      scroll.append(table); parent.append(scroll);
      const head = table.createTHead(), body = table.createTBody();
      node.children.forEach((row, index) => {
        const element = (index ? body : head).insertRow();
        row.children.forEach((cell, column) => {
          const td = document.createElement(index ? 'td' : 'th');
          if (!index) td.scope = 'col';
          const alignment = node.align?.[column];
          if (['left', 'center', 'right'].includes(alignment)) td.style.textAlign = alignment;
          cell.children.forEach(child => append(td, child));
          element.append(td);
        });
      });
      return;
    }
    let tag = tags[node.type];
    if (node.type === 'heading') tag = 'h' + node.depth;
    if (node.type === 'list') tag = node.ordered ? 'ol' : 'ul';
    const href = node.type === 'link' || node.type === 'linkReference'
      ? safeLink(node.url ?? definitions.get(node.identifier)?.url) : null;
    if (href) tag = 'a';
    const target = tag ? document.createElement(tag) : parent;
    if (href) {
      target.href = href; target.target = '_blank'; target.rel = 'noopener noreferrer';
    }
    if (tag === 'ol' && node.start !== 1) target.start = node.start;
    if (target !== parent) parent.append(target);
    node.children?.forEach(child => append(target, child));
  }
  root.children.forEach(child => append(fragment, child));
  element.classList.add('markdown-body');
  element.replaceChildren(fragment);

  return range => {
    let start, end;
    for (const {text, offset} of leaves) {
      if (!range.intersectsNode(text)) continue;
      const left = range.startContainer === text ? range.startOffset : 0;
      const right = range.endContainer === text ? range.endOffset : text.length;
      if (left >= right) continue;
      start ??= offset(left, false);
      end = offset(right, true);
    }
    if (start == null || end <= start) return null;
    // The server still verifies the exact raw slice and its Unicode offsets.
    return {start: [...raw.slice(0, start)].length, text: raw.slice(start, end)};
  };
}

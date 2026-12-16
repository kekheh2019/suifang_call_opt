/** 很轻的 Markdown 渲染，够用在使用说明里：标题、列表、图片、粗体、代码。 */

function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** Markdown 里常写 ./images/xxx.png；页面在网站根路径打开时，要接到 base 目录下。 */
function resolveAssetUrl(src, base) {
  const raw = String(src || "").trim().replace(/"/g, "");
  if (!raw || /^(https?:|data:|\/)/i.test(raw)) return raw;
  const cleaned = raw.replace(/^\.\//, "");
  const prefix = String(base || "").replace(/\/$/, "");
  return prefix ? `${prefix}/${cleaned}` : cleaned;
}

function inline(text, base = "") {
  let out = escapeHtml(text);
  out = out.replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (_m, alt, src) => {
    const safeSrc = resolveAssetUrl(src, base);
    return `<img src="${safeSrc}" alt="${escapeHtml(alt)}" loading="lazy" />`;
  });
  out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_m, label, href) => {
    const safeHref = resolveAssetUrl(href, base);
    return `<a href="${safeHref}" target="_blank" rel="noopener">${label}</a>`;
  });
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  return out;
}

export function renderMarkdown(source, options = {}) {
  const base = options.base || "";
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  const html = [];
  let i = 0;
  let inList = false;
  let listTag = "ul";

  function closeList() {
    if (inList) {
      html.push(`</${listTag}>`);
      inList = false;
    }
  }

  while (i < lines.length) {
    const line = lines[i];
    if (/^```/.test(line)) {
      closeList();
      const buf = [];
      i += 1;
      while (i < lines.length && !/^```/.test(lines[i])) {
        buf.push(escapeHtml(lines[i]));
        i += 1;
      }
      html.push(`<pre><code>${buf.join("\n")}</code></pre>`);
      i += 1;
      continue;
    }
    if (/^#{1,3}\s+/.test(line)) {
      closeList();
      const level = line.match(/^#+/)[0].length;
      html.push(`<h${level}>${inline(line.replace(/^#{1,3}\s+/, ""), base)}</h${level}>`);
      i += 1;
      continue;
    }
    if (/^---+$/.test(line.trim())) {
      closeList();
      html.push("<hr />");
      i += 1;
      continue;
    }
    if (/^>\s?/.test(line)) {
      closeList();
      html.push(`<blockquote>${inline(line.replace(/^>\s?/, ""), base)}</blockquote>`);
      i += 1;
      continue;
    }
    const ol = line.match(/^\d+\.\s+(.*)$/);
    const ul = line.match(/^[-*]\s+(.*)$/);
    if (ol || ul) {
      const nextTag = ol ? "ol" : "ul";
      const text = ol ? ol[1] : ul[1];
      if (!inList || listTag !== nextTag) {
        closeList();
        listTag = nextTag;
        html.push(`<${listTag}>`);
        inList = true;
      }
      html.push(`<li>${inline(text, base)}</li>`);
      i += 1;
      continue;
    }
    if (!line.trim()) {
      closeList();
      i += 1;
      continue;
    }
    closeList();
    html.push(`<p>${inline(line, base)}</p>`);
    i += 1;
  }
  closeList();
  return html.join("\n");
}

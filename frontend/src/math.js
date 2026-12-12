// LaTeX math in Markdown: finds the formulas and draws them with KaTeX.
//
// Formulas are cut out before Markdown is parsed, because Markdown reads `\(`, `\\`, `_`
// and `*` inside them as its own syntax. Each one leaves a placeholder that Markdown
// ignores, which becomes a `formula` element in the finished tree. remark-math is not
// used: it takes "$5 and $10" for a formula, does not know `\(…\)` or `\[…\]`, and lets an
// unclosed `$$` swallow the rest of the reply.
import katex from 'katex';

const PLACEHOLDER = /(\d+)/; // private-use characters

// Code comes first, so nothing inside it counts as math.
const CODE = [
  // A fenced block, also in a list or quote. Unclosed, it runs to the end, as in Markdown.
  /^(?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*(?<fence>`{3,}(?=[^`\n]*$)|~{3,})[^\n]*(?:\n[\s\S]*?^[ \t>]*\k<fence>[`~]*[ \t]*$|[\s\S]*)/,
  // A code span, or a run of backticks that never closes.
  /(?<ticks>`+)(?:(?:[^`\n]|\n(?![ \t>]*\n)|(?!(?<!`)\k<ticks>(?!`))`)+(?<!`)\k<ticks>(?!`))?/,
];

// No formula contains a backtick or a blank line, so an unclosed one stays ordinary text.
const MATH = [
  /\$\$(?!\$)(?:\\[\s\S]|\$(?!\$)|[^\\`$\n]|\n(?![ \t>]*\n))+\$\$(?!\$)/,
  /\\\[(?:\\(?![[\]])[\s\S]|[^\\`\n]|\n(?![ \t>]*\n))+\\\]/,
  /\\\((?:\\(?![()])[\s\S]|[^\\`\n]|\n(?![ \t>]*\n))+\\\)/,
  // $…$ stays on one line, with no space just inside and no letter or digit just outside.
  // That leaves $100-$200, US$5 and $HOME/$USER alone. "$n$th" is still a formula.
  /(?<![A-Za-z0-9$])\$(?![\s$])(?:\\[^\n]|[^\\`$\n])+(?<!\s)\$(?:(?![A-Za-z0-9({$])|(?=(?:st|nd|rd|th|s)\b))/,
];

const any = list => list.map(pattern => pattern.source).join('|');
// The last two skip other escapes, such as \$, and dollar signs that open nothing.
const SCAN = new RegExp(`${any(CODE)}|(?<math>${any(MATH)})|\\\\[\\s\\S]|\\$+`, 'gm');

// Whether text between math delimiters is a formula rather than prose that happens to sit
// between two dollar signs ("$5 and 10$") or escaped brackets ("\[optional\]").
function isMath(open, tex) {
  if (!tex.trim()) return false;
  if (/\\[A-Za-z]|[\^=<>+]/.test(tex)) return true;
  if (/^\s*[,.;:)]/.test(tex)) return false;
  if (open === '\\[') return /\n|\s[-*/|]\s/.test(tex);
  if (open === '$$' && /(?!mod\b|div\b)\b[A-Za-z]{3,}/.test(tex)) return false; // price ratings
  return !/(?:[A-Za-z]{2,}|\d)\s+(?!mod\b|div\b)[A-Za-z]{2,}/.test(tex);
}

export function extractMath(markdown) {
  const formulas = [];
  const text = markdown.replace(SCAN, (match, ...rest) => {
    const groups = rest.at(-1), offset = rest.at(-3);
    if (!groups.math) return match;
    const open = /^(?:\$\$?|\\.)/.exec(match)[0];
    // In a quote, the lines after the first still carry their ">".
    const quoted = /^[ \t]*>/.test(markdown.slice(markdown.lastIndexOf('\n', offset - 1) + 1, offset));
    const source = quoted ? match.replace(/\n[ \t]*>[ \t]?/g, '\n') : match;
    const tex = source.slice(open.length, -open.length);
    if (!isMath(open, tex)) return match;
    formulas.push({tex: tex.trim(), display: open === '$$' || open === '\\[', source});
    return `${formulas.length - 1}`;
  });
  return {text, formulas};
}

// Placeholders in text become formula elements. Anywhere else (indented code, a link
// address) the original text goes back.
function restore(node, formulas) {
  for (const key of ['value', 'url', 'title', 'alt', 'label', 'identifier', 'lang', 'meta']) {
    if (typeof node[key] !== 'string') continue;
    node[key] = node[key].replace(new RegExp(PLACEHOLDER, 'g'), (match, i) => {
      const source = formulas[i]?.source ?? match;
      // Markdown has already removed an indented block's indent from the first line.
      return node.type === 'code' ? source.replace(/\n(?: {1,4}|\t)/g, '\n') : source;
    });
  }
  node.children = node.children?.flatMap(child => {
    if (child.type !== 'text') { restore(child, formulas); return [child]; }
    // Splitting on a pattern with one group alternates text and formula numbers.
    return child.value.split(PLACEHOLDER).map((part, i) => i % 2 && formulas[part]
      ? {type: 'formula', data: {hName: 'formula', hProperties: formulas[part]}}
      : {type: 'text', value: part}).filter(n => n.value !== '');
  });
}

// A remark plugin. Give react-markdown a `formula` component to draw the result.
export function remarkFormulas() {
  const parse = this.parser;
  this.parser = (document, file) => {
    const {text, formulas} = extractMath(document);
    const tree = parse(text, file);
    if (formulas.length) restore(tree, formulas);
    return tree;
  };
}

// Draws into a DOM element, because KaTeX then sets its styles from script, which the
// page's CSP allows; the style attributes in its HTML output would be blocked. LaTeX that
// KaTeX does not know is shown as written.
export function drawFormula(element, {tex, display, source}, render = katex.render) {
  try {
    // maxSize keeps a \rule or \kern in a reply from covering the page.
    render(tex, element, {displayMode: display, throwOnError: true, strict: false, maxSize: 50});
    element.className = '';
  } catch {
    element.textContent = source;
    element.className = 'formula-source';
  }
}

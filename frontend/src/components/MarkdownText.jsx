import React, {useLayoutEffect, useRef} from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import 'katex/dist/katex.min.css';
import 'katex/contrib/copy-tex'; // selecting and copying a formula copies its LaTeX
import {drawFormula, remarkFormulas} from '../math';
import '../styles/MarkdownText.css';

function Formula({tex, display, source}) {
  const ref = useRef(null);
  useLayoutEffect(() => drawFormula(ref.current, {tex, display, source}), [tex, display, source]);
  return <span ref={ref}/>;
}

const plugins = [remarkGfm, remarkFormulas];

// Markdown with tables and LaTeX math, for chat replies and knowledge base articles.
function MarkdownText({children, components}) {
  return <Markdown remarkPlugins={plugins} skipHtml components={{...components, formula: Formula}}>{children}</Markdown>;
}

export default MarkdownText;

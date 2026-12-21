import React, { useEffect, useId, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import DOMPurify from 'dompurify';
import hljs from 'highlight.js';
import katex from 'katex';
import { Code2, Maximize2, Minus, Plus, RotateCcw, Sparkles, X } from 'lucide-react';
import { marked } from 'marked';
import mermaid from 'mermaid';
import { SandboxedWidget } from './SandboxedWidget';

interface Props {
  content: string;
  theme: 'dark' | 'light';
  onPinInlineWidget?: (title: string, html: string) => Promise<void> | void;
  /** NotebookLM-style citation labels available for this unit, e.g. { S1: 'docs.kernel.org · Coresight' } */
  citations?: Record<string, string>;
  onCite?: (label: string) => void;
}

const escapeAttr = (v: string) =>
  v.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/** Turn `[S1]` / `[S1][S3]` / `[S1, S2]` into clickable citation chips and mute 「（模型補充）」 (outside code). */
function decorateCitations(html: string, citations?: Record<string, string>): string {
  const parts = html.split(/(<pre[\s\S]*?<\/pre>|<code[\s\S]*?<\/code>)/g);
  return parts
    .map((part, i) => {
      if (i % 2 === 1) return part;
      let out = part;
      if (citations) {
        out = out.replace(/\[((?:S\d{1,3})(?:\s*[,，、]\s*S\d{1,3})*)\]/g, (_m, inner: string) =>
          inner
            .split(/\s*[,，、]\s*/)
            .map((label) => {
              const known = citations[label];
              const title = known ? escapeAttr(known) : '本單元沒有這個來源編號';
              return `<button type="button" class="src-cite${known ? '' : ' src-cite-missing'}" data-cite="${label}" title="${title}">${label}</button>`;
            })
            .join('')
        );
      }
      out = out.replace(/[（(]模型補充[^）)]{0,24}[）)]/g, (m) => `<span class="model-supplement" title="來源未涵蓋，由模型自身知識補充">${m}</span>`);
      return out;
    })
    .join('');
}

type Segment =
  | { type: 'markdown'; text: string }
  | { type: 'mermaid'; code: string }
  | { type: 'widget'; title: string; html: string };

const MERMAID_FONT_STACK =
  '"Inter", "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", ui-sans-serif, -apple-system, BlinkMacSystemFont, sans-serif';

interface NodePalette {
  fill: string;
  stroke: string;
  text: string;
}

interface ClusterPalette {
  fill: string;
  stroke: string;
  label: string;
}

const DARK_NODE_PALETTES: Record<string, NodePalette> = {
  blue: { fill: '#172a45', stroke: '#4da3ff', text: '#f0f7ff' },
  cyan: { fill: '#142d38', stroke: '#38bdf8', text: '#ecfeff' },
  violet: { fill: '#261e3a', stroke: '#a87ffb', text: '#f5f0ff' },
  emerald: { fill: '#142e29', stroke: '#34d399', text: '#ecfdf5' },
  amber: { fill: '#302315', stroke: '#f59e0b', text: '#fffbeb' },
  coral: { fill: '#331b1e', stroke: '#fb7185', text: '#fff1f2' },
};

const LIGHT_NODE_PALETTES: Record<string, NodePalette> = {
  blue: { fill: '#eff6ff', stroke: '#2563eb', text: '#0f172a' },
  cyan: { fill: '#ecfeff', stroke: '#0284c7', text: '#0f172a' },
  violet: { fill: '#f5f3ff', stroke: '#7c3aed', text: '#1e1b4b' },
  emerald: { fill: '#ecfdf5', stroke: '#059669', text: '#064e3b' },
  amber: { fill: '#fffbeb', stroke: '#d97706', text: '#451a03' },
  coral: { fill: '#fff1f2', stroke: '#e11d48', text: '#4c0519' },
};

const DARK_CLUSTERS: ClusterPalette[] = [
  { fill: 'rgba(35, 131, 226, 0.09)', stroke: 'rgba(77, 163, 255, 0.48)', label: '#93ccf8' },
  { fill: 'rgba(52, 211, 153, 0.08)', stroke: 'rgba(52, 211, 153, 0.45)', label: '#7ee2c8' },
  { fill: 'rgba(168, 127, 251, 0.09)', stroke: 'rgba(168, 127, 251, 0.48)', label: '#d3bbfc' },
  { fill: 'rgba(245, 158, 11, 0.08)', stroke: 'rgba(245, 158, 11, 0.48)', label: '#fcd38d' },
];

const LIGHT_CLUSTERS: ClusterPalette[] = [
  { fill: 'rgba(37, 99, 235, 0.055)', stroke: 'rgba(37, 99, 235, 0.36)', label: '#1d4ed8' },
  { fill: 'rgba(5, 150, 105, 0.055)', stroke: 'rgba(5, 150, 105, 0.36)', label: '#047857' },
  { fill: 'rgba(124, 58, 237, 0.055)', stroke: 'rgba(124, 58, 237, 0.36)', label: '#6d28d9' },
  { fill: 'rgba(217, 119, 6, 0.06)', stroke: 'rgba(217, 119, 6, 0.38)', label: '#b45309' },
];

const FALLBACK_CYCLE = ['blue', 'cyan', 'violet', 'emerald'] as const;

function pickSemanticPaletteKey(label: string, index: number): string {
  const s = label.toLowerCase();
  if (
    /reset|fault|error|drop|stall|overflow|deadlock|lock|fail|exception|拒絕|阻塞|失敗|錯誤|中斷|鎖/.test(
      s
    )
  ) {
    return 'coral';
  }
  if (
    /probe|jtag|swd|external|user|client|host|debugger|input|外部|探針|使用者|輸入|請求端/.test(s)
  ) {
    return 'amber';
  }
  if (
    /dram|sram|mem|fifo|buffer|cache|etf|etr|etb|trbe|sink|storage|disk|queue|leaf|output|記憶體|緩衝|葉節點|輸出/.test(
      s
    )
  ) {
    return 'emerald';
  }
  if (
    /bus|axi|apb|atb|ahb|mux|bridge|funnel|replicator|router|switch|arbiter|interconnect|\bdp\b|apb-ap|axi-ap|\bap\b|匯流排|仲裁|橋接|路由|通道/.test(
      s
    )
  ) {
    return 'cyan';
  }
  if (
    /csr|etm|ete|stm|itm|cti|rom|reg|register|pmu|tmc|state|config|ctrl|stat|暫存器|元件|狀態/.test(
      s
    )
  ) {
    return 'violet';
  }
  if (/cpu|core|\bpe\b|processor|thread|process|kernel|root|master|engine|核心|根節點|處理器/.test(s)) {
    return 'blue';
  }
  return FALLBACK_CYCLE[index % FALLBACK_CYCLE.length];
}

function enhanceMermaidSvg(
  rawSvg: string,
  theme: 'dark' | 'light'
): { svg: string; naturalWidth: number | null } {
  try {
    const parser = new DOMParser();
    const doc = parser.parseFromString(rawSvg, 'text/html');
    const svgEl = doc.body.querySelector('svg');
    if (!svgEl) return { svg: rawSvg, naturalWidth: null };

    let naturalWidth: number | null = null;
    const vb = svgEl.getAttribute('viewBox');
    if (vb) {
      const parts = vb
        .trim()
        .split(/[\s,]+/)
        .map(Number);
      if (parts.length === 4 && Number.isFinite(parts[2]) && parts[2] > 0) {
        naturalWidth = parts[2];
      }
    }

    // Prevent Mermaid's inline max-width squeeze; let outer host manage readable scaling
    svgEl.style.removeProperty('max-width');
    svgEl.style.width = '100%';
    svgEl.style.height = 'auto';
    svgEl.style.display = 'block';

    const nodePalettes = theme === 'dark' ? DARK_NODE_PALETTES : LIGHT_NODE_PALETTES;
    const clusterPalettes = theme === 'dark' ? DARK_CLUSTERS : LIGHT_CLUSTERS;
    const lineColor = theme === 'dark' ? '#63b3ed' : '#2563eb';
    const edgePillBg = theme === 'dark' ? '#132132' : '#eff6ff';
    const edgePillBorder =
      theme === 'dark' ? 'rgba(99, 179, 237, 0.45)' : 'rgba(37, 99, 235, 0.32)';
    const edgePillText = theme === 'dark' ? '#cbeafe' : '#1d4ed8';

    // 1. Style Subgraphs / Clusters with layered semantic tints
    const clusters = Array.from(svgEl.querySelectorAll('g.cluster'));
    clusters.forEach((cluster, idx) => {
      const pal = clusterPalettes[idx % clusterPalettes.length];
      const rect = cluster.querySelector(':scope > rect, :scope > path');
      if (rect instanceof SVGElement) {
        rect.style.setProperty('fill', pal.fill, 'important');
        rect.style.setProperty('stroke', pal.stroke, 'important');
        rect.style.setProperty('stroke-width', '1.6px', 'important');
        if (rect.tagName.toLowerCase() === 'rect') {
          rect.setAttribute('rx', '10');
          rect.setAttribute('ry', '10');
        }
      }
      cluster
        .querySelectorAll('.cluster-label, .cluster-label span, .cluster-label p, .cluster-label text, .cluster-label tspan')
        .forEach((lbl) => {
          if (lbl instanceof HTMLElement || lbl instanceof SVGElement) {
            lbl.style.setProperty('color', pal.label, 'important');
            lbl.style.setProperty('fill', pal.label, 'important');
            lbl.style.setProperty('font-weight', '600', 'important');
            lbl.style.setProperty('font-size', '13.5px', 'important');
          }
        });
    });

    // 2. Style Nodes with semantic role colors & crisp rounded corners
    const defaultFills = new Set([
      '',
      '#1e293b',
      '#2a2a2a',
      '#202020',
      '#eff6ff',
      '#ececff',
      'rgb(42, 42, 42)',
    ]);
    const nodes = Array.from(svgEl.querySelectorAll('g.node'));
    nodes.forEach((node, idx) => {
      const labelText = (node.textContent || '').trim();
      const key = pickSemanticPaletteKey(labelText, idx);
      const pal = nodePalettes[key] || nodePalettes.blue;

      const shapes = Array.from(
        node.querySelectorAll('rect, polygon, circle, ellipse, path')
      ).filter((el) => !el.closest('.label'));

      let hasCustomAuthorFill = false;
      for (const sh of shapes) {
        const inlineFill = (sh as SVGElement).style?.fill?.trim().toLowerCase() || '';
        if (inlineFill && !defaultFills.has(inlineFill)) {
          hasCustomAuthorFill = true;
          break;
        }
      }

      if (!hasCustomAuthorFill) {
        shapes.forEach((sh) => {
          if (sh instanceof SVGElement) {
            sh.style.setProperty('fill', pal.fill, 'important');
            sh.style.setProperty('stroke', pal.stroke, 'important');
            sh.style.setProperty('stroke-width', '1.75px', 'important');
            if (sh.tagName.toLowerCase() === 'rect') {
              const curRx = Number(sh.getAttribute('rx') || '0');
              if (!curRx || curRx < 6) {
                sh.setAttribute('rx', '8');
                sh.setAttribute('ry', '8');
              }
            }
          }
        });

        node
          .querySelectorAll('.nodeLabel, .label span, .label p, .label div, text, tspan')
          .forEach((txt) => {
            if (txt instanceof HTMLElement || txt instanceof SVGElement) {
              txt.style.setProperty('color', pal.text, 'important');
              txt.style.setProperty('fill', pal.text, 'important');
              txt.style.setProperty('font-weight', '500', 'important');
            }
          });
      }
    });

    // 3. Style Connector Paths & Arrowheads for clear flow direction
    svgEl
      .querySelectorAll(
        '.edgePaths path, path.flowchart-link, path.transition, .messageLine0, .messageLine1'
      )
      .forEach((p) => {
        if (p instanceof SVGElement) {
          p.style.setProperty('stroke', lineColor, 'important');
          p.style.setProperty('stroke-width', '1.85px', 'important');
        }
      });

    svgEl.querySelectorAll('marker path, marker polygon, marker circle').forEach((m) => {
      if (m instanceof SVGElement) {
        m.style.setProperty('fill', lineColor, 'important');
        m.style.setProperty('stroke', lineColor, 'important');
      }
    });

    // 4. Style Edge Labels as high-contrast floating pills
    svgEl.querySelectorAll('g.edgeLabel').forEach((el) => {
      const text = (el.textContent || '').trim();
      if (!text) return;
      el.querySelectorAll('rect').forEach((r) => {
        if (r instanceof SVGElement) {
          r.style.setProperty('fill', edgePillBg, 'important');
          r.style.setProperty('stroke', edgePillBorder, 'important');
          r.style.setProperty('stroke-width', '1px', 'important');
          r.setAttribute('rx', '5');
          r.setAttribute('ry', '5');
        }
      });
      el.querySelectorAll('.labelBkg, span.edgeLabel').forEach((pill) => {
        if (pill instanceof HTMLElement) {
          pill.style.setProperty('background-color', edgePillBg, 'important');
          pill.style.setProperty('color', edgePillText, 'important');
          pill.style.setProperty('border', `1px solid ${edgePillBorder}`, 'important');
          pill.style.setProperty('border-radius', '6px', 'important');
          pill.style.setProperty('padding', '2px 8px', 'important');
          pill.style.setProperty('font-size', '12.5px', 'important');
          pill.style.setProperty('font-weight', '500', 'important');
          pill.style.setProperty('display', 'inline-block', 'important');
        }
      });
      el.querySelectorAll('p, text, tspan').forEach((t) => {
        if (t instanceof HTMLElement || t instanceof SVGElement) {
          t.style.setProperty('color', edgePillText, 'important');
          t.style.setProperty('fill', edgePillText, 'important');
          t.style.setProperty('font-weight', '500', 'important');
        }
      });
    });

    // 5. Sequence Diagram Actors & Notes crisp contrast
    svgEl.querySelectorAll('rect.actor').forEach((r) => {
      if (r instanceof SVGElement) {
        const pal = nodePalettes.blue;
        r.style.setProperty('fill', pal.fill, 'important');
        r.style.setProperty('stroke', pal.stroke, 'important');
        r.style.setProperty('stroke-width', '1.75px', 'important');
        r.setAttribute('rx', '8');
        r.setAttribute('ry', '8');
      }
    });
    svgEl.querySelectorAll('text.actor > tspan, text.actor').forEach((t) => {
      if (t instanceof SVGElement) {
        t.style.setProperty('fill', nodePalettes.blue.text, 'important');
        t.style.setProperty('font-weight', '600', 'important');
      }
    });

    return { svg: svgEl.outerHTML, naturalWidth };
  } catch {
    return { svg: rawSvg, naturalWidth: null };
  }
}

function splitSpecialBlocks(raw: string): Segment[] {
  const segments: Segment[] = [];
  const regex = /```(interactive-widget|mermaid)\s*\n([\s\S]*?)```/gi;
  let lastIndex = 0;
  let m: RegExpExecArray | null;

  while ((m = regex.exec(raw)) !== null) {
    if (m.index > lastIndex) {
      segments.push({ type: 'markdown', text: raw.slice(lastIndex, m.index) });
    }
    const lang = m[1].toLowerCase();
    const body = m[2].trim();
    if (lang === 'mermaid') {
      segments.push({ type: 'mermaid', code: body });
    } else {
      const tm = body.match(/<title>([\s\S]*?)<\/title>/i);
      const title = tm ? tm[1].trim().slice(0, 120) : 'AI 現場互動圖解';
      segments.push({ type: 'widget', title, html: body });
    }
    lastIndex = regex.lastIndex;
  }
  if (lastIndex < raw.length) {
    segments.push({ type: 'markdown', text: raw.slice(lastIndex) });
  }
  return segments;
}

function renderMarkdownWithKatex(md: string): string {
  const codePlaceholders: string[] = [];
  let text = md.replace(/```[\s\S]*?```/g, (block) => {
    const idx = codePlaceholders.length;
    codePlaceholders.push(block);
    return `@@CODEBLOCK_${idx}@@`;
  });

  const inlinePlaceholders: string[] = [];
  text = text.replace(/`[^`\n]+`/g, (code) => {
    const idx = inlinePlaceholders.length;
    inlinePlaceholders.push(code);
    return `@@INLINECODE_${idx}@@`;
  });

  text = text.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => {
    try {
      return katex.renderToString(expr.trim(), { displayMode: true, throwOnError: false });
    } catch {
      return `$$${expr}$$`;
    }
  });

  text = text.replace(/(?<!\\)\$([^\n$]+?)\$/g, (_, expr) => {
    if (/^\d/.test(expr.trim()) && expr.trim().length <= 6) return `$${expr}$`;
    try {
      return katex.renderToString(expr.trim(), { displayMode: false, throwOnError: false });
    } catch {
      return `$${expr}$`;
    }
  });

  text = text.replace(/@@INLINECODE_(\d+)@@/g, (_, i) => inlinePlaceholders[Number(i)] || '');
  text = text.replace(/@@CODEBLOCK_(\d+)@@/g, (_, i) => codePlaceholders[Number(i)] || '');

  const renderer = new marked.Renderer();
  renderer.code = ({ text: codeText, lang }) => {
    let highlighted = codeText;
    try {
      if (lang && hljs.getLanguage(lang)) {
        highlighted = hljs.highlight(codeText, { language: lang }).value;
      } else {
        highlighted = hljs.highlightAuto(codeText).value;
      }
    } catch {
      highlighted = codeText
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
    }
    return `<pre><code class="hljs language-${lang || 'plaintext'}">${highlighted}</code></pre>`;
  };

  const rawHtml = marked.parse(text, { renderer, gfm: true, breaks: true }) as string;
  return DOMPurify.sanitize(rawHtml, {
    ADD_TAGS: [
      'math',
      'semantics',
      'mrow',
      'mi',
      'mo',
      'mn',
      'msup',
      'msub',
      'mfrac',
      'annotation',
    ],
    ADD_ATTR: ['class', 'style', 'aria-hidden'],
  });
}

const MermaidBlock: React.FC<{ code: string; theme: 'dark' | 'light' }> = ({ code, theme }) => {
  const uid = useId().replace(/:/g, '');
  const [svg, setSvg] = useState<string>('');
  const [naturalWidth, setNaturalWidth] = useState<number | null>(null);
  const [err, setErr] = useState<string>('');
  const [showRaw, setShowRaw] = useState(false);
  const [zoom, setZoom] = useState<number>(1);
  const [expanded, setExpanded] = useState<boolean>(false);
  const [modalZoom, setModalZoom] = useState<number>(1.15);

  useEffect(() => {
    let cancelled = false;
    const isDark = theme === 'dark';

    mermaid.initialize({
      startOnLoad: false,
      theme: 'base',
      themeVariables: isDark
        ? {
            darkMode: true,
            fontFamily: MERMAID_FONT_STACK,
            fontSize: '14px',
            background: '#151921',
            mainBkg: '#172a45',
            primaryColor: '#172a45',
            primaryTextColor: '#f0f7ff',
            primaryBorderColor: '#4da3ff',
            secondaryColor: '#142e29',
            secondaryTextColor: '#ecfdf5',
            secondaryBorderColor: '#34d399',
            tertiaryColor: '#261e3a',
            tertiaryTextColor: '#f5f0ff',
            tertiaryBorderColor: '#a87ffb',
            lineColor: '#63b3ed',
            textColor: '#e2e8f0',
            nodeTextColor: '#f0f7ff',
            clusterBkg: 'rgba(35, 131, 226, 0.09)',
            clusterBorder: '#4da3ff',
            titleColor: '#93ccf8',
            edgeLabelBackground: '#132132',
            actorBkg: '#172a45',
            actorBorder: '#4da3ff',
            actorTextColor: '#f0f7ff',
            actorLineColor: '#64748b',
            signalColor: '#63b3ed',
            signalTextColor: '#f1f5f9',
            labelBoxBkgColor: '#1e293b',
            labelBoxBorderColor: '#475569',
            labelTextColor: '#e2e8f0',
            loopTextColor: '#93ccf8',
            noteBkgColor: '#302315',
            noteBorderColor: '#f59e0b',
            noteTextColor: '#fef3c7',
            activationBkgColor: '#1e3a5f',
            activationBorderColor: '#63b3ed',
          }
        : {
            darkMode: false,
            fontFamily: MERMAID_FONT_STACK,
            fontSize: '14px',
            background: '#f8fafc',
            mainBkg: '#eff6ff',
            primaryColor: '#eff6ff',
            primaryTextColor: '#0f172a',
            primaryBorderColor: '#2563eb',
            secondaryColor: '#ecfdf5',
            secondaryTextColor: '#064e3b',
            secondaryBorderColor: '#059669',
            tertiaryColor: '#f5f3ff',
            tertiaryTextColor: '#1e1b4b',
            tertiaryBorderColor: '#7c3aed',
            lineColor: '#2563eb',
            textColor: '#0f172a',
            nodeTextColor: '#0f172a',
            clusterBkg: 'rgba(37, 99, 235, 0.055)',
            clusterBorder: '#3b82f6',
            titleColor: '#1d4ed8',
            edgeLabelBackground: '#eff6ff',
            actorBkg: '#eff6ff',
            actorBorder: '#2563eb',
            actorTextColor: '#0f172a',
            actorLineColor: '#94a3b8',
            signalColor: '#2563eb',
            signalTextColor: '#0f172a',
            labelBoxBkgColor: '#f1f5f9',
            labelBoxBorderColor: '#cbd5e1',
            labelTextColor: '#0f172a',
            loopTextColor: '#1d4ed8',
            noteBkgColor: '#fffbeb',
            noteBorderColor: '#d97706',
            noteTextColor: '#451a03',
            activationBkgColor: '#dbeafe',
            activationBorderColor: '#2563eb',
          },
      flowchart: {
        htmlLabels: true,
        curve: 'basis',
        padding: 14,
        nodeSpacing: 42,
        rankSpacing: 52,
        useMaxWidth: false,
      },
      sequence: {
        useMaxWidth: false,
        boxMargin: 10,
        messageMargin: 38,
      },
      securityLevel: 'strict',
      fontFamily: MERMAID_FONT_STACK,
    });

    mermaid
      .render(`mmd_${uid}_${theme}`, code)
      .then((res) => {
        if (!cancelled) {
          const enhanced = enhanceMermaidSvg(res.svg, theme);
          setSvg(enhanced.svg);
          setNaturalWidth(enhanced.naturalWidth);
          setErr('');
        }
      })
      .catch((e) => {
        if (!cancelled) {
          const msg = e instanceof Error ? e.message : 'Mermaid 語法解析失敗';
          if (/dynamically imported module|loading chunk|module script failed/i.test(msg)) {
            setErr('STALE_CHUNK');
          } else {
            setErr(msg);
          }
        }
      });

    return () => {
      cancelled = true;
    };
  }, [code, theme, uid]);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setExpanded(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [expanded]);

  // Prevent wide diagrams from shrinking text below readable ~12.5px size
  const inlineStageWidth = useMemo(() => {
    if (!naturalWidth) return `${Math.round(zoom * 100)}%`;
    const readableBase = naturalWidth > 720 ? Math.round(naturalWidth * 0.88) : Math.round(naturalWidth);
    return `${Math.max(260, Math.round(readableBase * zoom))}px`;
  }, [naturalWidth, zoom]);

  const modalStageWidth = useMemo(() => {
    const base = naturalWidth ? Math.max(560, Math.round(naturalWidth)) : 960;
    return `${Math.round(base * modalZoom)}px`;
  }, [naturalWidth, modalZoom]);

  return (
    <>
      <div
        className="my-3.5 rounded-[10px] border overflow-hidden"
        style={{ background: 'var(--bg-elevated)', borderColor: 'var(--border-strong)' }}
      >
        {/* Toolbar */}
        <div
          className="px-3 py-1.5 border-b flex items-center justify-between gap-2 flex-wrap text-[11.5px]"
          style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-secondary)' }}
        >
          <span className="inline-flex items-center gap-1.5 font-medium">
            <Sparkles size={12.5} style={{ color: 'var(--accent-cyan)' }} />
            <span>圖表 (Mermaid)</span>
          </span>

          <div className="flex items-center gap-1">
            {!showRaw && !err && svg && (
              <>
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.max(0.65, Number((z - 0.15).toFixed(2))))}
                  className="notion-ghost-btn p-1"
                  title="縮小圖表"
                >
                  <Minus size={12} />
                </button>
                <button
                  type="button"
                  onClick={() => setZoom(1)}
                  className="notion-ghost-btn px-1.5 py-0.5 text-[11px] font-mono-tech"
                  title="重設為 100% 標準比例"
                >
                  {Math.round(zoom * 100)}%
                </button>
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))}
                  className="notion-ghost-btn p-1"
                  title="放大圖表"
                >
                  <Plus size={12} />
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setModalZoom(1.15);
                    setExpanded(true);
                  }}
                  className="notion-ghost-btn px-2 py-0.5 text-[11.5px]"
                  title="展開大圖檢視"
                >
                  <Maximize2 size={11.5} /> 放大檢視
                </button>
              </>
            )}

            <button
              type="button"
              onClick={() => setShowRaw((v) => !v)}
              className="notion-ghost-btn px-2 py-0.5 text-[11.5px]"
            >
              <Code2 size={11.5} /> {showRaw ? '檢視圖表' : '原始碼'}
            </button>
          </div>
        </div>

        {/* Diagram Stage */}
        {err === 'STALE_CHUNK' ? (
          <div className="p-4 text-[12.5px] flex items-center justify-between gap-3 flex-wrap">
            <span style={{ color: 'var(--accent-amber)' }}>
              前端資源已更新，重新整理頁面即可正常顯示此圖表。
            </span>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="notion-primary-btn px-3 py-1.5 text-[12px]"
            >
              重新整理
            </button>
          </div>
        ) : showRaw || err ? (
          <pre
            className="p-3.5 text-xs overflow-x-auto m-0 font-mono-tech"
            style={{ color: 'var(--text-secondary)', background: 'var(--code-bg)' }}
          >
            {err && (
              <div className="mb-2" style={{ color: 'var(--accent-coral)' }}>
                ⚠ {err}
              </div>
            )}
            {code}
          </pre>
        ) : (
          <div
            onDoubleClick={() => {
              setModalZoom(1.15);
              setExpanded(true);
            }}
            className="mermaid-card-stage p-5 overflow-x-auto"
            title="雙擊圖表或點右上角「放大檢視」可全螢幕放大閱讀"
          >
            <div
              className="mermaid-svg-host mx-auto"
              style={{ width: inlineStageWidth, maxWidth: 'none' }}
              dangerouslySetInnerHTML={{ __html: svg }}
            />
          </div>
        )}
      </div>

      {/* Fullscreen Lightbox Viewer */}
      {expanded &&
        svg &&
        createPortal(
          <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-3 sm:p-6"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) setExpanded(false);
            }}
          >
            <div
              className="notion-modal w-full max-w-[94vw] h-[88vh] flex flex-col overflow-hidden"
              role="dialog"
              aria-modal="true"
            >
              <div
                className="px-4 py-2.5 border-b flex items-center justify-between gap-3 shrink-0"
                style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-sidebar)' }}
              >
                <div className="flex items-center gap-2 text-[13px] font-medium">
                  <Sparkles size={14} style={{ color: 'var(--accent-cyan)' }} />
                  <span>架構與資料流圖表檢視</span>
                </div>

                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() =>
                      setModalZoom((z) => Math.max(0.5, Number((z - 0.2).toFixed(2))))
                    }
                    className="notion-ghost-btn px-2 py-1 text-[12px]"
                    title="縮小"
                  >
                    <Minus size={13} />
                  </button>
                  <span
                    className="font-mono-tech text-[12px] px-2"
                    style={{ color: 'var(--text-secondary)' }}
                  >
                    {Math.round(modalZoom * 100)}%
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setModalZoom((z) => Math.min(3.0, Number((z + 0.2).toFixed(2))))
                    }
                    className="notion-ghost-btn px-2 py-1 text-[12px]"
                    title="放大"
                  >
                    <Plus size={13} />
                  </button>
                  <button
                    type="button"
                    onClick={() => setModalZoom(1)}
                    className="notion-ghost-btn px-2 py-1 text-[12px]"
                    title="100%"
                  >
                    <RotateCcw size={12.5} /> 重設
                  </button>
                  <button
                    type="button"
                    onClick={() => setExpanded(false)}
                    className="notion-ghost-btn p-1.5 ml-1"
                    title="關閉 (Esc)"
                  >
                    <X size={16} />
                  </button>
                </div>
              </div>

              <div className="mermaid-card-stage flex-1 overflow-auto p-6 sm:p-10 flex items-start justify-center">
                <div
                  className="mermaid-svg-host my-auto"
                  style={{ width: modalStageWidth, maxWidth: 'none' }}
                  dangerouslySetInnerHTML={{ __html: svg }}
                />
              </div>
            </div>
          </div>,
          document.body
        )}
    </>
  );
};

export const RichMarkdown: React.FC<Props> = ({ content, theme, onPinInlineWidget, citations, onCite }) => {
  const segments = useMemo(() => splitSpecialBlocks(content), [content]);
  const handleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!onCite) return;
    const el = (e.target as HTMLElement).closest('[data-cite]') as HTMLElement | null;
    if (el?.dataset.cite) {
      e.preventDefault();
      onCite(el.dataset.cite);
    }
  };

  return (
    <div className="space-y-1">
      {segments.map((seg, idx) => {
        if (seg.type === 'mermaid') {
          return <MermaidBlock key={idx} code={seg.code} theme={theme} />;
        }
        if (seg.type === 'widget') {
          return (
            <SandboxedWidget
              key={idx}
              title={seg.title}
              htmlContent={seg.html}
              theme={theme}
              source="ai_generated"
              onPin={
                onPinInlineWidget ? () => onPinInlineWidget(seg.title, seg.html) : undefined
              }
            />
          );
        }
        const html = decorateCitations(renderMarkdownWithKatex(seg.text), citations);
        return (
          <div
            key={idx}
            className="md-body"
            onClick={handleClick}
            dangerouslySetInnerHTML={{ __html: html }}
          />
        );
      })}
    </div>
  );
};

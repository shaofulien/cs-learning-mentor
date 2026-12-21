import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Maximize2, Minimize2, Pin, ShieldCheck, Sparkles, Trash2 } from 'lucide-react';

interface Props {
  title: string;
  description?: string;
  htmlContent: string;
  theme: 'dark' | 'light';
  source?: 'verified_pack' | 'ai_generated';
  isPinned?: boolean;
  onPin?: () => Promise<void> | void;
  onDelete?: () => Promise<void> | void;
  defaultHeight?: number;
}

const STRICT_CSP_META =
  `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:;">`;

const NOTION_WIDGET_THEME_STYLE = `<style id="notion-theme-harmonizer">
  :root:not([data-theme="light"]), html[data-theme="dark"] {
    --bg: #191919 !important;
    --panel: #202020 !important;
    --card: #262626 !important;
    --border: rgba(255, 255, 255, 0.09) !important;
    --text: rgba(255, 255, 255, 0.9) !important;
    --muted: rgba(255, 255, 255, 0.55) !important;
    --cyan: #529cca !important;
    --amber: #ffa344 !important;
    --coral: #ff7369 !important;
    --emerald: #4dab9a !important;
    --purple: #9a6dd7 !important;
  }
  html[data-theme="light"] {
    --bg: #ffffff !important;
    --panel: #f7f7f5 !important;
    --card: #f1f1ef !important;
    --border: rgba(55, 53, 47, 0.12) !important;
    --text: #37352f !important;
    --muted: rgba(55, 53, 47, 0.6) !important;
    --cyan: #2383e2 !important;
    --amber: #d9730d !important;
    --coral: #e03e3e !important;
    --emerald: #0f7b6c !important;
    --purple: #6940a5 !important;
  }
</style>`;

function injectSandboxCspAndTheme(rawHtml: string, theme: 'dark' | 'light'): string {
  let html = rawHtml || '';
  if (!/<head[\s>]/i.test(html)) {
    html = `<!doctype html><html data-theme="${theme}"><head>${STRICT_CSP_META}${NOTION_WIDGET_THEME_STYLE}</head><body>${html}</body></html>`;
  } else {
    html = html.replace(/<head([^>]*)>/i, `<head$1>${STRICT_CSP_META}`);
    if (/<\/head>/i.test(html)) {
      html = html.replace(/<\/head>/i, `${NOTION_WIDGET_THEME_STYLE}</head>`);
    }
    if (/data-theme="[^"]*"/i.test(html)) {
      html = html.replace(/data-theme="[^"]*"/i, `data-theme="${theme}"`);
    } else {
      html = html.replace(/<html([^>]*)>/i, `<html$1 data-theme="${theme}">`);
    }
  }
  return html;
}

export const SandboxedWidget: React.FC<Props> = ({
  title,
  description,
  htmlContent,
  theme,
  source = 'ai_generated',
  isPinned = false,
  onPin,
  onDelete,
  defaultHeight = 420,
}) => {
  const [expanded, setExpanded] = useState(false);
  const [pinning, setPinning] = useState(false);
  const [pinnedLocal, setPinnedLocal] = useState(isPinned);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);

  useEffect(() => {
    setPinnedLocal(isPinned);
  }, [isPinned]);

  const srcDoc = useMemo(() => injectSandboxCspAndTheme(htmlContent, theme), [htmlContent, theme]);

  useEffect(() => {
    try {
      iframeRef.current?.contentWindow?.postMessage({ type: 'cs-theme', theme }, '*');
    } catch {
      // ignore sandbox message race
    }
  }, [theme]);

  const handlePin = async () => {
    if (!onPin || pinning) return;
    setPinning(true);
    try {
      await onPin();
      setPinnedLocal(true);
    } finally {
      setPinning(false);
    }
  };

  const body = (
    <div
      className={`rounded-[8px] border overflow-hidden flex flex-col ${
        expanded ? 'fixed inset-4 z-50 shadow-2xl' : 'my-2.5'
      }`}
      style={{
        background: 'var(--bg-canvas)',
        borderColor: 'var(--border-subtle)',
      }}
    >
      <div
        className="px-3 py-2 border-b flex items-center justify-between gap-2 flex-wrap"
        style={{ background: 'var(--bg-sidebar)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex items-center gap-2 min-w-0">
          {source === 'verified_pack' ? (
            <span
              className="notion-pill shrink-0"
              style={{ background: 'var(--tag-green-bg)', color: 'var(--accent-emerald)' }}
            >
              <ShieldCheck size={11} /> 已審核圖解
            </span>
          ) : (
            <span
              className="notion-pill shrink-0"
              style={{ background: 'var(--tag-purple-bg)', color: 'var(--accent-violet)' }}
            >
              <Sparkles size={11} /> 沙盒圖解
            </span>
          )}
          <span className="text-[12.5px] font-medium truncate" style={{ color: 'var(--text-primary)' }}>
            {title}
          </span>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          {onPin && !pinnedLocal && (
            <button
              onClick={handlePin}
              disabled={pinning}
              className="notion-outline-btn px-2 py-1 text-[11.5px] font-medium"
            >
              <Pin size={11} /> {pinning ? '釘選中...' : '釘選至單元'}
            </button>
          )}
          {pinnedLocal && onPin && (
            <span
              className="inline-flex items-center gap-1 px-2 py-0.5 text-[11.5px]"
              style={{ color: 'var(--accent-emerald)' }}
            >
              <Pin size={11} /> 已釘選
            </span>
          )}
          {onDelete && (
            <button
              onClick={onDelete}
              className="notion-ghost-btn p-1.5"
              style={{ color: 'var(--accent-coral)' }}
              title="移除元件"
            >
              <Trash2 size={13} />
            </button>
          )}
          <button
            onClick={() => setExpanded((v) => !v)}
            className="notion-ghost-btn p-1.5"
            title={expanded ? '縮小' : '全螢幕展開'}
          >
            {expanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
          </button>
        </div>
      </div>

      {description && (
        <div
          className="px-3 py-1.5 text-[12px] border-b"
          style={{
            background: 'var(--bg-canvas)',
            borderColor: 'var(--border-subtle)',
            color: 'var(--text-secondary)',
          }}
        >
          {description}
        </div>
      )}

      <iframe
        ref={iframeRef}
        title={title}
        srcDoc={srcDoc}
        sandbox="allow-scripts"
        referrerPolicy="no-referrer"
        className={`w-full border-0 ${expanded ? 'flex-1 min-h-0' : 'flex-none block'}`}
        style={
          expanded
            ? { height: '100%', background: 'var(--bg-canvas)' }
            : { height: `${defaultHeight}px`, minHeight: `${defaultHeight}px`, background: 'var(--bg-canvas)' }
        }
      />
    </div>
  );

  return (
    <>
      {expanded && (
        <div
          className="fixed inset-0 z-40 bg-black/65"
          onClick={() => setExpanded(false)}
        />
      )}
      {body}
    </>
  );
};

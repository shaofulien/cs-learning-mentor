import React, { useEffect, useState } from 'react';
import { CheckCircle2, Clock, Play } from 'lucide-react';
import { api } from '../api';
import type { DueReviewItem } from '../types';

interface Props {
  onStartReview: (topicId: string, conceptId: string) => void;
  onRefreshAll: () => Promise<void>;
}

export const DueReviewsView: React.FC<Props> = ({ onStartReview, onRefreshAll }) => {
  const [items, setItems] = useState<DueReviewItem[]>([]);
  const [showUpcoming, setShowUpcoming] = useState(true);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const res = await api.getDueReviews(showUpcoming);
      setItems(res.items);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [showUpcoming]);

  const handleQuickScore = async (conceptId: string, score: number) => {
    await api.recordConceptReview(conceptId, score, '於今日複習佇列手動回想自評');
    await load();
    await onRefreshAll();
  };

  const dueItems = items.filter((x) => x.is_due);
  const upcomingItems = items.filter((x) => !x.is_due);

  return (
    <div className="h-full overflow-y-auto px-4 sm:px-8 py-7" style={{ background: 'var(--bg-canvas)' }}>
      <div className="max-w-3xl mx-auto space-y-6">
        <div className="flex items-start justify-between flex-wrap gap-3 pb-4 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="space-y-1">
            <h1 className="text-[24px] font-semibold tracking-tight flex items-center gap-2.5">
              <Clock size={20} style={{ color: 'var(--text-secondary)' }} />
              今日到期複習
            </h1>
            <p className="text-[13.5px] leading-relaxed max-w-xl" style={{ color: 'var(--text-secondary)' }}>
              依 Day 1 → 3 → 7 → 14 → 30 間隔演算法追蹤長期記憶。可進入閉卷 AI 複習，或直接點擊 1–4 分記錄自評。
            </p>
          </div>
          <label
            className="text-[12.5px] flex items-center gap-2 cursor-pointer select-none pt-1"
            style={{ color: 'var(--text-secondary)' }}
          >
            <input
              type="checkbox"
              checked={showUpcoming}
              onChange={(e) => setShowUpcoming(e.target.checked)}
              className="accent-[#2383e2]"
            />
            顯示未來排程
          </label>
        </div>

        {loading ? (
          <div className="text-[13px] py-10 text-center" style={{ color: 'var(--text-muted)' }}>
            載入複習排程中...
          </div>
        ) : dueItems.length === 0 && upcomingItems.length === 0 ? (
          <div className="notion-callout p-8 text-center space-y-2">
            <CheckCircle2 size={24} className="mx-auto" style={{ color: 'var(--accent-emerald)' }} />
            <div className="text-[14.5px] font-semibold">目前沒有到期的複習項目</div>
            <p className="text-[13px] max-w-md mx-auto" style={{ color: 'var(--text-secondary)' }}>
              當單元進入「理解 / 能解釋 / 掌握」階段或完成測驗後，系統會自動排入間隔複習佇列。
            </p>
          </div>
        ) : (
          <>
            {dueItems.length > 0 && (
              <div className="space-y-2">
                <div className="flex items-center gap-2">
                  <span
                    className="notion-pill"
                    style={{ background: 'var(--tag-amber-bg)', color: 'var(--accent-amber)' }}
                  >
                    今日到期 · {dueItems.length}
                  </span>
                </div>
                <div className="divide-y border rounded-[8px]" style={{ borderColor: 'var(--border-subtle)' }}>
                  {dueItems.map((it) => (
                    <div
                      key={it.concept_id}
                      className="p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 transition-colors hover:bg-[var(--bg-hover)]"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div>
                        <div className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                          {it.topic_title} · 間隔 {it.srs_interval_days}d · Retention{' '}
                          {it.retention_score}/4
                        </div>
                        <div className="text-[14px] font-medium mt-0.5">{it.title}</div>
                      </div>
                      <div className="flex items-center gap-1.5 flex-wrap shrink-0">
                        <button
                          onClick={() => onStartReview(it.topic_id, it.concept_id)}
                          className="notion-primary-btn px-3 py-1.5 text-[12.5px]"
                        >
                          <Play size={12} /> 閉卷 AI 複習
                        </button>
                        {[1, 2, 3, 4].map((sc) => (
                          <button
                            key={sc}
                            onClick={() => handleQuickScore(it.concept_id, sc)}
                            title={`記錄自評 ${sc}/4`}
                            className="notion-outline-btn w-7 h-7 justify-center text-[12px] font-mono-tech"
                          >
                            {sc}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {upcomingItems.length > 0 && (
              <div className="space-y-2">
                <div className="text-[12px] font-medium" style={{ color: 'var(--text-muted)' }}>
                  未來排程 ({upcomingItems.length})
                </div>
                <div className="divide-y border rounded-[8px]" style={{ borderColor: 'var(--border-subtle)' }}>
                  {upcomingItems.map((it) => (
                    <div
                      key={it.concept_id}
                      className="p-3.5 flex items-center justify-between gap-3 flex-wrap transition-colors hover:bg-[var(--bg-hover)]"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div>
                        <div className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                          {it.topic_title} · 下次：{it.next_review_at.slice(0, 10)} · 間隔{' '}
                          {it.srs_interval_days}d · Retention {it.retention_score}/4
                        </div>
                        <div className="text-[13.5px] font-medium mt-0.5">{it.title}</div>
                      </div>
                      <button
                        onClick={() => onStartReview(it.topic_id, it.concept_id)}
                        className="notion-ghost-btn px-2.5 py-1 text-[12px]"
                      >
                        提前複習 →
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};

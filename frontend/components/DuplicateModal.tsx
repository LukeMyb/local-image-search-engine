"use client";

import { useEffect } from "react";
import { ArrowLeft, RefreshCw, Sparkles } from "lucide-react";

interface DuplicateModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export default function DuplicateModal({ isOpen, onClose }: DuplicateModalProps) {
  // Escキーでモーダルを閉じる処理 & 背景スクロールロック
  useEffect(() => {
    if (!isOpen) return;

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 bg-zinc-950 text-zinc-200 flex flex-col overflow-y-auto">
      {/* 上部固定ヘッダー */}
      <div className="sticky top-0 z-30 bg-zinc-900/95 backdrop-blur-md border-b border-zinc-800 px-3 py-3 md:px-6">
        <div className="max-w-6xl mx-auto flex flex-col gap-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <button
                type="button"
                onClick={onClose}
                className="p-2 text-zinc-400 hover:text-white hover:bg-zinc-800 rounded-md transition-colors shrink-0 cursor-pointer"
                title="閉じる"
              >
                <ArrowLeft size={22} />
              </button>
              <div className="min-w-0">
                <h1 className="text-base md:text-lg font-bold text-zinc-100 truncate">
                  重複画像の確認
                </h1>
                <p className="text-xs text-zinc-400">
                  検出: <span className="text-zinc-100 font-semibold">0</span> グループ
                  <span className="mx-1.5 text-zinc-600">|</span>
                  キャッシュ済: <span className="text-zinc-300">0</span> 枚
                </p>
              </div>
            </div>

            {/* フォルダ絞り込み & スキャンボタン（機能実装前のプレースホルダー） */}
            <div className="flex items-center gap-2 shrink-0">
              <select
                disabled
                defaultValue=""
                className="py-1.5 px-2.5 bg-zinc-800 border border-zinc-700 rounded-md text-xs md:text-sm text-zinc-400 max-w-36 md:max-w-52 truncate opacity-60 cursor-not-allowed"
              >
                <option value="">すべてのフォルダ</option>
              </select>

              <button
                type="button"
                disabled
                className="px-3 py-1.5 rounded-md text-xs md:text-sm font-medium flex items-center gap-1.5 bg-blue-600/40 text-blue-200 cursor-not-allowed"
                title="重複検出機能はこれから実装します"
              >
                <RefreshCw size={15} />
                <span>スキャン</span>
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* メイン領域 */}
      <div className="max-w-6xl w-full mx-auto p-3 md:p-6 flex-1 flex flex-col gap-4">
        <div className="py-16 px-4 text-center bg-zinc-900/50 border border-zinc-800/80 rounded-xl flex flex-col items-center gap-3">
          <Sparkles size={32} className="text-zinc-500" />
          <div className="text-sm md:text-base font-medium text-zinc-300">
            重複確認機能（準備中）
          </div>
          <p className="text-xs text-zinc-500 max-w-md">
            この画面に重複画像グループの一覧と比較・手動削除機能が実装されます。
          </p>
        </div>
      </div>
    </div>
  );
}

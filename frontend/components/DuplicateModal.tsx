"use client";

import { useState, useEffect, useCallback } from "react";
import { ArrowLeft, RefreshCw, Sparkles } from "lucide-react";
import { API_BASE_URL } from "../lib/config";

interface ScanStatus {
  is_scanning: boolean;
  phase: "idle" | "hashing" | "comparing" | "done" | "error";
  current: number;
  total: number;
  target_folder: string | null;
  error: string | null;
  last_scanned_at: number | null;
}

interface DuplicateModalProps {
  isOpen: boolean;
  onClose: () => void;
}

function formatFolderLabel(folder: string): string {
  return folder === "." ? "ルート (直下)" : folder;
}

export default function DuplicateModal({ isOpen, onClose }: DuplicateModalProps) {
  const [cachedCount, setCachedCount] = useState(0);
  const [totalCount, setTotalCount] = useState(0);
  const [folders, setFolders] = useState<string[]>([]);
  const [selectedFolder, setSelectedFolder] = useState("");
  const [scanStatus, setScanStatus] = useState<ScanStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  const fetchDuplicateData = useCallback(
    async (showSpinner = false) => {
      if (showSpinner) setLoading(true);
      try {
        const params = new URLSearchParams();
        if (selectedFolder) {
          params.set("folder", selectedFolder);
        }
        const queryStr = params.toString() ? `?${params.toString()}` : "";
        const res = await fetch(`${API_BASE_URL}/duplicates${queryStr}`);
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const data = await res.json();
        setCachedCount(data.cached_count ?? 0);
        setTotalCount(data.total_count ?? 0);
        setFolders(data.folders ?? []);
        setScanStatus(data.scan_status ?? null);
        setError(null);
      } catch (err) {
        console.error("重複データ取得エラー:", err);
        setError(err instanceof Error ? err.message : "重複データの取得に失敗しました");
      } finally {
        if (showSpinner) setLoading(false);
      }
    },
    [selectedFolder]
  );

  // モーダルオープン時・フォルダ変更時にデータ取得
  useEffect(() => {
    if (!isOpen) return;
    fetchDuplicateData(true);
  }, [isOpen, fetchDuplicateData]);

  // バックグラウンドスキャン実行中は1.5秒おきに進捗をポーリング
  useEffect(() => {
    if (!isOpen || !scanStatus?.is_scanning) return;
    const timer = setInterval(() => {
      fetchDuplicateData(false);
    }, 1500);
    return () => clearInterval(timer);
  }, [isOpen, scanStatus?.is_scanning, fetchDuplicateData]);

  const handleStartScan = async () => {
    try {
      setError(null);
      const res = await fetch(`${API_BASE_URL}/duplicates/scan`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          folder: selectedFolder || null,
          force: false,
        }),
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = await res.json();
      setScanStatus(data.scan_status ?? null);
      setTimeout(() => {
        fetchDuplicateData(false);
      }, 500);
    } catch (err) {
      console.error("スキャン開始エラー:", err);
      setError(err instanceof Error ? `スキャン開始エラー: ${err.message}` : "スキャン開始に失敗しました");
    }
  };

  if (!isOpen) return null;

  const isScanning = !!scanStatus?.is_scanning;
  const scanProgressPercent =
    isScanning && scanStatus && scanStatus.total > 0
      ? Math.round((scanStatus.current / scanStatus.total) * 100)
      : 0;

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
                  キャッシュ済:{" "}
                  <span className="text-zinc-200 font-medium">{cachedCount}</span>
                  <span className="text-zinc-500"> / {totalCount}</span> 枚
                </p>
              </div>
            </div>

            {/* フォルダ絞り込み & スキャンボタン */}
            <div className="flex items-center gap-2 shrink-0">
              <select
                value={selectedFolder}
                onChange={(e) => setSelectedFolder(e.target.value)}
                disabled={isScanning}
                className="py-1.5 px-2.5 bg-zinc-800 border border-zinc-700 rounded-md text-xs md:text-sm text-zinc-200 focus:outline-none focus:ring-2 focus:ring-blue-600 max-w-36 md:max-w-52 truncate disabled:opacity-60"
              >
                <option value="">すべてのフォルダ</option>
                {folders.map((folder) => (
                  <option key={folder} value={folder}>
                    {formatFolderLabel(folder)}
                  </option>
                ))}
              </select>

              <button
                type="button"
                onClick={handleStartScan}
                disabled={isScanning}
                className={`px-3 py-1.5 rounded-md text-xs md:text-sm font-medium flex items-center gap-1.5 transition-colors cursor-pointer ${
                  isScanning
                    ? "bg-blue-600/40 text-blue-200 cursor-not-allowed"
                    : "bg-blue-600 hover:bg-blue-500 text-white"
                }`}
                title="未キャッシュ画像の知覚ハッシュを計算します"
              >
                <RefreshCw size={15} className={isScanning ? "animate-spin" : ""} />
                <span>{isScanning ? "スキャン中..." : "スキャン"}</span>
              </button>
            </div>
          </div>

          {/* スキャン進捗バー */}
          {isScanning && scanStatus && (
            <div className="bg-zinc-800/80 border border-zinc-700 rounded-lg p-2.5 flex flex-col gap-1.5">
              <div className="flex items-center justify-between text-xs text-zinc-300">
                <span>
                  {scanStatus.target_folder
                    ? `「${formatFolderLabel(scanStatus.target_folder)}」をスキャン中...`
                    : "全フォルダをスキャン中..."}
                </span>
                <span className="font-mono">
                  {scanStatus.total > 0
                    ? `${scanStatus.current} / ${scanStatus.total} 件 (${scanProgressPercent}%)`
                    : "対象を確認中..."}
                </span>
              </div>
              <div className="w-full h-1.5 bg-zinc-700 rounded-full overflow-hidden">
                <div
                  className="h-full bg-blue-500 transition-all duration-300"
                  style={{ width: `${scanProgressPercent}%` }}
                />
              </div>
            </div>
          )}
        </div>
      </div>

      {/* メイン領域 */}
      <div className="max-w-6xl w-full mx-auto p-3 md:p-6 flex-1 flex flex-col gap-4">
        {(error || scanStatus?.phase === "error") && (
          <div className="p-4 bg-red-950/50 border border-red-800/80 rounded-lg text-sm text-red-200">
            {error || `スキャンエラー: ${scanStatus?.error}`}
          </div>
        )}

        {loading ? (
          <div className="py-16 text-center text-zinc-500 text-sm">
            重複データを読み込み中...
          </div>
        ) : (
          <div className="py-16 px-4 text-center bg-zinc-900/50 border border-zinc-800/80 rounded-xl flex flex-col items-center gap-3">
            <Sparkles size={32} className="text-zinc-500" />
            <div className="text-sm md:text-base font-medium text-zinc-300">
              {cachedCount > 0 && cachedCount >= totalCount
                ? "ハッシュのキャッシュが完了しています"
                : "重複画像の検出はまだ行われていません"}
            </div>
            <p className="text-xs text-zinc-500 max-w-md">
              右上の「スキャン」ボタンを押すと、未キャッシュ画像の知覚ハッシュと解像度・ファイルサイズが計算されキャッシュされます。（Step 2 で重複グループ一覧を表示します）
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

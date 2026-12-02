"use client";

import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import {
  ArrowLeft,
  ArrowUp,
  RefreshCw,
  Heart,
  Tag,
  Folder,
  Sparkles,
  Maximize2,
  X,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Trash2,
  EyeOff,
} from "lucide-react";
import { API_BASE_URL } from "../lib/config";
import type { TrashHistoryEntry } from "../lib/trashHistory";

interface ScanStatus {
  is_scanning: boolean;
  phase: "idle" | "hashing" | "comparing" | "done" | "error";
  current: number;
  total: number;
  target_folder: string | null;
  error: string | null;
  last_scanned_at: number | null;
}

interface DuplicateImageItem {
  id: number;
  file_path: string;
  folder: string;
  filename: string;
  ext: string;
  file_mtime: number;
  width: number;
  height: number;
  file_size: number;
  is_favorite: number;
  tag_count: number;
  tags: string[];
}

interface DuplicateGroup {
  group_id: string;
  similarity: number;
  image_count: number;
  images: DuplicateImageItem[];
}

interface DuplicateModalProps {
  isOpen: boolean;
  onClose: () => void;
  onDataChanged?: () => void;
  confirmTrash?: boolean;
  onTrashed?: (entry: TrashHistoryEntry) => void;
  refreshTrigger?: number;
}

function formatFolderLabel(folder: string): string {
  return folder === "." ? "ルート (直下)" : folder;
}

function formatFileSize(bytes: number): string {
  if (!bytes && bytes !== 0) return "-";
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function DuplicatePreviewImage({ id, alt }: { id: number; alt: string }) {
  const [src, setSrc] = useState(`${API_BASE_URL}/thumbnail/${id}`);
  const [isLoaded, setIsLoaded] = useState(false);

  useEffect(() => {
    setSrc(`${API_BASE_URL}/thumbnail/${id}`);
    setIsLoaded(false);
  }, [id]);

  return (
    <>
      {!isLoaded && (
        <div className="absolute inset-0 bg-zinc-900 animate-pulse" />
      )}
      <img
        src={src}
        alt={alt}
        loading="lazy"
        decoding="async"
        onLoad={() => setIsLoaded(true)}
        onError={() => {
          // サムネイル未生成時のみ元画像へフォールバック
          const fallback = `${API_BASE_URL}/image/${id}`;
          if (src !== fallback) {
            setSrc(fallback);
          } else {
            setIsLoaded(true);
          }
        }}
        className={`w-full h-full object-contain bg-black transition-opacity duration-200 ${
          isLoaded ? "opacity-100" : "opacity-0"
        }`}
      />
    </>
  );
}

function DuplicateGroupCard({
  group,
  groupIndex,
  resolvingId,
  ignoringGroupId,
  isBulkResolving,
  onOpenPreview,
  onOpenTags,
  onResolveImage,
  onIgnoreGroup,
}: {
  group: DuplicateGroup;
  groupIndex: number;
  resolvingId: number | null;
  ignoringGroupId: string | null;
  isBulkResolving: boolean;
  onOpenPreview: (group: DuplicateGroup, imageIndex: number) => void;
  onOpenTags: (filename: string, tags: string[]) => void;
  onResolveImage: (group: DuplicateGroup, targetImg: DuplicateImageItem) => void;
  onIgnoreGroup: (group: DuplicateGroup) => void;
}) {
  // グループ内での最大解像度・最大ファイルサイズを計算（優れている方をハイライトするため）
  const { maxPixels, minPixels, maxSize, minSize } = useMemo(() => {
    const pixelsList = group.images.map((img) => (img.width || 0) * (img.height || 0));
    const sizeList = group.images.map((img) => img.file_size || 0);
    return {
      maxPixels: Math.max(...pixelsList),
      minPixels: Math.min(...pixelsList),
      maxSize: Math.max(...sizeList),
      minSize: Math.min(...sizeList),
    };
  }, [group.images]);

  return (
    <div className="bg-zinc-900/90 border border-zinc-800 rounded-xl overflow-hidden shadow-lg">
      {/* グループヘッダー */}
      <div className="px-3 py-2.5 md:px-4 md:py-3 bg-zinc-800/60 border-b border-zinc-800 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-xs md:text-sm font-bold text-zinc-100">
            グループ #{groupIndex + 1}
          </span>
          <span
            className={`px-2 py-0.5 text-xs font-semibold rounded-full ${
              group.similarity >= 99.5
                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                : "bg-blue-500/20 text-blue-300 border border-blue-500/30"
            }`}
          >
            一致度 {group.similarity.toFixed(1)}%
          </span>
          {group.image_count > 2 && (
            <span className="px-2 py-0.5 text-xs bg-amber-500/20 text-amber-300 border border-amber-500/30 rounded-full">
              {group.image_count}枚重複
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={isBulkResolving || resolvingId !== null || ignoringGroupId !== null}
            onClick={() => onIgnoreGroup(group)}
            className="px-2.5 py-1 text-xs font-medium bg-zinc-700/80 hover:bg-zinc-600 text-zinc-200 rounded-md transition-colors flex items-center gap-1.5 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            title="表情差分など両方残したい場合、このグループを今後の重複候補から除外します"
          >
            <EyeOff size={13} />
            <span>{ignoringGroupId === group.group_id ? "除外中..." : "重複ではない"}</span>
          </button>
        </div>
      </div>

      {/* スマホでもPCでも横並び2列（grid-cols-2）で見比べられるカードグリッド */}
      <div className="p-2.5 md:p-4 grid grid-cols-2 gap-2.5 md:gap-4">
        {group.images.map((img, imgIdx) => {
          const pixels = (img.width || 0) * (img.height || 0);
          const isHigherRes = pixels > 0 && pixels === maxPixels && maxPixels > minPixels;
          const isLargerSize =
            img.file_size > 0 &&
            img.file_size === maxSize &&
            maxSize - minSize > 50 * 1024; // 50KB以上の差がある場合のみハイライト

          return (
            <div
              key={img.id}
              className="flex flex-col bg-[#202023] border border-zinc-800 rounded-lg overflow-hidden"
            >
              {/* プレビュー枠（軽量サムネイルで即座に表示、タップまたは右上ボタンで元画像を拡大比較） */}
              <div className="relative w-full aspect-square max-h-64 md:max-h-72 bg-zinc-950 flex items-center justify-center overflow-hidden group/preview">
                <button
                  type="button"
                  onClick={() => onOpenPreview(group, imgIdx)}
                  className="relative w-full h-full flex items-center justify-center cursor-pointer"
                  title="タップして元画像を拡大表示・比較"
                >
                  <DuplicatePreviewImage id={img.id} alt={img.filename} />
                </button>
                {img.ext && (
                  <span className="absolute top-1.5 left-1.5 px-1.5 py-0.5 text-[10px] font-bold font-mono rounded bg-black/75 text-zinc-200 border border-white/10 z-10 pointer-events-none">
                    {img.ext}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => onOpenPreview(group, imgIdx)}
                  className="absolute top-1.5 right-1.5 p-1.5 rounded-md bg-black/70 hover:bg-black text-zinc-200 hover:text-white border border-white/10 transition-colors z-10 cursor-pointer"
                  title="元画像を拡大表示"
                >
                  <Maximize2 size={14} />
                </button>
              </div>

              {/* メタデータ比較欄 */}
              <div className="p-2.5 md:p-3 flex flex-col gap-1.5 text-xs flex-1">
                {/* フォルダ名 */}
                <div className="flex items-center gap-1.5 text-zinc-300 font-medium truncate">
                  <Folder size={13} className="text-blue-400 shrink-0" />
                  <span className="truncate" title={formatFolderLabel(img.folder)}>
                    {formatFolderLabel(img.folder)}
                  </span>
                </div>

                {/* ファイル名 */}
                <div
                  className="text-zinc-400 font-mono text-[11px] truncate"
                  title={img.filename}
                >
                  {img.filename}
                </div>

                {/* 解像度 */}
                <div className="flex items-center justify-between gap-1 pt-1 border-t border-zinc-800/80">
                  <span className="text-zinc-500">解像度</span>
                  <div className="flex items-center gap-1">
                    {isHigherRes && (
                      <span className="px-1.5 py-0.5 text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded">
                        高画質
                      </span>
                    )}
                    <span
                      className={`font-mono ${
                        isHigherRes ? "text-emerald-300 font-bold" : "text-zinc-200"
                      }`}
                    >
                      {img.width}×{img.height}
                    </span>
                  </div>
                </div>

                {/* ファイルサイズ */}
                <div className="flex items-center justify-between gap-1">
                  <span className="text-zinc-500">サイズ</span>
                  <span
                    className={`font-mono ${
                      isLargerSize ? "text-emerald-300 font-semibold" : "text-zinc-200"
                    }`}
                  >
                    {formatFileSize(img.file_size)}
                  </span>
                </div>

                {/* お気に入り & タグ数 */}
                <div className="flex items-center justify-between gap-1 pt-1 border-t border-zinc-800/80 mt-auto">
                  <span
                    className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] font-medium ${
                      img.is_favorite
                        ? "bg-rose-500/20 text-rose-300 border border-rose-500/30"
                        : "text-zinc-500"
                    }`}
                  >
                    <Heart
                      size={12}
                      className={img.is_favorite ? "fill-rose-400 text-rose-400" : ""}
                    />
                    <span>{img.is_favorite ? "お気に入り" : "なし"}</span>
                  </span>

                  <button
                    type="button"
                    onClick={() => onOpenTags(img.filename, img.tags)}
                    className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] transition-colors cursor-pointer ${
                      img.tag_count > 0
                        ? "bg-zinc-800 hover:bg-zinc-700 text-zinc-200 border border-zinc-700"
                        : "text-zinc-500 hover:text-zinc-400"
                    }`}
                    title="タグ一覧を表示"
                  >
                    <Tag size={11} />
                    <span>{img.tag_count}タグ</span>
                  </button>
                </div>

                {/* 引き継ぎ削除ボタン */}
                <button
                  type="button"
                  disabled={isBulkResolving || resolvingId !== null || ignoringGroupId !== null}
                  onClick={() => onResolveImage(group, img)}
                  className={`mt-1.5 w-full py-2 px-2 rounded-md text-xs font-medium flex items-center justify-center gap-1.5 transition-colors ${
                    resolvingId === img.id
                      ? "bg-red-900/40 text-red-300 cursor-wait border border-red-800/50"
                      : isBulkResolving || resolvingId !== null || ignoringGroupId !== null
                        ? "bg-zinc-800 text-zinc-500 cursor-not-allowed"
                        : "bg-red-950/60 hover:bg-red-900/80 text-red-200 hover:text-white border border-red-800/60 cursor-pointer"
                  }`}
                  title="お気に入り状態を残す側の画像へ引き継いでからゴミ箱へ移動します"
                >
                  <Trash2 size={13} className="shrink-0" />
                  <span className="truncate">
                    {resolvingId === img.id ? "移動中..." : "こちらを削除(引継)"}
                  </span>
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function DuplicateLightbox({
  images,
  currentIndex,
  onChangeIndex,
  onClose,
}: {
  images: DuplicateImageItem[];
  currentIndex: number;
  onChangeIndex: (index: number) => void;
  onClose: () => void;
}) {
  const [isLoaded, setIsLoaded] = useState(false);
  const current = images[currentIndex];

  useEffect(() => {
    setIsLoaded(false);
  }, [current?.id]);

  // 左右キーでグループ内候補を切り替え
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        onChangeIndex((currentIndex - 1 + images.length) % images.length);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        onChangeIndex((currentIndex + 1) % images.length);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [currentIndex, images.length, onChangeIndex]);

  if (!current) return null;

  return (
    <div className="fixed inset-0 z-[60] bg-black/95 flex flex-col">
      {/* 上部ステータスバー */}
      <div className="px-3 py-2.5 md:px-5 bg-zinc-900/90 border-b border-zinc-800 flex items-center justify-between gap-3 shrink-0">
        <div className="min-w-0 flex flex-col gap-0.5">
          <div className="flex items-center gap-2">
            <span className="px-2 py-0.5 text-xs font-bold font-mono bg-blue-500/20 text-blue-300 border border-blue-500/30 rounded">
              {currentIndex + 1} / {images.length}
            </span>
            <span className="text-xs md:text-sm font-mono text-zinc-100 truncate" title={current.filename}>
              {current.filename}
            </span>
          </div>
          <div className="flex items-center gap-2 text-[11px] text-zinc-400 flex-wrap">
            <span>{formatFolderLabel(current.folder)}</span>
            <span className="text-zinc-600">|</span>
            <span className="font-mono text-zinc-200">
              {current.width}×{current.height}
            </span>
            {current.ext && (
              <>
                <span className="text-zinc-600">|</span>
                <span className="font-mono">{current.ext}</span>
              </>
            )}
            <span className="text-zinc-600">|</span>
            <span className="font-mono">{formatFileSize(current.file_size)}</span>
          </div>
        </div>

        <button
          type="button"
          onClick={onClose}
          className="p-2 text-zinc-400 hover:text-white hover:bg-zinc-800 rounded-full transition-colors shrink-0 cursor-pointer"
          title="閉じる (Esc)"
        >
          <X size={20} />
        </button>
      </div>

      {/* メイン画像表示領域 */}
      <div
        className="relative flex-1 flex items-center justify-center overflow-hidden p-2 md:p-6 select-none"
        onClick={onClose}
      >
        {!isLoaded && (
          <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
            <Loader2 size={32} className="animate-spin text-zinc-400" />
          </div>
        )}

        <img
          src={`${API_BASE_URL}/image/${current.id}`}
          alt={current.filename}
          onClick={(e) => e.stopPropagation()}
          onLoad={() => setIsLoaded(true)}
          onError={() => setIsLoaded(true)}
          className={`max-w-full max-h-full object-contain transition-opacity duration-150 ${
            isLoaded ? "opacity-100" : "opacity-0"
          }`}
        />

        {/* 左右切り替えボタン（A/B比較用：左右端の広い領域を当たり判定にする） */}
        {images.length > 1 && (
          <>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onChangeIndex((currentIndex - 1 + images.length) % images.length);
              }}
              className="group absolute inset-y-0 left-0 w-20 sm:w-24 md:w-32 flex items-center justify-start pl-2 md:pl-4 cursor-pointer focus:outline-none"
              title="前の画像 (←)"
              aria-label="前の画像"
            >
              <span className="p-3 md:p-3.5 rounded-full bg-black/65 group-hover:bg-zinc-800/90 text-zinc-200 group-hover:text-white border border-white/15 shadow-lg transition-all group-active:scale-95">
                <ChevronLeft size={26} />
              </span>
            </button>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onChangeIndex((currentIndex + 1) % images.length);
              }}
              className="group absolute inset-y-0 right-0 w-20 sm:w-24 md:w-32 flex items-center justify-end pr-2 md:pr-4 cursor-pointer focus:outline-none"
              title="次の画像 (→)"
              aria-label="次の画像"
            >
              <span className="p-3 md:p-3.5 rounded-full bg-black/65 group-hover:bg-zinc-800/90 text-zinc-200 group-hover:text-white border border-white/15 shadow-lg transition-all group-active:scale-95">
                <ChevronRight size={26} />
              </span>
            </button>
          </>
        )}
      </div>

      {/* 下部切り替えバー（ワンタップ比較用） */}
      {images.length > 1 && (
        <div className="px-3 py-2.5 bg-zinc-900/90 border-t border-zinc-800 flex items-center justify-center gap-2 overflow-x-auto shrink-0">
          {images.map((img, idx) => (
            <button
              key={img.id}
              type="button"
              onClick={() => onChangeIndex(idx)}
              className={`px-3 py-1.5 rounded-lg text-xs font-mono border transition-colors shrink-0 cursor-pointer flex items-center gap-2 ${
                idx === currentIndex
                  ? "bg-blue-600/30 border-blue-500 text-white font-semibold"
                  : "bg-zinc-800/80 border-zinc-700 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200"
              }`}
            >
              <span>#{idx + 1}</span>
              <span>
                {img.width}×{img.height}
              </span>
              <span className="text-[11px] opacity-80">{formatFileSize(img.file_size)}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function DuplicateTagModal({
  isOpen,
  filename,
  tags,
  onClose,
}: {
  isOpen: boolean;
  filename: string;
  tags: string[];
  onClose: () => void;
}) {
  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div
        className="absolute inset-0 bg-black/65 backdrop-blur-sm"
        onClick={onClose}
      />
      <div className="relative bg-zinc-900 border border-zinc-800 rounded-2xl shadow-2xl w-full max-w-lg max-h-[80vh] flex flex-col overflow-hidden">
        <div className="flex items-center justify-between gap-2 px-5 py-3.5 border-b border-zinc-800">
          <div className="flex items-center gap-2 min-w-0">
            <Tag size={16} className="text-blue-400 shrink-0" />
            <div className="min-w-0">
              <h2 className="text-sm font-bold text-zinc-100">付与タグ一覧</h2>
              <p className="text-[11px] text-zinc-400 font-mono truncate" title={filename}>
                {filename}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 text-zinc-400 hover:text-white hover:bg-zinc-800 rounded-full transition-colors shrink-0 cursor-pointer"
            title="閉じる"
          >
            <X size={18} />
          </button>
        </div>

        <div className="p-4 overflow-y-auto flex-1">
          {tags.length === 0 ? (
            <p className="text-xs text-zinc-500 text-center py-6">
              タグは付与されていません
            </p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {tags.map((tag, idx) => (
                <span
                  key={`${tag}-${idx}`}
                  className="px-2.5 py-1 text-xs bg-zinc-800 text-zinc-200 border border-zinc-700 rounded-md font-mono"
                >
                  {tag}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default function DuplicateModal({
  isOpen,
  onClose,
  onDataChanged,
  confirmTrash = true,
  onTrashed,
  refreshTrigger = 0,
}: DuplicateModalProps) {
  const [groups, setGroups] = useState<DuplicateGroup[]>([]);
  const [cachedCount, setCachedCount] = useState(0);
  const [totalCount, setTotalCount] = useState(0);
  const [folders, setFolders] = useState<string[]>([]);
  const [selectedFolder, setSelectedFolder] = useState("");
  const [scanStatus, setScanStatus] = useState<ScanStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [visibleCount, setVisibleCount] = useState(20);
  const [resolvingId, setResolvingId] = useState<number | null>(null);
  const [isBulkResolving, setIsBulkResolving] = useState(false);
  const [ignoringGroupId, setIgnoringGroupId] = useState<string | null>(null);
  const [previewState, setPreviewState] = useState<{
    images: DuplicateImageItem[];
    index: number;
  } | null>(null);
  const [tagModalInfo, setTagModalInfo] = useState<{
    isOpen: boolean;
    filename: string;
    tags: string[];
  }>({
    isOpen: false,
    filename: "",
    tags: [],
  });

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const scrollToTopBtnRef = useRef<HTMLButtonElement | null>(null);
  const loadMoreRef = useRef<HTMLDivElement | null>(null);
  const lastScrollTopRef = useRef(0);
  const hasChangedRef = useRef(false);

  const handleClose = useCallback(() => {
    if (hasChangedRef.current) {
      hasChangedRef.current = false;
      onDataChanged?.();
    }
    onClose();
  }, [onClose, onDataChanged]);

  // Escキーでモーダルを閉じる処理（子モーダルが開いていればそちらを優先して閉じる） & 背景スクロールロック
  useEffect(() => {
    if (!isOpen) return;

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (tagModalInfo.isOpen) {
          setTagModalInfo((prev) => ({ ...prev, isOpen: false }));
        } else if (previewState) {
          setPreviewState(null);
        } else {
          handleClose();
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, handleClose, tagModalInfo.isOpen, previewState]);

  // モーダル内スクロール検知（一番上に戻るボタン制御：300pxより下かつ上スクロール時のみ表示）
  const handleContainerScroll = useCallback(() => {
    const container = scrollContainerRef.current;
    const btn = scrollToTopBtnRef.current;
    if (!container || !btn) return;

    const currentScrollTop = container.scrollTop;
    const isScrollingUp = currentScrollTop < lastScrollTopRef.current;
    const show = currentScrollTop > 300 && isScrollingUp;

    if (show) {
      btn.style.opacity = "1";
      btn.style.pointerEvents = "auto";
      btn.style.transform = "translateY(0)";
    } else {
      btn.style.opacity = "0";
      btn.style.pointerEvents = "none";
      btn.style.transform = "translateY(10px)";
    }
    lastScrollTopRef.current = currentScrollTop;
  }, []);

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
        setGroups(data.groups ?? []);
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
    setVisibleCount(20);
    fetchDuplicateData(true);
  }, [isOpen, fetchDuplicateData]);

  // Undo復元など外部からの再同期トリガー受信時に一覧を再取得
  useEffect(() => {
    if (!isOpen || refreshTrigger === 0) return;
    fetchDuplicateData(false);
  }, [isOpen, refreshTrigger, fetchDuplicateData]);

  // 無限スクロール（下端付近で20グループずつ追加表示）
  useEffect(() => {
    if (!isOpen || visibleCount >= groups.length) return;
    const target = loadMoreRef.current;
    const root = scrollContainerRef.current;
    if (!target || !root) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          setVisibleCount((prev) => Math.min(prev + 20, groups.length));
        }
      },
      { root, rootMargin: "400px" }
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [isOpen, visibleCount, groups.length]);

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
      setError(
        err instanceof Error ? `スキャン開始エラー: ${err.message}` : "スキャン開始に失敗しました"
      );
    }
  };

  const handleResolveImage = async (group: DuplicateGroup, targetImg: DuplicateImageItem) => {
    const keepImages = group.images.filter((img) => img.id !== targetImg.id);
    if (keepImages.length === 0) return;

    if (confirmTrash) {
      const inheritMessage = targetImg.is_favorite
        ? "\n\n以下のデータが残す側の画像へ自動で引き継がれます：\n・お気に入り登録状態 (♥)"
        : "";

      const confirmed = window.confirm(
        `[${formatFolderLabel(targetImg.folder)}] ${targetImg.filename}\n(${targetImg.width}×${targetImg.height} / ${formatFileSize(targetImg.file_size)})\nをゴミ箱へ移動しますか？${inheritMessage}`
      );
      if (!confirmed) return;
    }

    setResolvingId(targetImg.id);
    try {
      const res = await fetch(`${API_BASE_URL}/duplicates/resolve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          trash_id: targetImg.id,
          keep_ids: keepImages.map((img) => img.id),
          merge_metadata: true,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(errBody?.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      hasChangedRef.current = true;

      // 全件再取得を待たずにフロント側のstateへ即座に反映（体感遅延をゼロにする）
      const inheritedFav = !!data?.inherited_favorite;
      const keepIdSet = new Set(keepImages.map((img) => img.id));
      setGroups((prev) =>
        prev
          .map((g) => {
            const nextImages = g.images
              .filter((img) => img.id !== targetImg.id)
              .map((img) =>
                inheritedFav && keepIdSet.has(img.id)
                  ? { ...img, is_favorite: 1 }
                  : img
              );
            return {
              ...g,
              image_count: nextImages.length,
              images: nextImages,
            };
          })
          .filter((g) => g.images.length >= 2)
      );
      setCachedCount((prev) => Math.max(0, prev - 1));
      setTotalCount((prev) => Math.max(0, prev - 1));

      onTrashed?.({
        ids: [targetImg.id],
        label: "重複画像 1枚をゴミ箱へ移動しました",
        source: "duplicate",
        timestamp: Date.now(),
        favoriteRollback: inheritedFav
          ? {
              restoreFavoriteIds: [targetImg.id],
              unfavoriteIds: keepImages
                .filter((img) => img.is_favorite !== 1)
                .map((img) => img.id),
            }
          : undefined,
      });
    } catch (err) {
      console.error("削除（引き継ぎ）エラー:", err);
      alert(
        err instanceof Error
          ? `削除（引き継ぎ）エラー: ${err.message}`
          : "ゴミ箱への移動に失敗しました"
      );
    } finally {
      setResolvingId(null);
    }
  };

  const exactMatchGroups = useMemo(
    () => groups.filter((g) => g.similarity >= 100.0 && g.images.length >= 2),
    [groups]
  );

  const { exactTrashCount, exactTrashBytes } = useMemo(() => {
    let count = 0;
    let bytes = 0;
    for (const g of exactMatchGroups) {
      for (let i = 1; i < g.images.length; i++) {
        count += 1;
        bytes += g.images[i].file_size || 0;
      }
    }
    return { exactTrashCount: count, exactTrashBytes: bytes };
  }, [exactMatchGroups]);

  const handleBulkResolveExactMatches = async () => {
    if (exactMatchGroups.length === 0 || isBulkResolving) return;

    const confirmed = window.confirm(
      `一致度 100.0% の重複グループ ${exactMatchGroups.length} 組（削除対象: 計 ${exactTrashCount} 枚 / ${formatFileSize(exactTrashBytes)}）を一括でゴミ箱へ移動しますか？\n\n※各グループで最も高画質・大容量の1枚（左端のカード）を残し、お気に入り状態を引き継いで残りをゴミ箱へ移動します。`
    );
    if (!confirmed) return;

    setIsBulkResolving(true);
    try {
      const items = exactMatchGroups.map((g) => ({
        keep_id: g.images[0].id,
        trash_ids: g.images.slice(1).map((img) => img.id),
      }));

      const res = await fetch(`${API_BASE_URL}/duplicates/resolve-batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items,
          merge_metadata: true,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(errBody?.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      const trashedIds: number[] = data.trashed_ids || [];
      const trashedSet = new Set<number>(trashedIds);
      if (trashedSet.size > 0) {
        hasChangedRef.current = true;

        // お気に入り引き継ぎのロールバック情報を収集
        const restoreFavoriteIds: number[] = [];
        const unfavoriteIds: number[] = [];
        for (const g of exactMatchGroups) {
          const removedFavIds = g.images
            .slice(1)
            .filter((img) => trashedSet.has(img.id) && img.is_favorite === 1)
            .map((img) => img.id);
          if (removedFavIds.length > 0) {
            restoreFavoriteIds.push(...removedFavIds);
            if (g.images[0] && g.images[0].is_favorite !== 1) {
              unfavoriteIds.push(g.images[0].id);
            }
          }
        }

        // 一括削除されたIDを即座にstateへ反映
        setGroups((prev) =>
          prev
            .map((g) => {
              const removedFav = g.images.some(
                (img) => trashedSet.has(img.id) && img.is_favorite === 1
              );
              const nextImages = g.images
                .filter((img) => !trashedSet.has(img.id))
                .map((img, idx) =>
                  removedFav && idx === 0 ? { ...img, is_favorite: 1 } : img
                );
              return {
                ...g,
                image_count: nextImages.length,
                images: nextImages,
              };
            })
            .filter((g) => g.images.length >= 2)
        );
        setCachedCount((prev) => Math.max(0, prev - trashedSet.size));
        setTotalCount((prev) => Math.max(0, prev - trashedSet.size));

        onTrashed?.({
          ids: trashedIds,
          label: `重複画像 ${trashedIds.length}枚を一括でゴミ箱へ移動しました`,
          source: "duplicate",
          timestamp: Date.now(),
          favoriteRollback:
            restoreFavoriteIds.length > 0
              ? { restoreFavoriteIds, unfavoriteIds }
              : undefined,
        });
      }

      if (data.failed && data.failed.length > 0) {
        alert(
          `${data.trashed_count}枚をゴミ箱へ移動しました（${data.failed.length}枚は移動できませんでした）。`
        );
      }
    } catch (err) {
      console.error("一括削除エラー:", err);
      alert(
        err instanceof Error
          ? `一括削除エラー: ${err.message}`
          : "一括削除に失敗しました"
      );
    } finally {
      setIsBulkResolving(false);
    }
  };

  const handleIgnoreGroup = async (group: DuplicateGroup) => {
    const confirmed = window.confirm(
      `このグループ（${group.images.length}枚）を「重複ではない」として除外しますか？\n\n※画像は削除されず、今後の重複確認一覧に表示されなくなります。`
    );
    if (!confirmed) return;

    setIgnoringGroupId(group.group_id);
    try {
      const res = await fetch(`${API_BASE_URL}/duplicates/ignore`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image_ids: group.images.map((img) => img.id),
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(errBody?.detail || `HTTP ${res.status}`);
      }
      // 除外されたグループを即座に一覧から取り除く
      setGroups((prev) => prev.filter((g) => g.group_id !== group.group_id));
    } catch (err) {
      console.error("除外登録エラー:", err);
      alert(
        err instanceof Error
          ? `除外登録エラー: ${err.message}`
          : "除外登録に失敗しました"
      );
    } finally {
      setIgnoringGroupId(null);
    }
  };

  if (!isOpen) return null;

  const isScanning = !!scanStatus?.is_scanning;
  const scanProgressPercent =
    isScanning && scanStatus && scanStatus.total > 0
      ? Math.round((scanStatus.current / scanStatus.total) * 100)
      : 0;

  const scanPhaseLabel =
    scanStatus?.phase === "comparing"
      ? "重複候補を精密比較中..."
      : scanStatus?.target_folder
        ? `「${formatFolderLabel(scanStatus.target_folder)}」のハッシュを計算中...`
        : "全フォルダのハッシュを計算中...";

  return (
    <div
      ref={scrollContainerRef}
      onScroll={handleContainerScroll}
      className="fixed inset-0 z-50 bg-zinc-950 text-zinc-200 flex flex-col overflow-y-auto pb-16"
    >
      {/* 上部固定ヘッダー */}
      <div className="sticky top-0 z-30 bg-zinc-900/95 backdrop-blur-md border-b border-zinc-800 px-3 py-3 md:px-6">
        <div className="max-w-6xl mx-auto flex flex-col gap-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <button
                type="button"
                onClick={handleClose}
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
                  検出: <span className="text-zinc-100 font-semibold">{groups.length}</span> グループ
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
                title="未キャッシュ画像のハッシュ計算と重複検出を実行します"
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
                <span>{scanPhaseLabel}</span>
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

          {/* 一致度100%の一括削除バー */}
          {!loading && exactMatchGroups.length > 0 && (
            <div className="bg-emerald-950/30 border border-emerald-800/50 rounded-lg px-3 py-2 flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs text-zinc-300">
                一致度100%:{" "}
                <span className="font-bold text-emerald-300">{exactMatchGroups.length}組</span>
                <span className="text-zinc-400">
                  （削除対象 {exactTrashCount}枚 / {formatFileSize(exactTrashBytes)}）
                </span>
              </div>
              <button
                type="button"
                onClick={handleBulkResolveExactMatches}
                disabled={isBulkResolving || resolvingId !== null || ignoringGroupId !== null}
                className="px-3 py-1.5 rounded-md text-xs font-medium bg-red-700 hover:bg-red-600 text-white transition-colors flex items-center gap-1.5 shrink-0 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                title="一致度100%の各グループで1枚（高画質・大容量優先）を残し、お気に入りを引き継いで残りを一括でゴミ箱へ移動します"
              >
                <Trash2 size={13} className="shrink-0" />
                <span>
                  {isBulkResolving
                    ? "一括削除中..."
                    : `100%一致を一括削除 (${exactMatchGroups.length}組)`}
                </span>
              </button>
            </div>
          )}
        </div>
      </div>

      {/* メインリスト領域 */}
      <div className="max-w-6xl w-full mx-auto p-3 md:p-6 flex-1 flex flex-col gap-4">
        {(error || scanStatus?.phase === "error") && (
          <div className="p-4 bg-red-950/50 border border-red-800/80 rounded-lg text-sm text-red-200">
            {error || `スキャンエラー: ${scanStatus?.error}`}
          </div>
        )}

        {loading ? (
          <div className="py-16 text-center text-zinc-500 text-sm">
            重複画像グループを読み込み中...
          </div>
        ) : groups.length === 0 ? (
          <div className="py-16 px-4 text-center bg-zinc-900/50 border border-zinc-800/80 rounded-xl flex flex-col items-center gap-3">
            <Sparkles size={32} className="text-zinc-500" />
            <div className="text-sm md:text-base font-medium text-zinc-300">
              重複している画像は見つかりませんでした
            </div>
            <p className="text-xs text-zinc-500 max-w-md">
              まだスキャンしていないフォルダがある場合は、右上の「スキャン」ボタンを押すとハッシュ計算と重複検出が行われます。
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            {groups.slice(0, visibleCount).map((group, index) => (
              <DuplicateGroupCard
                key={group.group_id}
                group={group}
                groupIndex={index}
                resolvingId={resolvingId}
                ignoringGroupId={ignoringGroupId}
                isBulkResolving={isBulkResolving}
                onOpenPreview={(g, imgIdx) =>
                  setPreviewState({ images: g.images, index: imgIdx })
                }
                onOpenTags={(filename, tags) =>
                  setTagModalInfo({
                    isOpen: true,
                    filename,
                    tags,
                  })
                }
                onResolveImage={handleResolveImage}
                onIgnoreGroup={handleIgnoreGroup}
              />
            ))}
            {visibleCount < groups.length && (
              <div
                ref={loadMoreRef}
                className="py-6 text-center text-xs text-zinc-500"
              >
                さらに読み込み中... ({visibleCount} / {groups.length} グループ)
              </div>
            )}
          </div>
        )}
      </div>

      {/* 一番上に戻るボタン */}
      <button
        ref={scrollToTopBtnRef}
        type="button"
        onClick={() => scrollContainerRef.current?.scrollTo({ top: 0, behavior: "smooth" })}
        className="fixed bottom-6 right-6 p-3 bg-zinc-800/50 text-white rounded-full shadow-lg backdrop-blur-md transition-all duration-300 hover:bg-zinc-700/80 z-40 opacity-0 pointer-events-none translate-y-2 border border-zinc-700/50 cursor-pointer"
        title="一番上に戻る"
      >
        <ArrowUp size={24} />
      </button>

      {/* 元画像の拡大プレビュー & A/B比較モーダル */}
      {previewState && (
        <DuplicateLightbox
          images={previewState.images}
          currentIndex={previewState.index}
          onChangeIndex={(nextIdx) =>
            setPreviewState((prev) => (prev ? { ...prev, index: nextIdx } : null))
          }
          onClose={() => setPreviewState(null)}
        />
      )}

      {/* 付与タグ一覧確認モーダル */}
      <DuplicateTagModal
        isOpen={tagModalInfo.isOpen}
        filename={tagModalInfo.filename}
        tags={tagModalInfo.tags}
        onClose={() => setTagModalInfo((prev) => ({ ...prev, isOpen: false }))}
      />
    </div>
  );
}

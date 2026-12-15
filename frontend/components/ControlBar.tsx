import { useState, useRef, useEffect } from "react";
import {
  CheckSquare,
  X,
  MoreHorizontal,
  Tag,
  Shuffle,
  Trash2,
  RotateCcw,
  ArrowDownWideNarrow,
  ArrowUpNarrowWide,
  ChevronUp,
  Check,
  Sparkles,
  Calendar,
  Eye,
  History,
} from "lucide-react";
import { API_BASE_URL } from "../lib/config";

export type SortBy = "score" | "date" | "view_count" | "last_viewed";
export type SortDirection = "desc" | "asc";

const SORT_OPTIONS: {
  value: SortBy;
  label: string;
  orderLabel: Record<SortDirection, string>;
  Icon: typeof Sparkles;
}[] = [
  {
    value: "score",
    label: "スコア",
    orderLabel: { desc: "高い順", asc: "低い順" },
    Icon: Sparkles,
  },
  {
    value: "date",
    label: "保存日",
    orderLabel: { desc: "新しい順", asc: "古い順" },
    Icon: Calendar,
  },
  {
    value: "view_count",
    label: "閲覧回数",
    orderLabel: { desc: "多い順", asc: "少ない順" },
    Icon: Eye,
  },
  {
    value: "last_viewed",
    label: "最終閲覧",
    orderLabel: { desc: "最近見た順", asc: "見ていない順" },
    Icon: History,
  },
];

// 親（page.tsx）から受け取るプロパティの型定義
interface ControlBarProps {
  isSelectionMode: boolean;
  setIsSelectionMode: (mode: boolean) => void;
  sortBy: SortBy;
  sortDirection: SortDirection;
  isRandomSorted: boolean;
  onSelectSortBy: (sortBy: SortBy) => void;
  onToggleSortDirection: () => void;
  selectedIds: number[];
  setSelectedIds: (ids: number[]) => void;
  setStatusMessage: (msg: string) => void;
  executeRandomSearch: () => void;
  isTrashMode?: boolean;
  hasFavoriteInSelection?: boolean;
  onTrashSelected?: () => Promise<void> | void;
  onRestoreSelected?: () => Promise<void> | void;
  serverMode?: "light" | "starting" | "heavy";
}

export default function ControlBar({
  isSelectionMode,
  setIsSelectionMode,
  sortBy,
  sortDirection,
  isRandomSorted,
  onSelectSortBy,
  onToggleSortDirection,
  selectedIds,
  setSelectedIds,
  setStatusMessage,
  executeRandomSearch,
  isTrashMode = false,
  hasFavoriteInSelection = false,
  onTrashSelected,
  onRestoreSelected,
  serverMode = "light",
}: ControlBarProps) {
  // アクションメニューの開閉状態を管理するState
  const [isActionMenuOpen, setIsActionMenuOpen] = useState(false);
  // ソート項目ポップアップメニューの開閉状態を管理するState
  const [isSortMenuOpen, setIsSortMenuOpen] = useState(false);
  const barRef = useRef<HTMLDivElement>(null);

  const currentOption =
    SORT_OPTIONS.find((opt) => opt.value === sortBy) || SORT_OPTIONS[0];
  const currentDirectionLabel =
    currentOption.orderLabel[sortDirection] || currentOption.orderLabel.desc;

  // メニュー外クリック・Escキーでソートメニューを閉じる
  useEffect(() => {
    if (!isSortMenuOpen) return;

    const handleClickOutside = (event: MouseEvent | TouchEvent) => {
      if (barRef.current && !barRef.current.contains(event.target as Node)) {
        setIsSortMenuOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setIsSortMenuOpen(false);
      }
    };

    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("touchstart", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("touchstart", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [isSortMenuOpen]);

  // 選択モードに入ったらソートメニューを閉じる
  useEffect(() => {
    if (isSelectionMode) {
      setIsSortMenuOpen(false);
    }
  }, [isSelectionMode]);

  const handleSortOptionClick = (value: SortBy) => {
    setIsSortMenuOpen(false);
    onSelectSortBy(value);
  };

  const handleDirectionClick = () => {
    setIsSortMenuOpen(false);
    onToggleSortDirection();
  };

  const handleRandomClick = () => {
    setIsSortMenuOpen(false);
    executeRandomSearch();
  };

  // ダイアログの開閉と入力内容を管理するState
  const [isStyleDialogOpen, setIsStyleDialogOpen] = useState(false);
  const [styleNameInput, setStyleNameInput] = useState("");

  // 配列の長さから選択数を計算
  const selectedCount = selectedIds.length;

  // APIへ送信して絵柄タグを作成する関数
  const executeCreateStyleTag = async () => {
    if (selectedIds.length === 0 || !styleNameInput.trim()) return;

    const finalTagName = `style:${styleNameInput.trim()}`;
    setIsStyleDialogOpen(false); // ダイアログを閉じる

    try {
      const response = await fetch(`${API_BASE_URL}/style`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ 
          name: finalTagName, 
          image_ids: selectedIds 
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "作成に失敗しました");
      }
      
      // 成功したら選択状態をリセットする
      setSelectedIds([]);
      setIsSelectionMode(false);
      
      setStatusMessage(data.message); 
      
    } catch (error: any) {
      console.error("タグ作成エラー:", error);
      setStatusMessage(error.message || "タグの作成に失敗しました");
    }
  };

  return (
    <>
      <div
        ref={barRef}
        className="fixed bottom-6 left-1/2 -translate-x-1/2 z-30 w-max max-w-[95vw]"
      >
        {/* 上向きソート項目ポップアップメニュー（overflow-x-autoの外に配置してクリップを防ぐ） */}
        {!isSelectionMode && isSortMenuOpen && (
          <div
            role="menu"
            aria-label="並び替え基準"
            className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2.5 w-60 max-w-[90vw] bg-zinc-900/95 backdrop-blur-md border border-zinc-700/80 rounded-2xl shadow-2xl py-1.5 z-50 overflow-hidden"
          >
            {SORT_OPTIONS.map((option) => {
              const IconComponent = option.Icon;
              const isSelected = option.value === currentOption.value;
              const isActive = isSelected && !isRandomSorted;
              const subLabel = isSelected
                ? option.orderLabel[sortDirection]
                : option.orderLabel.desc;

              return (
                <button
                  key={option.value}
                  type="button"
                  role="menuitemradio"
                  aria-checked={isActive}
                  onClick={() => handleSortOptionClick(option.value)}
                  className={`w-full px-3.5 py-2.5 text-sm transition-colors flex items-center justify-between gap-2 text-left cursor-pointer ${
                    isActive
                      ? "bg-zinc-800/90 text-white font-medium"
                      : "text-zinc-300 hover:text-white hover:bg-zinc-800/60"
                  }`}
                >
                  <span className="flex items-center gap-2.5 min-w-0">
                    <IconComponent
                      size={16}
                      className={isActive ? "text-blue-400 shrink-0" : "text-zinc-400 shrink-0"}
                    />
                    <span className="truncate">{option.label}</span>
                  </span>

                  <span className="flex items-center gap-1.5 shrink-0">
                    <span className={`text-xs ${isActive ? "text-zinc-300" : "text-zinc-500"}`}>
                      {subLabel}
                    </span>
                    <span className="w-4 flex items-center justify-center">
                      {isActive && <Check size={15} className="text-blue-400" />}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {/* 選択モードのON/OFFで中身を切り替える */}
        {!isSelectionMode ? (
          <div className="bg-zinc-800/90 backdrop-blur-md border border-zinc-700 shadow-2xl rounded-full px-1.5 py-1.5 flex flex-row items-center gap-0.5 sm:gap-1 overflow-x-auto scrollbar-hide">
            
            {/* 選択モードボタン */}
            <button
              type="button"
              onClick={() => {
                setIsSortMenuOpen(false);
                setIsSelectionMode(true);
              }}
              className="flex flex-row items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-full hover:bg-zinc-700 transition-colors text-zinc-300 shrink-0 cursor-pointer"
            >
              <CheckSquare size={16} />
              <span className="text-sm font-medium whitespace-nowrap">選択</span>
            </button>
            
            <div className="w-px h-5 bg-zinc-700 mx-0.5 shrink-0"></div>

            {/* スプリット型ソートボタン（左: 昇降反転1タップ / 右: 項目選択メニュー） */}
            <div
              className={`flex flex-row items-center rounded-full transition-colors shrink-0 ${
                !isRandomSorted
                  ? "bg-zinc-700/80 text-white"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <button
                type="button"
                onClick={handleDirectionClick}
                className="flex items-center justify-center pl-2.5 pr-1.5 sm:pl-3 sm:pr-2 py-1.5 rounded-l-full hover:bg-zinc-600/70 transition-colors cursor-pointer"
                title={
                  isRandomSorted
                    ? `ランダム表示を解除して「${currentOption.label}（${currentDirectionLabel}）」に戻す`
                    : `並び順を反転（現在: ${currentOption.label}・${currentDirectionLabel}）`
                }
                aria-label="並び順を反転"
              >
                {sortDirection === "desc" ? (
                  <ArrowDownWideNarrow size={16} />
                ) : (
                  <ArrowUpNarrowWide size={16} />
                )}
              </button>

              <div className="w-px h-4 bg-zinc-600/70 shrink-0" />

              <button
                type="button"
                onClick={() => setIsSortMenuOpen((prev) => !prev)}
                aria-expanded={isSortMenuOpen}
                aria-haspopup="menu"
                className="flex flex-row items-center gap-1 pl-1.5 pr-2 sm:pl-2 sm:pr-3 py-1.5 rounded-r-full hover:bg-zinc-600/70 transition-colors cursor-pointer"
                title={`並び替え項目を変更（現在: ${currentOption.label}・${currentDirectionLabel}）`}
              >
                <span className="text-sm font-medium whitespace-nowrap">
                  {currentOption.label}
                </span>
                <ChevronUp
                  size={14}
                  className={`transition-transform duration-200 shrink-0 ${
                    isSortMenuOpen ? "rotate-180" : ""
                  }`}
                />
              </button>
            </div>

            <div className="w-px h-5 bg-zinc-700 mx-0.5 shrink-0"></div>

            {/* ランダム表示ボタン */}
            <button
              type="button"
              onClick={handleRandomClick}
              className={`flex flex-row items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-full transition-colors shrink-0 cursor-pointer ${
                isRandomSorted
                  ? "bg-zinc-700/80 text-white"
                  : "text-zinc-300 hover:bg-zinc-700"
              }`}
              title="グリッドをランダムに並び替える"
            >
              <Shuffle size={16} />
              <span className="text-sm font-medium whitespace-nowrap">
                ランダム
              </span>
            </button>
            
          </div>

          ) : (
          // アクションバー
          <div className="relative flex justify-center">
            
            {/* アクションメニューの吹き出し (絶対配置で上に展開) */}
            {isActionMenuOpen && selectedCount > 0 && (
              <div className="absolute bottom-full mb-3 right-0 bg-zinc-800/95 backdrop-blur-md border border-zinc-700 shadow-2xl rounded-2xl py-2 min-w-45 overflow-hidden origin-bottom-right animate-in fade-in zoom-in-95 duration-200">
                {!isTrashMode ? (
                  <>
                    <button
                      onClick={() => {
                        if (serverMode !== "heavy") return;
                        setIsActionMenuOpen(false);
                        setStyleNameInput(""); 
                        setIsStyleDialogOpen(true);
                      }}
                      disabled={serverMode !== "heavy"}
                      title={
                        serverMode !== "heavy"
                          ? "軽量モード中は絵柄タグを作成できません（右上のボタンで重量版をONにしてください）"
                          : "選択した画像から絵柄タグを作成"
                      }
                      className={`w-full flex flex-row items-center gap-3 px-4 py-3 transition-colors text-left ${
                        serverMode !== "heavy"
                          ? "text-zinc-500 cursor-not-allowed opacity-60"
                          : "hover:bg-zinc-700 text-zinc-200"
                      }`}
                    >
                      <Tag size={18} className={serverMode !== "heavy" ? "text-zinc-500" : "text-blue-400"} />
                      <span className="text-sm font-medium">絵柄タグを作成</span>
                    </button>

                    {onTrashSelected && (
                      <button
                        onClick={async () => {
                          if (hasFavoriteInSelection) return;
                          setIsActionMenuOpen(false);
                          await onTrashSelected();
                        }}
                        disabled={hasFavoriteInSelection}
                        title={hasFavoriteInSelection ? "お気に入り画像が含まれているためゴミ箱へ移動できません" : "ゴミ箱へ移動"}
                        className={`w-full flex flex-row items-center gap-3 px-4 py-3 transition-colors text-left border-t border-zinc-700/50 ${
                          hasFavoriteInSelection
                            ? "text-zinc-500 cursor-not-allowed opacity-60"
                            : "hover:bg-zinc-700 text-red-400"
                        }`}
                      >
                        <Trash2 size={18} className={hasFavoriteInSelection ? "text-zinc-500" : "text-red-400"} />
                        <span className="text-sm font-medium">ゴミ箱へ移動</span>
                      </button>
                    )}
                  </>
                ) : (
                  onRestoreSelected && (
                    <button
                      onClick={async () => {
                        setIsActionMenuOpen(false);
                        await onRestoreSelected();
                      }}
                      className="w-full flex flex-row items-center gap-3 px-4 py-3 hover:bg-zinc-700 transition-colors text-emerald-400 text-left"
                    >
                      <RotateCcw size={18} className="text-emerald-400" />
                      <span className="text-sm font-medium">元の場所へ復元</span>
                    </button>
                  )
                )}
              </div>
            )}

            {/* アクションバー本体 */}
            {/* 青枠を付けて「選択中」であることを視覚的にアピール */}
            <div className="bg-zinc-800/90 backdrop-blur-md border border-blue-500/50 shadow-blue-900/20 shadow-2xl rounded-full px-1.5 py-1.5 flex flex-row items-center justify-between gap-4 overflow-x-auto min-w-70 max-w-[95vw]">
              
              {/* キャンセルボタン (左) */}
              <button
                onClick={() => {
                  setIsSelectionMode(false);
                  setIsActionMenuOpen(false);
                }}
                className="p-2 rounded-full hover:bg-zinc-700 transition-colors text-zinc-300 shrink-0"
                title="キャンセル"
              >
                <X size={18} />
              </button>
              
              {/* 選択枚数 (中央) */}
              <div className="flex-1 text-center truncate">
                <span className="text-sm font-bold text-white">
                  {selectedCount > 0 ? `${selectedCount}枚選択中` : "画像を選択してください"}
                </span>
              </div>

              {/* アクションメニュー展開ボタン (右) */}
              <button
                onClick={() => setIsActionMenuOpen(!isActionMenuOpen)}
                disabled={selectedCount === 0} // 1枚も選ばれていない時は押せない
                className={`p-2 rounded-full transition-colors shrink-0 ${
                  selectedCount > 0 
                    ? "bg-blue-600/20 text-blue-400 hover:bg-blue-600/40" 
                    : "text-zinc-600 cursor-not-allowed"
                }`}
                title="アクション"
              >
                <MoreHorizontal size={18} />
              </button>
              
            </div>
          </div>
        )}
      </div>

      {/* 絵柄タグ作成ダイアログ */}
      {isStyleDialogOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-200">
          <div className="bg-zinc-800 border border-zinc-700 rounded-2xl p-6 w-full max-w-sm shadow-2xl flex flex-col gap-4">
            <h3 className="text-lg font-bold text-white">絵柄タグを作成</h3>
            <p className="text-sm text-zinc-400">
              選択した {selectedCount} 枚の画像から絵柄を解析し、タグとして保存します。
            </p>
            
            <div className="flex flex-col gap-1">
              <label className="text-xs text-zinc-500 font-medium">絵柄の名前（例: my_art）</label>
              <div className="flex items-center bg-zinc-900 border border-zinc-700 rounded-lg overflow-hidden focus-within:border-blue-500 transition-colors">
                <span className="pl-3 pr-1 text-zinc-500 text-sm select-none">style:</span>
                <input
                  type="text"
                  value={styleNameInput}
                  onChange={(e) => setStyleNameInput(e.target.value)}
                  placeholder="タグ名を入力"
                  className="flex-1 bg-transparent text-white p-2 text-base outline-none placeholder:text-zinc-600"
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && styleNameInput.trim()) {
                      executeCreateStyleTag();
                    }
                  }}
                />
              </div>
            </div>

            <div className="flex justify-end gap-3 mt-2">
              <button
                onClick={() => setIsStyleDialogOpen(false)}
                className="px-4 py-2 rounded-lg text-sm font-medium text-zinc-300 hover:bg-zinc-700 transition-colors"
              >
                キャンセル
              </button>
              <button
                onClick={executeCreateStyleTag}
                disabled={!styleNameInput.trim()}
                className="px-4 py-2 rounded-lg text-sm font-medium bg-blue-600 text-white hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
              >
                作成する
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
